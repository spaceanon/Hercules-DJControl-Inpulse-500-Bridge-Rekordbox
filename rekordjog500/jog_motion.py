"""Integer angle conversion and a bounded, timed stream of relative steps."""

from collections import Counter


class Rotation:
    def __init__(self, source_ticks: int, target_ticks: int):
        self.source_ticks = source_ticks
        self.target_ticks = target_ticks
        self.remainder = 0

    def advance(self, ticks: int) -> int:
        angle = self.remainder + ticks * self.target_ticks
        quotient = abs(angle) // self.source_ticks
        step = quotient if angle >= 0 else -quotient
        self.remainder = angle - step * self.source_ticks
        return step


class TimedMotion:
    """Keep only fresh steps on the active motion route."""

    def __init__(self, cadence: float, max_age: float):
        self.cadence = cadence
        self.max_age = max_age
        self.route: tuple[int, int, bool] | None = None
        self.last_sent: float | None = None
        self.pending = 0
        self.oldest: float | None = None
        self.discarded = Counter()

    @property
    def deadline(self) -> float | None:
        if self.pending and self.last_sent is not None:
            return self.last_sent + self.cadence
        return None

    def reset(self, reason: str) -> None:
        self.discard(reason)
        self.route = None
        self.last_sent = None

    def discard(self, reason: str) -> None:
        if self.pending:
            self.discarded[reason] += abs(self.pending)
        self.pending = 0
        self.oldest = None

    def expire(self, now: float) -> None:
        if self.oldest is not None and now - self.oldest > self.max_age:
            self.discard("expired")

    def offer(self, route: tuple[int, int, bool], steps: int, arrival: float, now: float):
        self.expire(now)
        if self.route != route:
            self.reset("transition")
            self.route = route
        if not steps:
            return None
        if now - arrival > self.max_age:
            self.discarded["expired"] += abs(steps)
            return None
        if not self.pending:
            self.oldest = arrival
        self.pending += steps
        return self.take(now)

    def take(self, now: float) -> tuple[int, int] | None:
        self.expire(now)
        if not self.pending or (self.deadline is not None and now + 1e-9 < self.deadline):
            return None
        step = max(-63, min(63, self.pending))
        self.pending -= step
        if not self.pending:
            self.oldest = None
        self.last_sent = now
        return self.route[1], step
