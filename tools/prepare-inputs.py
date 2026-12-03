#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare pinned upstream hardware/boot inputs and optional Arch Linux ARM rootfs."""
import argparse
from pathlib import Path
import shutil
import tarfile
import tempfile
import urllib.request

from lib.arch_workspace import (
    ARCH_REPO,
    WS,
    die,
    extract_deb_member,
    extract_deb_tree,
    fetch,
    md5_file,
    read_json,
    require_upstream,
    sha256_file,
)


def verify_sha256(path, expected):
    if not path.is_file() or sha256_file(path) != expected:
        die(f'Input does not match its manifest: {path}')


def prepare_tools(upstream):
    inputs = read_json(upstream / 'kernel/source.json')['tool_inputs']
    cache = WS / 'cache'
    tools = cache / 'tools'
    tools.mkdir(parents=True, exist_ok=True)
    for name in ('busybox-arm64', 'mkbootimg.py', 'avbtool.py'):
        spec = inputs[name]
        if 'bundled_archive' in spec:
            archive = upstream / spec['bundled_archive']
            verify_sha256(archive, spec['archive_sha256'])
        else:
            archive = fetch(
                spec['url'],
                cache / 'downloads' / spec['archive'],
                expected_sha256=spec['archive_sha256'],
            )
        target = WS / spec['destination']
        if name == 'busybox-arm64':
            extract_deb_member(archive, spec['archive_path'], target)
        else:
            with tarfile.open(archive) as source:
                if name == 'mkbootimg.py':
                    source.extractall(tools, filter='data')
                else:
                    target.write_bytes(source.extractfile(spec['archive_path']).read())
        target.chmod(0o755)
        verify_sha256(target, spec['sha256'])
        print(f'Prepared {target.relative_to(WS)}', flush=True)

    audio = read_json(upstream / 'packaging/audio/source.json')
    archive = upstream / audio['bundled_archive']
    verify_sha256(archive, audio['sha256'])
    shutil.copyfile(archive, cache / audio['archive'])
    print(f'Prepared cache/{audio["archive"]}', flush=True)


def prepare_stock(upstream):
    directory = upstream / 'packaging/boot-reference'
    spec = read_json(directory / 'source.json')
    archive = directory / spec['archive']
    verify_sha256(archive, spec['archive_sha256'])
    destination = WS / spec['destination']
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as source:
        for entry in spec['files']:
            path = destination / entry['path']
            if path.is_file() and sha256_file(path) == entry['sha256']:
                continue
            source.extract(entry['path'], destination, filter='data')
            verify_sha256(path, entry['sha256'])
    print(f'Prepared stock build inputs for {spec["release"]}', flush=True)


def _rust_pinned_targets(rust_root):
    return {
        'RUSTC': rust_root / 'bin/rustc',
        'BINDGEN': rust_root / 'bin/bindgen',
        'LIBCLANG_PATH/libclang.so.1': rust_root / 'usr/lib/llvm-18/lib/libclang.so.1',
        'RUST_LIB_SRC/core/src/lib.rs': rust_root / 'rust-src/library/core/src/lib.rs',
    }


def _copy_tree_contents(src_dir, dst_dir):
    for item in Path(src_dir).iterdir():
        target = Path(dst_dir) / item.name
        if item.is_dir():
            shutil.copytree(item, target, symlinks=True, dirs_exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target, follow_symlinks=False)


