#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare dual-boot GPT layout on OPD2413 (256 GB or 512 GB) from RAM desktop.

Adapts upstream's 512 GB dual-boot partitioning flow to also support the 256 GB
OPD2413 stock UFS partition layout while keeping all upstream safety gates.
Print the plan and save a GPT backup by default; applying the plan destroys
Android userdata and requires explicit --erase-android.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess

GIB = 1024 ** 3
SECTOR = 4096
ALIGNMENT_BYTES = 8 * 1024 ** 2
STOCK_USERDATA_START = 3617586
DEFAULT_DISK = '/dev/sda'

MIN_CUSTOM_ANDROID_GIB = 16
MIN_CUSTOM_ROOT_GIB = 24
MIN_CUSTOM_DATA_GIB = 8

DISK_PROFILES = (
    {
        'name': '512gb',
        'label': '512 GB',
        'min_disk_gib': 450,
        'max_disk_gib': 512,
        'android_gib': 200,
        'root_gib': 60,
        'min_data_gib': 128,
    },
    {
        'name': '256gb',
        'label': '256 GB',
        'min_disk_gib': 220,
        'max_disk_gib': 256,
        'android_gib': 100,
        'root_gib': 40,
        'min_data_gib': 48,
    },
)


def run(*args):
    """Run a host/device command under the C locale and return combined output."""
    return subprocess.check_output(
        args,
        text=True,
        stderr=subprocess.STDOUT,
        timeout=30,
        env={**os.environ, 'LC_ALL': 'C'},
    )


def resolve_userdata_disk():
    """Resolve the physical UFS block device carrying the userdata partition."""
    by_partlabel = Path('/dev/disk/by-partlabel/userdata')
    if by_partlabel.exists():
        match = re.fullmatch(r'(/dev/sd[a-z]+)\d+', str(by_partlabel.resolve()))
        if match:
            return match[1]
    for uevent in sorted(Path('/sys/class/block').glob('sd*[0-9]/uevent')):
        if 'PARTNAME=userdata' in uevent.read_text(errors='ignore').splitlines():
            match = re.fullmatch(r'(sd[a-z]+)\d+', uevent.parent.name)
            if match:
                return '/dev/' + match[1]
    return DEFAULT_DISK


def detect_disk_profile(disk_bytes):
    """Select the supported OPD2413 storage SKU profile from disk byte size."""
    for profile in DISK_PROFILES:
        if profile['min_disk_gib'] * GIB <= disk_bytes <= profile['max_disk_gib'] * GIB:
            return profile
    raise RuntimeError(
        f'Unsupported UFS disk size ({disk_bytes / GIB:.2f} GiB); '
        'supported OPD2413 models are 256 GB (220-256 GiB) and 512 GB (450-512 GiB)'
    )


def resolve_layout_spec(profile, android_gib=None, root_gib=None):
    """Merge SKU defaults with optional user partition overrides and bounds checks."""
    custom = android_gib is not None or root_gib is not None
    android = profile['android_gib'] if android_gib is None else android_gib
    root = profile['root_gib'] if root_gib is None else root_gib
    min_data = MIN_CUSTOM_DATA_GIB if custom else profile['min_data_gib']
    if android < MIN_CUSTOM_ANDROID_GIB:
        raise RuntimeError(f'Android userdata must be at least {MIN_CUSTOM_ANDROID_GIB} GiB')
    if root < MIN_CUSTOM_ROOT_GIB:
        raise RuntimeError(f'Linux rootfs must be at least {MIN_CUSTOM_ROOT_GIB} GiB')
    return {
        'profile': profile['name'],
        'label': profile['label'],
        'android_gib': android,
        'root_gib': root,
        'min_data_gib': min_data,
    }


