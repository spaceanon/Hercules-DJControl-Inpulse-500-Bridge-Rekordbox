"""Cycling through the pages: settings, live takeover, window switch, lights of the old groups."""
import json
import tempfile
import unittest
from pathlib import Path

from rekordjog500 import settings as settings_file
from rekordjog500.live_settings import LiveSettings
from rekordjog500.pad_mapping import BANKS, PadCommands, PadFeedback, PadLayout, dim_color
from rekordjog500.settings import DEFAULT_SETTINGS, Settings
from rekordjog500.texte import set_language


class PagingSettingsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"

    def test_defaults_are_not_written_and_old_files_stay_valid(self):
        self.assertTrue(DEFAULT_SETTINGS.page_cycle)
        self.assertNotIn("page_cycle", DEFAULT_SETTINGS.to_json())
        self.assertFalse(hasattr(DEFAULT_SETTINGS, "page_rekordbox_wraps"))
        self.path.write_text(json.dumps({"version": 1, "pad_slots": list(DEFAULT_SETTINGS.pad_slots)}), encoding="utf-8")
        self.assertEqual(settings_file.load(self.path), (DEFAULT_SETTINGS, None))

    def test_round_trip_and_garbage_gives_the_default_silently(self):
        settings_file.save(Settings(page_cycle=False), self.path)
        self.assertFalse(settings_file.load(self.path)[0].page_cycle)
        self.path.write_text(json.dumps({"version": 1, "page_cycle": "nein"}), encoding="utf-8")
        loaded, notice = settings_file.load(self.path)
        self.assertEqual((loaded.page_cycle, notice), (True, None))

    def test_an_old_file_with_the_removed_switch_stays_valid_and_the_switch_is_never_written(self):
        self.path.write_text(json.dumps({"version": 1, "page_cycle": False, "page_rekordbox_wraps": True}),
                             encoding="utf-8")
        loaded, notice = settings_file.load(self.path)
        self.assertEqual((loaded.page_cycle, notice), (False, None))
        settings_file.save(loaded, self.path)
        self.assertNotIn("page_rekordbox_wraps", self.path.read_text(encoding="utf-8"))

    def test_the_bridge_takes_the_switches_over_at_start_and_while_running(self):
        pads, reports = PadCommands(), []
        live = LiveSettings(self.path, pads, PadLayout(), lambda old: None, report=reports.append)
        settings_file.save(Settings(page_cycle=False), self.path)
        live.start()
        self.addCleanup(live.close)
        self.assertFalse(pads.cycle)
        live.signature = live.stat()
        settings_file.save(Settings(page_cycle=True), self.path)
        live.check()
        self.assertTrue(live.poll())
        self.assertTrue(pads.cycle)
        self.assertIn("Paging with the mode key", reports[-1])


