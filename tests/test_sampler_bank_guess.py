import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter, sleep

from rekordjog500.pad_metadata import SamplerBankGuess, pause, sampler_slots

VALUES = {"SamplerSlotIs16": "1", "SamplerColorType": "0"}


def write(path, bank):
    path.write_text(f'<PROPERTIES><VALUE name="visibleBankL" val="{bank}"/><VALUE name="SamplerSet"><SamplerSet>'
                    + "".join(f'<Track idx="{16 * b}" id="t{b}"/>' for b in range(4))
                    + '</SamplerSet></VALUE></PROPERTIES>', encoding="utf-8")


class SamplerBankGuessTest(unittest.TestCase):
    """Rekordbox saves the visible Sampler bank about 3 s after the last page press: the bridge counts meanwhile."""

    def test_the_bridge_page_moves_the_bank_before_the_file_does(self):
        guess = SamplerBankGuess()
        self.assertEqual(guess.bank(0, 0), 0)
        self.assertEqual(guess.bank(0, 1), 1)             # the file still says 0, the bridge turned once
        self.assertEqual(guess.bank(0, 3), 3)
        self.assertEqual(guess.bank(3, 3), 3)             # three seconds later the file agrees
        self.assertEqual(guess.bank(3, 0), 0)             # way back: three Page Left, file not yet written

    def test_a_start_in_a_later_bank_is_counted_from_there(self):
        guess = SamplerBankGuess()
        self.assertEqual(guess.bank(2, 0), 2)             # the file said bank 3 when the bridge started
        self.assertEqual(guess.bank(2, 1), 3)
        self.assertEqual(guess.bank(2, 2), 3)             # never past the last bank

    def test_the_file_wins_when_it_shows_another_bank(self):
        guess = SamplerBankGuess()
        guess.bank(0, 0)
        guess.bank(0, 1)
        self.assertEqual(guess.bank(2, 1), 2)             # turned with the mouse: the file is right, count from there
        self.assertEqual(guess.bank(2, 2), 3)

    def test_without_a_page_count_the_file_alone_counts(self):
        guess = SamplerBankGuess()
        self.assertEqual(guess.bank(1, None), 1)
        self.assertEqual(guess.bank(2, None), 2)

    def test_slots_follow_the_guessed_bank_and_the_old_call_is_unchanged(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "SamplerSettings1.xml"
            write(path, 1)
            self.assertEqual(sampler_slots(path, VALUES)[0], {0: "t1"})
            guess = SamplerBankGuess()
            self.assertEqual(sampler_slots(path, VALUES, guess, 0)[0], {0: "t1"})
            self.assertEqual(sampler_slots(path, VALUES, guess, 1)[0], {0: "t2"})     # the file is not written yet
            write(path, 2)
            self.assertEqual(sampler_slots(path, VALUES, guess, 1)[0], {0: "t2"})     # the file caught up: same answer


class PauseTest(unittest.TestCase):
    def test_wake_ends_the_wait_early_and_is_cleared(self):
        stop, wake = Event(), Event()
        Thread(target=lambda: (sleep(.1), wake.set())).start()
        started = perf_counter()
        pause(stop, wake, 5.)
        self.assertLess(perf_counter() - started, 1.)
        self.assertFalse(wake.is_set())

    def test_stop_ends_the_wait_and_without_wake_it_is_a_plain_wait(self):
        stop = Event()
        stop.set()
        started = perf_counter()
        pause(stop, Event(), 5.)
        pause(stop, None, 5.)
        self.assertLess(perf_counter() - started, 1.)
        free = Event()
        started = perf_counter()
        pause(free, None, .1)
        self.assertGreaterEqual(perf_counter() - started, .09)


if __name__ == "__main__":
    unittest.main()
