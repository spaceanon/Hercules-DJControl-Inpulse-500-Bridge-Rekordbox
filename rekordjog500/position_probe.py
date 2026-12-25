"""Generate and analyze a stereo position probe for offline DJ comparisons."""

import argparse
import csv
import json
import math
import statistics
import sys
import wave
from array import array
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .errors import describe
from .definitions import DECK_CHANNELS, HardwareCC, HardwareNote

RATE = 44_100
REFERENCE_HZ = 800
START_HZ = 1_400
HZ_PER_SECOND = 100
DURATION = 30
MAX_DURATION = 90


@dataclass(frozen=True)
class Point:
    time: float
    position: float | None


def generate(path: Path, duration: float = DURATION) -> None:
    samples = array("h")
    for index in range(round(RATE * duration)):
        time = index / RATE
        volume = 5500 * min(1.0, time / .02, (duration - time) / .02)
        samples.append(round(volume * math.sin(math.tau * REFERENCE_HZ * time)))
        phase = START_HZ * time + HZ_PER_SECOND * time ** 2 / 2
        samples.append(round(volume * math.sin(math.tau * phase)))
    if sys.byteorder == "big":
        samples.byteswap()
    with path.open("xb") as stream, wave.open(stream, "wb") as track:
        track.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        track.writeframes(samples.tobytes())


def frequency(samples: array, rate: int) -> float | None:
    if max(samples) - min(samples) < 400:
        return None
    crossings = []
    previous = samples[0]
    for index in range(1, len(samples)):
        current = samples[index]
        if previous <= 0 < current:
            crossings.append(index - 1 - previous / (current - previous))
        previous = current
    if len(crossings) < 5:
        return None
    periods = [b - a for a, b in zip(crossings, crossings[1:])]
    typical = statistics.median(periods)
    if any(abs(period - typical) > typical * .20 for period in periods):
        return None
    return rate / statistics.mean(periods)


