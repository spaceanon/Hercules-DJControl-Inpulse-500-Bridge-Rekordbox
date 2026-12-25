"""How long a scratch takes through the bridge, read from a timing log of the bridge (no ports, nothing is sent).

    py -3 -B -m rekordjog500.jog_latency                      the newest log in captures/
    py -3 -B -m rekordjog500.jog_latency captures/x.csv ...   any logs, one line each

Counted is every step of the platter top without SHIFT that is followed by a scratch message (CC 22) on its deck:
  driver   the wheel step waits in Windows until the bridge has it (against the quickest step of the same 20 s)
  wait     in the queue of the bridge
  send     from the bridge having it until the next scratch message is out (0 to 3 ms are the fixed 3 ms rhythm)
"""

import csv
import sys
from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path

SCRATCH_CC, LATE_MS, LOST_S = 0x22, 5., .1
# Measured 23.12.2026, Phase 35 and 43 alike: median 1.2-1.5 ms, 99 % 3.1-3.6 ms. Above these limits something is wrong.
LIMIT_MEDIAN_MS, LIMIT_99_MS = 2.5, 5.


def share(values, part):
    values = sorted(values)
    return values[min(len(values) - 1, int(part * len(values)))]


@dataclass
class Latency:
    driver: list
    wait: list
    send: list
    peak: int = 0             # longest input queue

    @property
    def slow(self):
        """True when the scratch path has become slower than it was measured."""
        return bool(self.send) and (share(self.send, .5) > LIMIT_MEDIAN_MS or share(self.send, .99) > LIMIT_99_MS)

    def text(self):
        if not self.send:
            return "no scratching in this log"
        parts = [f"{name} {share(values, .5):.2f} / {share(values, .99):.2f} / {max(values):.1f}"
                 for name, values in (("driver", self.driver), ("wait", self.wait), ("send", self.send)) if values]
        late = sum(value > LATE_MS for value in self.send)
        return (f"{len(self.send)} steps | median / 99 % / max in ms: {' | '.join(parts)} | over {LATE_MS:g} ms: {late} | "
                f"longest queue {self.peak} | {'SLOWER THAN MEASURED BEFORE' if self.slow else 'normal'}")


def pair(steps, sends):
    """Milliseconds from each step (time, deck) to the next scratch message (sends: per deck, sorted times)."""
    found = []
    for at, deck in steps:
        index = bisect_left(sends[deck], at)
        if index < len(sends[deck]) and sends[deck][index] - at < LOST_S:
            found.append((sends[deck][index] - at) * 1000)
    return found


def analyse(rows):
    steps, sends, taken, quickest, peak = [], ([], []), {}, {}, 0
    for row in rows:
        try:
            at, stage, number, driver_ms, depth, message, output = float(row[0]), *row[1:7]
        except (ValueError, IndexError):
            continue
        if stage == "input" and driver_ms:
            lag = at - int(driver_ms) / 1000
            quickest[at // 20] = min(quickest.get(at // 20, lag), lag)
            peak = max(peak, int(depth or 0))
            if message[:5] in ("B1 0A", "B2 0A"):
                steps.append((at, int(message[1]) - 1, number, lag))
        elif stage == "dequeue":
            taken[number] = at
        elif stage == "sdk_end" and output[:1] == "B" and output[3:5] == f"{SCRATCH_CC:02X}" and output[1] in "01":
            sends[int(output[1])].append(at)
    scratch = [step for step in steps if pair([step[:2]], sends)]
    return Latency([(lag - quickest[at // 20]) * 1000 for at, _, _, lag in scratch],
                   [(taken[number] - at) * 1000 for at, _, number, _ in scratch if number in taken],
                   pair([step[:2] for step in scratch], sends), peak)


def analyse_file(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return analyse(csv.reader(stream))


def main(argv=None):
    paths = [Path(name) for name in (sys.argv[1:] if argv is None else argv)]
    if not paths:
        paths = sorted((Path(__file__).resolve().parent.parent / "captures").glob("rekordjog-*.csv"))[-1:]
    slow = False
    for path in paths:
        result = analyse_file(path)
        slow |= result.slow
        print(f"{path.name}: {result.text()}")
    return int(slow)


if __name__ == "__main__":
    raise SystemExit(main())
