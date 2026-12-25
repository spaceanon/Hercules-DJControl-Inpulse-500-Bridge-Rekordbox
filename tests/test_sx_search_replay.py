import csv
import importlib.util
import io
import unittest
from pathlib import Path


CAPTURE = Path("captures/sx-search-20261213-131201.csv")


@unittest.skipUnless(CAPTURE.is_file() and importlib.util.find_spec("numpy"), "local capture and NumPy required")
class SearchReplayTest(unittest.TestCase):
    def test_recovers_search_and_pad_steps_from_noisy_capture(self):
        from rekordjog500.audio_response import assess, reference_changes
        from rekordjog500.position_probe import read_actions
        from rekordjog500.sx_search_replay import report

        control = read_actions(CAPTURE.with_suffix(".90qoff.actions.csv"))["90qoff-control"]
        changes = reference_changes(CAPTURE.with_suffix(".90qoff.wav"))
        self.assertEqual(assess([], changes, *control[:4])[0], "baseline-unstable")
        output = io.StringIO()
        report(CAPTURE, output, {"120qoff": (120, "AN")})
        rows = {row["label"]: row for row in csv.DictReader(io.StringIO(output.getvalue()))}
        self.assertEqual(len(rows), 26)
        self.assertEqual(sum(int(row["wire_packets"]) for row in rows.values()), 154)
        self.assertEqual({row["quality"] for row in rows.values()}, {"measured"})
        for condition in ("90qoff", "90qon", "120qoff"):
            self.assertEqual(rows[f"{condition}-control"]["steps_ms"], "")
            self.assertLess(abs(float(rows[f"{condition}-control"]["track_shift_ms"])), 1)
            for kind in ("single", "burst6"):
                for direction, sign in (("cw", 1), ("ccw", -1)):
                    label = f"{condition}-cc1f-{kind}-{direction}"
                    self.assertAlmostEqual(float(rows[label]["track_shift_ms"]), sign * 666.7, delta=4)
                    self.assertEqual(len(rows[label]["steps_ms"].split()), 1)
        self.assertEqual(rows["120qoff-cc1f-single-cw"]["quantize"], "AN")
        for condition, signs in (("90qoff", [1, -1, 1, 1]), ("90qon", [1] * 4), ("120qoff", [1] * 4)):
            for direction, sign in (("cw", 1), ("ccw", -1)):
                steps = rows[f"{condition}-cc1f-spaced6-{direction}"]["steps_ms"].split()
                self.assertEqual([1 if float(step) > 0 else -1 for step in steps], [sign * s for s in signs])
        for direction, sign in (("cw", 1), ("ccw", -1)):
            row = rows[f"90qoff-fine-dozen-{direction}"]
            self.assertAlmostEqual(float(row["track_shift_ms"]), sign * 8000, delta=4)
            self.assertEqual(len(row["steps_ms"].split()), 12)
        steps = rows["90qoff-fine-reverse-stop"]["steps_ms"].split()
        self.assertEqual([step[0] for step in steps], ["+"] * 6 + ["-"] * 6)
