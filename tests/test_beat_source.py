import struct
import tempfile
import unittest
from pathlib import Path
from queue import Full

from rekordjog500 import browser_led_probe
from rekordjog500.beat_feedback import BeatFeedback, BeatRing
from rekordjog500.beat_source import BeatSource, BeatState, DeckTracker, MasterFlags
from rekordjog500.effects_mapping import BROWSER_RED
from rekordjog500.runtime_probe import AnalysisCache
from rekordjog500.runtime_analysis import BeatGrid, read_grid, read_length
from rekordjog500.runtime_memory import SAMPLE_RATE, Transport


def grid(beats=64, interval=500, first=100, number=1):
    times = tuple(first + i * interval for i in range(beats))
    return BeatGrid(times, tuple((number - 1 + i) % 4 + 1 for i in range(beats)), (12000,) * beats)


def play(tracker, track_grid, start, rate, seconds, step=.01, *, t0=0., path=Path("C:/a/ANLZ0000.DAT"), bpm=120.):
    now = t0
    while now <= t0 + seconds + 1e-9:
        sample = round((start + rate * (now - t0)) * SAMPLE_RATE)
        tracker.update(path, track_grid, sample, bpm, now)
        now += step
    return now - step


class FakeGrids:
    def __init__(self, value):
        self.value = value

    def get(self, path, reader):
        return self.value if path else None


class GridTest(unittest.TestCase):
    def test_locate_gives_beat_number_phase_and_extends_before_and_after(self):
        g = grid(number=3)
        self.assertEqual(g.locate(100 + 250), (3, .5, 500))
        self.assertEqual(g.locate(100 + 500), (4, 0, 500))
        self.assertEqual(g.locate(100 + 1500), (2, 0, 500))
        number, phase, interval = g.locate(100 - 250)   # half a beat before the first beat
        self.assertEqual((number, interval), (2, 500))
        self.assertAlmostEqual(phase, .5)
        number, phase, _ = g.locate(100 + 63 * 500 + 1250)
        self.assertEqual(number, (g.numbers[-1] - 1 + 2) % 4 + 1)
        self.assertAlmostEqual(phase, .5)

    def test_unsafe_numbers_give_no_position(self):
        self.assertIsNone(BeatGrid((0, 500, 1000), (1, 2, 5)).locate(100))
        self.assertIsNone(BeatGrid((0, 500, 1000)).locate(100))
        self.assertIsNone(BeatGrid((0,), (1,)).locate(100))

    def test_read_grid_keeps_beat_numbers(self):
        def tag(kind, header, body):
            return struct.pack(">4sII", kind, 12 + len(header), 12 + len(header) + len(body)) + header + body

        ticks = b"".join(struct.pack(">HHI", n, 12000, ms) for n, ms in ((3, 0), (4, 500), (1, 1000)))
        content = tag(b"PQTZ", struct.pack(">III", 0, 0x80000, 3), ticks)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ANLZ0000.DAT"
            path.write_bytes(tag(b"PMAI", bytes(16), content))
            loaded = read_grid(path)
        self.assertEqual(loaded.numbers, (3, 4, 1))
        self.assertEqual(loaded.locate(750), (4, .5, 500))


def waveform_file(folder, entries, pwv5=None, trailing=0):
    def tag(kind, header, body):
        return struct.pack(">4sII", kind, 12 + len(header), 12 + len(header) + len(body)) + header + body

    def wave(kind, count, entry_bytes):
        return tag(kind, struct.pack(">III", entry_bytes, count, 0x960000), bytes(count * entry_bytes + trailing))

    content = wave(b"PWV3", entries, 1) + wave(b"PWV5", entries if pwv5 is None else pwv5, 2)
    path = Path(folder) / "ANLZ0000.EXT"
    path.write_bytes(tag(b"PMAI", bytes(16), content))
    return path


