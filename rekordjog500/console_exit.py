"""Switch every Hercules LED off when the bridge ends, also when the console window is closed.

Ctrl+C reaches Python as KeyboardInterrupt and unwinds the normal cleanup. Closing the
cmd window (the X), Ctrl+Break, log-off and shutdown do not: Windows ends the process a few
seconds after the console handler was called. The handler therefore switches the LEDs off
first and fast, then asks the main thread to unwind (virtual ports, threads) and waits
for it up to CLEANUP_WAIT_S.
"""

import sys
import threading
from contextlib import contextmanager

from .effects_mapping import GUIDE_SWITCH

CTRL_BREAK_EVENT, CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT = 1, 2, 5, 6
CLOSING_EVENTS = (CTRL_BREAK_EVENT, CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT)
# Windows gives a closing console about five seconds; leave room for the process to end itself.
CLEANUP_WAIT_S = 3.5
# LED output channels of the Inpulse 500: 90 browser/ring/buttons, 91/92 decks, 93-95 shift
# layers, 96/97 pads of deck 1/2; the level meters are B1 40 / B2 40.
LED_STATUSES = range(0x90, 0x98)
METER_PACKETS = ((0xB1, 0x40, 0), (0xB2, 0x40, 0))


def lights_off_packets():
    """Every documented LED address with value 0 (about 1000 short messages, well under 0.1 s)."""
    packets = [(status, note, 0) for status in LED_STATUSES for note in range(0x80)
               if (status, note) != GUIDE_SWITCH]
    return [*packets, *METER_PACKETS]   # never 90 01: the Guide button lamp belongs to the device


class CloseRequest:
    """Reaction to a closing console: LEDs off first, then stop the main thread, wait for its cleanup."""

    def __init__(self, lights_off, stop, wait_s=CLEANUP_WAIT_S):
        self.lights_off, self.stop, self.wait_s = lights_off, stop, wait_s
        self.closing = threading.Event()
        self.finished = threading.Event()

    def handle(self, event):
        if event not in CLOSING_EVENTS:
            return False  # Ctrl+C stays with Python (KeyboardInterrupt, normal cleanup).
        if not self.closing.is_set():
            self.closing.set()
            try:
                self.lights_off()
            finally:
                self.stop()
        self.finished.wait(self.wait_s)
        return True


def _install(handler):
    """Register the handler with Windows. Returns an undo function, or None without a console."""
    import ctypes
    from ctypes import wintypes as W

    routine = ctypes.WINFUNCTYPE(W.BOOL, W.DWORD)
    callback = routine(handler)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetConsoleCtrlHandler.argtypes = (routine, W.BOOL)
    kernel32.SetConsoleCtrlHandler.restype = W.BOOL
    if not kernel32.SetConsoleCtrlHandler(callback, True):
        return None

    def remove():
        kernel32.SetConsoleCtrlHandler(callback, False)

    remove.callback = callback  # Keep the C callback alive as long as it is registered.
    return remove


@contextmanager
def console_close_guard(lights_off, stop=None, *, install=_install):
    """Enter first, leave last: leaving tells the waiting handler that the cleanup is complete."""
    if stop is None:
        import _thread

        stop = _thread.interrupt_main
    request = CloseRequest(lights_off, stop)
    remove = install(request.handle) if sys.platform == "win32" else None
    try:
        yield request
    finally:
        request.finished.set()  # First: removing the handler waits for a handler that is still running.
        if remove is not None:
            remove()
