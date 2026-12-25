import unittest

from rekordjog500.pad_mapping import PadFeedback, ShiftLayer


def feed(layer, leds):
    out = []
    for led in leds:
        out.extend(layer.expand(led))
    return out


class ShiftLayerTest(unittest.TestCase):
    def test_every_normal_change_is_mirrored_once_with_the_same_color(self):
        layer = ShiftLayer()
        self.assertEqual(feed(layer, [(0x96, 0x10, 0x1F)]), [(0x96, 0x10, 0x1F), (0x96, 0x18, 0x1F)])   # Pad FX 1, pad 1
        self.assertEqual(feed(layer, [(0x96, 0x10, 0x1F)]), [(0x96, 0x10, 0x1F)])                       # unchanged: no second mirror
        self.assertEqual(feed(layer, [(0x96, 0x10, 0x12)]), [(0x96, 0x10, 0x12), (0x96, 0x18, 0x12)])    # weak step follows
        self.assertEqual(feed(layer, [(0x96, 0x10, 0)]), [(0x96, 0x10, 0), (0x96, 0x18, 0)])             # off follows at once
        self.assertEqual(feed(layer, [(0x97, 0x37, 0x63)]), [(0x97, 0x37, 0x63), (0x97, 0x3F, 0x63)])    # deck 2, pad 8

    def test_rekordbox_reports_for_the_shift_layer_are_never_shown(self):
        layer = ShiftLayer()
        slicer_start = [(0x96, 0x2C, 0x1C), (0x96, 0x2D, 0x1C), (0x97, 0x2C, 0x1C), (0x97, 0x2D, 0x1C)]   # 97/98 2C, 2D on the SHIFT layer
        self.assertEqual(feed(layer, slicer_start), [])
        self.assertEqual(feed(layer, [(0x96, 0x08, 0x60)]), [])
        self.assertEqual(layer.last, {})

    def test_other_leds_pass_unchanged(self):
        layer = ShiftLayer()
        for led in ((0x90, 0x04, 2), (0x91, 0x30, 127), (0x92, 0x1C, 127), (0xB1, 0x40, 9)):
            self.assertEqual(feed(layer, [led]), [led])

    def test_normal_layer_changes_while_the_shift_layer_sleeps(self):
        # Slicer: the current slice moves; the SHIFT layer follows, also pads 5 and 6 stay what pad 5 and 6 are
        layer = ShiftLayer()
        out = feed(layer, [(0x96, 0x20, 0x1C), (0x96, 0x21, 0x10), (0x96, 0x20, 0x10), (0x96, 0x21, 0x1C)])
        shifted = [led for led in out if led[1] & 8]
        self.assertEqual(shifted, [(0x96, 0x28, 0x1C), (0x96, 0x29, 0x10), (0x96, 0x28, 0x10), (0x96, 0x29, 0x1C)])

    def test_unchanged_zero_is_not_sent_to_the_shift_layer(self):
        layer = ShiftLayer()
        self.assertEqual(feed(layer, [(0x96, 0x03, 0)]), [(0x96, 0x03, 0)])

    def test_with_pad_feedback_off_switches_both_layers_off(self):
        pads, layer = PadFeedback(), ShiftLayer()
        pads.deck_loaded[0] = True
        led = pads.receive((0x97, 0x20 + 3, 0x7F))     # slicer pad 4 on deck 1 (binary)
        out = feed(layer, [led] if led else [])
        led = pads.receive((0x97, 0x20 + 3, 0))
        out += feed(layer, [led] if led else [])
        lit = [l for l in out if l[2]]
        self.assertTrue(all(l[1] in (0x23, 0x2B) for l in out))
        self.assertEqual(out[-2:], [(0x96, 0x23, 0), (0x96, 0x2B, 0)])
        self.assertTrue(lit)


if __name__ == "__main__":
    unittest.main()


class ArrangementShiftTest(unittest.TestCase):
    def test_every_function_mirrors_on_its_device_banks_and_changes_are_sent_once(self):
        from rekordjog500.pad_mapping import FUNCTION_DEVICE_BANKS, PadLayout

        layout, shift = PadLayout(), ShiftLayer()

        def out(led):
            return [p for converted in layout.to_device(led) for p in shift.expand(converted)]

        for function, devices in ((f, d) for f, d in FUNCTION_DEVICE_BANKS.items() if f < 8):
            sent = out((0x96, function * 16 + 3, 0x74))
            self.assertEqual(sorted(sent), sorted([(0x96, d * 16 + 3, 0x74) for d in devices]
                                                  + [(0x96, d * 16 + 11, 0x74) for d in devices]))
            self.assertEqual(out((0x96, function * 16 + 3, 0x74)), [] if not devices else
                             [(0x96, d * 16 + 3, 0x74) for d in devices])   # normal layer repeats, SHIFT not
            self.assertEqual(out((0x96, function * 16 + 11, 5)), [])          # Rekordbox's own SHIFT layer
        # Sampler on both keys, then a color change reaches both banks and both layers again
        sent = out((0x97, 0x30, 0x1F))
        self.assertEqual(sorted(sent), [(0x97, 0x30, 0x1F), (0x97, 0x38, 0x1F), (0x97, 0x70, 0x1F), (0x97, 0x78, 0x1F)])
