#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Disposable Arch Linux ARM (aarch64) build-root and Meson cross-file helpers."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

from lib.arch_workspace import (
    ARCH_REPO,
    CHROOT_PATH,
    HOST_CA,
    WS,
    die,
    has_arm64_binfmt,
    read_json,
    sha256_file,
)


def default_arch_tarball():
    spec = read_json(ARCH_REPO / 'packaging/arch-desktop/source.json')['rootfs_tarball']
    return WS / 'cache/archlinuxarm' / spec['file']


def write_mirrorlist(root, mirrors):
    mirrorlist = root / 'etc/pacman.d/mirrorlist'
    mirrorlist.parent.mkdir(parents=True, exist_ok=True)
    mirrorlist.write_text(''.join(f'Server = {m}\n' for m in mirrors))


def configure_pacman_for_chroot(root):
    conf = root / 'etc/pacman.conf'
    text = conf.read_text()
    # CheckSpace fails without mtab/real mounts; DownloadUser needs multi-uid or root.
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == 'CheckSpace':
            lines.append('#CheckSpace')
        elif stripped.startswith('DownloadUser'):
            lines.append('#DownloadUser = alpm')
        elif stripped.startswith('Architecture ='):
            lines.append('Architecture = aarch64')
        else:
            lines.append(line)
    conf.write_text('\n'.join(lines) + '\n')


def _unshare_prefix():
    """Prefer podman unshare (full subuid range) over single-UID --map-root-user."""
    podman = shutil.which('podman')
    if os.geteuid() != 0 and podman:
        return [podman, 'unshare', 'unshare', '--mount', '--pid', '--fork', '--kill-child']
    return ['unshare', '--map-root-user', '--mount', '--pid', '--fork', '--kill-child']


def _proxy_env():
    keys = ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'no_proxy', 'NO_PROXY')
    return {k: os.environ[k] for k in keys if os.environ.get(k)}


def remove_tree(path):
    """Remove a build-root directory tree that may hold subuid-owned files."""
    path = Path(path)
    if not path.exists():
        return
    try:
        shutil.rmtree(path)
    except PermissionError:
        podman = shutil.which('podman')
        if podman and os.geteuid() != 0:
            subprocess.run([podman, 'unshare', 'rm', '-rf', str(path)], check=True)
        else:
            raise


def chroot_exec(root, script, env=None, log=None):
    """Run bash script inside an Arch Linux ARM root via unprivileged userns + qemu-aarch64."""
    if not has_arm64_binfmt():
        die('qemu-aarch64 binfmt_misc is required for running ARM64 build-root commands')
    variables = {
        'PATH': CHROOT_PATH,
        'HOME': '/root',
        'LC_ALL': 'C.UTF-8',
        'QEMU_CPU': 'max,pauth-impdef=on',
        **_proxy_env(),
        **(env or {}),
    }
    inner = [
        '/usr/bin/env',
        '-i',
        *[f'{k}={v}' for k, v in variables.items()],
        '/bin/bash',
        '-euo',
        'pipefail',
        '-c',
        script,
    ]
    wrapper = (
        'mount --rbind /dev "$1/dev" && mount -t proc proc "$1/proc" && '
        'shift && exec chroot "$@" '
    )
    command = [
        *_unshare_prefix(),
        'sh',
        '-c',
        wrapper,
        'sh',
        str(root),
        str(root),
        *inner,
    ]
    with open(log, 'a') if log else open(os.devnull, 'w') as sink:
        proc = subprocess.run(
            command,
            stdout=sink if log else None,
            stderr=subprocess.STDOUT if log else None,
        )
    if proc.returncode:
        die(f'Arch build-root command failed ({proc.returncode})' + (f'; see {log}' if log else ''))


def capture(root, script):
    if not has_arm64_binfmt():
        die('qemu-aarch64 binfmt_misc is required for querying ARM64 build-root')
    proc = subprocess.run(
        [
            *_unshare_prefix(),
            'sh',
            '-c',
            'mount -t proc proc "$1/proc" && exec chroot "$1" /bin/bash -euo pipefail -c "$2"',
            'sh',
            str(root),
            script,
        ],
        capture_output=True,
        text=True,
        env={
            'PATH': CHROOT_PATH,
            'LC_ALL': 'C.UTF-8',
            'QEMU_CPU': 'max,pauth-impdef=on',
            **_proxy_env(),
        },
    )
    if proc.returncode:
        die(f'Arch build-root query failed: {proc.stderr.strip()}')
    return proc.stdout


