#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the pinned Qualcomm Iris VA-API driver package (erhai-iris-vaapi) for Arch Linux ARM."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile

from lib.arch_buildroot import (
    default_arch_tarball,
    prepare_arch_build_root,
    write_meson_cross_file,
)
from lib.arch_pkg import build_pkg_tar_zst
from lib.arch_workspace import WS, die, fetch, require_upstream, sha256_file

UPSTREAM = require_upstream()
INPUT = UPSTREAM / 'packaging/iris-vaapi'
VAAPI_ARCH_DEPS = ('glibc', 'gcc-libs', 'libva', 'libdrm', 'libglvnd', 'mesa')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=WS / 'out/arch-iris-vaapi')
    parser.add_argument('--work', type=Path, default=WS / 'out/arch-iris-vaapi-build')
    parser.add_argument('--cache', type=Path, default=WS / 'cache/iris-vaapi')
    parser.add_argument('--source-archive', type=Path)
    parser.add_argument('--sysroot', type=Path)
    parser.add_argument('--rootfs-tarball', type=Path, default=default_arch_tarball())
    parser.add_argument('--cross-file', type=Path)
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()

    lock = json.loads((INPUT / 'source.json').read_text())
    archive = fetch(
        lock['archive_url'],
        args.source_archive or (args.cache / f'qualcomm-iris-vaapi-{lock["commit"]}.tar.gz'),
        expected_sha256=lock['archive_sha256'],
    ).resolve()

    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    with (work / '.lock').open('w') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cross_mode = platform.machine() not in ('aarch64', 'arm64')
        cross_file = args.cross_file.resolve() if args.cross_file else None
        if cross_mode and cross_file is None:
            if args.sysroot:
                sysroot = args.sysroot.resolve()
            else:
                if not args.rootfs_tarball.is_file():
                    die(f'Arch Linux ARM tarball not found: {args.rootfs_tarball}')
                sysroot = prepare_arch_build_root(
                    work / 'sysroot', args.rootfs_tarball, VAAPI_ARCH_DEPS, log=work / 'sysroot.log'
                )
            cross_file = write_meson_cross_file(work / 'aarch64-arch.meson', sysroot)

        source = work / ('qualcomm-iris-vaapi-' + lock['commit'])
        if not source.exists():
            with tarfile.open(archive) as tar:
                epoch = min(m.mtime for m in tar.getmembers())
                tar.extractall(work, filter='data')
            (work / 'source-date-epoch').write_text(str(int(epoch)))
            for patch in lock['patches']:
                subprocess.run(
                    ['patch', '--batch', '--fuzz=0', '-p1', '-i', str(INPUT / patch)],
                    cwd=source,
                    check=True,
                )
        epoch = int((work / 'source-date-epoch').read_text().strip())

        build = work / 'build'
        if not (build / 'build.ninja').exists():
            cmd = ['meson', 'setup', str(build), str(source), '--prefix=/usr', '--libdir=lib', '--buildtype=release']
            if cross_file:
                cmd += ['--cross-file', str(cross_file)]
            subprocess.run(cmd, check=True)
        commands = json.loads((build / 'compile_commands.json').read_text())
        if not any(c['file'].endswith('/iris/gpu_copy.cc') for c in commands):
            die('EGL, GLES and GBM development dependencies are required in sysroot')
        subprocess.run(['meson', 'compile', '-C', str(build), '-j', str(args.jobs)], check=True)
        driver = build / 'src/v4l2_drv_video.so'
        elf = subprocess.check_output(['readelf', '-h', str(driver)], text=True)
        if 'AArch64' not in elf:
            die('Built driver is not AArch64 ELF')

        stage = work / 'stage'
        if stage.exists():
            shutil.rmtree(stage)
        # Arch Linux libva searches /usr/lib/dri/ (not Ubuntu multiarch dir)
        libdir = stage / 'usr/lib/dri'
        libdir.mkdir(parents=True)
        shutil.copy2(driver, libdir / driver.name)
        (libdir / driver.name).chmod(0o755)
        (libdir / 'msm_drv_video.so').symlink_to(driver.name)

        doc = stage / 'usr/share/doc/erhai-iris-vaapi'
        doc.mkdir(parents=True)
        for name in ('COPYING', 'COPYING.MIT', 'COPYING.LGPL', 'AUTHORS', 'CREDITS', 'source.json', 'README.md'):
            shutil.copy2(INPUT / name, doc / name)

        arch_ver = lock['version'].replace('-', '.')
        pkgver = f'{arch_ver}-1'
        pkg_file = output / f'erhai-iris-vaapi-{pkgver}-aarch64.pkg.tar.zst'
        build_pkg_tar_zst(
            stage,
            pkg_file,
            pkgname='erhai-iris-vaapi',
            pkgver=pkgver,
            pkgdesc='Qualcomm Iris stateful V4L2 VA-API video decoder driver',
            arch='aarch64',
            epoch=epoch,
            licenses=('MIT', 'LGPL-2.1-only'),
            depends=('glibc', 'gcc-libs', 'libva', 'libdrm', 'libglvnd', 'mesa'),
        )
        manifest = {
            'status': 'OFFLINE_CANDIDATE',
            'pkgver': pkgver,
            'driver_sha256': sha256_file(driver),
            'package': {'file': pkg_file.name, 'sha256': sha256_file(pkg_file)},
        }
        (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        print(json.dumps(manifest['package'], indent=2))


if __name__ == '__main__':
    main()
