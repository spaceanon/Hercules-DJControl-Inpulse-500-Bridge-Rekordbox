"""Where everything lies, and how the program starts itself again: the only module that knows about the .exe.

Two editions share one source: started with Python from the project folder ("source"), or as
"Inpulse 500 Bridge Rekordbox.exe" ("exe", built with bau/bauen.py). Settings and profiles are the same file for both (settings.py).

                    source                          exe
    logs            captures\\ in the project        %LOCALAPPDATA%\\RekordJog\\logs
    library key     lokal\\pad-farben\\library.cpp    stored-colors\\library-key.txt next to the .exe
    a new process   python -B -m rekordjog500 ...    the .exe --bridge ...
"""

import os
import sys
from pathlib import Path

# What the user reads everywhere. The package, the folder of the settings and the names of the mutexes keep the old name
# "RekordJog": settings and profiles stay where they are, and an older version that is still open is recognized.
APP_NAME = "Inpulse 500 Bridge Rekordbox"

FROZEN = bool(getattr(sys, "frozen", False))
EDITION = "exe" if FROZEN else "source"
PACKAGE = Path(__file__).resolve().parent
# The folder with mappings, guides and licenses.
ROOT = Path(sys.executable).resolve().parent if FROZEN else PACKAGE.parent
WINDOW_ICON = PACKAGE / "window.ico"          # only in the .exe edition, drawn by bau/bau_symbol.py
SQLCIPHER = PACKAGE.parent / "data" / "sqlcipher-pad.dll"
# Without this file the stored pad colors switch themselves off, everything else works.
KEY_SOURCE = ROOT / "stored-colors" / "library-key.txt" if FROZEN else ROOT / "lokal" / "pad-farben" / "library.cpp"


def user_directory() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / "AppData" / "Local") / "RekordJog"


LOGS = user_directory() / "logs" if FROZEN else ROOT / "captures"

# Second starts of the .exe: argument -> what `python` gets in the source edition (exe.py answers the first ones).
BRIDGE, PORTS, DRIVER = "--bridge", "--midi-ports", "--driver-check"
SOURCE_ARGUMENTS = {BRIDGE: ("-u", "-B", "-m", "rekordjog500"), DRIVER: ("-B", "-m", "rekordjog500.driver_check")}


def own_command(what, *arguments, python=None):
    """The command that starts this program again for one of its other tasks."""
    if FROZEN:
        return [sys.executable, what, *arguments]
    return [python or sys.executable, *SOURCE_ARGUMENTS[what], *arguments]
