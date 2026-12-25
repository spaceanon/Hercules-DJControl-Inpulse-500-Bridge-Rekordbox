"""Winding experiment (Phase 43): which jumps does Rekordbox make for which signal? Diagnostic only.

Stands in for the bridge for a few minutes: it opens the two virtual ports itself, sends the same steps three ways and
reads how deck 1 really moved (Rekordbox's playback position, supported builds only).

    1F     CC 1F to "PIONEER DDJ-SX"   (what the bridge sends today)
    29     CC 29 to "PIONEER DDJ-SX"   (the DDJ-FLX4 address; not in the DDJ-SX factory profile)
    own    BC29 to the own port        (function JogSearch; needs intern/experiment_jogsearch.midi.csv imported)

Every sum of SUMS is the number of steps per 0.2 s (Rekordbox decides about every 0.2 s how far it jumps). Each burst
is sent forwards and back, one message every 3 ms like the bridge does, for all three signals in turn.

Order: close the RekordJog window/bridge and Rekordbox, start this, open Rekordbox, import the experiment mapping, load
a track on deck 1. Then write "paused" or "playing" into the go file: the program checks that the deck is in that state,
measures, writes the result and waits for the next word. "end" finishes.
"""

import argparse
import csv
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from .definitions import DDJ_SX_PORT, HERCULES_PORT

# (name, port, status, control)
VARIANTS = (("1F", "sx", 0xB0, 0x1F), ("29", "sx", 0xB0, 0x29), ("own", "own", 0xBC, 0x29))
SUMS = (50, 110, 160, 220, 330, 440, 520, 600, 720, 830, 1200, 2000, 4000)
WINDOW_S, CADENCE_S = .2, .003
BURST_S, SAMPLE_S, SETTLE_S, AFTER_S = .9, .02, .3, .6
TOUCH_SHIFT = 0x67
SAFE = (.38, .62)              # a burst starts in this part of the track, so that large jumps do not hit an end
CENTER_SUM, CENTER_TRIES = 300, 60


class Meter:
    def __init__(self, ports, state, *, sleep=time.sleep, clock=time.perf_counter):
        self.ports, self.state, self.sleep, self.clock = ports, state, sleep, clock

    def position(self):
        state = self.state()
        return None if state is None else state.position_s

    def playing(self, seconds=.4):
        """True / False, or None without a position (no track, unsupported Rekordbox)."""
        before, at = self.position(), self.clock()
        self.sleep(seconds)
        after, passed = self.position(), self.clock() - at
        if before is None or after is None:
            return None
        return abs(after - before) > passed / 2

    def burst(self, variant, total, direction, seconds=BURST_S, after=AFTER_S):
        """Send `total` steps per 0.2 s for `seconds`: (samples, steps sent, time of the last message)."""
        _name, port, status, control = variant
        samples, sent, last = [(0., self.position())], 0, 0.
        self.ports["sx"]((0x90, TOUCH_SHIFT, 0x7F))        # as the bridge does; the same for all three signals
        start, next_sample, tick = self.clock(), SAMPLE_S, 0
        while (now := self.clock() - start) < seconds:
            # Steps that are due by now: the sum stays right even when Windows wakes the program late.
            step = min(63, int(min(now + CADENCE_S, seconds) * total / WINDOW_S) - sent)
            if step > 0:
                self.ports[port]((status, control, 64 + direction * step))
                sent, last = sent + step, now
            if now >= next_sample:
                samples.append((now, self.position()))
                next_sample = now + SAMPLE_S
            tick += 1
            self.sleep(max(0., tick * CADENCE_S - (self.clock() - start)))
        self.ports["sx"]((0x90, TOUCH_SHIFT, 0))
        while (now := self.clock() - start) < seconds + after:
            samples.append((now, self.position()))
            self.sleep(SAMPLE_S)
        samples.append((self.clock() - start, self.position()))
        return samples, sent, last

    def center(self, length):
        """Back towards the middle of the track with the signal that is known to work (CC 1F)."""
        for _ in range(CENTER_TRIES):
            position = self.position()
            if position is None:
                return False
            share = position / length
            if SAFE[0] <= share <= SAFE[1]:
                return True
            far = abs(share - .5) * length > 40
            self.burst(VARIANTS[0], 600 if far else CENTER_SUM, 1 if share < .5 else -1, .25, .25)
        return False


def jumps(samples, playing):
    """(time, seconds jumped) in (time, position) samples; the time that simply played is taken off."""
    found = []
    for (t0, x0), (t1, x1) in zip(samples, samples[1:]):
        if x0 is None or x1 is None:
            continue
        moved = x1 - x0 - (t1 - t0 if playing else 0)
        if abs(moved) > .3:
            found.append((round(t1, 3), round(moved, 2)))
    return found


