"""Analysis metadata for the exact track associated with a live deck."""

import bisect
import math
import struct
from dataclasses import dataclass

from .rekordbox_colors import cue_index_rgb


TAG_HEADER = struct.Struct(">4sII")
BEAT = struct.Struct(">HHI")
MAX_ANALYSIS_BYTES = 16 * 1024 * 1024


def _chunks(data):
    if len(data) < 28:
        raise ValueError("Incomplete ANLZ file header.")
    signature, offset, end = TAG_HEADER.unpack_from(data)
    if signature != b"PMAI" or not 28 <= offset <= end == len(data):
        raise ValueError("Invalid ANLZ file bounds.")
    while offset < end:
        if end - offset < TAG_HEADER.size:
            raise ValueError("Incomplete ANLZ tag header.")
        name, header, size = TAG_HEADER.unpack_from(data, offset)
        if not TAG_HEADER.size <= header <= size <= end - offset:
            raise ValueError("Invalid ANLZ tag bounds.")
        yield name, header, memoryview(data)[offset:offset + size]
        offset += size


def _analysis_chunks(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_ANALYSIS_BYTES + 1)
    if len(data) > MAX_ANALYSIS_BYTES:
        raise ValueError("The ANLZ file exceeds the diagnosis limit.")
    return _chunks(data)


@dataclass(frozen=True)
class BeatGrid:
    times_ms: tuple[int, ...]
    numbers: tuple[int, ...] = ()
    tempos: tuple[int, ...] = ()

    def locate(self, position_ms):
        """Beat number 1-4, phase 0..1 and beat length in ms; None if the data is not trustworthy.

        Before the first and after the last grid beat the neighbouring beat
        length is continued, so intros and tails keep a beat count.
        """
        times, numbers = self.times_ms, self.numbers
        if len(times) < 2 or len(numbers) != len(times) or not all(1 <= n <= 4 for n in numbers):
            return None
        right = bisect.bisect_right(times, position_ms)
        if 0 < right < len(times):
            begin, end = times[right - 1:right + 1]
            return numbers[right - 1], (position_ms - begin) / (end - begin), end - begin
        edge = 0 if right == 0 else -1
        interval = abs(times[1] - times[0]) if right == 0 else times[-1] - times[-2]
        steps = math.floor((position_ms - times[edge]) / interval)
        number = (numbers[edge] - 1 + steps) % 4 + 1
        return number, (position_ms - times[edge] - steps * interval) / interval, interval

    def phase(self, position_ms):
        right = bisect.bisect_right(self.times_ms, position_ms)
        if not 0 < right < len(self.times_ms):
            return None
        begin, end = self.times_ms[right - 1:right + 1]
        return (position_ms - begin) / (end - begin)


WAVEFORM_ENTRIES_PER_SECOND = 150
MIN_LENGTH_S, MAX_LENGTH_S = 5., 6 * 3600.


def read_length(path):
    """Track length in seconds from the detail waveform (PWV3, 150 entries/s) of an ANLZ0000.EXT.

    PWV5 holds the same number of entries; a mismatch or a damaged tag means no length.
    The last beat of the grid is deliberately not used: tracks may end after it.
    """
    counts = {}
    for kind, header, chunk in _analysis_chunks(path):
        if kind in (b"PWV3", b"PWV5"):
            if header < 20 or len(chunk) < 20:
                raise ValueError("Incomplete waveform header.")
            entry_bytes, count = struct.unpack_from(">II", chunk, 12)
            if entry_bytes not in (1, 2) or len(chunk) - header != count * entry_bytes:
                raise ValueError("Waveform entries do not match the tag.")
            counts[kind] = count
    if b"PWV3" not in counts or counts.get(b"PWV5", counts[b"PWV3"]) != counts[b"PWV3"]:
        raise ValueError("No consistent detail waveform.")
    length = counts[b"PWV3"] / WAVEFORM_ENTRIES_PER_SECOND
    if not MIN_LENGTH_S <= length <= MAX_LENGTH_S:
        raise ValueError("Implausible track length.")
    return length


def read_grid(path):
    for kind, header, chunk in _analysis_chunks(path):
        if kind != b"PQTZ":
            continue
        if header < 24:
            raise ValueError("Incomplete PQTZ header.")
        count, = struct.unpack_from(">I", chunk, 20)
        if len(chunk) - header != count * BEAT.size:
            raise ValueError("PQTZ beat count does not match the tag.")
        entries = tuple(BEAT.iter_unpack(chunk[header:]))
        beats = tuple(time for _, _, time in entries)
        if any(second <= first for first, second in zip(beats, beats[1:])):
            raise ValueError("PQTZ beat positions are not strictly ascending.")
        return BeatGrid(beats, tuple(number for number, _, _ in entries), tuple(tempo for _, tempo, _ in entries))
    return None


def read_exported_colors(path):
    """Read explicit exported RGB or a documented cue color index."""
    colors = {}
    seen = set()
    for kind, header, chunk in _analysis_chunks(path):
        if kind != b"PCO2":
            continue
        if header < 20:
            raise ValueError("Incomplete PCO2 header.")
        cue_type, count = struct.unpack_from(">IH", chunk, 12)
        if cue_type != 1:
            continue
        cursor = header
        for _ in range(count):
            if len(chunk) - cursor < 48:
                raise ValueError("Incomplete PCP2 cue.")
            tag, entry_header, size = TAG_HEADER.unpack_from(chunk, cursor)
            if tag != b"PCP2" or not 12 <= entry_header <= size <= len(chunk) - cursor or size < 48:
                raise ValueError("Invalid PCP2 bounds.")
            slot, = struct.unpack_from(">I", chunk, cursor + 12)
            comment_length, = struct.unpack_from(">I", chunk, cursor + 40)
            if comment_length > size - 48:
                raise ValueError("Invalid PCP2 comment length.")
            offset = cursor + 44 + comment_length
            color_index, *components = chunk[offset:offset + 4]
            cursor += size
            if 1 <= slot <= 8:
                if slot in seen:
                    raise ValueError("Duplicate hot cue slot number in the analysis.")
                seen.add(slot)
                if any(components):
                    colors[slot] = "#" + bytes(components).hex()
                elif (color := cue_index_rgb(color_index)) is not None:
                    colors[slot] = f"#{color:06x}"
    return colors
