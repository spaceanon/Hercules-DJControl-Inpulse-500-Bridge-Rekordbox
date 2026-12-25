"""The reference recordings of both Rekordbox versions (tests/referenz). Runs with Rekordbox open: no MIDI device is used."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "referenz")]

import werkzeug
from rekordjog500.log_cleanup import PROTECTED_LOGS
from rekordjog500.supported_builds import SUPPORTED_BUILDS, short_version


class ReferenceTest(unittest.TestCase):
    """After every change ALL versions run. A difference in a version the change was not meant for: do not take it over."""

    @classmethod
    def setUpClass(cls):
        # The recordings run in real time: both at once, each in a process of its own.
        cls.running = {version: subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "tests" / "referenz" / "werkzeug.py"), "vergleich", version], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) for version in werkzeug.VERSIONS}

    @classmethod
    def tearDownClass(cls):
        for process in cls.running.values():
            process.kill()
            process.stdout.close()
            process.wait()

    def check(self, version):
        output, _ = self.running[version].communicate(timeout=240)
        self.assertIn(f"Rekordbox {version}: same as the reference", output)

    def test_rekordbox_7_2_14(self):
        self.check("7.2.14")

    def test_rekordbox_7_3_0(self):
        self.check("7.3.0")

    def test_every_supported_version_has_its_recording(self):
        self.assertEqual({short_version(build.version) for build in SUPPORTED_BUILDS}, set(werkzeug.VERSIONS))
        for version in werkzeug.VERSIONS:
            for name in ("midi.csv.gz", "soll.json.gz"):
                self.assertTrue((werkzeug.FOLDER / version / name).is_file(), (version, name))

    def test_the_logs_they_come_from_are_protected(self):
        for name in ("rekordjog-20261224-055708-762184Z.csv", "rekordjog-20261224-061137-205659Z.csv"):
            self.assertIn(name, PROTECTED_LOGS)

    def test_differences_are_found(self):
        self.assertEqual(werkzeug.differences({"a": [1, 2]}, {"a": [1, 2]}), [])
        self.assertEqual(werkzeug.differences([[{"x": [1]}, {}]], [[{"x": [2]}, {}]]), ["[0][0] x[0]: 1 -> 2"])
        self.assertEqual(len(werkzeug.differences({"a": 1}, {"b": 1})), 2)


if __name__ == "__main__":
    unittest.main()
