"""Named sets of the pad and jog settings: two fixed ones and those of the user.

The settings file keeps the values in use at its top level, exactly as before: the bridge only reads those and knows
nothing of profiles. Next to them the file holds the user's profiles and the name of the one in use. Every function
here takes `Settings` and returns new `Settings`; nothing is written here.
"""

import json
import os
import re
from dataclasses import dataclass, fields, replace

from .ddj_sx_protocol import (BEND_PERCENT_DEFAULT, BEND_PERCENT_MAX, BEND_PERCENT_MIN, SEARCH_PERCENT_DEFAULT,
                              SEARCH_PERCENT_MAX, SEARCH_PERCENT_MIN)
from .pad_groups import DEFAULT_SLOTS, FLX4_SLOTS, GROUP_BY_KEY

FORMAT, FORMAT_VERSION = "rekordjog-profile", 1
SUFFIX = ".rekordjog"
NAME_LENGTH = 40
FILE_LIMIT = 64 * 1024
MOST = 200                               # profiles in the settings file


class ProfileError(ValueError):
    """`key` is the text that tells the user why."""

    def __init__(self, key):
        self.key = key
        super().__init__(key)


@dataclass(frozen=True)
class Profile:
    name: str
    pad_slots: tuple = DEFAULT_SLOTS
    search_percent: int = SEARCH_PERCENT_DEFAULT
    bend_percent: int = BEND_PERCENT_DEFAULT
    page_cycle: bool = True              # press a button again for the next 8 pads
    scroll_display: bool = True          # Rekordbox scrolls along

    def values(self):
        return {name: getattr(self, name) for name in VALUES}

    def to_json(self):
        return {"name": self.name, **self.values(), "pad_slots": list(self.pad_slots)}


VALUES = tuple(field.name for field in fields(Profile) if field.name != "name")
FIXED = (Profile("Standard"), Profile("DDJ-FLX4", FLX4_SLOTS))
FIXED_NAMES = tuple(profile.name for profile in FIXED)


def same_name(first, second):
    return first.casefold() == second.casefold()


def clean_name(text):
    """The name as it is kept; raises ProfileError when it is none."""
    name = " ".join(str(text).split())
    if not name:
        raise ProfileError("profile.bad.empty")
    if len(name) > NAME_LENGTH:
        raise ProfileError("profile.bad.long")
    if not name.isprintable() or re.search(r'[\\/:*?"<>|]', name) or name.strip(". ") == "":
        raise ProfileError("profile.bad.characters")
    return name


def from_data(data, *, extra=()):
    """A Profile from decoded JSON. Strict: exactly the known entries, each of the right kind and in its range."""
    if not isinstance(data, dict) or set(data) != {"name", *VALUES, *extra}:
        raise ProfileError("profile.bad.damaged")
    slots = data["pad_slots"]
    if (not isinstance(slots, list) or len(slots) != len(DEFAULT_SLOTS)
            or not all(isinstance(key, str) and key in GROUP_BY_KEY for key in slots)):
        raise ProfileError("profile.bad.damaged")
    for name, low, high in (("search_percent", SEARCH_PERCENT_MIN, SEARCH_PERCENT_MAX),
                            ("bend_percent", BEND_PERCENT_MIN, BEND_PERCENT_MAX)):
        if type(data[name]) is not int or not low <= data[name] <= high:
            raise ProfileError("profile.bad.damaged")
    if type(data["page_cycle"]) is not bool or type(data["scroll_display"]) is not bool or type(data["name"]) is not str:
        raise ProfileError("profile.bad.damaged")
    return Profile(clean_name(data["name"]), tuple(slots), **{name: data[name] for name in VALUES[1:]})


# ---- which profile is in use ---------------------------------------------------------------------
def find(settings, name):
    return next((profile for profile in (*FIXED, *settings.profiles) if same_name(profile.name, name)), None)


def names(settings):
    return [*FIXED_NAMES, *(profile.name for profile in settings.profiles)]


def is_fixed(name):
    return any(same_name(name, fixed) for fixed in FIXED_NAMES)


def values(settings):
    return {name: getattr(settings, name) for name in VALUES}


def free_name(settings, wanted):
    """`wanted`, or `wanted (2)`, `(3)` ... when a profile has that name already."""
    taken = {name.casefold() for name in names(settings)}
    name, number = wanted, 1
    while name.casefold() in taken:
        number += 1
        ending = f" ({number})"
        name = wanted[:NAME_LENGTH - len(ending)].rstrip() + ending
    return name


