from collections import deque
from dataclasses import dataclass, field

from .ddj_sx_protocol import DDJSXMotion, SXGeometry
from .definitions import (
    DECK_CHANNELS, SHIFT_MULTIPLIER, SIGNED_JOG_CENTER, HardwareCC,
    HardwareNote, MidiMessage, TargetCC, TargetNote,
)

TEMPO_PAIR_SECONDS = 0.004
VINYL_ACK_SECONDS = 0.060
DDJ_SX_BEND = {"22": TargetCC.JOG_SCRATCH, "23": TargetCC.JOG_BEND,
               "21": TargetCC.WHEEL_BEND, "native": None}
JOG_IDLE_SECONDS = 0.04
JOG_BATCH_SECONDS = 0.008
JOG_MODES = ("bend", "scratch", "search")


@dataclass
class Tempo:
    msb: int | None = None
    lsb: int | None = None
    pending: set[int] = field(default_factory=set)
    deadline: float | None = None
    last_sent: int | None = None

    def update(self, cc: int, value: int, now: float) -> None:
        if cc == HardwareCC.TEMPO_MSB:
            self.msb = value
        else:
            self.lsb = value
        if not self.pending:
            self.deadline = now + TEMPO_PAIR_SECONDS
        self.pending.add(cc)

    def flush(self, channel: int, invert: bool) -> list[MidiMessage]:
        self.pending.clear()
        self.deadline = None
        if self.msb is None or self.lsb is None:
            return []
        value = (self.msb << 7) | self.lsb
        if invert:
            value = 0x3FFF - value
        if value == self.last_sent:
            return []
        self.last_sent = value
        return [
            (0xB0 | channel, TargetCC.TEMPO_MSB, value >> 7),
            (0xB0 | channel, TargetCC.TEMPO_LSB, value & 0x7F),
        ]


@dataclass
class Deck:
    vinyl: bool
    sync_vinyl: bool = False
    touched: bool = False
    touch_note: TargetNote | None = None
    vinyl_held: bool = False
    shifted: bool = False
    tempo: Tempo = field(default_factory=Tempo)
    jog_remainder: float = 0.0
    jog_route: tuple[int, bool, bool] | None = None
    jog_at: float | None = None
    jog_count: int = 0
    jog_pending: int = 0
    jog_pending_at: float | None = None
    cadence_sent_at: float | None = None
    cadence_steps: deque[tuple[float, int]] = field(default_factory=lambda: deque(maxlen=32))
    shift_vinyl_off_bend: bool = False
    touch_initialized: bool = False
    touch_wait_release: bool = False
    vinyl_requested: bool | None = None
    vinyl_deadline: float | None = None
    vinyl_disagreed: bool = False
    vinyl_unconfirmed: bool = False
    vinyl_timeouts: int = 0

    @property
    def searching(self) -> bool:
        return self.shifted and (self.vinyl or not self.shift_vinyl_off_bend)

    def clear_jog_group(self) -> None:
        self.jog_count = 0
        self.jog_pending = 0
        self.jog_pending_at = None
        self.cadence_sent_at = None
        self.cadence_steps.clear()

    def sync_touch(self, channel: int, ddj_sx_jog: bool, *, publish_state=True) -> list[MidiMessage]:
        note = None
        if self.touched and not self.touch_wait_release and self.vinyl_requested is None:
            if self.searching and ddj_sx_jog:
                note = TargetNote.JOG_TOUCH_SHIFT
            elif self.vinyl and not self.shifted:
                note = TargetNote.JOG_TOUCH
        if note == self.touch_note:
            return []
        messages = []
        if self.touch_note is not None:
            messages.append((0x90 | channel, self.touch_note, 0))
        if note is not None:
            if note == TargetNote.JOG_TOUCH and self.sync_vinyl and publish_state:
                messages.append((0x90 | channel, TargetNote.VINYL_STATE, 0x7F))
            messages.append((0x90 | channel, note, 0x7F))
        self.touch_note = note
        return messages

    def initialize_touch(self, channel: int, *, track_changed=False) -> list[MidiMessage]:
        if self.touch_initialized and not track_changed:
            return []
        self.touch_initialized = True
        self.touch_note = None
        if track_changed and self.touched:
            self.touch_wait_release = True
        return [(0x90 | channel, TargetNote.JOG_TOUCH, 0),
                (0x90 | channel, TargetNote.JOG_TOUCH_SHIFT, 0)]


