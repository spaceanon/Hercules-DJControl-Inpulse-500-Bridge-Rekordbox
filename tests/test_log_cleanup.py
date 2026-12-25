import os
import tempfile
import unittest
from pathlib import Path

from rekordjog500.log_cleanup import KEEP_NEWEST, PROTECTED_LOGS, cleanup_logs, cleanup_temp, is_mentioned


def name(index):
    return f"rekordjog-20261219-{index:06d}-000001Z.csv"


class TempTest(unittest.TestCase):
    NOW = 1_800_000_000

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def make(self, folder, *files, days):
        path = self.root / folder
        path.mkdir()
        for file in files:
            (path / file).write_bytes(b"x")
        stamp = self.NOW - days * 86400
        os.utime(path, (stamp, stamp))
        return path

    def test_only_old_leftovers_with_the_known_files_go(self):
        gone = [self.make("rekordjog-pad-a", "master.db", "master.db-wal", days=3),
                self.make("rekordjog-pad-b", days=3),
                self.make("RekordJog-loopMIDI-c", "loopMIDISetup.exe", days=3),
                self.make("Inpulse-500-Bridge-Rekordbox-loopMIDI-c", "loopMIDISetup.exe", days=3)]
        stay = [self.make("rekordjog-pad-new", "master.db", days=.5),
                self.make("rekordjog-pad-d", "master.db", "notes.txt", days=3),
                self.make("RekordJog-loopMIDI-e", "master.db", days=3),
                self.make("other-folder", "master.db", days=3)]
        self.assertEqual(cleanup_temp(self.root, now=self.NOW), 4)
        self.assertFalse(any(path.exists() for path in gone))
        self.assertTrue(all(path.exists() for path in stay))
        self.assertTrue((stay[1] / "master.db").exists())

    def test_a_missing_folder_or_a_file_in_use_never_raises(self):
        self.assertEqual(cleanup_temp(self.root / "nothing"), 0)
        path = self.make("rekordjog-pad-a", "master.db", days=3)
        with (path / "master.db").open("rb"):
            cleanup_temp(self.root, now=self.NOW)
        self.assertTrue(path.exists() or os.name != "nt")


class CleanupTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.captures = self.root / "captures"
        self.captures.mkdir()

    def make(self, file_name, age, size=100):
        path = self.captures / file_name
        path.write_bytes(b"x" * size)
        stamp = 1_800_000_000 - age
        os.utime(path, (stamp, stamp))
        return path

    def test_newest_ten_and_unrelated_files_stay_the_rest_goes(self):
        logs = [self.make(name(i), 100 - i, size=10) for i in range(15)]
        other = [self.make("inpulse500-01.csv", 500), self.make("rekordjog.csv", 500),
                 self.make("rekordjog-notes.txt", 500), self.make("guide-led-test-1.txt", 500)]
        self.assertEqual(cleanup_logs(self.captures), (5, 50))
        self.assertEqual([p.exists() for p in logs], [False] * 5 + [True] * 10)
        self.assertTrue(all(p.exists() for p in other))
        self.assertEqual(cleanup_logs(self.captures), (0, 0))

    def test_mentioned_and_protected_files_stay(self):
        logs = [self.make(name(i), 1000 - i) for i in range(15)]
        old = self.make(PROTECTED_LOGS[0], 5000)
        (self.root / "HANDOVER.md").write_text(f"siehe `{name(1)}` und rekordjog-20261219-000002 sowie \u2026000003\u2026csv",
                                               encoding="utf-8")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test_x.py").write_text(f'PATH = "captures/{name(4)}"', encoding="utf-8")
        deleted, _ = cleanup_logs(self.captures)
        self.assertEqual(deleted, 1)                       # only index 0 is old, unmentioned and unprotected
        self.assertEqual([p.exists() for p in logs[:5]], [False, True, True, True, True])
        self.assertTrue(old.exists())

    def test_nothing_to_do_with_ten_or_fewer(self):
        for i in range(KEEP_NEWEST):
            self.make(name(i), i)
        self.assertEqual(cleanup_logs(self.captures), (0, 0))

    def test_errors_never_escape(self):
        for i in range(12):
            self.make(name(i), 100 - i)

        def broken(path):
            raise PermissionError(path)

        self.assertEqual(cleanup_logs(self.captures, remove=broken), (0, 0))
        self.assertEqual(cleanup_logs(self.root / "gibt-es-nicht"), (0, 0))
        self.assertEqual(cleanup_logs(self.captures, project_root=self.root / "fehlt"), (2, 200))

    def test_mention_forms(self):
        text = f"{name(7)} / rekordjog-20261219-000008 / \u2026000009\u2026"
        self.assertTrue(all(is_mentioned(name(i), text) for i in (7, 8, 9)))
        self.assertFalse(is_mentioned(name(10), text))


if __name__ == "__main__":
    unittest.main()
