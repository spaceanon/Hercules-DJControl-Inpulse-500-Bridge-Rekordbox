"""Measure audio changes independently of the position decoder."""

import argparse
import csv
import math
import re
import statistics
import sys
import wave
from array import array
from bisect import bisect_left, bisect_right
from pathlib import Path

from .errors import describe
from .position_probe import (
    REFERENCE_HZ, aligned_offset, motion_metrics, position_points, read_actions,
)
from .probe_integrity import FIELDS as PROBE_FIELDS, audit, write_audit

BLOCK_SECONDS = .005


def reference_changes(path: Path) -> list[tuple[float, complex, float]]:
    with wave.open(str(path), "rb") as wav:
        if wav.getnchannels() != 2 or wav.getsampwidth() != 2:
            raise ValueError(f"{path}: Stereo WAV with 16 bit PCM required.")
        rate = wav.getframerate()
        samples = array("h", wav.readframes(wav.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    left = samples[::2]
    period = rate // math.gcd(rate, REFERENCE_HZ)
    oscillator = [complex(math.cos(-math.tau * i * REFERENCE_HZ / rate),
                          math.sin(-math.tau * i * REFERENCE_HZ / rate)) for i in range(period)]
    previous = None
    result = []
    for i in range(int(len(left) / (rate * BLOCK_SECONDS))):
        begin, end = round(i * rate * BLOCK_SECONDS), round((i + 1) * rate * BLOCK_SECONDS)
        vector = sum(left[j] * oscillator[j % period] for j in range(begin, end)) * 2 / (end - begin)
        if previous is not None:
            result.append((begin / rate, vector, abs(vector - previous)))
        previous = vector
    return result


def activity_times(changes, start, limit, amplitude, threshold):
    activity = [(at, delta / amplitude) for at, _, delta in changes if start <= at <= limit]
    return [at for i, (at, delta) in enumerate(activity) if delta >= threshold
            and (delta >= threshold * 4
                 or (i > 0 and activity[i - 1][1] >= threshold)
                 or (i + 1 < len(activity) and activity[i + 1][1] >= threshold))]


def assess(points, changes, start, stop, previous_stop, next_start):
    pre_start = max(start - .24, previous_stop + .10)
    pre = [(z, change) for at, z, change in changes if pre_start <= at < start - .025]
    if len(pre) < 12:
        return "baseline-unavailable", None, None, None
    amplitude = statistics.median(abs(z) for z, _ in pre)
    if amplitude < 40:
        return "reference-too-quiet", None, None, None
    noise = statistics.median(delta for _, delta in pre) / amplitude
    threshold = max(.06, noise * 8)
    if noise > .025 or sum(delta / amplitude >= threshold for _, delta in pre) > len(pre) / 8:
        return "baseline-unstable", None, None, None

    limit = min(stop + .49, next_start - .05)
    hits = activity_times(changes, start, limit, amplitude, threshold)
    onset = hits[0] - start if hits else None
    end = hits[-1] if hits else None
    tail = None if end is None or limit - end < .025 else max(0, end - stop)

    baseline = [p for p in points if pre_start <= p.time < start - .025 and p.position is not None]
    post_start = max(stop + (.22 if hits else .075), end + .06 if end is not None else -math.inf)
    plateau = [p for p in points if post_start <= p.time <= limit and p.position is not None]
    shift = None
    if len(baseline) >= 8 and len(plateau) >= 8:
        long_slopes = [(b.position - a.position) / (b.time - a.time)
                       for i, a in enumerate(baseline) for b in baseline[i + 1:] if b.time - a.time >= .065]
        if long_slopes:
            speed = statistics.median(long_slopes)
            before = statistics.median(p.position - speed * p.time for p in baseline)
            offsets = [p.position - speed * p.time for p in plateau]
            median = statistics.median(offsets)
            if max(abs(x - median) for x in offsets) < .006:
                shift = median - before
    status = "audio-change" if hits else "no-audio-change"
    if not hits and shift is not None and abs(shift) >= .003:
        status = "track-shift-only"
    return status, onset, tail, shift


def reversal(points, at, until, reference_speed):
    eligible = [p for p in points if at <= p.time <= until and p.position is not None]
    consecutive = 0
    start = None
    for a, b in zip(eligible, eligible[1:]):
        dt = b.time - a.time
        if 0 < dt <= .017 and (b.position - a.position) / dt < reference_speed - .15:
            if not consecutive:
                start = a.time
            consecutive += 1
            if consecutive == 5:
                return (start - at) * 1000
        else:
            consecutive = 0
    return None


def report(wav: Path, actions: Path, midi: Path, clock: Path, out, *, points=None,
           midi_clock: Path | None = None) -> None:
    if points is None:
        points = position_points(wav)
    changes = reference_changes(wav)
    offset = aligned_offset(midi, clock, midi_clock)
    with midi.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        downstream_midi = "stage" in (reader.fieldnames or ())
        rows = list(reader)
        sends = sorted((float(row["seconds"]) + offset, row["output"].split())
                       for row in rows
                       if row.get("stage") in ("sdk_end", "winmm_end") and row.get("id") and row.get("output"))
    integrity = audit(rows) if downstream_midi else {}
    phases = {}
    vinyl_changes = []
    movement_inputs = []
    for row in rows:
        if row.get("stage") == "app_probe_phase":
            label, name = row["detail"].rsplit("|", 1)
            phases.setdefault(label, {})[name] = float(row["seconds"]) + offset
        if row.get("stage") == "app_probe_vinyl":
            vinyl_changes.append(float(row["seconds"]) + offset)
        if row.get("stage") in ("app_probe_command", "input") and row["input"]:
            status, code, value = (int(byte, 16) for byte in row["input"].split())
            valid = ((0x1F, 0x21, 0x22, 0x23, 0x26) if row["stage"] == "app_probe_command"
                     else (0x09, 0x0A))
            if status >> 4 == 0xB and code in valid and value not in (0, 0x40):
                movement_inputs.append(float(row["seconds"]) + offset)
    vinyl_changes.sort()
    movement_inputs.sort()
    times = [at for at, _ in sends]
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("label", "quality", "ticks", "midi_packets", "jog_packets", "jog_abs_steps",
                     "first_sdk_or_winmm_ms", "audio_onset_ms", "audio_after_last_input_ms",
                     "settled_track_shift_ms", "legacy_threshold_ms", "audio_since_first_send_ms",
                     "reverse_position_ms", "last_motion_marker_ms", "release_marker_ms",
                     "audio_tail_while_held_ms", "audio_onset_after_release_ms",
                     "first_jog_send_after_motion_ms", "audio_onset_after_motion_ms", "neutral_packets",
                     "neutral_send_after_stop_ms", *PROBE_FIELDS))
    for label, (start, stop, previous, following, ticks) in read_actions(actions).items():
        setup = bisect_right(vinyl_changes, stop)
        if setup < len(vinyl_changes):
            following = min(following, vinyl_changes[setup])
        begin = bisect_left(times, start - .000001)
        sent = sends[begin:bisect_left(times, stop + .015)]
        jog = [(at, data) for at, data in sent if int(data[0], 16) >> 4 == 0xB
               and int(data[1], 16) in (0x1F, 0x21, 0x22, 0x23, 0x26)]
        quality, onset, tail, shift = assess(points, changes, start, stop, previous, following)
        old, _, _ = motion_metrics(points, start, stop, previous_stop=previous, next_start=following)
        first = (sent[0][0] - start) * 1000 if sent else None
        marks = phases.get(label, {})
        index = bisect_left(movement_inputs, start - .000001)
        axis_start = movement_inputs[index] if index < len(movement_inputs) else math.inf
        jog_start = next((at for at, data in jog if int(data[2], 16) != 64), None)
        neutral = [at for at, data in jog if int(data[2], 16) == 64]
        motion_send = ((jog_start - axis_start) * 1000
                       if jog_start is not None and axis_start <= stop else None)
        motion_audio = ((onset + start - axis_start) * 1000
                        if onset is not None and axis_start <= stop and onset + start >= axis_start else None)
        reverse = marks.get("reverse-ccw")
        reverse_delay = (reversal(points, reverse, min(stop, reverse + .20),
                                  0 if marks.get("motion") is not None else 1)
                         if reverse is not None else None)
        while_held, after_release = None, None
        release, last_motion = marks.get("release"), marks.get("last-motion")
        if release is not None and quality in ("audio-change", "track-shift-only", "no-audio-change"):
            reference = statistics.median(abs(vector) for at, vector, _ in changes
                                          if max(previous + .10, start - .24) <= at < start - .025)
            release_hits = activity_times(changes, release, min(release + .30, following - .05),
                                          reference, .06)
            if release_hits:
                after_release = (release_hits[0] - release) * 1000
            if last_motion is not None and last_motion < release:
                held_hits = activity_times(changes, last_motion, release - .01, reference, .06)
                if held_hits and release - held_hits[-1] >= .025:
                    while_held = (held_hits[-1] - last_motion) * 1000
        metrics = (first,
                   *(1000 * value if value is not None else None for value in (onset, tail, shift)),
                   old, onset * 1000 - first if onset is not None and first is not None else None,
                   reverse_delay,
                   *((marks[name] - start) * 1000 if name in marks else None
                     for name in ("last-motion", "release")),
                   while_held, after_release, motion_send, motion_audio,
                   len(neutral) if downstream_midi else None,
                   (neutral[0] - stop) * 1000 if neutral else None)
        writer.writerow((label, quality, ticks if ticks is not None else "",
                         len(sent) if downstream_midi else "", len(jog) if downstream_midi else "",
                         sum(abs(int(data[2], 16) - 64) for _, data in jog) if downstream_midi else "",
                         *("" if value is None else f"{value:.3f}" for value in metrics),
                         *integrity.get(label, [None] * len(PROBE_FIELDS))))


def compare_reports(reference: Path, test: Path, out) -> None:
    columns = ("ticks", "quality", "audio_onset_ms", "audio_after_last_input_ms",
               "settled_track_shift_ms")

    def read(path):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            data = list(csv.DictReader(stream))
        if not data or any(column not in data[0] for column in columns):
            raise ValueError(f"{path}: A validated audio CSV is expected.")
        values = {row["label"]: row for row in data}
        if len(values) != len(data):
            raise ValueError(f"{path}: Action labels must be unique.")
        return values

    a, b = read(reference), read(test)
    if not a.keys() & b.keys():
        raise ValueError("No common actions in the audio CSV files.")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("label", *(f"{side}_{column}" for column in columns
                                for side in ("reference", "test"))))
    for label, base in a.items():
        if label in b:
            writer.writerow((label, *(row[column] for column in columns for row in (base, b[label]))))
    unmatched = a.keys() ^ b.keys()
    if unmatched:
        print(f"Actions without a counterpart: {', '.join(sorted(unmatched))}", file=sys.stderr)


