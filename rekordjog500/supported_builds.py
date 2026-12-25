"""The Rekordbox builds this bridge may read from, in one place.

Only a known build is ever opened for reading (never for writing). To add a version, append a
``Build`` with its verified layout; nothing is guessed. A build without a hash is recognized by its
version number alone (decision of the user, 25.12.2026): the window then shows a short note.
Any other build, or one whose version cannot be read, leads to ``UnsupportedBuild``
before a single byte of Rekordbox memory is touched.
"""

import ctypes as C
import hashlib
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import Path

from .texte import t

# Verified upstream layout for 7.2.14.0 from mrmilbe/rkbx_wave (MIT),
# a41afd28260e4bba1f14f11343f65c8735599c75, rb_waveform_core/data/offsets.
# The upstream 7.2.2 placeholders for master and track_info are not part of this layout.
LAYOUT_7_2_14 = (
    ((0x5A840F8, 0x00, 0x2B0), (0x5BBB7B8, 0x08, 0x3F0)),
    ((0x5A840F8, 0x08, 0x2B0), (0x5BBB7B8, 0x10, 0x3F0)),
)

# Type addresses of the optional mixer diagnosis (runtime_mixer, never used in normal operation). Not measured for 7.3.0.
MIXER_7_2_14 = {
    "mixer": 0x549B2B0, "graph": 0x54AE5F8, "eq_iso": 0x54B5DC8, "eq_nxs2": 0x54B6CB8, "trim": 0x54ADB98,
    "fader": 0x54B5CA8, "cross": 0x54B5F48, "color_container": 0x548E768, "color_unit": 0x548E8B0,
    "color_layer": 0x549EE70,
}

# 7.3.0.0: no free public source had this layout. Measured read-only on a running 7.3.0 (24.12.2026): searched in
# the data section with the tempo and the analysis path of the two loaded tracks. Path: one hit. Tempo: a few hits; this is
# the one whose position, tempo and bar.beat followed the display (both decks, playing, pause, sync, jump, track change,
# after a restart of Rekordbox). Only the two roots and one inner offset (2B0 -> 2C0) differ from 7.2.14; the fields behind
# them (+130 position, +1A0 tempo) are the same.
LAYOUT_7_3_0 = (
    ((0x6035020, 0x00, 0x2C0), (0x61870F8, 0x08, 0x3F0)),
    ((0x6035020, 0x08, 0x2C0), (0x61870F8, 0x10, 0x3F0)),
)


@dataclass(frozen=True)
class Build:
    version: str           # Windows file version of rekordbox.exe
    sha256: str | None     # hash of rekordbox.exe; None: the version number is enough
    deck_layout: tuple
    mixer_types: dict | None = None      # None: the mixer diagnosis is not available for this build


SUPPORTED_BUILDS = (
    Build("7.2.14.0", None, LAYOUT_7_2_14, MIXER_7_2_14),
    Build("7.3.0.0", "8d0db4deba6f74749335ee3c4818a0ac1a252d00535f86d1bf501a5d206c9d16", LAYOUT_7_3_0),
)

# While an unknown build runs, the check repeats this often (it is cached, so it costs next to nothing)
# and a freshly started supported build is noticed quickly.
UNSUPPORTED_RETRY_S = 3.


def short_version(version):
    parts = version.split(".") if version else []
    return ".".join(parts[:-1]) if len(parts) == 4 and parts[-1] == "0" else version


class UnsupportedBuild(ValueError):
    """Rekordbox build without verified layout (or unreadable version): no memory access."""

    def __init__(self, version=None):
        self.version = version
        super().__init__(self.notice)

    @property
    def notice(self):
        what = (t("br.unsupported.known", version=short_version(self.version)) if self.version
                else t("br.unsupported.unknown"))
        return t("br.unsupported.tail", what=what)


