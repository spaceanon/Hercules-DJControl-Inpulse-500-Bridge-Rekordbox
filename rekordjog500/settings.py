"""The settings file of the bridge and the window (JSON in %LOCALAPPDATA%\\RekordJog).

Reading never raises: a missing, unreadable or damaged file gives the defaults and a short
notice. Writing is atomic (temporary file, flush to disk, replace), so a crash never leaves a
half-written file behind.
"""

import json
import os
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .ddj_sx_protocol import (BEND_PERCENT_DEFAULT, BEND_PERCENT_MAX, BEND_PERCENT_MIN, SEARCH_PERCENT_DEFAULT,
                              SEARCH_PERCENT_MAX,
                              SEARCH_PERCENT_MIN)
from .profiles import Profile, ProfileError, free_name, from_data
from .texte import LANGUAGES, t
from .pad_groups import DEFAULT_SLOTS, GROUP_BY_KEY, REMOVED_GROUPS, SLOT_LABELS

SETTINGS_VERSION = 1
FILE_NAME = "settings.json"


def settings_directory() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / "AppData" / "Local") / "RekordJog"


def settings_path() -> Path:
    return settings_directory() / FILE_NAME


@dataclass(frozen=True)
class Settings:
    pad_slots: tuple = DEFAULT_SLOTS
    search_percent: int = SEARCH_PERCENT_DEFAULT      # winding with SHIFT on the platter top
    bend_percent: int = BEND_PERCENT_DEFAULT          # pushing on the rim (pitch bend)
    page_cycle: bool = True                           # the active group's mode key again = the next 8 pads
    scroll_display: bool = True                       # Rekordbox's display follows (Beat Loop, Hot Cue, Pad FX)
    profile: str = ""                                 # name of the profile in use; empty = a file from before profiles
    profiles: tuple[Profile, ...] = ()                # the user's own ones (the fixed ones: profiles.FIXED)
    rekordbox_path: str = ""                          # the chosen rekordbox.exe; empty = search automatically
    rekordbox_own: tuple = ()                         # files the user added to the list of versions
    language: str | None = None                       # "de" / "en"; None = not chosen yet (English)
    open_rekordbox: bool = False                      # "Start" also opens Rekordbox once the bridge is ready
    autostart: bool = False                           # start with Windows (the Run entry itself is the truth)
    tray_hint_shown: bool = False                     # the one-time note "X now minimizes to the icon" was shown
    driver_hint_off: bool = False                     # "Do not show again" in the note about Rekordbox's driver window
    setup_seen: bool = False                          # the Setup tab was in front at the very first start

    def to_json(self) -> dict:
        data = {"version": SETTINGS_VERSION, "pad_slots": list(self.pad_slots),
                "search_percent": self.search_percent}
        if self.bend_percent != BEND_PERCENT_DEFAULT:
            data["bend_percent"] = self.bend_percent
        if self.rekordbox_path:
            data["rekordbox_path"] = self.rekordbox_path
        if self.rekordbox_own:
            data["rekordbox_own"] = list(self.rekordbox_own)
        if not self.page_cycle:
            data["page_cycle"] = False
        if not self.scroll_display:
            data["scroll_display"] = False
        if self.profile:
            data["profile"] = self.profile
        if self.profiles:
            data["profiles"] = [profile.to_json() for profile in self.profiles]
        if self.language is not None:
            data["language"] = self.language
        if self.open_rekordbox:
            data["open_rekordbox"] = True
        if self.autostart:
            data["autostart"] = True
        if self.tray_hint_shown:
            data["tray_hint_shown"] = True
        if self.driver_hint_off:
            data["driver_hint_off"] = True
        if self.setup_seen:
            data["setup_seen"] = True
        return data

    def changed_slots(self) -> tuple:
        return tuple(index for index, (key, default) in enumerate(zip(self.pad_slots, DEFAULT_SLOTS))
                     if key != default)


DEFAULT_SETTINGS = Settings()


