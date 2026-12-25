"""Own a Windows virtual MIDI device with independent send and receive paths."""

import ctypes as C
from ctypes import wintypes as W
from collections.abc import Callable

from .errors import windows

PARSE_RX = 1
INSTANTIATE_BOTH = 12
MIDI_DATA_CALLBACK = C.WINFUNCTYPE(None, W.HANDLE, C.c_void_p, W.DWORD, C.c_size_t)
# Create fails with these when the driver is not installed (the DLLs may still lie in System32).
NO_DRIVER_ERRORS = (2, 3)


class DriverMissing(OSError):
    """No working teVirtualMIDI driver: no port can be created."""


class VirtualMidiDevice:
    def __init__(self, name: str, feedback: Callable[[bytes], None] | None = None):
        self.name = name
        self.feedback = feedback
        self.handle = None
        self.sent = 0
        self.callback = MIDI_DATA_CALLBACK(self.receive)
        dll_name = "teVirtualMIDI64.dll" if C.sizeof(C.c_void_p) == 8 else "tevirtualMIDI.dll"
        try:
            dll = C.WinDLL(dll_name, winmode=0x800, use_last_error=True)
            self.create = dll.virtualMIDICreatePortEx2
            self.close = dll.virtualMIDIClosePort
            self.send_data = dll.virtualMIDISendData
        except (OSError, AttributeError) as exc:
            raise DriverMissing("teVirtualMIDI SDK DLL is missing or incompatible.") from exc
        self.create.argtypes = (W.LPCWSTR, MIDI_DATA_CALLBACK, C.c_size_t, W.DWORD, W.DWORD)
        self.create.restype = W.HANDLE
        self.close.argtypes = (W.HANDLE,)
        self.close.restype = None
        self.send_data.argtypes = (W.HANDLE, C.c_char_p, W.DWORD)
        self.send_data.restype = W.BOOL

    def receive(self, _port, data, size, _instance):
        # Application MIDI OUT terminates here. It must never enter send().
        if self.feedback is not None and data and size:
            self.feedback(C.string_at(data, size))

    def __enter__(self):
        self.handle = self.create(self.name, self.callback, 0, 65535, PARSE_RX | INSTANTIATE_BOTH)
        if not self.handle:
            code = C.get_last_error()
            kind = DriverMissing if code in NO_DRIVER_ERRORS else OSError
            raise kind(f"Virtual MIDI port {self.name!r}: {windows(code)} - {C.FormatError(code).strip()}")
        return self

    def send(self, message):
        if self.handle is None:
            raise OSError(f"Virtueller MIDI-Port {self.name!r} is closed.")
        data = bytes(message)
        C.set_last_error(0)
        if not self.send_data(self.handle, data, len(data)):
            code = C.get_last_error()
            detail = C.FormatError(code).strip() if code else "no error code from the driver"
            raise OSError(f"virtualMIDISendData({self.name!r}, {data.hex(' ').upper()}): "
                          f"FALSE, GetLastError={code} ({detail})")
        self.sent += 1

    def __exit__(self, *_):
        self.close(self.handle)
        self.handle = None
