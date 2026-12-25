"""The bridge's side of the window: events out, stop request in.

The window starts the bridge with a pipe on stdin. A line "STOP" (or the end of the pipe, which
is what a crashed or killed window leaves behind) makes the bridge end like Ctrl+C: LEDs off,
ports closed. Events for the window are lines starting with "@@"; they are written by a thread
of their own, so a slow window can never hold up the jog loop.
"""

import sys
import threading
from queue import Empty, Full, Queue

EVENT_PREFIX = "@@"
QUEUE_SIZE = 256


class WindowLink:
    def __init__(self, on_stop, *, stdin=None, stdout=None):
        self.on_stop = on_stop
        self.stdin = stdin if stdin is not None else sys.stdin
        self.stdout = stdout if stdout is not None else sys.stdout
        self.events = Queue(QUEUE_SIZE)
        self.stopped = threading.Event()
        self.closing = threading.Event()
        self.threads = []

    def start(self):
        for target, name in ((self.read_commands, "fenster-stdin"), (self.write_events, "fenster-events")):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self.threads.append(thread)

    def event(self, text):
        """Queue one event line; a full queue drops it (never blocks)."""
        try:
            self.events.put_nowait(f"{EVENT_PREFIX}{text}")
        except Full:
            pass

    def stop(self):
        if not self.stopped.is_set():
            self.stopped.set()
            self.on_stop()

    def read_commands(self):
        try:
            for line in self.stdin:
                if line.strip().upper() == "STOP":
                    break
        except (OSError, ValueError):
            pass
        if not self.closing.is_set():
            self.stop()          # STOP, closed pipe or unreadable pipe: end like Ctrl+C

    def write_events(self):
        while not self.closing.is_set():
            try:
                line = self.events.get(timeout=.2)
            except Empty:
                continue
            try:
                print(line, file=self.stdout, flush=True)
            except (OSError, ValueError):
                return

    def close(self):
        self.closing.set()


def parse_event(line):
    """('MODUS', ['1', '3']) for '@@MODUS 1 3'; None for a normal log line."""
    if not line.startswith(EVENT_PREFIX):
        return None
    parts = line[len(EVENT_PREFIX):].split()
    return (parts[0], parts[1:]) if parts else None
