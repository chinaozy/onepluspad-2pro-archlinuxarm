# SPDX-License-Identifier: GPL-2.0-only
"""Authentication boundaries and dual display mode tests for KDE erhai-power-key."""
import importlib.machinery
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SOURCE = (
    Path(__file__).resolve().parents[1]
    / 'packaging/erhai-device-support/tree/usr/bin/erhai-power-key'
)
loader = importlib.machinery.SourceFileLoader('kde_power_key', str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
key = importlib.util.module_from_spec(spec)
loader.exec_module(key)


class KdePowerKeyTest(unittest.TestCase):
    standard = False

    def run_action(
        self,
        mode,
        session_class='user',
        locked='no',
        failure=None,
        resumed=False,
        action=None,
        active='(true,)',
    ):
        calls = []
        info = {'User': '1000', 'Class': session_class, 'LockedHint': locked}

        def screen(_info, method, *args):
            calls.append((method, *args))
            if failure and method == 'Lock':
                raise RuntimeError(failure)
            return active

        def power(_info, value=None):
            if value is not None:
                calls.append(('power', value))
            return mode

        def unused(_info, value=None):
            raise AssertionError('unexpected display backend called')

        wake = Mock()
        used, other = ('kwin_dpms_mode', 'power_mode') if self.standard else ('power_mode', 'kwin_dpms_mode')
        with (
            patch.object(key, 'active_session', return_value=info),
            patch.object(key, 'standard_path', return_value=self.standard),
            patch.object(key, 'screensaver', side_effect=screen),
            patch.object(key, used, side_effect=power),
            patch.object(key, other, side_effect=unused),
            patch.object(
                key,
                'SUSPEND_MARKERS',
                () if action is None else (Mock(read_text=Mock(return_value=action)),),
            ),
            patch.object(key, 'command', side_effect=lambda argv: calls.append(tuple(argv))),
            patch.object(key.time, 'monotonic', side_effect=(0, 4)),
        ):
            if failure or active != '(true,)':
                with self.assertRaises(RuntimeError):
                    key.toggle(wake, resumed=resumed)
            else:
                key.toggle(wake, resumed=resumed)
        return calls, wake

    def test_default_locks_and_blanks_before_suspend(self):
        calls, wake = self.run_action(0)
        self.assertEqual(
            calls, [('Lock',), ('GetActive',), ('power', 3), ('systemctl', '--no-block', 'suspend')]
        )
        wake.wake.assert_not_called()

    def test_lock_failure_does_not_blank_or_suspend(self):
        calls, _ = self.run_action(0, failure='lock denied')
        self.assertEqual(calls, [('Lock',)])

    def test_inactive_lock_refuses_blank_and_suspend(self):
        calls, _ = self.run_action(0, active='(false,)')
        self.assertEqual(calls, [('Lock',), ('GetActive',)])

    def test_greeter_skips_lock_call_and_suspends(self):
        calls, _ = self.run_action(0, session_class='greeter')
        self.assertEqual(calls, [('power', 3), ('systemctl', '--no-block', 'suspend')])

    def test_blank_opt_out_locks_without_suspending(self):
        calls, wake = self.run_action(0, action='blank')
        self.assertEqual(calls, [('Lock',), ('GetActive',), ('power', 3)])
        wake.wake.assert_not_called()

    def test_resume_press_only_restores_display(self):
        for session_class in ('user', 'greeter'):
            with self.subTest(session_class=session_class):
                calls, wake = self.run_action(0, session_class=session_class, resumed=True)
                self.assertEqual(calls, [('power', 0)])
                wake.wake.assert_called_once_with()

    def test_kwin_dpms_parses_kscreen_doctor_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / '1000'
            runtime.mkdir()
            # Create a dummy unix socket at wayland-0
            import socket
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.bind(str(runtime / 'wayland-0'))
            try:
                fake_pw = Mock(pw_dir='/home/erhai', pw_gid=1000)
                with (
                    patch.object(key.pwd, 'getpwuid', return_value=fake_pw),
                    patch.object(key, 'Path', side_effect=lambda p: Path(str(p).replace('/run/user/1000', str(runtime)))),
                    patch.object(key, 'command', return_value='dpms mode for screen DSI-1: off\n') as cmd,
                ):
                    self.assertEqual(key.kwin_dpms_mode({'User': '1000'}), 3)
                    cmd.assert_called_once()
                    self.assertEqual(cmd.call_args.kwargs['env']['WAYLAND_DISPLAY'], 'wayland-0')
            finally:
                sock.close()


class KdeStandardPowerKeyTest(KdePowerKeyTest):
    standard = True


if __name__ == '__main__':
    unittest.main()
