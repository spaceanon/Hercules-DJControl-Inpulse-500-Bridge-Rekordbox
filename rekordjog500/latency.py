"""Bounded MIDI timing log written without disk I/O in the MIDI worker."""

import csv
from collections import deque
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from threading import Event, Lock, Thread
from time import perf_counter

from .definitions import MidiMessage
from .errors import without_user
from .input_events import InputEvent


class LatencyLog:
    flush_interval = .25

    def __init__(self, path: Path, *, timestamped=False):
        self.path = path
        self.timestamped = timestamped
        self.rows = deque(maxlen=60_000)
        self.current: InputEvent | None = None
        self.started = perf_counter()
        self.evicted = 0
        self.lock = Lock()
        self.stopped = Event()
        self.error: OSError | None = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.open_file()
        self.writer = csv.writer(self.stream)
        try:
            self.writer.writerow(("seconds", "stage", "id", "driver_ms", "queue_depth",
                                  "input", "output", "detail"))
            self.writer.writerow(("0.000000", "clock_origin", "", "", "", "", "", f"{self.started:.9f}"))
            self.stream.flush()
            self.worker = Thread(target=self.write_until_stopped, name="MIDI timing CSV", daemon=True)
            self.worker.start()
        except BaseException:
            self.stream.close()
            raise
        return self

    def open_file(self):
        if not self.timestamped:
            return self.path.open("x", encoding="utf-8", newline="")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%fZ")
        base = self.path
        for index in count(1):
            suffix = "" if index == 1 else f"-{index}"
            path = base.with_name(f"{base.stem}-{stamp}{suffix}{base.suffix}")
            try:
                stream = path.open("x", encoding="utf-8", newline="")
            except FileExistsError:
                continue
            self.path = path
            return stream

    def mark(self, stage: str, *, timestamp: float | None = None,
             output: MidiMessage | None = None, detail: str = "", external: bool = False,
             input_message: MidiMessage | None = None) -> None:
        event = None if external else self.current
        now = perf_counter() if timestamp is None else timestamp
        with self.lock:
            if len(self.rows) == self.rows.maxlen:
                self.evicted += 1
            self.rows.append((now - self.started, stage, event, input_message, output, detail))

    def write_until_stopped(self):
        try:
            while not self.stopped.wait(self.flush_interval):
                self.write_rows()
            self.write_rows()
        except OSError as error:
            self.error = error

    def write_rows(self):
        with self.lock:
            rows, self.rows = self.rows, deque(maxlen=self.rows.maxlen)
        for timestamp, stage, event, input_message, output, detail in sorted(rows, key=lambda row: row[0]):
            self.writer.writerow((f"{timestamp:.6f}", stage,
                                  event.sequence if event else "", event.driver_ms if event else "",
                                  event.depth if event else "", hex_bytes(event.message if event else input_message),
                                  hex_bytes(output), without_user(detail) if detail else detail))
        self.stream.flush()

    def __exit__(self, exc_type, *_):
        self.stopped.set()
        self.worker.join()
        self.stream.close()
        if self.error is not None and exc_type is None:
            raise self.error
        suffix = f" ({self.evicted} old measurement rows dropped)" if self.evicted else ""
        print(f"MIDI timing log: {self.path}{suffix}")


def hex_bytes(message):
    return " ".join(f"{byte:02X}" for byte in message) if message is not None else ""