class Translator:
    def __init__(self, *, vinyl: bool = True, touch: str = "note",
                 jog_gain: float = 1, invert_jog: bool = False, search: bool = False,
                 tempo: bool = True, invert_tempo: bool = True, ddj_sx_jog: bool = False,
                 ddj_sx_bend: str = "22", ddj_sx_vinyl_sync: bool = False,
                 scratch_gain: float | None = None, search_gain: float | None = None,
                 jog_accel: float = 0, jog_sampling: str = "direct",
                 jog_every: int = 1, jog_sampling_modes: tuple[str, ...] = JOG_MODES,
                 jog_max_age: float = JOG_BATCH_SECONDS, jog_cadence_ms: float = 3,
                 search_accel: float | None = None, shift_vinyl_off_bend: bool = False,
                 shift_bend_gain: float = 8, search_cadence_ms: float | None = None,
                 search_target: str = "native", sx_geometry: SXGeometry | None = None,
                 sx_rim_bend_cc26: bool = False):
        self.decks = [Deck(vinyl, ddj_sx_jog and ddj_sx_vinyl_sync,
                           shift_vinyl_off_bend=shift_vinyl_off_bend) for _ in range(2)]
        self.touch = touch
        self.jog_gain = jog_gain
        self.scratch_gain = jog_gain if scratch_gain is None else scratch_gain
        self.search_gain = jog_gain * SHIFT_MULTIPLIER if search_gain is None else search_gain
        self.jog_sign = -1 if invert_jog else 1
        self.jog_accel = jog_accel
        self.search_accel = jog_accel if search_accel is None else search_accel
        self.shift_bend_gain = shift_bend_gain
        self.jog_cadence_seconds = jog_cadence_ms / 1000
        self.search_cadence_seconds = None if search_cadence_ms is None else search_cadence_ms / 1000
        self.jog_sampling = jog_sampling
        self.jog_every = jog_every
        self.jog_uses_processing_clock = jog_sampling in ("aggregate", "cadence") or search_cadence_ms is not None
        self.jog_sampling_modes = frozenset(jog_sampling_modes)
        self.jog_batch_seconds = min(JOG_BATCH_SECONDS, jog_max_age)
        self.search = search
        self.tempo = tempo
        self.invert_tempo = invert_tempo
        self.ddj_sx_jog = ddj_sx_jog
        self.ddj_sx_bend = DDJ_SX_BEND[ddj_sx_bend]
        self.search_target = search_target
        self.sx_rim_bend_cc26 = sx_rim_bend_cc26
        self.native_motion = DDJSXMotion(sx_geometry, jog_max_age) if sx_geometry else None

    @property
    def deadline(self) -> float | None:
        deadlines = [deadline for d in self.decks for deadline in (d.tempo.deadline, d.vinyl_deadline)
                     if deadline is not None]
        if self.native_motion is not None and self.native_motion.deadline is not None:
            deadlines.append(self.native_motion.deadline)
        return min(deadlines, default=None)

    def flush(self, now: float) -> list[MidiMessage]:
        messages = self.flush_tempo(now) + self.flush_vinyl(now)
        if self.native_motion is not None:
            messages.extend(self.native_motion.flush(now))
        return messages

    def flush_tempo(self, now: float) -> list[MidiMessage]:
        messages = []
        for channel, deck in enumerate(self.decks):
            if deck.tempo.deadline is not None and deck.tempo.deadline <= now:
                messages.extend(deck.tempo.flush(channel, self.invert_tempo))
        return messages

    def flush_vinyl(self, now: float) -> list[MidiMessage]:
        messages = []
        for channel, deck in enumerate(self.decks):
            if (deck.vinyl_requested is not None and deck.vinyl_deadline is not None
                    and deck.vinyl_deadline <= now):
                deck.vinyl_timeouts += 1
                enabled = deck.vinyl if deck.vinyl_disagreed else deck.vinyl_requested
                unconfirmed = not deck.vinyl_disagreed
                messages.extend(self.finish_vinyl(channel, enabled))
                deck.vinyl_unconfirmed = unconfirmed
        return messages

    def release(self) -> list[MidiMessage]:
        messages = []
        for channel, deck in enumerate(self.decks):
            self.reset_jog(channel)
            deck.touched = False
            messages.extend(deck.sync_touch(channel, self.ddj_sx_jog))
        return messages

    def device_lost(self) -> list[MidiMessage]:
        """The controller is gone: let go of the platters and forget the held keys (SHIFT, Vinyl)."""
        for deck in self.decks:
            deck.shifted = False
            deck.vinyl_held = False
            deck.touch_wait_release = False
        return self.release()

    def feed(self, message: MidiMessage, now: float, *, observed_at: float | None = None,
             processed_at: float | None = None) -> list[MidiMessage]:
        return self.flush_tempo(now) + self.flush_vinyl(now) + self.translate(
            message, now, observed_at=observed_at, processed_at=processed_at)

    def reset_jog(self, channel: int) -> None:
        deck = self.decks[channel]
        deck.jog_at = None
        deck.jog_route = None
        deck.jog_remainder = 0
        deck.clear_jog_group()
        if self.native_motion is not None:
            self.native_motion.reset(channel, "state")

    def follow_vinyl(self, channel: int, enabled: bool) -> list[MidiMessage]:
        deck = self.decks[channel]
        if self.native_motion is not None:
            messages = deck.initialize_touch(channel)
            if deck.vinyl_requested is not None and enabled != deck.vinyl_requested:
                deck.vinyl_disagreed = True
                return messages
            if deck.vinyl_unconfirmed and deck.vinyl == enabled and deck.touch_note is not None:
                # The host may have ignored the fallback touch while it was still in the old mode.
                messages.append((0x90 | channel, deck.touch_note, 0))
                deck.touch_note = None
            if deck.vinyl_requested is not None or deck.vinyl != enabled or deck.vinyl_unconfirmed:
                messages.extend(self.finish_vinyl(channel, enabled))
            return messages
        if deck.vinyl == enabled:
            return []
        deck.vinyl = enabled
        self.reset_jog(channel)
        return deck.sync_touch(channel, self.ddj_sx_jog, publish_state=False)

    def finish_vinyl(self, channel: int, enabled: bool) -> list[MidiMessage]:
        deck = self.decks[channel]
        deck.vinyl_requested = None
        deck.vinyl_deadline = None
        deck.vinyl_disagreed = False
        deck.vinyl_unconfirmed = False
        deck.vinyl = enabled
        self.reset_jog(channel)
        return deck.sync_touch(channel, self.ddj_sx_jog, publish_state=False)

    def track_loaded(self, channel: int) -> list[MidiMessage]:
        if self.native_motion is None:
            return []
        self.reset_jog(channel)
        return self.decks[channel].initialize_touch(channel, track_changed=True)

    def translate(self, message: MidiMessage, now: float, *, observed_at: float | None = None,
                  processed_at: float | None = None) -> list[MidiMessage]:
        status, code, value = message
        kind = status & 0xF0
        route = DECK_CHANNELS.get(status & 0x0F)
        if route is None:
            return []
        channel, shifted = route
        deck = self.decks[channel]
        if kind in (0x80, 0x90):
            pressed = kind == 0x90 and value != 0
            if code == HardwareNote.SHIFT:
                deck.shifted = pressed
                self.reset_jog(channel)
                return deck.sync_touch(channel, self.ddj_sx_jog)
            if code == HardwareNote.VINYL:
                return self.vinyl_button(deck, channel, pressed, shifted,
                                         now if processed_at is None else processed_at)
            if code == HardwareNote.JOG_TOUCH and self.touch == "note":
                return self.touch_changed(deck, channel, pressed)
        if kind != 0xB0:
            return []
        if code == HardwareCC.JOG_TOUCH and self.touch == "cc" and value in (0, 0x7F):
            return self.touch_changed(deck, channel, value == 0x7F)
        if (code in (HardwareCC.JOG_EDGE, HardwareCC.JOG_TOP) and value != 0
                and (value != 0x40 or self.native_motion is not None)):
            deck.shifted = shifted
            initial = deck.initialize_touch(channel) if self.native_motion is not None else []
            if deck.vinyl_requested is not None and (
                    code == HardwareCC.JOG_TOP or shifted and deck.shift_vinyl_off_bend):
                return initial
            return initial + deck.sync_touch(channel, self.ddj_sx_jog) + self.jog(
                deck, channel, code, value, now,
                now if observed_at is None else observed_at,
                now if processed_at is None else processed_at)
        if self.tempo and not shifted and code in (HardwareCC.TEMPO_MSB, HardwareCC.TEMPO_LSB):
            deck.tempo.update(code, value, now)
            if len(deck.tempo.pending) == 2:
                return deck.tempo.flush(channel, self.invert_tempo)
        return []

    def touch_changed(self, deck: Deck, channel: int, pressed: bool) -> list[MidiMessage]:
        initial = deck.initialize_touch(channel) if self.native_motion is not None else []
        if deck.touched != pressed:
            self.reset_jog(channel)
        deck.touched = pressed
        if not pressed:
            deck.touch_wait_release = False
        return initial + deck.sync_touch(channel, self.ddj_sx_jog)

    def vinyl_button(self, deck: Deck, channel: int, pressed: bool,
                     shifted: bool, now: float) -> list[MidiMessage]:
        if not pressed:
            deck.vinyl_held = False
            return []
        if shifted or deck.vinyl_held:
            return []
        deck.vinyl_held = True
        button = [(0x90 | channel, TargetNote.VINYL, 0x7F),
                  (0x90 | channel, TargetNote.VINYL, 0)]
        if self.native_motion is not None:
            if deck.vinyl_requested is not None:
                return []
            initial = deck.initialize_touch(channel)
            deck.vinyl_unconfirmed = False
            deck.vinyl_requested = not deck.vinyl
            deck.vinyl_deadline = now + VINYL_ACK_SECONDS
            self.reset_jog(channel)
            return initial + deck.sync_touch(channel, self.ddj_sx_jog) + button
        deck.vinyl = not deck.vinyl
        self.reset_jog(channel)
        touch = deck.sync_touch(channel, self.ddj_sx_jog)
        if deck.sync_vinyl:
            if deck.vinyl and not touch:
                return button + [(0x90 | channel, TargetNote.VINYL_STATE, 0x7F)]
            if not deck.vinyl:
                return touch + button + [(0x90 | channel, TargetNote.VINYL_STATE, 0)]
        return button + touch if deck.vinyl else touch + button

    def jog_target(self, deck: Deck, code: int) -> TargetCC:
        edge = code == HardwareCC.JOG_EDGE
        scratch_touch = deck.touch_note == TargetNote.JOG_TOUCH
        if deck.searching:
            if self.ddj_sx_jog and (self.search_target == "wheel"
                                   or self.search_target == "native" and edge):
                return TargetCC.WHEEL_SEARCH
            if self.ddj_sx_jog or self.search:
                return TargetCC.JOG_SEARCH
        if not edge and scratch_touch:
            return TargetCC.JOG_SCRATCH
        if not self.ddj_sx_jog:
            return TargetCC.JOG_BEND
        if edge and not deck.shifted and self.sx_rim_bend_cc26:
            return TargetCC.WHEEL_SEARCH
        # CC 22 can scratch while note 36 is held, even if the movement is from the rim.
        if edge and (self.ddj_sx_bend is None or
                     (scratch_touch and self.ddj_sx_bend == TargetCC.JOG_SCRATCH)):
            return TargetCC.WHEEL_BEND
        return self.ddj_sx_bend or TargetCC.JOG_BEND

    def jog(self, deck: Deck, channel: int, code: int, value: int,
            now: float, observed_at: float, processed_at: float) -> list[MidiMessage]:
        # Hercules uses a signed seven-bit increment; DDJ-SX uses center 64.
        delta = value if value < 0x40 else value - 0x80
        target = self.jog_target(deck, code)
        if self.native_motion is not None:
            fast = deck.searching and code in self.native_motion.search[channel]
            if fast:
                target = TargetCC.JOG_SEARCH
            return self.native_motion.feed(channel, code, target, delta * self.jog_sign,
                                           observed_at, processed_at, fast=fast,
                                           winding=deck.searching and code == HardwareCC.JOG_TOP,
                                           rim_bend=target == TargetCC.WHEEL_BEND and not fast)
        route = (code, deck.shifted, delta > 0)
        interval = now - deck.jog_at if deck.jog_at is not None else None
        if deck.jog_route != route or interval is None or interval >= JOG_IDLE_SECONDS:
            deck.jog_remainder = 0
            deck.clear_jog_group()
            interval = None
        deck.jog_route = route
        deck.jog_at = now
        scratch = (code == HardwareCC.JOG_TOP and deck.touch_note == TargetNote.JOG_TOUCH
                   and not deck.shifted)
        mode = "search" if deck.searching else "scratch" if scratch else "bend"
        sampling = self.jog_sampling if mode in self.jog_sampling_modes else "direct"
        cadence = self.jog_cadence_seconds
        if deck.searching and self.search_cadence_seconds is not None:
            sampling = "cadence"
            cadence = self.search_cadence_seconds
        if sampling == "legacy":
            # The upstream counter starts at three, so the first tick passes.
            emit = deck.jog_count == 0
            deck.jog_count = (deck.jog_count + 1) % self.jog_every
            return ([(0xB0 | channel, target, SIGNED_JOG_CENTER + delta * self.jog_sign * 6)]
                    if emit and abs(delta) == 1 else [])
        if deck.searching:
            sensitivity = self.search_gain
        elif deck.shifted:
            sensitivity = self.shift_bend_gain
        else:
            sensitivity = self.scratch_gain if scratch else self.jog_gain
        accel = self.search_accel if deck.searching else self.jog_accel
        if accel and not scratch and interval is not None and interval > 0:
            speed = max(0.0, min(1.0, (0.020 - interval) / 0.017))
            sensitivity *= 1 + accel * speed
        scaled = delta * self.jog_sign * sensitivity + deck.jog_remainder
        ticks = int(scaled)
        deck.jog_remainder = scaled - ticks
        # Never turn one input into a burst that can carry over into a stop or reversal.
        step = max(-63, min(63, ticks))
        if sampling == "aggregate" and self.jog_every > 1:
            step = self.aggregate_step(deck, step, interval, observed_at, processed_at)
        if sampling == "cadence" and step:
            step = self.cadence_step(deck, step, observed_at, processed_at, cadence)
        return [(0xB0 | channel, target, SIGNED_JOG_CENTER + step)] if step else []

    def cadence_step(self, deck: Deck, step: int, observed_at: float, processed_at: float,
                     cadence: float) -> int:
        last = deck.cadence_sent_at
        if last is not None and processed_at - last + 1e-9 < cadence:
            deck.cadence_steps.append((observed_at, step))
            return 0

        # A fresh physical event is the only trigger. Never replay a remainder after a stop.
        cutoff = processed_at - self.jog_batch_seconds
        step += sum(value for at, value in deck.cadence_steps if at > cutoff + 1e-9)
        deck.cadence_steps.clear()
        deck.cadence_sent_at = processed_at
        return max(-63, min(63, step))

    def aggregate_step(self, deck: Deck, step: int, interval: float | None,
                       observed_at: float, processed_at: float) -> int:
        oldest = deck.jog_pending_at
        if (interval is None or interval >= self.jog_batch_seconds
                or (oldest is not None and processed_at - oldest >= self.jog_batch_seconds)):
            deck.clear_jog_group()
            return step
        if not step:
            return 0
        total = deck.jog_pending + step
        count = deck.jog_count + 1
        if count < self.jog_every and abs(total) < 63:
            deck.jog_pending = total
            deck.jog_count = count
            deck.jog_pending_at = observed_at if oldest is None else min(oldest, observed_at)
            return 0
        emit = max(-63, min(63, total))
        deck.clear_jog_group()
        if total != emit:
            # Only a remainder from the current input can survive saturation.
            deck.jog_pending = total - emit
            deck.jog_count = 1
            deck.jog_pending_at = observed_at
        return emit
