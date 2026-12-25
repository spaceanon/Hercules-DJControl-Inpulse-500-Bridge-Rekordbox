"""MIDI input queue that keeps control changes ordered and jog motion fresh."""

from collections import Counter, deque
from dataclasses import dataclass
from queue import Empty, Full
from threading import Condition
from time import perf_counter

from .definitions import DECK_CHANNELS, HardwareCC, HardwareNote, MidiMessage


@dataclass(frozen=True, slots=True)
class InputEvent:
    sequence: int
    arrival: float
    driver_ms: int
    message: MidiMessage
    depth: int
    deck: int | None = None
    generation: int = 0
    driver_arrival: float | None = None
    vinyl_feedback: tuple[int, bool] | None = None
    track_loaded: int | None = None


class InputEvents:
    def __init__(self, *, touch: str | None = None, jog_limit: int = 16, capacity: int = 4096,
                 jog_40_is_motion: bool = False, acknowledged_vinyl: bool = False):
        self.touch = touch
        self.jog_limit = jog_limit
        self.capacity = capacity
        self.jog_40_is_motion = jog_40_is_motion
        self.acknowledged_vinyl = acknowledged_vinyl
        self.condition = Condition()
        self.pending: deque[InputEvent] = deque()
        self.jog_counts = [0, 0]
        self.generation = [0, 0]
        self.motion = [None, None]
        self.sequence = 0
        self.peak = 0
        self.drops = Counter()
        self.vinyl_feedback: list[bool | None] = [None, None]
        self.track_leds: list[bool | None] = [None, None]
        self.touched = [False, False]   # jog touch per deck, read by the deck number lamps
        self.waker = None

    def set_waker(self, waker) -> None:
        with self.condition:
            self.waker = waker

    def is_current(self, deck: int, generation: int) -> bool:
        with self.condition:
            return self.generation[deck] == generation

    def discard_deck_motion(self, deck: int, reason: str) -> None:
        self.generation[deck] += 1
        if self.jog_counts[deck]:
            self.pending = deque(event for event in self.pending if event.deck != deck)
            self.drops[reason] += self.jog_counts[deck]
            self.jog_counts[deck] = 0

    def discard_oldest_motion(self, deck: int | None, reason: str) -> bool:
        for event in self.pending:
            if event.deck is not None and (deck is None or event.deck == deck):
                self.pending.remove(event)
                self.jog_counts[event.deck] -= 1
                self.drops[reason] += 1
                return True
        return False

    def put(self, arrival: float, driver_ms: int, message: MidiMessage,
            *, driver_arrival: float | None = None) -> None:
        status, code, value = message
        kind = status & 0xF0
        route = DECK_CHANNELS.get(status & 0x0F) if self.touch is not None else None
        deck = None
        with self.condition:
            if route is not None:
                channel, shifted = route
                vinyl_press = code == HardwareNote.VINYL and kind == 0x90 and not shifted and value != 0
                vinyl_change = code == HardwareNote.VINYL and (not self.acknowledged_vinyl or vinyl_press)
                if (kind == 0xB0 and code in (HardwareCC.JOG_EDGE, HardwareCC.JOG_TOP)
                        and value != 0 and (value != 0x40 or self.jog_40_is_motion)):
                    deck = channel
                    motion = (shifted, code, value < 0x40)
                    if self.motion[deck] != motion:
                        reason = "direction" if (self.motion[deck] is not None
                                                and self.motion[deck][:2] == motion[:2]) else "jog-mode"
                        self.discard_deck_motion(deck, reason)
                        self.motion[deck] = motion
                    if self.jog_counts[deck] >= self.jog_limit:
                        self.discard_oldest_motion(deck, "jog-limit")
                elif ((kind in (0x80, 0x90) and
                       (code == HardwareNote.SHIFT or vinyl_change
                        or (code == HardwareNote.JOG_TOUCH and self.touch == "note")))
                      or (kind == 0xB0 and code == HardwareCC.JOG_TOUCH
                          and self.touch == "cc" and value in (0, 0x7F))):
                    if code == HardwareNote.JOG_TOUCH and kind in (0x80, 0x90):
                        self.touched[channel] = kind == 0x90 and value != 0
                    elif code == HardwareCC.JOG_TOUCH and kind == 0xB0:
                        self.touched[channel] = value == 0x7F
                    self.discard_deck_motion(channel, "state-change")
                    self.motion[channel] = None
                    if self.acknowledged_vinyl and vinyl_press:
                        self.vinyl_feedback[channel] = None
            if len(self.pending) >= self.capacity and not self.discard_oldest_motion(None, "capacity"):
                if deck is None:
                    raise Full
                self.drops["capacity"] += 1
                return
            self.sequence += 1
            depth = len(self.pending) + 1
            event = InputEvent(self.sequence, arrival, driver_ms, message, depth, deck,
                               self.generation[deck] if deck is not None else 0, driver_arrival)
            self.pending.append(event)
            self.peak = max(self.peak, depth)
            if deck is not None:
                self.jog_counts[deck] += 1
            self.condition.notify()
            if self.waker is not None:
                self.waker()

    def put_vinyl_feedback(self, arrival: float, channel: int, enabled: bool) -> None:
        with self.condition:
            if self.vinyl_feedback[channel] is enabled:
                return
            self.discard_deck_motion(channel, "vinyl-feedback")
            self.motion[channel] = None
            self.append_feedback(arrival, (0x90 | channel, 0x0D, 127 if enabled else 0),
                                 vinyl_feedback=(channel, enabled))
            self.vinyl_feedback[channel] = enabled

    def put_track_indicator(self, arrival: float, channel: int, loaded: bool) -> None:
        with self.condition:
            previous = self.track_leds[channel]
            self.track_leds[channel] = loaded
            if loaded and previous is not True:
                self.discard_deck_motion(channel, "loaded-indicator")
                self.motion[channel] = None
                self.append_feedback(arrival, (0x9B, channel, 127), track_loaded=channel)

    def append_feedback(self, arrival: float, message: MidiMessage, *, vinyl_feedback=None,
                        track_loaded=None) -> None:
        if len(self.pending) >= self.capacity and not self.discard_oldest_motion(None, "capacity"):
            raise Full
        self.sequence += 1
        event = InputEvent(self.sequence, arrival, 0, message, len(self.pending) + 1,
                           vinyl_feedback=vinyl_feedback, track_loaded=track_loaded)
        self.pending.append(event)
        self.peak = max(self.peak, event.depth)
        self.condition.notify()
        if self.waker is not None:
            self.waker()

    def forget_device(self) -> None:
        """The device is gone: what it sent and held is void. Reports of Rekordbox stay in the queue."""
        with self.condition:
            self.pending = deque(event for event in self.pending
                                 if event.vinyl_feedback is not None or event.track_loaded is not None)
            for deck in (0, 1):
                self.generation[deck] += 1
                self.jog_counts[deck] = 0
                self.motion[deck] = None
                self.touched[deck] = False

    def get(self, timeout: float) -> InputEvent:
        with self.condition:
            if not self.condition.wait_for(lambda: bool(self.pending), timeout):
                raise Empty
            event = self.pending.popleft()
            if event.deck is not None:
                self.jog_counts[event.deck] -= 1
            return event

    def rejection(self, event: InputEvent, max_age: float, *, now: float | None = None) -> str | None:
        if event.deck is None:
            return None
        with self.condition:
            if event.generation != self.generation[event.deck]:
                reason = "superseded"
            else:
                now = perf_counter() if now is None else now
                if now - event.arrival > max_age:
                    reason = "late"
                elif event.driver_arrival is not None and now - event.driver_arrival > max_age:
                    reason = "driver-late"
                else:
                    return None
            self.drops[reason] += 1
            return reason
