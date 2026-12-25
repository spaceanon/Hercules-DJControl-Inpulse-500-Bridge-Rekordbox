import json
import tempfile
import unittest
from pathlib import Path

from rekordjog500 import settings as settings_file
from rekordjog500.live_settings import QUIET_S, LiveSettings
from rekordjog500.pad_mapping import PadCommands, PadLayout
from rekordjog500.settings import DEFAULT_SETTINGS, Settings
from rekordjog500.ddj_sx_protocol import (SEARCH_PERCENT_DEFAULT, SEARCH_PERCENT_MAX, SEARCH_PERCENT_MIN,
                                          SXGeometry, WIND_CALM_TURNS, WIND_FULL_TURNS, WIND_LEVELS,
                                          WIND_PERIOD_S, wind_seconds)
from rekordjog500.translate import Translator

SHIFT = 4
EDGE, TOP = 9, 10


def translator(percent=None):
    t = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=SXGeometry())
    t.follow_vinyl(0, True)
    if percent is not None:
        t.native_motion.set_search_percent(percent)
    return t


def run(t, script):
    """All packets for a script of (kind, time): touch_on/touch_off, edge/top, SHIFT: sedge/stop."""
    out = []
    for kind, at in script:
        if kind == "touch_on":
            out += t.feed((0x91, 8, 127), at)
        elif kind == "touch_off":
            out += t.feed((0x91, 8, 0), at)
        else:   # SHIFT is part of the status byte of the jog messages: 0xB4 = deck 1 with SHIFT
            status = 0xB4 if kind.startswith("s") else 0xB1
            out += t.feed((status, EDGE if kind.endswith("edge") else TOP, 1), at)
        out += t.flush(at + .0031)
    return out


def ticks(count, kind, start=1.0, step=.012):
    return [(kind, start + index * step) for index in range(count)]


def total(packets, target):
    return sum(message[2] - 64 for message in packets if message[1] == target)


MIXED = ([("touch_on", .1)] + ticks(40, "top", .2) + [("touch_off", .8)]            # scratch on the top
         + ticks(40, "edge", 1.0)                                                    # bend on the rim
         + ticks(60, "stop", 1.7) + ticks(30, "sedge", 2.6)                          # SHIFT: top and rim
         + ticks(20, "top", 3.2) + ticks(20, "edge", 3.5))


