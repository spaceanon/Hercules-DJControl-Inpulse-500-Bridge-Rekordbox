"""Translate the Inpulse mixer with optional software master control."""

from dataclasses import dataclass

PAIR_SECONDS = .004

# Hercules MSB -> DDJ-SX MSB. Both protocols use MSB + 0x20 for the LSB.
DECK_FADERS = {
    0x00: 0x13,  # Channel fader
    0x02: 0x0F,  # Low EQ
    0x03: 0x0B,  # Mid EQ
    0x04: 0x07,  # High EQ
    0x05: 0x04,  # Gain
}
CROSSFADER = (0xB6, 0x1F)
SOFTWARE_MASTER = (0xB6, 0x08)


def high_resolution(target, msb, lsb):
    status, code = target
    return ((status, code, msb), (status, code + 0x20, lsb))


@dataclass
class Position:
    msb: int | None = None
    lsb: int = 0
    pending: int = 0
    deadline: float | None = None
    last_sent: tuple[int, int] | None = None

    def update(self, fine, value, now):
        if fine:
            self.lsb = value
        else:
            self.msb = value
        if not self.pending:
            self.deadline = now + PAIR_SECONDS
        self.pending |= 2 if fine else 1


class MixerCommands:
    def __init__(self, *, software_master=False):
        self.positions = {}
        self.software_master = software_master
        self.crossfader_enabled = None
        self.curve = None

    @property
    def deadline(self):
        return min((p.deadline for p in self.positions.values() if p.deadline is not None), default=None)

    def flush(self, now):
        return [packet for target, position in self.positions.items()
                if position.deadline is not None and position.deadline <= now
                for packet in self.emit(target, position)]

    def emit(self, target, position):
        position.deadline = None
        position.pending = 0
        if position.msb is None or (target == CROSSFADER and self.crossfader_enabled is False):
            return ()
        value = (position.msb, position.lsb)
        if position.last_sent == value:
            return ()
        position.last_sent = value
        return high_resolution(target, *value)

    def initialize_crossfader(self, default_enabled):
        state = self.crossfader_enabled
        self.crossfader_enabled = None
        return self.set_crossfader(default_enabled if state is None else state)

    def set_crossfader(self, enabled):
        if enabled == self.crossfader_enabled:
            return ()
        self.crossfader_enabled = enabled
        # The switch controls DDJ-SX assignment for the two bridged decks.
        notes = (0x16, 0x18) if enabled else (0x1D, 0x1D)
        position = self.positions.get(CROSSFADER)
        packets = tuple((0x90 + deck, note, velocity)
                        for deck, note in enumerate(notes) for velocity in (127, 0))
        if enabled and position is not None:
            position.last_sent = None
            packets += self.emit(CROSSFADER, position)
        return packets

    def set_position(self, target, fine, value, now):
        position = self.positions.setdefault(target, Position())
        position.update(fine, value, now)
        return self.emit(target, position) if position.pending == 3 else ()

    def translate_effect(self, message, now):
        status, code, value = message
        if status not in (0xB4, 0xB5) or code not in (0x01, 0x21):
            return None
        # SHIFT filter controls slot 1 of FX unit 1/2. Normal filter stays CFX.
        return self.set_position((status, 0x02), code == 0x21, value, now)

    def translate(self, message, now):
        status, code, value = message
        if status == 0x90 and code == 0x18 and value in (0, 0x7F):
            return self.set_crossfader(value != 0)
        if status == 0xB0 and code == 0x0B and value in (0, 0x7F):
            if self.curve == value:
                return ()
            self.curve = value
            return high_resolution((0xB6, 0x01), value, value)
        if status not in (0xB0, 0xB1, 0xB2):
            return None

        coarse = code - 0x20 if code >= 0x20 else code
        if status == 0xB0 and coarse == 0:
            target = CROSSFADER
        elif status == 0xB0 and coarse == 3 and self.software_master:
            target = SOFTWARE_MASTER
        elif status != 0xB0 and coarse == 1:
            target = (0xB6, 0x17 + status - 0xB1)
        elif status != 0xB0 and coarse in DECK_FADERS:
            target = (status - 1, DECK_FADERS[coarse])
        else:
            return None
        return self.set_position(target, code != coarse, value, now)


# What the DDJ-SX port sends for the faders.
NATIVE_FADERS = {(0xB0, 0x13): "channel_fader_1", (0xB1, 0x13): "channel_fader_2", (0xB6, 0x1F): "crossfader"}
