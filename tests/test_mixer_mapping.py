import csv
import unittest
from pathlib import Path

from rekordjog500.controller_mapping import ControllerCommands, LedFeedback
from rekordjog500.mixer_mapping import MixerCommands


class MixerMappingTest(unittest.TestCase):
    def test_endpoints_and_lsb_steps_are_forwarded_without_compensation(self):
        mixer = MixerCommands()
        for cc, target in ((0x00, 0x13), (0x04, 0x07)):
            for value in (0, 1, 1637, 8191, 8192, 8193, 14746, 16382, 16383):
                msb, lsb = divmod(value, 128)
                self.assertEqual(mixer.translate((0xB1, cc, msb), 0), ())
                self.assertEqual(mixer.translate((0xB1, cc + 32, lsb), .001),
                                 ((0xB0, target, msb), (0xB0, target + 32, lsb)))

    def test_each_control_preserves_both_bytes_on_both_decks(self):
        mixer = MixerCommands()
        for deck in (0, 1):
            for source, status, code in ((0, 0xB0 + deck, 0x13), (2, 0xB0 + deck, 0x0F),
                                         (3, 0xB0 + deck, 0x0B), (4, 0xB0 + deck, 0x07),
                                         (5, 0xB0 + deck, 0x04), (1, 0xB6, 0x17 + deck)):
                self.assertEqual(mixer.translate((0xB1 + deck, source, 37), 0), ())
                self.assertEqual(mixer.translate((0xB1 + deck, source + 0x20, 91), .001),
                                 ((status, code, 37), (status, code + 0x20, 91)))
        self.assertIsNone(mixer.deadline)

    def test_interleaving_partial_bytes_and_timeout(self):
        mixer = MixerCommands()
        self.assertEqual(mixer.translate((0xB1, 0x21, 107), 0), ())
        self.assertEqual(mixer.translate((0xB2, 0x21, 12), .001), ())
        self.assertEqual(mixer.translate((0xB1, 1, 63), .002), ((0xB6, 0x17, 63), (0xB6, 0x37, 107)))
        self.assertEqual(mixer.flush(.005), [])
        self.assertEqual(mixer.translate((0xB2, 1, 19), .006), ())
        self.assertEqual(mixer.flush(.009), [])
        self.assertEqual(mixer.flush(.010), [(0xB6, 0x18, 19), (0xB6, 0x38, 12)])
        self.assertEqual(mixer.translate((0xB2, 1, 19), .020), ())
        self.assertEqual(mixer.flush(.0241), [])
        self.assertEqual(mixer.translate((0xB1, 5, 0x7F), .030), ())
        self.assertEqual(mixer.flush(.0341), [(0xB0, 4, 127), (0xB0, 0x24, 0)])

    def test_crossfader_curve_and_enable(self):
        mixer = MixerCommands()
        self.assertEqual(mixer.translate((0xB0, 0x00, 127), 0), ())
        self.assertEqual(mixer.translate((0xB0, 0x20, 127), .001),
                         ((0xB6, 0x1F, 127), (0xB6, 0x3F, 127)))
        self.assertEqual(mixer.translate((0xB0, 0x0B, 127), 0), ((0xB6, 1, 127), (0xB6, 0x21, 127)))
        self.assertEqual(mixer.translate((0xB0, 0x0B, 0), 0), ((0xB6, 1, 0), (0xB6, 0x21, 0)))
        self.assertEqual(mixer.translate((0x90, 0x18, 0), 0),
                         ((0x90, 0x1D, 127), (0x90, 0x1D, 0), (0x91, 0x1D, 127), (0x91, 0x1D, 0)))
        self.assertEqual(mixer.translate((0xB0, 0x00, 0x43), .010), ())
        self.assertEqual(mixer.translate((0xB0, 0x20, 0x25), .011), ())
        self.assertEqual(mixer.translate((0x90, 0x18, 127), .02),
                         ((0x90, 0x16, 127), (0x90, 0x16, 0), (0x91, 0x18, 127), (0x91, 0x18, 0),
                          (0xB6, 0x1F, 0x43), (0xB6, 0x3F, 0x25)))
        self.assertEqual(mixer.translate((0x90, 0x18, 127), .03), ())

    def test_hardware_audio_controls_remain_local(self):
        mixer = MixerCommands()
        for code in (3, 4, 5, 0x23, 0x24, 0x25):
            self.assertIsNone(mixer.translate((0xB0, code, 64), 0))
        self.assertIsNone(mixer.translate((0xB1, 8, 64), 0))  # Existing tempo route
        self.assertIsNone(mixer.translate((0xB1, 9, 1), 0))   # Existing jog route

    def test_headphone_cue_and_vu_feedback(self):
        controls, feedback = ControllerCommands(mixer=True), LedFeedback(mixer=True)
        for deck in (0, 1):
            self.assertEqual(controls.translate((0x91 + deck, 0x0C, 127)), ((0x90 + deck, 0x54, 127),))
            self.assertEqual(controls.translate((0x91 + deck, 0x0C, 0)), ((0x90 + deck, 0x54, 0),))
            self.assertEqual(feedback.receive((0x90 + deck, 0x54, 127)), (0x91 + deck, 0x0C, 127))
            self.assertEqual(feedback.receive((0x80 + deck, 0x54, 127)), (0x91 + deck, 0x0C, 0))
            self.assertEqual(feedback.receive((0xB0 + deck, 2, 93)), (0xB1 + deck, 0x40, 93))
            self.assertIsNone(feedback.receive((0xB0 + deck, 2, 93)))
            self.assertEqual(feedback.receive((0xB0 + deck, 2, 0)), (0xB1 + deck, 0x40, 0))
        self.assertEqual(controls.translate((0x90, 2, 127)), ((0x96, 0x63, 127),))
        self.assertEqual(controls.translate((0x90, 2, 0)), ((0x96, 0x63, 0),))
        self.assertIsNone(feedback.receive((0x96, 0x63, 127)))

    def test_shift_from_other_deck_selects_sort_and_release_keeps_target(self):
        controls = ControllerCommands()
        controls.translate((0x92, 0x04, 127))
        self.assertEqual(controls.translate((0x91, 0x0D, 127)), ((0x96, 0x58, 127),))
        controls.translate((0x92, 0x04, 0))
        self.assertEqual(controls.translate((0x91, 0x0D, 0)), ((0x96, 0x58, 0),))
        self.assertEqual(controls.translate((0x91, 0x0D, 127)), ((0x96, 0x46, 127),))
        self.assertEqual(controls.translate((0x91, 0x0D, 0)), ((0x96, 0x46, 0),))
        controls.translate((0x91, 0x04, 127))
        self.assertEqual(controls.translate((0x92, 0x0D, 127)), ((0x96, 0x59, 127),))

    @unittest.skipUnless(Path("captures/phase2-abnahme-01.csv").is_file(), "local capture absent")
    def test_recorded_left_load_with_right_shift_routes_to_sort(self):
        controls = ControllerCommands()
        path = Path("captures/phase2-abnahme-01.csv")
        window = []
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["stage"] != "input":
                    continue
                at = float(row["seconds"])
                if 667.6 <= at <= 670.9:
                    window.append(tuple(bytes.fromhex(row["input"])))
        self.assertIn((0x92, 0x04, 127), window)
        self.assertIn((0x91, 0x0D, 127), window)
        load = [packet for raw in window for packet in controls.translate(raw) or () if packet[0] == 0x96]
        self.assertEqual(load, [(0x96, 0x59, 127), (0x96, 0x59, 0)] * 2
                         + [(0x96, 0x58, 127), (0x96, 0x58, 0)])
