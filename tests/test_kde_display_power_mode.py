# SPDX-License-Identifier: GPL-2.0-only
"""Tests for KDE erhai-display-power-mode switching between compat and standard."""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import re
import tempfile
import unittest

SOURCE = (
    Path(__file__).resolve().parents[1]
    / 'packaging/erhai-display-power/tree/usr/bin/erhai-display-power-mode'
)
loader = importlib.machinery.SourceFileLoader('kde_display_power_mode', str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
mode = importlib.util.module_from_spec(spec)
loader.exec_module(mode)


class FakeDevice:
    def __init__(self, root, fix=True):
        self.root = root
        self.calls = []
        self.masked = {unit: '' for unit in mode.UNITS}
        self.active = {'erhai-display-power.socket': True, 'erhai-display-power.service': True}
        control = root / f'sys/bus/platform/devices/{mode.MDSS}/power/control'
        control.parent.mkdir(parents=True)
        control.write_text('on\n')
        (root / 'proc').mkdir()
        symbols = 'ffffffc080010000 T _text\n'
        if fix:
            symbols += f'ffffffc080a00000 T {mode.FIX_SYMBOL}\n'
        (root / 'proc/kallsyms').write_text(symbols)
        (root / 'run/user/1000/systemd').mkdir(parents=True)
        (root / 'run/user/1000/systemd/private').write_text('')

    def __call__(self, argv, uid=None):
        self.calls.append((tuple(argv), uid))
        if argv[:2] == ['systemctl', 'is-enabled']:
            where = self.masked[argv[2]]
            return (
                (1, 'masked-runtime' if where == 'runtime' else 'masked')
                if where
                else (0, 'enabled' if argv[2].endswith('.socket') else 'static')
            )
        if argv[:2] == ['systemctl', 'is-active']:
            return (0, 'active') if self.active[argv[2]] else (3, 'inactive')
        if argv[:2] == ['systemctl', 'stop']:
            for unit in argv[2:]:
                self.active[unit] = False
        elif argv[:2] == ['systemctl', 'mask']:
            runtime = '--runtime' in argv
            for unit in argv[2:]:
                if unit != '--runtime':
                    self.masked[unit] = 'runtime' if runtime else 'etc'
        elif argv[:2] == ['systemctl', 'unmask']:
            runtime = '--runtime' in argv
            for unit in argv[2:]:
                if unit != '--runtime' and self.masked[unit] == ('runtime' if runtime else 'etc'):
                    self.masked[unit] = ''
        elif argv[:2] == ['systemctl', 'start']:
            self.active[argv[2]] = True
        elif argv[:2] == ['udevadm', 'trigger']:
            if not any(mode.System.is_mask(self.root / base / mode.UDEV_RULE) for base in ('etc', 'run')):
                (self.root / f'sys/bus/platform/devices/{mode.MDSS}/power/control').write_text('on\n')
        return 0, ''


class KdeDisplayPowerModeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def run_cli(self, system, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = mode.main(list(argv), system)
        return rc, buf.getvalue()

    @staticmethod
    def field(text, key):
        return re.search(rf'^{key}=(.*)$', text, re.M)[1]

    def test_default_status_is_compat(self):
        dev = FakeDevice(self.root)
        rc, text = self.run_cli(mode.System(self.root, run=dev, sleep=lambda _: None), 'status')
        self.assertEqual((rc, self.field(text, 'mode')), (0, 'compat'))

    def test_runtime_standard_and_back_to_compat(self):
        dev = FakeDevice(self.root, fix=True)
        sys_obj = mode.System(self.root, run=dev, sleep=lambda _: None)
        rc, text = self.run_cli(sys_obj, 'standard', '--runtime', '--restart-powerdevil')
        self.assertEqual((rc, self.field(text, 'mode')), (0, 'standard'), text)
        self.assertEqual(os.readlink(self.root / 'run' / mode.UDEV_RULE), '/dev/null')
        self.assertEqual(os.readlink(self.root / 'run' / mode.ENV_DROPIN), '/dev/null')
        self.assertIn((('systemctl', '--user', 'restart', mode.POWERDEVIL_UNIT), 1000), dev.calls)

        rc, text = self.run_cli(sys_obj, 'compat', '--restart-powerdevil')
        self.assertEqual((rc, self.field(text, 'mode')), (0, 'compat'), text)
        self.assertFalse(os.path.lexists(self.root / 'run' / mode.ENV_DROPIN))
        self.assertFalse(os.path.lexists(self.root / 'run' / mode.MARKER))

    def test_refused_without_kernel_fix(self):
        dev = FakeDevice(self.root, fix=False)
        sys_obj = mode.System(self.root, run=dev, sleep=lambda _: None)
        rc, text = self.run_cli(sys_obj, 'standard', '--runtime')
        self.assertEqual(rc, 1)
        self.assertIn(mode.FIX_SYMBOL, text)
        self.assertEqual(self.field(text, 'mode'), 'compat')


if __name__ == '__main__':
    unittest.main()