def measure(meter, playing, length, *, sums=SUMS, mark=lambda detail: None, report=print):
    """Every sum, every signal, both directions: [{sum, variant, direction, jumps, moved, late}]"""
    results = []
    for total in sums:
        for variant in VARIANTS:
            for direction in (1, -1):
                centered = meter.center(length)
                meter.sleep(SETTLE_S)
                samples, sent, last = meter.burst(variant, total, direction)
                found = jumps(samples, playing)
                known = [x for _, x in samples if x is not None]
                row = dict(sum=total, variant=variant[0], direction=direction, state="playing" if playing else "paused",
                           sent_per_window=round(sent / BURST_S * WINDOW_S), jumps=[size for _, size in found],
                           times=[at for at, _ in found], late=sum(at > last + .25 for at, _ in found),
                           start=round(known[0], 2) if known else None, end=round(known[-1], 2) if known else None,
                           centered=centered, hit_end=bool(known) and (min(known) < .5 or max(known) > length - 1))
                results.append(row)
                mark(row)
                report(f"{row['state']} {total:5d} {variant[0]:>4} {'fwd ' if direction > 0 else 'back'} "
                       f"jumps={row['jumps']} late={row['late']}{' END OF TRACK' if row['hit_end'] else ''}")
    return results


def usual(sizes):
    """The jump width a burst settled on: the most frequent one (rounded), the first jump left out if there are more."""
    sizes = [round(abs(size), 1) for size in (sizes[1:] or sizes)]
    return max(Counter(sizes).items(), key=lambda item: (item[1], item[0]))[0] if sizes else None


def table(results):
    names = [variant[0] for variant in VARIANTS]
    lines = ["Usual jump in seconds (seconds of track moved)", f"{'state':8} {'steps/0.2s':>10} "
             + " ".join(f"{name + ' ' + way:>16}" for name in names for way in ("fwd", "back"))]
    for state in dict.fromkeys(row["state"] for row in results):
        for total in dict.fromkeys(row["sum"] for row in results if row["state"] == state):
            cells = []
            for name in names:
                for direction in (1, -1):
                    row = next((r for r in results if (r["state"], r["sum"], r["variant"], r["direction"])
                                == (state, total, name, direction)), None)
                    size = usual(row["jumps"]) if row else None
                    cells.append("-" if size is None else f"{size:g} ({abs(sum(row['jumps'])):.1f})")
            lines.append(f"{state:8} {total:10d} " + " ".join(f"{cell:>16}" for cell in cells))
    return "\n".join(lines)


def main(argv=None):
    from .beat_source import BeatSource
    from .environment import rekordbox_running
    from .single_instance import BRIDGE_MUTEX, acquire, release
    from .virtualmidi import VirtualMidiDevice

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("go", type=Path, help='the program waits for "paused", "playing" or "end" in this file')
    parser.add_argument("--out", type=Path, default=Path("captures"))
    args = parser.parse_args(argv)
    if rekordbox_running():
        parser.exit(1, "Close Rekordbox first: it has to find the ports of this program when it starts.\n")
    bridge, first = acquire(BRIDGE_MUTEX)
    if not first:
        release(bridge)
        parser.exit(1, "The bridge is running. Stop it first.\n")

    def say(text):
        print(text, flush=True)

    args.go.unlink(missing_ok=True)
    args.out.mkdir(exist_ok=True)
    path = args.out / f"wind-experiment-{datetime.now():%Y%m%d-%H%M%S}.csv"
    results = []
    try:
        with VirtualMidiDevice(DDJ_SX_PORT) as sx, VirtualMidiDevice(HERCULES_PORT) as own, \
                BeatSource(report=say) as source, path.open("x", encoding="utf-8", newline="") as out:
            log = csv.writer(out)
            log.writerow(("seconds", "stage", "detail"))

            def mark(detail, stage="wind_burst"):
                log.writerow((f"{time.perf_counter():.3f}", stage, detail))
                out.flush()

            meter = Meter({"sx": sx.send, "own": own.send}, lambda: source.state(0))
            say("Ports open.")
            while True:
                while not args.go.exists():
                    time.sleep(.3)
                time.sleep(.1)
                word = args.go.read_text(encoding="utf-8-sig").strip()
                args.go.unlink()
                if word == "end":
                    break
                state = source.state(0)
                playing = meter.playing()
                length = None if state is None else state.length_s
                say(f"asked={word} playing={playing} position={None if state is None else round(state.position_s, 1)} "
                    f"length={length}")
                if word not in ("paused", "playing") or playing is None or playing != (word == "playing") or not length:
                    say("NOT MEASURED: no track, no length or the wrong state of deck 1.")
                    continue
                found = measure(meter, playing, length, mark=mark, report=say)
                results += found
                mark(f"length={length} still_playing={meter.playing()}", "state")
                say(table(found))
                say(f"DONE {word}")
            mark("\n" + table(results), "result")
    finally:
        release(bridge)
    say(f"Saved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
