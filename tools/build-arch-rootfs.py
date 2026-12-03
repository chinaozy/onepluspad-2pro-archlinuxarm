#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Assemble an Arch Linux ARM + KDE Plasma 6 rootfs.squashfs with erhai packages."""
import argparse
import errno
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
import time
import uuid

from lib.arch_workspace import (
    ARCH_REPO,
    WS,
    detect_container_runtime,
    die,
    has_arm64_binfmt,
    read_json,
    sha256_file,
)


def read_arch_pkginfo(pkg_path):
    zstd = shutil.which('zstd')
    if zstd:
        raw = subprocess.check_output([zstd, '-dc', str(pkg_path)])
    else:
        from compression import zstd as py_zstd
        raw = py_zstd.decompress(Path(pkg_path).read_bytes())
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tar:
        text = tar.extractfile(tar.getmember('.PKGINFO')).read().decode('utf-8')
    info = {}
    for line in text.splitlines():
        if ' = ' in line and not line.startswith('#'):
            key, val = line.split(' = ', 1)
            info.setdefault(key, val)
    return info


def stage_link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        shutil.copyfile(src, dst)


def build_execution_command(
    *,
    mode,
    runtime_bin,
    host_image,
    work_out,
    tarball,
    assembly_script,
    jobs,
    username,
    password,
    hostname,
    mirrors,
    packages,
):
    script_args = [
        '/tarball/' + tarball.name,
        str(jobs),
        username,
        password,
        hostname,
        ' '.join(mirrors),
        ' '.join(packages),
    ]
    if mode in ('podman', 'docker'):
        name = 'erhai-arch-rootfs-' + uuid.uuid4().hex[:12]
        proxy_flags = []
        for key in ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY', 'no_proxy', 'NO_PROXY'):
            if os.environ.get(key):
                proxy_flags.extend(['-e', f'{key}={os.environ[key]}'])
        cmd = [
            runtime_bin,
            'run',
            '--rm',
            '--name',
            name,
            '--network',
            'host',
            '--cap-add',
            'SYS_ADMIN',
            '--security-opt',
            'apparmor=unconfined',
            *proxy_flags,
            '--volume',
            f'{work_out}:/work',
            '--volume',
            f'{tarball.parent}:/tarball:ro',
            '--volume',
            f'{assembly_script}:/assemble:ro',
            host_image,
            '/bin/bash',
            '/assemble',
            *script_args,
        ]
        return cmd, name

    # Native unshare mode: prefer podman unshare (full subuid range) over single-UID --map-root-user.
    podman = shutil.which('podman')
    if os.geteuid() != 0 and podman:
        unshare_prefix = [podman, 'unshare', 'unshare', '--mount', '--pid', '--fork', '--kill-child']
    else:
        unshare_prefix = ['unshare', '--map-root-user', '--mount', '--pid', '--fork', '--kill-child']
    cmd = [
        *unshare_prefix,
        '/usr/bin/env',
        f'WORK_DIR={work_out}',
        '/bin/bash',
        str(assembly_script),
        str(tarball),
        str(jobs),
        username,
        password,
        hostname,
        ' '.join(mirrors),
        ' '.join(packages),
    ]
    return cmd, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--tarball',
        type=Path,
        default=WS / 'cache/archlinuxarm/ArchLinuxARM-aarch64-latest.tar.gz',
        help='ArchLinuxARM-aarch64-latest.tar.gz path',
    )
    parser.add_argument(
        '--device-pkg',
        type=Path,
        action='append',
        required=True,
        help='Path to erhai-*.pkg.tar.zst (repeatable)',
    )
    parser.add_argument('--output', type=Path, required=True, help='New output directory')
    parser.add_argument('--runner', choices=('auto', 'podman', 'docker', 'native'), default='auto')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--username', default='erhai')
    parser.add_argument('--password', default='erhai')
    parser.add_argument('--hostname', default='erhai')
    parser.add_argument('--timeout', type=int, default=3600)
    args = parser.parse_args()

    if args.jobs < 1 or args.timeout < 1:
        parser.error('--jobs and --timeout must be positive')

    tarball = args.tarball.resolve()
    if not tarball.is_file():
        parser.error(f'Arch Linux ARM tarball not found: {tarball}')
    md5_file = tarball.with_name(tarball.name + '.md5')
    if md5_file.is_file():
        expected_md5 = md5_file.read_text().strip().split()[0]
        from lib.arch_workspace import md5_file as calc_md5
        if calc_md5(tarball) != expected_md5:
            parser.error(f'{tarball} does not match {md5_file}')

    lock = read_json(ARCH_REPO / 'packaging/arch-desktop/source.json')
    selected = {}
    selected_paths = {}
    for path in args.device_pkg:
        path = path.resolve()
        if not path.is_file():
            parser.error(f'Missing package file: {path}')
        info = read_arch_pkginfo(path)
        name = info.get('pkgname', '')
        arch = info.get('arch', '')
        if not name.startswith('erhai-') or arch not in ('aarch64', 'any'):
            parser.error(f'{path}: expected an aarch64/any erhai-* Arch package')
        if name in selected:
            parser.error(f'duplicate package input: {name}')
        selected_paths[name] = path
        selected[name] = {'file': path.name, 'sha256': sha256_file(path), **info}

    if not has_arm64_binfmt():
        die('ARM64 binfmt_misc (qemu-aarch64) is required to run pacman inside the Arch Linux ARM rootfs')

    mode = args.runner
    runtime_bin = None
    if mode == 'auto':
        if shutil.which('podman'):
            mode, runtime_bin = detect_container_runtime('podman')
        elif shutil.which('docker'):
            mode, runtime_bin = detect_container_runtime('docker')
        else:
            mode = 'native'
    elif mode in ('podman', 'docker'):
        mode, runtime_bin = detect_container_runtime(mode)

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    (out / 'repo').mkdir()
    assembly_script = out / 'assemble.local.sh'
    assembly_script.write_bytes((ARCH_REPO / 'tools/lib/arch-rootfs.sh').read_bytes())
    assembly_script.chmod(0o755)

    for path in selected_paths.values():
        stage_link_or_copy(path, out / 'repo' / path.name)

    cmd, container_name = build_execution_command(
        mode=mode,
        runtime_bin=runtime_bin,
        host_image=lock['build_host']['image'],
        work_out=out,
        tarball=tarball,
        assembly_script=assembly_script,
        jobs=args.jobs,
        username=args.username,
        password=args.password,
        hostname=args.hostname,
        mirrors=lock['pacman_mirrors'],
        packages=lock['packages'],
    )
    if mode in ('podman', 'docker'):
        # Pre-install squashfs-tools/e2fsprogs/zstd/libarchive inside ephemeral Arch container
        host_pkgs = ' '.join(shlex.quote(p) for p in lock['build_host']['host_packages'])
        quoted_args = ' '.join(shlex.quote(a) for a in cmd[-7:])
        wrapped = (
            f'pacman --disable-sandbox -Syu --needed --noconfirm {host_pkgs} && '
            f'exec /bin/bash /assemble {quoted_args}'
        )
        cmd = [*cmd[:-9], '/bin/bash', '-euo', 'pipefail', '-c', wrapped]

    inputs = {
        'arch_tarball': {'file': tarball.name, 'sha256': sha256_file(tarball)},
        'runner': mode,
        'device_packages': selected,
        'runtime_packages': lock['packages'],
        'username': args.username,
        'hostname': args.hostname,
    }
    (out / 'inputs.json').write_text(json.dumps(inputs, indent=2) + '\n')
    (out / 'build-command.local.json').write_text(json.dumps(cmd, indent=2) + '\n')

    started = time.monotonic()
    try:
        with (out / 'build.log').open('w') as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout, check=True)
    except BaseException:
        if container_name and runtime_bin:
            subprocess.run([runtime_bin, 'rm', '-f', container_name], capture_output=True)
        raise

    result = {
        'status': 'OFFLINE_ASSEMBLED_NOT_DEVICE_TESTED',
        'distribution': 'Arch Linux ARM + KDE Plasma 6',
        'elapsed_seconds': time.monotonic() - started,
        'rootfs_sha256': sha256_file(out / 'rootfs.squashfs'),
        'scope': 'Arch Linux ARM base plus KDE Plasma 6 and erhai Arch packages; '
        'no machine data injection, partition activation or hardware validation.',
    }
    (out / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
