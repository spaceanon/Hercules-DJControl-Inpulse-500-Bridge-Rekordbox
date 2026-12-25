"""Both languages: every text exists twice, placeholders agree, nothing is cut off, the switch works at once."""
import gc
import os
import re
import string
import tempfile
import tkinter as tk
import unittest
import unittest.mock
from pathlib import Path

from rekordjog500 import settings as settings_file
from rekordjog500.texte import ENGLISH_ONLY, choose, de, en, language, set_language, system_language, t

ROOT = Path(__file__).resolve().parent.parent


def fields(text):
    return sorted(name for _, name, _, _ in string.Formatter().parse(text) if name is not None)


_ENVIRONMENT = unittest.mock.patch.dict(os.environ)


def setUpModule():
    _ENVIRONMENT.start()               # the forced language of these tests must not reach other modules


def tearDownModule():
    _ENVIRONMENT.stop()


class TextsTest(unittest.TestCase):
    def tearDown(self):
        set_language("de")

    def test_both_languages_have_the_same_keys_and_placeholders(self):
        self.assertEqual(set(de.TEXTS), set(en.TEXTS))
        for key in de.TEXTS:
            self.assertEqual(fields(de.TEXTS[key]), fields(en.TEXTS[key]), key)
            self.assertTrue(de.TEXTS[key].strip() and en.TEXTS[key].strip(), key)

    def test_english_is_really_english_for_the_sentences(self):
        same = [key for key, text in en.TEXTS.items()
                if text == de.TEXTS[key] and len(text) > 20 and " " in text and key not in ("map.rule", "tray.tip")
                and not key.startswith(ENGLISH_ONLY)]
        self.assertEqual(same, [])                      # only short names may be identical (Start, Status, Pads)
        for key, text in en.TEXTS.items():
            self.assertNotRegex(text, r"[äöüß]", key)   # no German letters in the English file

    def test_every_key_used_in_the_code_exists(self):
        used = set()
        for path in (ROOT / "rekordjog500").glob("*.py"):
            used |= set(re.findall(r'\bt\(\s*"([a-z_]+\.[a-z_.0-9]+)"', path.read_text(encoding="utf-8")))
        self.assertTrue(used)
        self.assertEqual(sorted(used - set(de.TEXTS)), [])

    def test_choice_of_language(self):
        self.assertEqual(choose("en"), "en")
        self.assertEqual(choose("de"), "de")
        os.environ["REKORDJOG_LANG"] = "en"
        try:
            self.assertEqual(choose(None), "en")
            self.assertEqual(choose("fr"), "en")
            self.assertEqual(system_language(), "en")
            os.environ["REKORDJOG_LANG"] = "de"
            self.assertEqual(choose(None), "de")
        finally:
            del os.environ["REKORDJOG_LANG"]

    def test_without_a_saved_language_it_is_english_whatever_windows_speaks(self):
        import ctypes
        from unittest import mock

        saved_env = os.environ.pop("REKORDJOG_LANG", None)
        self.addCleanup(lambda: saved_env is None or os.environ.__setitem__("REKORDJOG_LANG", saved_env))
        german_windows = mock.Mock()
        german_windows.kernel32.GetUserDefaultUILanguage.return_value = 0x0407     # German (Germany)
        with mock.patch.object(ctypes, "windll", german_windows, create=True):
            self.assertEqual(system_language(), "en")
            self.assertEqual(choose(None), "en")
            self.assertEqual(choose("fr"), "en")
            self.assertEqual(choose("de"), "de")                                   # a saved choice stays
            self.assertEqual(choose("en"), "en")
        german_windows.kernel32.GetUserDefaultUILanguage.assert_not_called()

    def test_t_falls_back_to_english_then_to_the_key(self):
        set_language("en")
        self.assertEqual(t("win.start"), "Start")
        self.assertEqual(t("win.stop"), "Stop")
        self.assertEqual(t("no.such.key"), "no.such.key")
        self.assertEqual(t("win.bridge.running"), "Running")
        self.assertEqual(t("br.sync.answered", answered=3, resent=4)[:20], "Control positions ta")
        set_language("de")
        with unittest.mock.patch.dict(de.TEXTS):
            del de.TEXTS["win.bridge.running"]
            self.assertEqual(t("win.bridge.running"), "Running")        # a missing German text: English
        set_language("en")
        self.assertEqual(set_language("xx"), "en")        # unknown code ignored
        self.assertEqual(language(), "en")

    def test_the_language_is_saved_and_old_files_stay_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            self.assertIsNone(settings_file.load(path)[0].language)
            settings_file.save(settings_file.Settings(language="en"), path)
            self.assertEqual(settings_file.load(path)[0].language, "en")
            path.write_text('{"version": 1, "pad_slots": ["hot_cue","pad_fx_1","slicer","sampler",'
                            '"pad_fx_2","slicer_loop","beat_jump","sampler"]}', encoding="utf-8")
            settings, notice = settings_file.load(path)
            self.assertIsNone(settings.language)
            self.assertIsNone(notice)
            path.write_text('{"version": 1, "language": "fr"}', encoding="utf-8")
            settings, notice = settings_file.load(path)
            self.assertIsNone(settings.language)
            self.assertIn("Language", notice)

    def test_notices_follow_the_language(self):
        from rekordjog500.mapping_check import startup_notice
        from rekordjog500.supported_builds import UnsupportedBuild

        german = UnsupportedBuild("7.3.0.0").notice
        set_language("en")
        english = UnsupportedBuild("7.3.0.0").notice
        self.assertIn("works without a few extras", german)
        self.assertIn("works without a few extras", english)
        with tempfile.TemporaryDirectory() as folder:
            lines = startup_notice(folder)
            self.assertTrue(any("has not been saved in Rekordbox yet" in line for line in lines))
            self.assertTrue(any("Choose this file" in line for line in lines))
            self.assertFalse([line for line in lines if re.search(r"[äöü]|Bruecke|oeffnen", line)])


