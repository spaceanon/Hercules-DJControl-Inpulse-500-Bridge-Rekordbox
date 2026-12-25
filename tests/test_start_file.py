import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rekordjog500 import startfehler
from rekordjog500.errors import without_user

ROOT = Path(__file__).resolve().parent.parent
BAT = ROOT / "2 - START WINDOW.bat"
FIND = ROOT / "intern" / "Find-Python.bat"
LAUNCHER = ROOT / "intern" / "Fenster.pyw"


class ErrorReportTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.directory.name,
                                               "REKORDJOG_NO_MESSAGEBOX": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_error_goes_into_the_file_under_localappdata(self):
        try:
            raise ValueError("kaputt")
        except ValueError as error:
            path = startfehler.report(error)
        self.assertEqual(path, Path(self.directory.name) / "RekordJog" / "window-errors.txt")
        text = path.read_text(encoding="utf-8")
        self.assertIn("ValueError: kaputt", text)
        self.assertIn("Traceback", text)
        startfehler.report("zweiter Fehler")
        self.assertEqual(path.read_text(encoding="utf-8").count("---"), 2)       # appended, not replaced

    def test_start_note_names_the_python(self):
        startfehler.note_start()
        text = (Path(self.directory.name) / "RekordJog" / "window-start.txt").read_text(encoding="utf-8")
        self.assertIn(without_user(sys.executable), text)
        self.assertNotIn(str(Path.home()).lower(), text.lower())

    def test_unwritable_folder_never_raises(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(Path(self.directory.name) / "datei.txt")}):
            (Path(self.directory.name) / "datei.txt").write_text("x", encoding="utf-8")
            self.assertIsNone(startfehler.report("Fehler"))
            startfehler.note_start()


class LauncherTest(unittest.TestCase):
    def run_launcher(self, package_source):
        """Run a copy of intern/Fenster.pyw next to a fake package; returns (exit code, error file text)."""
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / "projekt"
            (project / "intern").mkdir(parents=True)
            (project / "rekordjog500").mkdir()
            shutil.copy(LAUNCHER, project / "intern" / "Fenster.pyw")
            for name, text in package_source.items():
                (project / "rekordjog500" / name).write_text(text, encoding="utf-8")
            local = Path(folder) / "lokal"
            environment = {**os.environ, "LOCALAPPDATA": str(local), "REKORDJOG_NO_MESSAGEBOX": "1"}
            result = subprocess.run([sys.executable, "-B", "-I", str(project / "intern" / "Fenster.pyw")],
                                    env=environment, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
            log = local / "RekordJog" / "window-errors.txt"
            return result.returncode, log.read_text(encoding="utf-8") if log.is_file() else ""

    def test_error_while_loading_the_package_is_logged(self):
        code, log = self.run_launcher({"__init__.py": "raise RuntimeError('Paket kaputt')\n"})
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError: Paket kaputt", log)

    def test_missing_module_is_logged(self):
        code, log = self.run_launcher({"__init__.py": ""})
        self.assertEqual(code, 1)
        self.assertIn("ImportError", log)

    def test_working_window_returns_its_own_exit_code(self):
        code, log = self.run_launcher({
            "__init__.py": "", "startfehler.py": "def note_start():\n    pass\n",
            "fenster.py": "def main():\n    return 0\n"})
        self.assertEqual((code, log), (0, ""))


@unittest.skipUnless(sys.platform == "win32", "Windows-Startdatei")
class BatTest(unittest.TestCase):
    CMD = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"

    def run_bat(self, path):
        environment = {**os.environ, "PATH": str(self.CMD.parent)}
        # one string, so that cmd.exe sees the quotes around the path with its spaces exactly once
        return subprocess.run(f'"{self.CMD}" /c ""{path}""', env=environment, cwd=ROOT.parent,
                              capture_output=True, timeout=60, stdin=subprocess.DEVNULL)

    def test_no_python_gives_a_visible_text_and_an_error_code(self):
        result = self.run_bat(BAT)
        text = result.stdout.decode("cp850", "replace")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Python was not found", text)
        self.assertIn("Python wurde nicht gefunden", text)

    def test_find_python_accepts_this_python_and_names_what_is_wrong(self):
        text = FIND.read_bytes()
        self.assertNotIn(b"\n", text.replace(b"\r\n", b""))
        text = text.decode("ascii")
        self.assertIn("sys.version_info>=(3,10) and sys.maxsize>2**32", text)
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "try it.bat"
            copy = Path(folder) / "Find-Python.bat"
            script.write_bytes(b'@echo off\r\ncall "%~dp0Find-Python.bat" %1\r\necho [%errorlevel%] [%rj_py%]\r\n')
            for change, expected in (((), "[0]"), (("(3,10)", "(9,0)"), "needs Python 3.10"),
                                     (("import tkinter", "import no_such_module"), "no tkinter")):
                copy.write_bytes((text.replace(*change) if change else text).encode("ascii"))
                environment = {**os.environ, "PATH": os.pathsep.join((str(Path(sys.executable).parent), str(self.CMD.parent)))}
                result = subprocess.run(f'"{self.CMD}" /c ""{script}" tkinter"', env=environment, capture_output=True,
                                        timeout=60, stdin=subprocess.DEVNULL)
                shown = result.stdout.decode("cp850", "replace")
                with self.subTest(expected=expected):
                    self.assertIn(expected, shown)
                    self.assertIn("[0]" if not change else "[1]", shown)
                    self.assertIn("python.exe", shown.lower())

    def test_the_console_start_also_says_when_python_is_missing(self):
        result = self.run_bat(ROOT / "intern" / "Start-RekordJog.bat")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Python was not found", result.stdout.decode("cp850", "replace"))

    def test_file_has_crlf_and_starts_the_launcher_without_console(self):
        data = BAT.read_bytes()
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        text = data.decode("ascii")
        self.assertIn('intern\\Fenster.pyw', text)
        self.assertIn("pythonw.exe", text)
        self.assertTrue(LAUNCHER.is_file())


if __name__ == "__main__":
    unittest.main()
