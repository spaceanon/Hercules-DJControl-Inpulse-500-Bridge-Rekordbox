r"""Start with Windows: one value in the per-user Run key (no administrator rights), set and removed completely.

HKCU\Software\Microsoft\Windows\CurrentVersion\Run, value "Inpulse 500 Bridge Rekordbox"
(up to 0.9.21 "RekordJog", replace_old). Nothing else is written anywhere.
The command starts the window without a console and tells it that Windows started it (`--autostart`).
"""

import sys
from pathlib import Path

from .pfade import APP_NAME, FROZEN, ROOT

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = APP_NAME
OLD_VALUE_NAME = "RekordJog"


def windowless_python(executable=None):
    exe = Path(executable or sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.is_file() else exe)


def target(root=ROOT):
    """The file the entry starts: the .exe or intern\\Fenster.pyw."""
    return str(Path(sys.executable).resolve() if FROZEN else Path(root) / "intern" / "Fenster.pyw")


def command(executable=None, root=ROOT):
    if FROZEN:
        return f'"{target()}" --autostart'
    return f'"{windowless_python(executable)}" -B "{target(root)}" --autostart'


def _winreg():
    import winreg

    return winreg


def is_set(key=RUN_KEY) -> bool:
    """Is there an entry, and does it start this very program? One of another folder or edition does not count: ticking
    the box replaces it."""
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            text = str(winreg.QueryValueEx(handle, VALUE_NAME)[0])
        return target().casefold() in text.casefold()
    except OSError:
        return False


def enable(key=RUN_KEY, text=None) -> None:
    winreg = _winreg()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
        winreg.SetValueEx(handle, VALUE_NAME, 0, winreg.REG_SZ, text or command())
    _delete(OLD_VALUE_NAME, key)


def disable(key=RUN_KEY) -> None:
    """Remove the value, also the one with the old name; a missing value or key is fine."""
    for name in (VALUE_NAME, OLD_VALUE_NAME):
        _delete(name, key)


def replace_old(key=RUN_KEY) -> bool:
    """An entry with the old name becomes one with the new name that starts this program. True: there was one."""
    if not _exists(OLD_VALUE_NAME, key):
        return False
    if _exists(VALUE_NAME, key):
        _delete(OLD_VALUE_NAME, key)
    else:
        enable(key)                     # writes the new one first: a failure in between never loses the entry
    return True


def _exists(name, key):
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            winreg.QueryValueEx(handle, name)
        return True
    except FileNotFoundError:
        return False


def _delete(name, key):
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.DeleteValue(handle, name)
    except FileNotFoundError:
        pass