class SearchSpeedTest(unittest.TestCase):
    def test_limits_and_default(self):
        self.assertEqual((SEARCH_PERCENT_MIN, SEARCH_PERCENT_DEFAULT, SEARCH_PERCENT_MAX), (25, 100, 200))
        t = translator()
        self.assertEqual(t.native_motion.search_percent, 100)
        t.native_motion.set_search_percent(5)
        self.assertEqual(t.native_motion.search_percent, 25)
        t.native_motion.set_search_percent(900)
        self.assertEqual(t.native_motion.search_percent, 200)

    def test_slow_turning_at_100_percent_is_the_unchanged_path(self):
        """Turning slowly (below the calm limit) nothing is accelerated: 2048 steps per turn as always."""
        plain = run(translator(), MIXED)
        self.assertTrue(plain)
        self.assertEqual(run(translator(100), MIXED), plain)
        self.assertEqual(total(plain, 0x1F), 60 * 2048 // 720)
        # the path itself: set to another value and back to 100 gives the same bytes again
        t = translator(37)
        t.native_motion.set_search_percent(100)
        self.assertEqual(run(t, MIXED), plain)

    # Rekordbox as measured (wind_experiment, 23.12.2026): a jump with the first message, then one every 0.2 s whose
    # width follows from the rate just before it (here 80 ms), in steps per 0.2 s.
    LIMITS = ((775, 24.), (480, 12.), (225, 8 / 3), (125, 4 / 3), (1, 2 / 3))

    def rekordbox(self, turns, percent=100, seconds=8., period=WIND_PERIOD_S, offset=0.):
        """The jumps Rekordbox makes while the platter turns evenly."""
        gap = 1 / (turns * 720)
        t, sent = translator(percent), []
        for index in range(int(seconds / gap)):
            at = 1. + index * gap
            while t.deadline is not None and t.deadline < at:
                due = t.deadline
                sent += [(due, abs(p[2] - 64)) for p in t.flush(due) if p[1] == 0x1F]
            sent += [(at, abs(p[2] - 64)) for p in t.feed((0xB4, TOP, 1), at) if p[1] == 0x1F]
        jumps, at = [2 / 3], sent[0][0] + period + offset
        while at <= sent[-1][0]:
            rate = sum(steps for when, steps in sent if at - .08 < when <= at) * 2.5
            jumps.append(next(size for limit, size in self.LIMITS if rate >= limit))
            at += period
        return jumps

    def speed(self, *args, **kwargs):
        jumps = self.rekordbox(*args, **kwargs)
        return sum(jumps) / len(jumps)

    def test_the_average_grows_steadily_from_the_smallest_to_the_largest_jump(self):
        speeds = [self.speed(turns) for turns in (.2, .3, .4, .5, .6, .7, .8, .9, 1., 1.1, 1.2, 1.3, 1.5)]
        for slower, faster in zip(speeds, speeds[1:]):
            self.assertGreater(faster, slower)
            self.assertLess(faster, 2.2 * slower + .5)                  # before Phase 43: 4.5 times at once
        self.assertAlmostEqual(speeds[0], 2 / 3, places=2)
        self.assertGreater(speeds[-1], 23)

    def test_the_average_is_the_wanted_one_also_when_the_clocks_do_not_agree_exactly(self):
        for turns in (.4, .6, .8, 1., 1.2):
            for period, offset in ((WIND_PERIOD_S, 0.), (.1995, 0.), (.2025, 0.), (WIND_PERIOD_S, .02)):
                wanted = wind_seconds(turns, 100)
                self.assertLess(abs(self.speed(turns, period=period, offset=offset) - wanted), .2 * wanted, (turns, period))

    def test_only_neighbouring_widths_are_mixed_evenly(self):
        for turns, widths in ((.6, {1.3, 2.7}), (1., {2.7, 12.}), (1.3, {12., 24.})):
            jumps = [round(size, 1) for size in self.rekordbox(turns)[2:]]
            self.assertEqual(set(jumps), widths)
        jumps = self.rekordbox(.8)[2:]                                   # mostly 2.7 s, now and then 12 s
        far = [index for index, size in enumerate(jumps) if size == 12.]
        self.assertGreater(len(far), 3)
        self.assertNotIn([12.] * 3, [jumps[index:index + 3] for index in range(len(jumps))])

    def test_the_largest_jumps_need_fast_turning_and_come_at_once(self):
        self.assertNotIn(24., self.rekordbox(1.))
        self.assertEqual(self.rekordbox(1.5)[1:4], [24.] * 3)            # from the first decision (0.2 s) on
        self.assertEqual(self.rekordbox(3.)[1:4], [24.] * 3)

    def test_the_slider_shifts_the_curve(self):
        for turns in (.8, 1.2):
            speeds = [self.speed(turns, percent) for percent in (25, 50, 100, 150, 200)]
            self.assertEqual(speeds, sorted(speeds))
            self.assertGreater(self.speed(turns, 200), 2 * self.speed(turns, 100) if turns < 1 else 23)
            self.assertLess(self.speed(turns, 50), .5 * self.speed(turns, 100))
        self.assertAlmostEqual(self.speed(.1, 200), 2 / 3, places=2)     # a calm hand stays calm

    def test_the_curve_has_no_step(self):
        self.assertEqual(wind_seconds(WIND_CALM_TURNS, 100), WIND_LEVELS[0][0])
        self.assertAlmostEqual(wind_seconds(WIND_FULL_TURNS, 100), WIND_LEVELS[-1][0])
        self.assertAlmostEqual(wind_seconds(5, 100), WIND_LEVELS[-1][0])
        for percent in (25, 100, 200):
            wanted = [wind_seconds(turns / 100, percent) for turns in range(500)]
            for before, after in zip(wanted, wanted[1:]):
                self.assertTrue(before <= after < before * 1.1)

    def slow_messages(self, gap, way=1, percent=100, count=20, tail=.3):
        """(time, step) of the winding messages while a step of the wheel comes every `gap` seconds."""
        t, sent, end = translator(percent), [], 1 + (count - 1) * gap
        for at in [1 + index * gap for index in range(count)] + [end + tail]:
            while t.deadline is not None and t.deadline < at:
                due = t.deadline
                sent += [(due, p[2] - 64) for p in t.flush(due) if p[1] == 0x1F]
            if at <= end:
                sent += [(at, p[2] - 64) for p in t.feed((0xB4, TOP, 1 if way > 0 else 0x7F), at) if p[1] == 0x1F]
        return sent, end

    def test_slow_turning_leaves_no_pause_in_which_rekordbox_would_jump_the_wrong_way(self):
        for gap in (.008, .025, .04, .058):
            for percent in (25, 100, 200):
                sent, end = self.slow_messages(gap, percent=percent)
                pauses = [b[0] - a[0] for a, b in zip(sent, sent[1:])]
                self.assertLess(max(pauses), .025, (gap, percent))
                self.assertTrue(all(step > 0 for _, step in sent))
                self.assertLessEqual(sent[-1][0], end + .061)             # nothing later than that after the last step
                # still the smallest jump: fewer steps in any 0.2 s than the next width needs
                for at, _ in sent:
                    self.assertLess(sum(step for when, step in sent if at <= when < at + .2), 160)

    def test_backwards_is_the_mirror_of_forwards(self):
        for gap in (.004, .02, .05, .1):
            forwards, backwards = self.slow_messages(gap)[0], self.slow_messages(gap, -1)[0]
            self.assertEqual(forwards, [(at, -step) for at, step in backwards])

    def test_letting_go_ends_slow_winding_at_once(self):
        t = translator()
        t.feed((0x94, 8, 127), .99)
        for index in range(5):
            t.feed((0xB4, TOP, 1), 1 + index * .03)
        self.assertIsNotNone(t.deadline)
        t.feed((0x94, 8, 0), 1.125)
        self.assertEqual([p for p in t.flush(1.2) if p[1] == 0x1F], [])

    def test_turning_back_never_sends_a_step_the_wrong_way(self):
        t = translator()
        for index in range(400):
            forwards = index // 100 % 2 == 0
            for packet in t.feed((0xB4, TOP, 1 if forwards else 0x7F), 1 + index * .001):
                if packet[1] == 0x1F:
                    self.assertEqual(packet[2] > 64, forwards)

    def test_the_first_ticks_and_a_trembling_hand_are_not_accelerated(self):
        t = translator()
        shake = []
        for index in range(60):                                        # 3 ticks one way, 3 back, 2 ms apart
            value = 1 if index // 3 % 2 else 0x7F
            shake += [abs(p[2] - 64) for p in t.feed((0xB4, TOP, value), 1 + index * .002) if p[1] == 0x1F]
        self.assertLessEqual(sum(shake), 60 * 2048 / 720 + 1)

    def test_nothing_is_sent_after_letting_go(self):
        t = translator()
        t.feed((0x91, 8, 127), .9)
        for index in range(300):
            t.feed((0xB4, TOP, 2), 1 + index * .001)
        t.feed((0x94, 8, 0), 1.301)
        t.feed((0x91, 8, 0), 1.301)
        after = [p for at in range(1, 400) for p in t.flush(1.301 + at / 1000)]
        self.assertEqual([p for p in after if p[1] == 0x1F], [])

    def test_only_winding_on_the_top_changes(self):
        base = run(translator(), MIXED)
        before = len(run(translator(), [item for item in MIXED if item[1] < 1.7]))
        for percent in (25, 200):
            moved = run(translator(percent), MIXED)
            self.assertNotEqual(moved, base)
            self.assertEqual(moved[:before], base[:before])            # scratch and rim bend before it
            # Every packet that is not the winding itself is exactly as at 100 %, also after it.
            self.assertEqual([m for m in moved if m[1] != 0x1F], [m for m in base if m[1] != 0x1F])

    def test_rim_scratch_and_bend_do_not_depend_on_the_percentage(self):
        script = ([("touch_on", .1)] + ticks(40, "top", .2) + [("touch_off", .8)] + ticks(40, "edge", 1.0)
                  + ticks(30, "sedge", 1.7) + ticks(20, "top", 2.4))
        base = run(translator(100), script)
        for percent in (25, 50, 150, 200):
            with self.subTest(percent=percent):
                self.assertEqual(run(translator(percent), script), base)

    def test_change_between_two_windings_takes_effect_cleanly(self):
        t = translator()
        first = run(t, ticks(100, "stop", 1.0, .015))
        t.native_motion.set_search_percent(200)
        second = run(t, ticks(100, "stop", 3.0, .015))
        self.assertEqual(total(first, 0x1F), 284)       # 100 ticks of 720 = 284.4 of 2048
        self.assertEqual(total(second, 0x1F), 569)      # 2 x 284.4 and the fraction left from before


class SearchSettingTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"
        self.motion = translator().native_motion
        self.now = [50.]
        self.jog = [None]
        self.reports = []
        self.live = LiveSettings(self.path, PadCommands(), PadLayout(), lambda old: None,
                                 jog_active_at=lambda: self.jog[0], report=self.reports.append,
                                 clock=lambda: self.now[0], set_search=self.motion.set_search_percent)

    def test_file_value_and_default(self):
        self.live.start()
        self.addCleanup(self.live.close)
        self.assertEqual(self.motion.search_percent, 100)
        self.assertEqual(Settings().search_percent, 100)

    def test_value_from_the_file_at_start(self):
        settings_file.save(Settings(search_percent=60), self.path)
        self.live.start()
        self.addCleanup(self.live.close)
        self.assertEqual(self.motion.search_percent, 60)

    def test_out_of_range_or_wrong_type_is_the_default_with_notice(self):
        for value in (0, 24, 201, 1000, -5, "schnell", 99.5, True, None):
            with self.subTest(value=value):
                self.path.write_text(json.dumps({"version": 1, "search_percent": value}), encoding="utf-8")
                settings, notice = settings_file.load(self.path)
                self.assertEqual(settings.search_percent, 100)
                self.assertIn("Winding speed", notice)
        for value in (25, 100, 200):
            self.path.write_text(json.dumps({"version": 1, "search_percent": value}), encoding="utf-8")
            self.assertEqual(settings_file.load(self.path), (Settings(search_percent=value), None))

    def test_change_waits_for_a_quiet_jogwheel(self):
        self.live.signature = self.live.stat()
        settings_file.save(Settings(search_percent=150), self.path)
        self.live.check()
        self.jog[0] = self.now[0] - QUIET_S / 2
        self.assertFalse(self.live.poll())
        self.assertEqual(self.motion.search_percent, 100)
        self.now[0] += QUIET_S
        self.assertTrue(self.live.poll())
        self.assertEqual(self.motion.search_percent, 150)
        self.assertIn("Winding speed applied: 150 percent", self.reports[-1])

    def test_default_settings_have_the_standard_winding(self):
        self.assertEqual(DEFAULT_SETTINGS.search_percent, 100)


if __name__ == "__main__":
    unittest.main()
