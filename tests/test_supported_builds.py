import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rekordjog500 import runtime_memory, supported_builds
from rekordjog500.beat_feedback import BeatFeedback, BeatGuide, BeatRing, DeckNumbers
from rekordjog500.beat_source import BeatSource
from rekordjog500.supported_builds import SUPPORTED_BUILDS, UnsupportedBuild, identify
from rekordjog500.rekordbox_folders import settings_directory

KNOWN = SUPPORTED_BUILDS[1]                 # 7.3.0, recognized by its hash
BY_VERSION = SUPPORTED_BUILDS[0]            # 7.2.14, recognized by its version number


class IdentifyTest(unittest.TestCase):
    def check(self, version, digest="0" * 64):
        hashed = []
        def read_hash(path):
            hashed.append(path)
            return digest
        return hashed, lambda: identify("rekordbox.exe", read_version=lambda path: version, read_hash=read_hash)

    def test_known_version_with_matching_hash_is_accepted(self):
        with mock.patch.object(supported_builds.Path, "stat", lambda self, **kw: mock.Mock(st_mtime_ns=1, st_size=2)):
            _, call = self.check(KNOWN.version, KNOWN.sha256)
            self.assertIs(call(), KNOWN)

    def test_7_2_14_is_accepted_by_its_version_number_whatever_the_file(self):
        """Decision of the user, 25.12.2026: everybody with 7.2.14 gets all extras."""
        with mock.patch.object(supported_builds.Path, "stat", lambda self, **kw: mock.Mock(st_mtime_ns=1, st_size=2)):
            hashed, call = self.check("7.2.14.0", "f" * 64)
            self.assertIs(call(), BY_VERSION)
            self.assertEqual(hashed, [])
            with self.assertRaises(UnsupportedBuild):
                self.check("7.2.13.0")[1]()

    def test_new_version_is_refused_with_a_clear_note_and_without_hashing(self):
        with mock.patch.object(supported_builds.Path, "stat", lambda self, **kw: mock.Mock(st_mtime_ns=1, st_size=2)):
            hashed, call = self.check("7.9.0.0")
            with self.assertRaises(UnsupportedBuild) as caught:
                call()
            self.assertEqual(caught.exception.notice,
                             "Rekordbox 7.9.0 works without a few extras: Ring, Guide and the track-end warning are off, "
                             "everything else works.")
            self.assertEqual(hashed, [])

    def test_unreadable_version_is_refused(self):
        with mock.patch.object(supported_builds.Path, "stat", lambda self, **kw: mock.Mock(st_mtime_ns=1, st_size=2)):
            _, call = self.check(None)
            with self.assertRaises(UnsupportedBuild) as caught:
                call()
            self.assertIn("cannot be read", caught.exception.notice)

    def test_same_version_but_other_file_is_refused(self):
        with mock.patch.object(supported_builds.Path, "stat", lambda self, **kw: mock.Mock(st_mtime_ns=1, st_size=2)):
            _, call = self.check(KNOWN.version, "f" * 64)
            with self.assertRaises(UnsupportedBuild):
                call()

    def test_missing_file_is_refused(self):
        with self.assertRaises(UnsupportedBuild):
            identify(Path(tempfile.gettempdir()) / "gibt-es-nicht" / "rekordbox.exe")

    def test_supported_versions_live_in_one_place_only(self):
        root = Path(supported_builds.__file__).parent
        for path in root.glob("*.py"):
            if path.name in ("supported_builds.py",):
                continue
            text = path.read_text(encoding="utf-8")
            for build in SUPPORTED_BUILDS:
                self.assertNotIn(build.sha256 or "no hash", text, path.name)
                for deck in build.deck_layout:
                    for chain in deck:
                        self.assertNotIn(f"{chain[0]:X}", text.upper(), path.name)

    def test_7_2_14_is_exactly_what_it_was_and_7_3_0_is_an_entry_of_its_own(self):
        """The rule of 24.12.2026: a new version is a new entry; the values of the others never change."""
        old, new = SUPPORTED_BUILDS
        self.assertEqual((old.version, old.sha256), ("7.2.14.0", None))
        self.assertEqual(old.deck_layout, (((0x5A840F8, 0x00, 0x2B0), (0x5BBB7B8, 0x08, 0x3F0)),
                                           ((0x5A840F8, 0x08, 0x2B0), (0x5BBB7B8, 0x10, 0x3F0))))
        self.assertEqual((new.version, len(new.sha256)), ("7.3.0.0", 64))
        with mock.patch.object(supported_builds.Path, "stat", lambda self, **kw: mock.Mock(st_mtime_ns=1, st_size=2)):
            self.assertIs(self.check(new.version, new.sha256)[1](), new)
            with self.assertRaises(UnsupportedBuild):
                self.check(new.version, "f" * 64)[1]()

    def test_every_build_is_read_through_its_own_layout(self):
        import struct

        for build in SUPPORTED_BUILDS:
            base, memory = 0x140000000, {}
            for deck, (transport, analysis) in enumerate(build.deck_layout):
                at, blocks = base, 0x10000000 * (deck + 1)
                for step, offset in enumerate(transport):
                    memory[at + offset] = struct.pack("<Q", at_next := blocks + 0x100000 * step if step else 0x20000000)
                    at = at_next
                memory[at + 0x130] = struct.pack("<q", 44100 * (deck + 3)) + bytes(0x68) + struct.pack("<f", 128. + deck)
                at = base
                for step, offset in enumerate(analysis):
                    memory[at + offset] = struct.pack("<Q", at_next := blocks + 0x5000000 + 0x100000 * step if step
                                                      else 0x28000000)
                    at = at_next
                memory[at] = f"C:/x/{deck}/ANLZ0000.DAT".encode().ljust(500, b"\0")
            for deck, layout in enumerate(build.deck_layout):
                got = runtime_memory.read_transport(lambda a, n: memory[a][:n], base, layout)
                self.assertEqual((got.sample, got.bpm, got.analysis_path),
                                 (44100 * (deck + 3), 128. + deck, Path(f"C:/x/{deck}/ANLZ0000.DAT")), build.version)

    def test_installed_build_if_present_is_recognised(self):
        exe = Path(r"C:/Program Files/rekordbox/rekordbox 7.2.14/rekordbox.exe")
        if not exe.is_file():
            self.skipTest("Rekordbox 7.2.14 not installed here")
        self.assertEqual(identify(exe).version, "7.2.14.0")


