"""Pushing on the rim (pitch bend): 25-200 %, at 100 % byte for byte as before, nothing else changes."""
import json
import tempfile
import unittest
from pathlib import Path

from rekordjog500 import settings as settings_file
from rekordjog500.ddj_sx_protocol import BEND_PERCENT_DEFAULT, BEND_PERCENT_MAX, BEND_PERCENT_MIN
from rekordjog500.live_settings import QUIET_S, LiveSettings
from rekordjog500.pad_mapping import PadCommands, PadLayout
from rekordjog500.settings import DEFAULT_SETTINGS, Settings
from tests.test_search_speed import MIXED, run, ticks, total, translator

BEND = 0x21


def bend_translator(percent=None, search=None):
    t = translator(search)
    if percent is not None:
        t.native_motion.set_bend_percent(percent)
    return t


class BendTest(unittest.TestCase):
    def test_limits_and_default(self):
        self.assertEqual((BEND_PERCENT_MIN, BEND_PERCENT_DEFAULT, BEND_PERCENT_MAX), (25, 100, 200))
        t = bend_translator()
        self.assertEqual(t.native_motion.bend_percent, 100)
        t.native_motion.set_bend_percent(1)
        self.assertEqual(t.native_motion.bend_percent, 25)
        t.native_motion.set_bend_percent(5000)
        self.assertEqual(t.native_motion.bend_percent, 200)

    def test_100_percent_is_byte_identical(self):
        plain = run(translator(), MIXED)
        self.assertTrue(plain)
        self.assertEqual(run(bend_translator(100), MIXED), plain)
        t = bend_translator(37)
        t.native_motion.set_bend_percent(100)                      # away and back gives the same bytes again
        self.assertEqual(run(t, MIXED), plain)

    def test_totals_scale_with_the_percentage(self):
        script = ticks(720, "edge", 1.0, .004)                      # one turn of the rim
        results = {percent: total(run(bend_translator(percent), script), BEND) for percent in (25, 50, 100, 150, 200)}
        self.assertEqual(results[100], 2048)
        self.assertEqual(results[200], 4096)
        self.assertEqual(results[25], 512)
        self.assertEqual(results[50], 1024)
        self.assertEqual(results[150], 3072)

    def test_only_the_rim_bend_changes_scratch_winding_and_timing_stay(self):
        base = run(translator(), MIXED)
        for percent in (25, 200):
            with self.subTest(percent=percent):
                moved = run(bend_translator(percent), MIXED)
                self.assertNotEqual(moved, base)
                self.assertEqual([m for m in moved if m[1] != BEND], [m for m in base if m[1] != BEND])
                # scratch (0x22), winding (0x1F), platter bend (0x23): the same packets in the same order
                for target in (0x22, 0x1F, 0x23):
                    self.assertEqual([m for m in moved if m[1] == target], [m for m in base if m[1] == target])

    def test_the_winding_and_the_bend_setting_do_not_disturb_each_other(self):
        base = run(translator(), MIXED)
        both = run(bend_translator(100, search=100), MIXED)
        self.assertEqual(both, base)
        winding = run(translator(200), MIXED)
        both = run(bend_translator(100, search=200), MIXED)
        self.assertEqual(both, winding)

    def test_a_change_between_two_pushes_takes_effect_cleanly(self):
        t = bend_translator()
        first = run(t, ticks(100, "edge", 1.0, .004))
        t.native_motion.set_bend_percent(200)
        second = run(t, ticks(100, "edge", 2.0, .004))
        self.assertEqual(total(first, BEND), 284)
        self.assertEqual(total(second, BEND), 568)


class BendSettingTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"
        self.motion = translator().native_motion
        self.now, self.jog, self.reports = [50.], [None], []
        self.live = LiveSettings(self.path, PadCommands(), PadLayout(), lambda old: None,
                                 jog_active_at=lambda: self.jog[0], report=self.reports.append,
                                 clock=lambda: self.now[0], set_search=self.motion.set_search_percent,
                                 set_bend=self.motion.set_bend_percent)

    def test_default_and_file_value(self):
        self.assertEqual(Settings().bend_percent, 100)
        self.assertNotIn("bend_percent", DEFAULT_SETTINGS.to_json())       # old files and new defaults look alike
        settings_file.save(Settings(bend_percent=60), self.path)
        self.live.start()
        self.addCleanup(self.live.close)
        self.assertEqual(self.motion.bend_percent, 60)

    def test_bad_values_give_the_default_with_a_notice(self):
        for value in (0, 24, 201, "stark", 99.5, True, None):
            with self.subTest(value=value):
                self.path.write_text(json.dumps({"version": 1, "bend_percent": value}), encoding="utf-8")
                settings, notice = settings_file.load(self.path)
                self.assertEqual(settings.bend_percent, 100)
                self.assertIn("Pushing on the rim", notice)

    def test_a_change_waits_for_a_quiet_jogwheel_and_never_comes_mid_movement(self):
        self.live.signature = self.live.stat()
        settings_file.save(Settings(bend_percent=150), self.path)
        self.live.check()
        self.jog[0] = self.now[0] - QUIET_S / 2
        self.assertFalse(self.live.poll())
        self.assertEqual(self.motion.bend_percent, 100)
        self.now[0] += QUIET_S
        self.assertTrue(self.live.poll())
        self.assertEqual(self.motion.bend_percent, 150)
        self.assertIn("Pushing on the rim applied: 150 percent", self.reports[-1])


class WindowBendTest(unittest.TestCase):
    def test_the_slider_is_saved_and_comes_back(self):
        from rekordjog500 import fenster
        from rekordjog500.texte import set_language
        from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root

        set_language("de")
        self.addCleanup(set_language, "de")
        root = make_root()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "RekordJog" / "settings.json"
            settings_file.save(Settings(language="de"), path)       # without a file the window starts in English
            app = fenster.App(root, bridge_factory=FakeBridge, settings_path=path, start_status_thread=False,
                              setup_check=lambda: SETUP_CHECKS, autostart_api=NO_AUTOSTART, rekordbox_check=lambda: False)
            self.assertEqual(app.bend.get(), 100)
            app.bend.set(150)
            app.jog_changed()
            self.assertEqual(settings_file.load(path)[0].bend_percent, 100)          # saved once it stands still
            self.assertEqual(app.bend_label.cget("text"), "150 %")
            app.save_jog()
            loaded = settings_file.load(path)[0]
            self.assertEqual((loaded.bend_percent, loaded.search_percent), (150, 100))
            self.assertIn("gespeichert", app.saved_note.cget("text"))


if __name__ == "__main__":
    unittest.main()