class WindowLanguageTest(unittest.TestCase):
    def setUp(self):
        gc.collect()         # windows of earlier tests go here, never in a background thread
        from rekordjog500 import fenster
        from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root

        os.environ["REKORDJOG_LANG"] = "de"
        set_language("de")
        self.addCleanup(set_language, "de")
        self.fenster = fenster
        self.root = make_root()
        self.addCleanup(self.destroy_root)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "RekordJog" / "settings.json"
        self.informed = []
        self.app = fenster.App(self.root, bridge_factory=FakeBridge, settings_path=self.path,
                               start_status_thread=False, setup_check=lambda: SETUP_CHECKS, ask=lambda *_: True,
                               inform=lambda title, text: self.informed.append((title, text)),
                               rekordbox_check=lambda: False, opener=lambda path: None)

    def destroy_root(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def shown(self):
        texts = [widget.cget(option) for widget, option, _key in self.app.texts_of]
        texts += [self.app.tabs.tab(tab, "text") for tab in self.app.tabs.tabs()]
        texts += [label.cget("text") for label in self.app.texts]
        return texts

    def test_switching_changes_every_text_at_once_and_is_saved(self):
        self.assertEqual(self.app.run_button.cget("text"), "Start")
        self.assertEqual(self.app.guide_button.cget("text"), "Anleitung")
        before = self.app.current_pads()
        self.app.language_box.set("English")
        self.app.language_chosen()
        self.assertEqual(self.app.guide_button.cget("text"), "Guide")
        self.assertEqual([self.app.tabs.tab(tab, "text") for tab in self.app.tabs.tabs()][:3],
                         ["Pads", "Jog wheel", "Setup"])
        self.assertEqual(self.app.current_pads(), before)                 # the chosen groups stay
        self.assertIn("Active Censor", [box.cget("values") for box in self.app.slot_boxes][0])
        self.assertEqual(self.app.texts[1].cget("text"), "Stopped")
        self.assertEqual(settings_file.load(self.path)[0].language, "en")
        self.assertFalse([text for text in self.shown() if re.search(r"[äöüß]", text)], self.shown())
        self.app.language_box.set("Deutsch")
        self.app.language_chosen()
        self.assertEqual(self.app.guide_button.cget("text"), "Anleitung")
        self.assertEqual(settings_file.load(self.path)[0].language, "de")

    def test_first_start_follows_windows_and_the_saved_choice_wins(self):
        from rekordjog500.texte import language

        os.environ["REKORDJOG_LANG"] = "en"
        self.addCleanup(os.environ.__setitem__, "REKORDJOG_LANG", "de")
        self.root.destroy()                                   # one Tk at a time
        from tests.test_window import NO_AUTOSTART, make_root

        root = make_root()
        app = self.fenster.App(root, bridge_factory=self.app.bridge_factory, settings_path=self.path,
                               start_status_thread=False, rekordbox_check=lambda: False,
                               setup_check=lambda: [], autostart_api=NO_AUTOSTART)
        self.assertEqual(language(), "en")
        self.assertEqual(app.guide_button.cget("text"), "Guide")
        root.destroy()
        settings_file.save(settings_file.Settings(language="de"), self.path)
        root = make_root()
        self.root = root                                      # cleanup destroys this one
        app = self.fenster.App(root, bridge_factory=self.app.bridge_factory, settings_path=self.path,
                               start_status_thread=False, rekordbox_check=lambda: False,
                               setup_check=lambda: [], autostart_api=NO_AUTOSTART)
        self.assertEqual(language(), "de")
        self.assertEqual(app.guide_button.cget("text"), "Anleitung")

    def test_dialog_and_log_texts_exist_in_both_languages(self):
        self.app.rekordbox_check = lambda: True
        for code, word in (("de", "Rekordbox läuft bereits"), ("en", "Rekordbox is already running")):
            set_language(code)
            self.informed.clear()
            self.app.start()
            self.assertIn(word, self.informed[0][1])


if __name__ == "__main__":
    unittest.main()
