# SPDX-License-Identifier: GPL-2.0-only
"""Tests for Arch-adapted mainline-release-notifier (vercmp & pure-Python fallback)."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SOURCE = (
    Path(__file__).resolve().parents[1]
    / 'packaging/erhai-release-notifier/tree/usr/lib/erhai/mainline-release-notifier'
)
loader = importlib.machinery.SourceFileLoader('arch_release_notifier', str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
notifier = importlib.util.module_from_spec(spec)
loader.exec_module(notifier)


class ArchReleaseNotifierTest(unittest.TestCase):
    def test_newer_with_vercmp_and_fallback(self):
        for which_val in ('/usr/bin/vercmp', None):
            with self.subTest(vercmp=which_val), patch.object(notifier.shutil, 'which', return_value=which_val):
                self.assertTrue(notifier.newer('0.10.3', '0.10.2'))
                self.assertFalse(notifier.newer('0.10.2', '0.10.2'))
                self.assertFalse(notifier.newer('0.10.1', '0.10.2'))
                self.assertTrue(notifier.newer('0.10.2', '0.10.2~rc1'))
                self.assertFalse(notifier.newer('bad;tag', '0.10.2'))

    def test_check_writes_pending_state_on_newer_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            started = Mock()
            with patch.object(
                notifier,
                'latest',
                return_value=('0.11.0', 'https://github.com/yzddmr6/onepluspad-2pro-mainline/releases/tag/v0.11.0'),
            ):
                notifier.check('https://github.com/yzddmr6/onepluspad-2pro-mainline', '0.10.2', state, started)
            started.assert_called_once_with()
            pending = json.loads((state / 'pending.json').read_text())
            self.assertEqual(pending['version'], '0.11.0')


if __name__ == '__main__':
    unittest.main()
