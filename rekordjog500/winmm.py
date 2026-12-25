"""Windows short-message MIDI I/O through WinMM."""

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from queue import Full
from time import perf_counter, sleep

from .definitions import MidiMessage, VIRTUAL_PORT_NAMES
from .errors import midi
from .input_events import InputEvents

MIM_DATA = 0x3C3
MIM_ERROR = 0x3C5
MIM_MOREDATA = 0x3CC
CALLBACK_FUNCTION = 0x30000
MIDI_IO_STATUS = 0x20
UINT_PTR = C.c_size_t
CALLBACK = C.WINFUNCTYPE(None, W.HANDLE, W.UINT, UINT_PTR, UINT_PTR, UINT_PTR)


class InCaps(C.Structure):
    _fields_ = [
        ("manufacturer", W.WORD), ("product", W.WORD), ("version", W.UINT),
        ("name", W.WCHAR * 32), ("support", W.DWORD),
    ]


class OutCaps(C.Structure):
    _fields_ = InCaps._fields_[:-1] + [
        ("technology", W.WORD), ("voices", W.WORD), ("notes", W.WORD),
        ("channel_mask", W.WORD), ("support", W.DWORD),
    ]


HARDWARE_NAMES = ("djcontrol inpulse 500", "hercules djcontrol inpulse 500")


@dataclass(frozen=True)
class Port:
    id: int
    name: str


def hercules_ports(ports: list[Port]) -> list[Port]:
    """The real device: by its exact name, else any other name with "Inpulse 500" that is no port of the bridge."""
    matches = [p for p in ports if p.name.casefold() in HARDWARE_NAMES]
    if not matches:
        virtual = {name.casefold() for name in VIRTUAL_PORT_NAMES}
        matches = [p for p in ports if "inpulse 500" in p.name.casefold() and p.name.casefold() not in virtual]
    return matches


def choose(ports: list[Port], requested: str | None, direction: str) -> Port:
    if requested is not None:
        matches = [p for p in ports if p.name.casefold() == requested.casefold()]
    else:
        matches = hercules_ports(ports)
    if len(matches) != 1:
        wanted = requested if requested is not None else "Hercules DJControl Inpulse 500"
        detail = "not found" if not matches else "ambiguous"
        raise ValueError(f"{direction} {wanted!r} {detail}. Show the ports with --list.")
    return matches[0]


def hardware(port: Port, role: str) -> Port:
    """Refuse every virtual RekordJog/Hercules port where the real device is meant."""
    if port.name.casefold() in {name.casefold() for name in VIRTUAL_PORT_NAMES}:
        raise ValueError(f"{role}: {port.name!r} is a virtual port of the bridge, not the device "
                         "(\"DJControl Inpulse 500\").")
    return port


class Midi:
    def __init__(self):
        dll = C.WinDLL("winmm")
        for side, caps in (("In", InCaps), ("Out", OutCaps)):
            self.bind(dll, f"midi{side}GetNumDevs")
            self.bind(dll, f"midi{side}GetDevCapsW", UINT_PTR, C.POINTER(caps), W.UINT)
            self.bind(dll, f"midi{side}Open", C.POINTER(W.HANDLE), W.UINT,
                      CALLBACK if side == "In" else UINT_PTR, UINT_PTR, W.DWORD)
            self.bind(dll, f"midi{side}GetErrorTextW", W.UINT, W.LPWSTR, W.UINT)
            self.bind(dll, f"midi{side}Close", W.HANDLE)
        for suffix in ("Start", "Stop", "Reset"):
            self.bind(dll, "midiIn" + suffix, W.HANDLE)
        self.bind(dll, "midiOutShortMsg", W.HANDLE, W.DWORD)

    def bind(self, dll, name, *args):
        function = getattr(dll, name)
        function.restype = W.UINT
        function.argtypes = args
        setattr(self, name, function)

    def check(self, operation: str, *args) -> None:
        result = getattr(self, operation)(*args)
        if result:
            buffer = C.create_unicode_buffer(256)
            getattr(self, operation[:6 if operation.startswith("midiIn") else 7]
                    + "GetErrorTextW")(result, buffer, len(buffer))
            raise OSError(midi(operation, result, buffer.value))

    def ports(self, direction: str) -> list[Port]:
        cls = InCaps if direction == "In" else OutCaps
        count = getattr(self, f"midi{direction}GetNumDevs")()
        ports = []
        for index in range(count):
            caps = cls()
            self.check(f"midi{direction}GetDevCapsW", index, C.byref(caps), C.sizeof(caps))
            ports.append(Port(index, caps.name))
        return ports

    def wait_for_duplex_port(self, name: str) -> None:
        deadline = perf_counter() + 2
        while True:
            if all(any(port.name == name for port in self.ports(direction))
                   for direction in ("In", "Out")):
                return
            if perf_counter() >= deadline:
                raise OSError(f"{name!r} is not visible as a WinMM input and output.")
            sleep(0.025)

    def input(self, port: Port, *, touch: str | None = None, jog_limit: int = 16,
              jog_40_is_motion: bool = False, acknowledged_vinyl: bool = False,
              observe_input=None):
        return Input(self, port, touch=touch, jog_limit=jog_limit, jog_40_is_motion=jog_40_is_motion,
                     acknowledged_vinyl=acknowledged_vinyl, observe_input=observe_input)

    def output(self, port: Port):
        return Output(self, port)