def position_points(path: Path) -> list[Point]:
    with wave.open(str(path), "rb") as stream:
        if stream.getnchannels() != 2 or stream.getsampwidth() != 2:
            raise ValueError(f"{path}: Stereo WAV with 16 bit PCM required.")
        rate = stream.getframerate()
        samples = array("h", stream.readframes(stream.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    window = max(8, round(rate * .032))
    stride = max(1, round(rate * .008))
    points = []
    for frame in range(0, len(samples) // 2 - window + 1, stride):
        start, end = 2 * frame, 2 * (frame + window)
        left = frequency(samples[start:end:2], rate)
        right = frequency(samples[start + 1:end:2], rate)
        position = None
        if left is not None and right is not None:
            estimate = (right / left * REFERENCE_HZ - START_HZ) / HZ_PER_SECOND
            if 0 <= estimate <= MAX_DURATION:
                position = estimate
        points.append(Point((frame + window / 2) / rate, position))
    return points


def write_points(path: Path, points: list[Point]) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("time_s", "position_s"))
        for point in points:
            position = "" if point.position is None else f"{point.position:.6f}"
            writer.writerow((f"{point.time:.6f}", position))


def load_points(path: Path) -> list[Point]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [Point(float(row["time_s"]), float(row["position_s"]) if row["position_s"] else None)
                for row in csv.DictReader(stream)]


def write_actions(midi_path: Path, output: Path, deck: int, offset: float,
                  vinyl_start: str | None = None, *, label_prefix: str = "") -> None:
    series = []
    probe_windows = {}
    vinyl = vinyl_start == "on"
    vinyl_held = touched = False
    with midi_path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if "stage" in row:
                if (row["stage"] in ("app_probe_start", "app_probe_stop")
                        and row["detail"].startswith(label_prefix)):
                    probe_windows.setdefault(row["detail"], {})[row["stage"]] = float(row["seconds"]) + offset
                if row["stage"] != "input":
                    continue
                status, code, value = (int(byte, 16) for byte in row["input"].split())
            else:
                status, code, value = (int(row[key], 16) for key in ("status", "data1", "data2"))
            route = DECK_CHANNELS.get(status & 0x0F)
            if not route or route[0] != deck - 1:
                continue
            kind = status >> 4
            if kind in (8, 9):
                pressed = kind == 9 and value != 0
                if code == HardwareNote.VINYL and not route[1]:
                    if pressed and not vinyl_held:
                        vinyl = not vinyl
                    vinyl_held = pressed
                if code == HardwareNote.JOG_TOUCH:
                    touched = pressed
                continue
            if (kind != 0xB or value in (0, 0x40)
                    or code not in (HardwareCC.JOG_EDGE, HardwareCC.JOG_TOP)):
                continue
            mode = "rim" if code == HardwareCC.JOG_EDGE else "platter"
            layer = "shift-" if route[1] else ""
            direction = "cw" if value < 0x40 else "ccw"
            ticks = min(value, 0x80 - value)
            state = ""
            if vinyl_start is not None:
                state = "vinyl-on-" if vinyl else "vinyl-off-"
                if mode == "platter" and vinyl and touched and not layer:
                    mode = "scratch"
            series.append((float(row["seconds"]) + offset, f"{state}{layer}{mode}-{direction}", ticks))

    segments: list[tuple[str, float, float, int, int]] = []
    for time, gesture, ticks in series:
        if segments and gesture == segments[-1][0] and 0 <= time - segments[-1][2] <= .10:
            label, start, _, count, total_ticks = segments[-1]
            segments[-1] = label, start, time, count + 1, total_ticks + ticks
        else:
            segments.append((gesture, time, time, 1, ticks))
    occurrences = Counter()
    with output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("label", "start_s", "stop_s", "ticks"))
        if probe_windows:
            for label, marks in probe_windows.items():
                start, stop = marks.get("app_probe_start"), marks.get("app_probe_stop")
                if start is not None and stop is not None and stop > start:
                    ticks = sum(ticks for at, _, ticks in series if start - .000001 <= at <= stop + .000001)
                    writer.writerow((label, f"{start:.6f}", f"{stop:.6f}", ticks))
            return
        for gesture, start, stop, count, ticks in segments:
            if count >= 3 and stop - start >= .008:
                occurrences[gesture] += 1
                writer.writerow((f"{gesture}-{occurrences[gesture]:02d}", f"{start:.6f}", f"{stop:.6f}", ticks))


def aligned_offset(midi_path: Path, audio_clock: Path, midi_clock: Path | None) -> float:
    audio = json.loads(audio_clock.read_text(encoding="utf-8"))
    audio_start = audio.get("first_sample_qpc")
    if not audio_start or audio.get("timestamp_discontinuities") or not audio.get("frames"):
        raise ValueError(f"{audio_clock}: No continuous audio time base.")
    if midi_clock:
        origin = json.loads(midi_clock.read_text(encoding="utf-8")).get("midi_origin_qpc")
    else:
        with midi_path.open(encoding="utf-8-sig", newline="") as stream:
            origin = next((row["detail"] for row in csv.DictReader(stream)
                           if row.get("stage") == "clock_origin"), None)
    if origin is None or not math.isfinite(float(origin)) or not math.isfinite(audio_start):
        raise ValueError(f"{midi_path}: MIDI QPC zero mark is missing.")
    return float(origin) - audio_start


def motion_metrics(points: list[Point], start: float, stop: float, *,
                   previous_stop: float = -math.inf,
                   next_start: float = math.inf) -> tuple[float | None, float | None, float | None]:
    before_start = max(start - .20, previous_stop + .016)
    before = [p for p in points if before_start <= p.time < start - .016 and p.position is not None]
    during = [p for p in points if start <= p.time <= stop and p.position is not None]
    after_end = min(stop + .20, next_start - .016)
    after = [p for p in points if stop + .016 <= p.time <= after_end and p.position is not None]
    if len(before) < 3:
        return None, None, None
    reference = before[-1]
    speed = (reference.position - before[0].position) / (reference.time - before[0].time)

    def deviation(point):
        return point.position - (reference.position + speed * (point.time - reference.time))

    onset = None
    response = [p for p in points if start <= p.time <= after_end and p.position is not None]
    for a, b in zip(response, response[1:]):
        if b.time - a.time <= .017 and abs(deviation(a)) >= .015 and abs(deviation(b)) >= .015:
            onset = max(0, (a.time - start) * 1000)
            break
    if len(during) < 2:
        return onset, None, None
    last = during[-1]
    preceding = [p for p in during if .008 <= last.time - p.time <= .048]
    if stop - last.time > .048 or not preceding:
        return onset, None, None
    anchor = preceding[0]
    final_speed = (deviation(last) - deviation(anchor)) / (last.time - anchor.time)
    # The analysis window can straddle a speed change and be rejected.
    # Estimate the position at the actual stop from the last valid run.
    displacement = deviation(last) + final_speed * (stop - last.time)
    tail = None if not after else deviation(after[-1]) - displacement
    return onset, displacement, tail


def read_actions(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or len({row["label"] for row in rows}) != len(rows):
        raise ValueError(f"{path}: Actions need unique labels.")
    windows = sorted((float(row["start_s"]), float(row["stop_s"]), row["label"],
                      int(row["ticks"]) if row.get("ticks") else None) for row in rows)
    if any(not start < stop for start, stop, _, _ in windows):
        raise ValueError("start_s must be before stop_s.")
    return {
        label: (start, stop, windows[i - 1][1] if i else -math.inf,
                windows[i + 1][0] if i + 1 < len(windows) else math.inf, ticks)
        for i, (start, stop, label, ticks) in enumerate(windows)
    }


def measure(points, window):
    start, stop, previous_stop, next_start, ticks = window
    reaction, displacement, tail = motion_metrics(
        points, start, stop, previous_stop=previous_stop, next_start=next_start)
    per_tick = displacement * 1000 / ticks if ticks and displacement is not None else None
    return reaction, displacement, tail, ticks, (stop - start) * 1000, per_tick


def summary(position: Path, actions: Path) -> None:
    series = load_points(position)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("label", "reaction_ms", "displacement_s", "tail_s",
                     "ticks", "gesture_ms", "displacement_ms_per_tick"))
    for label, window in read_actions(actions).items():
        writer.writerow((label, *("" if v is None else f"{v:.4f}" for v in measure(series, window))))


def compare(position_a: Path, actions_a: Path, position_b: Path, actions_b: Path) -> None:

    controls_a, controls_b = read_actions(actions_a), read_actions(actions_b)
    if not controls_a.keys() & controls_b.keys():
        raise ValueError("Both action CSV files need common labels.")
    series_a, series_b = load_points(position_a), load_points(position_b)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("label", "reference_reaction_ms", "test_reaction_ms",
                     "reference_displacement_s", "test_displacement_s",
                     "reference_tail_s", "test_tail_s", "reference_ticks", "test_ticks",
                     "reference_gesture_ms", "test_gesture_ms",
                     "reference_displacement_ms_per_tick", "test_displacement_ms_per_tick"))
    for label in controls_a:
        if label not in controls_b:
            continue
        a = measure(series_a, controls_a[label])
        b = measure(series_b, controls_b[label])
        writer.writerow((label, *("" if v is None else f"{v:.4f}"
                                   for values in zip(a, b) for v in values)))
    unmatched = controls_a.keys() ^ controls_b.keys()
    if unmatched:
        print(f"Actions without a counterpart: {', '.join(sorted(unmatched))}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("make", help="create a stereo test track as WAV")
    make.add_argument("wav", type=Path)
    make.add_argument("--seconds", type=float, default=DURATION)
    analyze = commands.add_parser("analyze", help="read time and track position from a recording")
    analyze.add_argument("recording", type=Path)
    analyze.add_argument("csv", type=Path)
    actions = commands.add_parser("actions", help="create jog action windows from a MIDI recording")
    actions.add_argument("midi", type=Path)
    actions.add_argument("csv", type=Path)
    actions.add_argument("--deck", choices=(1, 2), type=int, default=1)
    times = actions.add_mutually_exclusive_group()
    times.add_argument("--offset", type=float,
                         help="time of the MIDI zero mark on the audio clock (seconds)")
    times.add_argument("--audio-clock", type=Path, help="QPC clock file of the WASAPI recording")
    actions.add_argument("--midi-clock", type=Path, help="QPC clock file of a separate raw MIDI recording")
    actions.add_argument("--vinyl-start", choices=("on", "off"),
                         help="distinguish vinyl and capacitive scratch touch in the gesture labels")
    comparison = commands.add_parser("compare", help="compare two position CSVs with aligned actions")
    for key in ("reference", "reference_actions", "test", "test_actions"):
        comparison.add_argument(key, type=Path)
    synopsis = commands.add_parser("summary", help="evaluate the reaction per profile from a recording")
    synopsis.add_argument("position", type=Path)
    synopsis.add_argument("actions", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "make":
            if not 1 <= args.seconds <= MAX_DURATION:
                raise ValueError(f"--seconds must be between 1 and {MAX_DURATION}.")
            generate(args.wav, args.seconds)
        elif args.command == "analyze":
            positions = position_points(args.recording)
            write_points(args.csv, positions)
            print(f"{sum(p.position is not None for p in positions)}/{len(positions)} positions recognized.")
        elif args.command == "actions":
            if args.midi_clock and not args.audio_clock:
                raise ValueError("--midi-clock requires --audio-clock.")
            offset = (aligned_offset(args.midi, args.audio_clock, args.midi_clock)
                      if args.audio_clock else args.offset or 0)
            write_actions(args.midi, args.csv, args.deck, offset, args.vinyl_start)
        elif args.command == "summary":
            summary(args.position, args.actions)
        else:
            compare(args.reference, args.reference_actions, args.test, args.test_actions)
    except (OSError, ValueError, wave.Error) as exc:
        parser.exit(1, f"Position probe: {describe(exc)}\n")


if __name__ == "__main__":
    main()
