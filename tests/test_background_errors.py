"""Unexpected errors in the background: named once, and the work goes on."""

import ctypes
import sys
import time
import unittest
from pathlib import Path
from threading import Event
from unittest import mock

from rekordjog500.beat_feedback import BeatFeedback
from rekordjog500.pad_metadata import keep_watching
from rekordjog500.windows_timing import fine_sleep

sys.path.insert(0, str(Path(__file__).resolve().parent / "referenz"))


class ThreadsTest(unittest.TestCase):
    def test_the_lamps_go_on_after_an_error_and_it_is_said_once(self):
        stop, said, rounds = Event(), [], []
        lamps = BeatFeedback(None, None, None, problem=said.append)

        def tick():
            rounds.append(1)
            if len(rounds) == 5:
                stop.set()
            if len(rounds) < 4:
                raise KeyError("x")

        lamps.tick = tick
        lamps.run(stop)
        self.assertEqual(len(rounds), 5)
        self.assertEqual(said, ["KeyError: 'x'"])

    def test_the_color_reader_starts_again_after_an_unexpected_error(self):
        stop, said, calls = Event(), [], []

        def watch(value):
            calls.append(value)
            if len(calls) == 1:
                raise SyntaxError("key file")

        with mock.patch("rekordjog500.pad_metadata.OFF_RETRY_S", .01):
            keep_watching(watch, stop, said.append, 7)
        self.assertEqual(calls, [7, 7])
        self.assertEqual(len(said), 1)
        self.assertIn("SyntaxError: key file", said[0])

    def test_the_color_reader_ends_at_once_when_the_bridge_ends(self):
        stop = Event()

        def watch():
            stop.set()
            raise RuntimeError("x")

        started = time.monotonic()
        keep_watching(watch, stop, lambda text: None)
        self.assertLess(time.monotonic() - started, 5)


@unittest.skipUnless(sys.platform == "win32", "Windows clock")
class FineSleepTest(unittest.TestCase):
    def test_short_sleeps_are_short(self):
        with fine_sleep():
            started = time.perf_counter()
            for _ in range(40):
                time.sleep(.003)
            taken = time.perf_counter() - started
        self.assertLess(taken, .4)                      # with the coarse clock: 0.62 s

    def test_asked_once_and_given_back(self):
        winmm = mock.Mock(timeBeginPeriod=mock.Mock(return_value=0))
        with mock.patch.object(ctypes, "WinDLL", return_value=winmm):
            with fine_sleep():
                winmm.timeEndPeriod.assert_not_called()
        winmm.timeEndPeriod.assert_called_once_with(1)
        winmm = mock.Mock(timeBeginPeriod=mock.Mock(return_value=97))
        with mock.patch.object(ctypes, "WinDLL", return_value=winmm), fine_sleep():
            pass
        winmm.timeEndPeriod.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class LogOffTest(unittest.TestCase):
    def test_the_bridge_runs_without_a_log_when_the_file_cannot_be_written(self):
        import werkzeug
        from rekordjog500.pad_groups import DEFAULT_SLOTS

        shown = []
        with mock.patch("rekordjog500.__main__.LatencyLog", side_effect=PermissionError(13, "denied")) as log, \
                mock.patch("rekordjog500.__main__.print", lambda *text, **_: shown.append(" ".join(map(str, text))), create=True):
            with werkzeug.pretended_bridge(DEFAULT_SLOTS) as (devices, lamps, sent, assign):
                self.assertIn("H", devices)
        log.assert_called()
        self.assertIn("The bridge runs without it", "\n".join(shown))


if __name__ == "__main__":
    unittest.main()
