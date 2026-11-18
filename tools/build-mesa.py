#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the pinned Adreno 830 Mesa package (erhai-mesa) for Arch Linux ARM + KDE.

Reuses the exact Mesa source archive and 6 patches pinned in
UPSTREAM_REPO/packaging/mesa/shared/mesa/source.json, builds with -O2 and
b_ndebug=true (plus GLVND enabled for KDE/Qt6 compatibility), and installs into
an isolated /opt/piano/mesa-26.2.6 prefix registered via ld.so.conf.d,
glvnd/egl_vendor.d, and vulkan/icd.d.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import tarfile

from lib.arch_buildroot import (
    default_arch_tarball,
    prepare_arch_build_root,
    write_meson_cross_file,
)
from lib.arch_pkg import build_pkg_tar_zst
from lib.arch_workspace import ARCH_REPO, WS, die, fetch, require_upstream, sha256_file

UPSTREAM = require_upstream()
MESA_SHARED = UPSTREAM / 'packaging/mesa/shared'
INPUTS = MESA_SHARED / 'mesa'

MESA_ARCH_DEPS = (
    'glibc',
    'libdrm',
    'libglvnd',
    'wayland',
    'wayland-protocols',
    'libx11',
    'libxcb',
    'libxext',
    'libxshmfence',
    'libxxf86vm',
    'libxrandr',
    'expat',
    'zlib',
    'zstd',
    'libdisplay-info',
)


def check_target_compile_commands(build_dir, cross_mode):
    """Verify every target C/C++ compile command uses -O2 and -DNDEBUG."""
    commands = json.loads((build_dir / 'compile_commands.json').read_text())
    checked = 0
    for command in commands:
        argv = command.get('arguments') or shlex.split(command['command'])
        if cross_mode and not any('aarch64' in word for word in argv[:5]):
            continue
        levels = [word for word in argv if word.startswith('-O')]
        if not levels or levels[-1] != '-O2' or '-DNDEBUG' not in argv:
            die(f'unexpected target compiler flags (-O2/-DNDEBUG required): {command["file"]}')
        checked += 1
    if not checked:
        die('no target compile commands found in compile_commands.json')
    return checked


