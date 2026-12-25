"""Draws the icon: a jog wheel with an amber ring. Pure Python, the same bytes every time."""

import struct
from math import hypot

SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
RIM, RING, PLATTER, MARK = (0x3A, 0x3A, 0x42), (0xFF, 0xB4, 0x54), (0x21, 0x21, 0x24), (0xF5, 0xF5, 0xF6)
# radius (1 = half the picture), color; from the outside to the inside
DISCS = ((.97, RIM), (.80, RING), (.66, PLATTER), (.16, RING))
MARK_AT = (.055, .24, .58)      # half width, from, to: the white line on the platter


def pixel(x, y, size):
    """(red, green, blue, alpha) with soft edges one pixel wide."""
    middle, scale = size / 2, size / 2
    px, py = (x + .5 - middle) / scale, (y + .5 - middle) / scale
    distance, soft = hypot(px, py), scale
    color, alpha = (0., 0., 0.), 0.
    for radius, paint in DISCS:
        cover = min(1., max(0., (radius - distance) * soft + .5))
        if radius == DISCS[0][0]:
            color, alpha = paint, cover
        else:
            color = tuple(old + (new - old) * cover for old, new in zip(color, paint))
    width, top, bottom = MARK_AT
    width = max(width, .75 / scale)
    cover = min(1., max(0., (width - abs(px)) * soft + .5)) * min(1., max(0., (-py - top) * soft + .5)) \
        * min(1., max(0., (bottom + py) * soft + .5))
    color = tuple(old + (new - old) * cover for old, new in zip(color, MARK))
    return tuple(round(part) for part in color) + (round(alpha * 255),)


def bitmap(size):
    """One picture as a 32 bit bitmap the way an .ico wants it (bottom row first, then an empty mask)."""
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    body = bytearray()
    for y in reversed(range(size)):
        for x in range(size):
            red, green, blue, alpha = pixel(x, y, size)
            body += bytes((blue, green, red, alpha))
    return header + bytes(body) + bytes(((size + 31) // 32) * 4 * size)


def icon():
    pictures = [bitmap(size) for size in SIZES]
    head, at = struct.pack("<HHH", 0, 1, len(SIZES)), 6 + 16 * len(SIZES)
    for size, data in zip(SIZES, pictures):
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), at)
        at += len(data)
    return head + b"".join(pictures)
