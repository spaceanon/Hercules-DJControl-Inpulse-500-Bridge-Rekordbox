"""Hot Cue I to P: the lights of the second page of the HOT CUE key.

Commands: `PAD9_HotCue` ... `PAD16_HotCue` and `...+Shift` (delete) over the bridge's own profile (pad_direct.py,
group "hot_cue_2"). The rows have the type DdjSx2Pad, like the "light only" rows of A to H: Rekordbox can answer with
its color index on the address of the pad. Whether it does so for I to P was not known when this was built (23.12.2026);
"occupied" alone (7F) shows the stored color of the library, without one a neutral white.

The rules (load, delete, late colors, stored colors) are those of A to H: the same two classes, in objects of their own,
so that nothing here can change A to H.
"""

from .pad_direct import DIRECT_BY_KEY, DIRECT_STATUS, pad_note
from .pad_mapping import PadFeedback
from .performance_feedback import MixerPadFeedback
from .sx2_led_probe import HOT_CUE_NOTES

HOT_CUE = 0                                            # pad_mapping.BANKS: A to H
HOT_CUE_2 = DIRECT_BY_KEY["hot_cue_2"].function        # I to P
STORED_BANK = 8                                        # the bank number of I to P in pad_metadata.watch_metadata
FIRST_NOTE = pad_note(HOT_CUE_2, 0, 0)
COLOR_NOTE = {place: note for note, place in HOT_CUE_NOTES.items()}


class HotCuePage2:
    """All methods return LED packets (96/97, pad 0-7, color); the caller puts them on the device banks showing I to P."""

    def __init__(self):
        self.feedback = PadFeedback()
        self.mixer = MixerPadFeedback(self.feedback)

    @staticmethod
    def pads_only(leds):
        return [led for led in leds if led is not None and led[1] < 8]

    def receive(self, packet):
        """A report of Rekordbox on 8C/9C/8F/9F for a pad without SHIFT; None: not a Hot Cue I to P address."""
        status, note, value = packet
        if status | 0x10 not in DIRECT_STATUS or not FIRST_NOTE <= note < FIRST_NOTE + 16:
            return None
        pad = note - FIRST_NOTE
        if pad >= 8:
            return []                                  # the SHIFT rows say the same once more
        deck = DIRECT_STATUS.index(status | 0x10)
        if status & 0xF0 == 0x80:
            value = 0
        color = 0x9E, COLOR_NOTE[deck, pad], value
        if not value:
            leds = [*self.mixer.receive(color), self.feedback.receive((0x97 + deck, pad, 0))]
        else:
            leds = [self.feedback.receive((0x97 + deck, pad, 0x7F))]
            if value != 0x7F:
                leds = list(self.mixer.receive(color)) or leds
        return self.pads_only(leds)

    def load(self, deck, loaded, source, now):
        return self.pads_only(self.mixer.load(deck, loaded, source, now))

    def invalidate(self, deck):
        return self.pads_only(self.mixer.invalidate(deck))

    def set_stored(self, deck, colors, revisions=None):
        return self.pads_only(self.feedback.set_metadata_colors(deck, 0, colors, revisions))

    def poll(self, now):
        return self.pads_only(self.feedback.poll(now))

    def next_deadline(self):
        return self.feedback.next_deadline()

    def page(self, deck):
        """The eight pads as they are now, dark ones too."""
        return page_leds(self.feedback, deck)


def page_leds(feedback, deck):
    leds = []
    for pad in range(8):
        address = 0x96 + deck, pad
        color = feedback.last[address] = feedback.pad_color(address)
        leds.append((*address, color))
    return leds
