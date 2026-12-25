import unittest

from rekordjog500.controller_mapping import ControllerCommands, LedFeedback
from rekordjog500.deck_mapping import quantize_address
from rekordjog500.mixer_mapping import MixerCommands


class DeckMappingTest(unittest.TestCase):
    def test_shift_quantize_uses_deck_local_shift_even_on_the_unshifted_address(self):
        controls = ControllerCommands(decks=True)
        controls.translate((0x92, 0x04, 127))
        self.assertEqual(controls.translate((0x92, 2, 127)), ((0x91, 0x1A, 127),))
        self.assertEqual(controls.translate((0x91, 2, 127)), ((0x90, 0x35, 127),))
        controls.translate((0x92, 0x04, 0))
        self.assertEqual(controls.translate((0x92, 2, 0)), ((0x91, 0x1A, 0),))

    def test_native_deck_buttons_and_release_follow_pressed_layer(self):
        controls = ControllerCommands(decks=True)
        led = LedFeedback(decks=True)
        for deck in (0, 1):
            for source, normal, shifted in ((1, 0x40, 0x63), (2, 0x35, 0x1A),
                                            (9, 0x10, 0x4C), (10, 0x11, 0x4D), (0x2C, 0x14, 0x4D)):
                for layer, note in ((0, normal), (3, shifted)):
                    address = (0x90 + deck, note)
                    self.assertEqual(controls.translate((0x91 + deck + layer, source, 127)), ((*address, 127),))
                    self.assertEqual(controls.translate((0x91 + deck + layer, source, 127)), ())
                    self.assertEqual(controls.translate((0x91 + deck, source, 0)), ((*address, 0),))
                    from_xp2 = note == 0x35
                    self.assertEqual(quantize_address(*address), from_xp2)
                    led_source = 10 if note == 0x4D else source
                    for value in (127, 0):
                        mapped = None if note == 0x14 else (0x91 + deck + layer, led_source, value)
                        self.assertEqual(led.receive((*address, value), quantize_port=from_xp2), mapped)
        self.assertIsNone(controls.translate((0x91, 0x0B, 127)))  # IN long press does not trigger again

    def test_deck_numbers_follow_on_air_only_and_software_master_keeps_lsb(self):
        lights = LedFeedback(mixer=True, decks=True)
        self.assertEqual(lights.receive((0x90, 0x0B, 127)), (0x91, 7, 127))
        self.assertEqual(lights.receive((0xBB, 4, 127)), (0x91, 0x30, 127))
        self.assertEqual(lights.receive((0xBB, 5, 1)), (0x92, 0x30, 127))
        self.assertEqual(lights.receive((0xBB, 4, 0)), (0x91, 0x30, 0))
        # Real Rekordbox 7.2.14 reports On Air as 04 (log 19.12., 1522.9), not 7F.
        self.assertEqual(lights.receive((0xBB, 5, 0)), (0x92, 0x30, 0))
        self.assertEqual(lights.receive((0xBB, 5, 4)), (0x92, 0x30, 127))
        self.assertIsNone(lights.receive((0xBB, 5, 4)))
        self.assertEqual(lights.receive((0xBB, 4, 4)), (0x91, 0x30, 127))  # Start state after connecting.
        self.assertEqual(lights.receive((0xBB, 5, 47)), None)
        self.assertEqual(lights.receive((0xBB, 5, 0)), (0x92, 0x30, 0))
        self.assertIsNone(MixerCommands().translate((0xB0, 3, 64), 0))
        mixer = MixerCommands(software_master=True)
        self.assertEqual(mixer.translate((0xB0, 0x23, 1), 0), ())
        self.assertEqual(mixer.translate((0xB0, 3, 64), .001), ((0xB6, 8, 64), (0xB6, 0x28, 1)))
        self.assertEqual(mixer.translate((0xB0, 0x23, 2), .01), ())
        self.assertEqual(mixer.flush(.02), [(0xB6, 8, 64), (0xB6, 0x28, 2)])

    def test_encoder_uses_signed_direction_and_does_not_send_jog(self):
        controls = ControllerCommands(decks=True)
        for status, dest, down, up in ((0xB1, 0x90, 0x12, 0x13), (0xB2, 0x91, 0x12, 0x13),
                                       (0xB4, 0x90, 0x61, 0x62), (0xB5, 0x91, 0x61, 0x62)):
            self.assertEqual(controls.translate((status, 0x0E, 0)), ())
            for value, note in ((1, up), (0x3F, up), (0x40, down), (0x7F, down)):
                self.assertEqual(controls.translate((status, 0x0E, value)), ((dest, note, 127), (dest, note, 0)))
            self.assertIsNone(controls.translate((status, 9, 127)))

    def test_quantize_feedback_only_from_second_port_and_per_deck(self):
        led = LedFeedback(decks=True)
        self.assertIsNone(led.receive((0x90, 0x35, 127)))
        self.assertIsNone(led.receive((0x90, 0x0D, 127), quantize_port=True))
        self.assertIsNone(led.receive((0x92, 0x35, 127), quantize_port=True))
        self.assertEqual(led.receive((0x90, 0x35, 127), quantize_port=True), (0x91, 2, 127))
        self.assertEqual(led.receive((0x91, 0x35, 127), quantize_port=True), (0x92, 2, 127))
        self.assertEqual(led.receive((0x80, 0x35, 127), quantize_port=True), (0x91, 2, 0))

    def test_startup_assigns_both_decks_without_a_physical_switch_event(self):
        mixer = MixerCommands()
        mixer.translate((0xB0, 0, 64), 0)
        mixer.translate((0xB0, 0x20, 17), .001)
        self.assertEqual(mixer.initialize_crossfader(True),
                         ((0x90, 0x16, 127), (0x90, 0x16, 0), (0x91, 0x18, 127), (0x91, 0x18, 0),
                          (0xB6, 0x1F, 64), (0xB6, 0x3F, 17)))
        self.assertEqual(mixer.translate((0x90, 0x18, 127), .01), ())
        bypass = ((0x90, 0x1D, 127), (0x90, 0x1D, 0), (0x91, 0x1D, 127), (0x91, 0x1D, 0))
        self.assertEqual(MixerCommands().initialize_crossfader(False), bypass)
        mixer.translate((0x90, 0x18, 0), .02)
        self.assertEqual(mixer.initialize_crossfader(True), bypass)
