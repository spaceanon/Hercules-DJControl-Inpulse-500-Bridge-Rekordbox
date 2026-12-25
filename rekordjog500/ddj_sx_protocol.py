"""Convert decoded motion into DDJ-SX relative packets. Only winding (SHIFT on the platter top) is accelerated."""

from collections import Counter, deque
from dataclasses import dataclass

from .definitions import SIGNED_JOG_CENTER, HardwareCC, MidiMessage, TargetCC
from .jog_motion import Rotation, TimedMotion


SEARCH_PERCENT_MIN, SEARCH_PERCENT_MAX, SEARCH_PERCENT_DEFAULT = 25, 200, 100
BEND_PERCENT_MIN, BEND_PERCENT_MAX, BEND_PERCENT_DEFAULT = 25, 200, 100

# Winding (JogSearch, CC 1F). Measured with wind_experiment.py on 23.12.2026 (Rekordbox 7.2.14, paused and playing, both
# directions): Rekordbox jumps at once with the first message (0.667 s), then every 0.2 s. There are exactly five widths,
# chosen by the rate of the steps just before the jump (the last 0.04 to 0.1 s, five logs), here as steps per 0.2 s:
#   50, 110: 0.667 s    160, 220: 1.333 s    330, 440: 2.667 s    520-720: 12 s    830-4000: 24 s (nothing above)
# Between them there is nothing, so the bridge mixes neighbouring widths: it sends one steady rate per 0.2 s and carries
# the difference to the wanted average over to the next ones.
WIND_LEVELS = ((2 / 3, 60), (4 / 3, 165), (8 / 3, 330), (12., 610), (24., 1100))   # (seconds jumped, steps per 0.2 s)
WIND_PERIOD_S = .2005        # between two jumps (fitted to 15 long turns)
WIND_GUARD_S = .02           # the rate of the next jump begins this long after the last one
WIND_WINDOW_S = .04          # the turning speed is taken from the ticks of this time
WIND_CALM_TURNS = .25        # turns per second up to which the steps are sent as they are (smallest jumps)
WIND_FULL_TURNS = 1.4        # turns per second from which every jump is the largest
# Slow turning leaves pauses between the wheel steps. Without a message in the last 30 ms before its jump Rekordbox leaves
# the jump out or jumps the WRONG way (three device logs of 23.12.2026, 931 jump times: 14 of 15 wrong ones). So while the
# wheel still counts as turning, a single step in the same direction bridges the pause.
WIND_KEEP_GAP_S = .02        # longest pause between two messages
WIND_KEEP_S = .06            # the wheel counts as turning this long after its last step


def wind_seconds(turns_per_second: float, percent: int) -> float:
    """The wanted average jump (seconds every 0.2 s). The slider scales the speed that the curve sees."""
    small, large = WIND_LEVELS[0][0], WIND_LEVELS[-1][0]
    share = (turns_per_second * percent / 100 - WIND_CALM_TURNS) / (WIND_FULL_TURNS - WIND_CALM_TURNS)
    return small * (large / small) ** max(0., min(1., share))        # every bit faster is the same factor more