def reconcile(settings, first_name):
    """Settings whose profile in use holds exactly the values in use.

    The values at the top level count: they are what the bridge plays. A settings file without profiles (or changed by
    hand or by an older version) gets its values as a profile of its own, unless one with the same values exists."""
    current = find(settings, settings.profile) if settings.profile else None
    if current is not None and current.values() == values(settings):
        return replace(settings, profile=current.name)
    if current is not None and not is_fixed(current.name):
        return _keep(settings, Profile(current.name, **values(settings)))
    same = next((profile for profile in (*FIXED, *settings.profiles) if profile.values() == values(settings)), None)
    if same is not None:
        return replace(settings, profile=same.name)
    return create(settings, free_name(settings, first_name))


def _keep(settings, profile):
    return replace(settings, profile=profile.name, profiles=tuple(
        profile if same_name(profile.name, other.name) else other for other in settings.profiles))


def change(settings, copy_name, **changes):
    """Change values of the profile in use. A fixed one stays as it is: the change goes into a copy of its own."""
    changed = replace(settings, **changes)
    if values(changed) == values(settings):
        return settings
    if is_fixed(settings.profile):
        return create(changed, free_name(settings, copy_name))
    return _keep(changed, Profile(settings.profile, **values(changed)))


def switch(settings, name):
    profile = find(settings, name)
    if profile is None:
        raise ProfileError("profile.bad.gone")
    return replace(settings, profile=profile.name, **profile.values())


def _check_new(settings, text, allowed=None):
    name = clean_name(text)
    if any(same_name(name, other) for other in names(settings) if other != allowed):
        raise ProfileError("profile.bad.taken")
    return name


def create(settings, text):
    """A new profile with the values in use; it is in use from now on."""
    if len(settings.profiles) >= MOST:
        raise ProfileError("profile.bad.many")
    profile = Profile(_check_new(settings, text), **values(settings))
    return replace(settings, profile=profile.name, profiles=(*settings.profiles, profile))


def rename(settings, text):
    if is_fixed(settings.profile):
        raise ProfileError("profile.bad.fixed")
    name = _check_new(settings, text, allowed=settings.profile)
    return replace(settings, profile=name, profiles=tuple(
        replace(other, name=name) if same_name(other.name, settings.profile) else other for other in settings.profiles))


def delete(settings):
    """Take the profile in use out of the list; "Standard" is in use afterwards."""
    if is_fixed(settings.profile):
        raise ProfileError("profile.bad.fixed")
    left = tuple(other for other in settings.profiles if not same_name(other.name, settings.profile))
    return switch(replace(settings, profiles=left), FIXED_NAMES[0])


# ---- files to pass on ----------------------------------------------------------------------------
def public_name(name, user=None):
    """The profile name without the Windows user name: the file is made to be given to others."""
    user = os.environ.get("USERNAME", "") if user is None else user
    if len(user) > 1:
        name = " ".join(re.sub(rf"(?<![^\W_]){re.escape(user)}(?![^\W_])", "", name, flags=re.IGNORECASE).split())
    return name.strip(" -_.") or "Profile"


def export_text(settings, user=None):
    """The profile in use as the text of a file: only its name and values, no paths, nothing of this PC."""
    profile = Profile(public_name(settings.profile, user), **values(settings))
    return json.dumps({"format": FORMAT, "version": FORMAT_VERSION, **profile.to_json()}, indent=2, ensure_ascii=False) + "\n"


def _no_twins(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ProfileError("profile.bad.damaged")
    return data


def import_bytes(raw):
    """The Profile in an exported file, or ProfileError."""
    if len(raw) > FILE_LIMIT:
        raise ProfileError("profile.bad.no_profile")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_no_twins)
    except (ValueError, RecursionError) as error:
        if isinstance(error, ProfileError):
            raise
        raise ProfileError("profile.bad.no_profile") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ProfileError("profile.bad.no_profile")
    version = data.get("version")
    if type(version) is int and version > FORMAT_VERSION:
        raise ProfileError("profile.bad.newer")
    if type(version) is not int or version != FORMAT_VERSION:
        raise ProfileError("profile.bad.damaged")
    return from_data(data, extra=("format", "version"))


def import_file(path):
    try:
        with open(path, "rb") as stream:
            raw = stream.read(FILE_LIMIT + 1)
    except (OSError, ValueError):
        raise ProfileError("profile.bad.unreadable") from None
    return import_bytes(raw)


def add(settings, profile):
    """An imported profile comes as a new one and is in use then; one with the same name is never replaced."""
    if len(settings.profiles) >= MOST:
        raise ProfileError("profile.bad.many")
    profile = replace(profile, name=free_name(settings, profile.name))
    return switch(replace(settings, profiles=(*settings.profiles, profile)), profile.name)
