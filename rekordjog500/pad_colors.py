"""Pad colors: Rekordbox color index -> Hercules pad codes, for all eight pad modes. The only place to change a color.

The Mixer-port indexes of all pad modes are Rekordbox's own color indexes (rekordbox_colors.py,
checked 19.12.2026 for Hot Cue and 20.12.2026 for the other modes: Hot Cue, Sampler and Velocity
Sampler use the same index set in the logs, the saved fixed sampler colors 56/45 appear live as
56/45, Beat Jump 38/42 are Orange/Red, Slicer 1/4/64 and Slicer Loop 1/27 fit the table). The Hercules codes are bit fields: red bits 5-6, green bits 2-4, blue
bits 0-1; the weak code of each color is about half of every channel.

Only these 16 colors are used. Every other Rekordbox index (1-62) takes the visually nearest
reference color (CIE Lab distance), except for the entries in OVERRIDES.
"""

from math import sqrt

from .rekordbox_colors import cue_index_rgb

# (Rekordbox index, name, bright code, weak code) - released with the user on 19.12.2026.
REFERENCE_COLORS = (
    (0x31, "Pink",        0x63, 0x42),
    (0x38, "Lila",        0x43, 0x22),
    (0x3C, "Helllila",    0x4B, 0x2A),
    (0x3E, "Blauviolett", 0x2B, 0x06),
    (0x01, "Blau",        0x03, 0x02),
    (0x05, "Hellblau",    0x13, 0x0A),
    (0x09, "Cyan",        0x1F, 0x12),
    (0x0E, "Petrol",      0x1E, 0x0D),
    (0x12, "Blaugruen",   0x1D, 0x11),
    (0x16, "Gruen",       0x1C, 0x10),
    (0x1A, "Limette",     0x5C, 0x30),
    (0x1E, "Gelbgruen",   0x7C, 0x50),
    (0x20, "Gelb",        0x78, 0x50),
    (0x26, "Orange",      0x74, 0x4C),
    (0x2A, "Rot",         0x60, 0x40),
    (0x2D, "Pinkrot",     0x61, 0x41),
)
# Rekordbox index -> reference index, where the eye overrules the distance:
# 27 stays orange, 2B stays red, 22 stays yellowish and differs from 27.
OVERRIDES = {0x27: 0x26, 0x2B: 0x2A, 0x22: 0x20}
NEUTRAL = 0x7F        # black/white and unknown: white
WEAK_NEUTRAL = 0x52


def _lab(rgb):
    def linear(value):
        value /= 255
        return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4

    r, g, b = (linear((rgb >> shift) & 255) for shift in (16, 8, 0))
    x, y, z = (.4124 * r + .3576 * g + .1805 * b) / .95047, .2126 * r + .7152 * g + .0722 * b, \
        (.0193 * r + .1192 * g + .9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > .008856 else 7.787 * t + 16 / 116

    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def _nearest(index):
    rgb = _lab(cue_index_rgb(index))
    return min(REFERENCE_COLORS, key=lambda entry: sqrt(sum(
        (a - b) ** 2 for a, b in zip(rgb, _lab(cue_index_rgb(entry[0]))))))


_BY_INDEX = {entry[0]: entry for entry in REFERENCE_COLORS}
BRIGHT_BY_INDEX = {index: _BY_INDEX[OVERRIDES[index]][2] if index in OVERRIDES else _nearest(index)[2]
                   for index in range(1, 63)}
# All other modes (live and stored): 63 = Rekordbox black = no color, 64 = white.
PAD_CODE_BY_INDEX = BRIGHT_BY_INDEX | {63: 0, 64: NEUTRAL}
# Hot Cue keeps its confirmed behavior: black shows as the neutral color.
BRIGHT_BY_INDEX |= {63: NEUTRAL, 64: NEUTRAL}
WEAK_OF = {bright: weak for _, _, bright, weak in REFERENCE_COLORS}
WEAK_OF[NEUTRAL] = WEAK_NEUTRAL


def hot_cue_code(index):
    """Bright Hercules code for a Rekordbox Hot Cue color index (None for an unknown index)."""
    return BRIGHT_BY_INDEX.get(index)


def pad_code(index):
    """Bright Hercules code of a Rekordbox color index for every other pad mode (None if unknown)."""
    return PAD_CODE_BY_INDEX.get(index)
