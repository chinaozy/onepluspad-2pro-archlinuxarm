# SPDX-License-Identifier: GPL-2.0-only
"""Tests for dual-boot partitioning across OPD2413 256 GB and 512 GB models."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ARCH_REPO = Path(__file__).resolve().parents[1]
TOOLS = ARCH_REPO / 'tools'
sys.path.insert(0, str(TOOLS))

spec = importlib.util.spec_from_file_location('erhai_prepare_dualboot', TOOLS / 'prepare-dualboot.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)

from lib.arch_workspace import require_upstream  # noqa: E402

UPSTREAM = require_upstream()
sys.path.insert(0, str(UPSTREAM / 'tools'))
import install as upstream_install  # noqa: E402

# Observed 256 GB OPD2413 /proc/partitions geometry (1024-byte blocks -> 4096-byte sectors)
DISK_BYTES_256G = 246865920 * 1024
USERDATA_BLOCKS_256G = 232395556
USERDATA_START_4K = 3617586
LAST_USABLE_256G = USERDATA_START_4K + USERDATA_BLOCKS_256G * 1024 // 4096 - 1

SGDISK_INFO_TEMPLATE = """Partition GUID code: 1B81E7E6-F50D-419B-A739-2AEEF8DA3335 (Unknown)
Partition unique GUID: 11223344-5566-7788-99AA-BBCCDDEEFF00
First sector: {start} (at 13.8 GiB)
Last sector: {last} (at {last_gib})
Partition size: {sectors} sectors ({size_gib})
Attribute flags: 0000000000000004
Partition name: 'userdata'
"""


class PrepareDualbootTests(unittest.TestCase):
    def test_256gb_default_layout_matches_observed_ufs_geometry_and_installer_gates(self):
        profile = prepare.detect_disk_profile(DISK_BYTES_256G)
        self.assertEqual(profile['name'], '256gb')
        spec_obj = prepare.resolve_layout_spec(profile)
        info = SGDISK_INFO_TEMPLATE.format(
            start=USERDATA_START_4K,
            last=LAST_USABLE_256G,
            sectors=LAST_USABLE_256G - USERDATA_START_4K + 1,
            last_gib='235.4 GiB',
            size_gib='221.6 GiB',
        )
        plan = prepare.layout_plan('/dev/sda', info, LAST_USABLE_256G, spec_obj)

        self.assertEqual(plan['android_gib'], 100)
        self.assertEqual(plan['root_gib'], 40)
        self.assertGreater(plan['data_gib'], 81.6)
        self.assertEqual(plan['userdata_sectors'], [3617586, 29831985])

        root_start, root_end = plan['linux_rootfs_sectors']
        data_start, data_end = plan['linux_data_sectors']
        # Root and data starts are 8 MiB aligned (2048 * 4096 B).
        self.assertEqual(root_start % 2048, 0)
        self.assertEqual(data_start % 2048, 0)
        self.assertEqual(root_end - root_start + 1, 40 * prepare.GIB // 4096)
        self.assertEqual(data_start, root_end + 1)
        self.assertEqual(data_end, LAST_USABLE_256G)

        self.assertIn('--partition-guid=15:11223344-5566-7788-99AA-BBCCDDEEFF00', plan['command'])
        self.assertIn('--attributes=15:=:0x0000000000000004', plan['command'])
        self.assertEqual(plan['command'][-1], '/dev/sda')

        # Verify downstream install.py constraints (512-byte start sectors & min partition bytes).
        ratio = 4096 // 512
        partitions = {
            'userdata': {
                'device': '/dev/block/sda15',
                'bytes': (plan['userdata_sectors'][1] - plan['userdata_sectors'][0] + 1) * 4096,
                'start_512': plan['userdata_sectors'][0] * ratio,
            },
            'linux_rootfs': {
                'device': '/dev/block/sda16',
                'bytes': (root_end - root_start + 1) * 4096,
                'start_512': root_start * ratio,
            },
            'linux_data': {
                'device': '/dev/block/sda17',
                'bytes': (data_end - data_start + 1) * 4096,
                'start_512': data_start * ratio,
            },
        }
        upstream_install.check_linux_layout({'partitions': partitions})
        self.assertGreaterEqual(partitions['linux_rootfs']['bytes'], 16 << 30)
        self.assertGreaterEqual(partitions['linux_data']['bytes'], 8 << 30)

    def test_512gb_default_layout_keeps_upstream_allocations(self):
        profile = prepare.detect_disk_profile(475 * prepare.GIB)
        self.assertEqual(profile['name'], '512gb')
        spec_obj = prepare.resolve_layout_spec(profile)
        last_512g = 123000000
        info = SGDISK_INFO_TEMPLATE.format(
            start=USERDATA_START_4K,
            last=last_512g,
            sectors=last_512g - USERDATA_START_4K + 1,
            last_gib='469.2 GiB',
            size_gib='455.4 GiB',
        )
        plan = prepare.layout_plan('/dev/sda', info, last_512g, spec_obj)
        self.assertEqual(plan['android_gib'], 200)
        self.assertEqual(plan['root_gib'], 60)
        self.assertGreater(plan['data_gib'], 190)

    def test_custom_overrides_and_refusal_bounds(self):
        profile = prepare.detect_disk_profile(DISK_BYTES_256G)
        info = SGDISK_INFO_TEMPLATE.format(
            start=USERDATA_START_4K,
            last=LAST_USABLE_256G,
            sectors=LAST_USABLE_256G - USERDATA_START_4K + 1,
            last_gib='235.4 GiB',
            size_gib='221.6 GiB',
        )
        spec_ok = prepare.resolve_layout_spec(profile, android_gib=120, root_gib=32)
        plan = prepare.layout_plan('/dev/sda', info, LAST_USABLE_256G, spec_ok)
        self.assertEqual(plan['android_gib'], 120)
        self.assertEqual(plan['root_gib'], 32)
        self.assertGreater(plan['data_gib'], 69)

        linux_only = prepare.resolve_layout_spec(profile, android_gib=16, root_gib=40)
        linux_only_plan = prepare.layout_plan('/dev/sda', info, LAST_USABLE_256G, linux_only)
        self.assertEqual(linux_only_plan['android_gib'], 16)
        self.assertGreater(linux_only_plan['data_gib'], 160)

        with self.assertRaisesRegex(RuntimeError, 'at least 16 GiB'):
            prepare.resolve_layout_spec(profile, android_gib=12)
        with self.assertRaisesRegex(RuntimeError, 'at least 24 GiB'):
            prepare.resolve_layout_spec(profile, root_gib=16)

        too_tight = prepare.resolve_layout_spec(profile, android_gib=180, root_gib=40)
        with self.assertRaisesRegex(RuntimeError, 'does not fit'):
            prepare.layout_plan('/dev/sda', info, LAST_USABLE_256G, too_tight)

        with self.assertRaisesRegex(RuntimeError, 'Unsupported UFS disk size'):
            prepare.detect_disk_profile(120 * prepare.GIB)

    def test_inspect_uses_resolved_disk_and_blocks_mounted_target(self):
        table = (
            f'Disk /dev/sdb: {DISK_BYTES_256G // 4096} sectors, 235.4 GiB\n'
            f'Disk identifier (GUID): 00000000-0000-0000-0000-000000000000\n'
            f'First usable sector is 6, last usable sector is {LAST_USABLE_256G}\n'
            '  14  368092  3617585  12.4 GiB  0700  super\n'
            f'  15  {USERDATA_START_4K}  {LAST_USABLE_256G}  221.6 GiB  0700  userdata\n'
        )
        info = SGDISK_INFO_TEMPLATE.format(
            start=USERDATA_START_4K,
            last=LAST_USABLE_256G,
            sectors=LAST_USABLE_256G - USERDATA_START_4K + 1,
            last_gib='235.4 GiB',
            size_gib='221.6 GiB',
        )

        def fake_run(*args):
            if args == ('blockdev', '--getss', '/dev/sdb'):
                return '4096\n'
            if args == ('blockdev', '--getsize64', '/dev/sdb'):
                return f'{DISK_BYTES_256G}\n'
            if args == ('sgdisk', '--print', '/dev/sdb'):
                return table
            if args == ('findmnt', '-rn', '-o', 'SOURCE'):
                return '/dev/sdb15\n'
            raise AssertionError(f'unexpected cmd: {args}')

        with patch.object(prepare, 'check_device_environment'), \
                patch.object(prepare, 'resolve_userdata_disk', return_value='/dev/sdb'), \
                patch.object(prepare, 'run', side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, 'A partition on /dev/sdb is mounted'):
                prepare.inspect()

        def fake_clean_run(*args):
            if args == ('findmnt', '-rn', '-o', 'SOURCE'):
                return '/dev/sda1\n'
            if args == ('sgdisk', '--info=15', '/dev/sdb'):
                return info
            return fake_run(*args)

        with patch.object(prepare, 'check_device_environment'), \
                patch.object(prepare, 'resolve_userdata_disk', return_value='/dev/sdb'), \
                patch.object(prepare, 'run', side_effect=fake_clean_run):
            _, plan = prepare.inspect()
        self.assertEqual(plan['disk'], '/dev/sdb')
        self.assertEqual(plan['profile'], '256gb')


if __name__ == '__main__':
    unittest.main()
