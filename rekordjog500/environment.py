import os
import json
import re
import subprocess
import sys
import winreg
from pathlib import Path
from time import perf_counter, sleep

from .errors import describe
from .pfade import FROZEN, PORTS, own_command


# A child must never inherit the bridge's stdin: with --fenster that is the pipe the window talks through, and a
# thread of the bridge sits in a blocking read on it. Windows serializes calls on one synchronous handle, so the
# child's start-up (it asks the handle for its type) waits for that read and never answers (Phase 31).
NO_STDIN = {"stdin": subprocess.DEVNULL}


# By its fixed place: a PATH without it (damaged, or cut short) must not keep the bridge from starting.
POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def rekordbox_running(*, include_agent: bool = False) -> bool:
    names = "rekordbox,rekordboxAgent" if include_agent else "rekordbox"
    result = subprocess.run([
        POWERSHELL, "-NoProfile", "-NonInteractive", "-Command",
        f"if (Get-Process -Name {names} -ErrorAction SilentlyContinue) "
        "{ exit 3 }; exit 0",
    ], creationflags=subprocess.CREATE_NO_WINDOW, **NO_STDIN)
    if result.returncode == 3:
        return True
    result.check_returncode()
    return False


def watch_rekordbox_session(stop, on_disconnect):
    """Watch process generations without polling the MIDI callback or desktop."""
    from .runtime_memory import EXECUTABLE, ProcessEntry, WindowsProcess

    process = WindowsProcess()
    previous = frozenset()
    while not stop.is_set():
        try:
            current = frozenset(entry.pid for entry in process.entries(
                2, 0, ProcessEntry, process.process_entries) if entry.name.casefold() == EXECUTABLE)
        except OSError:
            pass
        else:
            if previous and current != previous:
                on_disconnect()
            previous = current
        stop.wait(1)


def wait_for_rekordbox_port(name: str) -> None:
    wait_for_rekordbox_ports(name)


PORT_CHECK = ("import json; from rekordjog500.winmm import Midi; m = Midi(); "
              "print(json.dumps([[p.name for p in m.ports(d)] for d in ('In', 'Out')]))")


def query_midi_ports(timeout: float):
    """([input names], [output names]) as a fresh process sees them; subprocess.TimeoutExpired when it is silent."""
    command = own_command(PORTS) if FROZEN else [sys.executable, "-B", "-c", PORT_CHECK]
    result = subprocess.run(command, capture_output=True, timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW, **NO_STDIN)
    if result.returncode:
        raise OSError((result.stderr.decode(errors="replace").strip().splitlines() or ["WinMM error"])[-1])
    inputs, outputs = json.loads(result.stdout)
    return inputs, outputs


def wait_for_rekordbox_ports(*names: str, timeout: float = 8) -> None:
    # Test the complete port set from the same fresh client after publication.
    deadline = perf_counter() + timeout
    details = "no result"
    while (remaining := deadline - perf_counter()) > 0:
        try:
            inputs, outputs = query_midi_ports(min(2., remaining))
            missing = [(name, inputs.count(name), outputs.count(name)) for name in names
                       if inputs.count(name) != 1 or outputs.count(name) != 1]
            if not missing:
                return
            details = ", ".join(f"{name} (IN {rx}, OUT {tx})" for name, rx, tx in missing)
        except OSError as error:
            details = describe(error)
        except subprocess.TimeoutExpired:
            details = "the WinMM query did not answer"
        except ValueError:
            details = "WinMM query with an invalid answer"
        sleep(max(0., min(.10, deadline - perf_counter())))
    raise OSError(f"WinMM ports are not clearly visible as input and output: {details}.")


def installations() -> list[tuple[str, Path]]:
    candidates = set()
    for base in {os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"),
                 os.environ.get("ProgramFiles(x86)")} - {None}:
        for parent in ("rekordbox", "Pioneer", "AlphaTheta", ""):
            path = Path(base) / parent
            candidates.update(path.glob("rekordbox*/rekordbox.exe"))
            candidates.update(path.glob("rekordbox*/binary/rekordbox.exe"))
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for base in ("SOFTWARE", "SOFTWARE\\WOW6432Node"):
            key = base + r"\Microsoft\Windows\CurrentVersion\Uninstall"
            for entry in registry_subkeys(hive, key):
                try:
                    with winreg.OpenKey(hive, key + "\\" + entry) as item:
                        if "rekordbox" not in winreg.QueryValueEx(item, "DisplayName")[0].lower():
                            continue
                        location = winreg.QueryValueEx(item, "InstallLocation")[0]
                except OSError:
                    continue
                if location:
                    for child in ("rekordbox.exe", "binary/rekordbox.exe"):
                        candidate = Path(location) / child
                        if candidate.is_file():
                            candidates.add(candidate)
    found = []
    for path in candidates:
        version = re.search(r"rekordbox\s+(\d+(?:\.\d+)+)", str(path), re.IGNORECASE)
        if version:
            found.append((version[1], path))
        else:
            found.append(("unknown", path))
    return sorted(found, key=lambda x: (
        tuple(int(p) for p in x[0].split(".") if p.isdigit()), str(x[1])), reverse=True)


def registry_subkeys(hive, key: str) -> list[str]:
    try:
        with winreg.OpenKey(hive, key) as handle:
            return [winreg.EnumKey(handle, index) for index in range(winreg.QueryInfoKey(handle)[0])]
    except OSError:
        return []


def support_text(path) -> str:
    """One line: is this installation one the bridge may read from (ring, guide, track end)?"""
    from .supported_builds import UnsupportedBuild, identify

    try:
        identify(path)
    except UnsupportedBuild as error:
        return error.notice
    return "supported: ring, guide, track-end warning and stored pad colors available."


def report() -> None:
    win = sys.getwindowsversion()
    print(f"Windows Build {win.build}, Python {sys.version.split()[0]} ({sys.executable})")
    installed = installations()
    for index, (version, path) in enumerate(installed):
        print(f"Rekordbox {version}{' (newest installation found)' if index == 0 else ''}: {path}")
        print("  " + support_text(path))
    if not installed:
        print("Rekordbox: no installation found.")
    loopmidi = {
        Path(base) / "Tobias Erichsen" / "loopMIDI" / "loopMIDI.exe"
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if base
    }
    for path in sorted(p for p in loopmidi if p.is_file()):
        print(f"loopMIDI: {path}")
    asio = {
        name for key in (r"SOFTWARE\ASIO", r"SOFTWARE\WOW6432Node\ASIO")
        for name in registry_subkeys(winreg.HKEY_LOCAL_MACHINE, key)
        if "hercules" in name.lower() or "inpulse" in name.lower()
    }
    print("Hercules ASIO: " + (", ".join(sorted(asio)) or "no registry entry found"))
    pioneer = Path(os.environ["APPDATA"]) / "Pioneer"
    for path in sorted(pioneer.glob("rekordbox*/MidiMappings/*.csv")):
        print(f"User mapping: {path.name} ({path.stat().st_size} bytes) in {path.parent.parent.name}")