def file_version(path):
    """File version "a.b.c.d" of an executable, or None. Reads only the file, never a process."""
    try:
        dll = C.WinDLL("version", use_last_error=True)
        size_of = dll.GetFileVersionInfoSizeW
        size_of.argtypes, size_of.restype = [W.LPCWSTR, C.POINTER(W.DWORD)], W.DWORD
        load = dll.GetFileVersionInfoW
        load.argtypes, load.restype = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p], W.BOOL
        query = dll.VerQueryValueW
        query.argtypes, query.restype = [C.c_void_p, W.LPCWSTR, C.POINTER(C.c_void_p), C.POINTER(W.UINT)], W.BOOL
        size = size_of(str(path), None)
        if not size:
            return None
        data = C.create_string_buffer(size)
        pointer, length = C.c_void_p(), W.UINT()
        if not load(str(path), 0, size, data) or not query(data, "\\", C.byref(pointer), C.byref(length)):
            return None
        if length.value < 16:
            return None
        _, _, most, least = (W.DWORD * 4).from_address(pointer.value)
        return f"{most >> 16}.{most & 0xFFFF}.{least >> 16}.{least & 0xFFFF}"
    except (OSError, AttributeError, ValueError):
        return None


def product_name(path):
    """The product name written in an executable (Rekordbox says "rekordbox"), or None. Reads only the file."""
    try:
        dll = C.WinDLL("version", use_last_error=True)
        dll.GetFileVersionInfoSizeW.argtypes = [W.LPCWSTR, C.POINTER(W.DWORD)]
        dll.GetFileVersionInfoW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p]
        query = dll.VerQueryValueW
        query.argtypes, query.restype = [C.c_void_p, W.LPCWSTR, C.POINTER(C.c_void_p), C.POINTER(W.UINT)], W.BOOL
        size = dll.GetFileVersionInfoSizeW(str(path), None)
        data = C.create_string_buffer(size or 1)
        pointer, length = C.c_void_p(), W.UINT()
        if (not size or not dll.GetFileVersionInfoW(str(path), 0, size, data)
                or not query(data, r"\VarFileInfo\Translation", C.byref(pointer), C.byref(length)) or length.value < 4):
            return None
        for language, codepage in [tuple((W.WORD * 2).from_address(pointer.value + at))
                                   for at in range(0, length.value - 3, 4)]:
            name = rf"\StringFileInfo\{language:04x}{codepage:04x}\ProductName"
            if query(data, name, C.byref(pointer), C.byref(length)) and length.value:
                return C.wstring_at(pointer.value, length.value).rstrip("\0")
    except (OSError, AttributeError, ValueError):
        pass
    return None


def fingerprint(path):
    sha = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(data)
    return sha.hexdigest()


_cache = {}


def identify(path, *, read_version=None, read_hash=None):
    """The supported ``Build`` of this rekordbox.exe, else ``UnsupportedBuild``. Cached per file state."""
    path = Path(path)
    try:
        stat = path.stat()
    except OSError:
        raise UnsupportedBuild(None) from None
    key = (str(path).casefold(), stat.st_mtime_ns, stat.st_size)
    if read_version is None and read_hash is None and key in _cache:
        result = _cache[key]
    else:
        result = _identify(path, read_version or file_version, read_hash or fingerprint)
        if read_version is None and read_hash is None:
            if len(_cache) >= 16:                # several versions can take turns (Setup list and the running one)
                _cache.clear()
            _cache[key] = result
    if isinstance(result, UnsupportedBuild):
        raise UnsupportedBuild(result.version)
    return result


def _identify(path, read_version, read_hash):
    version = read_version(path)
    candidates = [build for build in SUPPORTED_BUILDS if build.version == version]
    if not candidates:
        return UnsupportedBuild(version)
    for build in candidates:
        if build.sha256 is None:
            return build
    digest = read_hash(path)
    for build in candidates:
        if build.sha256 == digest:
            return build
    return UnsupportedBuild(version)
