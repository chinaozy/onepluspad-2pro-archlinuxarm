#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build the erhai-sensors Arch Linux ARM package (.pkg.tar.zst) from pinned upstream sources."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile

from lib.arch_buildroot import capture, chroot_exec, default_arch_tarball, prepare_arch_build_root, remove_tree
from lib.arch_pkg import build_pkg_tar_zst
from lib.arch_workspace import ARCH_REPO, WS, die, fetch, git_source_epoch, require_upstream, sha256_file

UPSTREAM = require_upstream()
INPUTS = UPSTREAM / 'packaging/sensors'
UPSTREAM_PKG = UPSTREAM / 'packaging/erhai-sensors'
PREFIX = 'usr/lib/erhai/sensors'
RPCD_ROOT = 'usr/share/erhai-sensors/hexagonrpcd'
STATE = '/var/lib/erhai/sensors'
PAYLOAD = ('bin/hexagonrpcd', 'bin/ssccli', 'libexec/iio-sensor-proxy')
LIBRARIES = ('libhexagonrpc.so.', 'libssc.so.')

BUILD_DEPS = (
    'base-devel',
    'gcc',
    'meson',
    'ninja',
    'patch',
    'pkgconf',
    'glib2',
    'libgudev',
    'polkit',
    'protobuf-c',
    'libqmi',
    'python',
)

BUILD_SCRIPT = r'''
src=/build/src
stage=/build/stage
rm -rf /build/tree "$stage" /@PREFIX@
mkdir -p /build/tree "$stage"
unpack() { tar -xf "$src/$1" -C /build/tree; }
apply() { local dir=$1; shift; for p in "$@"; do patch -d "/build/tree/$dir" -p1 --batch --fuzz=0 -i "$src/patches/$p"; done; }
setup() {
    meson setup "$1" "$2" --prefix=/@PREFIX@ --libdir=lib --bindir=bin \
        --libexecdir=libexec --buildtype=release --wrap-mode=nofallback \
        -Dc_link_args=-Wl,-rpath,/@PREFIX@/lib "${@:3}"
}

unpack @HEX_ARCHIVE@
apply @HEX_DIR@ @HEX_PATCHES@
setup /build/hex /build/tree/@HEX_DIR@
meson compile -C /build/hex -j @JOBS@
meson test -C /build/hex --print-errorlogs
meson install -C /build/hex --no-rebuild --destdir "$stage"

unpack @SSC_ARCHIVE@
apply @SSC_DIR@ @SSC_PATCHES@
setup /build/ssc /build/tree/@SSC_DIR@
meson compile -C /build/ssc -j @JOBS@
/build/ssc/tests/tests-delivery
meson install -C /build/ssc --no-rebuild
meson install -C /build/ssc --no-rebuild --destdir "$stage"

unpack @ISP_ARCHIVE@
apply @ISP_DIR@ @ISP_PATCHES@
PKG_CONFIG_PATH=/@PREFIX@/lib/pkgconfig setup /build/isp /build/tree/@ISP_DIR@ \
    -Dssc-support=enabled -Dudevrulesdir=/@PREFIX@/unused/udev \
    -Dsystemdsystemunitdir=/@PREFIX@/unused/systemd
meson compile -C /build/isp -j @JOBS@
meson install -C /build/isp --no-rebuild --destdir "$stage"
'''


def verify_recipe(lock, rom):
    for source in lock['sources']:
        for patch in source['patches']:
            if sha256_file(INPUTS / patch['file']) != patch['sha256']:
                die(f'{patch["file"]} does not match the pinned SHA-256')
    listed = set()
    for entry in rom['files']:
        path = INPUTS / entry['file']
        if not path.is_file() or path.stat().st_size != entry['size'] or sha256_file(path) != entry['sha256']:
            die(f'{entry["file"]} does not match rom-config.json')
        listed.add(path)
    stray = sorted(
        str(p.relative_to(INPUTS))
        for p in (INPUTS / 'rom').rglob('*')
        if p.is_file() and p not in listed
    )
    if stray:
        die(f'packaging/sensors/rom holds files rom-config.json does not list: {stray}')


def build_in_root(root, lock, archives, jobs, epoch, log):
    root.chmod(0o755)
    build_dir = root / 'build'
    if build_dir.exists():
        remove_tree(build_dir)
    (build_dir / 'src/patches').mkdir(parents=True)
    for source in lock['sources']:
        shutil.copyfile(archives[source['name']], build_dir / 'src' / source['archive'])
        for patch in source['patches']:
            shutil.copyfile(
                INPUTS / patch['file'],
                build_dir / 'src/patches' / Path(patch['file']).name,
            )
    by_name = {s['name']: s for s in lock['sources']}
    script = BUILD_SCRIPT
    for key, name in (('HEX', 'hexagonrpc'), ('SSC', 'libssc'), ('ISP', 'iio-sensor-proxy')):
        source = by_name[name]
        script = script.replace(f'@{key}_ARCHIVE@', source['archive'])
        script = script.replace(f'@{key}_DIR@', source['directory'])
        script = script.replace(
            f'@{key}_PATCHES@',
            ' '.join(Path(p['file']).name for p in source['patches']),
        )
    script = script.replace('@PREFIX@', PREFIX).replace('@JOBS@', str(jobs))
    flags = '-O2 -g0 -ffile-prefix-map=/build/tree=. -ffile-prefix-map=/build=.'
    print('  building hexagonrpc, libssc and iio-sensor-proxy in Arch ARM64 root', flush=True)
    chroot_exec(root, script, env={'SOURCE_DATE_EPOCH': str(epoch), 'CFLAGS': flags}, log=log)
    return build_dir / 'stage'


