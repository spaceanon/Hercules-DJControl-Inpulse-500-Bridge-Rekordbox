import unittest
from types import SimpleNamespace
from pathlib import Path

from rekordjog500 import wind_experiment
from rekordjog500.definitions import HERCULES_PORT

ROOT = Path(__file__).resolve().parents[1]


class WindExperimentTest(unittest.TestCase):
    def rekordbox(self, playing):
        """Deck 1 as measured: every 0.2 s a jump by the steps since then; CC 29 on the DDJ-SX port does nothing."""
        now, sent = [0.], {"sx": [], "own": []}
        deck = SimpleNamespace(position=200., steps=0, due=.2, at=0.)

        def sleep(seconds):
            now[0] += max(seconds, .0005)
            deck.position += (now[0] - deck.at) if playing else 0
            deck.at = now[0]
            if now[0] >= deck.due:
                size = next((s for limit, s in ((830, 24), (440, 12), (220, 2.667), (110, 1.333), (1, .667))
                             if abs(deck.steps) >= limit * .95), 0)
                deck.position = min(400., max(0., deck.position + (size if deck.steps > 0 else -size)))
                deck.steps, deck.due = 0, now[0] + .2

        def receiver(port):
            def send(packet):
                sent[port].append(packet)
                if packet[:2] in ((0xB0, 0x1F), (0xBC, 0x29)):
                    deck.steps += packet[2] - 64
            return send

        meter = wind_experiment.Meter({"sx": receiver("sx"), "own": receiver("own")},
                                      lambda: SimpleNamespace(position_s=deck.position), sleep=sleep, clock=lambda: now[0])
        return meter, sent, deck

    def test_every_signal_gets_the_same_sums_both_ways_paused_and_playing(self):
        sums = (50, 330, 1200, 4000)
        for playing in (False, True):
            meter, sent, _deck = self.rekordbox(playing)
            self.assertEqual(meter.playing(), playing)
            results = wind_experiment.measure(meter, playing, 400., sums=sums, report=lambda row: None)
            self.assertEqual(len(results), len(sums) * 3 * 2)
            for row in results:
                self.assertLessEqual(abs(row["sent_per_window"] - row["sum"]), max(2, row["sum"] * .02), row)
                self.assertTrue(row["centered"])
                self.assertEqual(row["late"], 0)
                if row["variant"] == "29":
                    self.assertEqual(row["jumps"], [])
                else:
                    self.assertTrue(all((size > 0) == (row["direction"] > 0) for size in row["jumps"]))
            usual = {(row["sum"], row["variant"], row["direction"]): wind_experiment.usual(row["jumps"]) for row in results}
            for name in ("1F", "own"):
                for way in (1, -1):
                    self.assertEqual([usual[total, name, way] for total in sums], [.7, 2.7, 24., 24.], (playing, name))
            self.assertIn("24 (", wind_experiment.table(results))
            self.assertEqual({p[:2] for p in sent["own"]}, {(0xBC, 0x29)})
            self.assertEqual({p[:2] for p in sent["sx"]}, {(0xB0, 0x1F), (0xB0, 0x29), (0x90, 0x67)})
            self.assertEqual(sent["sx"][-1], (0x90, 0x67, 0))                       # the touch is let go

    def test_the_sums_cover_the_thresholds_and_more(self):
        for total in (50, 110, 220, 330, 440, 600, 830, 1200, 2000):
            self.assertIn(total, wind_experiment.SUMS)
        self.assertLess(max(wind_experiment.SUMS) / .2 * wind_experiment.CADENCE_S, 63)     # fits into the messages

    def test_the_experiment_mapping_is_the_normal_one_plus_one_row(self):
        normal = (ROOT / "mappings" / f"{HERCULES_PORT}.midi.csv").read_text(encoding="utf-8").splitlines()
        experiment = (ROOT / "intern" / "experiment_jogsearch.midi.csv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(experiment[:len(normal)], normal)
        self.assertEqual(len(experiment), len(normal) + 1)
        self.assertTrue(experiment[-1].startswith("JogSearch,,Difference,,BC29,BF29,"))
        self.assertEqual(len(experiment[-1].split(",")), 15)


if __name__ == "__main__":
    unittest.main()
