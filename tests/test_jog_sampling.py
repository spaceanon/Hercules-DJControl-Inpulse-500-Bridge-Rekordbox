import unittest
from dataclasses import replace
from pathlib import Path

from rekordjog500.jog_benchmark import load_capture, playback
from rekordjog500.jog_sampling_benchmark import STANDARD, packets, steps_by_mode, timing
from rekordjog500.translate import Translator


class JogSamplingTest(unittest.TestCase):
    def test_legacy_tick_phases_are_separate_for_decks_and_reset_on_reversal(self):
        for every in range(1, 5):
            with self.subTest(every=every):
                jog = Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                                 jog_sampling="legacy", jog_every=every)
                self.assertEqual(jog.feed((0x92, 8, 127), 0), [(0x91, 0x36, 127)])
                for i in range(9):
                    expected = [(0xB0, 0x21, 0x46)] if i % every == 0 else []
                    self.assertEqual(jog.feed((0xB1, 9, 1), i * .002), expected)
                    expected = [(0xB1, 0x22, 0x46)] if i % every == 0 else []
                    self.assertEqual(jog.feed((0xB2, 10, 1), i * .002 + .0005), expected)
                self.assertEqual(jog.feed((0xB2, 10, 127), .018), [(0xB1, 0x22, 0x3A)])
                self.assertEqual(jog.feed((0x92, 8, 0), .019), [(0x91, 0x36, 0)])
                self.assertEqual(jog.feed((0xB2, 10, 127), .020), [(0xB1, 0x23, 0x3A)])
                self.assertEqual(jog.feed((0xB5, 10, 1), .022), [(0xB1, 0x1F, 0x46)])

    def test_legacy_non_unit_delta_consumes_a_slot_and_is_not_forwarded(self):
        jog = Translator(ddj_sx_jog=True, jog_sampling="legacy", jog_every=2)
        self.assertEqual(jog.feed((0xB1, 9, 3), 0), [])
        self.assertEqual(jog.feed((0xB1, 9, 1), .002), [])
        self.assertEqual(jog.feed((0xB1, 9, 1), .004), [(0xB0, 0x22, 0x46)])

    def test_aggregate_keeps_scaled_steps_with_one_packet_per_input(self):
        jog = Translator(ddj_sx_jog=True, jog_sampling="aggregate", jog_every=2, jog_gain=4)
        steps = [(0xB1, 9, 1), (0xB1, 9, 2), (0xB1, 9, 1)]
        result = [jog.feed(packet, i * .002) for i, packet in enumerate(steps)]
        self.assertEqual(result, [[(0xB0, 0x22, 68)], [], [(0xB0, 0x22, 76)]])
        jog = Translator(ddj_sx_jog=True, jog_sampling="aggregate", jog_every=3, search_gain=36)
        result = [jog.feed((0xB4, 9, 127), i * .002) for i in range(4)]
        self.assertEqual(result, [[(0xB0, 0x26, 28)], [], [(0xB0, 0x26, 1)], []])
        self.assertEqual(jog.feed((0xB4, 9, 127), .008), [(0xB0, 0x26, 1)])
        self.assertFalse(jog.flush(.100))
        self.assertFalse(jog.release())

    def test_stale_group_is_dropped_using_processing_time_and_driver_timestamp(self):
        jog = Translator(ddj_sx_jog=True, jog_sampling="aggregate", jog_every=2, jog_gain=4)
        self.assertEqual(jog.feed((0xB1, 9, 1), .010), [(0xB0, 0x22, 68)])
        self.assertEqual(jog.feed((0xB1, 9, 3), .012, observed_at=.010, processed_at=.012), [])
        self.assertEqual(jog.feed((0xB1, 9, 1), .015, processed_at=.019), [(0xB0, 0x22, 68)])
        self.assertEqual(jog.feed((0xB1, 9, 3), .020), [])
        self.assertEqual(jog.feed((0xB1, 9, 127), .021), [(0xB0, 0x22, 60)])
        self.assertEqual(jog.feed((0xB1, 9, 127), .023), [])
        self.assertEqual(jog.flush(.100), [])
        self.assertEqual(jog.feed((0xB1, 9, 127), .100), [(0xB0, 0x22, 60)])

    def test_aggregate_bend_only_leaves_scratch_search_and_controls_byte_exact(self):
        stream = [(0x91, 8, 127), (0xB1, 10, 1), (0xB1, 10, 1), (0x91, 8, 0),
                  (0xB4, 9, 1), (0xB4, 9, 1), (0x91, 3, 127),
                  (0xB1, 8, 62), (0xB1, 40, 35)]
        regular = STANDARD.translator()
        hybrid = replace(STANDARD, sampling="aggregate", every=2, sampling_modes=("bend",)).translator()
        for i, packet in enumerate(stream):
            self.assertEqual(hybrid.feed(packet, i * .002), regular.feed(packet, i * .002))

    def test_abrupt_stops_and_reversals_with_simulated_stalls(self):
        for mode in ("bend", "scratch", "search"):
            for sampling in ("legacy", "aggregate"):
                for every in range(1, 5):
                    with self.subTest(mode=mode, sampling=sampling, every=every):
                        profile = replace(STANDARD, sampling=sampling, every=every)
                        wrong, reversal, _, tail = timing(profile, mode, .002)
                        self.assertEqual((wrong, reversal, tail), (0, 0, 0))
                        self.assertLessEqual(timing(profile, mode, .002, .005)[3], .008)
                        self.assertEqual(timing(profile, mode, .002, .040)[3], 0)

    def test_rapid_reversals_never_replay_motion_from_a_preceding_direction(self):
        directions = (1, 1, 127, 127, 1, 127, 1, 127)
        stream = [(i * .002, (0xB1, 9, value)) for i, value in enumerate(directions)]
        for sampling in ("legacy", "aggregate"):
            profile = replace(STANDARD, sampling=sampling, every=4)
            for stalls in ((), ((.003, .005),)):
                motion = packets(playback(profile, stream, stalls).output)
                self.assertEqual([round(at, 3) for at, _ in motion],
                                 [0, .005 if stalls else .004, .008, .010, .012, .014])
                self.assertEqual([value > 64 for _, (_, _, value) in motion],
                                 [True, False, True, False, True, False])

    @unittest.skipUnless(Path("captures/inpulse500-01.csv").is_file(), "local hardware capture absent")
    def test_capture_preserves_most_bend_movement_with_bundling_vs_sampling(self):
        capture = load_capture(Path("captures/inpulse500-01.csv"))
        base = packets(playback(STANDARD, capture).output)
        aggregate = packets(playback(replace(STANDARD, sampling="aggregate", every=2), capture).output)
        legacy = packets(playback(replace(STANDARD, sampling="legacy", every=4), capture).output)
        self.assertLess(len(aggregate), len(base) * .70)
        self.assertGreater(steps_by_mode(aggregate)["bend"], steps_by_mode(base)["bend"] * .97)
        self.assertLess(steps_by_mode(legacy)["bend"], steps_by_mode(base)["bend"] * .30)
