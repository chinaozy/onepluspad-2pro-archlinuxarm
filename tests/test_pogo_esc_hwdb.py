#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""erhai-device-support must ship the Bluetooth Esc hwdb remap and apply it on Arch."""
from pathlib import Path
import unittest

ARCH_REPO = Path(__file__).resolve().parents[1]
UPSTREAM = ARCH_REPO.parent / 'onepluspad-2pro-mainline'
HWDB = UPSTREAM / 'packaging/erhai-device-support/tree/usr/lib/udev/hwdb.d/99-erhai-pogo-esc.hwdb'
INSTALL_SCRIPT = ARCH_REPO / 'packaging/install-scripts/erhai-device-support.install'


class PogoEscHwdbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hwdb = HWDB.read_text()
        cls.install_script = INSTALL_SCRIPT.read_text()

    def test_hwdb_matches_consumer_control_device(self):
        self.assertIn('evdev:name:OnePlus Pad 2 Pro Keyboard Consumer Control:*', self.hwdb)
        self.assertIn('evdev:input:b0005v22D9p3869*', self.hwdb)
        self.assertIn('evdev:name:COOSTART-OP132 Consumer Control:*', self.hwdb)
        self.assertIn('evdev:input:b0005v21CEpB907*', self.hwdb)

    def test_hwdb_maps_ac_back_to_esc(self):
        self.assertIn('KEYBOARD_KEY_c0224=esc', self.hwdb)

    def test_hwdb_syntax(self):
        modalias = assignment = 0
        for line in self.hwdb.splitlines():
            if not line or line.startswith('#'):
                continue
            if line.startswith((' ', '\t')):
                assignment += 1
            else:
                self.assertTrue(line.startswith('evdev:'), line)
                modalias += 1
        self.assertGreaterEqual(modalias, 1)
        self.assertGreaterEqual(assignment, 1)

    def test_install_script_rebuilds_hwdb_and_reloads_udev(self):
        self.assertIn('systemd-hwdb update', self.install_script)
        self.assertIn('udevadm control --reload', self.install_script)

    def test_install_script_replays_existing_bluetooth_devices(self):
        self.assertIn('/sys/bus/hid/devices/0005:22D9:3869.', self.install_script)
        self.assertIn('/sys/bus/hid/devices/0005:21CE:B907.', self.install_script)
        self.assertIn('input*/event*', self.install_script)
        self.assertIn('udevadm trigger --action=change', self.install_script)


if __name__ == '__main__':
    unittest.main()
