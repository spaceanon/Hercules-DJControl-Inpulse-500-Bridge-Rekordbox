"""What the .exe does differently, tested without building it: paths, second starts, refused switches, the build's guards."""

import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest import mock

from rekordjog500 import autostart, bridge_process, environment, exe, pfade, supported_builds
from rekordjog500.single_instance import exists, single_instance

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bau"))
import bau_symbol  # noqa: E402
import bauen  # noqa: E402
import privat  # noqa: E402

EXE = r"C:\Mein Ordner ä\Inpulse 500 Bridge Rekordbox.exe"


class NameTest(unittest.TestCase):
    def test_one_name_everywhere_and_the_old_one_only_where_it_must_stay(self):
        """0.9.22: the user reads "Inpulse 500 Bridge Rekordbox"; the folder of the settings and the origin keep the name."""
        from rekordjog500 import fenster, startfehler
        from rekordjog500.texte import de, en

        for name in (bauen.NAME, fenster.TITLE, startfehler.TITLE, autostart.VALUE_NAME, de.TEXTS["tray.tip"],
                     en.TEXTS["tray.tip"]):
            self.assertEqual(name, pfade.APP_NAME)
        for texts in (de.TEXTS, en.TEXTS):
            self.assertEqual([key for key, text in texts.items() if "RekordJog" in text], [])
        for name in ("GUIDE.html", "ANLEITUNG.html", "README.md", "bau/README.txt"):
            for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
                if "RekordJog" in line:
                    self.assertRegex(line, r"LOCALAPPDATA%|timkondrat", (name, line))
        self.assertEqual(pfade.user_directory().name, "RekordJog")            # settings and profiles are not moved


class PathsTest(unittest.TestCase):
    def test_the_source_edition_is_as_before(self):
        self.assertFalse(pfade.FROZEN)
        self.assertEqual((pfade.ROOT, pfade.LOGS), (ROOT, ROOT / "captures"))
        self.assertEqual(pfade.KEY_SOURCE, ROOT / "lokal" / "pad-farben" / "library.cpp")
        self.assertTrue(pfade.SQLCIPHER.is_file())
        self.assertEqual(bridge_process.bridge_command()[1:5], ["-u", "-B", "-m", "rekordjog500"])

    def test_the_exe_keeps_logs_with_the_user_and_starts_itself(self):
        try:
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", EXE), \
                    mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Lokal"}):
                for module in (pfade, bridge_process, autostart):
                    importlib.reload(module)
                self.assertEqual(pfade.LOGS, Path(r"C:\Lokal\RekordJog\logs"))
                self.assertEqual(pfade.ROOT, Path(EXE).parent)
                command = bridge_process.bridge_command()
                self.assertEqual(command[:2], [EXE, "--bridge"])
                self.assertEqual(command[2:-3], list(bridge_process.BRIDGE_ARGUMENTS[:-2]))
                self.assertEqual(command[-3:], ["--latency-log", r"C:\Lokal\RekordJog\logs\rekordjog.csv", "--fenster"])
                self.assertEqual(autostart.command(), f'"{EXE}" --autostart')
        finally:
            for module in (pfade, bridge_process, autostart):
                importlib.reload(module)
        self.assertFalse(pfade.FROZEN)

    def test_the_port_question_goes_to_the_exe(self):
        done = subprocess.CompletedProcess([], 0, b'[["A"], ["B"]]', b"")
        with mock.patch.object(environment, "FROZEN", True), mock.patch.object(pfade, "FROZEN", True), \
                mock.patch.object(environment.subprocess, "run", return_value=done) as run:
            environment.query_midi_ports(2)
        self.assertEqual(run.call_args.args[0], [sys.executable, "--midi-ports"])


class SecondStartTest(unittest.TestCase):
    def test_measuring_switches_are_refused(self):
        with mock.patch("sys.stderr", io.StringIO()) as errors:
            self.assertEqual(exe.bridge(["--probe-suite", "x"]), 2)
            self.assertEqual(exe.bridge(["--probe-audio=x"]), 2)
        self.assertIn("--probe-suite", errors.getvalue())

    def test_the_usual_switches_pass(self):
        with mock.patch("rekordjog500.__main__.main", return_value=0) as run:
            words = [*bridge_process.bridge_arguments(), "--fenster", "--input", "x", "--settings-file", "y"]
            self.assertEqual(exe.bridge(words), 0)
        run.assert_called_once_with(words)

    def test_no_argument_opens_the_window(self):
        with mock.patch("rekordjog500.fenster.main", return_value=0) as window:
            exe.main([])
            exe.main(["--autostart"])
        self.assertEqual([call.args[0] for call in window.call_args_list], [[], ["--autostart"]])

    def test_a_name_is_only_looked_up(self):
        name = "Local\\RekordJogTest" + uuid.uuid4().hex
        self.assertFalse(exists(name))
        with single_instance(name) as first:
            self.assertTrue(first)                       # looking had not created it
            self.assertTrue(exists(name))
        self.assertFalse(exists(name))