class OldGroupLightsTest(unittest.TestCase):
    def beat_jump_colors(self, feedback, deck=0):
        return [feedback.pad_color((0x96 + deck, 7 * 16 + pad)) for pad in range(8)]

    def test_beat_jump_has_the_same_colors_on_every_page(self):
        from rekordjog500.pad_mapping import BEAT_JUMP_COLORS
        feedback = PadFeedback()
        feedback.deck_loaded = [True, True]
        page_1 = self.beat_jump_colors(feedback)
        self.assertEqual(page_1, [dim_color(color) for color in BEAT_JUMP_COLORS[:8]])      # at rest: weak
        for page in (*range(9), 5):      # all nine pages (Rekordbox sends no color per page)
            self.assertTrue(feedback.set_page(0, 7, page) is not None)
            self.assertEqual(self.beat_jump_colors(feedback), page_1, page)
        feedback.set_page(0, 7, 1)
        feedback.receive((0x97, 0x40 + 2, 0x7F))                       # pad 3 pressed on page 2: bright, its own color
        colors = self.beat_jump_colors(feedback)
        self.assertEqual(colors[2], BEAT_JUMP_COLORS[2])
        self.assertEqual(colors[:2] + colors[3:], page_1[:2] + page_1[3:])
        self.assertEqual({BEAT_JUMP_COLORS[i] == BEAT_JUMP_COLORS[0] for i in (0, 1, 6, 7)}, {True})   # 1, 2, 7, 8 one color
        self.assertEqual({BEAT_JUMP_COLORS[i] == BEAT_JUMP_COLORS[2] for i in (2, 3, 4, 5)}, {True})   # 3 to 6 the other
        self.assertNotEqual(BEAT_JUMP_COLORS[0], BEAT_JUMP_COLORS[2])

    def test_beat_jump_without_a_track_stays_like_the_other_modes(self):
        feedback = PadFeedback()
        feedback.set_page(0, 7, 1)
        self.assertEqual(self.beat_jump_colors(feedback), [0] * 8)

    def test_sampler_page_turn_keeps_what_rekordbox_reported_on_both_decks(self):
        feedback = PadFeedback()
        feedback.receive((0x97, 0x30 + 1, 0x7F))                       # deck 1 pad 2 on (Rekordbox)
        feedback.receive((0x98, 0x30 + 4, 0x7F))                       # deck 2 pad 5 on
        feedback.receive((0x98, 0x30 + 6, 0))                          # deck 2 pad 7 reported off
        before = [feedback.pad_color((0x96 + deck, 3 * 16 + pad)) for deck in (0, 1) for pad in range(8)]
        leds = feedback.set_page(1, 3, 1)                              # turned on deck 2: both decks follow
        self.assertEqual({(deck, 3) for deck in (0, 1)}, {key for key in feedback.page_unsure if key[1] == 3})
        after = [feedback.pad_color((0x96 + deck, 3 * 16 + pad)) for deck in (0, 1) for pad in range(8)]
        weak = dim_color(BANKS[3].color)
        for index, (old, new) in enumerate(zip(before, after)):
            deck, pad = divmod(index, 8)
            reported = (deck, pad) in ((0, 1), (1, 4), (1, 6))
            self.assertEqual(new, old if reported else weak, (deck, pad))      # reported: kept (even off); the rest weak
        self.assertEqual(after[8 + 6], 0)                              # "off" from Rekordbox is not overruled
        self.assertTrue(all(led[0] in (0x96, 0x97) for led in leds))
        self.assertTrue({0x96, 0x97} <= {led[0] for led in leds})      # packets for both decks

    def test_sampler_the_newest_report_always_wins_even_when_pages_turn_fast(self):
        feedback = PadFeedback()
        for page in (1, 2, 3, 2, 1, 0):
            feedback.set_page(page % 2, 3, page)                       # fast turns, from both decks
            feedback.receive((0x97, 0x30 + 3, 0x7F))                   # a report of the last page arrives late
            feedback.receive((0x97, 0x30 + 3, 0))                      # and the newest one: off
        self.assertEqual(feedback.pad_color((0x96, 3 * 16 + 3)), 0)
        feedback.receive((0x98, 0x30 + 3, 0x7F))
        self.assertNotEqual(feedback.pad_color((0x97, 3 * 16 + 3)), 0)
        # the bank never goes dark as a whole: unreported pads stay weak
        self.assertEqual(feedback.pad_color((0x97, 3 * 16 + 0)), dim_color(BANKS[3].color))

    def test_other_groups_are_untouched(self):
        feedback = PadFeedback()
        for bank in (0, 1, 2, 4, 5, 6):
            self.assertEqual(feedback.set_page(0, bank, 1), [])
        self.assertEqual(feedback.page_unsure, {})


class WindowSwitchTest(unittest.TestCase):
    def test_switches_are_saved_at_once_and_come_back(self):
        from rekordjog500 import fenster
        from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root

        set_language("de")
        self.addCleanup(set_language, "de")
        root = make_root()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "RekordJog" / "settings.json"
            app = fenster.App(root, bridge_factory=FakeBridge, settings_path=path, start_status_thread=False,
                              setup_check=lambda: SETUP_CHECKS, autostart_api=NO_AUTOSTART, rekordbox_check=lambda: False)
            self.assertTrue(app.cycle_var.get())
            self.assertFalse(hasattr(app, "wraps_var"))
            app.cycle_var.set(False)
            app.cycle_ticked()
            self.assertFalse(settings_file.load(path)[0].page_cycle)
            self.assertEqual(app.cycle_var.get(), False)
            self.assertTrue(app.scroll_var.get())
            app.scroll_var.set(False)
            app.scroll_ticked()
            saved = settings_file.load(path)[0]
            self.assertEqual((saved.scroll_display, saved.page_cycle), (False, False))

    def test_the_second_switch_is_grey_when_it_can_do_nothing(self):
        from rekordjog500 import fenster
        from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root

        root = make_root()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            app = fenster.App(root, bridge_factory=FakeBridge, settings_path=Path(folder) / "s.json", start_status_thread=False,
                              setup_check=lambda: SETUP_CHECKS, autostart_api=NO_AUTOSTART, rekordbox_check=lambda: False)
            self.assertTrue(app.scroll_switch.instate(["!disabled"]))
            app.cycle_var.set(False)
            app.cycle_ticked()
            self.assertTrue(app.scroll_switch.instate(["disabled"]))
            self.assertTrue(app.scroll_var.get())                   # the choice itself stays
            app.slot_boxes[4].set("Beat Loop 2")                    # its key shows the second 8 pads by itself
            app.pads_changed()
            self.assertTrue(app.scroll_switch.instate(["!disabled"]))


if __name__ == "__main__":
    unittest.main()