class NoMemoryAccessTest(unittest.TestCase):
    def process(self, identify_result):
        """A WindowsProcess without a real system: records every handle right and every memory read."""
        process = runtime_memory.WindowsProcess.__new__(runtime_memory.WindowsProcess)
        rights, reads = [], []
        entry = mock.Mock()
        entry.pid, entry.name = 4242, "rekordbox.exe"
        process.entries = lambda *args: [entry]
        process.process_entries = ()
        process.open = lambda access, inherit, pid: rights.append(access) or 77
        process.close = lambda handle: True

        def image(handle, flags, name, size):
            name.value = r"C:\Fake\rekordbox.exe"
            return True

        process.image = image
        process.read_memory = lambda *args: reads.append(args) or True
        process.handle = None
        patch = mock.patch.object(runtime_memory, "identify", identify_result)
        return process, rights, reads, patch

    def test_unknown_version_opens_no_read_handle_and_reads_nothing(self):
        def refuse(path):
            raise UnsupportedBuild("7.9.0.0")

        process, rights, reads, patch = self.process(refuse)
        with patch, self.assertRaises(UnsupportedBuild):
            process.__enter__()
        self.assertEqual(rights, [runtime_memory.PROCESS_QUERY_LIMITED_INFORMATION])
        self.assertFalse(any(right & runtime_memory.PROCESS_VM_READ for right in rights))
        self.assertEqual(reads, [])
        with self.assertRaises(UnsupportedBuild):       # a failed enter also leaves nothing behind
            with patch:
                process.__enter__()

    def test_supported_version_gets_its_read_handle_only_after_the_check(self):
        order = []
        def accept(path):
            order.append("check")
            return KNOWN

        process, rights, reads, patch = self.process(accept)
        process.open = lambda access, inherit, pid: order.append(access) or 77
        process.main_module = lambda exe: mock.Mock(base=0x140000000, image_size=0x7000000)
        with patch:
            process.__enter__()
        self.assertEqual(order, [runtime_memory.PROCESS_QUERY_LIMITED_INFORMATION, "check",
                                 runtime_memory.PROCESS_VM_READ | runtime_memory.PROCESS_QUERY_INFORMATION])
        self.assertIs(process.build, KNOWN)


    def test_a_file_that_is_built_differently_goes_on_without_the_extras(self):
        """The version number is right, but the areas do not exist: treated like an unknown version, nothing is read."""
        process, rights, reads, patch = self.process(lambda path: BY_VERSION)
        process.main_module = lambda exe: mock.Mock(base=0x140000000, image_size=0x100000)
        with patch, self.assertRaises(UnsupportedBuild):
            process.__enter__()
        self.assertEqual(reads, [])
        self.assertIsNone(process.handle)


