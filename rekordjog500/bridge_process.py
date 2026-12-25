"""The window starts the bridge as a process of its own and talks to it over a pipe.

The window never touches MIDI. It starts the bridge with the same arguments as the batch file
(`1 - REKORDJOG STARTEN.bat`, checked by a test) plus `--fenster`, reads its messages and ends
it with a STOP line on stdin. If the window dies, the pipe closes and the bridge ends itself.
"""

import os
import subprocess
import sys
import threading
from pathlib import Path

from .pfade import BRIDGE, FROZEN, LOGS, ROOT, own_command
from .texte import t

# Exactly the arguments of "1 - REKORDJOG STARTEN.bat" (tests/test_window.py compares them).
BRIDGE_ARGUMENTS = (
    "--ddj-sx-jog-test", "--hercules-port", "--sx-protocol", "--mixer-mapping", "--mixer-utility",
    "--deck-mapping", "--pad-mapping", "--effects-mapping", "--mixer-pad-feedback",
    "--pad-metadata-colors", "--browser-ring-midi", "hercules", "--browser-ring-beat",
    "--beat-offset-ms", "0", "--beatmatch-guide", "--latency-log", r"captures\rekordjog.csv",
)
STOP_WAIT_S = 8.
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def python_executable():
    """python.exe next to the running interpreter (the window itself usually runs under pythonw)."""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if exe.name.lower() == "pythonw.exe" and console.is_file() else exe)


def bridge_arguments():
    """The same for the .exe, only the log goes into the user's folder."""
    return (*BRIDGE_ARGUMENTS[:-1], str(LOGS / "rekordjog.csv")) if FROZEN else BRIDGE_ARGUMENTS


def bridge_command():
    return own_command(BRIDGE, *bridge_arguments(), "--fenster", python=python_executable())


class BridgeProcess:
    def __init__(self, on_line, on_exit, command=None, cwd=ROOT):
        self.on_line, self.on_exit = on_line, on_exit
        self.command = command if command is not None else bridge_command()
        self.cwd = cwd
        self.process = None
        self.reader = None

    @property
    def alive(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        if self.alive:
            raise RuntimeError(t("br.err.already_running_proc"))
        environment = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.process = subprocess.Popen(
            self.command, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env=environment, creationflags=CREATE_NO_WINDOW)
        self.reader = threading.Thread(target=self.read, args=(self.process,), name="bruecke-ausgabe",
                                       daemon=True)
        self.reader.start()

    def read(self, process):
        for raw in process.stdout:
            self.on_line(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        self.on_exit(process.wait())

    def request_stop(self):
        """Ask the bridge to end like Ctrl+C (LEDs off, ports closed). Does not wait."""
        process = self.process
        if process is None or process.poll() is not None:
            return
        try:
            process.stdin.write(b"STOP\n")
            process.stdin.flush()
        except (OSError, ValueError):
            pass

    def stop(self, timeout=STOP_WAIT_S):
        """STOP and wait. True if the bridge ended by itself, False if it had to be terminated."""
        self.request_stop()
        process = self.process
        if process is None:
            return True
        try:
            process.wait(timeout)
            return True
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(3)
            except subprocess.TimeoutExpired:
                process.kill()
            return False
