"""The button "Create error report": one ZIP on the desktop, for the user to look at and to send themselves.

Nothing is sent from here. Inside: the newest bridge logs, the messages of the window, the settings, versions, the
result of the setup check and of the mapping check. Never inside: the Rekordbox library, account data, keys, track
names, music paths. Every line goes through `Cleaner`, which also takes the Windows user name out of paths.
"""

import ctypes as C
import json
import os
import platform
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from .errors import USER_FOLDER, describe
from .pfade import EDITION, LOGS, ROOT
from .settings import FILE_NAME, parse, settings_directory

NEWEST_LOGS = 3
LOG_BYTES = 40_000_000             # of a longer log: the beginning and the end, half of this each
MUSIC = "mp3|wav|wave|flac|aif|aiff|aifc|m4a|m4p|aac|alac|ogg|oga|opus|wma|mp4|m4v|mov|avi|mkv|dat|ext|2ex|edb|db|anlz"
DRIVER_CLASSES = (r"SYSTEM\CurrentControlSet\Control\Class\{4d36e96c-e325-11ce-bfc1-08002be10318}",
                  r"SYSTEM\CurrentControlSet\Control\Class\{36fc9e60-c465-11cf-8056-444553540000}")
DRIVERS = re.compile(r"hercules|guillemot|djcontrol|virtualmidi|loopmidi|erichsen", re.IGNORECASE)


class Cleaner:
    """Takes everything personal out of a text. In doubt a path goes, the rest of the line stays."""

    # A file with one of these endings goes with everything before it up to a quote or a colon: titles contain blanks,
    # brackets, commas and apostrophes.
    FILES = re.compile(rf"(?:[A-Za-z]:(?=[\\/]))?[^\r\n\"<>|*?:]*\.(?:{MUSIC})\b", re.IGNORECASE)
    # Any other absolute path, just as far, for the same reason ...
    PATHS = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]:[\\/]|\\\\(?=[^\s\\/]))(?:(?![A-Za-z]:[\\/])[^\r\n\"<>|*?:])*")
    # ... except in the folders of programs, where the path ends at its last part and the text behind it stays.
    PROGRAM_PATH = re.compile(r"[A-Za-z]:[\\/](?:[^\"<>|*?:;,()\[\]\\/]*(?: \(x86\))?[\\/])*[^\s\"<>|*?:;,()\[\]\\/]*")
    MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
    # keys and tokens; digits alone and MIDI bytes ("90 0B 7F") are none
    KEYS = re.compile(r"\b(?=[A-Za-z0-9_+/-]*\d)(?=[A-Za-z0-9_+/-]*[A-Za-z])[A-Za-z0-9_+/-]{32,}={0,2}")
    NOTHING_TO_DO = re.compile(r"[0-9A-Fa-f., _a-z]*\r?\n?")       # a line of plain MIDI: no path, no name

    def __init__(self, *, root=ROOT, home=None, user=None, computer=None):
        home = Path.home() if home is None else Path(home)
        names = {os.environ.get("USERNAME") if user is None else user, home.name}
        computer = os.environ.get("COMPUTERNAME") if computer is None else computer
        self.names = [(re.compile(rf"(?<![^\W_]){re.escape(name)}(?![^\W_])", re.IGNORECASE), mask)
                      for name, mask in [*((name, "<user>") for name in names), (computer, "<computer>")]
                      if name and len(name) > 1]
        self.root, self.home = str(Path(root)).lower(), str(home).lower()
        self.home_folder = str(home)

    def path(self, text):
        """Program folders keep their form, any other path only says that there was one."""
        plain = re.sub(r"[\\/]+", r"\\", text).lower()
        program, home = self.root + "\\", self.home + "\\"
        python = plain.startswith(home) and re.match(r"(appdata\\local\\programs\\python|anaconda\d*|miniconda\d*)\\",
                                                     plain[len(home):])
        if not (plain.startswith(program) or python
                or re.match(r"[a-z]:\\(program files( \(x86\))?|windows)\\", plain)):
            return "<user folder>" if plain.startswith(home) else "<path>"
        kept = self.PROGRAM_PATH.match(text)[0]
        rest = text[len(kept):]
        folder, mask = (program, "<program>") if plain.startswith(program) else (home, "<user folder>") if python else ("", "")
        if folder:
            kept = mask + "\\" + re.sub(r"[\\/]+", r"\\", kept)[len(folder):]
        return kept + self.PATHS.sub(lambda match: self.path(match[0]), rest)

    def line(self, text):
        if self.NOTHING_TO_DO.fullmatch(text) and not any(name.search(text) for name, _mask in self.names):
            return text
        for separator in "\\/":                 # already masked in the log: judged like the full path
            text = text.replace(USER_FOLDER + separator, self.home_folder + separator)
        text = self.FILES.sub("<file>", text)
        text = self.PATHS.sub(lambda match: self.path(match[0]), text)
        text = self.MAIL.sub("<mail>", text)
        text = self.KEYS.sub("<key>", text)
        for name, mask in self.names:
            text = name.sub(mask, text)
        return text

    def text(self, text):
        return "".join(self.line(line) for line in text.splitlines(keepends=True))

    def value(self, value):
        """The same for settings: every text inside lists and dictionaries."""
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.value(item) for item in value]
        return self.text(value) if isinstance(value, str) else value


