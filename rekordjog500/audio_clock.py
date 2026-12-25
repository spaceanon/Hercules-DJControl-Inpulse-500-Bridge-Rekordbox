"""Record a Windows shared audio endpoint with timestamps from the MIDI clock."""

import argparse
import ctypes as C
import json
import sys
import wave
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter, sleep
from uuid import UUID

from .errors import describe

RATE = 48_000
FRAME_BYTES = 4
P = C.c_void_p
UINT = C.c_uint32
U64 = C.c_uint64
HRESULT = C.c_int32


class WaveFormat(C.Structure):
    _pack_ = 1
    _fields_ = [("tag", C.c_uint16), ("channels", C.c_uint16), ("rate", UINT),
                ("byte_rate", UINT), ("align", C.c_uint16), ("bits", C.c_uint16),
                ("extra", C.c_uint16)]


def guid(text: str):
    return (C.c_byte * 16).from_buffer_copy(UUID(text).bytes_le)


def check(result: int, operation: str) -> None:
    if result < 0:
        raise OSError(f"{operation}: HRESULT 0x{result & 0xFFFFFFFF:08X}")


def com_call(interface, index, result, types, *args):
    vtable = C.cast(interface, C.POINTER(C.POINTER(P))).contents
    return C.WINFUNCTYPE(result, P, *types)(vtable[index])(interface, *args)


def record(path: Path, clock: Path, seconds: float, *, line_input: bool = False,
           ready=None, stopped=None) -> dict:
    if sys.platform != "win32":
        raise OSError("Audio measurement over WASAPI requires Windows.")
    if path.resolve() == clock.resolve() or path.exists() or clock.exists():
        raise ValueError("Choose two new file names for the WAV and the clock file.")
    ole = C.OleDLL("ole32")
    enumerator, endpoint, client, capture = P(), P(), P(), P()
    pointer = C.POINTER(P)
    class_id = guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
    enumerator_id = guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
    client_id = guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
    capture_id = guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")

    def call(interface, index, operation, types=(), *args):
        check(com_call(interface, index, HRESULT, types, *args), operation)

    def release(interface):
        com_call(interface, 2, UINT, ())

    with ExitStack() as stack:
        ole.CoInitializeEx(None, 0)
        stack.callback(ole.CoUninitialize)
        ole.CoCreateInstance(C.byref(class_id), None, 1, C.byref(enumerator_id), C.byref(enumerator))
        stack.callback(release, enumerator)
        flow = 1 if line_input else 0
        call(enumerator, 4, "WASAPI default device", (C.c_int, C.c_int, pointer),
             flow, 0, C.byref(endpoint))
        stack.callback(release, endpoint)
        call(endpoint, 3, "IAudioClient Aktivierung", (P, UINT, P, pointer),
             C.byref(client_id), 23, None, C.byref(client))
        stack.callback(release, client)
        fmt = WaveFormat(1, 2, RATE, RATE * FRAME_BYTES, FRAME_BYTES, 16, 0)
        flags = 0x80000000 | 0x08000000
        if not line_input:
            flags |= 0x00020000
        call(client, 3, "WASAPI PCM Stereo 48 kHz", (C.c_int, UINT, U64, U64, P, P),
             0, flags, 1_000_000, 0, C.byref(fmt), None)
        call(client, 14, "IAudioCaptureClient", (P, pointer), C.byref(capture_id), C.byref(capture))
        stack.callback(release, capture)
        with clock.open("x", encoding="utf-8"):
            pass
        wav = stack.enter_context(wave.open(stack.enter_context(path.open("xb")), "wb"))
        wav.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        call(client, 10, "WASAPI Start")
        stack.callback(call, client, 11, "WASAPI Stopp")
        if ready is not None:
            ready.set()
        return record_packets(capture, call, wav, clock, seconds, stopped)


def record_packets(capture, call, wav, clock: Path, seconds: float, stopped=None) -> dict:
    start = perf_counter()
    data, frames, flags, stamp = P(), UINT(), UINT(), U64()
    count = UINT()
    total = 0
    first = None
    problems = 0
    pointer_uint = C.POINTER(UINT)
    get_buffer = (C.POINTER(P), pointer_uint, pointer_uint, P, C.POINTER(U64))
    try:
        while perf_counter() - start < seconds and (stopped is None or not stopped.is_set()):
            call(capture, 5, "WASAPI packet size", (pointer_uint,), C.byref(count))
            if not count.value:
                sleep(.005)
                continue
            call(capture, 3, "WASAPI buffer", get_buffer, C.byref(data), C.byref(frames),
                 C.byref(flags), None, C.byref(stamp))
            try:
                at = stamp.value / 10_000_000
                if first is None:
                    first = at
                if (flags.value & 4 or (total and flags.value & 1)
                        or not at or abs(at - first - total / RATE) > .020):
                    problems += 1
                if flags.value & 2:
                    pcm = bytes(frames.value * FRAME_BYTES)
                else:
                    pcm = C.string_at(data, frames.value * FRAME_BYTES)
                wav.writeframesraw(pcm)
                total += frames.value
            finally:
                call(capture, 4, "WASAPI buffer release", (UINT,), frames.value)
    except KeyboardInterrupt:
        pass
    info = {"first_sample_qpc": first, "frames": total, "sample_rate": RATE,
            "timestamp_discontinuities": problems}
    clock.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    if first is None:
        raise OSError("WASAPI delivered no audio data. Check the playback or line-in path.")
    return info


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    parser.add_argument("clock", type=Path)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--line-input", action="store_true",
                        help="Windows default capture device instead of playback loopback")
    args = parser.parse_args(argv)
    if not 0 < args.seconds <= 120:
        parser.error("--seconds must be between 0 and 120.")
    try:
        print(record(args.wav, args.clock, args.seconds, line_input=args.line_input))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Audio timing: {describe(error)}\n")


if __name__ == "__main__":
    main()