def layout_plan(disk, info, last, spec):
    """Compute GPT split geometry and the sgdisk command keeping userdata start/identity."""
    start = int(re.search(r'First sector: (\d+)', info)[1])
    end = int(re.search(r'Last sector: (\d+)', info)[1])
    if start != STOCK_USERDATA_START or end != last:
        raise RuntimeError('userdata differs from the supported stock layout')
    guid = re.search(r'Partition unique GUID: ([A-Fa-f0-9-]+)', info)[1]
    kind = re.search(r'Partition GUID code: ([A-Fa-f0-9-]+)', info)[1]
    flags = re.search(r'Attribute flags: ([A-Fa-f0-9]+)', info)[1]

    android_end = start + spec['android_gib'] * GIB // SECTOR - 1
    alignment = ALIGNMENT_BYTES // SECTOR
    root_start = (android_end + alignment) // alignment * alignment
    root_end = root_start + spec['root_gib'] * GIB // SECTOR - 1
    data_start = root_end + 1
    min_data_sectors = spec['min_data_gib'] * GIB // SECTOR
    if root_end >= last or (last - root_end) < min_data_sectors:
        available_gib = (last - start + 1) * SECTOR / GIB
        raise RuntimeError(
            f"Requested layout ({spec['android_gib']} GiB Android + {spec['root_gib']} GiB root + "
            f">= {spec['min_data_gib']} GiB data) does not fit in {available_gib:.2f} GiB userdata"
        )

    data_sectors = last - data_start + 1
    command = [
        'sgdisk',
        '--set-alignment=1',
        '--delete=15',
        f'--new=15:{start}:{android_end}',
        f'--typecode=15:{kind}',
        f'--partition-guid=15:{guid}',
        f'--attributes=15:=:0x{flags}',
        '--change-name=15:userdata',
        f'--new=16:{root_start}:{root_end}',
        '--typecode=16:8300',
        '--change-name=16:linux_rootfs',
        f'--new=17:{data_start}:{last}',
        '--typecode=17:8300',
        '--change-name=17:linux_data',
        disk,
    ]
    return {
        'profile': spec['profile'],
        'label': spec['label'],
        'disk': disk,
        'android_gib': spec['android_gib'],
        'root_gib': spec['root_gib'],
        'data_gib': data_sectors * SECTOR / GIB,
        'userdata_sectors': [start, android_end],
        'linux_rootfs_sectors': [root_start, root_end],
        'linux_data_sectors': [data_start, last],
        'command': command,
    }


def layout_commands(disk, info, last, spec):
    """Return only the sgdisk invocation for backwards-compatible callers."""
    return layout_plan(disk, info, last, spec)['command']


def check_device_environment():
    """Verify board identity, active RAM desktop session, and slot A."""
    model = Path('/sys/firmware/devicetree/base/model').read_text().rstrip('\0')
    cmdline = Path('/proc/cmdline').read_text().split()
    # ABL replaces the source DTS model with its stock erhai board label.
    if 'oplusboot.prjname=24926' not in cmdline or not (model == 'OnePlus Pad 2 Pro' or ',erhai-' in model):
        raise RuntimeError('Only the OPD2413 erhai project is supported')
    if 'erhai.switchroot=1' not in cmdline or not any(x.startswith('erhai.rootfs=') for x in cmdline):
        raise RuntimeError('Boot the temporary RAM desktop first; do not partition a running installed system')
    active = []
    for slot in ('a', 'b'):
        flags = int(run('lsblk', '-dno', 'PARTFLAGS', '/dev/disk/by-partlabel/boot_' + slot).strip(), 0)
        if flags & 0x0004000000000000 and not flags & 0x0080000000000000:
            active.append(slot)
    if active != ['a']:
        raise RuntimeError('Only active slot A is supported; do not change slots during preparation')


