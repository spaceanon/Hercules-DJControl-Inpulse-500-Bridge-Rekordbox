"""Shared beat source: live position, tempo and PQTZ beat grid of both decks.

Reads only the verified fields of the builds in ``supported_builds`` through ``runtime_memory``
(read-only) in its own thread. Between reads the position is extrapolated
from a short least-squares fit, so consumers can ask for any instant without
touching the jog or MIDI paths. Any other build or implausible data leaves
the source without a state; consumers then keep their functions off.
"""

import threading
from collections import deque
from dataclasses import dataclass
from time import perf_counter

from .errors import describe
from .runtime_analysis import read_grid, read_length
from .runtime_memory import SAMPLE_RATE
from .supported_builds import UNSUPPORTED_RETRY_S, UnsupportedBuild
from .texte import t

POLL_S = .01              # memory read interval
FIT_WINDOW_S = .4         # history used to fit position and speed
FIT_MIN_SPAN_S = .08      # shorter history keeps the previous speed
JUMP_S = .06              # position error that counts as jump, loop or scratch
MOVE_EPS_S = .0005        # smallest position change that counts as movement
RUN_HOLD_S = .15          # "running" persists this long after the last movement
STALE_S = .5              # no read for this long: no state
MAX_EXTRAPOLATION_S = .1
MIN_RATE = .05            # slower than this has no beat period
MAX_RATE = 4.
RETRY_S = 2.
UNKNOWN_BUILD_RETRY_S = 30.


@dataclass(frozen=True)
class BeatState:
    running: bool
    number: int | None     # beat in the bar, 1-4 (PQTZ); None without a usable beat grid
    phase: float | None    # 0..1 inside the beat; None without a usable beat grid
    beat_s: float | None   # real length of one beat, None when not moving forward or no grid
    bpm: float | None      # live deck tempo from rekordbox
    position_s: float
    rate: float
    length_s: float | None = None   # track length from the detail waveform, None if not reliable


class DeckTracker:
    def __init__(self):
        self.reset()

    def reset(self):
        self.path = None
        self.grid = None
        self.length = None
        self.bpm = None
        self.history = deque()
        self.rate = 0.
        self.fit = None          # (mean_time, mean_position)
        self.last_move = None
        self.resyncs = 0

    def update(self, path, grid, sample, bpm, now, length=None):
        """Take one reading; no track or position means the deck is unusable right now.

        Without a beat grid or tempo the deck still reports position and running;
        only the beat fields (and the tempo) stay empty.
        """
        if path is None or sample is None:
            self.reset()
            return
        if path != self.path:
            self.reset()
            self.path = path
        self.grid = grid if grid is not None and grid.numbers else None
        self.bpm, self.length = bpm, length
        position = sample / SAMPLE_RATE
        if self.history:
            previous_time, previous_position = self.history[-1]
            if now <= previous_time:
                return
            if abs(position - self.position_at(now)) > JUMP_S:
                # Jump, loop, scratch or restart: forget the old line, keep the speed.
                self.history.clear()
                self.resyncs += 1
            if abs(position - previous_position) >= MOVE_EPS_S:
                self.last_move = now
        self.history.append((now, position))
        while now - self.history[0][0] > FIT_WINDOW_S:
            self.history.popleft()
        self._fit()

    def _fit(self):
        count = len(self.history)
        mean_time = sum(t for t, _ in self.history) / count
        mean_position = sum(p for _, p in self.history) / count
        span = self.history[-1][0] - self.history[0][0]
        if count >= 3 and span >= FIT_MIN_SPAN_S:
            variance = sum((t - mean_time) ** 2 for t, _ in self.history)
            slope = sum((t - mean_time) * (p - mean_position) for t, p in self.history) / variance
            self.rate = max(-MAX_RATE, min(MAX_RATE, slope))
        self.fit = mean_time, mean_position

    def position_at(self, now):
        mean_time, mean_position = self.fit
        last_time = self.history[-1][0]
        return mean_position + self.rate * (min(now, last_time + MAX_EXTRAPOLATION_S) - mean_time)

    def state(self, now):
        if not self.history or self.fit is None or now - self.history[-1][0] > STALE_S:
            return None
        running = self.last_move is not None and now - self.last_move <= RUN_HOLD_S
        position = self.position_at(now) if running else self.history[-1][1]
        rate = self.rate if running else 0.
        located = self.grid.locate(position * 1000) if self.grid is not None else None
        if located is None:
            return BeatState(running, None, None, None, self.bpm, position, rate, self.length)
        number, phase, interval_ms = located
        beat_s = interval_ms / 1000 / self.rate if running and self.rate >= MIN_RATE else None
        return BeatState(running, number, phase, beat_s, self.bpm, position, rate, self.length)


