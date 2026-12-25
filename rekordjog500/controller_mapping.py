"""Transport and browser commands for Inpulse 500 and native DDJ-SX feedback."""

from collections import deque
from contextlib import contextmanager
from threading import Condition, Thread
from time import monotonic, sleep

from .errors import describe
from .definitions import DECK_CHANNELS
from .deck_mapping import DECK_BUTTONS, DECK_LEDS, loop_turn, quantize_address
from .effects_mapping import FX_BUTTONS, FX_LEDS

# Hercules note -> DDJ-SX note (normal, SHIFT), using the target deck channel.
TRANSPORT = {0x07: (0x0B, 0x47), 0x06: (0x0C, 0x48), 0x05: (0x58, 0x5C)}
BROWSE = {0xB0: 0x40, 0xB3: 0x64}

# DDJ-SX feedback note -> Hercules note and relative Hercules channel.
LED_NOTES = {
    0x0D: (0x03, 1),   # Vinyl
    0x0B: (0x07, 1),   # Play
    0x47: (0x07, 4),   # SHIFT Play
    0x0C: (0x06, 1),   # Cue
    0x48: (0x06, 4),   # Jump to track start
    0x58: (0x05, 1),   # Sync
    0x5C: (0x05, 4),   # Master
}


class ControllerCommands:
    def __init__(self, *, mixer=False, decks=False, effects=False):
        self.held = {}
        self.shift = [False, False]
        self.mixer = mixer
        self.deck_buttons = DECK_BUTTONS if decks else {}
        self.effects = effects

    def translate(self, message):
        """Return None for a message that belongs to the existing translator."""
        status, code, value = message
        channel = status & 15
        route = DECK_CHANNELS.get(channel)
        if self.deck_buttons and route is not None and status & 0xF0 == 0xB0 and code == 0x0E:
            return loop_turn(*route, value)
        if status in BROWSE and code == 0x01:
            return ((0xB6, BROWSE[status], value),) if value else ()
        kind = status & 0xF0
        if kind not in (0x80, 0x90):
            return None
        if channel in (1, 2) and code == 0x04:
            self.shift[channel - 1] = kind == 0x90 and value != 0
            return None
        if channel in (0, 3) and code == 0:
            key = (None, code)
            target = (0x96, 0x41 if channel == 0 else 0x65)
        elif self.effects and channel == 0 and code == 0x03:
            key = (None, code)
            target = (0x96, 0x68)  # Related Tracks
        elif self.effects and channel in (0, 3) and code in FX_BUTTONS:
            key = (None, code)
            target = FX_BUTTONS[code][channel == 3]
        elif self.mixer and channel == 0 and code == 0x02:
            key = (None, code)
            target = (0x96, 0x63)
        elif route is not None and (code in TRANSPORT or code in self.deck_buttons
                                    or code == 0x0D or (self.mixer and code == 0x0C)):
            deck, shifted = route
            key = (deck, code)
            if code == 0x0D:
                target = (0x96, (0x58 if shifted or any(self.shift) else 0x46) + deck)
            elif code == 0x0C:
                target = (0x90 + deck, 0x68 if shifted else 0x54)
            elif code in self.deck_buttons:
                if code == 0x02:
                    shifted |= self.shift[deck]
                target = (0x90 + deck, self.deck_buttons[code][shifted])
            else:
                target = (0x90 + deck, TRANSPORT[code][shifted])
        else:
            return None
        if kind == 0x90 and value:
            if key in self.held:
                return ()
            self.held[key] = target
            return ((*target, 0x7F),)
        pressed_target = self.held.pop(key, None)
        return ((*pressed_target, 0),) if pressed_target is not None else ()

    def release(self):
        messages = [(*target, 0) for target in self.held.values()]
        self.held.clear()
        return messages