def desktop() -> Path:
    """The real desktop folder (it can lie in OneDrive)."""
    try:
        buffer = C.create_unicode_buffer(260)
        if C.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buffer) == 0 and buffer.value:
            return Path(buffer.value)
    except (AttributeError, OSError):
        pass
    return Path.home() / "Desktop"


def log_lines(path, limit=LOG_BYTES):
    """The lines of a log; of a very long one the beginning and the end."""
    size = path.stat().st_size
    with path.open("r", encoding="utf-8", errors="replace", newline="") as stream:
        if size <= limit:
            yield from stream
            return
        done = 0
        for line in stream:
            yield line
            done += len(line)
            if done >= limit // 2:
                break
    yield f"... {size - limit} bytes left out ...\n"
    with path.open("rb") as stream:
        stream.seek(size - limit // 2)
        stream.readline()                       # the rest of a cut line
        for line in stream:
            yield line.decode("utf-8", "replace")


def newest_logs(folder):
    files = [path for path in Path(folder).glob("rekordjog-*.csv") if path.is_file()]
    return sorted(files, key=lambda path: path.stat().st_mtime_ns, reverse=True)[:NEWEST_LOGS]


def driver_versions():
    """MIDI drivers from the registry and the file version of the virtual MIDI driver. Only reads."""
    from .supported_builds import file_version

    lines = []
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    lines.append(f"teVirtualMIDI64.dll: {file_version(system / 'teVirtualMIDI64.dll') or 'not found'}")
    try:
        import winreg

        for name in DRIVER_CLASSES:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, name) as group:
                for index in range(winreg.QueryInfoKey(group)[0]):
                    values = {}
                    try:
                        with winreg.OpenKey(group, winreg.EnumKey(group, index)) as key:
                            for value in ("ProviderName", "DriverDesc", "DriverVersion"):
                                values[value] = str(winreg.QueryValueEx(key, value)[0])
                    except OSError:
                        continue                # a protected or incomplete entry
                    if DRIVERS.search(values["ProviderName"] + values["DriverDesc"]):
                        lines.append("{DriverDesc} ({ProviderName}): {DriverVersion}".format(**values))
    except (ImportError, OSError) as error:
        lines.append(f"registry: {describe(error)}")
    return list(dict.fromkeys(lines))


def versions(program, path_text="", own=()):
    from .einrichtung import select
    from .system_status import rekordbox_state

    chosen, state = select(path_text, own), rekordbox_state()
    windows = sys.getwindowsversion() if hasattr(sys, "getwindowsversion") else None
    return "\n".join([
        f"Program: {program} ({EDITION})",
        f"Rekordbox installed: {', '.join(item.version or 'unknown version' for item in chosen.items if item.present) or 'not found'}",
        "Rekordbox chosen: " + ("automatic" if not path_text else "the chosen file is missing, automatic" if chosen.missing
                                else chosen.target.version or "unknown version"),
        "Rekordbox running: " + (f"{state.version}, {'supported' if state.supported else 'not supported'}" if state.running
                                 else "no"),
        f"Windows: {platform.platform()}" + (f", build {windows.build}" if windows else ""),
        f"Python: {platform.python_version()} {platform.architecture()[0]}",
        *(f"Driver: {line}" for line in driver_versions())]) + "\n"


