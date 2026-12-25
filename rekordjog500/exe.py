"""What "Inpulse 500 Bridge Rekordbox.exe" does: the window, or one of the tasks the window and the bridge start it for (pfade.py).

The bridge takes its usual arguments and the few the tests need. The measuring tools are not in the .exe, so their
switches are refused here instead of failing later.
"""

import os
import sys

from .pfade import BRIDGE, DRIVER, PORTS

TEST_ARGUMENTS = ("--input", "--controller-led-output", "--settings-file")


def pipes():
    """Text pipes like those of `python -u` with UTF-8. The .exe has no console: without a pipe the output goes nowhere."""
    for name, mode in (("stdin", "r"), ("stdout", "w"), ("stderr", "w")):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, mode, encoding="utf-8"))
        elif mode == "w":
            stream.reconfigure(encoding="utf-8", errors="replace", write_through=True)
        else:
            stream.reconfigure(encoding="utf-8", errors="replace")


def forget_dll_folder():
    """The starter of the .exe points Windows to its own DLL folder, and every program started from here (Rekordbox,
    the loopMIDI installer) would inherit that."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)


def bridge(arguments):
    from .bridge_process import bridge_arguments

    known = {word for word in (*bridge_arguments(), "--fenster", *TEST_ARGUMENTS) if word.startswith("--")}
    unknown = [word for word in arguments if word.startswith("--") and word.split("=")[0] not in known]
    if unknown:
        print(f"Not available in the .exe: {' '.join(unknown)}", file=sys.stderr)
        return 2
    from .__main__ import main as run

    return run(arguments)


def midi_ports():
    import json

    from .winmm import Midi

    midi = Midi()
    print(json.dumps([[port.name for port in midi.ports(side)] for side in ("In", "Out")]))
    return 0


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    forget_dll_folder()
    task = arguments[0] if arguments else ""
    if task in (BRIDGE, PORTS, DRIVER):
        pipes()
        if task == BRIDGE:
            return bridge(arguments[1:])
        if task == PORTS:
            return midi_ports()
        from .driver_check import probe

        return 0 if probe() else 1
    from .fenster import main as window

    return window(arguments)
