"""What the window shows as status: the Hercules, Rekordbox and its version. Reads, never writes."""

from dataclasses import dataclass
from pathlib import Path

from .winmm import Midi, hercules_ports


def hercules_connected(midi=None) -> bool:
    """True if Windows lists the real Hercules (WinMM), found the same way as in the bridge (also "2- DJControl ...").
    A port that is in use is still listed."""
    try:
        if midi is None:
            midi = Midi()
        return bool(hercules_ports(midi.ports("In")))
    except OSError:
        return False


@dataclass(frozen=True)
class RekordboxState:
    running: bool = False
    version: str | None = None         # as shown, e.g. "7.2.14"
    supported: bool = False
    notice: str | None = None          # what is off in an unsupported version


def rekordbox_path():
    """Image path of the running rekordbox.exe (process list and image name only), else None."""
    import ctypes as C
    from ctypes import wintypes as W

    from .runtime_memory import EXECUTABLE, PROCESS_QUERY_LIMITED_INFORMATION, ProcessEntry, WindowsProcess

    process = WindowsProcess()
    try:
        pids = [entry.pid for entry in process.entries(2, 0, ProcessEntry, process.process_entries)
                if entry.name.casefold() == EXECUTABLE]
    except OSError:
        return None
    for pid in pids:
        handle = process.open(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            continue
        try:
            name = C.create_unicode_buffer(32768)
            size = W.DWORD(len(name))
            if process.image(handle, 0, name, C.byref(size)):
                return Path(name.value)
        finally:
            process.close(handle)
    return None


def rekordbox_state(path=None, *, identify=None, version_of=None) -> RekordboxState:
    """State of the running Rekordbox. The build is checked from the file; no process memory is read."""
    from .supported_builds import UnsupportedBuild, identify as identify_build, short_version

    path = rekordbox_path() if path is None else path
    if path is None:
        return RekordboxState()
    identify = identify or identify_build
    try:
        build = identify(path)
    except UnsupportedBuild as error:
        return RekordboxState(True, short_version(error.version) if error.version else None, False, error.notice)
    return RekordboxState(True, short_version(build.version), True)


def rekordbox_running() -> bool:
    """Is any rekordbox.exe in the process list? Counts even when Windows does not tell its path."""
    from .runtime_memory import EXECUTABLE, ProcessEntry, WindowsProcess

    process = WindowsProcess()
    try:
        return any(entry.name.casefold() == EXECUTABLE
                   for entry in process.entries(2, 0, ProcessEntry, process.process_entries))
    except OSError:
        return rekordbox_path() is not None
