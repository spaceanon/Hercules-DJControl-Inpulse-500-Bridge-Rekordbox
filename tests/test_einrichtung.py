"""The Setup tab: the checklist, the first start, the ticks, the folder button, the language of the guide."""
import gc
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rekordjog500 import einrichtung, settings as settings_file
from rekordjog500.supported_builds import UnsupportedBuild
from rekordjog500.texte import set_language, t
from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root


class ChecksTest(unittest.TestCase):
    def test_everything_fine(self):
        checks = einrichtung.check_all(hercules=True, hercules_driver=True, driver=True, installs=[("7.2.14", Path("rb.exe"))],
                                       identify=lambda path: type("B", (), {"version": "7.2.14.0", "sha256": None})(), mapping=True)
        self.assertEqual([(c.key, c.state) for c in checks],
                         [("hercules_driver", "ok"), ("driver", "ok"), ("hercules", "ok"), ("rekordbox", "ok"), ("mapping", "ok")])
        self.assertEqual(checks[3].text_values(), {"version": "7.2.14"})

    def test_each_missing_item_says_what_to_do(self):
        def refuse(path):
            raise UnsupportedBuild("7.3.0.0")

        checks = einrichtung.check_all(hercules=False, hercules_driver=False, driver=False, installs=[("7.3.0", Path("rb.exe"))],
                                       identify=refuse, mapping=False)
        self.assertEqual([(c.key, c.state) for c in checks],
                         [("hercules_driver", "missing"), ("driver", "missing"), ("hercules", "missing"), ("rekordbox", "warn"), ("mapping", "missing")])
        self.assertEqual(checks[3].text_values(), {"version": "7.3.0"})
        set_language("en")
        try:
            self.assertEqual(t(checks[1].text_key), "missing or not working")
            self.assertIn("works without a few extras", t(checks[3].text_key, **checks[3].text_values()))
        finally:
            set_language("de")
        self.assertEqual(t(checks[1].text_key), "fehlt oder funktioniert nicht")

    def test_no_rekordbox_and_unknown_mapping(self):
        checks = einrichtung.check_all(hercules=True, hercules_driver=True, driver=True, installs=[], mapping=None)
        self.assertEqual([c.state for c in checks], ["ok", "ok", "ok", "missing", "unknown"])
        self.assertEqual(checks[3].text_key, "setup.rekordbox.missing")

    def test_the_real_checks_only_look_and_never_raise(self):
        checks = einrichtung.check_all()
        self.assertEqual([c.key for c in checks], list(einrichtung.CHECK_KEYS))
        for check in checks:
            self.assertIn(check.state, ("ok", "missing", "unknown", "warn"))

    def test_settings_keep_the_seen_flag_and_old_files_with_ticks_stay_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.json"
            settings_file.save(settings_file.Settings(setup_seen=True), path)
            self.assertTrue(settings_file.load(path)[0].setup_seen)
            path.write_text('{"version": 1, "setup_checked": ["audio", "nonsense", 3], "setup_seen": "yes"}', encoding="utf-8")
            loaded, notice = settings_file.load(path)
            self.assertFalse(loaded.setup_seen)
            self.assertIsNone(notice)                      # the removed ticks are simply ignored


