"""Compare confirmed SDK sends with load feedback and audible position."""

import argparse
import csv
import sys
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from wave import Error as WaveError

from .errors import describe
from .definitions import TargetCC, TargetNote
from .position_probe import aligned_offset, position_points


@dataclass
class Gesture:
    deck: int
    address: TargetCC
    load: int
    load_at: float | None
    vinyl_led: str
    play_led: str
    cue_led: str
    touching: bool
    start: float
    end: float
    packets: int = 1
    released: float | None = None
    next_action: float = float("inf")


def gestures(rows):
    results = []
    current: list[Gesture | None] = [None, None]
    loaded: list[float | None] = [None, None]
    loads = [0, 0]
    touching = [False, False]
    leds = [{}, {}]
    jog_codes = {TargetCC.WHEEL_BEND, TargetCC.JOG_SCRATCH, TargetCC.JOG_BEND,
                 TargetCC.WHEEL_SEARCH, TargetCC.JOG_SEARCH}
    for row in rows:
        stage = row["stage"]
        if not row["output"] or stage not in (
                "midi_out_loaded_applied", "midi_out_vinyl", "midi_out_play", "midi_out_cue", "sdk_end"):
            continue
        at = float(row["seconds"])
        status, code, value = (int(byte, 16) for byte in row["output"].split())
        if stage == "midi_out_loaded_applied" and status == 0x9B and code < 2:
            if current[code] is not None:
                current[code].next_action = at
            current[code] = None
            loaded[code] = at
            loads[code] += 1
            continue
        deck = status & 0x0F
        if deck > 1:
            continue
        if stage != "sdk_end":
            leds[deck][code] = f"{value:02X}"
            continue
        previous = current[deck]
        if status & 0xF0 == 0x90 and code == TargetNote.JOG_TOUCH:
            if (not value and touching[deck] and previous is not None and previous.touching
                    and previous.released is None):
                previous.released = at
            touching[deck] = bool(value)
        if status & 0xF0 != 0xB0 or code not in jog_codes or value == 0x40:
            continue
        if (previous is not None and previous.address == code and at - previous.end <= .10
                and previous.released is None and previous.touching == touching[deck]
                and previous.vinyl_led == leds[deck].get(0x0D, "")):
            previous.end = at
            previous.packets += 1
            continue
        if previous is not None:
            previous.next_action = at
        current[deck] = Gesture(deck + 1, TargetCC(code), loads[deck], loaded[deck],
                                leds[deck].get(0x0D, ""), leds[deck].get(0x0B, ""),
                                leds[deck].get(0x0C, ""), touching[deck], at, at)
        results.append(current[deck])
    return results


def audio_windows(gesture, times, points, offset):
    def samples(start, end):
        bounds = slice(bisect_left(times, start), bisect_left(times, end))
        return [point for point in points[bounds] if point.position is not None]

    start = gesture.start + offset
    end = max(gesture.end, gesture.released or gesture.end) + offset
    next_action = gesture.next_action + offset
    loaded = gesture.load_at if gesture.load_at is not None else -float("inf")
    before = samples(max(start - .20, loaded + offset + .04), start - .04)
    after = samples(end + .08, min(end + .30, next_action - .025))
    if len(before) < 3 or len(after) < 3:
        return "too-few-positions", None, None, None
    pre_pos = median(point.position for point in before)
    post_pos = median(point.position for point in after)
    rate = (before[-1].position - before[0].position) / (before[-1].time - before[0].time)
    if not .75 <= rate <= 1.25:
        return "no-steady-forward-preroll", pre_pos, post_pos, None
    elapsed = median(point.time for point in after) - median(point.time for point in before)
    return "measured", pre_pos, post_pos, post_pos - pre_pos - rate * elapsed


def write_audit(midi, out, *, wav=None):
    if wav is not None:
        offset = aligned_offset(midi, wav.with_suffix(".clock.json"), None)
        points = position_points(wav)
        if sum(point.position is not None for point in points) < 20:
            raise ValueError("Too few stereo position data of the test track in the audio recording.")
        times = [point.time for point in points]
    with midi.open(encoding="utf-8-sig", newline="") as stream:
        movements = gestures(csv.DictReader(stream))
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("deck", "load", "loaded_s", "cc", "vinyl_led", "play_led", "cue_led",
                     "touch", "first_send_s", "last_send_s", "release_s", "packets",
                     "audio", "position_before_s", "position_after_s", "deviation_s"))
    for item in movements:
        metrics = audio_windows(item, times, points, offset) if wav else ("unrecorded", None, None, None)
        number = lambda value: "" if value is None else f"{value:.6f}"
        writer.writerow((item.deck, item.load, number(item.load_at), f"{item.address:02X}",
                         item.vinyl_led, item.play_led, item.cue_led, int(item.touching),
                         number(item.start), number(item.end), number(item.released), item.packets,
                         metrics[0], *(number(value) for value in metrics[1:])))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("midi", type=Path)
    parser.add_argument("--wav", type=Path)
    args = parser.parse_args(argv)
    try:
        write_audit(args.midi, sys.stdout, wav=args.wav)
    except (OSError, ValueError, WaveError) as error:
        parser.exit(1, f"Load/jog analysis: {describe(error)}\n")


if __name__ == "__main__":
    main()
