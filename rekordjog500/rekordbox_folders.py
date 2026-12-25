"""Where Rekordbox 7 keeps its user data, independent of the exact 7.x version.

Searched in this order (read only, nothing is created or written): the brand folders
Pioneer and AlphaTheta, each with the data folders rekordbox6 and rekordbox7. The first
one that holds the wanted item wins; without any, the long-known Pioneer path is returned.
"""

import os
from pathlib import Path

BRANDS = ("Pioneer", "AlphaTheta")
SETTINGS_FOLDERS = ("rekordbox6", "rekordbox7")


def appdata():
    base = os.environ.get("APPDATA")
    return Path(base) if base else None


def settings_directory(marker):
    """Folder with user data that contains `marker` (e.g. "MidiMappings", "PadFxSettings.xml"), else the default."""
    base = appdata()
    if base is None:
        return None
    for brand in BRANDS:
        for name in SETTINGS_FOLDERS:
            if (base / brand / name / marker).exists():
                return base / brand / name
    return base / BRANDS[0] / SETTINGS_FOLDERS[0]


def brand_directory(marker):
    """Brand folder (Pioneer, AlphaTheta) that contains `marker` (a relative path), else the Pioneer one."""
    base = appdata()
    for brand in BRANDS:
        if base is not None and (base / brand / marker).exists():
            return base / brand
    return base / BRANDS[0] if base is not None else None