def stage_arch_mesa_tree(mesa_stage, pkg_stage, lock):
    prefix = lock['prefix'].lstrip('/')
    src_tree = mesa_stage / prefix
    if not src_tree.is_dir():
        die(f'Mesa install missing expected prefix: {src_tree}')
    dst_tree = pkg_stage / prefix
    dst_tree.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_tree, dst_tree, symlinks=True)

    # Register library directory first in ldconfig
    ldconf = pkg_stage / 'etc/ld.so.conf.d/00-piano-mesa.conf'
    ldconf.parent.mkdir(parents=True, exist_ok=True)
    ldconf.write_text(lock['prefix'] + '/lib\n')
    ldconf.chmod(0o644)

    # Register Turnip Vulkan ICD before system ICDs
    icds = sorted((dst_tree / 'share/vulkan/icd.d').glob('*.json'))
    if len(icds) != 1:
        die(f'expected exactly one Turnip ICD under {dst_tree / "share/vulkan/icd.d"}, found {icds}')
    icd_data = json.loads(icds[0].read_text())
    icd_data['ICD']['library_path'] = lock['prefix'] + '/lib/libvulkan_freedreno.so'
    icd_dst = pkg_stage / 'usr/share/vulkan/icd.d/00_piano_freedreno.json'
    icd_dst.parent.mkdir(parents=True, exist_ok=True)
    icd_dst.write_text(json.dumps(icd_data, indent=4) + '\n')
    icd_dst.chmod(0o644)

    # Register GLVND EGL vendor JSON ahead of 50_mesa.json
    egl_dst = pkg_stage / 'usr/share/glvnd/egl_vendor.d/00_piano_mesa.json'
    egl_dst.parent.mkdir(parents=True, exist_ok=True)
    egl_json = {
        'file_format_version': '1.0.0',
        'ICD': {'library_path': lock['prefix'] + '/lib/libEGL_mesa.so.0'},
    }
    egl_dst.write_text(json.dumps(egl_json, indent=4) + '\n')
    egl_dst.chmod(0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=WS / 'out/arch-mesa-packages')
    parser.add_argument('--work', type=Path, default=WS / 'out/arch-mesa-build')
    parser.add_argument('--cache', type=Path, default=WS / 'cache/mesa')
    parser.add_argument('--source-archive', type=Path)
    parser.add_argument('--sysroot', type=Path, help='Existing Arch Linux ARM aarch64 sysroot')
    parser.add_argument('--rootfs-tarball', type=Path, default=default_arch_tarball())
    parser.add_argument('--cross-file', type=Path, help='Optional custom Meson cross file')
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 4)
    parser.add_argument('--configure-only', action='store_true')
    args = parser.parse_args()

    lock = json.loads((INPUTS / 'source.json').read_text())
    patches = [
        {'path': lock['patch'], 'sha256': lock['patch_sha256']},
        *lock.get('additional_patches', []),
    ]
    for patch in patches:
        if sha256_file(MESA_SHARED / patch['path']) != patch['sha256']:
            die('Mesa patch does not match source.json: ' + patch['path'])

    archive = fetch(
        lock['archive_url'],
        args.source_archive or (args.cache / lock['archive']),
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
        generated_cross = False
        if cross_mode and cross_file is None:
            if args.sysroot:
                sysroot = args.sysroot.resolve()
            else:
                if not args.rootfs_tarball.is_file():
                    die(
                        f'Arch Linux ARM tarball not found: {args.rootfs_tarball}; '
                        'pass --sysroot or run tools/prepare-inputs.py --desktop'
                    )
                sysroot = prepare_arch_build_root(
                    work / 'sysroot', args.rootfs_tarball, MESA_ARCH_DEPS, log=work / 'sysroot.log'
                )
            cross_file = write_meson_cross_file(
                work / 'aarch64-arch.meson',
                sysroot,
                extra_link_args=(f'-Wl,-rpath,{lock["prefix"]}/lib',),
            )
            generated_cross = True

        src = work / ('mesa-' + lock['version'])
        if not src.exists():
            with tarfile.open(archive) as tar:
                epoch = int(tar.getmember('mesa-' + lock['version'] + '/VERSION').mtime)
                tar.extractall(work, filter='data')
            (work / 'source-date-epoch').write_text(str(epoch))
            for patch in patches:
                subprocess.run(
                    ['patch', '-p1', '--batch', '--forward', '--fuzz=0', '-i', str(MESA_SHARED / patch['path'])],
                    cwd=src,
                    check=True,
                )
        epoch = int((work / 'source-date-epoch').read_text().strip())

        prefix = lock['prefix']
        flags = [
            f'--prefix={prefix}',
            '--libdir=lib',
            '--buildtype=release',
            '--optimization=2',
            '--wrap-mode=nofallback',
            '-Db_ndebug=true',
            '-Db_lto=false',
            '-Dgallium-drivers=freedreno,softpipe',
            '-Degl=enabled',
            '-Dgbm=enabled',
            '-Dgles1=disabled',
            '-Dgles2=enabled',
            '-Dglx=dri',
            '-Dglvnd=enabled',
            '-Dplatforms=wayland,x11',
            '-Dvulkan-drivers=freedreno',
            '-Dllvm=disabled',
            '-Dgallium-va=disabled',
            '-Dvideo-codecs=[]',
            '-Dvalgrind=disabled',
            '-Dbuild-tests=false',
            '-Dfreedreno-kmds=msm',
            '-Dlibunwind=disabled',
            '-Dlmsensors=disabled',
            '-Dspirv-tools=disabled',
            *(
                ()
                if generated_cross
                else (
                    f'-Dc_link_args=-Wl,-rpath,{prefix}/lib',
                    f'-Dcpp_link_args=-Wl,-rpath,{prefix}/lib',
                )
            ),
        ]
        env = dict(
            os.environ,
            SOURCE_DATE_EPOCH=str(epoch),
            PYTHONHASHSEED='0',
            CFLAGS=f'-ffile-prefix-map={src}=/mesa',
            CXXFLAGS=f'-ffile-prefix-map={src}=/mesa',
        )
        build = work / 'build'
        if not (build / 'build.ninja').exists():
            cmd = ['meson', 'setup', str(build), str(src), *flags]
            if cross_file:
                cmd += ['--cross-file', str(cross_file)]
            subprocess.run(cmd, env=env, check=True)

        machines = json.loads(subprocess.check_output(['meson', 'introspect', '--machines', str(build)], text=True))
        if machines['host']['cpu_family'] != 'aarch64':
            die('configured Mesa host machine must be aarch64')
        options = {
            opt['name']: opt['value']
            for opt in json.loads(subprocess.check_output(['meson', 'introspect', '--buildoptions', str(build)], text=True))
        }
        if options['optimization'] != '2' or options['b_ndebug'] != 'true':
            die('Mesa must be configured with -O2 and b_ndebug=true')
        checked = check_target_compile_commands(build, bool(cross_file))
        if args.configure_only:
            print(json.dumps({'status': 'CONFIGURED', 'checked_compile_commands': checked}, indent=2))
            return

        subprocess.run(['meson', 'compile', '-C', str(build), '-j', str(args.jobs)], env=env, check=True)
        mesa_stage = work / 'mesa-stage'
        if mesa_stage.exists():
            shutil.rmtree(mesa_stage)
        subprocess.run(
            ['meson', 'install', '-C', str(build), '--no-rebuild', '--destdir', str(mesa_stage)],
            env=env,
            check=True,
        )

        pkg_stage = work / 'pkg-stage'
        if pkg_stage.exists():
            shutil.rmtree(pkg_stage)
        stage_arch_mesa_tree(mesa_stage, pkg_stage, lock)

        doc = pkg_stage / 'usr/share/doc/erhai-mesa'
        doc.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / 'docs/license.rst', doc / 'LICENSE')

        rev = (UPSTREAM / 'packaging/erhai-mesa/VERSION').read_text().strip()
        pkgver = f'{lock["version"]}+erhai{rev}-1'
        pkg_file = output / f'erhai-mesa-{pkgver}-aarch64.pkg.tar.zst'
        install_script = (ARCH_REPO / 'packaging/install-scripts/erhai-mesa.install').read_text()
        build_pkg_tar_zst(
            pkg_stage,
            pkg_file,
            pkgname='erhai-mesa',
            pkgver=pkgver,
            pkgdesc='Patched Adreno 830 Freedreno and Turnip Mesa drivers for erhai (GLVND)',
            arch='aarch64',
            epoch=epoch,
            licenses=('MIT', 'BSD-3-Clause'),
            depends=('glibc', 'libdrm', 'libglvnd', 'wayland', 'libx11', 'libxcb', 'libxshmfence', 'expat', 'zlib', 'zstd', 'libdisplay-info'),
            provides=('vulkan-driver', 'vulkan-freedreno'),
            conflicts=('vulkan-freedreno',),
            install_script=install_script,
        )
        manifest = {
            'status': 'OFFLINE_CANDIDATE',
            'pkgver': pkgver,
            'mesa_version': lock['version'],
            'checked_compile_commands': checked,
            'package': {'file': pkg_file.name, 'sha256': sha256_file(pkg_file)},
        }
        (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        print(json.dumps(manifest['package'], indent=2))


if __name__ == '__main__':
    main()
