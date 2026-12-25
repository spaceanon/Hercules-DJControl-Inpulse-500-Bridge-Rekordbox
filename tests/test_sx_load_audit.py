import csv
import unittest
from pathlib import Path

from rekordjog500.position_probe import Point
from rekordjog500.sx_load_audit import audio_windows, gestures


class LoadAuditTests(unittest.TestCase):
    def test_play_and_cue_feedback_do_not_break_a_gesture_and_load_is_per_deck(self):
        source = [
            (0., "midi_out_loaded_applied", "9B 00 7F"),
            (.1, "midi_out_vinyl", "90 0D 7F"),
            (.2, "sdk_end", "90 36 7F"),
            (.23, "sdk_end", "B0 22 42"),
            (.24, "midi_out_cue", "90 0C 00"),
            (.25, "midi_out_play", "90 0B 7F"),
            (.26, "midi_out_loaded_applied", "9B 01 7F"),
            (.27, "sdk_end", "B0 22 43"),
            (.28, "sdk_end", "90 36 00"),
            (.30, "midi_out_loaded_applied", "9B 00 7F"),
            (.32, "midi_out_vinyl", "90 0D 00"),
            (.34, "sdk_end", "B0 23 43"),
            (.36, "sdk_end", "B1 21 43"),
        ]
        scratch, platter, rim = gestures(dict(seconds=at, stage=kind, output=midi)
                                         for at, kind, midi in source)
        self.assertEqual((scratch.load, scratch.packets, scratch.vinyl_led, scratch.released,
                          scratch.next_action), (1, 2, "7F", .28, .30))
        self.assertEqual((platter.deck, platter.load, platter.vinyl_led, platter.cue_led, platter.play_led),
                         (1, 2, "00", "00", "7F"))
        self.assertEqual((rim.deck, rim.load_at), (2, .26))

    def test_live_capture_reaches_scratch_and_bend_after_second_load(self):
        capture = Path(__file__).resolve().parents[1] / "captures" / "sx-geometric-state-01.csv"
        if not capture.is_file():
            self.skipTest("original hardware capture is stored locally")
        with capture.open(encoding="utf-8-sig", newline="") as stream:
            observed = gestures(csv.DictReader(stream))
        scratch = next(item for item in observed if item.load == 2 and item.address == 0x22)
        bend = next(item for item in observed if item.load == 2 and item.address == 0x23)
        self.assertEqual((scratch.vinyl_led, scratch.touching, scratch.released),
                         ("7F", True, 470.963803))
        self.assertEqual((bend.vinyl_led, bend.touching, bend.start), ("00", False, 535.256224))

    def test_audio_estimates_large_backwards_jump_but_does_not_infer_silence_as_zero(self):
        rows = [dict(seconds=2, stage="sdk_end", output="B0 22 42")]
        gesture, = gestures(rows)
        points = [Point(i / 100, i / 100 + (8 if i < 200 else 0)) for i in range(160, 240)]
        times = [point.time for point in points]
        quality, before, after, delta = audio_windows(gesture, times, points, 0)
        self.assertEqual(quality, "measured")
        self.assertGreater(before, 9.5)
        self.assertLess(after, 2.4)
        self.assertAlmostEqual(delta, -8)
        silent = [Point(point.time, point.position if point.time < 2 else None) for point in points]
        self.assertEqual(audio_windows(gesture, times, silent, 0), ("too-few-positions", None, None, None))