class PublicBuildsTest(unittest.TestCase):
    def test_the_exe_has_the_same_versions_as_the_source_edition(self):
        self.assertEqual([build.version for build in supported_builds.SUPPORTED_BUILDS], ["7.2.14.0", "7.3.0.0"])
        self.assertNotIn("supported_builds", bauen.MEASURING)


class GuardTest(unittest.TestCase):
    """The build must stop when something private is in the result."""

    def test_words_are_found_in_every_form(self):
        words = {"user name": "Erfunden77", "folder": r"D:\Geheim\Ordner"}
        for data in (b"xx erfunden77 yy", "ERFUNDEN77".encode("utf-16-le"), b"d:/geheim/ordner/x", rb"D:\\Geheim\\Ordner"):
            self.assertTrue(privat.look(data, words), data)
        self.assertFalse(privat.look(b"nothing here", words))

    def test_any_user_folder_and_mail(self):
        self.assertTrue(privat.look(rb"C:\Users\irgendwer\Desktop", {}))
        self.assertTrue(privat.look(r"C:\Users\irgendwer\Desktop".encode("utf-16-le"), {}))
        self.assertFalse(privat.look(rb"C:\Users\Public\x", {}))
        self.assertEqual(privat.mails(b"<somebody@example.com>"), {"somebody@example.com"})

    def test_packed_parts_are_opened(self):
        import zlib

        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.pyc", b"Erfunden77" * 20)
        for name, data in (("base.zip", packed.getvalue()), ("x.exe", b"MZ" + zlib.compress(b"Erfunden77" * 20))):
            found = [place for place, part in privat.parts(name, data) if privat.look(part, {"user name": "Erfunden77"})]
            self.assertTrue(found, name)

    def test_the_words_of_this_pc_are_taken_from_windows(self):
        with mock.patch.dict(os.environ, {"USERNAME": "Erfunden77", "COMPUTERNAME": "KISTE99"}):
            words = privat.private_words(ROOT).values()
        self.assertTrue({"Erfunden77", "KISTE99"} <= set(words))

    def test_the_lists_name_existing_modules_and_nothing_the_program_needs(self):
        for name in bauen.MEASURING:
            self.assertTrue((ROOT / "rekordjog500" / f"{name}.py").is_file(), name)
        code = ("import sys; import rekordjog500.fenster, rekordjog500.exe, rekordjog500.__main__, rekordjog500.beat_source, "
                "rekordjog500.memory_sample, rekordjog500.runtime_probe; "
                "print(' '.join(name.split('.')[1] for name in sys.modules if name.startswith('rekordjog500.')))")
        loaded = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(set(loaded.stdout.split()) & set(bauen.MEASURING), set())

    def test_version_and_icon(self):
        self.assertRegex(bauen.program_version(), r"^\d+\.\d+\.\d+$")
        self.assertIn(f"{pfade.APP_NAME}.exe", bauen.version_file("1.2.3"))
        self.assertNotIn("RekordJog", bauen.version_file("1.2.3"))
        with mock.patch.object(bau_symbol, "SIZES", (16, 32)):
            data = bau_symbol.icon()
        self.assertEqual(data[:6], b"\0\0\1\0\2\0")

    def test_the_icon_of_the_window_loads_from_its_file_and_never_stops_the_start(self):
        """0.9.22 did not start from a folder on the desktop: Windows gave no icon for the .exe."""
        import tkinter as tk

        from rekordjog500 import fenster

        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "window.ico"
            fenster.set_icon(root, path)                       # missing: no error
            path.write_bytes(b"no icon")
            fenster.set_icon(root, path)                       # broken: no error
            path.write_bytes(bau_symbol.icon())
            root.iconbitmap(default=str(path))                 # the real one is accepted by Tk
        self.assertNotIn("iconbitmap(default=sys.executable", (ROOT / "rekordjog500" / "fenster.py").read_text(encoding="utf-8"))

    @unittest.skipUnless(bauen.KEY_SOURCE.is_file(), "the key file is only on the PC that builds")
    def test_the_key_file_of_the_exe_gives_the_same_key(self):
        from rekordjog500 import pad_metadata

        with tempfile.TemporaryDirectory() as folder:
            small = Path(folder) / "library-key.txt"
            small.write_text(bauen.key_file(), encoding="utf-8")
            with mock.patch.object(pad_metadata, "KEY_SOURCE", small):
                here = pad_metadata.library_key()
        self.assertTrue(here == pad_metadata.library_key())            # assertTrue: a failure must not print the values


if __name__ == "__main__":
    unittest.main()
