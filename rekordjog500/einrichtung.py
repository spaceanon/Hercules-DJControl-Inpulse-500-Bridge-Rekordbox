"""The list of the "Setup" tab: what is still missing before RekordJog can work.

Everything here only looks (the registry, a short test port, the Rekordbox files and its MIDI profile folder).
One button changes something, only when pressed: "Install loopMIDI" (loopmidi.py). Nothing is written into a
Rekordbox folder. Every source can be replaced for the tests.
"""

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .supported_builds import product_name

OK, MISSING, UNKNOWN, WARN = "ok", "missing", "unknown", "warn"
CHECK_KEYS = ("hercules_driver", "driver", "hercules", "rekordbox", "mapping")
PROGRAM = "rekordbox.exe"


@dataclass(frozen=True)
class Check:
    key: str            # one of CHECK_KEYS
    state: str          # ok | missing | unknown | warn (works, with a restriction)
    text_key: str       # key in the language files
    values: tuple = ()  # placeholders of the text, as (name, value) pairs

    def text_values(self):
        return dict(self.values)


HERCULES_DRIVER_KEYS = (r"SOFTWARE\ASIO\DJControl Inpulse 500 ASIO",)


def hercules_driver_installed() -> bool:
    """Did the Hercules driver register its ASIO driver for the Inpulse 500? (Only reads the registry.)"""
    if sys.platform != "win32":
        return False
    import winreg

    for key in HERCULES_DRIVER_KEYS:
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view))
                return True
            except OSError:
                pass
    return False


@dataclass(frozen=True)
class Install:
    version: str | None
    path: Path
    own: bool = False        # added by the user: only such an entry can be removed from the list
    present: bool = True     # False: the file is not there (any more)


@dataclass(frozen=True)
class Selection:
    items: tuple             # every entry of the list, newest version first
    chosen: Install | None   # what the user chose; None = automatic
    target: Install | None   # what is really opened; None = nothing found
    missing: bool = False    # the chosen file is not there: the automatic search took over


def same_path(first, second):
    return os.path.normcase(os.path.normpath(str(first))) == os.path.normcase(os.path.normpath(str(second)))


def is_file(path):
    try:
        return Path(path).is_file()
    except (OSError, ValueError):
        return False


def version_key(text):
    return tuple(int(part) for part in str(text or "").split(".") if part.isdigit())


def version_of(path, fallback=None):
    """The version of a rekordbox.exe: from the file, else from the name of its folder, else None."""
    from .supported_builds import file_version, short_version

    raw = file_version(path)
    if raw:
        return short_version(raw)
    match = re.search(r"rekordbox\s+(\d+(?:\.\d+)+)", str(path), re.IGNORECASE)
    return match[1] if match else fallback


def search():
    """[(version, path)] of the installed Rekordbox versions. A failed search is an empty one."""
    try:
        from .environment import installations

        return installations()
    except Exception:
        return []


def select(path_text="", own=(), installs=None) -> Selection:
    """The list of versions and which of them is used. `installs` None = search. Only looks."""
    items = [Install(version_of(path, None if text == "unknown" else text), Path(path))
             for text, path in (search() if installs is None else installs)]
    for text in (*own, path_text):                       # a chosen file from an old settings file belongs to the list too
        path = Path(text) if text else None
        if (path is not None and path.name.lower() == PROGRAM
                and not any(same_path(path, item.path) for item in items)):
            items.append(Install(version_of(path), path, True, is_file(path)))
    items.sort(key=lambda item: version_key(item.version), reverse=True)
    chosen = next((item for item in items if path_text and same_path(item.path, path_text)), None)
    if chosen is not None and chosen.present:
        return Selection(tuple(items), chosen, chosen)
    present = [item for item in items if item.present]
    target = next((item for item in present if not item.own), present[0] if present else None)
    return Selection(tuple(items), chosen, target, bool(path_text))