def prepare_arch_build_root(work, tarball, packages, mirrors=None, log=None):
    """Unpack ArchLinuxARM-aarch64 rootfs, init keyring, and install build packages."""
    work = Path(work).resolve()
    root = work / 'root'
    spec = read_json(ARCH_REPO / 'packaging/arch-desktop/source.json')
    mirrors = mirrors or spec['pacman_mirrors']
    identity = {'tarball_sha256': sha256_file(tarball), 'packages': sorted(packages)}
    marker = work / 'root.json'
    if marker.is_file():
        if json.loads(marker.read_text()) != identity:
            die(f'{work} was prepared from different inputs; select a new --work')
        root.chmod(0o755)
        return root
    if root.exists():
        die(f'{root} exists without root.json; select a new --work')

    print('  unpacking Arch Linux ARM build root', flush=True)
    root.mkdir(parents=True)
    with tarfile.open(tarball) as tar:
        members = [
            m
            for m in tar.getmembers()
            if not (m.isdev() or m.name.lstrip('./').startswith('dev/'))
        ]
        tar.extractall(root, members=members, filter='fully_trusted', numeric_owner=True)
    (root / 'dev').mkdir(exist_ok=True)
    configure_pacman_for_chroot(root)
    write_mirrorlist(root, mirrors)
    for src, rel in (
        (Path('/etc/resolv.conf'), 'etc/resolv.conf'),
        (HOST_CA, 'etc/ssl/certs/ca-certificates.crt'),
    ):
        if not src.is_file():
            continue
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_symlink() or dst.exists():
            dst.unlink()
        shutil.copyfile(src, dst)

    pkg_list = ' '.join(packages)
    print(f'  initializing pacman keyring and installing {len(packages)} packages', flush=True)
    setup_cmd = (
        'pacman-key --init && '
        'pacman-key --populate archlinuxarm && '
        '{ pacman -Rdd --noconfirm linux-aarch64 $(pacman -Qq | grep "^linux-firmware" || true) 2>/dev/null || true; } && '
        'pacman --disable-sandbox -Syu --noconfirm && '
        f'pacman --disable-sandbox -S --needed --noconfirm {pkg_list} && '
        'pacman -Scc --noconfirm'
    )
    chroot_exec(root, setup_cmd, log=log)
    root.chmod(0o755)
    marker.write_text(json.dumps(identity, indent=2) + '\n')
    return root


def write_meson_cross_file(
    output_path, sysroot, cross_prefix='aarch64-linux-gnu-', extra_link_args=()
):
    """Generate a Meson cross-file targeting an Arch Linux ARM sysroot."""
    sysroot = Path(sysroot).resolve()
    pkg_cfg_wrapper = output_path.with_name(output_path.stem + '-pkg-config.sh')
    pkg_cfg_wrapper.write_text(
        '#!/bin/sh\n'
        f'export PKG_CONFIG_SYSROOT_DIR={sysroot}\n'
        f'export PKG_CONFIG_LIBDIR={sysroot}/usr/lib/pkgconfig:{sysroot}/usr/share/pkgconfig\n'
        'exec pkgconf "$@"\n'
    )
    pkg_cfg_wrapper.chmod(0o755)
    c_args = [f'--sysroot={sysroot}', '-idirafter', f'{sysroot}/usr/include']
    link_args = [
        f'--sysroot={sysroot}',
        f'-L{sysroot}/usr/lib',
        f'-Wl,-rpath-link,{sysroot}/usr/lib',
        *extra_link_args,
    ]
    cross_text = (
        '[binaries]\n'
        f"c = '{cross_prefix}gcc'\n"
        f"cpp = '{cross_prefix}g++'\n"
        f"ar = '{cross_prefix}ar'\n"
        f"strip = '{cross_prefix}strip'\n"
        f"pkg-config = '{pkg_cfg_wrapper}'\n"
        '\n'
        '[built-in options]\n'
        f'c_args = {c_args!r}\n'
        f'cpp_args = {c_args!r}\n'
        f'c_link_args = {link_args!r}\n'
        f'cpp_link_args = {link_args!r}\n'
        '\n'
        '[host_machine]\n'
        "system = 'linux'\n"
        "cpu_family = 'aarch64'\n"
        "cpu = 'armv8-a'\n"
        "endian = 'little'\n"
    )
    output_path.write_text(cross_text)
    return output_path
