"""One window and one bridge at a time: a named Windows mutex per program."""

import ctypes as C
from contextlib import contextmanager
from ctypes import wintypes as W

ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000
WINDOW_MUTEX = "Local\\RekordJogFenster"
BRIDGE_MUTEX = "Local\\RekordJogBruecke"
EDITION_MUTEX = "Local\\RekordJogFenster-{edition}"       # held besides WINDOW_MUTEX: which edition is open


def _kernel():
    dll = C.WinDLL("kernel32", use_last_error=True)
    dll.CreateMutexW.restype = W.HANDLE
    dll.CreateMutexW.argtypes = (C.c_void_p, W.BOOL, W.LPCWSTR)
    dll.CloseHandle.argtypes = (W.HANDLE,)
    return dll


def acquire(name):
    """(handle, first). `first` is False when another process already holds the name."""
    dll = _kernel()
    C.set_last_error(0)
    handle = dll.CreateMutexW(None, False, name)
    if not handle:
        raise C.WinError(C.get_last_error())
    first = C.get_last_error() != ERROR_ALREADY_EXISTS
    return handle, first


def exists(name) -> bool:
    """Does another process hold the name? Only opens it, never creates it."""
    dll = _kernel()
    dll.OpenMutexW.restype = W.HANDLE
    dll.OpenMutexW.argtypes = (W.DWORD, W.BOOL, W.LPCWSTR)
    handle = dll.OpenMutexW(SYNCHRONIZE, False, name)
    if handle:
        dll.CloseHandle(handle)
    return bool(handle)


def release(handle):
    _kernel().CloseHandle(handle)


SHOW_EVENT = "Local\\RekordJogFensterZeigen"


class ShowSignal:
    """A second start rings this named event; the first window sees it and comes to the front."""

    def __init__(self, name=SHOW_EVENT):
        self.dll = C.WinDLL("kernel32", use_last_error=True)
        self.dll.CreateEventW.restype = W.HANDLE
        self.dll.CreateEventW.argtypes = (C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR)
        self.dll.SetEvent.argtypes = (W.HANDLE,)
        self.dll.WaitForSingleObject.argtypes = (W.HANDLE, W.DWORD)
        self.dll.WaitForSingleObject.restype = W.DWORD
        self.dll.CloseHandle.argtypes = (W.HANDLE,)
        self.handle = self.dll.CreateEventW(None, False, False, name)     # auto-reset
        if not self.handle:
            raise C.WinError(C.get_last_error())

    def ring(self):
        self.dll.SetEvent(self.handle)

    def rung(self):
        """True once per ring (checked without waiting)."""
        return self.dll.WaitForSingleObject(self.handle, 0) == 0

    def close(self):
        self.dll.CloseHandle(self.handle)


@contextmanager
def single_instance(name):
    """Yields True for the first holder, False if another process is already running."""
    handle, first = acquire(name)
    try:
        yield first
    finally:
        release(handle)
