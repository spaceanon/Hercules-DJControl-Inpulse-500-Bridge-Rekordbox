"""Summarize live timing logs and compare alternate search timing offline."""

import argparse
import csv
import math
from collections import Counter, defaultdict, deque
from dataclasses import replace
from io import StringIO
from pathlib import Path
from statistics import median

from .errors import describe
from .definitions import DECK_CHANNELS, HardwareCC, TargetCC
from .jog_benchmark import load_capture, percentile, playback
from .jog_sampling_benchmark import STANDARD, packets


def midi_bytes(text):
    return tuple(int(byte, 16) for byte in text.split())


def inspect_log(path: Path) -> str:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or "stage" not in reader.fieldnames:
            raise ValueError(f"{path}: no saved MIDI timing log.")
        rows = list(reader)
    if not any(row["stage"] == "input" for row in rows):
        raise ValueError(f"{path}: the log contains no MIDI inputs yet.")

    events = defaultdict(dict)
    drops = Counter()
    feedback = Counter()
    applied_feedback = Counter()
    timer_lateness = []
    timer_packets = Counter()
    for row in rows:
        if row["stage"] == "drop":
            drops[row["detail"]] += 1
        if row["stage"] == "midi_out_vinyl":
            feedback[row["output"]] += 1
        if row["stage"] == "sx_timer":
            timer_lateness.append(float(row["detail"]))
            timer_packets[row["output"][:5]] += 1
        if row["stage"] == "midi_out_vinyl_applied":
            applied_feedback[row["output"]] += 1
        if row["id"]:
            events[row["id"]].setdefault(row["stage"], []).append(row)

    data = defaultdict(list)
    controls = Counter()
    for event in events.values():
        if not event.get("input"):
            continue
        source = event["input"][0]
        for stage in ("sdk_begin", "sdk_end", "winmm_end"):
            for row in event.get(stage, []):
                status, code, value = midi_bytes(row["output"])
                if stage != "sdk_begin" and status >> 4 == 9:
                    controls[stage, f"{status:02X} {code:02X} {value:02X}"] += 1
        starts = {row["output"]: float(row["seconds"]) for row in event.get("sdk_begin", [])}
        for row in event.get("sdk_end", []):
            status, code, value = midi_bytes(row["output"])
            if status >> 4 != 0xB or code not in (0x21, 0x22, 0x23, 0x26, 0x1F):
                continue
            start = starts.get(row["output"])
            sent, arrived = float(row["seconds"]), float(source["seconds"])
            dequeue = float(event["dequeue"][0]["seconds"]) if event.get("dequeue") else arrived
            data[status & 0xF, code].append((sent, (dequeue - arrived) * 1000,
                                            (sent - arrived) * 1000,
                                            (sent - start) * 1000 if start is not None else None,
                                            value - 64))

    lines = [
        f"# MIDI timing log {path.name}", "",
        f"{sum(bool(event.get('input')) for event in events.values())} inputs with an event ID.",
        "Output times refer to the return of the SDK call.", "",
        "| Deck | CC | Packets | Queue p95 ms | Input → SDK end p95 / max ms | SDK p95 ms | SDK interval p05 / median ms | max. step |",
        "|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for (deck, code), observations in sorted(data.items()):
        observations.sort()
        stamps, queues, ages, sdk, steps = zip(*observations)
        intervals = [(b - a) * 1000 for (a, sign_a), (b, sign_b)
                     in zip(zip(stamps, steps), zip(stamps[1:], steps[1:]))
                     if 0 <= b - a <= .040 and sign_a * sign_b > 0]
        gaps = f"{percentile(intervals, .05):.3f} / {percentile(intervals, .50):.3f}" if intervals else "–"
        durations = [value for value in sdk if value is not None]
        lines.append(f"| {deck + 1} | `{code:02X}` | {len(steps)} | {percentile(queues, .95):.3f} | "
                     f"{percentile(ages, .95):.3f} / {max(ages):.3f} | {percentile(durations, .95):.3f} | "
                     f"{gaps} | {max(map(abs, steps))} |")
    drops_text = ", ".join(f"{key}={value}" for key, value in drops.items()) or "none"
    feedback_text = ", ".join(f"{key}={value}" for key, value in feedback.items()) or "none"
    lines.extend(["", f"Logged drops after removal from the queue: {drops_text}.",
                  f"Vinyl LED feedback: {feedback_text}."])
    if applied_feedback:
        counts = ", ".join(f"{key}={value}" for key, value in applied_feedback.items())
        lines.append(f"Processed vinyl states: {counts}.")
    if timer_lateness:
        counts = ", ".join(f"{key}={value}" for key, value in sorted(timer_packets.items()))
        lines.append(f"SX timer outputs beyond the event table: {counts}. "
                     f"lateness p95 {percentile(timer_lateness, .95):.3f} ms, "
                     f"maximum {max(timer_lateness):.3f} ms.")
    lines.extend(row["detail"] for row in rows if row["stage"] == "queue_summary")
    lines.extend(f"- {stage}, `{note}`, {count}×"
                 for (stage, note), count in sorted(controls.items())
                 if int(note.split()[1], 16) in (0x36, 0x67, 0x3A, 0x17))
    return "\n".join(lines) + "\n"


def motion_input(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError(f"{path}: The file is empty.")
        if "stage" in reader.fieldnames:
            return sorted((float(row["seconds"]), midi_bytes(row["input"]))
                          for row in reader if row["stage"] == "input")
    return load_capture(path)


def compare_timing(path: Path) -> str:
    stream = motion_input(path)
    if not stream:
        raise ValueError(f"{path}: no MIDI inputs.")
    if stream[0][0] < 0:
        start = stream[0][0]
        stream = [(at - start, packet) for at, packet in stream]
    source_intervals = defaultdict(list)
    last = {}
    for at, (status, code, value) in stream:
        if status & 0xF0 != 0xB0 or code not in (0x09, 0x0A) or value in (0, 0x40):
            continue
        route = DECK_CHANNELS.get(status & 0x0F)
        if not route:
            continue
        key = (route[0], route[1], code, value < 64)
        previous = last.get(key)
        if previous is not None and 0 <= at - previous <= .04:
            source_intervals[route[1], code].append((at - previous) * 1000)
        last[key] = at
    header = [
        f"# Offline timing profile – {path.name}", "",
        f"{len(stream)} entries. Intervals only inside related turning series up to 40 ms.", "",
        "| Input | Interval p05 / median ms |", "|---|---:|",
    ]
    for (shift, code), data in sorted(source_intervals.items()):
        header.append(f"| {'SHIFT ' if shift else ''}{'rim' if code == 9 else 'platter'} | "
                      f"{percentile(data, .05):.3f} / {percentile(data, .50):.3f} |")
    header.extend(["", "| Search profile | Packets CC 26 | Sum of absolute steps | Limit ±63 | "
                   "Interval p05 / median ms | max. last packet after the last tick of a series ms |",
                   "|---|---:|---:|---:|---:|---:|"])
    base = replace(STANDARD, sampling="aggregate", every=2, sampling_modes=("bend",))
    candidates = [("Tested profile", base)]
    for ms in (1, 3, 5, 8, 13):
        for gain, accel in ((24, .5), (24, 0), (18, 0), (12, 0)):
            candidates.append((f"{ms} ms, gain {gain}, acceleration {accel:g}",
                               replace(base, search_cadence_ms=ms, search=gain, search_accel=accel)))
    for label, profile in candidates:
        motion = [(at, status, value - 64) for at, (status, cc, value)
                  in packets(playback(profile, stream).output) if cc == TargetCC.WHEEL_SEARCH]
        by_deck = defaultdict(list)
        for at, status, delta in motion:
            by_deck[status & 0xF].append((at, delta))
        intervals = [(b - a) * 1000 for series in by_deck.values()
                     for (a, delta_a), (b, delta_b) in zip(series, series[1:])
                     if 0 <= b - a <= .04 and delta_a * delta_b > 0]
        tails = []
        for deck, series in by_deck.items():
            stamps = [at for at, (status, code, value) in stream
                      if status == 0xB4 + deck and code == 0x09 and value not in (0, 0x40)]
            ends = [at for at, later in zip(stamps, stamps[1:]) if later - at > .04] + stamps[-1:]
            j = 0
            for end in ends:
                while j < len(series) and series[j][0] < end:
                    j += 1
                if j < len(series) and series[j][0] - end <= .008001:
                    tails.append((series[j][0] - end) * 1000)
        header.append(f"| {label} | {len(motion)} | {sum(abs(delta) for _, _, delta in motion)} | "
                      f"{sum(abs(delta) == 63 for _, _, delta in motion)} | "
                      f"{percentile(intervals, .05):.3f} / {percentile(intervals, .50):.3f} | "
                      f"{max(tails, default=0):.3f} |")
    return "\n".join(header) + "\n"


def rotation_resolution(path: Path, turns: int) -> str:
    totals, travel = Counter(), Counter()
    for _, (status, address, value) in motion_input(path):
        if status in (0xB1, 0xB2) and address in (0x09, 0x0A) and value != 0:
            route = (status, address)
            delta = value if value < 0x40 else value - 0x80
            totals[route] += delta
            travel[route] += abs(delta)
    if not totals:
        raise ValueError(f"{path}: no unshifted rim or platter pulses.")
    lines = ["deck,surface,net_ticks,travel_ticks,net_ticks_per_turn"]
    for (status, address), net in sorted(totals.items()):
        surface = "rim" if address == 0x09 else "platter"
        lines.append(f"{status - 0xB0},{surface},{net},{travel[status, address]},{abs(net)/turns:.3f}")
    return "\n".join(lines) + "\n"


def slow_impulses(path: Path, gap_ms: float = 5) -> str:
    """Match isolated unit ticks by WinMM timestamp and then by queue event ID."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not any(row.get("stage") == "sx_geometry" for row in rows):
        raise ValueError(f"{path}: An SX geometry live log is expected.")
    raw = any(row["stage"] == "sx_raw_jog_enabled" for row in rows)
    source_stage = "winmm_jog" if raw else "input"
    events = defaultdict(deque)
    sends = defaultdict(list)
    dropped = {}
    source = defaultdict(list)
    rim_uses_cc26 = any(row["stage"] == "sx_final_candidates" and "rim_cc26=True" in row["detail"].split()
                        for row in rows)
    normal_routes = {HardwareCC.JOG_EDGE: (TargetCC.WHEEL_SEARCH if rim_uses_cc26 else TargetCC.WHEEL_BEND,),
                     HardwareCC.JOG_TOP: (TargetCC.JOG_SCRATCH, TargetCC.JOG_BEND)}
    for row in rows:
        stage, event_id = row["stage"], row["id"]
        if stage == "input":
            events[row["seconds"], row["input"]].append(event_id)
        elif stage == "drop":
            dropped[event_id] = row["detail"]
        elif stage == "sdk_end" and event_id and row["output"].startswith(("B0 ", "B1 ")):
            sends[event_id].append(row)
        if stage == source_stage:
            status, code, value = midi_bytes(row["input"])
            route = DECK_CHANNELS.get(status & 0x0F)
            if status & 0xF0 == 0xB0 and route is not None and code in normal_routes and value:
                deck, shifted = route
                source[deck].append((float(row["seconds"]), code, value, shifted, row))

    result = StringIO()
    writer = csv.writer(result, lineterminator="\n")
    writer.writerow(("seconds", "deck", "surface", "direction", "prev_gap_ms", "next_gap_ms",
                     "input_stage", "input", "event_id", "sdk", "target_steps", "input_to_sdk_ms", "result"))

    for deck, sequence in sorted(source.items()):
        sequence.sort(key=lambda tick: tick[0])
        for index, (at, code, value, shifted, row) in enumerate(sequence):
            before = (at - sequence[index - 1][0]) * 1000 if index else None
            after = (sequence[index + 1][0] - at) * 1000 if index < len(sequence) - 1 else None
            if shifted or value not in (1, 0x7F) or any(
                    gap is not None and gap < gap_ms for gap in (before, after)):
                continue
            match = events[row["seconds"], row["input"]]
            event_id = match.popleft() if match else ""
            packets = sends.get(event_id, ())
            direction = 1 if value == 1 else -1
            outcome = dropped.get(event_id, "no-direct-sdk" if event_id else "not-dequeued")
            changes = [midi_bytes(packet["output"]) for packet in packets]
            steps = sum(delta - 0x40 for _, _, delta in changes)
            if packets:
                outcome = "sent" if len(packets) == 1 and all(
                    status == (0xB0 | deck) and address in normal_routes[code] and direction * (delta - 64) > 0
                    for status, address, delta in changes) else "check-packets"
            writer.writerow((row["seconds"], deck + 1, "rim" if code == HardwareCC.JOG_EDGE else "platter",
                             "cw" if direction > 0 else "ccw",
                             "" if before is None else f"{before:.3f}", "" if after is None else f"{after:.3f}",
                             source_stage, row["input"], event_id,
                             "/".join(packet["output"] for packet in packets), steps if packets else "",
                             f"{(float(packets[0]['seconds']) - at) * 1000:.3f}" if packets else "", outcome))
    return result.getvalue()


def rim_shift_groups(path: Path, gap_ms: float = 500) -> str:
    """Partition raw rim ticks by deck, SHIFT, direction and time gaps."""
    groups = []
    active = {}
    for at, (status, code, value) in motion_input(path):
        route = DECK_CHANNELS.get(status & 0x0F)
        if route is None or status & 0xF0 != 0xB0 or code != HardwareCC.JOG_EDGE or not value:
            continue
        deck, shifted = route
        delta = value if value < 64 else value - 128
        key = shifted, delta > 0
        previous = active.get(deck)
        if previous is None or previous[1] != key or (at - previous[2][-1][0]) * 1000 > gap_ms:
            previous = deck, key, []
            active[deck] = previous
            groups.append(previous)
        previous[2].append((at, delta))

    result = StringIO()
    writer = csv.writer(result, lineterminator="\n")
    writer.writerow(("deck", "shift", "direction", "first_s", "last_s", "packets", "abs_ticks",
                     "min_abs_tick", "max_abs_tick", "median_gap_ms", "max_gap_ms"))
    for deck, (shifted, clockwise), group in groups:
        ticks = [abs(delta) for _, delta in group]
        gaps = [(right[0] - left[0]) * 1000 for left, right in zip(group, group[1:])]
        writer.writerow((deck + 1, int(shifted), "cw" if clockwise else "ccw",
                         f"{group[0][0]:.6f}", f"{group[-1][0]:.6f}", len(ticks), sum(ticks),
                         min(ticks), max(ticks), f"{median(gaps):.3f}" if gaps else "",
                         f"{max(gaps):.3f}" if gaps else ""))
    return result.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("trace", "sweep", "resolution", "slow", "rim-shift"))
    parser.add_argument("capture", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--turns", type=int, help="counted full turns per recorded surface")
    parser.add_argument("--gap-ms", type=float,
                        help="time gap for slow (default 5) or rim-shift (default 500)")
    args = parser.parse_args(argv)
    try:
        if args.check == "resolution":
            if not args.turns or args.turns < 1:
                raise ValueError("resolution needs a positive number for --turns.")
            result = rotation_resolution(args.capture, args.turns)
        elif args.check in ("slow", "rim-shift"):
            if args.gap_ms is not None and (not math.isfinite(args.gap_ms) or args.gap_ms <= 0):
                raise ValueError("--gap-ms must be positive.")
            if args.check == "slow":
                result = slow_impulses(args.capture, args.gap_ms or 5)
            else:
                result = rim_shift_groups(args.capture, args.gap_ms or 500)
        else:
            result = inspect_log(args.capture) if args.check == "trace" else compare_timing(args.capture)
        if args.output:
            with args.output.open("x", encoding="utf-8") as file:
                file.write(result)
        else:
            print(result.replace("→", "bis").replace("–", "-"), end="")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Jog diagnosis: {describe(error)}\n")


if __name__ == "__main__":
    main()
