# SPDX-License-Identifier: GPL-2.0-only
"""Tests for retiring erhai-display-power into an empty transitional package."""
from pathlib import Path
import subprocess
import unittest

REPO = Path(__file__).resolve().parents[1]
INSTALL_SCRIPT = REPO / 'packaging/install-scripts/erhai-display-power.install'
DEVICE_SUPPORT_INSTALL = REPO / 'packaging/install-scripts/erhai-device-support.install'


class TransitionalDisplayPowerTest(unittest.TestCase):
    def test_retired_tree_is_absent(self):
        self.assertFalse((REPO / 'packaging/erhai-display-power/tree').exists())

    def test_install_script_syntax_and_cleanup(self):
        subprocess.run(['bash', '-n', str(INSTALL_SCRIPT)], check=True)
        text = INSTALL_SCRIPT.read_text()
        for expected in (
            'systemctl stop erhai-display-power.service erhai-display-power.socket',
            'systemctl disable erhai-display-power.socket erhai-display-power.service',
            'systemctl unmask --runtime erhai-display-power.socket erhai-display-power.service',
            'display-power-mode',
            '81-erhai-display-power.rules',
            '80-erhai-display-power-compat.conf',
            'systemctl daemon-reload',
        ):
            self.assertIn(expected, text)

    def test_device_support_restores_mdss_runtime_pm_and_applies_uclamp(self):
        text = DEVICE_SUPPORT_INSTALL.read_text()
        self.assertIn('/sys/bus/platform/devices/ae00000.display-subsystem/power/control', text)
        self.assertIn('echo auto > "$mdss"', text)
        self.assertIn('50-erhai-uclamp.conf', text)


if __name__ == '__main__':
    unittest.main()