def parse(data) -> tuple[Settings, list[str]]:
    """Settings from decoded JSON; every problem becomes a notice and falls back to the default."""
    notices = []
    if not isinstance(data, dict):
        return DEFAULT_SETTINGS, [t("set.unexpected")]
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= SETTINGS_VERSION:
        return DEFAULT_SETTINGS, [t("set.version")]
    settings = DEFAULT_SETTINGS
    slots = data.get("pad_slots", list(DEFAULT_SLOTS))
    if not isinstance(slots, list) or len(slots) != len(SLOT_LABELS):
        notices.append(t("set.pads_incomplete"))
        slots = list(DEFAULT_SLOTS)
    fixed = []
    for index, (key, default) in enumerate(zip(slots, DEFAULT_SLOTS)):
        if isinstance(key, str) and key in GROUP_BY_KEY:
            fixed.append(key)
        elif isinstance(key, str) and key in REMOVED_GROUPS:
            notices.append(t("set.removed", group=REMOVED_GROUPS[key], slot=SLOT_LABELS[index]))
            fixed.append(default)
        else:
            notices.append(t("set.unknown_slot", slot=SLOT_LABELS[index]))
            fixed.append(default)
    percent = data.get("search_percent", SEARCH_PERCENT_DEFAULT)
    if (isinstance(percent, bool) or not isinstance(percent, int)
            or not SEARCH_PERCENT_MIN <= percent <= SEARCH_PERCENT_MAX):
        notices.append(t("set.percent", low=SEARCH_PERCENT_MIN, high=SEARCH_PERCENT_MAX))
        percent = SEARCH_PERCENT_DEFAULT
    bend = data.get("bend_percent", BEND_PERCENT_DEFAULT)
    if isinstance(bend, bool) or not isinstance(bend, int) or not BEND_PERCENT_MIN <= bend <= BEND_PERCENT_MAX:
        notices.append(t("set.bend_percent", low=BEND_PERCENT_MIN, high=BEND_PERCENT_MAX))
        bend = BEND_PERCENT_DEFAULT
    language = data.get("language")
    if language is not None and language not in LANGUAGES:
        notices.append(t("set.language"))
        language = None
    seen = data.get("setup_seen") is True
    own = data.get("rekordbox_own")
    own = tuple(dict.fromkeys(item for item in own if isinstance(item, str) and item)) if isinstance(own, list) else ()
    settings = replace(settings, pad_slots=tuple(fixed), search_percent=percent, bend_percent=bend, language=language,
                       rekordbox_path=data.get("rekordbox_path") if isinstance(data.get("rekordbox_path"), str) else "",
                       rekordbox_own=own,
                       page_cycle=data.get("page_cycle") is not False,
                       scroll_display=_scroll_display(data),
                       setup_seen=seen, driver_hint_off=data.get("driver_hint_off") is True,
                       open_rekordbox=data.get("open_rekordbox") is True, tray_hint_shown=data.get("tray_hint_shown") is True, autostart=data.get("autostart") is True)
    entries = data.get("profiles", [])
    for entry in entries if isinstance(entries, list) else [None]:
        try:
            profile = from_data(entry)
        except ProfileError:
            notices.append(t("set.profile"))
            continue
        profile = replace(profile, name=free_name(settings, profile.name))        # never two with one name
        settings = replace(settings, profiles=(*settings.profiles, profile))
    if isinstance(data.get("profile"), str):
        settings = replace(settings, profile=data["profile"])
    return settings, notices


def _scroll_display(data):
    """One switch since 0.9.15. An older file has three of them: on when at least one was."""
    if "scroll_display" in data:
        return data["scroll_display"] is not False
    return any(data.get(name) is not False for name in ("scroll_beat_loop", "scroll_hot_cue", "scroll_pad_fx"))


def load_checked(path=None) -> tuple[Settings, str | None, bool]:
    """(settings, notice, usable). `usable` is False when the file as a whole was rejected."""
    path = Path(path) if path is not None else settings_path()
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return DEFAULT_SETTINGS, None, True
    except (OSError, UnicodeError) as error:
        return DEFAULT_SETTINGS, t("set.unreadable", kind=type(error).__name__), False
    try:
        data = json.loads(raw)
    except ValueError:
        return DEFAULT_SETTINGS, t("set.damaged"), False
    settings, notices = parse(data)
    if not notices:
        return settings, None, True
    if settings is DEFAULT_SETTINGS:
        return settings, t("set.rejected", first=notices[0]), False
    return settings, t("set.partly", list="; ".join(notices)), True


def load(path=None) -> tuple[Settings, str | None]:
    """(settings, notice). A missing file is normal (defaults, no notice)."""
    return load_checked(path)[:2]


def keep_copy(path, label):
    """Copy the settings file as it is next to itself, before something changes it for good. None: there is no file.

    The same content is kept only once. Raises OSError when it cannot be copied."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    for copy in sorted(path.parent.glob(f"{path.stem}-{label}-*{path.suffix}")):
        if copy.read_bytes() == raw:
            return copy
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for number in range(1, 100):
        copy = path.with_name(f"{path.stem}-{label}-{stamp}{'' if number == 1 else f'-{number}'}{path.suffix}")
        try:
            with copy.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            return copy
        except FileExistsError:
            continue
    raise OSError("no free name for the copy of the settings")


def save(settings: Settings, path=None) -> Path:
    """Write atomically; the old file stays intact when anything fails."""
    path = Path(path) if path is not None else settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    text = json.dumps(settings.to_json(), indent=2, ensure_ascii=False) + "\n"
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return path
