"""The two guides say the same: same structure, linked to each other, the window opens the right one."""
import html
import re
import struct
import unittest
from pathlib import Path

from rekordjog500.pad_groups import GROUP_BY_KEY
from rekordjog500.texte import de, en

ROOT = Path(__file__).resolve().parent.parent


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


class GuidesTest(unittest.TestCase):
    def test_same_structure(self):
        de, en = read("ANLEITUNG.html"), read("GUIDE.html")
        for pattern in (r'id="([^"]+)"', r"<(h[1-3]|table|ol|ul|tr)\b"):
            self.assertEqual(re.findall(pattern, de), re.findall(pattern, en), pattern)
        self.assertIn('<html lang="de">', de)
        self.assertIn('<html lang="en">', en)

    def test_they_link_to_each_other_at_the_top(self):
        self.assertLess(read("ANLEITUNG.html").index('href="GUIDE.html"'), read("ANLEITUNG.html").index("<nav"))
        self.assertLess(read("GUIDE.html").index('href="ANLEITUNG.html"'), read("GUIDE.html").index("<nav"))

    def test_the_topics_are_in_both(self):
        for name, words in (("ANLEITUNG.html", ("Beat Loop 2", "DDJ-FLX4", "Profile", "Spulgeschwindigkeit", "große CUE-Taste",
                                                "Pad 3", "Pad 4", "Active Censor", "Language", "Unbekannter Herausgeber",
                                                "Nach dem Einschalten der Cue-Taste", "Entfernen", "Nach einem Absturz")),
                            ("GUIDE.html", ("Beat Loop 2", "DDJ-FLX4", "Profiles", "Winding speed", "big CUE button", "pad 3",
                                            "Pad 4", "Active Censor", "Language", "Unknown publisher",
                                            "After turning on the cue button", "Remove", "After a crash"))):
            text = read(name)
            for word in words:
                self.assertIn(word, text, (name, word))

    def test_nothing_for_the_user_of_the_exe_to_stumble_over(self):
        """Numbers 32 and 33 of the audit: no Python, no command line, no history of versions."""
        for name in ("ANLEITUNG.html", "GUIDE.html"):
            text = re.sub(r"<style.*?</style>", "", read(name), flags=re.S)
            for word in ("Python", "python", ".bat", "Phase ", "0.9.", "fenster-start", "SOURCES.md"):
                self.assertNotIn(word, text, (name, word))

    def test_the_names_of_buttons_and_tabs_are_those_of_the_window(self):
        """Number 31 of the audit."""
        keys = ("win.start", "win.stop", "win.guide", "win.tab.pads", "win.tab.jog", "win.tab.log", "win.tab.setup",
                "win.open_rekordbox", "win.autostart", "win.report.button", "win.pages.title", "win.pages.cycle",
                "win.pages.scroll", "win.jog.title", "win.jog.bend.title", "win.bridge.running",
                "setup.button.hercules_driver", "loopmidi.button", "setup.button.mapping", "setup.mapping.step1.button",
                "setup.mapping.step2.button", "setup.mapping.step4.button", "setup.button.rekordbox", "setup.path.automatic",
                "setup.path.use", "setup.path.remove", "setup.done", "tray.quit")
        for name, language in (("ANLEITUNG.html", de), ("GUIDE.html", en)):
            text = html.unescape(read(name))
            for key in keys:
                self.assertIn(language.TEXTS[key], text, (name, key))

    def test_every_link_inside_the_guides_leads_somewhere(self):
        for name in ("ANLEITUNG.html", "GUIDE.html"):
            text = read(name)
            ids = set(re.findall(r'id="([^"]+)"', text))
            for target in re.findall(r'href="#([^"]+)"', text):
                self.assertIn(target, ids, (name, target))
            for target in re.findall(r'href="([A-Za-z_]+\.html)"', text):
                self.assertTrue((ROOT / target).is_file(), (name, target))

    def test_every_picture_is_there_and_no_place_is_empty(self):
        used = set()
        for name, language in (("ANLEITUNG.html", "de"), ("GUIDE.html", "en")):
            text = read(name)
            figures = re.findall(r"<figure.*?</figure>", text, flags=re.S)
            self.assertGreater(len(figures), 10)
            for figure in figures:
                self.assertRegex(figure, r"<img |<svg ", name)
                self.assertRegex(figure, r"<figcaption>[^<]+</figcaption>", name)
                self.assertRegex(figure, r'(alt|aria-label)="[^"]+"', name)
            for source, width, height in re.findall(r'<img src="([^"]+)" width="(\d+)" height="(\d+)"', text):
                data = (ROOT / source).read_bytes()
                self.assertEqual((int(width), int(height)), struct.unpack(">II", data[16:24]), source)
                self.assertTrue(source.endswith(f"-{language}.png"), (name, source))
                used.add(Path(source).name)
        self.assertEqual({path.name for path in (ROOT / "docs" / "bilder").glob("*.png")}, used)

    def test_the_number_of_pad_groups_is_right(self):
        self.assertIn(f"{len(GROUP_BY_KEY)} Pad-Gruppen", read("ANLEITUNG.html"))
        self.assertIn(f"{len(GROUP_BY_KEY)} pad groups", read("GUIDE.html"))

    def test_readme_is_english_with_a_german_part_and_both_guides(self):
        text = read("README.md")
        self.assertRegex(text, r"\(https://\S+\.github\.io/\S+/GUIDE\.html\)")
        self.assertRegex(text, r"\(https://\S+\.github\.io/\S+/ANLEITUNG\.html\)")
        self.assertNotRegex(text, r"\]\((GUIDE|ANLEITUNG)\.html\)")            # GitHub would show the source text
        self.assertIn("## Deutsch", text)
        self.assertTrue((ROOT / "docs" / "TECHNIK.md").is_file())
