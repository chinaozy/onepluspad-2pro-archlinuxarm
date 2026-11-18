#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Package a mainline boot-mainline.img candidate (header v2) for Arch Linux ARM / fastboot boot.

Supports --debug-package taking an Arch erhai-debug-*.pkg.tar.zst (or .deb)
for RAM setup sessions.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile

from lib.arch_workspace import WS, require_upstream, sha256_file

UPSTREAM = require_upstream()
sys.path.insert(0, str(UPSTREAM / 'tools'))
from lib.abl_layout import LayoutError, add_arguments as add_layout_arguments, check_choice, sink_layout
from lib.boot_profiles import CMDLINE, PROFILE_EXTRA

CARRIED_DEBUG_ARCH = 'usr/lib/erhai/debug/erhai-debug.pkg.tar.zst'
CARRIED_DEBUG_DEB = 'usr/lib/erhai/debug/erhai-debug.deb'


def read_arch_pkginfo(pkg_path):
    """Extract key = value pairs from .PKGINFO inside an Arch .pkg.tar.zst."""
    zstd = shutil.which('zstd')
    if zstd:
        raw = subprocess.check_output([zstd, '-dc', str(pkg_path)])
    else:
        from compression import zstd as py_zstd
        raw = py_zstd.decompress(Path(pkg_path).read_bytes())
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tar:
        member = tar.getmember('.PKGINFO')
        text = tar.extractfile(member).read().decode('utf-8')
    info = {}
    for line in text.splitlines():
        if ' = ' in line and not line.startswith('#'):
            key, val = line.split(' = ', 1)
            info.setdefault(key, val)
    return info


def read_debug_package_meta(path):
    name = path.name
    if name.endswith('.pkg.tar.zst'):
        info = read_arch_pkginfo(path)
        if info.get('pkgname') != 'erhai-debug':
            return None
        return {'version': info.get('pkgver'), 'path': '/' + CARRIED_DEBUG_ARCH, 'carried': CARRIED_DEBUG_ARCH}
    if name.endswith('.deb'):
        fields = subprocess.run(
            ['dpkg-deb', '--field', str(path), 'Package', 'Version'],
            capture_output=True,
            text=True,
        )
        control = dict(line.split(': ', 1) for line in fields.stdout.splitlines() if ': ' in line)
        if fields.returncode or control.get('Package') != 'erhai-debug':
            return None
        return {'version': control.get('Version'), 'path': '/' + CARRIED_DEBUG_DEB, 'carried': CARRIED_DEBUG_DEB}
    return None


def newc(entries):
    archive = bytearray()
    for ino, (name, mode, data) in enumerate([*entries, ('TRAILER!!!', 0, b'')], 1):
        fields = (
            ino,
            mode,
            0,
            0,
            2 if stat.S_ISDIR(mode) else 1,
            0,
            len(data),
            0,
            0,
            0,
            0,
            len(name) + 1,
            0,
        )
        archive += b'070701' + ''.join(f'{field:08X}' for field in fields).encode()
        archive += name.encode() + b'\0'
        archive += bytes(-len(archive) % 4) + data
        archive += bytes(-len(archive) % 4)
    return bytes(archive)


