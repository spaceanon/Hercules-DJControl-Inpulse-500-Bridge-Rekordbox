"""Reproduce the DDJ-SX tuning sweep without opening MIDI devices."""

import argparse
import csv
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from .definitions import MidiMessage
from .input_events import InputEvents
from .translate import JOG_MODES, Translator

Stream = list[tuple[float, MidiMessage]]
SERVICE_SECONDS = 0.00015


@dataclass(frozen=True)
class Profile:
    bend: float = 6
    scratch: float = 3
    search: float = 24
    accel: float = 0
    age_ms: int = 20
    queue: int = 16
    sampling: str = "direct"
    every: int = 1
    sampling_modes: tuple[str, ...] = JOG_MODES
    cadence_ms: float = 3
    search_accel: float | None = None
    search_cadence_ms: float | None = None

    def translator(self) -> Translator:
        return Translator(ddj_sx_jog=True, ddj_sx_bend="native", jog_gain=self.bend,
                          scratch_gain=self.scratch, search_gain=self.search, jog_accel=self.accel,
                          jog_sampling=self.sampling, jog_every=self.every,
                          jog_sampling_modes=self.sampling_modes, jog_max_age=self.age_ms / 1000,
                          jog_cadence_ms=self.cadence_ms, search_accel=self.search_accel,
                          search_cadence_ms=self.search_cadence_ms)


@dataclass
class Result:
    ages_ms: list[float]
    drops: int
    peak: int
    output: list[tuple[float, MidiMessage]]


def load_capture(path: Path) -> Stream:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return [(float(row["seconds"]), tuple(int(row[k], 16)
                  for k in ("status", "data1", "data2"))) for row in csv.DictReader(stream)]


def playback(profile: Profile, stream: Stream, stalls=()) -> Result:
    events = InputEvents(touch="note", jog_limit=profile.queue)
    translator = profile.translator()
    latency, output = [], []
    now = 0.0
    index = 0
    while index < len(stream) or events.pending:
        if not events.pending:
            now = max(now, stream[index][0])
        for start, end in stalls:
            if start <= now < end:
                now = end
        while index < len(stream) and stream[index][0] <= now + 1e-10:
            ts, message = stream[index]
            events.put(ts, 0, message)
            index += 1
        event = events.get(0)
        if events.rejection(event, profile.age_ms / 1000, now=now):
            translator.reset_jog(event.deck)
        else:
            for message in translator.feed(event.message, event.arrival, processed_at=now):
                output.append((now, message))
                if event.deck is not None and message[0] >> 4 == 0xB:
                    latency.append(max(0.0, now - event.arrival) * 1000)
        now += SERVICE_SECONDS
    return Result(latency, sum(events.drops.values()), events.peak, output)


def regular_motion(period: float = .002) -> Stream:
    stream = []
    for i in range(160):
        stream.append((i * period, (0xB1, 0x09, 1 if i < 80 else 0x7F)))
        stream.append((i * period + period * .35, (0xB2, 0x09, 1)))
    stream.extend([(0.40, (0x91, 8, 127)), (0.405, (0xB1, 0x0A, 1)),
                   (0.41, (0x91, 8, 0)), (0.42, (0x91, 3, 127)),
                   (0.421, (0x91, 3, 0)), (0.43, (0xB1, 0x0A, 1))])
    return stream


SHORT_STALL = ((0.054, 0.059), (0.244, 0.250))
LONG_STALL = ((0.020, 0.060), (0.150, 0.170), (0.300, 0.350))
FAST_STALL = ((0.093, 0.100), (0.141, 0.1475))


def percentile(data: list[float], ratio: float) -> float:
    return sorted(data)[int(ratio * (len(data) - 1))] if data else 0


def nominal_step(profile: Profile, mode: str, interval: float) -> float:
    translator = profile.translator()
    addresses = {"bend": (0xB1, 9), "scratch": (0xB1, 10), "search": (0xB4, 9)}
    status, code = addresses[mode]
    if mode == "scratch":
        translator.feed((0x91, 8, 127), 0)
    return sum(value - 64 for i in range(64)
               for _, _, value in translator.feed((status, code, 1), i * interval)) / 64


# Targets are MIDI steps around 64. Scratch uses the documented mapping
# estimate 2048 / 720. Bend keeps the existing fast level. Search retains
# 24 at low speed and tests stronger response at fast speed.
TARGETS = (
    ("bend", .020, 4), ("bend", .003, 6),
    ("scratch", .020, 2048 / 720), ("scratch", .003, 2048 / 720),
    ("search", .020, 24), ("search", .003, 36),
)