def prepare_rust_toolchain(upstream):
    lock = read_json(upstream / 'kernel/rust-toolchain.json')
    rust_root = WS / 'cache/tools/rust-toolchain'
    pinned = _rust_pinned_targets(rust_root)
    if all(p.is_file() and sha256_file(p) == lock['files'][k] for k, p in pinned.items()):
        print(f'Prepared {rust_root.relative_to(WS)}', flush=True)
        return

    downloads = WS / 'cache/downloads'
    downloads.mkdir(parents=True, exist_ok=True)
    archives = {}
    for entry in lock['archives']:
        name = entry['file']
        alt = downloads / name.replace('%3a', ':')
        target = alt if alt.is_file() and sha256_file(alt) == entry['sha256'] else downloads / name
        archives[name] = fetch(entry['url'], target, expected_sha256=entry['sha256'])

    if rust_root.exists():
        shutil.rmtree(rust_root)
    rust_root.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix='rust-toolchain.', dir=WS / 'cache/tools') as tmp:
        tmp_dir = Path(tmp)
        for name, archive in archives.items():
            if name.endswith('.deb'):
                extract_deb_tree(archive, rust_root)
            elif name.startswith('rustc-'):
                with tarfile.open(archive) as tar:
                    tar.extractall(tmp_dir, filter='data')
                comp = next(tmp_dir.glob('rustc-*/rustc'))
                _copy_tree_contents(comp, rust_root)
            elif name.startswith('rust-std-'):
                with tarfile.open(archive) as tar:
                    tar.extractall(tmp_dir, filter='data')
                comp = next(tmp_dir.glob('rust-std-*/rust-std-*'))
                _copy_tree_contents(comp, rust_root)
            elif name.startswith('rust-src-'):
                with tarfile.open(archive) as tar:
                    tar.extractall(tmp_dir, filter='data')
                src_lib = next(tmp_dir.glob('rust-src-*/rust-src/lib/rustlib/src/rust/library'))
                dest_lib = rust_root / 'rust-src/library'
                dest_lib.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src_lib, dest_lib, symlinks=True)
            elif name.startswith('bindgen-cli-'):
                with tarfile.open(archive) as tar:
                    tar.extractall(tmp_dir, filter='data')
                bindgen_bin = next(tmp_dir.glob('bindgen-cli-*/bindgen'))
                (rust_root / 'bin').mkdir(parents=True, exist_ok=True)
                dest_bin = rust_root / 'bin/bindgen'
                shutil.copy2(bindgen_bin, dest_bin)
                dest_bin.chmod(0o755)

    llvm_lib = rust_root / 'usr/lib/llvm-18/lib'
    libclang_link = llvm_lib / 'libclang.so.1'
    if not libclang_link.exists():
        libclang_link.symlink_to('libclang-18.so.18')

    x86_lib = rust_root / 'usr/lib/x86_64-linux-gnu'
    x86_lib.mkdir(parents=True, exist_ok=True)
    libedit_compat = x86_lib / 'libedit.so.2'
    if not libedit_compat.exists() and Path('/usr/lib/libedit.so.0').exists() and not Path('/usr/lib/libedit.so.2').exists():
        libedit_compat.symlink_to('/usr/lib/libedit.so.0')

    if not Path('/usr/lib/libxml2.so.2').exists() and not (x86_lib / 'libxml2.so.2').exists():
        cached_xml2 = sorted(downloads.glob('libxml2_*.deb'))
        if cached_xml2:
            extract_deb_tree(cached_xml2[0], rust_root)
        else:
            print(
                'note: /usr/lib/libxml2.so.2 not found; on Arch Linux install libxml2-legacy '
                '(sudo pacman -S libxml2-legacy) for LLVM 18 / bindgen',
                flush=True,
            )

    for key, path in _rust_pinned_targets(rust_root).items():
        verify_sha256(path, lock['files'][key])
    print(f'Prepared {rust_root.relative_to(WS)}', flush=True)


def prepare_arch_rootfs(mirror_url=None):
    spec = read_json(ARCH_REPO / 'packaging/arch-desktop/source.json')['rootfs_tarball']
    directory = WS / 'cache/archlinuxarm'
    directory.mkdir(parents=True, exist_ok=True)
    url = mirror_url or spec['url']
    md5_url = (mirror_url + '.md5') if mirror_url else spec['md5_url']
    print(f'  fetching {md5_url}', flush=True)
    with urllib.request.urlopen(md5_url, timeout=60) as resp:
        md5_line = resp.read().decode().strip()
    expected_md5 = md5_line.split()[0]
    target = fetch(url, directory / spec['file'], expected_md5=expected_md5)
    if md5_file(target) != expected_md5:
        die(f'{target} MD5 mismatch against {md5_url}')
    (directory / (spec['file'] + '.md5')).write_text(md5_line + '\n')
    print(f'Arch Linux ARM rootfs ready: {target}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--desktop',
        '--arch-rootfs',
        action='store_true',
        dest='desktop',
        help='Also download ArchLinuxARM-aarch64-latest.tar.gz and verify its MD5',
    )
    parser.add_argument(
        '--mirror-url',
        help='Override ArchLinuxARM-aarch64-latest.tar.gz URL',
    )
    parser.add_argument(
        '--skip-rust-toolchain',
        action='store_true',
        help='Skip preparing the pinned Rust kernel toolchain',
    )
    args = parser.parse_args()
    upstream = require_upstream()
    prepare_stock(upstream)
    prepare_tools(upstream)
    if not args.skip_rust_toolchain:
        prepare_rust_toolchain(upstream)
    if args.desktop:
        prepare_arch_rootfs(args.mirror_url)
    print('Inputs ready.')


if __name__ == '__main__':
    main()
