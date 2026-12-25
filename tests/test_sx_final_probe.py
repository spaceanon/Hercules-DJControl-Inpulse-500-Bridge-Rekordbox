import csv
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from rekordjog500.app_probe import run_full
from rekordjog500.latency import LatencyLog
from rekordjog500.position_probe import Point, write_actions
from rekordjog500.probe_integrity import audit
from rekordjog500.sx_final_probe import SLOT, final_trials, position_jumps


class FinalProbeTests(unittest.TestCase):
    def test_rim_pairs_change_only_the_cc_at_equal_angle_and_speed(self):
        for deck in (0, 1):
            trials = {trial.label: trial for trial in final_trials(deck)}
            for speed in ("slow", "mid", "fast"):
                for turn, sign in (("cw", 1), ("ccw", -1)):
                    label = f"d{deck + 1}-rim-{speed}"
                    a = trials[f"{label}-21-{turn}"].events
                    b = trials[f"{label}-26-{turn}"].events
                    self.assertEqual({packet[1] for _, packet in a}, {0x21})
                    self.assertEqual([(t, (status, 0x26, value)) for t, (status, _, value) in a], list(b))
                    self.assertEqual(sum(value - 64 for _, (_, _, value) in a), 68 * sign)
                    self.assertTrue(all(status == (0xB0 | deck) for _, (status, _, _) in b))

    def test_search_candidates_reverse_release_and_use_fewer_packets(self):
        for deck in (0, 1):
            shifts = {trial.label: trial for trial in final_trials(deck) if "-shift-" in trial.label}
            totals = {}
            for variant, cc in (("native", 0x1F), ("wheel26", 0x26), ("detent", 0x1F)):
                trial = shifts[f"d{deck + 1}-shift-{variant}-reverse-stop"]
                jog = [(at, packet) for at, packet in trial.events if packet[0] == 0xB0 + deck]
                phases = {name: at for at, name in trial.phases}
                self.assertEqual({packet[1] for _, packet in jog}, {cc})
                self.assertTrue(any(packet[2] > 64 for _, packet in jog))
                self.assertTrue(any(packet[2] < 64 for _, packet in jog))
                self.assertTrue(all(packet[2] < 64 for at, packet in jog if at >= phases["reverse-ccw"]))
                self.assertLess(jog[-1][0], phases["release"])
                self.assertLessEqual(jog[-1][0] - phases["last-motion"], .003001)
                self.assertIn((0x90 + deck, 0x67, 0), [packet for _, packet in trial.events])
                totals[variant] = len(jog)
            self.assertEqual(totals, {"native": 98, "wheel26": 98, "detent": 2})    # 100 before the winding curve mixed

    def test_audit_covers_both_decks_without_reusing_event_ids(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "probe.csv"
            action_file = Path(folder) / "deck2.actions.csv"
            now = 0.

            @contextmanager
            def timer():
                def wait(deadline):
                    nonlocal now
                    now = max(now, deadline)
                yield wait

            with LatencyLog(path) as log:
                # Use a fake absolute clock so timestamps stay near the logger origin.
                now = log.started
                sequence = 0
                for deck in (0, 1):
                    sequence = run_full(lambda msg: log.mark("sdk_end", timestamp=now, output=msg),
                                        log, final_trials(deck), clock=lambda: now, timer=timer,
                                        slot=SLOT, sequence=sequence)
            with path.open(newline="") as stream:
                result = audit(list(csv.DictReader(stream)))
            self.assertEqual(len(result), 48)
            self.assertEqual({row[0] for row in result.values()}, {"complete"})
            write_actions(path, action_file, 2, 0., label_prefix="d2-")
            with action_file.open(newline="") as stream:
                actions = list(csv.DictReader(stream))
            self.assertEqual(len(actions), 24)
            self.assertTrue(all(row["label"].startswith("d2-") for row in actions))

    def test_position_jumps_tolerates_short_decode_gaps_but_needs_nearby_samples(self):
        points = [Point(.00, 2.0), Point(.02, 2.02), Point(.04, None),
                  Point(.06, 2.725), Point(.08, 2.745), Point(.10, 2.765), Point(.32, 1.0)]
        jump, = position_jumps(points, 0, .35)
        self.assertAlmostEqual(jump, .665)