class WindCurve:
    """Turning speed of the platter top while winding -> number of steps, for one deck."""

    def __init__(self, source_ticks: int, target_ticks: int):
        self.source_ticks, self.target_ticks = source_ticks, target_ticks
        self.angle = Rotation(source_ticks * 100, target_ticks)       # slow turning: the steps as they are
        self.fraction = 0.                    # of a step, fast turning
        self.recent = deque()                 # (arrival, ticks) of the last WIND_WINDOW_S
        self.jump_at: float | None = None     # Rekordbox's last jump, as far as the bridge can tell
        self.last: float | None = None        # last tick
        self.carry = 0.                       # seconds the jumps so far fell short of the wanted average
        self.wanted = self.chosen = WIND_LEVELS[0][0]
        self.calm = True                      # slow turning: the smallest jumps

    def reset(self) -> None:
        """Another direction, touch or SHIFT: the speed is measured anew. Rekordbox's 0.2 s keep running."""
        self.recent.clear()
        self.carry = self.fraction = 0.

    def follow_jumps(self, now: float) -> None:
        if self.jump_at is None or now - self.last > WIND_PERIOD_S:
            self.jump_at = now                # after a rest the first message makes Rekordbox jump at once
            self.carry, self.wanted, self.chosen = 0., WIND_LEVELS[0][0], WIND_LEVELS[0][0]
            return
        while now >= self.jump_at + WIND_PERIOD_S + WIND_GUARD_S:
            self.jump_at += WIND_PERIOD_S
            limit = WIND_LEVELS[-1][0] / 2
            self.carry = max(-limit, min(limit, self.carry + self.wanted - self.chosen))

    def advance(self, delta: int, arrival: float, percent: int) -> int:
        if self.recent and (self.recent[-1][1] > 0) != (delta > 0):
            self.reset()                      # turned back: the new direction starts slowly
        passed = 0. if self.last is None else min(WIND_WINDOW_S, max(0., arrival - self.last))
        self.follow_jumps(arrival)
        self.last = arrival
        self.recent.append((arrival, delta))
        while arrival - self.recent[0][0] > WIND_WINDOW_S:
            self.recent.popleft()
        # Always over the whole window: the first ticks count as slow, a trembling hand never looks fast.
        turns = abs(sum(ticks for _, ticks in self.recent)) / self.source_ticks / WIND_WINDOW_S
        self.wanted = wind_seconds(turns, percent)
        self.calm = turns * percent <= WIND_CALM_TURNS * 100
        if self.calm:
            self.chosen, self.carry = WIND_LEVELS[0][0], 0.
            return self.angle.advance(delta * percent)
        upper = next(index for index, (seconds, _) in enumerate(WIND_LEVELS) if index and self.wanted <= seconds)
        low, high = WIND_LEVELS[upper - 1], WIND_LEVELS[upper]
        self.chosen, steps = high if self.wanted + self.carry >= (low[0] + high[0]) / 2 else low
        self.fraction += steps * passed / .2
        whole = int(self.fraction)
        self.fraction -= whole
        return whole if delta > 0 else -whole


@dataclass(frozen=True)
class SXGeometry:
    rim_ticks: int = 720
    surface_ticks: int = 720
    target_ticks: int = 2048
    cadence_ms: float = 3
    fast_rim_degrees: int | None = None
    platter_search_degrees: int | None = None


