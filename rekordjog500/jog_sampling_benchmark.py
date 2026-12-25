"""Compare direct, fixed-step and aggregated Jog MIDI output offline."""

import argparse
from collections import Counter, deque
from dataclasses import replace
from pathlib import Path

from .definitions import SIGNED_JOG_CENTER, TargetCC
from .jog_benchmark import Profile, Stream, load_capture, playback
from .translate import JOG_MODES

STANDARD = Profile(4, 2.85, 24, .5, 8, 6)
MODES = {
    TargetCC.WHEEL_BEND: "bend",
    TargetCC.JOG_BEND: "bend",
    TargetCC.JOG_SCRATCH: "scratch",
    TargetCC.WHEEL_SEARCH: "search",
    TargetCC.JOG_SEARCH: "search",
}


def packets(output: Stream) -> Stream:
    return [(at, packet) for at, packet in output if packet[0] >> 4 == 0xB and packet[1] in MODES]


def steps_by_mode(motion: Stream) -> Counter:
    sums = Counter()
    for _, (_, code, value) in motion:
        sums[MODES[code]] += abs(value - SIGNED_JOG_CENTER)
    return sums


def peak_rate(motion: Stream) -> int:
    window = deque()
    peak = 0
    for at, _ in motion:
        while window and at - window[0] >= .1:
            window.popleft()
        window.append(at)
        peak = max(peak, len(window))
    return peak * 10


def trial(mode: str, interval: float) -> tuple[Stream, float, float]:
    pairs = {"bend": (0xB1, 0x09), "scratch": (0xB1, 0x0A), "search": (0xB4, 0x09)}
    status, address = pairs[mode]
    stream = []
    if mode == "scratch":
        stream.extend(((0, (0x91, 8, 127)), (0, (0x92, 8, 127))))
    start = .020
    count = 17
    for i in range(count * 2):
        time = start + i * interval
        value = 1 if i < count else 127
        stream.extend(((time, (status, address, value)),
                       (time + .0004, (status + 1, address, value))))
    turn, stop = start + count * interval, start + (count * 2 - 1) * interval
    if mode == "scratch":
        stream.extend(((stop + .050, (0x91, 8, 0)), (stop + .050, (0x92, 8, 0))))
    return stream, turn, stop


def timing(profile: Profile, mode: str, interval: float,
           stall: float = 0) -> tuple[int, float | None, float, float]:
    stream, turn, stop = trial(mode, interval)
    stalls = ((stop - interval / 2, stop - interval / 2 + stall),) if stall else ()
    motion = [(at, value) for at, (status, _, value) in packets(playback(profile, stream, stalls).output)
              if status == 0xB0]
    wrong = sum(at >= turn and value > 64 for at, value in motion)
    reverse = next((at - turn for at, value in motion if at >= turn and value < 64), None)
    forward = [at for at, value in motion if value > 64]
    gap = max((b - a for a, b in zip(forward, forward[1:])), default=0)
    tail = max(0, max((at for at, _ in motion), default=0) - stop)
    return wrong, reverse, gap, tail


def report(capture: Stream) -> str:
    configurations = [("Standard", STANDARD)]
    configurations += [(f"{mode} / {every}", replace(STANDARD, sampling=mode, every=every))
                       for mode in ("legacy", "aggregate") for every in range(1, 5)]
    configurations.append(("aggregate / 2 / Bend",
                           replace(STANDARD, sampling="aggregate", every=2, sampling_modes=("bend",))))
    standard_motion = packets(playback(STANDARD, capture).output)
    totals = steps_by_mode(standard_motion)
    duration = capture[-1][0] - capture[0][0]
    rows = [
        "# Jog pulse comparison",
        "",
        f"The hardware recording holds {len(capture)} events over {duration:.2f} s.",
        "The packets go to the native DDJ-SX addresses. The movement sums count the",
        "absolute signed steps around `40` per mode. The playback software may treat the same",
        "sum of steps differently depending on rate and mode.",
        "",
        "| Profile | Jog packets | Average/s | Peak/s (100 ms) | Bend steps | Scratch steps | SHIFT steps |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    capture_results = {}
    for label, profile in configurations:
        motion = packets(playback(profile, capture).output)
        sums = steps_by_mode(motion)
        capture_results[label] = len(motion), sums
        steps = " | ".join(f"{sums[mode]:,} ({sums[mode]/totals[mode]:.1%})"
                           if totals[mode] else f"{sums[mode]:,}" for mode in JOG_MODES)
        rows.append(f"| {label} | {len(motion)} | {len(motion)/duration:.1f} | {peak_rate(motion)} | {steps} |")

    rows += [
        "",
        "## Two-deck sequences",
        "",
        "Per mode 17 ticks forward, at once 17 backward, then stop. Evaluated: deck 1.",
        "`Max. gap` is the longest gap between forward packets. The simulated",
        "send stall before the last tick lasts 5 or 40 ms.",
        "",
        "| Profile | Max. gap at 2 ms input (bend / scratch / SHIFT) | Max. gap at 20 ms (bend) | Forward after reversal | First reversal | Output after stop (last packet in ms, 0 / 5 / 40 ms stall) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    eligible = []
    for label, profile in configurations:
        fast = [timing(profile, mode, .002) for mode in JOG_MODES]
        slow = timing(profile, "bend", .020)
        gaps = " / ".join(f"{result[2]*1000:.1f}" for result in fast)
        worst_reverse = max(result[1] if result[1] is not None else float("inf") for result in fast)
        tail = [max(timing(profile, mode, .002, stall)[3] for mode in JOG_MODES)
                for stall in (0, .005, .040)]
        tails = " / ".join(f"{value*1000:.1f}" for value in tail)
        wrong = sum(result[0] for result in fast)
        count, steps = capture_results[label]
        if (all(steps[mode] >= .97 * totals[mode] for mode in JOG_MODES)
                and all(result[2] <= .002001 for result in fast[1:])
                and slow[2] <= .020001 and not wrong and worst_reverse <= .000001
                and tail[0] <= .000001 and tail[1] <= .004001 and tail[2] <= .000001):
            eligible.append((count, label))
        rows.append(f"| {label} | {gaps} ms | {slow[2]*1000:.1f} ms | "
                    f"{wrong} | {worst_reverse*1000:.1f} ms | {tails} |")
    candidate = min(eligible)[1] if eligible else "no profile meets the conditions"
    rows += [
        "",
        f"**Candidate for the hardware test: {candidate}.**",
        "Chosen by the fewest packets with at least 97 % of the MIDI step sum per mode.",
        "The default limits for scratch/SHIFT rate, slow bend, reversal and stop in the",
        "synthetic sequences apply as well.",
        "",
        "The choice covers the bridge and the current input material. The real track",
        "movement, response and feel have to be measured in Rekordbox.",
        "",
        "Reproduce with `python -m rekordjog500.jog_sampling_benchmark`.",
        "",
    ]
    return "\n".join(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, default=Path("captures/inpulse500-01.csv"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    capture = load_capture(args.capture)
    if not capture or capture[-1][0] <= capture[0][0]:
        parser.error("The recording needs at least two different time stamps.")
    result = report(capture)
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
