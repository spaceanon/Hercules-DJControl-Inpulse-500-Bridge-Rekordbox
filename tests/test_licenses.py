import re
import unittest
from pathlib import Path

from rekordjog500.definitions import NOTICE_UNOFFICIAL, NOTICE_UNOFFICIAL_EN
from rekordjog500.texte import de, en

ROOT = Path(__file__).resolve().parent.parent
SOURCES = {
    "rekordjog500/fonts/OFL.txt": "Barlow",
    "references/timkondratev/LICENSE": "timkondratiev",
    "references/phase12/rkbx_wave/LICENSE": "mrmilbe",
    "references/phase12/rkbx_wave_den/LICENSE": "mrmilbe",
    "references/phase12/rkbx_wave_den/app/third_party/sqlcipher/LICENSE.md": "ZETETIC LLC",
}


class LicenseFilesTest(unittest.TestCase):
    def read(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def test_third_party_file_holds_the_full_texts(self):
        text = self.read("THIRD_PARTY_LICENSES.md").replace("\r\n", "\n")
        for holder in ("timkondratiev", "mrmilbe", "ZETETIC LLC", "Tobias Erichsen", "SQLite"):
            self.assertIn(holder, text)
        self.assertEqual(text.count("Permission is hereby granted, free of charge"), 4)          # three MIT texts and the OFL
        self.assertIn("Redistributions in binary form must reproduce", text)
        self.assertIn("May you do good and not evil.", text)

    def test_texts_are_identical_to_the_local_sources_when_present(self):
        text = self.read("THIRD_PARTY_LICENSES.md").replace("\r\n", "\n")
        checked = 0
        for name in SOURCES:
            path = ROOT / name
            if path.is_file():
                self.assertIn(path.read_text(encoding="utf-8").strip("\n"), text, name)
                checked += 1
        if not checked:
            self.skipTest("no local license sources")

    def test_project_license_uses_the_original_spelling(self):
        self.assertIn("Copyright (c) 2023 timkondratiev", self.read("LICENSE"))

    def test_unofficial_notice_in_readme_guide_and_start(self):
        self.assertIn("nicht von Hercules oder AlphaTheta/Pioneer DJ und nicht mit ihnen verbunden", NOTICE_UNOFFICIAL)
        self.assertIn("not made by or connected to Hercules or AlphaTheta/Pioneer DJ", NOTICE_UNOFFICIAL_EN)
        self.assertEqual(de.TEXTS["unofficial.long"], NOTICE_UNOFFICIAL)
        self.assertEqual(en.TEXTS["unofficial.long"], NOTICE_UNOFFICIAL_EN)
        for name in ("README.md", "ANLEITUNG.html", "GUIDE.html", "THIRD_PARTY_LICENSES.md"):
            if name.endswith(".html"):                                      # README and licenses: English only
                self.assertIn(NOTICE_UNOFFICIAL, self.read(name), name)
            self.assertIn(NOTICE_UNOFFICIAL_EN, self.read(name), name)
        self.assertRegex(self.read("rekordjog500/__main__.py"), r'print\(NOTICE_UNOFFICIAL_EN')

    def test_no_secret_or_key_material_in_documents(self):
        for name in ("THIRD_PARTY_LICENSES.md", "README.md", "HANDOVER.md", "ANLEITUNG.html"):
            if name == "HANDOVER.md" and not (ROOT / name).is_file():
                continue                                                # the private notes are not on GitHub
            self.assertIsNone(re.search(r"kMasterKey|(0x[0-9a-fA-F]{2},\s*){8}", self.read(name)), name)


if __name__ == "__main__":
    unittest.main()
