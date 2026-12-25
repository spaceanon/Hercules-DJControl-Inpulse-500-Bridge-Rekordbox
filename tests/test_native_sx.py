import csv
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace

from rekordjog500.__main__ import live
from rekordjog500.app_probe import native_search_trials
from rekordjog500.audio_response import match_distances
from rekordjog500.definitions import uses_ddj_sx_port
from rekordjog500.input_events import InputEvents
from rekordjog500.translate import Translator


class NativeSXTest(unittest.TestCase):
    def test_follow_vinyl_changes_the_held_touch_without_echo(self):
        test = Translator(ddj_sx_jog=True, ddj_sx_bend="native", ddj_sx_vinyl_sync=True)
        test.feed((0x91, 8, 127), 0)
        self.assertEqual(test.follow_vinyl(0, False), [(0x90, 0x36, 0)])
        self.assertEqual(test.follow_vinyl(0, False), [])
        self.assertEqual(test.feed((0xB1, 10, 1), .003), [(0xB0, 0x23, 65)])
        self.assertEqual(test.follow_vinyl(0, True), [(0x90, 0x36, 127)])
        self.assertEqual(test.feed((0xB1, 10, 1), .005), [(0xB0, 0x22, 65)])
        self.assertEqual(test.feed((0x91, 8, 0), .006), [(0x90, 0x36, 0)])

    def test_feedback_deduplicates_and_discards_only_affected_decks_obsolete_jog(self):
        now = perf_counter()
        events = InputEvents(touch="note")
        translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native")
        translator.feed((0x91, 8, 127), now)
        events.put(now, 0, (0xB1, 10, 1))
        events.put(now, 0, (0xB2, 9, 1))
        events.put_vinyl_feedback(now, 0, False)
        events.put(now, 0, (0xB1, 10, 1))
        events.put_vinyl_feedback(now, 0, False)
        output = []
        live(SimpleNamespace(events=events, error=None), translator, output.append,
             perf_counter() + .01, jog_max_age=1)
        self.assertEqual(output, [(0xB1, 0x21, 65), (0x90, 0x36, 0), (0xB0, 0x23, 65)])
        self.assertEqual(events.drops, {"vinyl-feedback": 1})

    def test_shift_target_selects_search_address_and_leaves_scratch_untouched(self):
        for mode, edge, top in (("native", 0x26, 0x1F), ("platter", 0x1F, 0x1F),
                                ("wheel", 0x26, 0x26)):
            test = Translator(ddj_sx_jog=True, ddj_sx_bend="native", search_target=mode)
            self.assertEqual(test.feed((0xB4, 9, 1), 0), [(0xB0, edge, 68)])
            self.assertEqual(test.feed((0xB4, 10, 1), .002), [(0xB0, top, 68)])
            self.assertEqual(test.feed((0xB1, 9, 1), .003), [(0xB0, 0x21, 65)])
            self.assertTrue(uses_ddj_sx_port((0xB0, 0x03, 32)))
            self.assertTrue(uses_ddj_sx_port((0x90, 0x43, 0)))

    def test_matrix_has_equal_units_and_an_explicit_single_neutral_variant(self):
        trials = {trial.label: trial for trial in native_search_trials(1)}
        for ms, count in ((3, 120), (5, 72), (8, 45)):
            for direction, sign in (("cw", 1), ("ccw", -1)):
                trial = trials[f"01-cc26-{ms}ms-equal-units-{direction}"]
                self.assertEqual(len(trial.events), count)
                self.assertEqual(sum(p[2] - 64 for _, p in trial.events), sign * 2160)
                self.assertAlmostEqual(trial.events[1][0], ms / 1000)
        neutral = trials["01-cc26-5ms-neutral-cw"]
        end, last = neutral.events[-1]
        self.assertAlmostEqual(end - neutral.duration, .008)
        self.assertEqual(last, (0xB0, 0x26, 64))
        self.assertEqual(sum(p[2] == 64 for _, p in neutral.events), 1)
        for mode, address in (("cc26", 0x26), ("cc1f", 0x1F)):
            events = trials[f"01-{mode}-address-check-cw"].events
            self.assertEqual([p for _, p in events], [(0xB0, address, 65)] * 6)

    def test_matcher_requires_equal_measured_distance_and_direction(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "summary.csv"
            with path.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("label", "settled_track_shift_ms", "audio_after_last_input_ms"))
                writer.writerows((("01-a-cw", 57, 270), ("02-a-cw", 58, 264),
                                  ("01-b-cw", 58, 145), ("02-b-cw", 60, 149),
                                  ("01-c-cw", 100, 145), ("01-d-ccw", -58, 145)))
            self.assertEqual(list(match_distances(path)),
                             [("a", "b", "cw", 2, 2, "57.500", "59.000", "267.000", "147.000")])
