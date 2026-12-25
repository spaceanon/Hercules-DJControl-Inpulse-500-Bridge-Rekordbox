import csv
import unittest
from pathlib import Path
from queue import Empty
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from types import SimpleNamespace

from rekordjog500.__main__ import live
from rekordjog500.input_events import InputEvents
from rekordjog500.latency import LatencyLog
from rekordjog500.translate import Translator


class JogQueueTest(unittest.TestCase):
    def setUp(self):
        self.events = InputEvents(touch="note", jog_limit=4, capacity=8)

    def put(self, message):
        self.events.put(perf_counter(), 0, message)

    def test_jog_touch_is_remembered_per_deck_for_the_deck_numbers(self):
        self.assertEqual(self.events.touched, [False, False])
        self.put((0x91, 8, 127))                        # deck 1 touched
        self.assertEqual(self.events.touched, [True, False])
        self.put((0x92, 8, 127))
        self.put((0x91, 8, 0))                          # deck 1 released
        self.assertEqual(self.events.touched, [False, True])
        self.put((0x95, 8, 0))                          # SHIFT layer of deck 2
        self.assertEqual(self.events.touched, [False, False])

    def test_reverse_prunes_old_motion_and_does_not_touch_the_other_deck(self):
        self.put((0xB1, 9, 1))
        in_flight = self.events.get(0)
        self.put((0xB1, 9, 1))
        self.put((0xB2, 9, 1))
        self.put((0xB1, 9, 127))
        self.assertEqual(self.events.rejection(in_flight, 1), "superseded")
        self.assertEqual(self.events.drops["direction"], 1)
        self.assertEqual(self.events.get(0).message, (0xB2, 9, 1))
        self.assertEqual(self.events.get(0).message, (0xB1, 9, 127))

    def test_abrupt_stop_with_a_stale_queue_emits_no_late_movement(self):
        then = perf_counter() - 0.1
        translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native")
        self.events.put(then, 0, (0x91, 8, 127))
        for i in range(20):
            self.events.put(then, i, (0xB1, 10, 1))
        self.events.put(then, 0, (0xB1, 8, 0x40))
        self.events.put(then, 1, (0xB1, 0x28, 0x16))
        output = []
        live(SimpleNamespace(events=self.events, error=None), translator, output.append,
             perf_counter() + 0.015)
        self.assertEqual(self.events.drops, {"late": 4, "jog-limit": 16})
        self.assertEqual(output, [(0x90, 0x36, 127), (0xB0, 0, 63), (0xB0, 32, 105)])
        self.assertEqual(translator.release(), [(0x90, 0x36, 0)])

    def test_touch_release_survives_backlog_and_precedes_new_pitch_bend(self):
        translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native")
        translator.feed((0x91, 8, 127), perf_counter())
        for _ in range(12):
            self.put((0xB1, 10, 1))
        self.put((0x81, 8, 0))
        self.put((0xB1, 9, 127))
        output = []
        live(SimpleNamespace(events=self.events, error=None), translator, output.append,
             perf_counter() + 0.015, jog_max_age=1)
        self.assertEqual(output, [(0x90, 0x36, 0), (0xB0, 0x21, 63)])
        self.assertEqual(translator.release(), [])

    def test_full_motion_queue_evicts_motion_to_keep_other_deck_touch_release(self):
        self.events = InputEvents(touch="note", jog_limit=4, capacity=4)
        for _ in range(4):
            self.put((0xB1, 9, 1))
        self.put((0x92, 8, 0))
        self.assertEqual(self.events.drops["capacity"], 1)
        retained = [self.events.get(0).message for _ in range(4)]
        self.assertEqual(retained[-1], (0x92, 8, 0))

    def test_driver_backlog_can_expire_jog_but_never_touch_release(self):
        late = perf_counter() - 0.1
        self.events.put(perf_counter(), 1, (0xB1, 0x09, 1), driver_arrival=late)
        event = self.events.get(0)
        self.assertEqual(self.events.rejection(event, 0.02), "driver-late")
        self.events.put(perf_counter(), 2, (0x91, 8, 0), driver_arrival=late)
        self.assertIsNone(self.events.rejection(self.events.get(0), 0.02))

    def test_shift_and_vinyl_events_remain_ordered_and_drop_older_jog_motion(self):
        self.put((0x91, 4, 127))
        self.put((0xB4, 9, 1))
        self.put((0x91, 4, 0))
        self.put((0x91, 3, 127))
        self.put((0x91, 3, 0))
        self.assertEqual(self.events.drops["state-change"], 1)
        self.assertEqual([self.events.get(0).message for _ in range(4)],
                         [(0x91, 4, 127), (0x91, 4, 0), (0x91, 3, 127), (0x91, 3, 0)])

    def test_raw_capture_preserves_both_directions(self):
        self.events = InputEvents()
        self.put((0xB1, 9, 1))
        self.put((0xB1, 9, 127))
        self.assertEqual([self.events.get(0).message for _ in range(2)],
                         [(0xB1, 9, 1), (0xB1, 9, 127)])
        with self.assertRaises(Empty):
            self.events.get(0)

    def test_latency_csv_keeps_input_timestamps_and_matching_output_ids(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "latency.csv"
            with LatencyLog(path) as log:
                self.events.put(perf_counter(), 42, (0xB1, 9, 1))

                def send(packet):
                    log.mark("sdk_begin", output=packet)
                    log.mark("sdk_end", output=packet)

                live(SimpleNamespace(events=self.events, error=None), Translator(), send,
                     perf_counter() + 0.015, jog_max_age=1, latency=log)
            with path.open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            origin = rows.pop(0)
            self.assertEqual(origin["stage"], "clock_origin")
            self.assertGreater(float(origin["detail"]), 0)
            self.assertEqual([row["stage"] for row in rows],
                             ["input", "dequeue", "translated", "sdk_begin", "sdk_end"])
            self.assertEqual({row["id"] for row in rows}, {"1"})
            self.assertEqual({row["driver_ms"] for row in rows}, {"42"})

    def test_latency_log_is_readable_while_the_bridge_is_running(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "live.csv"
            with LatencyLog(path) as log:
                log.mark("midi_start")
                deadline = perf_counter() + 1
                while "midi_start" not in path.read_text(encoding="utf-8"):
                    self.assertLess(perf_counter(), deadline)
                    sleep(.015)
                self.assertIn("clock_origin", path.read_text(encoding="utf-8"))
