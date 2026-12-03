#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Install Arch Linux ARM + KDE onto an OPD2413 with an existing dual-boot layout.

Delegates device checks, Android backups, flashing and recovery to upstream's
verified Installer while using Arch-compatible host image staging (unshare/podman/docker).
"""
import argparse
from contextlib import ExitStack
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

from lib.arch_workspace import ARCH_REPO, detect_container_runtime, require_upstream, sha256_file

_TOOLS_DIR = str(Path(__file__).resolve().parent)
if sys.path[0] != _TOOLS_DIR:
    sys.path.insert(0, _TOOLS_DIR)
from lib.install_tools import ext2simg  # noqa: E402

UPSTREAM = require_upstream()
sys.path.insert(0, str(UPSTREAM / 'tools'))
import install as upstream_install  # noqa: E402


class ArchInstaller(upstream_install.Installer):
    def prepare(self):
        plan = self.load_backup()
        upstream_install.check_firmware(plan)
        upstream_install.check_linux_layout(plan)
        converter, converter_record = ext2simg()
        if not self.args.rootfs:
            raise RuntimeError('--rootfs is required for prepare')
        rootfs = self.args.rootfs.resolve()
        manifest = json.loads(rootfs.with_name('manifest.json').read_text())
        if sha256_file(rootfs) != manifest['rootfs_sha256']:
            raise RuntimeError('Root filesystem does not match its build manifest')
        identity = {
            'project_version': (ARCH_REPO / 'packaging/VERSION').read_text().strip(),
            'serial': self.args.serial,
            'rootfs_sha256': manifest['rootfs_sha256'],
            'prepared_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'partition_layout': 'existing linux_rootfs and linux_data; GPT unchanged',
        }
        marker = self.work / 'installation.json'
        if self.args.resume_prepare:
            staged = json.loads(marker.read_text())
            if any(staged[k] != identity[k] for k in ('serial', 'rootfs_sha256', 'project_version')):
                raise RuntimeError('Staged root belongs to different installation inputs')
        else:
            marker.write_text(json.dumps(identity, indent=2) + '\n')

        completed = self.work / 'filesystems-ready.json'
        runner_used = 'native'
        if self.args.resume_prepare and completed.exists():
            if json.loads(completed.read_text()) != json.loads(marker.read_text()):
                raise RuntimeError('Prepared filesystems belong to different installation inputs')
        else:
            prepare_script = ARCH_REPO / 'tools/lib/install-images.sh'
            root_bytes = str(plan['partitions']['linux_rootfs']['bytes'])
            home_bytes = str(plan['partitions']['linux_data']['bytes'])
            if shutil.which('unsquashfs') and shutil.which('mke2fs') and shutil.which('e2fsck'):
                if shutil.which('podman'):
                    runner_used = 'podman-unshare'
                    unshare_cmd = ['podman', 'unshare']
                else:
                    runner_used = 'native-unshare'
                    unshare_cmd = ['unshare', '--map-root-user']
                # Run unprivileged inside user namespace so unsquashfs preserves root uid/gid mapping.
                cmd = [
                    *unshare_cmd,
                    '/usr/bin/env',
                    f'WORK_DIR={self.work}',
                    f'INPUT_FILE={rootfs}',
                    '/bin/bash',
                    str(prepare_script),
                    root_bytes,
                    home_bytes,
                    '',
                    str(self.args.test_recovery),
                    str(int(self.args.resume_prepare)),
                ]
                self.run(cmd, 1800)
            else:
                mode, runtime = detect_container_runtime()
                runner_used = mode
                container = 'erhai-install-' + uuid.uuid4().hex[:12]
                image = 'docker.io/library/archlinux:latest'
                try:
                    self.run(
                        [
                            runtime,
                            'run',
                            '--rm',
                            '--name',
                            container,
                            '--cap-add',
                            'SYS_ADMIN',
                            '-v',
                            f'{self.work}:/work',
                            '-v',
                            f'{rootfs}:/input/rootfs.squashfs:ro',
                            '-v',
                            f'{prepare_script}:/prepare:ro',
                            image,
                            'bash',
                            '-euo',
                            'pipefail',
                            '-c',
                            'pacman -Sy --noconfirm squashfs-tools e2fsprogs python && '
                            f'exec bash /prepare {root_bytes} {home_bytes} {os.getuid()}:{os.getgid()} {self.args.test_recovery} {int(self.args.resume_prepare)}',
                        ],
                        1800,
                    )
                except BaseException:
                    subprocess.run([runtime, 'rm', '-f', container], capture_output=True)
                    raise

        result = {
            'serial': self.args.serial,
            'rootfs_sha256': manifest['rootfs_sha256'],
            'runner': runner_used,
            'images': {},
            'sparse_converter': converter_record,
            'test_recovery_seconds': self.args.test_recovery,
        }
        for name in ('linux_rootfs', 'linux_data'):
            path = self.work / 'images' / (name + '.img')
            raw = path.with_suffix('.raw')
            digest = self.convert_sparse(converter, raw, path)
            if upstream_install.sparse_size(path) != plan['partitions'][name]['bytes']:
                raise RuntimeError('Sparse image geometry differs from the target')
            result['images'][name] = {
                'bytes': path.stat().st_size,
                'sha256': digest,
                'partition_bytes': upstream_install.sparse_size(path),
            }
        result['linux_sha256'] = dict(
            (line.split()[1].removesuffix('.img'), line.split()[0])
            for line in (self.work / 'ubuntu-SHA256SUMS').read_text().splitlines()
        )
        result['ubuntu_sha256'] = result['linux_sha256']
        (self.work / 'prepared.json').write_text(json.dumps(result, indent=2) + '\n')
        for name in ('linux_rootfs', 'linux_data'):
            (self.work / 'images' / (name + '.raw')).unlink()
        print('Private installation images prepared; no tablet partition written', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--rootfs', type=Path)
    parser.add_argument(
        '--phase',
        choices=('check-device', 'backup', 'prepare', 'install', 'restore-android'),
        required=True,
    )
    parser.add_argument('--erase-linux', action='store_true')
    parser.add_argument('--resume-prepare', action='store_true')
    parser.add_argument('--test-recovery', type=int, default=0)
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.serial):
        parser.error('Invalid device serial')
    if args.test_recovery and not 300 <= args.test_recovery <= 1800:
        parser.error('--test-recovery must be 300-1800 seconds')
    os.umask(0o077)
    installer = ArchInstaller(args)
    with ExitStack() as locks:
        locks.enter_context(installer.log)
        lock = locks.enter_context((installer.work / '.lock').open('w'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.phase != 'prepare':
            runtime = Path(os.environ.get('XDG_RUNTIME_DIR', tempfile.gettempdir()))
            directory = runtime / f'erhai-device-locks-{os.getuid()}'
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            device_lock = locks.enter_context((directory / (args.serial + '.lock')).open('w'))
            fcntl.flock(device_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            getattr(installer, args.phase.replace('-', '_'))()
        except Exception as error:
            (installer.work / 'failure.json').write_text(
                json.dumps(
                    {'phase': args.phase, 'error': str(error), 'time': datetime.datetime.now(datetime.timezone.utc).isoformat()},
                    indent=2,
                )
                + '\n'
            )
            raise


if __name__ == '__main__':
    main()
