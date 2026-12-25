"""Measure a calibrated knob pointer in Rekordbox screen captures."""

import argparse
import csv
import json
import math
from contextlib import ExitStack
from itertools import combinations
from pathlib import Path
from statistics import median
from time import sleep

from .errors import describe
from .desktop_capture import RekordboxCapture, write_bitmap


def pointer_angle(width, height, pixels, *, center, radii, rgb, tolerance):
    """Clockwise degrees from 12 o'clock, or None for absent/ambiguous evidence."""
    cx, cy = center
    inner, outer = (radius ** 2 for radius in radii)
    red, green, blue = rgb
    angles = []
    for y in range(height):
        for x in range(width):
            dx, dy = x - cx, y - cy
            if not inner <= dx * dx + dy * dy <= outer:
                continue
            offset = (y * width + x) * 4
            b, g, r = pixels[offset:offset + 3]
            if max(abs(r - red), abs(g - green), abs(b - blue)) <= tolerance:
                angles.append(math.atan2(dx, -dy))
    if len(angles) < 3:
        return None
    mean = math.atan2(sum(map(math.sin, angles)), sum(map(math.cos, angles)))
    spread = max(abs((angle - mean + math.pi) % math.tau - math.pi) for angle in angles)
    if math.degrees(spread) > 18:
        return None
    return math.degrees(mean)


def angle_distance(first, second):
    return abs((first - second + 180) % 360 - 180)


