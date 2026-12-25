import unittest
from pathlib import Path

from rekordjog500.jog_benchmark import (
    FAST_STALL, LONG_STALL, SHORT_STALL, Profile, gain_error, load_capture,
    nominal_step, playback, regular_motion, sweep,
)


class JogBenchmarkTest(unittest.TestCase):
    def test_selected_tuning_reaches_model_goals(self):
        baseline = Profile()
        selected = Profile(4, 2.85, 24, .5, 8, 6)
        self.assertLess(gain_error(selected), gain_error(baseline) / 100)
        self.assertAlmostEqual(nominal_step(selected, "bend", .003), 6, delta=.05)
        self.assertGreater(nominal_step(selected, "search", .003), 35)
        self.assertAlmostEqual(nominal_step(selected, "search", .020), 24)

    def test_long_stall_trades_old_motion_for_freshness_without_losing_controls(self):
        stream = regular_motion()
        previous = playback(Profile(), stream, LONG_STALL)
        new = playback(Profile(4, 2.85, 24, .5, 8, 6), stream, LONG_STALL)
        self.assertGreater(max(previous.ages_ms), 18)
        self.assertLessEqual(max(new.ages_ms), 8)
        self.assertLess(new.peak, previous.peak)
        old_notes = [message for _, message in previous.output if message[0] >> 4 == 9]
        new_notes = [message for _, message in new.output if message[0] >> 4 == 9]
        self.assertEqual(old_notes, new_notes)
        motion = [(at, packet) for at, packet in new.output if packet[0] == 0xB0 and packet[1] == 0x21]
        self.assertTrue(all(packet[2] < 64 for at, packet in motion if at >= .16))

    def test_short_stalls_at_two_input_rates_keep_control_and_motion(self):
        selected = Profile(4, 2.85, 24, .5, 8, 6)
        for stream, stalls in ((regular_motion(), SHORT_STALL),
                               (regular_motion(.00125), FAST_STALL)):
            self.assertEqual(playback(selected, stream, stalls).drops,
                             playback(Profile(), stream, stalls).drops)

    @unittest.skipUnless(Path("captures/inpulse500-01.csv").is_file(), "local hardware capture absent")
    def test_tuning_is_reproducible_on_entire_hardware_capture(self):
        capture = load_capture(Path("captures/inpulse500-01.csv"))
        selected, gains, queues = sweep(capture)
        self.assertEqual((selected, gains, queues), (Profile(4, 2.85, 24, .5, 8, 6), 320, 30))
        self.assertEqual(playback(selected, capture).drops, 0)
