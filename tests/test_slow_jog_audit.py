import csv
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from rekordjog500.jog_diagnostics import slow_impulses
from rekordjog500.latency import LatencyLog


class SlowJogAuditTests(unittest.TestCase):
    def test_raw_diverges_from_queue_without_mislabeling_another_deck_or_shift_packet(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "slow.csv"
            columns = ("seconds", "stage", "id", "input", "output", "detail")
            with path.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(columns)
                writer.writerows([
                    (0, "sx_geometry", "", "", "", ""),
                    (0, "sx_raw_jog_enabled", "", "", "", ""),
                    (0, "sx_final_candidates", "", "", "", "rim_cc26=True platter_search_degrees=None"),
                    (.02, "winmm_jog", "", "B1 09 01", "", ""),
                    (.02, "input", 1, "B1 09 01", "", ""),
                    (.0202, "sdk_end", 1, "B1 09 01", "B0 26 42", ""),
                    (.021, "winmm_jog", "", "B2 0A 7F", "", ""),
                    (.021, "input", 2, "B2 0A 7F", "", ""),
                    (.0213, "sdk_end", 2, "B2 0A 7F", "B1 23 3E", ""),
                    (.04, "winmm_jog", "", "B1 09 01", "", ""),
                    (.06, "winmm_jog", "", "B4 09 01", "", ""),
                ])
            rows = list(csv.DictReader(slow_impulses(path).splitlines()))
        self.assertEqual([(row["deck"], row["result"], row["target_steps"]) for row in rows],
                         [("1", "sent", "2"), ("1", "not-dequeued", ""), ("2", "sent", "-2")])

    def test_external_input_is_written_without_a_worker_id(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "latency.csv"
            with LatencyLog(path) as log:
                log.mark("winmm_jog", external=True, input_message=(0xB2, 0x09, 0x01))
            with path.open(newline="") as stream:
                _, row = csv.DictReader(stream)
            self.assertEqual((row["stage"], row["id"], row["input"], row["output"]),
                             ("winmm_jog", "", "B2 09 01", ""))

    @unittest.skipUnless(Path("captures/sx-load-ab-01.csv").is_file(), "local application capture absent")
    def test_real_capture_links_every_isolated_input_of_8_ms_or_more_to_sdk(self):
        rows = list(csv.DictReader(slow_impulses(Path("captures/sx-load-ab-01.csv"), 8).splitlines()))
        self.assertEqual(len(rows), 225)
        self.assertEqual({row["result"] for row in rows}, {"sent"})
        self.assertEqual({row["surface"] for row in rows}, {"rim", "platter"})
