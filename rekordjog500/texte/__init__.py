"""All texts the user can see, in one file per language (de.py, en.py), and the switch between them.

`t("key", name=value)` gives the text of the current language (placeholders as {name}). A key missing in the
current language falls back to English, then to the key itself, so a gap is visible but never fatal.
The language is chosen in the window (settings file, key "language"); without a choice the window starts in
English, whatever the Windows language is (German stays one click away). Group names that Rekordbox itself uses (Beat Loop,
Key Shift, Memory Cue ...) are the same in both languages and are not texts of this package.
"""

import os

from . import de, en

LANGUAGES = {"de": de.TEXTS, "en": en.TEXTS}
# Logs and diagnostics are always English, whatever language the window has: the log tab, the console of the
# bridge, notices of the settings and of the profile check, the port test. (Tabs, buttons, status and dialogs follow
# the chosen language.) The German file holds the same English text for these keys.
ENGLISH_ONLY = ("br.", "win.log.", "set.", "map.", "at.")
LANGUAGE_NAMES = {"de": "Deutsch", "en": "English"}
DEFAULT_LANGUAGE = "en"
_current = DEFAULT_LANGUAGE


def language():
    return _current


def set_language(code):
    """Switch the language; an unknown code is ignored. Returns the language now in use."""
    global _current
    if code in LANGUAGES:
        _current = code
    return _current


def system_language():
    """The language without a saved choice: always English (not the Windows language, since 22.12.2026).
    REKORDJOG_LANG overrides (tests)."""
    forced = os.environ.get("REKORDJOG_LANG", "").strip().lower()
    return forced if forced in LANGUAGES else "en"


def choose(saved):
    """The language to use: the saved choice, else English."""
    return saved if saved in LANGUAGES else system_language()


def t(key, **values):
    text = LANGUAGES["en" if key.startswith(ENGLISH_ONLY) else _current].get(key)
    if text is None:
        text = en.TEXTS.get(key, key)
    if not values:
        return text
    try:
        return text.format(**values)
    except (KeyError, IndexError, ValueError):
        return text


def other(code=None):
    code = code or _current
    return "en" if code == "de" else "de"
