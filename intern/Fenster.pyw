r"""Starts the window (no console). Every error is shown and written into a file.

It stands on its own on purpose: even when the package rekordjog500 fails to load there is a message
and an entry in %LOCALAPPDATA%\RekordJog\window-errors.txt.
"""

import os
import re
import sys
import time
import traceback


def fallback_report(text):
    try:
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        folder = os.path.join(base, "RekordJog")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "window-errors.txt")
        with open(path, "a", encoding="utf-8") as stream:
            entry = f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ({sys.executable})\n{text.rstrip()}\n\n"
            stream.write(re.sub(re.escape(os.path.expanduser("~")), "<user folder>", entry, flags=re.IGNORECASE))
    except Exception:
        path = None
    if os.environ.get("REKORDJOG_NO_MESSAGEBOX"):
        return
    try:
        import ctypes

        where = f"\n\nDetails are in:\n{path}" if path else ""
        last = text.strip().splitlines()[-1] if text.strip() else ""
        ctypes.windll.user32.MessageBoxW(
            0, f"The window could not be started.\n\n{last}{where}", "Inpulse 500 Bridge Rekordbox", 0x10 | 0x40000)
    except Exception:
        pass


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        os.chdir(root)
        sys.path.insert(0, root)
        sys.dont_write_bytecode = True
        from rekordjog500 import fenster, startfehler

        startfehler.note_start()
        return fenster.main()
    except SystemExit:
        raise
    except BaseException:
        fallback_report(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
