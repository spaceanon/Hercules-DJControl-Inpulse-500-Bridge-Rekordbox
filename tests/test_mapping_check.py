import csv
import tempfile
import unittest
from pathlib import Path

from rekordjog500.definitions import HERCULES_PORT
from rekordjog500.mapping_check import inspect


class MappingCheckTest(unittest.TestCase):
    def test_shipped_profile_is_complete(self):
        self.assertEqual(inspect(Path("mappings") / f"{HERCULES_PORT}.midi.csv"), [])

    def test_empty_header_wrong_deck_missing_output_and_collision(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.csv"
            path.write_text("", encoding="utf-8")
            self.assertEqual(inspect(path), ["The file is empty."])
            path.write_text(f"@file,1,{HERCULES_PORT}\n", encoding="utf-8")
            self.assertIn("No function rows saved.", inspect(path))
            with path.open("a", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows((
                    ("Quantize", "", "Button", "", "910B", "900B", "", "", "", "900B"),
                    ("PlayPause", "", "Button", "910B"),
                ))
            issues = inspect(path)
            self.assertTrue(any("Expected: quantize (Button), OUT 910B, Deck 2" in issue for issue in issues))
            self.assertTrue(any("Unexpected: quantize (Button), IN 910B, Deck 1" in issue for issue in issues))
            self.assertTrue(any("IN 910B is assigned more than once" in issue for issue in issues))
            self.assertFalse(any("OUT 900B is assigned more than once" in issue for issue in issues))

    def test_high_resolution_master_export_is_not_the_verified_type(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old-mixer.csv"
            path.write_text(f"@file,1,{HERCULES_PORT}\nMasterLevel,,KnobSliderHiRes,B608\n"
                            "Gain,,KnobSlider,B628\n", encoding="utf-8")
            issues = inspect(path)
            self.assertTrue(any("Expected: masterlevel (KnobSlider)" in issue for issue in issues))
            self.assertTrue(any("Unexpected: masterlevel (KnobSliderHiRes)" in issue for issue in issues))
            self.assertTrue(any("IN B628 is assigned more than once" in issue for issue in issues))


class StartupNoticeTest(unittest.TestCase):
    PROFILE = Path("mappings") / "Inpulse 500 Bridge Rekordbox.midi.csv"

    def test_complete_profile_gives_no_message(self):
        from rekordjog500.mapping_check import startup_notice

        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "Inpulse 500 Bridge Rekordbox.midi.csv").write_bytes(self.PROFILE.read_bytes())
            self.assertEqual(startup_notice(folder), [])

    def test_missing_profile_says_how_to_import_with_the_file_path(self):
        from rekordjog500.mapping_check import startup_notice

        with tempfile.TemporaryDirectory() as folder:
            text = "\n".join(startup_notice(folder))
        self.assertIn("has not been saved", text)
        self.assertIn("Import", text)
        self.assertIn("Inpulse 500 Bridge Rekordbox.midi.csv", text)
        self.assertIn("The start continues anyway", text)

    def test_stub_and_incomplete_profile_name_what_is_missing(self):
        from rekordjog500.mapping_check import startup_notice

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Inpulse 500 Bridge Rekordbox.midi.csv"
            path.write_text("@file,1,Inpulse 500 Bridge Rekordbox\r\n", encoding="utf-8")
            text = "\n".join(startup_notice(folder))
            self.assertIn("no rows yet", text)
            lines = [line for line in self.PROFILE.read_text(encoding="ascii").splitlines()
                     if not line.startswith("Quantize,")]
            path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
            text = "\n".join(startup_notice(folder))
            self.assertIn("incomplete", text)
            self.assertIn("Expected: quantize", text)
            self.assertNotIn("temposlider", text)

    def test_nothing_is_written_and_errors_never_escape(self):
        from rekordjog500.mapping_check import startup_notice

        with tempfile.TemporaryDirectory() as folder:
            startup_notice(folder)
            self.assertEqual(list(Path(folder).iterdir()), [])
            (Path(folder) / "Inpulse 500 Bridge Rekordbox.midi.csv").write_bytes(b"\xff\xfe\x00broken")
            self.assertTrue(startup_notice(folder))
        self.assertTrue(startup_notice("Z:/gibt/es/nicht"))