def inspect(android_gib=None, root_gib=None, disk=None):
    """Validate device state and build the verified dual-boot GPT plan."""
    check_device_environment()
    disk = disk or resolve_userdata_disk()
    if int(run('blockdev', '--getss', disk)) != SECTOR:
        raise RuntimeError('Expected 4096-byte disk sectors')
    profile = detect_disk_profile(int(run('blockdev', '--getsize64', disk)))
    spec = resolve_layout_spec(profile, android_gib=android_gib, root_gib=root_gib)

    table = run('sgdisk', '--print', disk)
    entries = re.findall(r'^\s*(\d+)\s+(\d+)\s+(\d+)\s+.*?\s+([0-9A-F]{4})\s+(\S+)\s*$', table, re.M)
    names = {int(n): name for n, _, _, _, name in entries}
    if names.get(15) != 'userdata' or max(names, default=0) != 15:
        raise RuntimeError('Expected stock userdata as the last partition; an existing Linux layout must use install.py')

    mounted = run('findmnt', '-rn', '-o', 'SOURCE')
    if any(re.match(rf'{re.escape(disk)}\d+(?:\[|$)', line) for line in mounted.splitlines()):
        raise RuntimeError(f'A partition on {disk} is mounted; unmount it before proceeding')

    last = int(re.search(r'last usable sector is (\d+)', table)[1])
    info = run('sgdisk', '--info=15', disk)
    return table, layout_plan(disk, info, last, spec)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup', type=Path, default=Path('/run/erhai-gpt-backup.bin'))
    parser.add_argument(
        '--android-gib',
        type=int,
        help='Override Android userdata size in GiB (default: 100 on 256 GB, 200 on 512 GB)',
    )
    parser.add_argument(
        '--root-gib',
        type=int,
        help='Override linux_rootfs size in GiB (default: 40 on 256 GB, 60 on 512 GB)',
    )
    parser.add_argument(
        '--erase-android',
        action='store_true',
        help='Apply the plan; Android data must subsequently be erased in Fastboot',
    )
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run as root in the temporary RAM desktop')
    os.umask(0o077)
    with Path('/run/erhai-partition.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        table, plan = inspect(android_gib=args.android_gib, root_gib=args.root_gib)
        command = plan['command']
        record = args.backup.with_suffix('.json')
        serial = next(
            (
                x.split('=', 1)[1]
                for x in Path('/proc/cmdline').read_text().split()
                if x.startswith(('oplusboot.serialno=', 'androidboot.serialno='))
            ),
            None,
        )
        if not serial:
            raise RuntimeError('Device serial is missing')
        print(table)
        print(
            f"New layout ({plan['label']} model, {plan['disk']}): "
            f"Android {plan['android_gib']} GiB, "
            f"Linux root {plan['root_gib']} GiB, "
            f"Linux home {plan['data_gib']:.2f} GiB (uses the remainder)."
        )
        print(
            f"  15 userdata     : sectors {plan['userdata_sectors'][0]}..{plan['userdata_sectors'][1]}\n"
            f"  16 linux_rootfs : sectors {plan['linux_rootfs_sectors'][0]}..{plan['linux_rootfs_sectors'][1]}\n"
            f"  17 linux_data   : sectors {plan['linux_data_sectors'][0]}..{plan['linux_data_sectors'][1]}"
        )
        if not args.erase_android:
            if args.backup.exists() or record.exists():
                raise RuntimeError('Backup already exists; keep it and use --erase-android only after saving it on the host')
            run('sgdisk', '--backup=' + str(args.backup), plan['disk'])
            record.write_text(
                json.dumps(
                    {
                        'serial': serial,
                        'disk': plan['disk'],
                        'profile': plan['profile'],
                        'table': table,
                        'command': command,
                        'layout': {
                            'android_gib': plan['android_gib'],
                            'root_gib': plan['root_gib'],
                            'data_gib': round(plan['data_gib'], 3),
                            'userdata_sectors': plan['userdata_sectors'],
                            'linux_rootfs_sectors': plan['linux_rootfs_sectors'],
                            'linux_data_sectors': plan['linux_data_sectors'],
                        },
                    },
                    indent=2,
                )
                + '\n'
            )
            print(f'Saved {args.backup} and {record}. Copy both to the host before applying.')
            return

        saved = json.loads(record.read_text())
        if (
            saved['serial'] != serial
            or saved['table'] != table
            or saved['command'] != command
            or not args.backup.is_file()
        ):
            raise RuntimeError(
                'Saved partition plan does not match this tablet or CLI size overrides'
            )
        print('Applying the layout. Android data will no longer be usable.', flush=True)
        print(run(*command))
        verification = run('sgdisk', '--verify', plan['disk'])
        print(verification)
        if 'No problems found' not in verification:
            raise RuntimeError('Partition verification failed; keep the backup and do not erase userdata')
        print('Layout written. Reboot to Fastboot, erase userdata, metadata and frp, then boot Android.')
        print('Keep the GPT backup on the host. Do not run the preparation step again.')


if __name__ == '__main__':
    main()
