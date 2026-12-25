"""Translate xoneK2-rbox's SX2 Hot Cue feedback for the isolated test."""

from time import perf_counter

from .pad_mapping import nearest_color
from .rekordbox_colors import cue_index_rgb

# Deck 1/2 outputs of PAD1_HotCue through PAD8_HotCue in the Xone profile.
HOT_CUE_NOTES = {
    note: (deck, pad)
    for pad, pair in enumerate(((0x24, 0x26), (0x20, 0x22), (0x1C, 0x1E), (0x18, 0x1A),
                                (0x25, 0x27), (0x21, 0x23), (0x1D, 0x1F), (0x19, 0x1B)))
    for deck, note in enumerate(pair)
}


def cue_feedback(packet):
    status, note, value = packet
    if status not in (0x8E, 0x9E) or note not in HOT_CUE_NOTES:
        return None
    deck, pad = HOT_CUE_NOTES[note]
    if status == 0x8E or value == 0:
        color = 0
    elif (rgb := cue_index_rgb(value)) is not None:
        color = nearest_color(rgb)
    else:
        color = None
    return deck, pad, color


class MixerCueFeedback:
    """Track-scope the optional, output-only SX2-style feedback."""

    LOAD_PAIR_SECONDS = .1

    def __init__(self, pads):
        self.pads = pads
        self.loaded = [False, False]
        self.pending_primary = [None, None]
        self.pending_color = [None, None]

    def invalidate(self, deck):
        self.loaded[deck] = False
        self.pending_primary[deck] = None
        self.pending_color[deck] = None
        return self.pads.clear_hot_cues(deck)

    @classmethod
    def follows_load(cls, pending, now):
        return pending is not None and 0 <= now - pending <= cls.LOAD_PAIR_SECONDS

    def primary_load(self, deck, loaded, now=None):
        # A load can arrive on either MIDI port first. Only the color port
        # can begin a new color stream and its marker precedes that stream.
        now = perf_counter() if now is None else now
        if loaded and self.follows_load(self.pending_primary[deck], now):
            self.pending_primary[deck] = None
            return ()
        leds = self.invalidate(deck)
        if loaded:
            self.pending_color[deck] = now
        return leds

    def receive(self, packet, now=None):
        status, note, value = packet
        if status in (0x8B, 0x9B) and note < 2 and (status == 0x8B or value in (0, 127)):
            now = perf_counter() if now is None else now
            follows_primary = self.follows_load(self.pending_color[note], now)
            leds = self.invalidate(note)
            self.loaded[note] = status == 0x9B and value == 127
            if self.loaded[note] and not follows_primary:
                self.pending_primary[note] = now
            return leds
        update = cue_feedback(packet)
        if update is not None and self.loaded[update[0]]:
            return self.pads.set_hot_cue_color(*update)
        return ()