class Input:
    def __init__(self, midi: Midi, port: Port, *, touch: str | None, jog_limit: int,
                 jog_40_is_motion: bool, acknowledged_vinyl: bool, observe_input=None):
        self.midi, self.port = midi, port
        self.handle = W.HANDLE()
        self.events = InputEvents(touch=touch, jog_limit=jog_limit, jog_40_is_motion=jog_40_is_motion,
                                  acknowledged_vinyl=acknowledged_vinyl)
        self.error = None
        self.started_at = 0.0
        self.more_data = 0
        self.observe_input = observe_input
        self.callback = CALLBACK(self.receive)
        self.opened = False
        self.recoverable = False        # a watcher reopens the device: an input error is a lost device, no end
        self.lost = False

    def receive(self, _handle, kind, _instance, packed, driver_ms):
        # WinMM prohibits calls back into MIDI APIs from inside this callback.
        if kind == MIM_ERROR:
            if self.recoverable:
                self.lost = True
            else:
                self.error = "WinMM reports a MIDI input error."
        elif kind in (MIM_DATA, MIM_MOREDATA):
            if kind == MIM_MOREDATA:
                self.more_data += 1
            status = packed & 0xFF
            if (status & 0xF0) in (0x80, 0x90, 0xA0, 0xB0, 0xE0):
                message = (status, (packed >> 8) & 0x7F, (packed >> 16) & 0x7F)
                try:
                    driver_arrival = (self.started_at + driver_ms / 1000
                                      if kind == MIM_MOREDATA else None)
                    arrival = perf_counter()
                    if self.observe_input is not None:
                        self.observe_input(arrival, message)
                    self.events.put(arrival, driver_ms, message, driver_arrival=driver_arrival)
                except Full:
                    self.error = "MIDI input buffer full. Connection ended for safety."

    def __enter__(self):
        self.handle = W.HANDLE()
        self.midi.check("midiInOpen", C.byref(self.handle), self.port.id, self.callback, 0,
                        CALLBACK_FUNCTION | MIDI_IO_STATUS)
        try:
            self.started_at = perf_counter()
            self.midi.check("midiInStart", self.handle)
        except BaseException:
            self.midi.check("midiInClose", self.handle)
            raise
        self.opened = True
        return self

    def close(self):
        """Stop and close; never raises: a device that is gone cannot be stopped, and the end stays an end."""
        if not self.opened:
            return
        self.opened = False
        for operation in ("midiInStop", "midiInReset", "midiInClose"):
            try:
                self.midi.check(operation, self.handle)
            except OSError:
                pass

    def reopen(self, port: Port):
        """The device is back (possibly under another number): same queue, new connection."""
        self.close()
        self.port = port
        self.__enter__()
        self.lost = False

    def __exit__(self, *_):
        self.close()


class Output:
    def __init__(self, midi: Midi, port: Port):
        self.midi, self.port = midi, port
        self.handle = W.HANDLE()

    def __enter__(self):
        self.handle = W.HANDLE()
        self.midi.check("midiOutOpen", C.byref(self.handle), self.port.id, 0, 0, 0)
        return self

    def send(self, message: MidiMessage) -> None:
        status, code, value = message
        self.midi.check("midiOutShortMsg", self.handle, status | code << 8 | value << 16)

    def __exit__(self, *_):
        try:
            self.midi.check("midiOutClose", self.handle)
        except OSError:
            pass                        # the device is gone: nothing to close any more
