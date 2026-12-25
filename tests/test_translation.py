import csv
import json
import unittest
from collections import Counter
from pathlib import Path

from rekordjog500.definitions import is_jog_message, uses_ddj_sx_port
from rekordjog500.translate import TEMPO_PAIR_SECONDS, Translator


class TranslationTest(unittest.TestCase):
    def setUp(self):
        self.translator = Translator()

    def feed(self, status, code, value, now=0):
        return self.translator.feed((status, code, value), now)

    def test_jog_direction_magnitude_and_decks(self):
        self.assertEqual(self.feed(0xB1, 0x09, 1), [(0xB0, 0x23, 65)])
        self.assertEqual(self.feed(0xB2, 0x09, 0x7F), [(0xB1, 0x23, 63)])
        self.assertEqual(self.feed(0xB1, 0x09, 12), [(0xB0, 0x23, 76)])
        self.assertEqual(self.feed(0xB2, 0x09, 0x75), [(0xB1, 0x23, 53)])
        self.assertEqual(self.feed(0xB1, 0x09, 0x3F), [(0xB0, 0x23, 127)])
        self.assertEqual(self.feed(0xB1, 0x09, 0x41), [(0xB0, 0x23, 1)])

    def test_jog_neutral_and_off_route(self):
        for status, code, value in [(0xB1, 9, 0), (0xB1, 9, 64),
                                    (0xB0, 9, 1), (0xB1, 17, 1), (0xE1, 9, 12)]:
            with self.subTest(message=(status, code, value)):
                self.assertEqual(self.feed(status, code, value), [])

    def test_repeated_jog_ticks_are_distinct(self):
        values = [self.feed(0xB2, 9, 1, now / 1000) for now in range(10)]
        self.assertEqual(values, [[(0xB1, 0x23, 65)]] * 10)

    def test_touch_scratch_and_release(self):
        self.assertEqual(self.feed(0x91, 8, 127), [(0x90, 0x36, 127)])
        self.assertEqual(self.feed(0x91, 8, 127), [])
        self.assertEqual(self.feed(0xB1, 0x0C, 127), [])
        self.assertEqual(self.feed(0xB1, 10, 1), [(0xB0, 0x22, 65)])
        self.assertEqual(self.feed(0xB1, 9, 1), [(0xB0, 0x23, 65)])
        self.assertEqual(self.feed(0xB2, 10, 1), [(0xB1, 0x23, 65)])
        self.assertEqual(self.feed(0x81, 8, 64), [(0x90, 0x36, 0)])
        self.assertEqual(self.feed(0x91, 8, 0), [])
        self.assertEqual(self.feed(0xB1, 10, 1), [(0xB0, 0x23, 65)])

    def test_cc_touch_profile(self):
        self.translator = Translator(touch="cc")
        self.assertEqual(self.feed(0x92, 8, 127), [])
        self.assertEqual(self.feed(0xB2, 12, 12), [])
        self.assertEqual(self.feed(0xB2, 12, 127), [(0x91, 0x36, 127)])
        self.assertEqual(self.feed(0xB5, 12, 127), [])
        self.assertEqual(self.feed(0xB5, 12, 0), [(0x91, 0x36, 0)])

    def test_touch_cleanup_releases_only_active_decks(self):
        self.feed(0x92, 8, 127)
        self.assertEqual(self.translator.release(), [(0x91, 0x36, 0)])
        self.assertEqual(self.translator.release(), [])

    def test_vinyl_held_toggle_order(self):
        self.feed(0x91, 8, 127)
        self.assertEqual(self.feed(0x91, 3, 127),
                         [(0x90, 0x36, 0), (0x90, 0x17, 127), (0x90, 0x17, 0)])
        self.assertEqual(self.feed(0x91, 3, 127), [])
        self.assertEqual(self.feed(0x91, 3, 0), [])
        self.assertEqual(self.feed(0x94, 3, 127), [])
        self.assertEqual(self.feed(0xB1, 0x0A, 4), [(0xB0, 0x23, 68)])
        self.assertEqual(self.feed(0x91, 3, 127),
                         [(0x90, 0x17, 127), (0x90, 0x17, 0), (0x90, 0x36, 127)])

    def test_vinyl_starts_off_on_both_decks(self):
        self.translator = Translator(vinyl=False)
        self.assertEqual(self.feed(0x92, 8, 127), [])
        self.assertEqual(self.feed(0xB2, 10, 3), [(0xB1, 0x23, 67)])

    def test_shift_transition_and_scaled_motion(self):
        self.feed(0x92, 8, 127)
        self.assertEqual(self.feed(0x92, 4, 127), [(0x91, 0x36, 0)])
        self.assertEqual(self.feed(0xB5, 10, 3), [(0xB1, 0x23, 76)])
        self.assertEqual(self.feed(0x92, 4, 0), [(0x91, 0x36, 127)])
        self.assertEqual(self.feed(0xB2, 10, 3), [(0xB1, 0x22, 67)])

    def test_shift_search_never_queues_a_saturated_tail(self):
        self.translator = Translator(search=True)
        self.assertEqual(self.feed(0xB4, 9, 0x60), [(0xB0, 0x1F, 1)])
        self.assertEqual(self.feed(0xB4, 9, 1), [(0xB0, 0x1F, 68)])
        self.assertEqual(self.translator.flush(10), [])

    def test_fractional_motion_never_carries_over_a_reversal_or_idle_gap(self):
        self.translator = Translator(jog_gain=0.6)
        self.assertEqual(self.feed(0xB1, 9, 1, 0), [])
        self.assertEqual(self.feed(0xB1, 9, 127, 0.001), [])
        self.assertEqual(self.feed(0xB1, 9, 127, 0.002), [(0xB0, 0x23, 63)])
        self.assertEqual(self.feed(0xB1, 9, 127, 1), [])

    def test_ddj_sx_calibration_and_vinyl_choose_separate_native_commands(self):
        self.translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                                     jog_gain=6, scratch_gain=3, search_gain=24)
        self.assertEqual(self.feed(0xB1, 9, 1), [(0xB0, 0x21, 70)])
        self.assertEqual(self.feed(0x91, 8, 127), [(0x90, 0x36, 127)])
        self.assertEqual(self.feed(0xB1, 10, 1), [(0xB0, 0x22, 67)])
        self.assertEqual(self.feed(0x91, 3, 127),
                         [(0x90, 0x36, 0), (0x90, 0x17, 127), (0x90, 0x17, 0)])
        self.assertEqual(self.feed(0xB1, 10, 127), [(0xB0, 0x23, 58)])
        self.assertEqual(self.feed(0x91, 8, 0), [])
        self.assertEqual(self.feed(0xB4, 9, 1), [(0xB0, 0x26, 88)])

    def test_optional_acceleration_resets_on_reverse_and_spares_scratch(self):
        self.translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                                     jog_gain=6, scratch_gain=3, jog_accel=1)
        self.assertEqual(self.feed(0xB1, 9, 1, 0), [(0xB0, 0x21, 70)])
        self.assertEqual(self.feed(0xB1, 9, 1, 0.002), [(0xB0, 0x21, 76)])
        self.assertEqual(self.feed(0xB1, 9, 127, 0.004), [(0xB0, 0x21, 58)])
        self.feed(0x91, 8, 127, 0.006)
        self.assertEqual(self.feed(0xB1, 10, 1, 0.008), [(0xB0, 0x22, 67)])
        self.assertEqual(self.feed(0xB1, 10, 1, 0.010), [(0xB0, 0x22, 67)])

    def test_fractional_gain_and_inversion(self):
        self.translator = Translator(jog_gain=0.5, invert_jog=True)
        self.assertEqual(self.feed(0xB1, 9, 1), [])
        self.assertEqual(self.feed(0xB1, 9, 1), [(0xB0, 0x23, 63)])
        self.assertEqual(self.feed(0xB1, 9, 0x7D), [(0xB0, 0x23, 65)])

    def test_tempo_both_byte_orders_and_deck_isolation(self):
        self.assertEqual(self.feed(0xB1, 8, 1), [])
        self.assertEqual(self.feed(0xB2, 40, 4), [])
        self.assertEqual(self.feed(0xB1, 40, 2), [(0xB0, 0, 126), (0xB0, 32, 125)])
        self.assertEqual(self.feed(0xB2, 8, 3), [(0xB1, 0, 124), (0xB1, 32, 123)])

    def test_tempo_partial_updates_coalesce_and_dedupe(self):
        self.feed(0xB1, 8, 1)
        self.feed(0xB1, 40, 3)
        self.assertEqual(self.feed(0xB1, 40, 4, 0.1), [])
        self.assertEqual(self.feed(0xB1, 40, 5, 0.101), [])
        self.assertEqual(self.translator.flush(0.1 + TEMPO_PAIR_SECONDS),
                         [(0xB0, 0, 126), (0xB0, 32, 122)])
        self.feed(0xB1, 40, 5, 0.2)
        self.assertEqual(self.translator.flush(1), [])

    def test_tempo_initial_half_and_shift_never_emit_stale_bytes(self):
        self.feed(0xB1, 8, 0)
        self.assertEqual(self.translator.flush(1), [])
        self.assertEqual(self.feed(0xB4, 40, 0, 1), [])
        self.assertEqual(self.translator.flush(2), [])

    def test_tempo_reaches_endpoints_without_inversion(self):
        self.translator = Translator(invert_tempo=False)
        self.feed(0xB1, 8, 0)
        self.assertEqual(self.feed(0xB1, 40, 0), [(0xB0, 0, 0), (0xB0, 32, 0)])
        self.feed(0xB1, 8, 127)
        self.assertEqual(self.feed(0xB1, 40, 127), [(0xB0, 0, 127), (0xB0, 32, 127)])

    def test_tempo_can_be_disabled(self):
        self.translator = Translator(tempo=False)
        self.assertEqual(self.feed(0xB1, 8, 11), [])
        self.assertEqual(self.feed(0xB1, 40, 22), [])
        self.assertIsNone(self.translator.deadline)


