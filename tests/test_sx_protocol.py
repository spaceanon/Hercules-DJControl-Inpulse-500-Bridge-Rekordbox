import csv
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from rekordjog500.app_probe import Trial, run_full
from rekordjog500.ddj_sx_protocol import SXGeometry
from rekordjog500.jog_motion import Rotation
from rekordjog500.input_events import InputEvents
from rekordjog500.jog_sampling_benchmark import STANDARD
from rekordjog500.probe_integrity import audit
from rekordjog500.translate import Translator


class SXProtocolTest(unittest.TestCase):
    def test_exact_rotation_every_source_tick_and_scaled_groups(self):
        for resolution in (720, 960):
            for sign in (-1, 1):
                angle = Rotation(resolution, 2048)
                emitted = sum(angle.advance(sign) for _ in range(resolution))
                self.assertEqual((emitted, angle.remainder), (2048 * sign, 0))
                self.assertEqual(sum(angle.advance(-sign * 6) for _ in range(resolution // 6)),
                                 -2048 * sign)
                self.assertEqual(angle.remainder, 0)

    def test_native_sends_last_block_once_and_keeps_fractions_at_idle(self):
        t = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=SXGeometry())
        t.follow_vinyl(0, True)
        edge = (0xB1, 9, 1)
        self.assertEqual(t.feed(edge, 0), [(0xB0, 0x21, 66)])
        self.assertEqual(t.feed(edge, .001), [])
        self.assertAlmostEqual(t.deadline, .003)
        self.assertEqual(t.flush(.00299), [])
        self.assertEqual(t.flush(.003), [(0xB0, 0x21, 67)])
        self.assertEqual(t.flush(.020), [])
        self.assertEqual(t.feed(edge, .050), [(0xB0, 0x21, 67)])
        self.assertIsNone(t.deadline)

    def test_isolated_and_continuous_slow_ticks_on_two_decks_in_all_routes(self):
        routes = ((9, 0x21, False, False), (10, 0x23, False, True), (10, 0x22, True, True))
        for axis, target, vinyl, touch in routes:
            for direction in (1, -1):
                with self.subTest(target=target, direction=direction):
                    translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                                            sx_geometry=SXGeometry())
                    for deck in range(2):
                        translator.follow_vinyl(deck, vinyl)
                        if touch:
                            translator.feed((0x91 + deck, 8, 127), 0)
                    for i in range(45):
                        # Two isolated impulses, then 43 continuous impulses at a low rate.
                        now = .1 if i == 0 else .6 + (i - 1) * .04
                        left = i * 2048 // 720
                        right = (i + 1) * 2048 // 720
                        for deck in range(2):
                            packet = (0xB1 + deck, axis, direction % 128)
                            self.assertEqual(translator.feed(packet, now),
                                             [(0xB0 + deck, target, 64 + direction * (right - left))])
                        self.assertIsNone(translator.deadline)
                    self.assertEqual(translator.flush(3), [])
                    self.assertEqual(translator.native_motion.discarded(), {})

    def test_large_relative_input_is_split_without_discarding_remainder(self):
        t = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=SXGeometry())
        t.follow_vinyl(0, True)
        packets = t.feed((0xB1, 9, 63), 0) + t.flush(.003) + t.flush(.006)
        self.assertEqual([msg[2] - 64 for msg in packets], [63, 63, 53])
        self.assertEqual(t.flush(.020), [])
        self.assertEqual(t.native_motion.discarded(), {})

    def test_hardware_40_is_negative_full_scale_but_never_ddj_sx_neutral(self):
        events = InputEvents(touch="note", jog_40_is_motion=True)
        events.put(0, 0, (0xB1, 9, 0x40))
        self.assertEqual(events.get(0).deck, 0)
        t = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=SXGeometry())
        t.follow_vinyl(0, True)
        packets = t.feed((0xB1, 9, 0x40), 0) + t.flush(.003) + t.flush(.006)
        self.assertEqual([msg[2] - 64 for msg in packets], [-63, -63, -56])

    def test_reversal_and_touch_release_cancel_pending_old_motion(self):
        t = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=SXGeometry())
        t.feed((0x91, 8, 127), 0)
        t.feed((0xB1, 10, 1), .010)
        t.feed((0xB1, 10, 1), .011)
        self.assertEqual(t.feed((0xB1, 10, 127), .012), [(0xB0, 0x22, 62)])
        self.assertEqual(t.flush(.013), [])
        t.feed((0xB1, 10, 127), .013)
        self.assertEqual(t.follow_vinyl(0, False), [(0x90, 0x36, 0)])
        self.assertEqual(t.flush(.017), [])
        self.assertEqual(t.native_motion.discarded(), {"transition": 3, "state": 3})

    def test_independent_surface_resolution_and_optional_fast_rim_detent(self):
        t = Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                       sx_geometry=SXGeometry(rim_ticks=720, surface_ticks=1024, fast_rim_degrees=30))
        t.follow_vinyl(0, True)
        t.follow_vinyl(1, True)
        self.assertEqual(t.feed((0xB1, 10, 1), 0), [(0xB0, 0x23, 66)])
        self.assertEqual(t.feed((0xB2, 9, 1), 0), [(0xB1, 0x21, 66)])
        for i in range(59):
            self.assertEqual(t.feed((0xB4, 9, 1), .020 + i * .003), [])
        self.assertEqual(t.feed((0xB4, 9, 1), .197), [(0xB0, 0x1F, 65)])
        self.assertEqual(t.flush(.250), [])

    def test_platter_detent_cancels_pending_motion_on_reverse_and_shift_release(self):
        t = Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                       sx_geometry=SXGeometry(platter_search_degrees=1))
        for deck in (0, 1):
            t.follow_vinyl(deck, True)
            t.feed((0x91 + deck, 4, 127), 0)
            self.assertTrue(t.feed((0xB4 + deck, 10, 63), .010))
            self.assertEqual(t.feed((0xB4 + deck, 10, 63), .011), [])
        self.assertEqual(t.feed((0xB4, 10, 65), .012), [(0xB0, 0x1F, 33)])
        self.assertEqual(t.flush(.013), [(0xB1, 0x1F, 96)])
        self.assertEqual(t.feed((0xB4, 10, 65), .013), [])
        self.assertEqual(t.feed((0xB5, 10, 63), .013), [])
        t.feed((0x91, 4, 0), .014)
        self.assertEqual(t.flush(.016), [(0xB1, 0x1F, 95)])
        self.assertEqual(t.flush(.040), [])

    def test_direct_probe_slips_instead_of_emitting_a_catchup_burst(self):
        fake = SimpleNamespace(now=0., slept=False)
        log = SimpleNamespace(current=None)
        rows, actual = [], []
        def mark(stage, timestamp=None, detail=""):
            rows.append((stage, detail))
        log.mark = mark
        @contextmanager
        def timer():
            def wait(deadline):
                fake.now = max(fake.now, deadline)
                if .802 < deadline < .804 and not fake.slept:
                    fake.now += .010
                    fake.slept = True
            yield wait

        trial = Trial("test", STANDARD, True, .015,
                      tuple((i * .003, (0xB0, 0x1F, 65)) for i in range(6)), direct=True)
        run_full(lambda _: actual.append(fake.now), log, [trial], clock=lambda: fake.now, timer=timer)
        self.assertEqual(len(actual), 6)
        self.assertTrue(all(b - a >= .002749 for a, b in zip(actual, actual[1:])))
        self.assertFalse(any(stage == "app_probe_late" for stage, _ in rows))
        self.assertIn(("app_probe_plan", "test|6|6"), rows)
        self.assertTrue(any(stage == "app_probe_timing" and detail.endswith("|1") for stage, detail in rows))

    @unittest.skipUnless(Path("captures/sx-search-01.csv").is_file(), "local application capture absent")
    def test_historic_probe_accounts_for_every_missing_packet(self):
        with Path("captures/sx-search-01.csv").open(newline="", encoding="utf-8") as file:
            integrity = audit(list(csv.DictReader(file)))
        self.assertEqual(sum(row[1] for row in integrity.values()), 1372)
        self.assertEqual(sum(row[4] for row in integrity.values()), 1117)
        self.assertEqual(sum(row[5] for row in integrity.values()), 255)
        self.assertEqual(sum(row[0] == "incomplete" for row in integrity.values()), 16)