class SetupTabTest(unittest.TestCase):
    def setUp(self):
        gc.collect()         # windows of earlier tests go here, never in a background thread
        from rekordjog500 import fenster

        environment = mock.patch.dict(os.environ, REKORDJOG_LANG="de")
        environment.start()
        self.addCleanup(environment.stop)
        set_language("de")
        self.addCleanup(set_language, "de")
        self.fenster = fenster
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "RekordJog" / "settings.json"
        self.opened, self.informed = [], []
        self.root = None

    def start(self, checks=None):
        if self.root is not None:
            self.root.destroy()
        self.root = make_root()
        self.addCleanup(self.destroy)
        self.app = self.fenster.App(self.root, bridge_factory=FakeBridge, settings_path=self.path,
                                    start_status_thread=False, rekordbox_check=lambda: False, opener=self.opened.append,
                                    inform=lambda title, text: self.informed.append((title, text)),
                                    setup_check=lambda: SETUP_CHECKS if checks is None else checks,
                                    autostart_api=NO_AUTOSTART,
                                    driver_hint=lambda done: done(False))
        return self.app

    def destroy(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def test_first_start_has_the_setup_tab_in_front_later_starts_do_not(self):
        app = self.start()
        self.assertEqual(app.tabs.select(), str(app.setup_tab))
        self.assertTrue(settings_file.load(self.path)[0].setup_seen)
        app = self.start()
        self.assertNotEqual(app.tabs.select(), str(app.setup_tab))

    def test_the_list_shows_state_and_text_and_follows_the_language(self):
        checks = [einrichtung.Check("hercules", "missing", "setup.hercules.missing"),
                  einrichtung.Check("driver", "ok", "setup.driver.ok"),
                  einrichtung.Check("rekordbox", "warn", "setup.rekordbox.unsupported", (("version", "7.3.0"),)),
                  einrichtung.Check("mapping", "unknown", "setup.mapping.unknown")]
        app = self.start(checks)
        self.assertIn("Kabel", app.setup_labels["hercules"].cget("text"))
        self.assertIn("7.3.0", app.setup_labels["rekordbox"].cget("text"))
        self.assertEqual(app.setup_marks["rekordbox"].cget("fg"), self.fenster.ORANGE)
        self.assertEqual(app.setup_buttons["rekordbox"].winfo_manager(), "grid")
        self.assertEqual(app.setup_marks["driver"].cget("fg"), self.fenster.GREEN)
        self.assertEqual(app.setup_marks["mapping"].cget("text"), "?")
        app.language_box.set("English")
        app.language_chosen()
        self.assertIn("check cable and power", app.setup_labels["hercules"].cget("text"))

    def test_no_boxes_and_no_checklist(self):
        app = self.start()
        for name in ("setup_boxes", "checklist_var", "setup_frames"):
            self.assertFalse(hasattr(app, name), name)

    def test_the_guide_names_the_midi_button_top_right(self):
        app = self.start()
        steps = [str(w.cget("text")) for w in app.mapping_guide.winfo_children()
                 if w.winfo_class() == "Label" and "Import" in str(w.cget("text"))][0]
        self.assertIn("oben rechts „MIDI“", steps)
        self.assertNotIn("Einstellungen, MIDI", steps)

    def test_the_orange_mapping_note_goes_when_the_check_turns_ok(self):
        results = [einrichtung.Check("mapping", "missing", "setup.mapping.missing")]
        app = self.start(results)
        app.take_line("@@BEREIT")
        app.take_line("@@PROFIL")
        self.assertIn("neue Mapping", app.notice.cget("text"))
        results[:] = [einrichtung.Check("mapping", "ok", "setup.mapping.ok")]
        app.setup_checked_at = -100.                          # the next look comes by itself, no restart of the bridge
        app.poll()
        self.assertNotIn("neue Mapping", app.notice.cget("text"))
        self.assertEqual(app.state, "running")

    def test_folder_button_opens_the_mapping_folder_and_changes_nothing(self):
        app = self.start()
        app.open_mapping_folder()
        self.assertEqual(Path(self.opened[-1]).name, "mappings")
        self.assertTrue((Path(self.opened[-1]) / "Inpulse 500 Bridge Rekordbox.midi.csv").is_file())

    def test_the_guide_button_opens_the_guide_of_the_language(self):
        app = self.start()
        app.open_guide()
        self.assertEqual(Path(self.opened[-1]).name, "ANLEITUNG.html")
        app.language_box.set("English")
        app.language_chosen()
        app.open_guide()
        self.assertEqual(Path(self.opened[-1]).name, "GUIDE.html")


class OpenRekordboxTest(unittest.TestCase):
    setUp = SetupTabTest.setUp
    destroy = SetupTabTest.destroy

    INSTALLS = [("7.2.14", Path("C:/Programme/rekordbox 7.2.14/rekordbox.exe")),
                ("7.10.1", Path("C:/Programme/rekordbox 7.10.1/rekordbox.exe")),
                ("6.8.5", Path("C:/Programme/rekordbox 6.8.5/rekordbox.exe"))]

    def start(self, checks=None, installs=None, running=False):
        if self.root is not None:
            self.root.destroy()
        self.root = make_root()
        self.addCleanup(self.destroy)
        self.launched, self.hints, self.hold = [], [], False
        self.running = running
        self.app = self.fenster.App(self.root, bridge_factory=FakeBridge, settings_path=self.path,
                                    start_status_thread=False, rekordbox_check=lambda: self.running,
                                    opener=self.opened.append, launcher=self.launched.append,
                                    inform=lambda title, text: self.informed.append((title, text)),
                                    installs=self.INSTALLS if installs is None else installs,
                                    setup_check=lambda: SETUP_CHECKS, autostart_api=NO_AUTOSTART,
                                    driver_hint=self.hint)
        return self.app

    def hint(self, done):
        self.hints.append(done)
        if not self.hold:
            done(False)

    def test_the_note_about_the_driver_window_comes_before_rekordbox_until_it_is_switched_off(self):
        app = self.start()
        app.open_var.set(True)
        self.hold = True
        self.ready(app)
        app.take_line("@@BEREIT")
        self.assertEqual((len(self.hints), self.launched), (1, []))             # one note, Rekordbox waits for it
        self.hints[0](False)
        self.assertEqual(len(self.launched), 1)
        app.begin_stop()
        self.ready(app)
        self.assertEqual(len(self.hints), 2)                                    # not ticked: comes again
        self.assertNotIn("driver_hint_off", self.path.read_text(encoding="utf-8"))
        self.hints[1](True)
        self.assertEqual(len(self.launched), 2)
        self.assertTrue(settings_file.load(self.path)[0].driver_hint_off)
        app.begin_stop()
        self.ready(app)
        self.assertEqual((len(self.hints), len(self.launched)), (2, 3))         # never again, Rekordbox opens at once

    def test_a_bridge_stopped_under_the_note_opens_nothing(self):
        app = self.start()
        app.open_var.set(True)
        self.hold = True
        self.ready(app)
        app.begin_stop()
        self.hints[0](True)
        self.assertEqual(self.launched, [])
        self.assertTrue(settings_file.load(self.path)[0].driver_hint_off)

    def ready(self, app):
        app.start()
        app.take_line("@@BEREIT")

    def test_default_is_off_and_nothing_is_opened(self):
        app = self.start()
        self.assertFalse(app.open_var.get())
        self.ready(app)
        self.assertEqual(self.launched, [])

    def test_ticked_opens_the_newest_version_once_the_bridge_is_ready(self):
        app = self.start()
        app.open_var.set(True)
        app.open_rekordbox_ticked()
        self.assertTrue(settings_file.load(self.path)[0].open_rekordbox)
        app.start()
        self.assertEqual(self.launched, [])                     # not before the bridge says ready
        app.take_line("@@BEREIT")
        self.assertEqual(len(self.launched), 1)
        self.assertIn("7.10.1", self.launched[0])                # 7.10 is newer than 7.2
        log = app.log.get("1.0", "end")
        self.assertIn("Several Rekordbox versions", log)
        self.assertIn("Opening Rekordbox 7.10.1", log)
        app.take_line("@@BEREIT")
        self.assertEqual(len(self.launched), 1)                  # only once per start
        app.begin_stop()
        self.assertEqual(len(self.launched), 1)                  # stopping touches nothing
        app = self.start()
        self.assertTrue(app.open_var.get())                      # saved

    def fake_exe(self, folder="rekordbox 7.9.9", name="rekordbox.exe"):
        base = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(base, ignore_errors=True))
        exe = base / folder / name
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        return exe

    def genuine(self):
        """The test files carry no product name: they count as Rekordbox here."""
        patcher = mock.patch.object(einrichtung, "product_name", lambda path: "rekordbox")
        patcher.start()
        self.addCleanup(patcher.stop)

    def saved(self):
        return settings_file.load(self.path)[0]

    def test_automatic_is_the_default_and_names_the_version(self):
        app = self.start()
        self.assertEqual(app.version_box.get(), "Automatisch (7.10.1)")
        self.assertEqual(list(app.version_box.cget("values"))[1:], ["7.10.1", "7.2.14", "6.8.5"])
        self.assertTrue(app.remove_button.instate(["disabled"]))
        self.assertEqual(self.saved().rekordbox_path, "")
        app = self.start(installs=self.INSTALLS[:1])            # one version: works without choosing anything
        app.open_rekordbox()
        self.assertIn("7.2.14", self.launched[0])
        self.assertNotIn("Several", app.log.get("1.0", "end"))

    def test_a_version_of_the_list_is_opened_exactly_and_stays_chosen(self):
        app = self.start()
        app.version_box.current(2)
        app.version_chosen()
        app.open_rekordbox()
        self.assertEqual([Path(path) for path in self.launched], [self.INSTALLS[0][1]])      # 7.2.14, not the newest
        self.assertTrue(app.remove_button.instate(["disabled"]))                             # found by the search: stays
        app = self.start()
        self.assertEqual(app.version_box.get(), "7.2.14")
        app.version_box.current(0)
        app.version_chosen()
        app.open_rekordbox()
        self.assertIn("7.10.1", self.launched[0])

    def test_an_own_file_comes_into_the_list_and_only_the_entry_is_removed(self):
        self.genuine()
        app, exe = self.start(), self.fake_exe()
        app.chooser = lambda initial: str(exe)
        app.path_browse()
        self.assertEqual((self.saved().rekordbox_path, self.saved().rekordbox_own), (str(exe), (str(exe),)))
        self.assertEqual(app.version_box.get(), "7.9.9")
        app.open_rekordbox()
        self.assertEqual(self.launched, [str(exe)])
        app.path_browse()                                                  # the same once more: no second entry
        self.assertEqual(len(app.version_box.cget("values")), 5)
        app.chooser = lambda initial: ""                                   # cancelled: nothing changes
        app.path_browse()
        app = self.start()
        self.assertEqual(app.version_box.get(), "7.9.9")
        app.version_box.current(0)                                         # automatic: the entry stays in the list
        app.version_chosen()
        self.assertIn("7.9.9", app.version_box.cget("values"))
        self.assertEqual(app.version_box.get(), "Automatisch (7.10.1)")    # an own file never takes over by itself
        app.version_box.current(list(app.version_box.cget("values")).index("7.9.9"))
        app.version_chosen()
        app.remove_button.invoke()
        self.assertEqual((self.saved().rekordbox_path, self.saved().rekordbox_own), ("", ()))
        self.assertNotIn("7.9.9", app.version_box.cget("values"))
        self.assertTrue(exe.is_file())

    def test_typed_paths_with_quotes_and_folders(self):
        self.genuine()
        exe = self.fake_exe()
        for text in (str(exe), f'"{exe}"', f"  '{exe}' ", str(exe.parent), f'"{exe.parent}\\"', str(exe.parent.parent),
                     str(exe).replace("\\", "/"), f"\u201c{exe}\u201d"):
            path, problem = einrichtung.check_choice(text)
            self.assertIsNone(problem, text)
            self.assertTrue(einrichtung.same_path(path, exe), text)
        app = self.start()
        app.path_var.set(f'"{exe.parent}"')
        app.path_applied()
        self.assertTrue(einrichtung.same_path(self.saved().rekordbox_path, exe))
        self.assertEqual(app.path_var.get(), "")

    def test_a_wrong_file_is_refused_in_plain_words_and_the_choice_stays(self):
        exe, other = self.fake_exe(), self.fake_exe(name="player.exe")
        two = self.fake_exe("rekordbox 7.1.1").parent.parent
        (two / "rekordbox 7.1.2").mkdir()
        (two / "rekordbox 7.1.2" / "rekordbox.exe").write_bytes(b"MZ")
        app = self.start()
        app.version_box.current(2)
        app.version_chosen()
        before = self.saved()
        for text, hint in (("C:/gibt/es/nicht/rekordbox.exe", "gibt es nicht"), ("rekordbox.exe", "gibt es nicht"),
                           ("a\0b", "gibt es nicht"), ("", "kein Pfad"), (str(other), "nicht die Datei rekordbox.exe"),
                           (str(other.parent), "keine rekordbox.exe"), (str(two), "mehrere Rekordbox-Versionen"),
                           (str(exe), "nicht das Programm Rekordbox")):
            app.path_var.set(text)
            app.path_applied()
            self.assertIn(hint, app.path_note.cget("text"), text)
            self.assertIn("bisherige Auswahl bleibt", app.path_note.cget("text"))
            self.assertEqual(self.saved(), before)
            self.assertEqual(app.version_box.get(), "7.2.14")
        app.language_box.set("English")
        app.language_chosen()
        self.assertIn("not the Rekordbox program", app.path_note.cget("text"))
        self.assertEqual(app.version_box.cget("values")[0], "Automatic (7.10.1)")

    def test_7_2_14_is_green_with_a_short_note(self):
        from types import SimpleNamespace
        target = einrichtung.Install("7.2.14", Path("rekordbox.exe"))
        build = SimpleNamespace(version="7.2.14.0", sha256=None)
        check = einrichtung.rekordbox_check(target, lambda path: build)
        self.assertEqual((check.state, check.text_key), (einrichtung.OK, "setup.rekordbox.by_version"))
        self.genuine()
        app = self.start()
        app.setup_results = [check]
        app.render_choice()
        self.assertIn("für 7.3.0 optimiert", app.path_note.cget("text"))
        self.assertIn("sollte aber auch alles gehen", app.path_note.cget("text"))

    def test_an_unsupported_version_can_be_chosen_and_says_what_is_missing(self):
        self.genuine()
        app, exe = self.start(), self.fake_exe()
        app.setup_check = lambda: einrichtung.check_all(
            hercules=True, hercules_driver=True, driver=True, mapping=True, installs=self.INSTALLS,
            path_text=app.saved.rekordbox_path, own=app.saved.rekordbox_own)
        app.use_path(str(exe))
        self.assertEqual(self.saved().rekordbox_path, str(exe))
        self.assertEqual(app.setup_labels["rekordbox"].cget("text"), "7.9.9 gefunden, läuft ohne ein paar Extras")
        for word in ("Browser-Ring", "Beatmatch Guide", "Trackende-Warnung", "Hot-Cue-Farben", "normal benutzen"):
            self.assertIn(word, app.path_note.cget("text"))

    def test_a_chosen_file_that_is_gone_gives_a_note_and_the_automatic_search(self):
        self.genuine()
        app, exe = self.start(), self.fake_exe()
        app.use_path(str(exe))
        exe.unlink()
        app.open_rekordbox()
        self.assertIn("7.10.1", self.launched[0])
        self.assertIn("searching automatically", app.log.get("1.0", "end"))
        for label in (app.path_note, app.notice):
            self.assertIn("nicht mehr da. Solange wird 7.10.1 benutzt", label.cget("text"))
        self.assertEqual(app.version_box.get(), "7.9.9 (Datei fehlt)")
        app = self.start(installs=[])
        app.open_rekordbox()
        self.assertEqual(self.launched, [])
        self.assertIn("keine andere gefunden", app.path_note.cget("text"))
        exe.write_bytes(b"MZ")                                              # back again: used again, nothing to do
        app.open_rekordbox()
        self.assertEqual(self.launched, [str(exe)])
        self.assertNotIn("nicht mehr da", app.notice.cget("text"))

    def test_settings_of_older_versions_keep_working(self):
        exe = self.fake_exe()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for extra, expected in (({}, ""), ({"rekordbox_path": str(exe)}, str(exe)),
                                ({"rekordbox_path": 5, "rekordbox_own": "x"}, ""),
                                ({"rekordbox_own": [3, "", str(exe), str(exe)]}, "")):
            self.path.write_text(json.dumps({"version": 1, "search_percent": 60, **extra}), encoding="utf-8")
            loaded, notice = settings_file.load(self.path)
            self.assertEqual((loaded.rekordbox_path, loaded.search_percent, notice), (expected, 60, None))
        self.assertEqual(loaded.rekordbox_own, (str(exe),))
        self.path.write_text(json.dumps({"version": 1, "rekordbox_path": str(exe)}), encoding="utf-8")
        app = self.start()
        self.assertEqual(app.version_box.get(), "7.9.9")                    # shown and removable like an own entry
        app.remove_button.invoke()
        self.assertEqual(self.saved().rekordbox_path, "")
        self.assertNotIn("rekordbox_own", settings_file.Settings().to_json())
        self.path.write_text(json.dumps({"version": 1, "rekordbox_path": "C:/Windows/notepad.exe"}), encoding="utf-8")
        app = self.start()
        app.open_rekordbox()
        self.assertIn("7.10.1", self.launched[0])                           # nothing but a rekordbox.exe is ever started

    def test_the_same_version_twice_shows_its_folder(self):
        app = self.start(installs=[("7.2.14", Path("C:/a/rekordbox.exe")), ("7.2.14", Path("D:/b/rekordbox.exe"))])
        names = app.version_box.cget("values")[1:]
        self.assertEqual(len(set(names)), 2)
        self.assertTrue(all(name.startswith("7.2.14 \u2013 ") for name in names), names)

    def test_a_choice_during_a_running_check_is_checked_afterwards(self):
        app = self.start()
        app.setup_check, app.setup_busy, looked = None, True, []
        app.setup_worker = lambda path_text, own, driver: looked.append(path_text)
        app.version_box.current(2)
        app.version_chosen()
        self.assertEqual(looked, [])
        app.setup_done(([einrichtung.Check("rekordbox", "ok", "setup.rekordbox.ok", (("version", "7.10.1"),))], self.INSTALLS))
        for thread in __import__("threading").enumerate():
            if thread.name == "setup":
                thread.join()
        self.assertEqual([Path(path) for path in looked], [self.INSTALLS[0][1]])
        self.assertNotIn("7.10.1", app.setup_labels["rekordbox"].cget("text"))      # the old answer is not shown

    def test_the_log_never_shows_the_user_name_in_a_path(self):
        self.genuine()
        inside = Path.home() / "Desktop" / "7.3" / "rekordbox 7.3.0" / "rekordbox.exe"
        app = self.start(installs=[("7.3.0", inside)])
        app.open_rekordbox()
        app.take_line(f"3. Choose this file: {inside}")
        app.on_exception(OSError, OSError(2, "gone", str(inside)), None)
        log = app.log.get("1.0", "end")
        self.assertEqual(self.launched, [str(inside)])
        self.assertIn(r"<user folder>\Desktop\7.3\rekordbox 7.3.0\rekordbox.exe", log)
        self.assertNotIn(str(Path.home()).lower(), log.lower().replace("\\\\", "\\"))

    def test_not_when_rekordbox_runs_not_when_the_bridge_fails_and_clear_message_when_missing(self):
        app = self.start()
        app.open_var.set(True)
        app.open_rekordbox()
        self.assertEqual(len(self.launched), 1)
        self.launched.clear()
        self.running = True
        app.open_rekordbox()
        self.assertEqual(self.launched, [])
        self.assertIn("already running", app.log.get("1.0", "end"))
        self.running = False
        app.state = "stopped"
        app.start()                                              # bridge starts but ends before it is ready
        FakeBridge.instances[-1].request_stop()
        app.poll()
        self.assertEqual(self.launched, [])
        app.bridge_ended(1)
        app.take_line("@@BEREIT")
        self.assertEqual(self.launched, [])
        app = self.start(installs=[])
        app.open_rekordbox()
        self.assertEqual(self.launched, [])
        self.assertIn("was not found", app.log.get("1.0", "end"))
        set_language("en")
        app.open_rekordbox()
        self.assertIn("was not found", app.log.get("1.0", "end"))


if __name__ == "__main__":
    unittest.main()
