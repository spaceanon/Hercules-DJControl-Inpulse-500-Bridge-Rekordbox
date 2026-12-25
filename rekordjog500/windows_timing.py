"""Use a Windows high-resolution timer, optionally interruptible by MIDI input."""

import ctypes as C
import sys
from contextlib import contextmanager
from time import perf_counter


@contextmanager
def fine_sleep():
    """Ask Windows for its 1 ms clock while the bridge runs.

    Without it every sleep of this process can take 15.6 ms: the pad lights, sent 3 ms apart, then need seconds.
    The jog wheels use `WindowsTimer` and do not depend on this. A refusal is harmless."""
    if sys.platform != "win32":
        yield
        return
    winmm = C.WinDLL("winmm")
    granted = winmm.timeBeginPeriod(1) == 0
    try:
        yield
    finally:
        if granted:
            winmm.timeEndPeriod(1)


class WindowsTimer:
    def __init__(self, *, with_input: bool = False):
        self.with_input = with_input

    def __enter__(self):
        self.kernel = C.WinDLL("kernel32", use_last_error=True)
        handle, uint, pointer = C.c_void_p, C.c_uint32, C.POINTER
        specs = {
            "CreateWaitableTimerExW": ((handle, C.c_wchar_p, uint, uint), handle),
            "CreateEventW": ((handle, C.c_int, C.c_int, C.c_wchar_p), handle),
            "SetEvent": ((handle,), C.c_int),
            "SetWaitableTimer": ((handle, pointer(C.c_int64), C.c_int32, handle, handle, C.c_int), C.c_int),
            "WaitForMultipleObjects": ((uint, pointer(handle), C.c_int, uint), uint),
            "CloseHandle": ((handle,), C.c_int),
        }
        for name, (arguments, result) in specs.items():
            operation = getattr(self.kernel, name)
            operation.argtypes = arguments
            operation.restype = result
        self.timer = self.kernel.CreateWaitableTimerExW(None, None, 2, 0x001F0003)
        if not self.timer:
            raise C.WinError(C.get_last_error())
        self.signal_handle = None
        if self.with_input:
            self.signal_handle = self.kernel.CreateEventW(None, False, False, None)
            if not self.signal_handle:
                error = C.WinError(C.get_last_error())
                self.kernel.CloseHandle(self.timer)
                raise error
        handles = (self.signal_handle, self.timer) if self.with_input else (self.timer,)
        self.handles = (handle * len(handles))(*handles)
        return self

    def signal(self):
        self.kernel.SetEvent(self.signal_handle)

    def wait(self, deadline: float) -> bool:
        remaining = deadline - perf_counter()
        if remaining <= 0:
            return False
        due = C.c_int64(-max(1, round(remaining * 10_000_000)))
        if not self.kernel.SetWaitableTimer(self.timer, C.byref(due), 0, None, None, False):
            raise C.WinError(C.get_last_error())
        result = self.kernel.WaitForMultipleObjects(len(self.handles), self.handles, False, 2000)
        if result >= len(self.handles):
            raise OSError("The high-resolution Windows timer did not fire.")
        return self.with_input and result == 0

    def __exit__(self, *_):
        if self.signal_handle:
            self.kernel.CloseHandle(self.signal_handle)
        self.kernel.CloseHandle(self.timer)
