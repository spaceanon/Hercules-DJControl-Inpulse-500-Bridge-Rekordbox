"""Which pad page Rekordbox shows, read from its own settings files. Read only: nothing is ever written there.

Known values (Rekordbox 7.2.14, user's logs of 23.12.2026):

* Beat Jump: `BeatJumpPageDeck1..4` in rekordbox3.settings, counted from 1. Rekordbox writes the file in the same second
  as the last page press (two sessions: last press 09:18:48 and 09:40:17, file time the same, values 7/7 and 6/6 as sent).
* Sampler: `visibleBankL` in SamplerSettings1.xml, counted from 0, one bank for both decks, written about 3 s later.
* Keyboard and Key Shift: no value found, the bridge counts by itself.

A thread looks at the files (never the jog loop) and keeps the values; PadCommands asks for them with `page()`.
"""

import re
from threading import Event, Thread

from .rekordbox_folders import settings_directory

WATCH_S = .25
SETTINGS_FILE, SAMPLER_FILE = "rekordbox3.settings", "SamplerSettings1.xml"
BEAT_JUMP, SAMPLER = "beat_jump", "sampler"
# How long after the bridge's own last page press the file may still be behind.
SETTLE_S = {BEAT_JUMP: 2., SAMPLER: 5.}
BEAT_JUMP_VALUE = re.compile(r'<VALUE\s+name="BeatJumpPageDeck([12])"\s+val="(\d+)"')
SAMPLER_VALUE = re.compile(r'<VALUE\s+name="visibleBankL"\s+val="(\d+)"')


def beat_jump_pages(text):
    """{deck: page index from 0}"""
    return {int(deck) - 1: int(value) - 1 for deck, value in BEAT_JUMP_VALUE.findall(text) if 1 <= int(value) <= 9}


def sampler_pages(text):
    found = SAMPLER_VALUE.search(text)               # the first one is the bank on the screen
    return {deck: int(found[1]) for deck in (0, 1)} if found and int(found[1]) <= 3 else {}


class PageFile:
    FILES = ((SETTINGS_FILE, BEAT_JUMP, beat_jump_pages), (SAMPLER_FILE, SAMPLER, sampler_pages))

    def __init__(self, directory=None):
        self.directory = directory
        self.known = {}                 # key -> (revision of the file, {deck: page index})
        self.stop = Event()
        self.thread = None

    def folder(self):
        return self.directory if self.directory is not None else settings_directory(SETTINGS_FILE)

    def check(self):
        """Read the files that changed. A file that cannot be read (or is just being written) is tried again."""
        folder = self.folder()
        for name, key, parse in self.FILES:
            try:
                info = (folder / name).stat()
                revision = info.st_mtime_ns, info.st_size
                if key in self.known and self.known[key][0] == revision:
                    continue
                pages = parse((folder / name).read_text(encoding="utf-8", errors="replace"))
            except (OSError, TypeError):
                self.known.pop(key, None)
                continue
            if pages:
                self.known[key] = revision, pages
            else:
                self.known.pop(key, None)

    def page(self, key, deck):
        """(revision, page index from 0) or None when Rekordbox's file does not tell."""
        known = self.known.get(key)
        return None if known is None or deck not in known[1] else (known[0], known[1][deck])

    def start(self):
        self.check()
        self.thread = Thread(target=self.watch, name="Rekordbox pad pages", daemon=True)
        self.thread.start()

    def watch(self):
        while not self.stop.wait(WATCH_S):
            self.check()

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=2)
