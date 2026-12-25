"""Profiles: the fixed ones, own copies, moving over old settings, files to pass on, switching while the bridge runs."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from rekordjog500 import profiles
from rekordjog500 import settings as settings_file
from rekordjog500.live_settings import LiveSettings
from rekordjog500.pad_groups import DEFAULT_SLOTS, FLX4_SLOTS, assignment_for
from rekordjog500.pad_mapping import PadCommands, PadLayout
from rekordjog500.profiles import FIXED, Profile, ProfileError
from rekordjog500.settings import Settings
from rekordjog500.texte import set_language

STANDARD = Settings(profile="Standard")
OLD_FILE = {"version": 1, "pad_slots": list(FLX4_SLOTS), "search_percent": 100, "bend_percent": 155,
            "rekordbox_path": "C:\\x\\rekordbox.exe", "language": "de", "open_rekordbox": True, "scroll_hot_cue": False,
            "scroll_beat_loop": False}


class ProfileTest(unittest.TestCase):
    def refused(self, key, call, *args, **options):
        with self.assertRaises(ProfileError) as caught:
            call(*args, **options)
        self.assertEqual(caught.exception.key, key)

    def test_the_two_fixed_ones(self):
        self.assertEqual([(p.name, p.pad_slots) for p in FIXED], [("Standard", DEFAULT_SLOTS), ("DDJ-FLX4", FLX4_SLOTS)])
        self.assertEqual({(p.search_percent, p.bend_percent, p.page_cycle, p.scroll_display) for p in FIXED},
                         {(100, 100, True, True)})
        self.assertEqual(FIXED[0].values(), profiles.values(Settings()))
        for step in (profiles.delete, lambda s: profiles.rename(s, "x")):
            self.refused("profile.bad.fixed", step, STANDARD)

    def test_changing_a_fixed_one_makes_a_copy_and_an_own_one_is_changed_itself(self):
        first = profiles.change(STANDARD, "Standard copy", bend_percent=150)
        self.assertEqual((first.profile, first.bend_percent, len(first.profiles)), ("Standard copy", 150, 1))
        second = profiles.change(first, "never used", page_cycle=False)
        self.assertEqual((second.profile, len(second.profiles)), ("Standard copy", 1))
        self.assertEqual(second.profiles[0].values(), profiles.values(second))
        self.assertEqual(profiles.switch(second, "Standard").bend_percent, 100)              # still what it was
        again = profiles.change(profiles.switch(second, "Standard"), "Standard copy", search_percent=50)
        self.assertEqual([p.name for p in again.profiles], ["Standard copy", "Standard copy (2)"])
        self.assertIs(profiles.change(first, "x", bend_percent=150), first)                  # no change, no new state

    def test_switching_brings_exactly_the_profile_and_nothing_else(self):
        mine = replace(profiles.create(replace(STANDARD, bend_percent=30, page_cycle=False), "Mine"),
                       language="de", rekordbox_path="X:/rekordbox.exe", autostart=True)
        there = profiles.switch(mine, "DDJ-FLX4")
        self.assertEqual(profiles.values(there), FIXED[1].values())
        self.assertEqual((there.language, there.rekordbox_path, there.autostart), ("de", "X:/rekordbox.exe", True))
        self.assertEqual(profiles.switch(there, "mine"), mine)

    def test_names(self):
        mine = profiles.create(STANDARD, "  My   set ")
        self.assertEqual(mine.profile, "My set")
        self.assertEqual(profiles.rename(mine, "MY SET").profile, "MY SET")                  # only other letters: allowed
        for text, key in (("", "empty"), ("  ", "empty"), ("x" * 41, "long"), ("a/b", "characters"), ("a\u202eb", "characters"),
                          ("...", "characters"), ("a\x00b", "characters"), ("standard", "taken"), ("ddj-flx4", "taken")):
            self.refused(f"profile.bad.{key}", profiles.create, mine, text)
            self.refused(f"profile.bad.{key}", profiles.rename, mine, text)
        self.refused("profile.bad.taken", profiles.create, mine, "my set")
        long = profiles.create(STANDARD, "y" * 40)
        self.assertEqual(len(profiles.free_name(long, "y" * 40)), 40)

    def test_delete_goes_back_to_standard(self):
        mine = profiles.create(replace(STANDARD, bend_percent=30), "Mine")
        gone = profiles.delete(mine)
        self.assertEqual((gone.profile, gone.profiles, gone.bend_percent), ("Standard", (), 100))

    def test_values_changed_from_outside_count(self):
        """By hand or by an older version: what the bridge plays is what the profile shows."""
        mine = profiles.create(replace(STANDARD, bend_percent=30), "Mine")
        self.assertEqual(profiles.reconcile(replace(mine, bend_percent=70), "x").profiles[0].bend_percent, 70)
        self.assertEqual(profiles.reconcile(mine, "x"), mine)
        other = profiles.reconcile(replace(STANDARD, bend_percent=70), "My profile")
        self.assertEqual((other.profile, other.profiles[0].bend_percent), ("My profile", 70))
        self.assertEqual(profiles.reconcile(Settings(), "x").profile, "Standard")
        self.assertEqual(profiles.reconcile(Settings(FLX4_SLOTS), "x").profile, "DDJ-FLX4")
        self.assertEqual(profiles.reconcile(replace(mine, profile="gone"), "x").profile, "Mine")

    def test_round_trip_and_a_damaged_entry_costs_only_itself(self):
        mine = profiles.create(profiles.create(replace(STANDARD, bend_percent=30), "Übung"), "Zwei")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings_file.save(mine, path)
            self.assertEqual(settings_file.load(path), (mine, None))
            data = json.loads(path.read_text(encoding="utf-8"))
            data["profiles"][0]["bend_percent"] = 9999
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded, notice = settings_file.load(path)
            self.assertEqual([p.name for p in loaded.profiles], ["Zwei"])
            self.assertIn("A profile is damaged", notice)
            for broken in ("x", 5, {"a": 1}, None):
                path.write_text(json.dumps({"version": 1, "profile": 7, "profiles": broken}), encoding="utf-8")
                self.assertEqual(settings_file.load(path)[0], Settings())


class FileTest(unittest.TestCase):
    refused = ProfileTest.refused

    def good(self, **changes):
        return {**json.loads(profiles.export_text(STANDARD, user="maxi")), **changes}

    def test_export_holds_the_values_and_nothing_of_this_pc(self):
        mine = replace(profiles.create(replace(STANDARD, bend_percent=30), "Set of maxi"), language="de",
                       rekordbox_path=r"C:\Users\maxi\rekordbox.exe", rekordbox_own=(r"C:\Users\maxi\rekordbox.exe",))
        text = profiles.export_text(mine, user="Maxi")
        self.assertEqual(set(json.loads(text)), {"format", "version", "name", "pad_slots", "search_percent", "bend_percent",
                                                 "page_cycle", "scroll_display"})
        for word in ("maxi", "users", "rekordbox.exe", "\\"):
            self.assertNotIn(word, text.lower())
        self.assertLess(len(text), 600)
        self.assertEqual(profiles.public_name("Maxi", "maxi"), "Profile")
        self.assertEqual(profiles.public_name("Maximum", "maxi"), "Maximum")
        self.assertEqual(profiles.import_bytes(text.encode()), Profile("Set of", bend_percent=30))

    def test_import_is_strict(self):
        good = self.good()
        self.assertEqual(profiles.import_bytes(json.dumps(good).encode("utf-8-sig")), FIXED[0])
        damaged = [self.good(**change) for change in (
            {"pad_slots": ["hot_cue"]}, {"pad_slots": ["hot_cue"] * 9}, {"pad_slots": ["nope"] * 8}, {"pad_slots": [1] * 8},
            {"pad_slots": "hot_cue"}, {"pad_slots": ["velocity_sampler"] * 8}, {"search_percent": 24}, {"search_percent": 201},
            {"search_percent": 100.0}, {"search_percent": "100"}, {"bend_percent": True}, {"bend_percent": None},
            {"page_cycle": 1}, {"scroll_display": "yes"}, {"name": 5}, {"version": "1"}, {"version": True}, {"version": 0},
            {"language": "de"}, {"rekordbox_path": "x"})]
        damaged += [{key: value for key, value in good.items() if key != name} for name in good if name != "format"]
        for data in damaged:
            self.refused("profile.bad.damaged", profiles.import_bytes, json.dumps(data).encode())
        text = json.dumps(good)
        self.refused("profile.bad.damaged", profiles.import_bytes, (text[:-1] + ', "page_cycle": false}').encode())
        self.refused("profile.bad.newer", profiles.import_bytes, json.dumps(self.good(version=2, more=1)).encode())
        for name, key in (("", "empty"), ("x" * 41, "long"), ("..\\x", "characters")):
            self.refused(f"profile.bad.{key}", profiles.import_bytes, json.dumps(self.good(name=name)).encode())
        for raw in (b"", b"MZ\x90\xff", b"[]", b"5", b"{}", text[:40].encode(), b"[" * 60_000, b" " * 70_000,
                    json.dumps(self.good(format="x")).encode(), json.dumps(good).encode("utf-16")):
            self.refused("profile.bad.no_profile", profiles.import_bytes, raw)
        self.refused("profile.bad.unreadable", profiles.import_file, "C:/no/such/file.rekordjog")

    def test_import_never_replaces_a_profile(self):
        mine = profiles.create(replace(STANDARD, bend_percent=30), "Mine")
        added = profiles.add(mine, Profile("MINE", bend_percent=60))
        self.assertEqual([(p.name, p.bend_percent) for p in added.profiles], [("Mine", 30), ("MINE (2)", 60)])
        self.assertEqual((added.profile, added.bend_percent), ("MINE (2)", 60))
        self.assertEqual(profiles.add(mine, FIXED[0]).profile, "Standard (2)")


class SwitchWhileRunningTest(unittest.TestCase):
    def test_a_held_pad_is_released_before_the_new_groups_count(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings_file.save(STANDARD, path)
            controls, layout, relit = PadCommands(), PadLayout(), []
            live = LiveSettings(path, controls, layout, relit.append, report=lambda text: None)
            live.start()
            self.addCleanup(live.close)
            down = controls.translate((0x96, 0x21, 127))                  # SLICER key: Beat Jump pad 2
            settings_file.save(profiles.switch(STANDARD, "DDJ-FLX4"), path)
            live.signature = None
            live.check()
            live.poll()
            self.assertEqual((controls.assignment, relit), (assignment_for(DEFAULT_SLOTS), []))        # still held: wait
            up = controls.translate((0x96, 0x21, 0))
            self.assertEqual([packet[:2] for packet in up], [packet[:2] for packet in down[-1:]])      # what was pressed
            self.assertEqual(up[0][2], 0)
            self.assertTrue(live.poll())
            self.assertEqual((controls.assignment, layout.assignment), (assignment_for(FLX4_SLOTS),) * 2)
            self.assertEqual(len(relit), 1)
            self.assertFalse(controls.held)


class WindowProfilesTest(unittest.TestCase):
    def setUp(self):
        from rekordjog500 import fenster
        from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root

        set_language("en")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "RekordJog" / "settings.json"
        self.told, self.names, self.answer, self.file = [], [], True, ""
        self.root = None

        def start():
            if self.root is not None:
                self.root.destroy()
            self.root = make_root()
            self.app = fenster.App(self.root, bridge_factory=FakeBridge, settings_path=self.path, start_status_thread=False,
                                   setup_check=lambda: SETUP_CHECKS, autostart_api=NO_AUTOSTART, rekordbox_check=lambda: False,
                                   inform=lambda title, text: self.told.append(text), ask=lambda title, text: self.answer,
                                   ask_name=lambda title, text, name: self.names.pop(0) if self.names else None,
                                   choose_save=lambda name: self.file, choose_open=lambda: self.file)
            return self.app

        self.start = start
        self.addCleanup(lambda: self.root and self.root.destroy())

    def saved(self):
        return settings_file.load(self.path)[0]

    def write_old(self, **changes):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({**OLD_FILE, **changes}), encoding="utf-8")
        return self.path.read_bytes()

    def copies(self):
        return sorted(self.path.parent.glob("settings-*.json"))

    def test_the_settings_of_before_become_a_profile_and_nothing_is_lost(self):
        raw = self.write_old()
        app = self.start()
        saved = self.saved()
        self.assertEqual((saved.profile, app.profile_box.get()), ("Mein Profil",) * 2)          # the language of the window
        self.assertEqual((saved.pad_slots, saved.bend_percent, saved.scroll_display), (FLX4_SLOTS, 155, True))
        self.assertEqual((saved.rekordbox_path, saved.language, saved.open_rekordbox), (OLD_FILE["rekordbox_path"], "de", True))
        self.assertEqual([copy.read_bytes() for copy in self.copies()], [raw])
        self.start()
        self.assertEqual((self.saved(), len(self.copies())), (saved, 1))                       # only once
        for name in ("Standard", "DDJ-FLX4", "Mein Profil"):
            self.app.profile_box.set(name)
            self.app.profile_chosen()
        self.assertEqual(self.saved(), saved)                                                  # there and back: all the same

    def test_a_failed_copy_changes_nothing(self):
        raw = self.write_old()
        with mock.patch.object(settings_file, "keep_copy", side_effect=OSError("disk full")):
            app = self.start()
            self.assertEqual(self.path.read_bytes(), raw)
            self.assertEqual(app.bend.get(), 155)
            app.bend.set(100)
            app.jog_changed()
            app.save_jog()
            self.assertEqual((self.path.read_bytes(), app.bend.get()), (raw, 155))             # told, and shown as it is
            self.assertEqual(len(self.told), 1)
        app.bend.set(100)
        app.jog_changed()
        app.save_jog()
        self.assertEqual([copy.read_bytes() for copy in self.copies()], [raw])
        self.assertEqual((self.saved().bend_percent, self.saved().profile), (100, "Mein Profil"))

    def test_a_damaged_file_is_kept_before_it_is_replaced(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{broken", encoding="utf-8")
        app = self.start()
        self.assertEqual((self.path.read_text(encoding="utf-8"), self.copies()), ("{broken", []))      # nothing by itself
        app.cycle_var.set(False)
        app.cycle_ticked()
        self.assertEqual([copy.read_text(encoding="utf-8") for copy in self.copies()], ["{broken"])
        self.assertFalse(self.saved().page_cycle)

    def test_new_rename_delete(self):
        app = self.start()
        self.assertEqual(app.profile_box.get(), "Standard")
        self.assertEqual([on for _key, _command, on in app.profile_menu()], [False, False, True, True])
        self.names = ["standard", "Club"]                       # taken: said, asked again
        app.new_profile()
        self.assertEqual((len(self.told), self.saved().profile), (1, "Club"))
        self.names = ["Party"]
        app.rename_profile()
        self.assertEqual(list(app.profile_box.cget("values")), ["Standard", "DDJ-FLX4", "Party"])
        app.new_profile()                                       # cancelled
        self.answer = False
        app.delete_profile()
        self.assertEqual(self.saved().profile, "Party")
        self.answer = True
        app.delete_profile()
        self.assertEqual((self.saved().profile, self.saved().profiles, app.profile_box.get()), ("Standard", (), "Standard"))
        app.delete_profile()
        self.assertEqual(self.saved().profile, "Standard")

    def test_a_moving_slider_is_saved_into_its_own_profile_before_switching(self):
        app = self.start()
        self.names = ["Club"]
        app.new_profile()
        app.percent.set(60)
        app.jog_changed()
        app.profile_box.set("DDJ-FLX4")
        app.profile_chosen()
        self.assertEqual((app.percent.get(), app.current_pads()), (100, FLX4_SLOTS))
        self.assertEqual(self.saved().profiles[0].search_percent, 60)
        self.root.update()
        self.assertEqual(self.saved().profile, "DDJ-FLX4")      # showing the values is no change by the user
        self.assertIsNone(app.jog_job)

    def test_export_and_import_through_the_window(self):
        app = self.start()
        app.bend.set(140)
        app.jog_changed()
        app.save_jog()
        self.assertEqual(self.saved().profile, "Standard copy")
        self.file = str(self.folder / "mine.rekordjog")
        app.export_profile()
        app.import_profile()
        self.assertEqual((self.saved().profile, len(self.saved().profiles)), ("Standard copy (2)", 2))
        before = self.path.read_bytes()
        Path(self.file).write_text("no profile", encoding="utf-8")
        app.import_profile()
        self.assertEqual(self.told, ["This is not a profile of “Inpulse 500 Bridge Rekordbox”. Nothing was changed."])
        self.file = ""
        app.import_profile()
        app.export_profile()
        self.assertEqual(self.path.read_bytes(), before)
        self.file = str(self.folder / "no" / "folder.rekordjog")
        app.export_profile()
        self.assertIn("could not be written", self.told[-1])


if __name__ == "__main__":
    unittest.main()