def match_distances(path: Path, minimum=5., tolerance=.05):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    groups = {}
    for row in rows:
        if row.get("probe_integrity") in ("incomplete", "timing-stretched"):
            continue
        match = re.fullmatch(r"(?:\d+-)?(.+)-(cw|ccw)", row["label"])
        if match and row["settled_track_shift_ms"] and row["audio_after_last_input_ms"]:
            group = groups.setdefault(match.groups(), [])
            group.append((float(row["settled_track_shift_ms"]),
                          float(row["audio_after_last_input_ms"])))
    keys = sorted(groups)
    for index, (first, direction) in enumerate(keys):
        a = groups[first, direction]
        shift_a = statistics.median(s for s, _ in a)
        for second, other_dir in keys[index + 1:]:
            if other_dir != direction:
                continue
            b = groups[second, direction]
            shift_b = statistics.median(s for s, _ in b)
            distance = max(abs(shift_a), abs(shift_b))
            if (min(abs(shift_a), abs(shift_b)) < minimum or shift_a * shift_b <= 0
                    or abs(shift_a - shift_b) > max(2, distance * tolerance)):
                continue
            yield (first, second, direction, len(a), len(b), f"{shift_a:.3f}", f"{shift_b:.3f}",
                   f"{statistics.median(t for _, t in a):.3f}", f"{statistics.median(t for _, t in b):.3f}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "audit":
        parser = argparse.ArgumentParser(description="Count planned, skipped and sent probe events.")
        parser.add_argument("midi", type=Path)
        args = parser.parse_args(argv[1:])
        try:
            write_audit(args.midi, sys.stdout)
        except (OSError, ValueError, KeyError) as error:
            parser.exit(1, f"Probe integrity: {describe(error)}\n")
        return
    if argv and argv[0] == "matched":
        parser = argparse.ArgumentParser(description="Compare equally large measured search movements.")
        parser.add_argument("summary", type=Path)
        args = parser.parse_args(argv[1:])
        try:
            writer = csv.writer(sys.stdout, lineterminator="\n")
            writer.writerow(("profile_a", "profile_b", "direction", "repeats_a", "repeats_b",
                             "track_ms_a", "track_ms_b", "audio_tail_ms_a", "audio_tail_ms_b"))
            writer.writerows(match_distances(args.summary))
        except (OSError, ValueError, KeyError) as error:
            parser.exit(1, f"Distance comparison: {describe(error)}\n")
        return
    if argv and argv[0] == "compare":
        parser = argparse.ArgumentParser(description="Pair two validated application measurements.")
        parser.add_argument("reference", type=Path)
        parser.add_argument("test", type=Path)
        args = parser.parse_args(argv[1:])
        try:
            compare_reports(args.reference, args.test, sys.stdout)
        except (OSError, ValueError) as error:
            parser.exit(1, f"Audio comparison: {describe(error)}\n")
        return
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wav", "actions", "midi", "clock"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--midi-clock", type=Path, help="QPC zero mark of a raw MIDI recording")
    args = parser.parse_args(argv)
    try:
        if args.output:
            with args.output.open("x", encoding="utf-8", newline="") as out:
                report(args.wav, args.actions, args.midi, args.clock, out, midi_clock=args.midi_clock)
        else:
            report(args.wav, args.actions, args.midi, args.clock, sys.stdout, midi_clock=args.midi_clock)
    except (OSError, ValueError, wave.Error) as error:
        parser.exit(1, f"Audio evaluation: {describe(error)}\n")


if __name__ == "__main__":
    main()