class MixerScreen:
    def __init__(self, path, latency, *, control, deck, capture=None):
        self.profile = profile = json.loads(path.read_text(encoding="utf-8-sig"))
        if (profile.get("control"), profile.get("deck")) != (control, deck):
            raise ValueError("The image profile does not fit the deck and control.")
        if not isinstance(profile.get("layout"), str) or not profile["layout"].strip():
            raise ValueError("The image profile needs a layout identifier, such as version, skin and scaling.")
        for key, length in (("client_size", 2), ("region", 4), ("center", 2), ("radii", 2), ("rgb", 3)):
            values = profile.get(key)
            if not isinstance(values, list) or len(values) != length or any(type(v) is not int for v in values):
                raise ValueError(f"{key} in the image profile needs {length} integers.")
        x, y = profile["center"]
        width, height = profile["region"][2:]
        inner, outer = profile["radii"]
        tolerance = profile.get("tolerance", 14)
        if (not (0 < inner < outer <= min(x, y, width - x - 1, height - y - 1))
                or not all(0 <= v <= 255 for v in profile["rgb"])
                or type(tolerance) is not int or not 0 <= tolerance <= 64):
            raise ValueError("Invalid ring geometry or marker color in the image profile.")
        self.angle_options = {key: profile[key] for key in ("center", "radii", "rgb")}
        self.angle_options["tolerance"] = tolerance
        self.capture = capture if capture is not None else RekordboxCapture()
        self.latency = latency
        self.folder = latency.path.with_suffix(".frames")
        self.folder.mkdir()
        (self.folder / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")

    def sample(self, detail, *, preflight=False):
        name = "preflight.bmp" if preflight else f"{int(detail.split('|', 1)[0]):03d}.bmp"
        stage = "mixer_screen_preflight" if preflight else "mixer_screen_sample"
        result = {"checkpoint": detail}
        try:
            width, height, pixels, start, end = self.capture.capture(
                self.profile["region"], client_size=self.profile["client_size"])
        except (OSError, ValueError) as error:
            self.latency.mark(stage, detail=json.dumps({**result, "status": "capture-error", "error": describe(error)}))
            if preflight:
                raise
            return
        write_bitmap(self.folder / name, width, height, pixels)
        angle = pointer_angle(width, height, pixels, **self.angle_options)
        result.update(status="ok" if angle is not None else "pointer-ambiguous",
                      angle_deg=angle, frame=name, capture_ms=round((end - start) * 1000, 3))
        self.latency.mark(stage, timestamp=(start + end) / 2, detail=json.dumps(result))
        if preflight and angle is None:
            raise ValueError(f"Control marker not unambiguous. Image: {self.folder / name}")


def run_windows_probe(args, midi, inputs, outputs):
    """Run the screen experiment with only its selected MIDI output."""
    from .definitions import DDJ_SX_PORT
    from .environment import rekordbox_running, wait_for_rekordbox_port
    from .latency import LatencyLog
    from .mixer_value_probe import run
    from .virtualmidi import VirtualMidiDevice
    from .winmm import choose

    use_learn = args.probe_mixer_format.startswith("learn-")
    with ExitStack() as stack:
        latency = stack.enter_context(LatencyLog(args.latency_log, timestamped=True))
        screen = MixerScreen(args.probe_mixer_screen, latency,
                             control=args.probe_mixer_control, deck=args.probe_mixer_deck)
        if args.probe_context:
            latency.mark("app_probe_context", detail=args.probe_context)
        if use_learn:
            if args.output.casefold() == DDJ_SX_PORT.casefold():
                raise ValueError("MIDI Learn requires a neutral MIDI port.")
            port = choose(outputs, args.output, "MIDI Learn output")
            output = stack.enter_context(midi.output(port))
            transport = "winmm"
            print(f"MIDI Learn: {port.name}. Set the test function to BF10.", flush=True)
        else:
            if rekordbox_running():
                raise ValueError("Close Rekordbox, start the measurement run and then open Rekordbox.")
            if any(port.name.casefold() == DDJ_SX_PORT.casefold() for port in (*inputs, *outputs)):
                raise ValueError(f"{DDJ_SX_PORT} is already in use.")
            output = stack.enter_context(VirtualMidiDevice(DDJ_SX_PORT, None))
            wait_for_rekordbox_port(DDJ_SX_PORT)
            transport = "sdk"
            print(f"{DDJ_SX_PORT} is ready. Open Rekordbox now.", flush=True)

        def send(message, *, native):
            latency.mark(f"{transport}_begin", output=message)
            output.send(message)
            latency.mark(f"{transport}_end", output=message)

        input("Show the Rekordbox mixer, pause the test deck and press Enter. ")
        print("Bring Rekordbox to the foreground now. The measurement starts in 5 seconds.", flush=True)
        sleep(5)
        screen.sample("preflight", preflight=True)
        run(send, latency, control=args.probe_mixer_control, deck=args.probe_mixer_deck,
            format_name=args.probe_mixer_format, hold=args.probe_mixer_hold, sample=screen.sample)


def summarize(path, resolution):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    checkpoints = {row["detail"]: float(row["seconds"]) for row in rows
                   if row["stage"] == "mixer_probe_checkpoint"}
    samples = {}
    for row in rows:
        if row["stage"] == "mixer_screen_sample":
            result = json.loads(row["detail"])
            key = result.pop("checkpoint")
            if key in samples:
                raise ValueError(f"Duplicate position for measurement point {key}.")
            samples[key] = (float(row["seconds"]), result)
    points = []
    groups = {}
    for key, time in checkpoints.items():
        _, control, deck, protocol, direction, raw = key.split("|")
        value = int(raw)
        captured, result = samples.get(key, (None, {"status": "missing", "angle_deg": None}))
        angle = result.get("angle_deg")
        point = dict(control=control, deck=int(deck), protocol=protocol, direction=direction, midi=value,
                     checkpoint_seconds=time, capture_delay_ms=None if captured is None else round((captured - time) * 1000, 3),
                     **result)
        points.append(point)
        if angle is not None and result["status"] == "ok" and captured >= time:
            groups.setdefault((control, deck, protocol, direction), {})[value] = angle

    spans = []
    for (control, deck, protocol, direction), values in groups.items():
        endpoints = {}
        for endpoint, ordered in (("low", sorted(values)), ("high", sorted(values, reverse=True))):
            expected = 0 if endpoint == "low" else 16383
            if ordered[0] != expected:
                continue
            first_change = next((v for v in ordered[1:]
                                 if angle_distance(values[v], values[expected]) > resolution), None)
            endpoints[endpoint] = first_change
        same_msb = {}
        for low, high in ((0, 127), (8192, 8319), (16256, 16383)):
            if low in values and high in values:
                same_msb[f"{low}-{high}"] = angle_distance(values[low], values[high])
        spans.append(dict(control=control, deck=int(deck), protocol=protocol, direction=direction,
                          measured=len(values), first_distinguishable_value=endpoints, same_msb_degrees=same_msb))
    direction_differences = []
    for (control, deck, protocol, direction), ascending in groups.items():
        if direction != "up":
            continue
        descending = groups.get((control, deck, protocol, "down"), {})
        common = ascending.keys() & descending.keys()
        if common:
            differences = [angle_distance(ascending[value], descending[value]) for value in common]
            direction_differences.append(dict(control=control, deck=int(deck), protocol=protocol,
                                              points=len(common), median_deg=median(differences), max_deg=max(differences)))
    return dict(angle_threshold_deg=resolution, checkpoints=len(points),
                measured=sum(len(values) for values in groups.values()), endpoints=spans,
                direction_differences=direction_differences, points=points)


def compare(paths, resolution):
    reports = [{"log": str(path), **summarize(path, resolution)} for path in paths]
    profiles = []
    for path in paths:
        profile = path.with_suffix(".frames") / "profile.json"
        profiles.append(json.loads(profile.read_text(encoding="utf-8")) if profile.is_file() else None)
    comparisons = []
    for i, j in combinations(range(len(paths)), 2):
        pair = {"logs": [str(paths[i]), str(paths[j])]}
        if profiles[i] is None or profiles[i] != profiles[j]:
            comparisons.append({**pair, "status": "incompatible-or-missing-profile"})
            continue
        valid = []
        for report in (reports[i], reports[j]):
            valid.append({(p["direction"], p["midi"]): p for p in report["points"]
                          if p["status"] == "ok" and p["capture_delay_ms"] >= 0})
        a, b = valid
        deltas = []
        for direction, value in sorted(a.keys() & b.keys()):
            first, second = a[(direction, value)], b[(direction, value)]
            difference = angle_distance(first["angle_deg"], second["angle_deg"])
            deltas.append(dict(direction=direction, midi=value, difference_deg=difference,
                               distinguishable=difference > resolution))
        comparisons.append({**pair, "status": "ok" if deltas else "no-common-measurements", "points": deltas})
    return {"reports": reports, "comparisons": comparisons}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview", help="photograph the Rekordbox window after a short wait")
    preview.add_argument("bmp", type=Path)
    preview.add_argument("--delay", type=float, default=5)
    report = commands.add_parser("report", help="evaluate MIDI checkpoints and angles as JSON")
    report.add_argument("csv", type=Path, nargs="+")
    report.add_argument("--angle-threshold", type=float, default=2)
    args = parser.parse_args(argv)
    try:
        if args.command == "preview":
            print("Bring Rekordbox to the foreground.", flush=True)
            sleep(args.delay)
            width, height, pixels, _, _ = RekordboxCapture().capture()
            write_bitmap(args.bmp, width, height, pixels)
            print(f"{width} x {height}: {args.bmp}")
        else:
            if not 0 < args.angle_threshold < 180:
                parser.error("--angle-threshold must be between 0 and 180 degrees.")
            result = (summarize(args.csv[0], args.angle_threshold) if len(args.csv) == 1
                      else compare(args.csv, args.angle_threshold))
            print(json.dumps(result, indent=2))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Rekordbox screen measurement: {describe(error)}\n")


if __name__ == "__main__":
    main()