class BeatSourceVersionTest(unittest.TestCase):
    def test_note_once_then_follow_version_changes_while_running(self):
        messages = []
        steps = []

        class Fake:
            def __init__(self, outcome):
                self.outcome = outcome

            def __enter__(self):
                steps.append(self.outcome)
                if self.outcome == "7.9.0":
                    raise UnsupportedBuild("7.9.0.0")
                if self.outcome == "closed":
                    raise OSError("Genau eine laufende Rekordbox-Instanz erwartet. Gefunden: 0.")
                source.stop.set()
                return self

            def __exit__(self, *args):
                pass

        outcomes = iter(["7.9.0", "7.9.0", "7.9.0", "closed", "7.9.0", "7.2.14"])
        source = BeatSource(opener=lambda: Fake(next(outcomes)), grids=mock.Mock(),
                            report=messages.append)
        with mock.patch("rekordjog500.beat_source.UNSUPPORTED_RETRY_S", .01), \
                mock.patch("rekordjog500.beat_source.RETRY_S", .01), \
                mock.patch("rekordjog500.beat_source.read_pair", create=True), \
                mock.patch("rekordjog500.runtime_memory.read_pair", side_effect=lambda process: source.stop.set() or ([], 0, 0)):
            source.run()
        notes = [text for text in messages if "works without a few extras" in text]
        self.assertEqual(len(notes), 2, messages)       # once per unsupported start, not per retry
        self.assertTrue(all(text.startswith("Rekordbox 7.9.0 works without a few extras") for text in notes))
        self.assertEqual(messages[-1], "connected")     # the supported build is taken up again
        self.assertIsNone(source.state(0))


class DarkWhenUnsupportedTest(unittest.TestCase):
    class Nothing:
        def state(self, deck, now=None):
            return None

    class Flags:
        def deck(self):
            return None

    def test_no_pulse_no_guide_lamp_and_numbers_follow_midi_only(self):
        sent = []
        ring = BeatRing("hercules")
        numbers = DeckNumbers()
        feedback = BeatFeedback(self.Nothing(), self.Flags(), sent.append, ring=ring, guide=BeatGuide(), numbers=numbers)
        feedback.ring_sent = ring.red                  # a pulse was lit when the build turned out unknown
        feedback.guide_sent[(0x91, 0x1C)] = 127        # and a guide lamp too
        numbers.set_on_air(0, 4)
        numbers.set_loaded(0, True)
        for step in range(5):
            feedback.tick(.01 * step)
        self.assertIn(ring.blue, sent)                 # ring back to its quiet idle state, no pulses
        self.assertNotIn(ring.red, sent)
        self.assertIn((0x91, 0x1C, 0), sent)           # the stale guide lamp went out
        self.assertFalse([p for p in sent if len(p) == 3 and p[1] in range(0x1C, 0x30) and p[2]])
        self.assertIn((0x91, 0x30, 127), sent)         # On Air + loaded (MIDI) still light the number
        self.assertNotIn((0x92, 0x30, 127), sent)