class LedFeedback:
    def __init__(self, *, mixer=False, decks=False, effects=False):
        self.last = {}
        self.mixer = mixer
        self.on_air_sink = None
        self.deck_leds = DECK_LEDS if decks else {}
        self.fx_leds = FX_LEDS if effects else {}

    def hardware_packets(self, packet, *, quantize_port=False):
        led = self.receive(packet, quantize_port=quantize_port)
        if led is None:
            return ()
        if led[0] in (0x91, 0x92) and led[1] == 0x03:
            # Rekordbox has one Vinyl state per deck. Hercules has two LED layers.
            return led, (led[0] + 3, led[1], led[2])
        return (led,)

    def receive(self, packet, *, quantize_port=False):
        if len(packet) != 3:
            return None
        status, code, value = packet
        kind, channel = status & 0xF0, status & 15
        if value > 0x7F:
            return None
        state = 0x7F if kind == 0x90 and value else 0
        if quantize_port:
            if not self.deck_leds or not quantize_address(status, code):
                return None
            address = (0x91 + channel, 0x02)
        elif self.mixer and status in (0xB0, 0xB1) and code == 0x02:
            address, state = (status + 1, 0x40), value
        elif status == 0xBB and code in (4, 5):
            # On Air: Rekordbox reports 04 (19.12.2026: "BB 04 04"), other versions 01 or 7F.
            # Every value above 0 is on, 0 is off. With the beat source the number lamp also
            # needs a running deck: the sink then decides, not this table.
            if self.on_air_sink is not None:
                self.on_air_sink(code - 4, value)
                return None
            address, state = (0x91 + code - 4, 0x30), 127 if value else 0
        elif kind not in (0x80, 0x90):
            return None
        elif (0x90 | channel, code) in self.fx_leds:
            address = self.fx_leds[0x90 | channel, code]
        elif self.mixer and channel in (0, 1) and code in (0x54, 0x68):
            address = (0x91 + channel + (3 if code == 0x68 else 0), 0x0C)
        elif channel in (0, 1) and code in LED_NOTES:
            note, base = LED_NOTES[code]
            address = (0x90 + base + channel, note)
        elif channel in (0, 1) and code in self.deck_leds:
            note, base = self.deck_leds[code]
            address = (0x90 + base + channel, note)
        else:
            return None
        if self.last.get(address) == state:
            return None
        self.last[address] = state
        return (*address, state)


BULK_STATUSES = (0x96, 0x97)    # pad lights: many at once (saving, group change); everything else is urgent
BURST_FROM = 24                 # this many packets waiting: a lamp keeps only its newest value
BULK_GAP_S = .003               # pad lights go out one by one with this gap, so a burst never floods the device


class LedQueue:
    """Packets for the Hercules lamps, sent from a worker: never full, never blocking the caller.

    In normal operation every packet goes out in the order it came (a quick on/off stays on/off). When many
    packets wait at once (saving the settings relights 300 pads in a second) a lamp that is queued again before
    its older packet was sent only keeps the newest value: the older one is dropped. During such a burst the
    urgent lamps (beat ring, guide, deck numbers, mode keys, ...) go before the pad lights and the pad lights are
    paced (`BULK_GAP_S`), so the burst cannot delay the beat lights. Never raises `Full`.
    """

    def __init__(self, send, report_error, *, gap=BULK_GAP_S, burst=BURST_FROM):
        self.send, self.report_error, self.gap, self.burst = send, report_error, gap, burst
        self.condition = Condition()
        self.urgent, self.bulk = deque(), deque()   # entries [packet, arrival number]
        self.counter = 0
        self.newest = {}                           # (status, note) -> the newest waiting entry of that lamp
        self.closing = False
        self.merged = 0                            # packets replaced by a newer one before they were sent
        self.peak = 0
        self.worker = Thread(target=self.run, name="Hercules LEDs")

    def put(self, packet):
        queue = self.bulk if packet[0] in BULK_STATUSES else self.urgent
        key = (packet[0], packet[1])
        with self.condition:
            entry = self.newest.get(key)
            if entry is not None and entry[0] is not None and len(queue) >= self.burst:
                entry[0] = packet                  # the lamp waits already: only the value is newer
                self.merged += 1
            else:
                self.counter += 1
                self.newest[key] = entry = [packet, self.counter]
                queue.append(entry)
                self.peak = max(self.peak, len(self.urgent) + len(self.bulk))
            self.condition.notify()

    def take(self):
        with self.condition:
            while not self.urgent and not self.bulk:
                if self.closing:
                    return None, False
                self.condition.wait()
            if self.urgent and self.bulk:
                burst = len(self.bulk) >= self.burst
                queue = self.urgent if burst or self.urgent[0][1] < self.bulk[0][1] else self.bulk
            else:
                queue = self.urgent or self.bulk
            entry = queue.popleft()
            packet = entry[0]
            key = (packet[0], packet[1])
            if self.newest.get(key) is entry:
                del self.newest[key]
            return packet, queue is self.bulk

    def run(self):
        last_bulk = 0.
        while (taken := self.take())[0] is not None:
            packet, bulk = taken
            if bulk and not self.closing and len(self.bulk) + 1 >= self.burst:
                wait = last_bulk + self.gap - monotonic()
                if wait > 0:
                    sleep(wait)
            try:
                self.send(packet)
            except OSError as error:
                self.report_error(describe(error))
            if bulk:
                last_bulk = monotonic()

    def close(self):
        with self.condition:
            self.closing = True
            self.condition.notify_all()
        self.worker.join()


@contextmanager
def led_sender(send, report_error):
    """Keep WinMM output off the virtual MIDI callback and the jog loop (see LedQueue)."""
    queue = LedQueue(send, report_error)
    queue.worker.start()
    try:
        yield queue.put
    finally:
        queue.close()
