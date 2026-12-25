"""Windows error texts come in the language of the PC. The logs are English: add the code and what it means."""

import errno
import re
from pathlib import Path

# WinMM results (midiInStop and friends): the same numbers for input and output.
MMSYSERR = {
    1: "MMSYSERR_ERROR: unspecified MIDI error",
    2: "MMSYSERR_BADDEVICEID: the device number no longer exists",
    3: "MMSYSERR_NOTENABLED: the driver could not be enabled",
    4: "MMSYSERR_ALLOCATED: the device is already used by another program",
    5: "MMSYSERR_INVALHANDLE: the connection is no longer valid",
    6: "MMSYSERR_NODRIVER: no driver, usually because the device is gone",
    7: "MMSYSERR_NOMEM: not enough memory",
    8: "MMSYSERR_NOTSUPPORTED: not supported",
    10: "MMSYSERR_INVALFLAG: invalid flag",
    11: "MMSYSERR_INVALPARAM: invalid parameter",
    64: "MIDIERR_UNPREPARED: buffer not prepared",
    65: "MIDIERR_STILLPLAYING: still playing",
    67: "MIDIERR_NOTREADY: the hardware is busy",
    68: "MIDIERR_NODEVICE: the port is no longer connected",
}

# Win32 error codes this program can meet.
WINDOWS = {
    2: "file not found",
    3: "path not found",
    5: "access denied",
    6: "invalid handle",
    8: "not enough memory",
    31: "a device is not working",
    32: "the file is in use by another program",
    87: "invalid parameter",
    112: "the disk is full",
    183: "the file or name exists already",
    1167: "the device is not connected",
    1223: "cancelled by the user",
    1314: "a required right is missing",
}


def windows(code) -> str:
    """'WinError 5: access denied' for a Win32 error number."""
    return f"WinError {code}: {WINDOWS.get(code, 'Windows error')}"


def midi(operation: str, code: int, localized: str = "") -> str:
    """'midiInStop: error 6 (MMSYSERR_NODRIVER: ...) - <text of Windows>'."""
    text = f"{operation}: error {code} ({MMSYSERR.get(code, 'MIDI error')})"
    return f"{text} - {localized}" if localized else text


def describe(error) -> str:
    """The text of an exception for the English log; an error of Windows gets its code and an English explanation."""
    if not isinstance(error, OSError):
        return str(error)
    code = getattr(error, "winerror", None)
    if code is not None:
        where = f" [{error.filename}]" if error.filename else ""
        return f"{windows(code)} - {error.strerror}{where}"
    if error.errno is not None:
        where = f" [{error.filename}]" if error.filename else ""
        return f"{errno.errorcode.get(error.errno, 'errno')} {error.errno}: {error.strerror}{where}"
    return str(error)


USER_FOLDER = "<user folder>"
_ANY_USER = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!Public\b)[^\\/:*?\"<>|\r\n]+", re.IGNORECASE)
_HOME = None


def without_user(text, home=None):
    """The text with <user folder> instead of the folder that carries the Windows user name. For every log."""
    global _HOME
    if ":\\" not in text and ":/" not in text:
        return text
    if home is None:
        if _HOME is None:
            _HOME = _folder_pattern(Path.home())
        pattern = _HOME
    else:
        pattern = _folder_pattern(home)
    return _ANY_USER.sub(USER_FOLDER, pattern.sub(lambda _match: USER_FOLDER, text))


def _folder_pattern(folder):
    parts = [re.escape(part) for part in re.split(r"[\\/]+", str(folder)) if part]
    return re.compile(r"[\\/]+".join(parts) + r"(?![^\\/\s\"'<>|:*?,;)\]])", re.IGNORECASE)