def carried_package(pkg_path, dest_rel):
    parts = dest_rel.split('/')
    directories = [('/'.join(parts[:i]), stat.S_IFDIR | 0o755, b'') for i in range(1, len(parts))]
    archive = newc(directories + [(dest_rel, stat.S_IFREG | 0o644, pkg_path.read_bytes())])
    return gzip.compress(archive, compresslevel=9, mtime=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='New output directory')
    parser.add_argument('--kernel-out', type=Path, default=WS / 'out/kernel')
    parser.add_argument('--initramfs', type=Path, default=WS / 'out/initramfs/initramfs-ncm.cpio.gz')
    parser.add_argument('--dtb', type=Path)
    parser.add_argument('--cmdline-extra', default='', help='Appended to the standard cmdline')
    parser.add_argument('--profile', choices=tuple(PROFILE_EXTRA))
    parser.add_argument('--rootfs', type=Path)
    parser.add_argument('--rootfs-url')
    parser.add_argument(
        '--debug-package',
        type=Path,
        help='erhai-debug .pkg.tar.zst (or .deb) for a setup session',
    )
    add_layout_arguments(parser)
    args = parser.parse_args()

    rootfs = None
    debug_package = None
    if args.debug_package:
        if args.profile != 'desktop':
            parser.error('--debug-package requires --profile desktop')
        if not args.debug_package.is_file():
            parser.error(f'Missing input: {args.debug_package}')
        debug_package = read_debug_package_meta(args.debug_package)
        if not debug_package:
            parser.error(f'{args.debug_package} is not a valid erhai-debug package')

    if args.profile == 'desktop':
        if not args.rootfs or not args.rootfs_url:
            parser.error('--profile desktop requires --rootfs and --rootfs-url')
        if not args.rootfs_url.startswith(('http://', 'https://')) or any(
            c.isspace() or c in '\x00"' for c in args.rootfs_url
        ):
            parser.error('--rootfs-url must be one HTTP(S) URL without whitespace or quotes')
        if not args.rootfs.is_file():
            parser.error(f'Missing input: {args.rootfs}')
        if any(
            token.startswith(('erhai.rootfs=', 'erhai.rootfs.sha256=', 'erhai.root='))
            for token in args.cmdline_extra.split()
        ):
            parser.error('RAM desktop root inputs must use --rootfs and --rootfs-url')
        rootfs = {'url': args.rootfs_url, 'sha256': sha256_file(args.rootfs)}
    elif args.rootfs or args.rootfs_url:
        parser.error('--rootfs and --rootfs-url require --profile desktop')

    cmdline = CMDLINE
    if args.profile:
        cmdline += ' ' + PROFILE_EXTRA[args.profile]
    if rootfs:
        cmdline += ' deferred_probe_timeout=-1'
        cmdline += f' erhai.rootfs={rootfs["url"]} erhai.rootfs.sha256={rootfs["sha256"]}'
    if debug_package and 'erhai.debug=1' not in args.cmdline_extra.split():
        cmdline += ' erhai.debug=1'
    if args.cmdline_extra.strip():
        cmdline += ' ' + args.cmdline_extra.strip()

    kout = args.kernel_out.resolve()
    image = kout / 'arch/arm64/boot/Image'
    dtb = args.dtb or kout / 'arch/arm64/boot/dts/qcom/sm8750-erhai.dtb'
    initramfs = args.initramfs.resolve()
    for path in (image, dtb, initramfs):
        if not path.is_file():
            parser.error(f'Missing input: {path}')

    try:
        layout = check_choice(sink_layout(dtb.read_bytes()), args.sink_layout, allow_none=True)
    except LayoutError as error:
        parser.error(f'{dtb}: {error}')

    kernel_git = WS / 'kernel/linux'
    head = subprocess.run(
        ['git', '-C', str(kernel_git), 'rev-parse', 'HEAD'],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    dirty = subprocess.run(
        ['git', '-C', str(kernel_git), 'status', '--porcelain'],
        capture_output=True,
        check=True,
        text=True,
    ).stdout.strip()
    if dirty:
        parser.error(f'Kernel tree is dirty; commit first:\n{dirty}')

    mkboot = Path(os.environ.get('MKBOOTIMG', str(WS / 'cache/tools/mkbootimg.py')))
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)

    inputs = {'Image': image, 'sm8750-erhai.dtb': dtb, 'initramfs.cpio.gz': initramfs}
    if debug_package:
        inputs[args.debug_package.name] = args.debug_package.resolve()
    hashes = {name: sha256_file(path) for name, path in inputs.items()}

    ramdisk = initramfs
    if debug_package:
        ramdisk = out / 'ramdisk.cpio.gz'
        ramdisk.write_bytes(
            initramfs.read_bytes() + carried_package(args.debug_package, debug_package['carried'])
        )

    boot = out / 'boot-mainline.img'
    subprocess.run(
        [
            sys.executable,
            str(mkboot),
            '--header_version',
            '2',
            '--pagesize',
            '4096',
            '--base',
            '0',
            '--kernel_offset',
            '0x00008000',
            '--ramdisk_offset',
            '0x01000000',
            '--tags_offset',
            '0x00000100',
            '--dtb_offset',
            '0x01f00000',
            '--kernel',
            str(image),
            '--ramdisk',
            str(ramdisk),
            '--dtb',
            str(dtb),
            '--os_version',
            '15.0.0',
            '--os_patch_level',
            '2026-07',
            '--cmdline',
            cmdline,
            '--output',
            str(boot),
        ],
        check=True,
    )
    if debug_package:
        ramdisk.unlink()

    assert boot.stat().st_size <= 100663296, 'exceeds boot partition capacity'
    manifest = {
        'status': 'OFFLINE_CANDIDATE_NOT_DEVICE_TESTED',
        'kernel_commit': head,
        'kernel_out': str(kout),
        'cmdline': cmdline,
        'inputs_sha256': hashes,
        'abl_sink_layout': layout,
        'boot_sha256': sha256_file(boot),
        'boot_size': boot.stat().st_size,
    }
    if rootfs:
        manifest['ram_rootfs'] = rootfs
    if debug_package:
        manifest['debug_package'] = {
            'version': debug_package['version'],
            'path': debug_package['path'],
        }
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(
        json.dumps(
            {
                k: manifest[k]
                for k in ('status', 'kernel_commit', 'abl_sink_layout', 'boot_sha256', 'boot_size')
            },
            indent=2,
        )
    )


if __name__ == '__main__':
    main()