def gain_error(profile: Profile) -> float:
    return sum(((nominal_step(profile, mode, period) - target) / target) ** 2
               for mode, period, target in TARGETS)


def sweep(capture: Stream) -> tuple[Profile, int, int]:
    synthetic = regular_motion()
    fast = regular_motion(.00125)
    gain_grid = [Profile(bend, scratch, search, accel)
                 for bend, scratch, search, accel in
                 product((3, 4, 5, 6), (2.75, 2.85, 3.0, 3.25),
                         (20, 24, 28, 32, 36), (0.0, 0.25, 0.5, 0.75))]
    best_gain = min(gain_grid, key=gain_error)
    queue_grid = [Profile(best_gain.bend, best_gain.scratch, best_gain.search, best_gain.accel, age, size)
                  for age, size in product((8, 10, 12, 16, 20, 30), (4, 6, 8, 12, 16))]

    def queue_score(profile):
        normal = playback(profile, capture)
        short = playback(profile, synthetic, SHORT_STALL)
        fast_result = playback(profile, fast, FAST_STALL)
        # Preserve regular input and short stalls before reducing age and queue.
        return normal.drops, short.drops, fast_result.drops, profile.age_ms, profile.queue

    return min(queue_grid, key=queue_score), len(gain_grid), len(queue_grid)


def report(capture: Stream, capture_name: str) -> str:
    baseline = Profile()
    selected, gains, queues = sweep(capture)
    rows = [
        "# Reproducible jog calibration",
        "",
        f"The recording {capture_name} holds {len(capture)} events. "
        "Synthetic two-deck sequences add stop, reversal, touch and vinyl.",
        f"Tested: {gains} gain/acceleration combinations and {queues} queue profiles.",
        "The output describes MIDI steps. The simulation models neither Rekordbox audio "
        "nor the Serato track position.",
        "",
        "| Profile | Bend | Scratch | SHIFT | Acceleration | Jog age | Queue/deck | Gain error |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, p in (("Before", baseline), ("Candidate", selected)):
        rows.append(f"| {name} | {p.bend:g} | {p.scratch:g} | {p.search:g} | {p.accel:g} "
                    f"| {p.age_ms} ms | {p.queue} | {gain_error(p):.5f} |")
    rows.extend(["", "## Gain curve", "",
                 "| Mode | Tick gap | Model target | Before | Candidate |",
                 "|---|---:|---:|---:|---:|"])
    for mode, period, target in TARGETS:
        rows.append(f"| {mode} | {period*1000:.0f} ms | {target:.2f} "
                    f"| {nominal_step(baseline, mode, period):.2f} "
                    f"| {nominal_step(selected, mode, period):.2f} |")
    rows.extend(["", "The scratch scaling follows 2,048 / 720. Bend and SHIFT use deliberately chosen "
                 "calibration targets for finer slow and faster short movements.",
                 "", "## Queue", "",
                 "Simulated processing of 0.15 ms per event. The test load holds short "
                 "stalls of 5–6 ms and longer ones of 20–50 ms.", "",
                 "| Input | Profile | Jog drops | Queue peak | p95 age at send | max. age at send |",
                 "|---|---|---:|---:|---:|---:|"])
    synthetic = regular_motion()
    for label, stream, stalls in (("Hardware recording", capture, ()),
                                   ("Short stalls", synthetic, SHORT_STALL),
                                   ("Fast second run", regular_motion(.00125), FAST_STALL),
                                   ("Long stalls", synthetic, LONG_STALL)):
        for name, p in (("Before", baseline), ("Candidate", selected)):
            result = playback(p, stream, stalls)
            rows.append(f"| {label} | {name} | {result.drops} | {result.peak} "
                        f"| {percentile(result.ages_ms, .95):.2f} ms | {max(result.ages_ms, default=0):.2f} ms |")
    rows.extend(["", "In a long backlog the shorter queue trades old movements for being more "
                 "current. Touch release, vinyl and SHIFT stay in the queue.", "",
                 "    python -m rekordjog500.jog_benchmark --output docs/archiv/JOG_BENCHMARK.md", ""])
    return "\n".join(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, default=Path("captures/inpulse500-01.csv"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    output = report(load_capture(args.capture), args.capture.as_posix())
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
