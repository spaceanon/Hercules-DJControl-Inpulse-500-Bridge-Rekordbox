import csv
import unittest
from pathlib import Path

from rekordjog500.controller_mapping import ControllerCommands, LedFeedback
from rekordjog500.effects_mapping import (BROWSER_LIGHT_LOADED, BROWSER_LIGHT_OFF, BROWSER_LIGHT_ON,
                                         BrowserLight, FX_BUTTONS)
from rekordjog500.mixer_mapping import MixerCommands


class EffectsMappingTest(unittest.TestCase):
    def test_fx_buttons_and_mouse_feedback_use_native_preset_addresses(self):
        preset = Path("backups/20261212-215222-103239/files/presets/7.2.14/MidiMappings/PIONEER DDJ-SX.midi.csv")
        controls, feedback = ControllerCommands(effects=True), LedFeedback(effects=True)
        if preset.is_file():
            with preset.open(encoding="utf-8-sig", newline="") as stream:
                address_pairs = {(row[3], row[8]) for row in csv.reader(stream) if len(row) >= 9}
        else:
            address_pairs = None
        expected = (((0x94, 0x47), (0x94, 0x63)), ((0x95, 0x47), (0x95, 0x63)),
                    ((0x96, 0x4C), (0x96, 0x4D)), ((0x96, 0x51), (0x96, 0x50)))
        for button, targets in zip(range(0x14, 0x18), expected):
            self.assertEqual(FX_BUTTONS[button], targets)
            for layer, target in enumerate(targets):
                address = (0x90 + 3 * layer, button)
                target_hex = bytes(target).hex().upper()
                if address_pairs is not None:
                    self.assertIn((target_hex, target_hex), address_pairs)
                self.assertEqual(controls.translate((*address, 127)), ((*target, 127),))
                self.assertEqual(controls.translate((0x90, button, 127)), ())
                self.assertEqual(controls.translate((0x80, button, 127)), ((*target, 0),))
                self.assertEqual(feedback.receive((*target, 127)), (*address, 127))
                self.assertIsNone(feedback.receive((*target, 127)))
                self.assertEqual(feedback.receive((target[0] - 16, target[1], 127)), (*address, 0))

    def test_shifted_depth_and_normal_color_fx_stay_independent(self):
        mixer = MixerCommands()
        for deck in (0, 1):
            physical = 0xB1 + deck
            shifted = physical + 3
            self.assertIsNone(mixer.translate_effect((physical, 0x01, 31), 0))
            self.assertIsNone(mixer.translate((shifted, 0x01, 31), 0))
            self.assertEqual(mixer.translate_effect((shifted, 0x21, 86), .001), ())
            self.assertEqual(mixer.translate((physical, 0x01, 57), .002), ())
            self.assertEqual(mixer.translate_effect((shifted, 0x01, 31), .003),
                             ((shifted, 0x02, 31), (shifted, 0x22, 86)))
            self.assertEqual(mixer.translate((physical, 0x21, 13), .004),
                             ((0xB6, 0x17 + deck, 57), (0xB6, 0x37 + deck, 13)))
        self.assertIsNone(mixer.deadline)

    def test_browser_pulses_only_on_a_real_load_edge(self):
        light = BrowserLight()
        self.assertIsNone(light.receive(0, False, 1))
        self.assertEqual(light.receive(0, True, 2), BROWSER_LIGHT_LOADED)
        self.assertIsNone(light.receive(0, True, 2.2))
        self.assertEqual(light.deadline, 3.2)
        self.assertIsNone(light.flush(3.19))
        self.assertEqual(light.flush(3.2), BROWSER_LIGHT_ON)
        self.assertIsNone(light.flush(3.3))
        self.assertEqual(light.receive(1, True, 4), BROWSER_LIGHT_LOADED)

    def test_browser_acknowledges_reload_on_same_deck_without_a_falling_edge(self):
        light = BrowserLight("hercules")
        self.assertEqual(light.receive(0, True, 1), (0x90, 0x04, 0x07))
        light.request(0, 3)
        self.assertEqual(light.receive(1, True, 3.1), (0x90, 0x04, 0x07))
        self.assertEqual(light.receive(0, True, 3.2), (0x90, 0x04, 0x07))
        self.assertIsNone(light.receive(0, True, 3.3))
        light.request(0, 4.5)
        self.assertIsNone(light.receive(0, True, 7))
        self.assertEqual(light.flush(7), (0x90, 0x04, 0x02))

    def test_assistant_and_browser_lamp_do_not_overlap_the_guide(self):
        controls, feedback = ControllerCommands(effects=True), LedFeedback(effects=True)
        self.assertEqual(controls.translate((0x90, 0x03, 127)), ((0x96, 0x68, 127),))
        self.assertEqual(controls.translate((0x90, 0x03, 0)), ((0x96, 0x68, 0),))
        self.assertIsNone(controls.translate((0x90, 1, 127)))
        self.assertIsNone(feedback.receive((0x96, 0x68, 127)))
        self.assertEqual(BROWSER_LIGHT_ON, (0x90, 5, 5))
        self.assertEqual(BROWSER_LIGHT_OFF, (0x90, 5, 0))
        self.assertIsNone(ControllerCommands().translate((0x90, 0x14, 127)))
        self.assertIsNone(LedFeedback().receive((0x94, 0x47, 127)))
