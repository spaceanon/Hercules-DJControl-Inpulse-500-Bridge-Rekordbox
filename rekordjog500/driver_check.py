"""Does the virtual MIDI driver (teVirtualMIDI) really work? Create a test port and close it again.

Looking for the DLL is not enough: after the driver is removed (pnputil /delete-driver) the DLLs stay in
System32 and every port fails. The test runs in a short process of its own, so no DLL stays loaded in the
window (the loopMIDI installer can replace it), and it is skipped while a bridge runs: a running bridge
proves that the driver works, and no extra MIDI device appears next to its ports.
"""

import os
import subprocess
import sys

from .pfade import DRIVER, ROOT, own_command
from .single_instance import BRIDGE_MUTEX, exists

TEST_PORT = "Inpulse Bridge Test {pid}"     # own name (31 characters at most), never a port of the bridge
TIMEOUT_S = 20.


def bridge_running(name=BRIDGE_MUTEX) -> bool:
    """Is a bridge running? Only opens the mutex, never creates it (a starting bridge must stay "first")."""
    return exists(name)


def probe() -> bool:
    """Create a test port and close it (in this process)."""
    from .virtualmidi import VirtualMidiDevice

    try:
        with VirtualMidiDevice(TEST_PORT.format(pid=os.getpid())):
            return True
    except OSError:
        return False


def driver_works(run=subprocess.run, running=bridge_running) -> bool:
    if sys.platform != "win32":
        return False
    if running():
        return True
    try:
        done = run(own_command(DRIVER), cwd=ROOT, timeout=TIMEOUT_S,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


if __name__ == "__main__":
    raise SystemExit(0 if probe() else 1)
