import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from rekordjog500.pad_direct import fx_lower_target
from rekordjog500.pad_mapping import PAD_FX_FUNCTIONS
from rekordjog500.pad_mapping import (BANKS, DEVICE_BANK_FUNCTION, FUNCTION_DEVICE_BANKS, HERCULES_PALETTE,
                                      PadCommands, PadFeedback, PadLayout, nearest_color, read_color_map)
from rekordjog500.sx2_led_probe import HOT_CUE_NOTES, MixerCueFeedback


class PadMappingTest(unittest.TestCase):
    def test_auxiliary_cue_colors_keep_bank_and_deck_state_independent(self):
        pads = PadFeedback()
        feedback = MixerCueFeedback(pads)
        self.assertEqual(feedback.receive((0x9E, 0x24, 1)), ())
        feedback.receive((0x9B, 0, 127), now=1)
        feedback.primary_load(0, True, now=1.02)
        feedback.primary_load(1, True, now=1.03)
        feedback.receive((0x9B, 1, 127), now=1.04)
        for note, (deck, pad) in HOT_CUE_NOTES.items():
            led = (0x96 + deck, pad)
            self.assertEqual(feedback.receive((0x9E, note, 1)), [(*led, 3), (led[0], pad + 8, 3)])
            self.assertIsNone(pads.receive((0x97 + deck, pad, 127)))
            self.assertIsNone(pads.receive((0x97 + deck, pad + 8, 127)))
        self.assertEqual(pads.receive((0x90, BANKS[3].selector, 127)), (0x91, 0x12, 127))
        self.assertEqual(pads.receive((0x97, 0x30, 127)), (0x96, 0x30, BANKS[3].color))
        self.assertEqual(feedback.receive((0x9E, 0x24, 42)), [(0x96, 0, 0x60), (0x96, 8, 0x60)])
        self.assertEqual(feedback.receive((0x8E, 0x24, 64)), [(0x96, 0, 0), (0x96, 8, 0)])
        self.assertIsNone(pads.receive((0x97, 0, 127)))
        self.assertEqual(feedback.receive((0x9E, 0x24, 127)), [(0x96, 0, 0x60), (0x96, 8, 0x60)])
        self.assertEqual(len(feedback.primary_load(0, True, now=2)), 16)
        self.assertEqual(feedback.receive((0x9E, 0x24, 42)), ())  # Old feedback without a color-port load.
        self.assertEqual(pads.last[0x97, 0], 3)
        self.assertEqual(pads.last[0x96, 0x30], BANKS[3].color)
        feedback.receive((0x9B, 0, 127), now=2.01)
        self.assertEqual(feedback.receive((0x9E, 0x24, 1)), [(0x96, 0, 3), (0x96, 8, 3)])
        self.assertEqual(feedback.primary_load(0, True, now=2.02), [(0x96, 0, 0), (0x96, 8, 0)])
        self.assertEqual(feedback.receive((0x9E, 0x24, 42)), ())
        feedback.receive((0x9B, 0, 127), now=2.03)
        self.assertEqual(feedback.receive((0x9E, 0x24, 1)), [(0x96, 0, 3), (0x96, 8, 3)])
        self.assertEqual(feedback.invalidate(0), [(0x96, 0, 0), (0x96, 8, 0)])

    def test_all_pads_on_both_decks_and_each_bank(self):
        """Every device bank (8 keys) on both decks: Rekordbox side and lamp side."""
        controls = PadCommands()
        led = PadFeedback()
        layout = PadLayout()
        self.assertEqual(DEVICE_BANK_FUNCTION, (0, 1, 7, 3, 4, 5, 2, 3))
        for deck in (0, 1):
            for device, function in enumerate(DEVICE_BANK_FUNCTION):
                bank = BANKS[function]
                button = (0x91 + deck, 0x0F + device)
                mode = (0x90 + deck, bank.selector)
                self.assertEqual(controls.translate((*button, 127)), ((*mode, 127),))
                self.assertEqual(controls.translate((*button, 0)), ((*mode, 0),))
                for layer in (0, 8):
                    for pad in range(8):
                        source = (0x96 + deck, 16 * device + layer + pad)
                        target = (0x97 + deck, bank.note_base + layer + pad)
                        if layer and function in PAD_FX_FUNCTIONS:         # effects 9 to 16: functions of their own
                            target = fx_lower_target(deck, function, pad)
                        enabled = layer == 0 or bank.shift_action
                        self.assertEqual(controls.translate((*source, 127)), ((*target, 127),) if enabled else ())
                        self.assertEqual(controls.translate((*source, 0)), ((*target, 0),) if enabled else ())
                # Rekordbox -> device: the function's lamp and pads land on the device bank(s).
                led.receive((*mode, 0))
                self.assertEqual(led.receive((*mode, 127)), (0x91 + deck, 0x0F + function, 127))
                for pad in range(8):
                    led.receive((0x97 + deck, bank.note_base + pad, 0))
                    packet = led.receive((0x97 + deck, bank.note_base + pad, 127))
                    self.assertEqual(packet, (0x96 + deck, 16 * function + pad, bank.color))
                    expected = {(0x96 + deck, 16 * d + pad, bank.color) for d in FUNCTION_DEVICE_BANKS[function]}
                    self.assertEqual(set(layout.to_device(packet)), expected)
        self.assertEqual(FUNCTION_DEVICE_BANKS[6], ())

    def test_new_arrangement_pads_and_lamps(self):
        layout = PadLayout()
        names = {BANKS[f].note_base: n for f, n in ((0, "hot"), (1, "fx1"), (2, "slicer"), (3, "sampler"),
                                                    (4, "sloop"), (5, "fx2"), (7, "jump"))}
        controls = PadCommands()
        # key -> (without SHIFT, with SHIFT) as the pad note base Rekordbox receives
        for key, normal, shifted in ((0, "hot", "sloop"), (1, "fx1", "fx2"), (2, "jump", "slicer"),
                                     (3, "sampler", "sampler")):
            for index, expected in ((key, normal), (key + 4, shifted)):
                packet = controls.translate((0x91, 0x0F + index, 127))
                self.assertEqual(packet[0][1], next(b.selector for b in BANKS if names.get(b.note_base) == expected))
                controls.translate((0x91, 0x0F + index, 0))
                pad = controls.translate((0x96, index * 16 + 2, 127))
                if pad:
                    self.assertEqual(names[pad[0][1] & 0x70], expected)
                    controls.translate((0x96, index * 16 + 2, 0))
        # Velocity Sampler has no key and no lamp or pad light.
        self.assertEqual(layout.to_device((0x96, 0x61, 0x60)), ())
        self.assertEqual(layout.to_device((0x91, 0x0F + 6, 127)), ())
        # Beat Jump function bank 7 shows on device bank 2, Slicer function bank 2 on device bank 6.
        self.assertEqual(layout.to_device((0x96, 0x73, 0x74)), ((0x96, 0x23, 0x74),))
        self.assertEqual(layout.to_device((0x97, 0x25, 5)), ((0x97, 0x65, 5),))
        self.assertEqual(layout.to_device((0x91, 0x0F + 7, 127)), ((0x91, 0x0F + 2, 127),))
        self.assertEqual(layout.to_device((0x92, 0x0F + 2, 127)), ((0x92, 0x0F + 6, 127),))
        # Other packets pass unchanged.
        for other in ((0x91, 0x30, 127), (0x91, 0x02, 127), (0x90, 0x04, 5), (0x92, 0x1C, 127)):
            self.assertEqual(layout.to_device(other), (other,))

    def test_sampler_has_two_keys_and_the_lamp_follows_the_pressed_one(self):
        layout = PadLayout()
        self.assertEqual(layout.to_device((0x91, 0x12, 127)), ((0x91, 0x12, 127), (0x91, 0x16, 0)))
        self.assertEqual(layout.mode_pressed(0, 7), ((0x91, 0x16, 0x7F), (0x91, 0x12, 0)))   # SHIFT+SAMPLER
        self.assertEqual(layout.mode_pressed(0, 7), ())
        self.assertEqual(layout.to_device((0x91, 0x12, 127)), ((0x91, 0x16, 127), (0x91, 0x12, 0)))
        self.assertEqual(layout.to_device((0x91, 0x12, 0)), ((0x91, 0x16, 0), (0x91, 0x12, 0)))   # off: both
        self.assertEqual(layout.mode_pressed(0, 3), ())          # Sampler not lit: Rekordbox's echo does it
        self.assertEqual(layout.to_device((0x91, 0x12, 127)), ((0x91, 0x12, 127), (0x91, 0x16, 0)))
        self.assertEqual(layout.mode_pressed(1, 5), ())            # other keys: nothing to correct
        self.assertEqual(layout.to_device((0x92, 0x12, 127)), ((0x92, 0x12, 127), (0x92, 0x16, 0)))   # deck 2 own
        # Both Sampler banks show the same pad colors.
        self.assertEqual(layout.to_device((0x96, 0x31, 0x63)), ((0x96, 0x31, 0x63), (0x96, 0x71, 0x63)))

    def test_bank_switch_and_shift_release_cannot_retrigger_held_pad(self):
        controls = PadCommands()
        self.assertEqual(controls.translate((0x96, 0x0B, 127)), ((0x97, 0x0B, 127),))
        self.assertEqual(controls.translate((0x91, 0x14, 127)), ((0x90, 0x6B, 127),))
        self.assertEqual(controls.translate((0x96, 0x53, 127)), ())
        self.assertEqual(controls.translate((0x97, 0x03, 127)), ((0x98, 0x03, 127),))
        self.assertEqual(controls.translate((0x86, 0x53, 69)), ((0x97, 0x0B, 0),))
        self.assertEqual(controls.translate((0x96, 0x03, 0)), ())
        self.assertEqual(controls.translate((0x91, 0x10, 0)), ((0x90, 0x6B, 0),))
        self.assertEqual(controls.release(), [(0x98, 0x03, 0)])

    def test_unassigned_shift_and_other_midi_classes(self):
        controls = PadCommands()
        self.assertEqual(controls.translate((0x96, 0x68, 127)), ())  # Slicer SHIFT is unassigned.
        self.assertEqual(controls.translate((0x96, 0x60, 127)), ())
        self.assertEqual(controls.translate((0x96, 0x60, 0)), ())
        self.assertEqual(controls.translate((0x96, 0x60, 127)), ((0x97, 0x20, 127),))
        self.assertIsNone(controls.translate((0xB1, 0x09, 1)))
        self.assertIsNone(controls.translate((0x91, 0x40, 127)))  # Extra long-press mode alias.

    def test_rgb_palette_and_feedback_from_mouse(self):
        for code, rgb in HERCULES_PALETTE.items():
            self.assertEqual(nearest_color(rgb), code)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "colors.json"
            path.write_text('{"08":"#ff8800","0A":"#00ffff"}', encoding="utf-8")
            led = PadFeedback(read_color_map(path))
            self.assertEqual(led.receive((0x98, 0x00, 0x08)), (0x97, 0x00, 0x74))
            self.assertEqual(led.receive((0x98, 0x00, 0x0A)), (0x97, 0x00, 0x1F))
            self.assertIsNone(led.receive((0x98, 0x00, 0x0A)))
            self.assertIsNone(led.receive((0x98, 0x00, 0x45)))
            self.assertEqual(led.receive((0x98, 0x00, 0)), (0x97, 0x00, 0))
            self.assertEqual(led.receive((0x91, 0x69, 127)), (0x92, 0x16, 127))
            path.write_text('{"00":"#ffffff"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                read_color_map(path)

