#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Shared workspace, upstream resolution, hashing and container helpers."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request

ARCH_REPO = Path(__file__).resolve().parents[2]
_DEFAULT_UPSTREAM = ARCH_REPO.parent / 'onepluspad-2pro-mainline'
UPSTREAM_REPO = Path(os.environ.get('ERHAI_UPSTREAM', str(_DEFAULT_UPSTREAM))).resolve()
WS = Path(os.environ.get('ERHAI_WORKSPACE', str(ARCH_REPO))).resolve()
HOST_CA = Path('/etc/ssl/certs/ca-certificates.crt')
CHROOT_PATH = '/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/sbin:/sbin:/bin'


def die(message):
    raise SystemExit(f'erhai-arch: {message}')


def require_upstream():
    """Ensure the sibling upstream onepluspad-2pro-mainline repository exists."""
    required = (
        UPSTREAM_REPO / 'kernel/source.json',
        UPSTREAM_REPO / 'packaging/firmware-manifest.json',
        UPSTREAM_REPO / 'packaging/audio/source.json',
    )
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        die(
            f'Upstream repository not found or incomplete at {UPSTREAM_REPO}. '
            f'Set ERHAI_UPSTREAM to your onepluspad-2pro-mainline checkout. Missing: {", ".join(missing)}'
        )
    return UPSTREAM_REPO


def resolve_input(rel_path):
    """Find an input file or dir under WS first, then UPSTREAM_REPO."""
    for base in (WS, UPSTREAM_REPO):
        candidate = base / rel_path
        if candidate.exists():
            return candidate
    return WS / rel_path


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def md5_file(path):
    digest = hashlib.md5()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(url, target, expected_sha256=None, expected_md5=None):
    """Download once into cache and verify hash if provided."""
    target = Path(target)
    if target.is_file():
        if expected_sha256 and sha256_file(target) == expected_sha256:
            return target
        if expected_md5 and md5_file(target) == expected_md5:
            return target
        if not expected_sha256 and not expected_md5:
            return target
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f'  fetching {url}', flush=True)
    partial = target.with_name(target.name + '.part')
    with urllib.request.urlopen(url, timeout=180) as response, open(partial, 'wb') as out:
        shutil.copyfileobj(response, out)
    if expected_sha256 and sha256_file(partial) != expected_sha256:
        partial.unlink()
        die(f'{url} does not match expected SHA-256 {expected_sha256}')
    if expected_md5 and md5_file(partial) != expected_md5:
        partial.unlink()
        die(f'{url} does not match expected MD5 {expected_md5}')
    partial.rename(target)
    return target


def run(command, **kwargs):
    return subprocess.run(list(map(str, command)), check=True, **kwargs)


def detect_container_runtime(preferred=None):
    """Return ('podman'|'docker', binary_path) or raise."""
    order = (preferred,) if preferred else ('podman', 'docker')
    for name in order:
        path = shutil.which(name)
        if path:
            return name, path
    die('Container runtime (podman or docker) is required')


def has_arm64_binfmt():
    return any(
        Path('/proc/sys/fs/binfmt_misc', name).is_file()
        for name in ('qemu-aarch64', 'qemu-aarch64-static')
    )


def extract_deb_member(deb_path, member_path, target_path):
    """Extract a single file from a .deb archive without requiring dpkg-deb."""
    target_path = Path(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    member = member_path.lstrip('./')
    if shutil.which('dpkg-deb'):
        data = subprocess.check_output(['dpkg-deb', '--fsys-tarfile', str(deb_path)])
        import io
        import tarfile
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as tar:
            for entry in tar:
                if entry.name.lstrip('./') == member:
                    extracted = tar.extractfile(entry)
                    if extracted is None:
                        die(f'{deb_path}: {member} is not a regular file')
                    target_path.write_bytes(extracted.read())
                    return target_path
        die(f'{deb_path}: member {member} not found')

    if shutil.which('bsdtar') is None:
        die('bsdtar (libarchive) or dpkg-deb is required to extract .deb inputs')
    # A Debian .deb is an ar archive containing debian-binary, control.tar.*, data.tar.*
    listing = subprocess.check_output(['bsdtar', '-tf', str(deb_path)], text=True).splitlines()
    data_member = next((m for m in listing if m.startswith('data.tar')), None)
    if not data_member:
        die(f'{deb_path}: missing data.tar.* payload')
    data_blob = subprocess.check_output(['bsdtar', '-xOf', str(deb_path), data_member])
    # Stream data.tar.* into bsdtar to extract the requested file
    for candidate in (member, './' + member):
        proc = subprocess.run(
            ['bsdtar', '-xOf', '-', candidate],
            input=data_blob,
            capture_output=True,
        )
        if proc.returncode == 0:
            target_path.write_bytes(proc.stdout)
            return target_path
    die(f'{deb_path}: member {member} not found inside {data_member}')


def extract_deb_tree(deb_path, dest_dir):
    """Extract an entire .deb payload into dest_dir using dpkg-deb or bsdtar fallback."""
    deb_path = Path(deb_path)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    if shutil.which('dpkg-deb'):
        subprocess.run(['dpkg-deb', '-x', str(deb_path), str(dest_dir)], check=True)
        return dest_dir
    if shutil.which('bsdtar') is None:
        die('dpkg-deb or bsdtar is required to extract deb packages')
    listing = subprocess.check_output(['bsdtar', '-tf', str(deb_path)], text=True).splitlines()
    data_member = next((m for m in listing if m.startswith('data.tar')), None)
    if not data_member:
        die(f'{deb_path}: missing data.tar.* payload')
    p1 = subprocess.Popen(['bsdtar', '-xOf', str(deb_path), data_member], stdout=subprocess.PIPE)
    p2 = subprocess.Popen(['bsdtar', '-xf', '-', '-C', str(dest_dir)], stdin=p1.stdout)
    p1.stdout.close()
    p2.communicate()
    if p1.wait() != 0 or p2.returncode != 0:
        die(f'Failed to extract {deb_path} with bsdtar')
    return dest_dir


def git_source_epoch(repo_dir=None):
    if 'SOURCE_DATE_EPOCH' in os.environ:
        return os.environ['SOURCE_DATE_EPOCH']
    for candidate in (repo_dir, ARCH_REPO, UPSTREAM_REPO):
        if candidate and (Path(candidate) / '.git').exists():
            proc = subprocess.run(
                ['git', '-C', str(candidate), 'show', '-s', '--format=%ct', 'HEAD'],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return proc.stdout.strip()
    return '1'


def read_json(path):
    return json.loads(Path(path).read_text())