def rekordbox_to_use():
    """The version the window would open, for the start line of the bridge; None = none found."""
    from . import settings

    saved = settings.load()[0]
    target = select(saved.rekordbox_path, saved.rekordbox_own).target
    return None if target is None else target.version or "unknown version"


def check_choice(text):
    """(path, None) of the Rekordbox the user named, or (None, text key why not).

    Allowed are the file or its folder, with or without quotes. Only looks into the file, never starts it."""
    text = os.path.expandvars((text or "").strip().strip("\"'\u201c\u201d\u201e").strip())
    if not text:
        return None, "setup.path.empty"
    path = Path(text)
    try:
        if not path.is_absolute() or not path.exists():
            return None, "setup.path.missing"
        if path.is_dir():
            for pattern in (PROGRAM, f"binary/{PROGRAM}", f"rekordbox*/{PROGRAM}", f"rekordbox*/binary/{PROGRAM}"):
                found = list(path.glob(pattern))
                if len(found) > 1:
                    return None, "setup.path.several"
                if found:
                    path = found[0]
                    break
            else:
                return None, "setup.path.no_program"
    except (OSError, ValueError):
        return None, "setup.path.missing"
    if path.name.lower() != PROGRAM:
        return None, "setup.path.not_exe"
    if "rekordbox" not in (product_name(path) or "").lower():
        return None, "setup.path.not_rekordbox"
    return path, None


LOOK = object()          # "ask the real source"; mapping=None means "cannot tell"


def rekordbox_check(target, identify=None) -> Check:
    """The line of the list for the Rekordbox that would be opened: found, and does this bridge support it?"""
    from .supported_builds import UnsupportedBuild, identify as identify_build, short_version

    if target is None:
        return Check("rekordbox", MISSING, "setup.rekordbox.missing")
    version = target.version
    key = "setup.rekordbox.unsupported"
    try:
        build = (identify or identify_build)(target.path)
        version, supported = short_version(build.version), True
        key = "setup.rekordbox.ok" if build.sha256 else "setup.rekordbox.by_version"
    except UnsupportedBuild as error:
        supported = False
        version = short_version(error.version) if error.version else version
    except Exception:
        supported = False
    return Check("rekordbox", OK if supported else WARN,
                 key, (("version", version or "?"),))


def mapping_saved(directory=None):
    """Like mapping_check: True when Rekordbox holds the complete, current profile; None when that cannot be told."""
    from .definitions import HERCULES_PORT
    from .mapping_check import direct_profile_complete, inspect, profile_directory

    try:
        directory = profile_directory() if directory is None else Path(directory)
        if directory is None:
            return None
        path = directory / f"{HERCULES_PORT}.midi.csv"
        if not path.is_file():
            return False
        return not inspect(path, HERCULES_PORT) and direct_profile_complete(directory)
    except Exception:
        return None


def check_all(*, hercules=None, driver=None, installs=None, identify=None, mapping=LOOK,
              path_text="", own=(), hercules_driver=None) -> list[Check]:
    """The checks of the five setup steps. Each argument replaces its source (a bool, a (version, supported) pair, ...)."""
    if hercules is None:
        from .system_status import hercules_connected

        hercules = hercules_connected()
    if driver is None:
        from .driver_check import driver_works

        driver = driver_works()
    if hercules_driver is None:
        hercules_driver = hercules_driver_installed()
    if mapping is LOOK:
        mapping = mapping_saved()
    checks = [Check(key, OK if good else MISSING, f"setup.{key}.ok" if good else f"setup.{key}.missing")
              for key, good in (("hercules_driver", hercules_driver), ("driver", driver), ("hercules", hercules))]
    checks.append(rekordbox_check(select(path_text, own, installs).target, identify))
    if mapping is None:
        checks.append(Check("mapping", UNKNOWN, "setup.mapping.unknown"))
    else:
        checks.append(Check("mapping", OK if mapping else MISSING,
                            "setup.mapping.ok" if mapping else "setup.mapping.missing"))
    return checks
