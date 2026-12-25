"""The Hercules may go away (unplugged, USB drop-out, standby) and come back while the bridge runs.

Only the two WinMM connections to the device are closed and opened again; the virtual ports, the
input queue and everything Rekordbox knows stay as they are. Nothing here is on the jog path:
a thread of its own looks at the device list, and the main loop only reads its flags.

WinMM tells a program nothing when a device is removed, so three signs are used: the device name
leaves the WinMM list, sending a lamp fails, or the PC slept (the clock jumped).
"""

import time
from threading import Event, Lock, Thread

from .errors import describe

POLL_S = .5             # the watcher looks this often
SETTLE_S = 1.           # the device is back: wait this long before opening it
RETRY_S = 1.            # opening failed: try again after this
SLEEP_GAP_S = 5.        # the clock jumped this far between two looks: the PC was asleep
KEEPALIVE_S = 2.        # one lamp is sent again this often, so a dead connection shows itself
RELIGHT_S = 1.5         # all lamps once more: a device that just powered up may miss the first round
QUERY_STATUS_NOTE = (0xB0, 0x7F)        # the state query is no lamp: never sent again


class LedPort:
    """The lamp output: can be closed and opened again, and remembers what every lamp should show."""

    def __init__(self, open_output, port):
        self.open_output = open_output          # port -> context manager with send()
        self.port = port
        self.lock = Lock()
        self.context = self.output = None
        self.shown = {}                         # (status, note) -> value
        self.broken = False
        self.turn = 0

    def open(self, port=None):
        context = self.open_output(port if port is not None else self.port)
        output = context.__enter__()
        with self.lock:
            self.port = port if port is not None else self.port
            self.context, self.output, self.broken = context, output, False

    def close(self):
        with self.lock:
            context, self.context, self.output = self.context, None, None
        if context is not None:
            try:
                context.__exit__(None, None, None)
            except OSError:
                pass                            # the device is gone: nothing to close any more

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *_):
        self.close()

    def _write(self, message):
        if self.output is None or self.broken:
            return
        try:
            self.output.send(message)
        except OSError:
            self.broken = True

    def send(self, message):
        with self.lock:
            if tuple(message[:2]) != QUERY_STATUS_NOTE:
                self.shown[message[0], message[1]] = message[2]
            self._write(message)

    def lamps(self):
        with self.lock:
            return [(status, note, value) for (status, note), value in self.shown.items()]

    def keepalive(self):
        """Send one lamp as it is once more (the next one every time)."""
        with self.lock:
            if not self.shown or self.output is None:
                return
            keys = list(self.shown)
            key = keys[self.turn % len(keys)]
            self.turn += 1
            self._write((*key, self.shown[key]))


class HardwareWatch:
    """A thread: is the device in the WinMM list, did the PC sleep, and the keep-alive."""

    def __init__(self, present, keepalive, *, clock=time.monotonic, wall=time.time):
        self.look, self.keepalive, self.clock, self.wall = present, keepalive, clock, wall
        self.present = True
        self.resumed = False
        self.seen_wall = wall()
        self.sent_at = clock()
        self.stopped = Event()
        self.thread = Thread(target=self.run, name="Hercules watch", daemon=True)

    def tick(self):
        now_wall = self.wall()
        if now_wall - self.seen_wall > SLEEP_GAP_S:
            self.resumed = True
        self.seen_wall = now_wall
        try:
            self.present = bool(self.look())
        except OSError:
            pass                                # the list changed while it was read: keep the last answer
        if self.clock() - self.sent_at >= KEEPALIVE_S:
            self.sent_at = self.clock()
            self.keepalive()

    def run(self):
        while not self.stopped.wait(POLL_S):
            self.tick()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join()


class Reconnector:
    """Run from the main loop: `step(now)` notices a lost device and brings it back.

    `lost()` says why a connection broke (or nothing), `disconnect(reason)` closes and releases, `connect()`
    opens again (OSError or ValueError = not yet), `relight()` sends all lamps.
    """

    def __init__(self, watch, *, lost, disconnect, connect, relight, report):
        self.watch, self.lost = watch, lost
        self.disconnect, self.connect, self.relight, self.report = disconnect, connect, relight, report
        self.connected = True
        self.seen_at = None
        self.retry_at = 0.
        self.relight_at = None
        self.said = None

    def reason(self):
        if self.watch.resumed:
            return "the PC was in standby"
        if not self.watch.present:
            return "the device is no longer there"
        return self.lost()

    def step(self, now):
        if self.connected:
            reason = self.reason()
            if reason:
                self.connected, self.seen_at, self.relight_at, self.said = False, None, None, None
                self.watch.resumed = False
                self.disconnect(reason)
            elif self.relight_at is not None and now >= self.relight_at:
                self.relight_at = None
                self.relight()
            return
        self.watch.resumed = False              # already closed: a standby changes nothing
        if not self.watch.present:
            self.seen_at = None
            return
        if self.seen_at is None:
            self.seen_at = now
        if now < self.seen_at + SETTLE_S or now < self.retry_at:
            return
        try:
            self.connect()
        except (OSError, ValueError) as error:
            self.retry_at = now + RETRY_S
            text = describe(error)
            if text != self.said:               # the same failure is said once, not every second
                self.said = text
                self.report(text)
            return
        self.connected = True
        self.relight_at = now + RELIGHT_S
        self.relight()
