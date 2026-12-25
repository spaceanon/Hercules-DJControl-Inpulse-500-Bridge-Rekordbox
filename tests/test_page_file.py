"""The pad pages Rekordbox writes into its own files are only read (values as in the user's files, 23.12.2026)."""
import tempfile
import unittest
from pathlib import Path

from rekordjog500.page_file import SAMPLER_FILE, SETTINGS_FILE, PageFile

SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<PROPERTIES>
  <VALUE name="WaveControlPage" val="1"/>
  <VALUE name="BeatJumpPageDeck1" val="6"/>
  <VALUE name="BeatJumpPageDeck2" val="9"/>
  <VALUE name="BeatJumpPageDeck3" val="5"/>
</PROPERTIES>"""
SAMPLER = """<PROPERTIES><VALUE name="visibleBankL" val="2"/>
<VALUE name="SamplerSet"><SamplerSet><VALUE name="visibleBankL" val="0"/></SamplerSet></VALUE></PROPERTIES>"""


class PageFileTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.pages = PageFile(self.folder)

    def page(self, key, deck):
        told = self.pages.page(key, deck)
        return None if told is None else told[1]

    def test_beat_jump_counts_from_1_in_the_file_and_the_sampler_from_0_for_both_decks(self):
        (self.folder / SETTINGS_FILE).write_text(SETTINGS, encoding="utf-8")
        (self.folder / SAMPLER_FILE).write_text(SAMPLER, encoding="utf-8")
        self.pages.check()
        self.assertEqual([self.page("beat_jump", deck) for deck in (0, 1)], [5, 8])
        self.assertEqual([self.page("sampler", deck) for deck in (0, 1)], [2, 2])
        self.assertIsNone(self.page("keyboard", 0))
        self.assertEqual((self.folder / SETTINGS_FILE).read_text(encoding="utf-8"), SETTINGS)

    def test_a_change_is_seen_and_has_a_new_revision(self):
        path = self.folder / SETTINGS_FILE
        path.write_text(SETTINGS, encoding="utf-8")
        self.pages.check()
        before = self.pages.page("beat_jump", 0)[0]
        path.write_text(SETTINGS.replace('Deck1" val="6"', 'Deck1" val="7" '), encoding="utf-8")
        self.pages.check()
        self.assertEqual(self.page("beat_jump", 0), 6)
        self.assertNotEqual(self.pages.page("beat_jump", 0)[0], before)

    def test_missing_empty_or_strange_files_tell_nothing(self):
        self.pages.check()
        self.assertIsNone(self.page("beat_jump", 0))
        for text in ("", "<PROPERTIES>", SETTINGS.replace('val="6"', 'val="77"')):
            (self.folder / SETTINGS_FILE).write_text(text, encoding="utf-8")
            self.pages.check()
            self.assertIsNone(self.page("beat_jump", 0), text[:20])

    def test_the_thread_stops(self):
        self.pages.start()
        self.pages.close()
        self.assertFalse(self.pages.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
