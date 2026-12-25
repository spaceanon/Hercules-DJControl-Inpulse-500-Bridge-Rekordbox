from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from rekordjog500.app_probe import SEARCH_PROFILES, TICKS, run
from rekordjog500.translate import Translator


class JogCadenceTest(unittest.TestCase):
    def test_cadence_uses_fresh_input_instead_of_scheduled_tail(self):
        test = Translator(ddj_sx_jog=True, ddj_sx_bend="native", jog_gain=4,
                          jog_sampling="cadence", jog_cadence_ms=3)
        edge = (0xB1, 9, 1)
        self.assertEqual(test.feed(edge, .000), [(0xB0, 0x21, 68)])
        self.assertEqual(test.feed(edge, .001), [])
        self.assertEqual(test.feed(edge, .002), [])
        self.assertEqual(test.feed(edge, .003), [(0xB0, 0x21, 76)])
        self.assertEqual(test.feed(edge, .004), [])
        self.assertEqual(test.flush(.020), [])
        self.assertEqual(test.feed((0xB1, 9, 127), .021), [(0xB0, 0x21, 60)])

    def test_long_interval_does_not_send_expired_accumulation(self):
        test = Translator(ddj_sx_jog=True, jog_gain=4, jog_sampling="cadence", jog_cadence_ms=13)
        edge = (0xB1, 9, 1)
        self.assertEqual(test.feed(edge, 0), [(0xB0, 0x22, 68)])
        for at in (.001, .003, .005, .006, .012):
            self.assertEqual(test.feed(edge, at), [])
        self.assertEqual(test.feed(edge, .013), [(0xB0, 0x22, 76)])

    def test_shift_vinyl_off_bends_without_a_shifted_touch(self):
        test = Translator(ddj_sx_jog=True, ddj_sx_bend="native", vinyl=False,
                          shift_vinyl_off_bend=True, shift_bend_gain=8)
        self.assertEqual(test.feed((0x91, 4, 127), 0), [])
        self.assertEqual(test.feed((0x91, 8, 127), .001), [])
        self.assertEqual(test.feed((0xB4, 9, 1), .002), [(0xB0, 0x21, 72)])
        self.assertEqual(test.feed((0xB4, 10, 127), .004), [(0xB0, 0x23, 56)])
        self.assertEqual(test.feed((0x91, 3, 0), .006), [])
        self.assertEqual(test.feed((0x91, 4, 0), .008), [])
        self.assertEqual(test.feed((0x91, 3, 127), .010),
                         [(0x90, 0x17, 127), (0x90, 0x17, 0), (0x90, 0x36, 127)])
        self.assertEqual(test.feed((0xB4, 9, 1), .012),
                         [(0x90, 0x36, 0), (0x90, 0x67, 127), (0xB0, 0x26, 68)])

    def test_shift_cadence_keeps_current_bend_grouping_and_scratch_routes(self):
        test = Translator(ddj_sx_jog=True, ddj_sx_bend="native", jog_gain=4,
                          jog_sampling="aggregate", jog_every=2, jog_sampling_modes=("bend",),
                          search_cadence_ms=3, search_gain=18, search_accel=0)
        self.assertEqual(test.feed((0xB4, 9, 1), .000), [(0xB0, 0x26, 82)])
        self.assertEqual(test.feed((0xB4, 9, 1), .002), [])
        self.assertEqual(test.feed((0xB4, 9, 1), .004), [(0xB0, 0x26, 100)])
        self.assertEqual(test.feed((0xB1, 9, 127), .006), [(0xB0, 0x21, 60)])
        self.assertEqual(test.feed((0xB1, 9, 127), .008), [])
        self.assertEqual(test.feed((0xB1, 9, 127), .010), [(0xB0, 0x21, 56)])
        self.assertEqual(test.feed((0x91, 8, 127), .012), [(0x90, 0x36, 127)])
        self.assertEqual(test.feed((0xB1, 10, 1), .014), [(0xB0, 0x22, 68)])
        self.assertEqual(test.feed((0x91, 8, 0), .017), [(0x90, 0x36, 0)])

    def test_application_script_labels_and_drives_all_trials_without_catchup(self):
        time = SimpleNamespace(now=0.)
        log = Mock()
        outputs = []

        @contextmanager
        def timer():
            def wait_until(deadline):
                time.now = deadline
                if 0.751 < deadline < 0.753:
                    time.now += .010
            yield wait_until

        run(outputs.append, log, clock=lambda: time.now, timer=timer)
        counts = {}
        for call in log.mark.call_args_list:
            stage = call.args[0]
            counts[stage] = counts.get(stage, 0) + 1
        self.assertEqual(counts["app_probe_start"], len(SEARCH_PROFILES) * 2)
        self.assertEqual(counts["input"], len(SEARCH_PROFILES) * 2 * TICKS - 1)
        self.assertEqual(counts["app_probe_late"], 1)
        self.assertEqual({(status, cc) for status, cc, _ in outputs}, {(0xB0, 0x26)})
