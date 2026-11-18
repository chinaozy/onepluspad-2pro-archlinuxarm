#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare pinned upstream hardware/boot inputs and optional Arch Linux ARM rootfs."""
import argparse
from pathlib import Path
import shutil
import tarfile
import urllib.request

from lib.arch_workspace import (
    ARCH_REPO,
    WS,
    die,
    extract_deb_member,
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
    args = parser.parse_args()
    upstream = require_upstream()
    prepare_stock(upstream)
    prepare_tools(upstream)
    if args.desktop:
        prepare_arch_rootfs(args.mirror_url)
    print('Inputs ready.')


if __name__ == '__main__':
    main()
