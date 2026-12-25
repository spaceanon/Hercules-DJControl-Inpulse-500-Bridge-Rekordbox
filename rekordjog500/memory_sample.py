"""Twenty seconds of what the bridge reads from Rekordbox, into the log of a normal device test.

The reference recordings (tests/referenz) need the raw bytes of both decks once per Rekordbox version. Rekordbox is not
started for that: while the user plays both decks, the thread that reads the positions writes a few of its readings to
the log as `memory_sample`. Only in the project folder, and only while the recording of this version is missing.
Music paths never get into the log: they are replaced by a neutral one before anything is written.
"""

import base64
import json
from pathlib import Path
from time import perf_counter

from .runtime_memory import read_pair
from .supported_builds import short_version

REFERENCE = Path(__file__).resolve().parent.parent / "tests" / "referenz"
LENGTH_S = 20.
EVERY_S = .05
PATH_BYTES = 500                    # runtime_memory._track_path reads the path of the analysis file with this size


def wanted(version, folder=REFERENCE):
    folder = Path(folder) / version
    return folder.is_dir() and not (folder / "speicher.json.gz").is_file()


class Tap:
    """Looks like the process to `read_pair`; remembers what was read, addresses relative to the program."""

    def __init__(self, process):
        self.process, self.base, self.build = process, process.base, process.build
        self.ensure_alive = process.ensure_alive
        self.reads = {}

    def read(self, address, size):
        data = self.process.read(address, size)
        self.reads[address - self.base] = data
        return data


class MemorySampler:
    def __init__(self, mark, *, folder=REFERENCE, clock=perf_counter):
        self.mark, self.folder, self.clock = mark, folder, clock
        self.done = set()           # versions recorded or not wanted in this run
        self.reset()

    def reset(self):
        self.started = self.last = None
        self.sent = {}              # the log only gets what changed since the reading before
        self.tracks = {}

    def read(self, process, running, grids):
        """`read_pair`, now and then with a copy for the log. `running`: do both decks play? `grids`: the cached beat grids."""
        version = short_version(process.build.version)
        now = self.clock()
        if version in self.done or self.started is None and not running() or self.last is not None and now - self.last < EVERY_S:
            return read_pair(process)
        if self.started is None:
            if not wanted(version, self.folder):
                self.done.add(version)
                return read_pair(process)
            self.reset()
            self.started = now
            self.mark(json.dumps({"version": version, "base": process.base}, separators=(",", ":")))
        self.last = now
        tap = Tap(process)
        result = read_pair(tap)
        try:
            self.write(now - self.started, tap.reads, result[0], grids)
            if now - self.started >= LENGTH_S:
                self.done.add(version)
                self.mark('{"end":1}')
        except Exception as error:              # a recording is never worth the ring, the guide or the deck numbers
            self.done.add(version)
            self.mark(json.dumps({"failed": type(error).__name__}))
        return result

    def write(self, at, reads, decks, grids):
        changed = {}
        for address, data in reads.items():
            if len(data) == PATH_BYTES:
                data = self.neutral(data, decks, grids)
            if self.sent.get(address) != data:
                self.sent[address] = data
                changed[address] = base64.b64encode(data).decode()
        self.mark(json.dumps({"at": round(at, 4), "reads": changed}, separators=(",", ":")))

    def neutral(self, data, decks, grids):
        """The path of the analysis file as a number; its beat grid (times only) goes to the log once."""
        from .runtime_analysis import read_grid

        text = data[:max(data.find(b"\0"), 0)]
        if not text:
            return b"\0"
        if text not in self.tracks:
            name = str(len(self.tracks) + 1)
            path = next((deck.analysis_path for deck in decks if deck.analysis_path is not None
                         and str(deck.analysis_path).encode() == text.replace(b"/", b"\\")), None)
            if path is None:
                return b"\0"                    # changed while it was read: the next reading has it
            self.tracks[text] = name
            grid = grids.get(path, read_grid)
            self.mark(json.dumps({"track": name, "grid": None if grid is None else [grid.times_ms, grid.numbers, grid.tempos]},
                                 separators=(",", ":")))
        return f"C:/Referenz/{self.tracks[text]}/ANLZ0000.DAT".encode() + b"\0"
