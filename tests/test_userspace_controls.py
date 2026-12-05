# SPDX-License-Identifier: MIT
from pathlib import Path
import runpy, unittest, tempfile, json
from unittest.mock import Mock, patch

ARCH_REPO = Path(__file__).resolve().parents[1]
UPSTREAM = ARCH_REPO.parent / 'onepluspad-2pro-mainline'


class Charge(unittest.TestCase):
    def test_standard_attribute_and_missing_hardware(self):
        apply = runpy.run_path(str(UPSTREAM / 'packaging/shared-charge/usr/libexec/tablet-charge-behaviour'))['apply']
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            b = root / 'battery'
            b.mkdir()
            (b / 'type').write_text('Battery\n')
            with self.assertRaises(RuntimeError):
                apply('inhibit-charge', root)
            (b / 'charge_behaviour').write_text('[auto] inhibit-charge\n')
            apply('inhibit-charge', root)
            self.assertEqual((b / 'charge_behaviour').read_text(), 'inhibit-charge\n')
            (b / 'charge_behaviour').write_text('auto [inhibit-charge]\n')
            apply('auto', root)
            self.assertEqual((b / 'charge_behaviour').read_text(), 'auto\n')
            with self.assertRaises(ValueError):
                apply('../../other', root)

    def test_preference_survives_a_new_invocation(self):
        module = runpy.run_path(str(UPSTREAM / 'packaging/shared-charge/usr/libexec/tablet-charge-behaviour'))
        main = module['main']
        namespace = main.__globals__
        with tempfile.TemporaryDirectory() as d, patch.dict(namespace, STATE=Path(d) / 'behaviour'), patch.dict(namespace, apply=Mock()):
            with patch('sys.argv', ['helper', 'inhibit-charge']):
                main()
            self.assertEqual(namespace['STATE'].read_text(), 'inhibit-charge\n')
            with patch('sys.argv', ['helper', 'restore']):
                main()
            self.assertEqual(namespace['apply'].call_args.args, ('inhibit-charge',))


class Speaker(unittest.TestCase):
    def setUp(self):
        script_path = ARCH_REPO / 'packaging/erhai-audio/tree/usr/libexec/erhai-speaker-rotation'
        self.module = runpy.run_path(str(script_path))
        self.service = self.module['SpeakerRotation'].__new__(self.module['SpeakerRotation'])
        config_file = ARCH_REPO / 'packaging/erhai-audio/tree/usr/share/erhai-audio/speaker-rotation/config.json'
        if not config_file.is_file():
            config_file = UPSTREAM / 'packaging/erhai-audio/tree/usr/share/erhai-audio/speaker-rotation/config.json'
        self.service.config = json.loads(config_file.read_text())
        self.service.last_node = None
        self.service.last_transform = None

    def test_mutter_uses_builtin_not_primary_external(self):
        self.service.proxy = Mock()
        self.service.proxy.get_name_owner.return_value = 'org.gnome.Mutter.DisplayConfig'
        self.service.proxy.call_sync.return_value.unpack.return_value = (
            1,
            [(('DSI-1', 'v', 'p', 's'), [], {'is-builtin': True})],
            [
                (0, 0, 1, 0, True, [('HDMI-1', 'v', 'p', 's')], {}),
                (0, 0, 1, 3, False, [('DSI-1', 'v', 'p', 's')], {}),
            ],
            {},
        )
        self.assertEqual(self.service.internal_transform(), 3)

    def test_kscreen_rotation_detection(self):
        self.service.proxy = Mock()
        self.service.proxy.get_name_owner.return_value = None
        self.service.sys_connection = None
        with patch('shutil.which', return_value='/usr/bin/kscreen-doctor'), \
             patch.object(self.service, '_kscreen_env', return_value={'WAYLAND_DISPLAY': 'wayland-1', 'QT_QPA_PLATFORM': 'wayland'}):
            for rot, expected_transform in ((1, 0), (2, 1), (4, 2), (8, 3)):
                with patch('subprocess.run') as mock_run:
                    mock_run.return_value = Mock(
                        returncode=0,
                        stdout=json.dumps({
                            'outputs': [
                                {'connected': True, 'enabled': True, 'name': 'HDMI-1', 'type': 2, 'rotation': 1},
                                {'connected': True, 'enabled': True, 'name': 'DSI-1', 'type': 7, 'rotation': rot},
                            ]
                        }),
                    )
                    self.assertEqual(self.service.internal_transform(), expected_transform)

    def test_sensor_proxy_fallback_when_no_display(self):
        self.service.proxy = Mock()
        self.service.proxy.get_name_owner.return_value = None
        self.service.sys_connection = Mock()
        with patch('shutil.which', return_value='/usr/bin/kscreen-doctor'), \
             patch.object(self.service, '_kscreen_env', return_value=None), \
             patch('subprocess.run') as mock_run, \
             patch.object(self.module['Gio'].DBusProxy, 'new_sync') as mock_proxy_new:
            for orientation, expected_transform in (
                ('normal', 0),
                ('left-up', 1),
                ('bottom-up', 2),
                ('right-up', 3),
            ):
                prop = Mock()
                prop.get_string.return_value = orientation
                mock_proxy_new.return_value.get_cached_property.return_value = prop
                self.assertEqual(self.service.internal_transform(), expected_transform)
            mock_run.assert_not_called()

    def test_four_orientations_and_recreated_node(self):
        for transform, expected in enumerate([(0, 1, 2, 3), (1, 3, 0, 2), (3, 2, 1, 0), (2, 0, 3, 1)]):
            with patch('subprocess.run') as run:
                run.return_value.stdout = json.dumps([
                    {
                        'id': 14,
                        'type': 'PipeWire:Interface:Node',
                        'info': {'props': {'object.serial': 54, 'node.name': self.service.config['control_node']}},
                    }
                ])
                self.service.set_matrix(transform)
                params = json.loads(run.call_args.args[0][-1])['params']
                gains = params[1::2]
                self.assertEqual([gains[i * 4:(i + 1) * 4].index(1) for i in range(4)], list(expected))
                self.service.set_matrix(transform)
                self.assertEqual(run.call_count, 3)  # second call only dumps
                run.return_value.stdout = run.return_value.stdout.replace('54', '55')
                self.service.set_matrix(transform)
                self.assertEqual(run.call_count, 5)


if __name__ == '__main__':
    unittest.main()