class TrackLengthTest(unittest.TestCase):
    def test_length_is_the_detail_waveform_at_150_entries_per_second(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertAlmostEqual(read_length(waveform_file(folder, 51178)), 341.1866, places=3)

    def test_inconsistent_or_implausible_waveforms_give_no_length(self):
        with tempfile.TemporaryDirectory() as folder:
            for entries, pwv5, trailing in ((51178, 51000, 0), (51178, None, 3), (100, None, 0), (0, None, 0)):
                with self.assertRaises(ValueError, msg=(entries, pwv5, trailing)):
                    read_length(waveform_file(folder, entries, pwv5, trailing))

    def test_a_file_without_detail_waveform_gives_no_length(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ANLZ0000.EXT"
            path.write_bytes(struct.pack(">4sII", b"PMAI", 28, 28) + bytes(16))
            with self.assertRaises(ValueError):
                read_length(path)

    def test_source_gives_the_length_but_rejects_one_shorter_than_the_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            waveform_file(folder, 150 * 60)
            dat = Path(folder) / "ANLZ0000.DAT"
            for beats, expected in ((64, 60.), (200, None)):       # 200 beats of .5 s = 100 s > 60 s
                source = BeatSource(grids=FakeGrids(grid(beats)), lengths=AnalysisCache(), clock=lambda: 1.)
                self.assertEqual(source._length(dat, grid(beats)), expected)
            self.assertIsNone(BeatSource(grids=FakeGrids(grid()), clock=lambda: 1.)._length(None, grid()))


class DeckTrackerTest(unittest.TestCase):
    def test_steady_play_is_extrapolated_between_reads(self):
        tracker, g = DeckTracker(), grid()
        end = play(tracker, g, 10.1, 1., 1.)       # position 10.1 s is exactly on a beat
        state = tracker.state(end + .004)
        self.assertTrue(state.running)
        self.assertAlmostEqual(state.rate, 1, places=2)
        self.assertAlmostEqual(state.beat_s, .5, places=2)
        position = 10.1 + (end + .004)
        expected_phase = ((position * 1000 - 100) % 500) / 500
        self.assertEqual(state.number, int((position * 1000 - 100) // 500) % 4 + 1)
        self.assertAlmostEqual(state.phase, expected_phase, delta=.02)

    def test_chunky_position_does_not_make_the_phase_jitter(self):
        tracker, g = DeckTracker(), grid()
        now = 0.
        while now < 1.5:
            position = 5.1 + now
            chunked = int(position / .02) * .02          # position only advances in 20 ms steps
            tracker.update(Path("C:/a/ANLZ0000.DAT"), g, round(chunked * SAMPLE_RATE), 120., now)
            now += .01
        state = tracker.state(now - .01)
        expected = ((5.1 + now - .01) * 1000 - 100) % 500 / 500
        self.assertAlmostEqual(state.phase, expected, delta=.04)

    def test_jump_resyncs_at_once_and_keeps_speed(self):
        tracker, g = DeckTracker(), grid()
        end = play(tracker, g, 2.1, 1., 1.)
        before = tracker.resyncs
        tracker.update(Path("C:/a/ANLZ0000.DAT"), g, round(20.2 * SAMPLE_RATE), 120., end + .01)
        self.assertEqual(tracker.resyncs, before + 1)
        state = tracker.state(end + .01)
        self.assertAlmostEqual(state.position_s, 20.2, places=3)
        self.assertEqual(state.number, ((20200 - 100) // 500) % 4 + 1)
        self.assertAlmostEqual(state.rate, 1, places=1)

    def test_stopped_deck_does_not_run_and_restart_is_detected(self):
        tracker, g = DeckTracker(), grid()
        end = play(tracker, g, 3.1, 1., .5)
        for step in range(1, 40):
            tracker.update(Path("C:/a/ANLZ0000.DAT"), g, round(3.6 * SAMPLE_RATE), 120., end + step * .01)
        state = tracker.state(end + .4)
        self.assertFalse(state.running)
        self.assertIsNone(state.beat_s)
        end = end + .4
        for step in range(1, 30):
            tracker.update(Path("C:/a/ANLZ0000.DAT"), g, round((3.6 + step * .01) * SAMPLE_RATE), 120., end + step * .01)
        self.assertTrue(tracker.state(end + .3).running)

    def test_tempo_change_is_followed(self):
        tracker, g = DeckTracker(), grid()
        end = play(tracker, g, 2., 1., 1.)
        play(tracker, g, 3., 1.08, 1., t0=end + .01, bpm=129.6)
        state = tracker.state(end + 1.01)
        self.assertAlmostEqual(state.rate, 1.08, places=2)
        self.assertAlmostEqual(state.beat_s, .5 / 1.08, places=2)

    def test_missing_or_new_data_removes_the_state(self):
        tracker, g = DeckTracker(), grid()
        end = play(tracker, g, 2., 1., .5)
        self.assertIsNone(tracker.state(end + 1))           # reads stopped: stale
        tracker.update(Path("C:/a/ANLZ0000.DAT"), g, None, 120., end + .01)
        self.assertIsNone(tracker.state(end + .01))
        end = play(tracker, g, 2., 1., .5, t0=end + .02)
        tracker.update(Path("C:/b/ANLZ0000.DAT"), None, None, 120., end + .01)
        self.assertIsNone(tracker.state(end + .01))
        # No beat grid: position and tempo stay, the beat fields are empty.
        tracker.update(Path("C:/b/ANLZ0000.DAT"), None, 44100, 120., end + .02)
        state = tracker.state(end + .02)
        self.assertEqual((state.number, state.phase, state.beat_s, state.bpm), (None, None, None, 120.))


class MasterFlagsTest(unittest.TestCase):
    def test_latest_master_wins_and_off_clears(self):
        flags = MasterFlags()
        self.assertIsNone(flags.deck())
        flags.receive((0x90, 0x5C, 127))
        flags.receive((0x91, 0x5C, 127))
        self.assertEqual(flags.deck(), 1)
        flags.receive((0x91, 0x5C, 0))
        self.assertEqual(flags.deck(), 0)
        flags.receive((0x80, 0x5C, 0))
        self.assertIsNone(flags.deck())
        flags.receive((0x92, 0x5C, 127))
        flags.receive((0x90, 0x5D, 127))
        self.assertIsNone(flags.deck())


class BeatSourceTest(unittest.TestCase):
    def test_ingest_builds_states_for_both_decks(self):
        source = BeatSource(grids=FakeGrids(grid()), clock=lambda: 1.)
        path = Path("C:/a/ANLZ0000.DAT")
        for step in range(30):
            now = step * .01
            source.ingest([Transport(120., round((2.1 + now) * SAMPLE_RATE), path),
                           Transport(None, None, None)], now)
        self.assertTrue(source.state(0, .29).running)
        self.assertIsNone(source.state(1, .29))

    def test_unknown_build_keeps_functions_off_and_reports_once(self):
        messages = []

        class Refuses:
            def __enter__(self):
                raise ValueError("Unbekannter Rekordbox-Build.")

            def __exit__(self, *_):
                pass

        source = BeatSource(opener=Refuses, grids=FakeGrids(grid()),
                            report=lambda message: (messages.append(message), source.stop.set()))
        source.run()
        self.assertEqual(messages, ["off: Unbekannter Rekordbox-Build."])
        self.assertIsNone(source.state(0))
        self.assertFalse(source.connected)


class FakeSource:
    def __init__(self, *states):
        self.states = list(states)
        self.asked = []

    def state(self, deck, now=None):
        self.asked.append(now)
        return self.states[deck]


def beat(number=1, phase=0., beat_s=.5, running=True, bpm=120.):
    return BeatState(running, number, phase, beat_s if running else None, bpm, 10., 1. if running else 0.)


class Flags:
    def __init__(self, deck=None):
        self.value = deck

    def deck(self):
        return self.value


class BeatRingTest(unittest.TestCase):
    ring = BeatRing("hercules")

    def test_red_value_comes_from_the_hercules_table(self):
        self.assertEqual(BROWSER_RED["hercules"], (0x90, 0x04, 0x0C))
        sent = []
        browser_led_probe.run(sent.append, wait=lambda _: None)
        self.assertIn((0x90, 0x04, 0x0C), sent)
        self.assertEqual(sent[-1], (0x90, 0x04, 0))

    def test_first_beat_red_others_blue_short_pulse_then_off(self):
        ring = self.ring
        self.assertEqual(ring.packet([beat(1, .05), None], 0), (0x90, 4, 0x0C))
        for number in (2, 3, 4):
            self.assertEqual(ring.packet([beat(number, .05), None], 0), (0x90, 4, 0x02))
        self.assertEqual(ring.packet([beat(1, .5), None], 0), (0x90, 4, 0))
        # a very fast beat never stays lit for more than half of it
        self.assertEqual(ring.packet([beat(2, .6, beat_s=.1), None], 0), (0x90, 4, 0))

    def test_follows_master_else_the_only_running_deck_else_blue(self):
        ring = self.ring
        red_a, blue_b = beat(1, .01), beat(2, .01)
        self.assertEqual(ring.packet([red_a, blue_b], 0), (0x90, 4, 0x0C))
        self.assertEqual(ring.packet([red_a, blue_b], 1), (0x90, 4, 0x02))
        self.assertEqual(ring.packet([beat(1, .5, running=False), red_a], None), (0x90, 4, 0x0C))
        self.assertEqual(ring.packet([red_a, blue_b], None), (0x90, 4, 0x02))    # two decks, no master
        self.assertEqual(ring.packet([beat(1, .5, running=False), red_a], 0), (0x90, 4, 0x02))  # master stopped
        self.assertEqual(ring.packet([None, None], None), (0x90, 4, 0x02))

    def test_feedback_sends_only_changes_and_applies_offset(self):
        sent = []
        source = FakeSource(beat(1, .5), None)
        feedback = BeatFeedback(source, Flags(0), sent.append, ring=self.ring, offset_s=.02)
        feedback.tick(5.)
        feedback.tick(5.1)
        self.assertEqual(sent, [(0x90, 4, 0)])
        self.assertEqual(source.asked[0], 5. - .02)
        source.states[0] = beat(1, .02)
        feedback.tick(5.2)
        self.assertEqual(sent[-1], (0x90, 4, 0x0C))

    def test_green_load_pulse_has_priority_and_ring_returns_afterwards(self):
        sent, busy = [], [False]
        source = FakeSource(beat(1, .5), None)
        feedback = BeatFeedback(source, Flags(0), sent.append, ring=self.ring, suppressed=lambda: busy[0])
        feedback.tick(1.)
        busy[0] = True
        source.states[0] = beat(1, .02)
        feedback.tick(1.1)
        self.assertEqual(sent, [(0x90, 4, 0)])
        busy[0] = False
        feedback.tick(2.)
        self.assertEqual(sent[-1], (0x90, 4, 0x0C))

    def test_full_led_queue_drops_the_update_without_error(self):
        def full(_):
            raise Full

        feedback = BeatFeedback(FakeSource(beat(1, .02), None), Flags(0), full, ring=self.ring)
        feedback.tick(1.)
        self.assertIsNone(feedback.ring_sent)


if __name__ == "__main__":
    unittest.main()
