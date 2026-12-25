"""Read the supported Rekordbox transport fields with Windows read-only rights."""

import ctypes as C
import math
import struct
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from time import perf_counter

from .supported_builds import UnsupportedBuild, identify


EXECUTABLE = "rekordbox.exe"
SAMPLE_RATE = 44100
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000     # image name only: no right to read memory


class ProcessEntry(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t),
                ("module_id", W.DWORD), ("threads", W.DWORD), ("parent", W.DWORD),
                ("priority", W.LONG), ("flags", W.DWORD), ("name", W.WCHAR * 260)]


class ModuleInfo(C.Structure):
    _fields_ = [("base", C.c_void_p), ("image_size", W.DWORD), ("entry_point", C.c_void_p)]


def _function(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = args
    return fn


class WindowsProcess:
    def __init__(self):
        if C.sizeof(C.c_void_p) != 8:
            raise OSError("The Rekordbox runtime diagnosis requires 64-bit Python.")
        dll = C.WinDLL("kernel32", use_last_error=True)
        self.snapshot = _function(dll, "CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)
        self.close = _function(dll, "CloseHandle", W.BOOL, W.HANDLE)
        self.open = _function(dll, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        self.image = _function(dll, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD,
                               W.LPWSTR, C.POINTER(W.DWORD))
        self.read_memory = _function(dll, "ReadProcessMemory", W.BOOL, W.HANDLE, C.c_void_p, W.LPVOID,
                                     C.c_size_t, C.POINTER(C.c_size_t))
        self.exit_code = _function(dll, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))
        self.process_entries = tuple(_function(dll, name, W.BOOL, W.HANDLE, C.POINTER(ProcessEntry))
                                     for name in ("Process32FirstW", "Process32NextW"))
        self.enumerate_modules = _function(dll, "K32EnumProcessModules", W.BOOL, W.HANDLE,
                                           C.POINTER(W.HMODULE), W.DWORD, C.POINTER(W.DWORD))
        self.module_path = _function(dll, "K32GetModuleFileNameExW", W.DWORD, W.HANDLE, W.HMODULE,
                                      W.LPWSTR, W.DWORD)
        self.module_info = _function(dll, "K32GetModuleInformation", W.BOOL, W.HANDLE, W.HMODULE,
                                      C.POINTER(ModuleInfo), W.DWORD)
        self.handle = None

    def entries(self, flags, pid, structure, functions):
        handle = self.snapshot(flags, pid)
        if handle == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())
        try:
            first, next_entry = functions
            entry = structure()
            entry.size = C.sizeof(entry)
            more = first(handle, C.byref(entry))
            while more:
                yield entry
                more = next_entry(handle, C.byref(entry))
            error = C.get_last_error()
            if error not in (0, 18):  # ERROR_NO_MORE_FILES
                raise C.WinError(error)
        finally:
            self.close(handle)

    def __enter__(self):
        pids = [p.pid for p in self.entries(2, 0, ProcessEntry, self.process_entries)
                if p.name.casefold() == EXECUTABLE]
        if len(pids) != 1:
            raise OSError(f"Exactly one running Rekordbox instance expected. Found: {len(pids)}.")
        self.pid = pids[0]
        # Step 1: the build is identified with a handle that cannot read memory.
        light = self.open(PROCESS_QUERY_LIMITED_INFORMATION, False, self.pid)
        if not light:
            raise C.WinError(C.get_last_error())
        try:
            name = C.create_unicode_buffer(32768)
            size = W.DWORD(len(name))
            if not self.image(light, 0, name, C.byref(size)):
                raise C.WinError(C.get_last_error())
        finally:
            self.close(light)
        exe = Path(name.value)
        if exe.name.casefold() != EXECUTABLE:
            raise ValueError("The running process is not Rekordbox.")
        self.build = identify(exe)           # raises UnsupportedBuild: no read handle exists yet
        # Step 2: only now a read handle is opened.
        self.handle = self.open(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, self.pid)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        try:
            module = self.main_module(exe)
            self.base = module.base
            if not self.base or any(chain[0] + 8 > module.image_size for deck in self.build.deck_layout
                                    for chain in deck):
                raise UnsupportedBuild(self.build.version)      # built differently: go on without the extras
        except BaseException:
            self.__exit__()
            raise
        return self

    def main_module(self, exe):
        # PSAPI returns the main executable first. Its path must match the fingerprinted file.
        module, needed = W.HMODULE(), W.DWORD()
        if not self.enumerate_modules(self.handle, C.byref(module), C.sizeof(module), C.byref(needed)):
            raise C.WinError(C.get_last_error())
        name = C.create_unicode_buffer(32768)
        size = self.module_path(self.handle, module, name, len(name)) if module else 0
        if needed.value < C.sizeof(module) or not 0 < size < len(name) or Path(name.value).resolve() != exe.resolve():
            raise OSError("The running Rekordbox main module could not be identified clearly.")
        info = ModuleInfo()
        if not self.module_info(self.handle, module, C.byref(info), C.sizeof(info)):
            raise C.WinError(C.get_last_error())
        return info

    def __exit__(self, *_):
        if self.handle:
            self.close(self.handle)
            self.handle = None

    def read(self, address, nbytes):
        if not 0x10000 <= address <= 0x00007FFFFFFFFFFF - nbytes:
            raise ValueError("Null pointer or address outside the user address space.")
        target = C.create_string_buffer(nbytes)
        copied = C.c_size_t()
        if not self.read_memory(self.handle, address, target, nbytes, C.byref(copied)):
            raise C.WinError(C.get_last_error())
        if copied.value != nbytes:
            raise OSError("Incomplete Rekordbox memory read.")
        return target.raw

    def ensure_alive(self):
        state = W.DWORD()
        if not self.exit_code(self.handle, C.byref(state)):
            raise C.WinError(C.get_last_error())
        if state.value != 259:  # STILL_ACTIVE
            raise OSError("Rekordbox was closed. Restart the diagnosis for the new process.")


@dataclass(frozen=True)
class Transport:
    bpm: float | None = None
    sample: int | None = None
    analysis_path: Path | None = None


def _resolve(read, base, chain):
    for offset in chain:
        base, = struct.unpack("<Q", read(base + offset, 8))
        if not 0x10000 <= base <= 0x00007FFFFFFFFFFF:
            raise ValueError("Rekordbox pointer is not initialized.")
    return base


def _track_path(read, base, chain):
    address = _resolve(read, base, chain)
    entry = read(address, 500)
    end = entry.find(b"\0")
    if end <= 0:
        return None
    name = PureWindowsPath(entry[:end].decode("utf-8"))
    if (len(name.drive) == 2 and name.drive.endswith(":") and name.is_absolute()
            and name.name.casefold() == "anlz0000.dat"):
        return Path(name)
    return None


def read_transport(read, base, layout):
    transport, analysis = layout
    try:
        first_path = _track_path(read, base, analysis)
    except (OSError, ValueError):
        first_path = None
    try:
        root = _resolve(read, base, transport)
        values = read(root + 0x130, 0x74)
    except (OSError, ValueError):
        return Transport(analysis_path=first_path)
    sample, = struct.unpack_from("<q", values)
    bpm, = struct.unpack_from("<f", values, 0x70)
    if first_path is not None:
        try:
            if first_path != _track_path(read, base, analysis):
                return Transport()
        except (OSError, ValueError):
            return Transport()
    return Transport(round(bpm, 6) if math.isfinite(bpm) and 20 <= bpm <= 400 else None,
                     sample if 0 <= sample < SAMPLE_RATE * 60 * 60 * 24 else None, first_path)


def read_pair(process):
    process.ensure_alive()
    start = perf_counter()
    decks = [read_transport(process.read, process.base, layout) for layout in process.build.deck_layout]
    return decks, start, perf_counter()
