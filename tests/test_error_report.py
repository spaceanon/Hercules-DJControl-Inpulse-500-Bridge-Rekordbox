"""The error report: everything needed is inside, nothing personal is. The ZIP is searched for it."""
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from rekordjog500 import error_report
from rekordjog500.error_report import Cleaner, create

USER, COMPUTER = "maxi.muster", "MUSTER-PC"
HOME = rf"C:\Users\{USER}"
KEY = "82529e0e7868ac13daa94648955ff20d0f0979c3db43d38ec7bb00f8bd10d60c"
TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9abc123"
# nothing of this may be in the ZIP, in any spelling
SECRETS = (USER, COMPUTER, KEY, TOKEN, "Geheimer Titel", "Lieblingsband", "Meine Musik", "D:\\Musik", "D:/Musik",
           "mail.example", "NAS-Keller", "ANLZ0000", "master.db", ".mp3", ".wav", ".flac")
DIRTY = [rf'Cannot open {HOME}\Music\Lieblingsband - Geheimer Titel (Remix).mp3: access denied',
         rf'"D:\Musik\Meine Musik\Lieblingsband\Geheimer Titel.wav" missing',
         'D:/Musik/Meine Musik/Geheimer Titel.flac',
         r'\\NAS-Keller\Meine Musik\Lieblingsband',
         r'D:\Musik\Meine Musik\Lieblingsband',
         'C:/Users/MAXI.MUSTER/AppData/Roaming/Pioneer/rekordbox/share/PIONEER/USBANLZ/01a/ANLZ0000.DAT',
         rf'{HOME}\AppData\Roaming\Pioneer\rekordbox\master.db is locked',
         r'c:\\users\\maxi.muster\\Desktop\\Meine Musik\\Geheimer Titel.aiff',
         f'key {KEY} token {TOKEN}', 'account maxi.muster@mail.example',
         r"Error: Don't Stop, Geheimer Titel [Lieblingsband] (Live).m4a", r"D:\Musik\Lieblingsband, Geheimer Titel",
         rf'{HOME}\Desktop\Geheimer Titel (Live) x', r"x C:\Program Files\a.exe, D:\Musik\Geheimer Titel",
         f'Computer {COMPUTER} of {USER}', 'Lieblingsband - Geheimer Titel.mp3']
CLEAN = ["seconds,stage,id,driver_ms,queue_depth,input,output,detail",
         "0.415862,input,12,8,0,B1 0A 01,,", "0.415900,sdk_end,12,8,0,B1 0A 01,B0 22 41,",
         "4.500000,pad_page,,,,,,deck=2 key=6 shows Beat Loop 2 (PAD9-16)",
         r"5.0,x,,,,,,Opening Rekordbox 7.3.0 (C:\Program Files\rekordbox\rekordbox 7.3.0\rekordbox.exe)",
         "6.0,x,,,,,,midiInStop: error 6 (MMSYSERR_NODRIVER: no driver, usually because the device is gone)"]


class ErrorReportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.captures, self.desktop = self.folder / "captures", self.folder / "desktop"
        self.captures.mkdir()
        self.desktop.mkdir()
        self.settings = self.folder / "settings.json"
        self.settings.write_text(json.dumps({"version": 1, "language": "de", "pad_slots": ["hot_cue", "pad_fx_1"],
                                             "rekordbox_path": rf"{HOME}\Meine Musik\rekordbox.exe"}), encoding="utf-8")
        (self.folder / "window-errors.txt").write_text("\n".join(DIRTY), encoding="utf-8")
        for number in range(5):
            path = self.captures / f"rekordjog-2026122{number}-010101-000000Z.csv"
            path.write_text("\n".join(CLEAN + DIRTY * 3 + CLEAN) + "\n", encoding="utf-8", newline="")
            import os
            os.utime(path, (1000 + number, 1000 + number))
        (self.captures / "Geheimer Titel.wav").write_bytes(b"x")
        self.cleaner = Cleaner(root=r"C:\Tools\Bridge", home=HOME, user=USER, computer=COMPUTER)

    def make(self, **options):
        options.setdefault("sources", {"versions.txt": lambda: "Program: 0.9.11\n" + "\n".join(DIRTY)})
        path = create("0.9.11", window_text="\n".join(DIRTY + CLEAN), folder=self.desktop, captures=self.captures,
                      settings_path=self.settings, cleaner=self.cleaner, **options)
        with zipfile.ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            return path, {name: archive.read(name).decode("utf-8") for name in archive.namelist()}

    def test_nothing_personal_is_in_the_zip(self):
        path, parts = self.make()
        for name, text in [*parts.items(), ("names", "\n".join([path.name, *parts]))]:
            for secret in SECRETS:
                self.assertNotIn(secret.lower(), text.lower(), (name, secret))

    def test_what_is_needed_stays_readable(self):
        path, parts = self.make()
        self.assertEqual(path.parent, self.desktop)
        self.assertEqual([item.name for item in self.desktop.iterdir()], [path.name])           # no half file left
        self.assertEqual(sorted(name for name in parts if name.startswith("logs/")),
                         [f"logs/rekordjog-2026122{number}-010101-000000Z.csv" for number in (2, 3, 4)])
        self.assertEqual({name for name in parts if not name.startswith("logs/")},
                         {"versions.txt", "window.txt", "settings.json", "window-errors.txt"})
        for line in CLEAN:
            self.assertIn(line + "\n", parts["logs/rekordjog-20261224-010101-000000Z.csv"])
        self.assertIn("access denied", parts["window.txt"])
        self.assertEqual(json.loads(parts["settings.json"])["pad_slots"], ["hot_cue", "pad_fx_1"])

    def test_the_real_parts_of_this_pc(self):
        """Versions, setup check and mapping check as the button writes them, with the real names of this PC."""
        import os

        with mock.patch("rekordjog500.driver_check.driver_works", lambda: True):
            path = create("0.9.11", folder=self.desktop, captures=self.captures, settings_path=self.settings)
        with zipfile.ZipFile(path) as archive:
            parts = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        for name in ("versions.txt", "setup-check.txt", "mapping-check.txt"):
            self.assertNotIn("not available", parts[name])
        for word in ("Program: 0.9.11", "Rekordbox installed", "Rekordbox running", "Windows", "Driver: teVirtualMIDI"):
            self.assertIn(word, parts["versions.txt"])
        for key in ("hercules_driver", "driver", "hercules", "rekordbox", "mapping"):
            self.assertRegex(parts["setup-check.txt"], rf"(?m)^{key}: \w+ - .")
        for name in ("versions.txt", "setup-check.txt", "mapping-check.txt", "settings.json"):
            for secret in filter(None, (os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME"))):
                self.assertNotIn(secret.lower(), parts[name].lower(), name)
            self.assertNotIn("\\users\\", parts[name].lower(), name)

    def test_a_part_that_fails_does_not_stop_the_report(self):
        def broken():
            raise OSError(13, "denied", rf"{HOME}\Meine Musik")

        _path, parts = self.make(sources={"versions.txt": broken, "setup-check.txt": lambda: "driver: ok\n"})
        self.assertIn("not available: ", parts["versions.txt"])
        self.assertNotIn(USER, parts["versions.txt"])
        self.assertEqual(parts["setup-check.txt"], "driver: ok\n")
        self.settings.write_text("{broken", encoding="utf-8")
        _path, parts = self.make(now=(2026, 1, 1, 0, 0, 0, 0, 1, 0))
        self.assertIn("not available", parts["settings.json"])

    def test_a_very_long_log_keeps_its_beginning_and_end(self):
        path = self.captures / "rekordjog-long.csv"
        path.write_text("".join(f"{number},input\n" for number in range(10_000)), encoding="utf-8", newline="")
        lines = list(error_report.log_lines(path, 2_000))
        self.assertEqual((lines[0], lines[-1]), ("0,input\n", "9999,input\n"))
        self.assertLess(sum(map(len, lines)), 2_200)
        self.assertEqual(len([line for line in lines if "left out" in line]), 1)

    def test_paths_of_programs_stay(self):
        for text, expected in (
                (rf"with {HOME}\anaconda3\pythonw.exe (3.12.7)", r"with <user folder>\anaconda3\pythonw.exe (3.12.7)"),
                (r'File "C:\Tools\Bridge\rekordjog500\fenster.py", line 3', r'File "<program>\rekordjog500\fenster.py", line 3'),
                (r"log: C:/Tools/Bridge/captures/a.csv (2 rows)", r"log: <program>\captures\a.csv (2 rows)"),
                (r"C:\Program Files (x86)\x\y.dll: gone", r"C:\Program Files (x86)\x\y.dll: gone")):
            self.assertEqual(self.cleaner.line(text), expected)

    def test_a_path_masked_in_the_log_is_cleaned_like_the_full_path(self):
        self.assertEqual(self.cleaner.line(r"Opening 7.3.0 (<user folder>\Meine Musik\rekordbox.exe) \u2026"),
                         self.cleaner.line(rf"Opening 7.3.0 ({HOME}\Meine Musik\rekordbox.exe) \u2026"))
        self.assertNotIn("Musik", self.cleaner.line(r"x <user folder>\Meine Musik\Geheimer Titel.mp3"))

    def test_the_chosen_rekordbox_is_named_and_everything_is_english_in_a_german_window(self):
        from rekordjog500.texte import set_language

        set_language("de")
        self.addCleanup(set_language, "en")
        exe = rf"{HOME}\Meine Musik\rekordbox 7.3.0\rekordbox.exe"
        self.settings.write_text(json.dumps({"version": 1, "language": "de", "rekordbox_path": exe,
                                             "rekordbox_own": [exe]}), encoding="utf-8")
        with mock.patch("rekordjog500.driver_check.driver_works", lambda: True):
            path, parts = self.make(sources=None)
        self.assertTrue(path.name.startswith("Inpulse-500-Bridge-Rekordbox-error-report-"))
        self.assertIn("Rekordbox chosen: the chosen file is missing, automatic", parts["versions.txt"])
        for name in ("versions.txt", "setup-check.txt", "mapping-check.txt", "settings.json"):
            self.assertNotIn("Meine Musik", parts[name], name)
            self.assertNotRegex(parts[name], r"\b(und|nicht|gefunden|fehlt|Datei|wird)\b|[äöüß]", name)

    def test_nothing_is_sent(self):
        source = Path(error_report.__file__).read_text(encoding="utf-8")
        for word in ("urllib", "http", "socket", "smtp", "requests"):
            self.assertNotIn(word, source)

    def test_no_library_or_key_is_opened(self):
        source = Path(error_report.__file__).read_text(encoding="utf-8")
        for word in ("pad_metadata", "library_key", "lokal", "options.json"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
