"""The memory recording of the references: made during a device test, from both supported layouts, without any path."""
import csv
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "referenz")]

import werkzeug
from rekordjog500 import memory_sample
from rekordjog500.beat_source import BeatSource
from rekordjog500.memory_sample import MemorySampler, wanted
from rekordjog500.runtime_analysis import BeatGrid
from rekordjog500.runtime_memory import read_pair
from rekordjog500.supported_builds import SUPPORTED_BUILDS, short_version

BASE = 0x7FF600000000
SECRET = "C:/Users/maxi/Geheim/{}/ANLZ0000.DAT"
GRID = BeatGrid(tuple(range(0, 400_000, 430)), tuple(n % 4 + 1 for n in range(931)), (14000,) * 931)


class FakeRekordbox:
    """The pointers of one version, both decks playing."""

    def __init__(self, build):
        self.build, self.base, self.memory, self.now = build, BASE, {}, 0.
        self.roots, free = [], 0x20000000000
        for number, layout in enumerate(build.deck_layout):
            for part, chain in enumerate(layout):
                at = BASE
                for offset in chain:
                    if at + offset not in self.memory:           # chains can share their beginning
                        free += 0x10000
                        self.memory[at + offset] = struct.pack("<Q", free)
                    at, = struct.unpack("<Q", self.memory[at + offset])
                if part:
                    self.memory[at] = SECRET.format(number).encode().ljust(500, b"\0")
                else:
                    self.roots.append(at + 0x130)

    def ensure_alive(self):
        pass

    def read(self, address, size):
        if address in self.roots:
            deck = self.roots.index(address)
            block = bytearray(0x74)
            struct.pack_into("<q", block, 0, int((30 + 20 * deck + self.now) * 44100))
            struct.pack_into("<f", block, 0x70, 140.)
            return bytes(block)
        if address not in self.memory:
            raise OSError("nothing here")
        return self.memory[address][:size]


class Grids:
    def get(self, path, _reader):
        return GRID if path is not None else None


class MemorySampleTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for build in SUPPORTED_BUILDS:
            (self.folder / short_version(build.version)).mkdir()

    def record(self, build, *, running=lambda: True, seconds=22.):
        process, marks = FakeRekordbox(build), []
        sampler = MemorySampler(marks.append, folder=self.folder, clock=lambda: process.now)
        while process.now < seconds:
            expected = read_pair(process)[0]
            self.assertEqual(sampler.read(process, running, Grids())[0], expected)      # the bridge gets the same as ever
            process.now += .01
        return sampler, marks

    def test_both_versions_give_a_recording_that_plays_back(self):
        for build in SUPPORTED_BUILDS:
            version = short_version(build.version)
            _sampler, marks = self.record(build)
            log = self.folder / "log.csv"
            with log.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                for mark in marks:
                    writer.writerow(("0", "memory_sample", "", "", "", "", "", mark))
            data = werkzeug.cut_memory(log)
            self.assertEqual((data["version"], len(data["grids"])), (version, 2))
            answer = werkzeug.play_memory(version, data)
            self.assertGreater(len(answer["read"]), 350)
            for at, *decks in answer["read"]:
                for deck, (sample, bpm, track) in enumerate(decks):
                    self.assertAlmostEqual(sample / 44100, 30 + 20 * deck + at, delta=.002)
                    self.assertEqual((bpm, track), (140., str(deck + 1)))
            self.assertTrue([light for light in answer["lights"] if light[1:3] == [0x90, 4] and light[3]], "browser ring")

    def test_no_path_gets_into_the_log(self):
        _sampler, marks = self.record(SUPPORTED_BUILDS[0], seconds=1)
        import base64

        for mark in marks:
            part = json.loads(mark)
            texts = [mark, *(base64.b64decode(value).decode("latin-1") for value in part.get("reads", {}).values())]
            for word in ("maxi", "Geheim", "Users"):
                self.assertFalse([text for text in texts if word in text])

    def test_it_waits_for_both_decks_and_happens_once(self):
        self.assertEqual(self.record(SUPPORTED_BUILDS[1], running=lambda: False, seconds=1)[1], [])
        sampler, marks = self.record(SUPPORTED_BUILDS[1])
        self.assertEqual(json.loads(marks[-1]), {"end": 1})
        count = len(marks)
        sampler.reset()                                    # Rekordbox restarted: this version is done
        process = FakeRekordbox(SUPPORTED_BUILDS[1])
        process.now = 100.
        sampler.read(process, lambda: True, Grids())
        self.assertEqual(len(marks), count)

    def test_only_while_the_recording_is_missing(self):
        self.assertTrue(wanted("7.3.0", self.folder))
        (self.folder / "7.3.0" / "speicher.json.gz").write_bytes(b"")
        self.assertFalse(wanted("7.3.0", self.folder))
        self.assertFalse(wanted("9.9.9", self.folder))                 # another version
        self.assertFalse(wanted("7.3.0", self.folder / "nowhere"))     # a copy without the tests: other users
        self.assertEqual(self.record(SUPPORTED_BUILDS[1])[1], [])

    def test_a_failure_never_reaches_the_bridge(self):
        class Broken:
            def get(self, *_):
                raise RuntimeError("no grid")

        process, marks = FakeRekordbox(SUPPORTED_BUILDS[0]), []
        sampler = MemorySampler(marks.append, folder=self.folder, clock=lambda: 1.)
        self.assertEqual(sampler.read(process, lambda: True, Broken())[0], read_pair(process)[0])
        self.assertEqual(json.loads(marks[-1]), {"failed": "RuntimeError"})

    def test_the_beat_source_uses_it(self):
        process, seen = FakeRekordbox(SUPPORTED_BUILDS[0]), []

        class Sampler:
            def reset(self):
                seen.append("reset")

            def read(self, taken, running, grids):
                seen.append((taken is process, running(), grids is source.grids))
                source.stop.set()
                return read_pair(taken)

        class Opener:
            def __enter__(self):
                return process

            def __exit__(self, *_):
                pass

        source = BeatSource(opener=Opener, grids=Grids(), sampler=Sampler())
        source.run()
        self.assertEqual(seen, ["reset", (True, False, True)])

    def test_one_reading_is_quick(self):
        _sampler, marks = self.record(SUPPORTED_BUILDS[0], seconds=.01)
        process = FakeRekordbox(SUPPORTED_BUILDS[0])
        sampler = MemorySampler(marks.append, folder=self.folder, clock=lambda: process.now)
        times = []
        for _ in range(200):
            process.now += .05
            start = perf_counter()
            sampler.read(process, lambda: True, Grids())
            times.append(perf_counter() - start)
        self.assertLess(sorted(times)[100], .001)


if __name__ == "__main__":
    unittest.main()
