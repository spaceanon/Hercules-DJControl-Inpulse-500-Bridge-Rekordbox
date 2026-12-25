import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest import mock

from rekordjog500 import pad_metadata
from rekordjog500.pad_mapping import dim_color
from rekordjog500.pad_metadata import ReadOnlyLibrary, StoredColorsOff, stored_colors_unavailable, watch_metadata


class RuntimeIndependenceTest(unittest.TestCase):
    def test_no_runtime_module_depends_on_local_research_folders(self):
        root = Path(pad_metadata.__file__).resolve().parent
        for path in root.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for line in text.splitlines():
                code = line.split("#")[0]
                if path.name != "backup.py" and "Path(" in code and any(
                        f'"{name}' in code for name in ("references", "backups")):
                    self.fail(f"{path.name}: {line}")
        self.assertNotIn("references", str(pad_metadata.KEY_SOURCE))
        self.assertNotIn("captures", str(pad_metadata.KEY_SOURCE))

    def test_key_source_is_in_an_ignored_local_folder(self):
        ignore = (Path(pad_metadata.__file__).resolve().parent.parent / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("/" + pad_metadata.KEY_SOURCE.parent.parent.name + "/", ignore.split())


class StoredColorsSwitchTest(unittest.TestCase):
    def test_missing_key_source_dll_or_library_switch_the_feature_off(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            db = folder / "master.db"
            db.write_bytes(b"x")
            with mock.patch.object(pad_metadata, "library_path", lambda: db):
                with mock.patch.object(pad_metadata, "KEY_SOURCE", folder / "fehlt.cpp"):
                    self.assertIn("source file", stored_colors_unavailable())
                with mock.patch.object(pad_metadata, "SQLCIPHER", folder / "fehlt.dll"):
                    self.assertIn("SQLCipher", stored_colors_unavailable())
            with mock.patch.object(pad_metadata, "library_path", lambda: folder / "fehlt.db"):
                if pad_metadata.KEY_SOURCE.is_file() and pad_metadata.SQLCIPHER.is_file():
                    self.assertIn("library", stored_colors_unavailable())

    def test_unusable_key_source_is_not_a_crash(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "library.cpp"
            source.write_text("nichts Brauchbares", encoding="utf-8")
            with mock.patch.object(pad_metadata, "KEY_SOURCE", source):
                self.assertIn("source file", stored_colors_unavailable() or "")

    def run_watcher(self, reason_patch):
        reports, applied = [], []
        stop = Event()
        with mock.patch.object(pad_metadata, "OFF_RETRY_S", .05), reason_patch, \
                mock.patch.object(pad_metadata, "fx_colors", lambda path: {}), \
                mock.patch.dict("os.environ", {"APPDATA": tempfile.gettempdir()}):
            thread = Thread(target=watch_metadata, args=(stop, lambda: (0, 0),
                            lambda *args: applied.append(args), reports.append, None))
            thread.start()
            stop.wait(.4)
            stop.set()
            thread.join(3)
        return reports, applied

    def test_watcher_reports_once_and_shows_no_invented_cues(self):
        reports, applied = self.run_watcher(mock.patch.object(pad_metadata, "SQLCIPHER", Path("nirgends.dll")))
        off = [text for text in reports if text.startswith("Stored pad colors off")]
        self.assertEqual(len(off), 1)
        self.assertIn("the colors Rekordbox reports", off[0])
        self.assertTrue(applied)
        self.assertTrue(all(not args[2] for args in applied), "no colors without a library")

    def without_library(self, *, bank, tracks, running=True, sixteen="1"):
        """The bridge of a user without the folder lokal: Rekordbox's settings files, no key. {address: color} at the end."""
        from rekordjog500.pad_mapping import PadFeedback
        from rekordjog500.performance_feedback import MixerPadFeedback

        feedback, opened, stop = PadFeedback(), [], Event()
        MixerPadFeedback(feedback)
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "Pioneer" / "rekordbox6"
            data.mkdir(parents=True)
            (data / "PadFxSettings.xml").write_text("<PROPERTIES/>", encoding="utf-8")
            (data / "rekordbox3.settings").write_text(
                f'<PROPERTIES><VALUE name="SamplerSlotIs16" val="{sixteen}"/></PROPERTIES>', encoding="utf-8")
            (data / "SamplerSettings1.xml").write_text(
                f'<PROPERTIES><VALUE name="visibleBankL" val="{bank}"/>'
                + "".join(f'<Track idx="{slot}" id="{track}"/>' for slot, track in tracks.items()) + "</PROPERTIES>",
                encoding="utf-8")
            with mock.patch.object(pad_metadata, "KEY_SOURCE", Path(folder) / "lokal" / "library.cpp"), \
                    mock.patch.object(pad_metadata, "SnapshotLibrary", lambda path: opened.append(path)), \
                    mock.patch.object(pad_metadata, "FIXED_POLL_S", .02), \
                    mock.patch("rekordjog500.system_status.rekordbox_running", lambda: running), \
                    mock.patch.dict("os.environ", {"APPDATA": folder}):
                thread = Thread(target=watch_metadata, args=(
                    stop, lambda: (0, 0),
                    lambda deck, bank, colors, generation, revisions=None: bank < 8 and feedback.set_metadata_colors(
                        deck, bank, colors, revisions), lambda text: None, None))
                thread.start()
                stop.wait(.4)
                stop.set()
                thread.join(3)
        self.assertEqual(opened, [])
        return feedback

    def test_filled_sampler_pads_get_a_fixed_color_and_empty_ones_stay_dark(self):
        """24.12.2026: other users have no key; the third bank of the user: filled pads 2, 3, 7 and 9, 11, 14, 16."""
        filled = (1, 2, 6, 8, 10, 13, 15)
        tracks = {slot: "0" for slot in range(64)} | {32 + slot: "77" for slot in filled}
        feedback = self.without_library(bank=2, tracks=tracks)
        weak = dim_color(pad_metadata.FIXED_SAMPLER_COLOR)
        lit = {slot for slot in range(16) if feedback.pad_color((0x96 + slot // 8, 0x30 + slot % 8))}
        self.assertEqual(lit, set(filled))
        self.assertEqual({feedback.pad_color((0x96 + slot // 8, 0x30 + slot % 8)) for slot in filled}, {weak})
        # Rekordbox reports 3F for an empty slot: it stays dark; a pressed filled one becomes bright
        feedback.receive((0x97, 0x31, 0x7F))
        self.assertEqual(feedback.pad_color((0x96, 0x31)), 0x63)

    def test_nothing_is_lit_when_it_cannot_be_known(self):
        filled = {slot: "77" for slot in range(16)}
        for case in ({"bank": 1}, {"bank": 0, "running": False}, {"bank": 0, "sixteen": "0"}):
            feedback = self.without_library(tracks=filled, **case)
            self.assertFalse([slot for slot in range(16) if feedback.pad_color((0x96 + slot // 8, 0x30 + slot % 8))], case)

    def test_a_hot_cue_without_a_reported_color_is_white_without_the_library(self):
        from rekordjog500.pad_mapping import UNKNOWN_CUE_COLOR

        feedback = self.without_library(bank=0, tracks={})
        now = [100.]
        feedback.clock = lambda: now[0]
        feedback.receive((0x97, 2, 0x7F))
        now[0] += 1
        feedback.poll(now[0])
        self.assertEqual(feedback.pad_color((0x96, 2)), UNKNOWN_CUE_COLOR)
        self.assertEqual(feedback.pad_color((0x96, 3)), 0)

    @unittest.skipUnless(pad_metadata.KEY_SOURCE.is_file() and pad_metadata.SQLCIPHER.is_file(),
                         "local SQLCipher build and key source required")
    def test_different_library_layout_switches_off(self):
        import ctypes as C

        dll = C.CDLL(str(pad_metadata.SQLCIPHER))
        ptr = C.c_void_p
        dll.sqlite3_open_v2.argtypes = (C.c_char_p, C.POINTER(ptr), C.c_int, C.c_char_p)
        dll.sqlite3_key.argtypes = (ptr, C.c_char_p, C.c_int)
        dll.sqlite3_exec.argtypes = (ptr, C.c_char_p, ptr, ptr, ptr)
        dll.sqlite3_close.argtypes = (ptr,)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "master.db"
            writer = ptr()
            self.assertEqual(dll.sqlite3_open_v2(str(path).encode(), C.byref(writer), 6, None), 0)
            try:
                key = pad_metadata.library_key()
                self.assertEqual(dll.sqlite3_key(writer, key, len(key)), 0)
                self.assertEqual(dll.sqlite3_exec(writer, b"CREATE TABLE djmdContent(ID TEXT);"
                                                  b"CREATE TABLE djmdCue(ContentID TEXT);", None, None, None), 0)
            finally:
                dll.sqlite3_close(writer)
            with self.assertRaises(StoredColorsOff):
                with ReadOnlyLibrary(path, immutable=True):
                    pass


if __name__ == "__main__":
    unittest.main()