def setup_result(path_text="", own=()):
    from .einrichtung import check_all
    from .texte import en

    return "".join(f"{check.key}: {check.state} - {en.TEXTS[check.text_key].format(**dict(check.values))}\n"
                   for check in check_all(path_text=path_text, own=own))


def mapping_result():
    from .definitions import HERCULES_PORT
    from .mapping_check import direct_profile_complete, inspect, profile_directory
    from .pad_direct import scroll_rows

    folder = profile_directory()
    if folder is None:
        return "No folder of Rekordbox found.\n"
    path = folder / f"{HERCULES_PORT}.midi.csv"
    if not path.is_file():
        return f"{path.name}: not saved in Rekordbox yet\n"
    issues = inspect(path, HERCULES_PORT)
    saved = path.read_text(encoding="utf-8-sig", errors="replace")
    missing = [row[0] for row in scroll_rows() if f"\n{row[0]}," not in saved]
    return "".join([f"{path.name}: {'ERROR' if issues else 'OK'}\n", *(f"  {issue}\n" for issue in issues),
                    f"Rows of the pad groups complete: {direct_profile_complete(folder)}\n",
                    f"Rows for scrolling the display missing: {', '.join(missing) or 'none'}\n"])


def create(program, *, window_text="", folder=None, captures=LOGS, settings_path=None, cleaner=None,
           sources=None, now=None):
    """Write the ZIP and return its path. A part that fails says so in the ZIP; the others are still there."""
    cleaner = cleaner or Cleaner()
    settings_path = Path(settings_path) if settings_path else settings_directory() / FILE_NAME

    def settings():
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        return data if isinstance(data, dict) else {}

    def rekordbox_choice():
        try:
            chosen = parse(settings())[0]
            return chosen.rekordbox_path, chosen.rekordbox_own
        except (OSError, ValueError):
            return "", ()

    if sources is None:
        sources = {"versions.txt": lambda: versions(program, *rekordbox_choice()),
                   "setup-check.txt": lambda: setup_result(*rekordbox_choice()),
                   "mapping-check.txt": mapping_result}
    parts = {**sources, "window.txt": lambda: window_text}
    for name in ("window-errors.txt", "window-start.txt"):
        if (settings_path.parent / name).is_file():
            parts[name] = lambda name=name: (settings_path.parent / name).read_text(encoding="utf-8", errors="replace")

    folder = Path(folder) if folder else desktop()
    stamp = time.strftime("%Y%m%d-%H%M%S", now or time.localtime())
    path = folder / f"Inpulse-500-Bridge-Rekordbox-error-report-{stamp}.zip"
    unfinished = path.with_suffix(".part")
    try:
        with zipfile.ZipFile(unfinished, "w", zipfile.ZIP_DEFLATED) as target:
            for name, source in parts.items():
                try:
                    text = cleaner.text(source())
                except Exception as error:
                    text = cleaner.text(f"not available: {type(error).__name__}: {describe(error)}\n")
                target.writestr(name, text)
            try:
                text = json.dumps(cleaner.value(settings()), indent=2, ensure_ascii=False)
            except (OSError, ValueError) as error:
                text = f"not available: {type(error).__name__}"
            target.writestr("settings.json", text)
            for log in newest_logs(captures):
                try:
                    with target.open(f"logs/{log.name}", "w") as stream:
                        for line in log_lines(log):
                            stream.write(cleaner.line(line).encode("utf-8"))
                except OSError:
                    continue
        os.replace(unfinished, path)
    finally:
        unfinished.unlink(missing_ok=True)
    return path


def show_in_folder(path):
    subprocess.Popen(f'explorer.exe /select,"{path}"', stdin=subprocess.DEVNULL)
