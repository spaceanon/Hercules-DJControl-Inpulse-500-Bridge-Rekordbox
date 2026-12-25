import unittest

from rekordjog500.pad_colors import BRIGHT_BY_INDEX, PAD_CODE_BY_INDEX, WEAK_OF, hot_cue_code, pad_code
from rekordjog500.pad_mapping import BANKS, BEAT_JUMP_COLORS, DIM_OF, SLICER_HIGHLIGHT, PadFeedback
from rekordjog500.pad_metadata import cue_indexed_color, indexed_color
from rekordjog500.performance_feedback import MixerPadFeedback, PAD_OUTPUTS

# Mixer-port note of pad 1 of each bank and deck 1 (SX2 layout), derived from the profile table.
FIRST_PAD = {bank: next(key for key, value in PAD_OUTPUTS.items() if value == (0x96, bank * 16))
             for bank in range(8)}


class OneTableForAllModesTest(unittest.TestCase):
    def test_live_and_stored_colors_agree_in_every_mode(self):
        for index in range(1, 65):
            self.assertEqual(indexed_color(index), pad_code(index), index)          # stored (FX, sampler)
            self.assertEqual(PAD_CODE_BY_INDEX[index], pad_code(index))
        for index in range(1, 63):
            self.assertEqual(pad_code(index), hot_cue_code(index), index)           # same table as Hot Cue
        self.assertEqual((pad_code(63), pad_code(64)), (0, 0x7F))                   # black = off, white
        self.assertIsNone(indexed_color(99))
        self.assertIsNone(indexed_color("x"))

    def test_hot_cue_is_unchanged(self):
        self.assertEqual((BRIGHT_BY_INDEX[63], BRIGHT_BY_INDEX[64], hot_cue_code(63)), (0x7F, 0x7F, 0x7F))
        self.assertEqual((cue_indexed_color(63), cue_indexed_color(64)), (0, 0x7F))
        for index, code in ((0x31, 0x63), (0x38, 0x43), (0x3C, 0x4B), (0x2A, 0x60), (0x26, 0x74), (0x27, 0x74)):
            self.assertEqual(hot_cue_code(index), code)

    def test_weak_step_comes_from_the_same_table_for_every_color(self):
        self.assertEqual(DIM_OF, WEAK_OF)
        for index in range(1, 63):
            self.assertIn(pad_code(index), DIM_OF)

    def test_live_colors_of_every_other_mode_use_the_table(self):
        for bank in (1, 2, 3, 4, 5, 6, 7):
            pads = PadFeedback()
            mixer = MixerPadFeedback(pads)
            pads.deck_loaded[0] = True
            status, note = FIRST_PAD[bank]
            for index in (0x31, 0x38, 0x16, 0x2A, 9):
                if bank == 2 and index == 0x31:
                    continue
                led = mixer.receive((status & 0xEF | 0x10, note, index))
                if bank == 7:      # Beat Jump: fixed colors per pad (pressed state tested in test_performance_feedback)
                    self.assertEqual(pads.pad_color((0x96, 0x70)), BEAT_JUMP_COLORS[0])
                    continue
                expected = pad_code(index)
                self.assertEqual(led[0], (0x96, bank * 16, expected), (bank, index))     # Slicer then also dims the rest

    def test_stored_fx_and_sampler_colors_equal_the_live_colors(self):
        for bank in (1, 3, 5, 6):
            for index in (0x31, 0x16, 0x20, 0x3E, 0x2A, 1):
                self.assertEqual(indexed_color(index), mixer_live(bank, index), (bank, index))

    def test_special_cases_stay(self):
        self.assertEqual(SLICER_HIGHLIGHT, 0x7F)                    # index 64 flash is white and never a deck color
        pads = PadFeedback()
        self.assertFalse(pads.learn_slicer_color((0x96, 0x20), SLICER_HIGHLIGHT))
        self.assertEqual(BEAT_JUMP_COLORS, (0x74, 0x74, 0x60, 0x60, 0x60, 0x60, 0x74, 0x74))
        self.assertEqual([DIM_OF[c] for c in BEAT_JUMP_COLORS], [0x4C, 0x4C, 0x40, 0x40, 0x40, 0x40, 0x4C, 0x4C])
        self.assertEqual(len(BANKS), 8)


class BeatJumpColorsTest(unittest.TestCase):
    ORDER = ("orange", "orange", "red", "red", "red", "red", "orange", "orange")   # 4, 8, 16, 32 back/forward

    def test_fixed_colors_weak_at_rest_bright_while_pressed_on_both_decks(self):
        bright = {"orange": 0x74, "red": 0x60}
        weak = {"orange": 0x4C, "red": 0x40}
        for deck in (0, 1):
            pads = PadFeedback()
            self.assertEqual(pads.pad_color((0x96 + deck, 0x70)), 0)       # no track: like the other modes
            pads.deck_loaded[deck] = True
            for pad, name in enumerate(self.ORDER):
                address = (0x96 + deck, 0x70 + pad)
                self.assertEqual(pads.pad_color(address), weak[name], pad)
                pads.receive((0x97 + deck, 0x40 + pad, 127))              # pressed
                self.assertEqual(pads.pad_color(address), bright[name], pad)
                pads.receive((0x97 + deck, 0x40 + pad, 0))                # released
                self.assertEqual(pads.pad_color(address), weak[name], pad)
                self.assertEqual(pads.pad_color((0x96 + deck, 0x78 + pad)), weak[name])   # SHIFT layer


def mixer_live(bank, index):
    pads = PadFeedback()
    mixer = MixerPadFeedback(pads)
    status, note = FIRST_PAD[bank]
    pads.deck_loaded[0] = True
    return mixer.receive((status & 0xEF | 0x10, note, index))[0][2]


if __name__ == "__main__":
    unittest.main()