class DDJSXMotion:
    def __init__(self, geometry: SXGeometry, max_age: float):
        self.geometry = geometry
        self.angles = [{HardwareCC.JOG_EDGE: Rotation(geometry.rim_ticks, geometry.target_ticks),
                        HardwareCC.JOG_TOP: Rotation(geometry.surface_ticks, geometry.target_ticks)}
                       for _ in range(2)]
        self.streams = [TimedMotion(geometry.cadence_ms / 1000, max_age) for _ in range(2)]
        detents = ((HardwareCC.JOG_EDGE, geometry.rim_ticks, geometry.fast_rim_degrees),
                   (HardwareCC.JOG_TOP, geometry.surface_ticks, geometry.platter_search_degrees))
        self.search = [{axis: Rotation(ticks * degrees, 360)
                        for axis, ticks, degrees in detents if degrees is not None} for _ in range(2)]
        self.search_axis: list[int | None] = [None, None]
        # SHIFT winding on the platter top only: its own accelerated rotation.
        self.search_percent = SEARCH_PERCENT_DEFAULT
        self.winding = [WindCurve(geometry.surface_ticks, geometry.target_ticks) for _ in range(2)]
        # Pushing on the rim (pitch bend, CC 21 only): its own rotation, used only away from 100 %.
        self.bend_percent = BEND_PERCENT_DEFAULT
        self.rim_scaled = [Rotation(geometry.rim_ticks * 100, geometry.target_ticks) for _ in range(2)]
        self.keeping: list[tuple[int, int, float] | None] = [None, None]     # slow winding: (address, +1/-1, last wheel step)
        self.active_at: float | None = None        # last jog input (processing clock), for the settings

    @property
    def deadline(self) -> float | None:
        times = [stream.deadline for stream in self.streams] + [self.keep_deadline(channel) for channel in range(2)]
        return min((time for time in times if time is not None), default=None)

    def keep_deadline(self, channel: int) -> float | None:
        """When the pause in slow winding has to be bridged, None when there is nothing to bridge."""
        keeping, stream = self.keeping[channel], self.streams[channel]
        if keeping is None or stream.pending or stream.last_sent is None:
            return None
        due = stream.last_sent + WIND_KEEP_GAP_S
        return due if due <= keeping[2] + WIND_KEEP_S else None

    def set_search_percent(self, percent: int) -> None:
        percent = max(SEARCH_PERCENT_MIN, min(SEARCH_PERCENT_MAX, int(percent)))
        self.search_percent = percent

    def set_bend_percent(self, percent: int) -> None:
        percent = max(BEND_PERCENT_MIN, min(BEND_PERCENT_MAX, int(percent)))
        self.bend_percent = percent
        self.rim_scaled = [Rotation(self.geometry.rim_ticks * 100, self.geometry.target_ticks * percent)
                           for _ in range(2)]

    def reset(self, channel: int, reason: str) -> None:
        self.streams[channel].reset(reason)
        self.winding[channel].reset()
        self.keeping[channel] = None
        self.select_search_axis(channel, None)

    def select_search_axis(self, channel: int, axis: int | None) -> None:
        previous = self.search_axis[channel]
        if previous is not None and previous != axis:
            self.search[channel][previous].remainder = 0
        self.search_axis[channel] = axis

    def feed(self, channel: int, source: int, target: TargetCC, delta: int, arrival: float,
             now: float, *, fast=False, winding=False, rim_bend=False) -> list[MidiMessage]:
        self.active_at = now
        self.keeping[channel] = None
        self.select_search_axis(channel, source if fast else None)
        if fast:
            angle = self.search[channel][source]
        elif winding:
            # SHIFT on the platter top, accelerated (WindCurve). The normal rotation is advanced too (its steps are
            # dropped), so the bend and scratch that follow come out exactly as they always did.
            self.angles[channel][source].advance(delta)
            steps = self.winding[channel].advance(delta, arrival, self.search_percent)
            if self.winding[channel].calm:
                self.keeping[channel] = target, 1 if delta > 0 else -1, arrival
            return self.encode(channel, self.streams[channel].offer((source, target, delta > 0), steps, arrival, now))
        elif rim_bend and self.bend_percent != BEND_PERCENT_DEFAULT:
            # Pushing on the rim, strength from the settings; the normal rotation runs along (steps dropped) so
            # that everything after it (scratch, SHIFT winding, 100 % again) comes out as it always did.
            self.angles[channel][source].advance(delta)
            angle = self.rim_scaled[channel]
        else:
            angle = self.angles[channel][source]
        steps = angle.advance(delta)
        return self.encode(channel, self.streams[channel].offer((source, target, delta > 0), steps, arrival, now))

    def flush(self, now: float) -> list[MidiMessage]:
        packets = []
        for channel, stream in enumerate(self.streams):
            taken, due = stream.take(now), self.keep_deadline(channel)
            if taken is None and due is not None and due <= now:
                address, step, _ = self.keeping[channel]
                taken, stream.last_sent = (address, step), now
            packets += self.encode(channel, taken)
        return packets

    @staticmethod
    def encode(channel: int, relative: tuple[int, int] | None) -> list[MidiMessage]:
        if relative is None:
            return []
        address, steps = relative
        return [(0xB0 | channel, address, SIGNED_JOG_CENTER + steps)]

    def discarded(self) -> Counter:
        return self.streams[0].discarded + self.streams[1].discarded