class MasterFlags:
    """Master lamps of both decks (DDJ-SX note 5C on 90/91)."""

    def __init__(self):
        self.on = [False, False]
        self.order = []
        self.lock = threading.Lock()

    def receive(self, packet):
        if len(packet) != 3 or packet[0] & 0xF0 not in (0x80, 0x90) or packet[0] & 0x0F > 1 or packet[1] != 0x5C:
            return
        deck = packet[0] & 0x0F
        on = packet[0] & 0xF0 == 0x90 and packet[2] != 0
        with self.lock:
            self.on[deck] = on
            if deck in self.order:
                self.order.remove(deck)
            if on:
                self.order.append(deck)

    def deck(self):
        with self.lock:
            return self.order[-1] if self.order else None

    def clear(self):
        with self.lock:
            self.on = [False, False]
            self.order = []


class BeatSource:
    def __init__(self, *, opener=None, grids=None, lengths=None, report=None, clock=perf_counter, sampler=None):
        self.sampler = sampler         # memory_sample.MemorySampler: copies some readings into the log
        self.trackers = [DeckTracker(), DeckTracker()]
        self.lengths = lengths
        self.lock = threading.Lock()
        self.opener = opener
        self.grids = grids
        self.report = report or (lambda message: None)
        self.clock = clock
        self.stop = threading.Event()
        self.thread = None
        self.connected = False

    def ingest(self, decks, now):
        """Feed one read of both decks (``runtime_memory.Transport`` objects)."""
        with self.lock:
            for tracker, transport in zip(self.trackers, decks):
                path = transport.analysis_path
                grid = self.grids.get(path, read_grid)
                tracker.update(path, grid, transport.sample, transport.bpm, now, self._length(path, grid))

    def _length(self, path, grid):
        """Track length in seconds, only when the detail waveform is consistent with the beat grid."""
        if self.lengths is None or path is None:
            return None
        length = self.lengths.get(path.with_suffix(".EXT"), read_length)
        if length is None or (grid is not None and grid.times_ms and length < grid.times_ms[-1] / 1000 - 2):
            return None
        return length

    def state(self, deck, now=None):
        with self.lock:
            return self.trackers[deck].state(self.clock() if now is None else now)

    def both_running(self):
        states = [self.state(deck) for deck in (0, 1)]
        return all(state is not None and state.running for state in states)

    def clear(self):
        with self.lock:
            for tracker in self.trackers:
                tracker.reset()

    def run(self):
        from .runtime_memory import WindowsProcess, read_pair

        opener = self.opener or WindowsProcess
        last = None

        def note(message):
            nonlocal last
            if message != last:
                last = message
                self.report(message)

        while not self.stop.is_set():
            delay = RETRY_S
            try:
                with opener() as process:
                    self.connected = True
                    note(t("br.beat.connected"))
                    if self.sampler is not None:
                        self.sampler.reset()
                    while not self.stop.is_set():
                        decks, start, end = (read_pair(process) if self.sampler is None else
                                             self.sampler.read(process, self.both_running, self.grids))
                        self.ingest(decks, (start + end) / 2)
                        self.stop.wait(POLL_S)
            except UnsupportedBuild as error:
                # Unknown Rekordbox build: nothing was read. One clear note, the check repeats quietly
                # (so a later supported build, or a started one, is noticed).
                delay = UNSUPPORTED_RETRY_S
                note(error.notice)
            except ValueError as error:
                delay = UNKNOWN_BUILD_RETRY_S
                note(t("br.beat.off", error=describe(error)))
            except OSError as error:
                note(t("br.beat.off", error=describe(error)))
            except Exception as error:              # unexpected: say it and try again, the lamps must not stay frozen
                note(t("br.beat.off", error=f"{type(error).__name__}: {describe(error)}"))
            finally:
                self.connected = False
                self.clear()
            self.stop.wait(delay)

    def __enter__(self):
        if self.grids is None:
            from .runtime_probe import AnalysisCache

            self.grids = AnalysisCache()
        if self.lengths is None:
            self.lengths = AnalysisCache()
        self.thread = threading.Thread(target=self.run, name="Rekordbox beat source", daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(5)
