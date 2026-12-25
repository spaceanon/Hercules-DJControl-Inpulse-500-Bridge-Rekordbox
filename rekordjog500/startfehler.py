r"""Start problems of the window must never be silent (pythonw has no console).

`report` writes the details to %LOCALAPPDATA%\RekordJog\window-errors.txt and shows a short message.
Everything here is defensive: it must work even when almost nothing else does.
"""

import os
import sys
import time
import traceback
from pathlib import Path

from .pfade import APP_NAME

ERROR_FILE = "window-errors.txt"
START_FILE = "window-start.txt"
TITLE = APP_NAME


def log_directory() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / "AppData" / "Local") / "RekordJog"


def clean(text):
    from .errors import without_user

    return without_user(text)


def note_start(name=START_FILE):
    """One line per start (overwritten): which Python started the window and when. Never raises."""
    try:
        folder = log_directory()
        folder.mkdir(parents=True, exist_ok=True)
        text = f"{time.strftime('%Y-%m-%d %H:%M:%S')} Window started with {sys.executable} ({sys.version.split()[0]})\n"
        (folder / name).write_text(clean(text), encoding="utf-8")
    except Exception:
        pass


def write_error(details: str, name=ERROR_FILE):
    """Append the details to the error file; returns its path or None."""
    try:
        folder = log_directory()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        with path.open("a", encoding="utf-8") as stream:
            stream.write(clean(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ({sys.executable})\n{details.rstrip()}\n\n"))
        return path
    except Exception:
        return None


def message_box(text: str, title: str = TITLE):
    if os.environ.get("REKORDJOG_NO_MESSAGEBOX"):         # for the tests: nobody is there to click
        return False
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10 | 0x40000)   # error icon, topmost
        return True
    except Exception:
        return False


def report(error: BaseException | str, message: str | None = None):
    """Log the error and tell the user where to look. Returns the log path (or None)."""
    try:
        from .texte import choose, set_language, t

        set_language(choose(None))                 # nothing else works yet: English
        message = message or t("start.failed")
        details_text = lambda path: t("start.details", path=path)
    except Exception:
        message = message or "The window could not be started."
        details_text = lambda path: f"\n\nDetails are in:\n{path}"
    details = error if isinstance(error, str) else "".join(
        traceback.format_exception(type(error), error, error.__traceback__))
    path = write_error(details)
    short = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
    where = details_text(path) if path is not None else ""
    message_box(f"{message}\n\n{short}{where}")
    return path
