#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""The keyboard cover's Bluetooth touchpad must stay a clickpad."""
from pathlib import Path
import unittest

ARCH_REPO = Path(__file__).resolve().parents[1]
UPSTREAM = ARCH_REPO.parent / 'onepluspad-2pro-mainline'
QUIRKS = (UPSTREAM / 'packaging/erhai-device-support/tree/usr/share/libinput'
          / '31-erhai-pogo-keyboard.quirks')


def section(source, name):
    for block in source.split('['):
        if block.startswith(name + ']'):
            return block
    raise AssertionError(f'quirk section [{name}] not found')


class PogoKeyboardTouchpadQuirksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert QUIRKS.is_file(), f'{QUIRKS} is missing'
        cls.body = section(QUIRKS.read_text(),
                           'OnePlus Pad 2 Pro Keyboard Touchpad')

    def test_matches_bluetooth_touchpad(self):
        self.assertIn('MatchName=OnePlus Pad 2 Pro Keyboard Touchpad',
                      self.body)
        self.assertIn('MatchBus=bluetooth', self.body)
        self.assertIn('MatchVendor=0x22D9', self.body)
        self.assertIn('MatchProduct=0x3869', self.body)
        self.assertIn('MatchUdevType=touchpad', self.body)

    def test_reports_buttonpad(self):
        self.assertIn('AttrInputProp=+INPUT_PROP_BUTTONPAD', self.body)

    def test_drops_bogus_right_button(self):
        self.assertIn('AttrEventCode=-BTN_RIGHT', self.body)

    def test_keeps_left_click_indicator(self):
        self.assertNotIn('-BTN_LEFT', self.body)

    def test_matches_coostart_bluetooth_touchpad(self):
        coostart = section(QUIRKS.read_text(), 'COOSTART-OP132 Touchpad')
        self.assertIn('MatchName=COOSTART-OP132 Touchpad', coostart)
        self.assertIn('MatchBus=bluetooth', coostart)
        self.assertIn('MatchVendor=0x21CE', coostart)
        self.assertIn('MatchProduct=0xB907', coostart)
        self.assertIn('AttrInputProp=+INPUT_PROP_BUTTONPAD', coostart)
        self.assertIn('AttrEventCode=-BTN_RIGHT', coostart)


if __name__ == '__main__':
    unittest.main()