class PadMetadataVersionTest(unittest.TestCase):
    def test_unknown_build_keeps_the_sampler_colors_and_reads_no_track(self):
        """Sampler LEDs with an unknown version (24.12.2026): their colors need only the files, not the memory."""
        from threading import Event, Thread
        from rekordjog500 import pad_metadata

        class Refuses:
            def __enter__(self):
                raise UnsupportedBuild("7.9.0.0")

            def __exit__(self, *args):
                pass

        class Library:
            def __init__(self, path):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def refresh(self):
                pass

            def cue_rows(self, path):
                raise AssertionError("no track is known")

        reports, applied = [], []
        stop = Event()
        with mock.patch("rekordjog500.runtime_memory.WindowsProcess", Refuses), \
                mock.patch.object(pad_metadata, "SnapshotLibrary", Library), \
                mock.patch.object(pad_metadata, "stored_colors_unavailable", lambda: None), \
                mock.patch.object(pad_metadata, "UNSUPPORTED_RETRY_S", .02), \
                mock.patch.object(pad_metadata, "fx_colors", lambda path: {}), \
                mock.patch.object(pad_metadata, "read_preferences", lambda path: {}), \
                mock.patch.object(pad_metadata, "library_path", lambda: Path("x")), \
                mock.patch.object(pad_metadata, "sampler_slots", lambda *args: ({0: "1"}, 0)), \
                mock.patch.object(pad_metadata, "sampler_colors", lambda *args: {0: {0: 0x1C}, 1: {}}), \
                mock.patch.dict("os.environ", {"APPDATA": tempfile.gettempdir()}):
            thread = Thread(target=pad_metadata.watch_metadata, args=(
                stop, lambda: (0, 0), lambda *args: applied.append(args), reports.append, None))
            thread.start()
            stop.wait(.6)
            stop.set()
            thread.join(3)
        self.assertEqual(len([r for r in reports if "7.9.0" in r]), 1, reports)
        self.assertIn((0, 3, {0: 0x1C}, None), applied)
        self.assertEqual([args for args in applied if args[1] in (0, 8) and args[2]], [])     # no Hot Cue color
        after = applied[next(i for i, args in enumerate(applied) if args[1] == 3 and args[2]):]
        self.assertTrue(all(args[2] for args in after if args[:2] == (0, 3)))                 # steady, never dark again


class DeckNumberWithoutMemoryTest(unittest.TestCase):
    """24.12.2026: with 7.3.0 the deck numbers stayed dark: a pause was only ever ended by the memory reader."""

    def setUp(self):
        self.numbers = DeckNumbers()
        self.numbers.set_on_air(0, 4)
        self.numbers.set_loaded(0, True)

    def lit(self, now):
        return self.numbers.wanted([None, None], now, memory=False)[0]

    def test_blinking_play_lamp_is_pause_steady_is_playing(self):
        now = 10.
        for _ in range(6):                             # pause: 0.52 s on, 0.52 s off, one long phase of 0.76 s
            for on, length in ((True, .52), (False, .52), (True, .76), (False, .5)):
                self.numbers.set_play_led(0, on)
                for step in range(int(length * 200)):
                    self.assertFalse(self.lit(now + step / 200))
                now += length
        self.numbers.set_play_led(0, True)             # playing
        self.assertFalse(self.lit(now))
        self.assertTrue(self.lit(now + 1))
        self.numbers.set_play_led(0, True)
        self.assertTrue(self.lit(now + 60))
        self.numbers.set_play_led(0, False)            # pause: dark at once
        self.assertFalse(self.lit(now + 60.01))

    def test_on_air_and_a_track_are_needed_too(self):
        self.numbers.set_play_led(0, True)
        self.lit(0.)
        self.assertTrue(self.lit(2.))
        self.numbers.set_on_air(0, 0)
        self.assertFalse(self.lit(3.))
        self.numbers.set_on_air(0, 4)
        self.numbers.set_loaded(0, False)
        self.assertFalse(self.lit(4.))
        self.assertIsNone(self.numbers.wanted([None, None], 5., memory=False)[1])


class FolderSearchTest(unittest.TestCase):
    def test_other_data_folder_names_are_found_and_nothing_is_created(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "AlphaTheta" / "rekordbox7" / "MidiMappings").mkdir(parents=True)
            with mock.patch.dict("os.environ", {"APPDATA": folder}):
                self.assertEqual(settings_directory("MidiMappings"), Path(folder) / "AlphaTheta" / "rekordbox7")
            with tempfile.TemporaryDirectory() as empty, mock.patch.dict("os.environ", {"APPDATA": empty}):
                self.assertEqual(settings_directory("MidiMappings"), Path(empty) / "Pioneer" / "rekordbox6")
                self.assertEqual(list(Path(empty).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