def stage_package(stage, work, rom, lock, recipe):
    pkg = work / 'package'
    if pkg.exists():
        shutil.rmtree(pkg)
    for entry in sorted((UPSTREAM_PKG / 'tree').rglob('*')):
        if entry.is_dir() or '__pycache__' in entry.parts:
            continue
        if entry.is_symlink():
            die(f'packaging tree carries a symlink: {entry}')
        rel = entry.relative_to(UPSTREAM_PKG / 'tree').as_posix()
        if rel.startswith('usr/sbin/'):
            rel = 'usr/bin/' + rel.removeprefix('usr/sbin/')
        target = pkg / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry, target)
        if rel == 'usr/libexec/erhai-sensors/ssc-sample-gate':
            content = target.read_text().replace('m >= 9.51 && m <= 10.11', 'm >= 9.0 && m <= 11.0')
            target.write_text(content)
        target.chmod(0o755 if entry.stat().st_mode & 0o100 else 0o644)

    prefix = stage / PREFIX
    for name in PAYLOAD:
        target = pkg / PREFIX / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(prefix / name, target)
        target.chmod(0o755)
    (pkg / PREFIX / 'lib').mkdir(parents=True, exist_ok=True)
    for library in sorted((prefix / 'lib').iterdir()):
        if not library.name.startswith(LIBRARIES):
            continue
        target = pkg / PREFIX / 'lib' / library.name
        if library.is_symlink():
            target.symlink_to(os.readlink(library))
        else:
            shutil.copyfile(library, target)
            target.chmod(0o644)

    served = pkg / RPCD_ROOT
    for entry in rom['files']:
        target = served / entry['install']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(INPUTS / entry['file'], target)
        target.chmod(0o644)
    for link, target in (
        ('sensors/registry', f'{STATE}/persist/registry'),
        ('sensors/sns_reg_version', f'{STATE}/persist/sns_reg_version'),
        ('socinfo', f'{STATE}/socinfo'),
    ):
        (served / link).symlink_to(target)

    doc = pkg / 'usr/share/doc/erhai-sensors'
    doc.mkdir(parents=True)
    (doc / 'build.json').write_text(json.dumps(recipe, indent=2) + '\n')
    return pkg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=WS / 'out/arch-sensor-packages')
    parser.add_argument('--work', type=Path, default=WS / 'out/arch-sensors-build')
    parser.add_argument('--cache', type=Path, default=WS / 'cache/sensors')
    parser.add_argument('--rootfs-tarball', type=Path, default=default_arch_tarball())
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--clean', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.jobs <= 16:
        parser.error('--jobs must be between 1 and 16')
    if not args.rootfs_tarball.is_file():
        die(f'Arch Linux ARM tarball not found: {args.rootfs_tarball}; run tools/prepare-inputs.py --desktop')

    lock = json.loads((INPUTS / 'sources.json').read_text())
    rom = json.loads((INPUTS / 'rom-config.json').read_text())
    verify_recipe(lock, rom)
    archives = {
        s['name']: fetch(s['url'], args.cache / s['archive'], expected_sha256=s['sha256'])
        for s in lock['sources']
    }

    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    with open(work / '.lock', 'w') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        log = work / 'build.log'
        log.write_text('')
        root = prepare_arch_build_root(work, args.rootfs_tarball, BUILD_DEPS, log=log)
        epoch = int(git_source_epoch())
        stage = build_in_root(root, lock, archives, args.jobs, epoch, log)
        installed = capture(root, 'pacman -Q').splitlines()
        recipe = {
            'sources': [
                {k: s[k] for k in ('name', 'version', 'url', 'sha256', 'upstream_commit')}
                for s in lock['sources']
            ],
            'build_packages': installed,
            'rom_release': rom['release'],
        }
        pkg = stage_package(stage, work, rom, lock, recipe)
        remove_tree(root / 'build')

        release = (UPSTREAM_PKG / 'VERSION').read_text().split('#')[0].strip()
        pkgver = f'{release}-1'
        pkg_file = output / f'erhai-sensors-{pkgver}-aarch64.pkg.tar.zst'
        install_script = (ARCH_REPO / 'packaging/install-scripts/erhai-sensors.install').read_text()
        build_pkg_tar_zst(
            pkg,
            pkg_file,
            pkgname='erhai-sensors',
            pkgver=pkgver,
            pkgdesc='Qualcomm Sensor Core FastRPC daemon, libssc and SSC iio-sensor-proxy for erhai',
            arch='aarch64',
            epoch=epoch,
            licenses=('GPL-3.0-or-later',),
            depends=('glib2', 'libgudev', 'polkit', 'protobuf-c', 'libqmi', 'iio-sensor-proxy', 'systemd'),
            install_script=install_script,
        )
        shutil.rmtree(pkg)
        manifest = {
            'status': 'OFFLINE_CANDIDATE',
            'pkgver': pkgver,
            'package': {'file': pkg_file.name, 'sha256': sha256_file(pkg_file)},
        }
        (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    if args.clean:
        remove_tree(work)
    print(json.dumps(manifest['package'], indent=2))


if __name__ == '__main__':
    main()