class FilesTest(unittest.TestCase):
    @unittest.skipUnless(Path("data/midi_catalog.json").is_file(), "data of others, not on GitHub")
    def test_catalog_distinguishes_touch_and_tempo_sources(self):
        sources = json.loads(Path("data/midi_catalog.json").read_text(
            encoding="utf-8"))["sources"]
        pdf = [row for row in sources["hercules"]["addresses"]
               if row["direction"] == "from_controller"
               and row["status"] == "B1" and row["data1"] == "08"]
        self.assertEqual({(row["area"], row["touch"]) for row in pdf},
                         {("D1-15", False), ("D1-16", True)})
        xml = [row for row in sources["mixxx"]["addresses"]
               if "jogWheel" in row["function"] and row["function"].endswith("inputTouch")]
        self.assertTrue({("91", "08"), ("B1", "0C"), ("92", "08"), ("B2", "0C")}
                        <= {(row["status"], row["data1"]) for row in xml})


class DDJSXJogTest(unittest.TestCase):
    def test_tempo_probe_moves_only_deck_one_pair_to_ddj_sx(self):
        for pair in ((0xB0, 0x00, 64), (0xB0, 0x20, 42)):
            self.assertFalse(uses_ddj_sx_port(pair))
            self.assertTrue(uses_ddj_sx_port(pair, probe_tempo=True))
        for regular in ((0xB1, 0x00, 64), (0xB1, 0x20, 42), (0x90, 0x17, 127)):
            self.assertFalse(uses_ddj_sx_port(regular, probe_tempo=True))
        self.assertTrue(uses_ddj_sx_port((0x90, 0x36, 127), probe_tempo=True))

    def test_opt_in_vinyl_state_precedes_touch_and_never_duplicates_vinyl_button(self):
        test = Translator(ddj_sx_jog=True, ddj_sx_vinyl_sync=True)
        self.assertEqual(test.feed((0x92, 0x08, 127), 0),
                         [(0x91, 0x3A, 127), (0x91, 0x36, 127)])
        self.assertEqual(test.feed((0xB2, 0x0A, 1), 0), [(0xB1, 0x22, 65)])
        self.assertEqual(test.feed((0x92, 0x03, 127), 0),
                         [(0x91, 0x36, 0), (0x91, 0x17, 127), (0x91, 0x17, 0), (0x91, 0x3A, 0)])
        self.assertEqual(test.feed((0x92, 0x03, 0), 0), [])
        self.assertEqual(test.feed((0x92, 0x03, 127), 0),
                         [(0x91, 0x17, 127), (0x91, 0x17, 0), (0x91, 0x3A, 127), (0x91, 0x36, 127)])
        self.assertTrue(uses_ddj_sx_port((0x91, 0x3A, 127)))
        self.assertFalse(uses_ddj_sx_port((0x91, 0x17, 127)))

    def test_ddj_sx_wheel_platter_and_shift(self):
        test = Translator(ddj_sx_jog=True, ddj_sx_bend="native")
        self.assertEqual(test.feed((0xB1, 0x09, 1), 0), [(0xB0, 0x21, 65)])
        self.assertEqual(test.feed((0x92, 0x08, 127), 0), [(0x91, 0x36, 127)])
        self.assertEqual(test.feed((0xB2, 0x0A, 127), 0), [(0xB1, 0x22, 63)])
        self.assertEqual(test.feed((0x92, 0x04, 127), 0),
                         [(0x91, 0x36, 0), (0x91, 0x67, 127)])
        self.assertEqual(test.feed((0xB5, 0x09, 1), 0), [(0xB1, 0x26, 68)])
        self.assertEqual(test.feed((0xB5, 0x0A, 127), 0), [(0xB1, 0x1F, 60)])
        self.assertEqual(test.release(), [(0x91, 0x67, 0)])

    def test_ddj_sx_bend_22_uses_no_touch_for_rim_and_vinyl_off(self):
        test = Translator(ddj_sx_jog=True, vinyl=False)
        for channel in (1, 2):
            cc_out = 0xB0 + channel - 1
            self.assertEqual(test.feed((0x90 + channel, 0x08, 127), 0), [])
            self.assertEqual(test.feed((0xB0 + channel, 0x0A, 127), 0), [(cc_out, 0x22, 63)])
            self.assertEqual(test.feed((0x90 + channel, 0x08, 0), 0), [])
            self.assertEqual(test.feed((0xB0 + channel, 0x09, 1), 0), [(cc_out, 0x22, 65)])
        self.assertEqual(test.release(), [])

    def test_ddj_sx_bend_profiles_keep_scratch_and_touch(self):
        for profile, rim, platter in (("native", 0x21, 0x23), ("21", 0x21, 0x21),
                                      ("23", 0x23, 0x23), ("22", 0x22, 0x22)):
            with self.subTest(profile=profile):
                test = Translator(ddj_sx_jog=True, ddj_sx_bend=profile)
                self.assertEqual(test.feed((0xB1, 0x09, 1), 0), [(0xB0, rim, 65)])
                self.assertEqual(test.feed((0x91, 8, 127), 0), [(0x90, 0x36, 127)])
                self.assertEqual(test.feed((0xB1, 0x0A, 1), 0), [(0xB0, 0x22, 65)])
                rim_while_touched = 0x21 if profile == "22" else rim
                self.assertEqual(test.feed((0xB1, 0x09, 1), 0), [(0xB0, rim_while_touched, 65)])
                self.assertEqual(test.feed((0x91, 3, 127), 0),
                                 [(0x90, 0x36, 0), (0x90, 0x17, 127), (0x90, 0x17, 0)])
                self.assertEqual(test.feed((0xB1, 0x0A, 127), 0), [(0xB0, platter, 63)])

    def test_tempo_and_vinyl_keep_original_messages_and_route(self):
        sequence = [(0x91, 3, 127), (0xB1, 8, 24), (0xB1, 40, 42),
                    (0x92, 3, 127), (0xB2, 8, 36), (0xB2, 40, 12)]
        native = Translator(ddj_sx_jog=True)
        neutral = Translator()
        original = [out for msg in sequence for out in neutral.feed(msg, 0)]
        test = [out for msg in sequence for out in native.feed(msg, 0)]
        self.assertEqual(test, original)
        self.assertEqual(len(test), 8)
        self.assertFalse(any(is_jog_message(m) for m in test))
        self.assertTrue(is_jog_message((0x91, 0x67, 0)))

    @unittest.skipUnless(Path("captures/inpulse500-01.csv").is_file(), "local hardware capture absent")
    def test_captured_inpulse_500_jog_stream(self):
        with Path("captures/inpulse500-01.csv").open(newline="", encoding="utf-8-sig") as file:
            rows = [(float(row["seconds"]), tuple(int(row[k], 16)
                     for k in ("status", "data1", "data2"))) for row in csv.DictReader(file)]
        self.assertEqual(len(rows), 5950)
        test = Translator(ddj_sx_jog=True)
        out = [message for timestamp, raw in rows for message in test.feed(raw, timestamp)]
        self.assertEqual(test.release(), [])
        self.assertTrue(all(is_jog_message(message) for message in out))
        self.assertEqual(Counter((s, c) for s, c, _ in out), {
            (0x90, 0x36): 4, (0x91, 0x36): 4, (0x90, 0x67): 4, (0x91, 0x67): 2,
            (0xB0, 0x22): 871, (0xB1, 0x22): 1350,
            (0xB0, 0x26): 1572, (0xB1, 0x26): 1878, (0xB0, 0x1F): 61, (0xB1, 0x1F): 200,
        })
        self.assertEqual({value for status, _, value in out if status >> 4 == 0xB},
                         {0x3C, 0x3F, 0x41, 0x44})
