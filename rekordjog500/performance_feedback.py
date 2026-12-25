"""Optional SX2-style pad feedback with separate bank, deck and SHIFT addresses."""

from time import perf_counter

from .pad_colors import BRIGHT_BY_INDEX, PAD_CODE_BY_INDEX
from .pad_mapping import BANKS, RGB_ONLY_BANKS, SLICER_BANK
from .sx2_led_probe import HOT_CUE_NOTES


# Keep the Xone comparison addresses for Hot Cue Call and Delete. For the
# remaining banks use the saved SX2 factory addresses on the separate port.
PAD_OUTPUTS = {
    (0x9E - layer // 8, note): (0x96 + deck, pad + layer)
    for note, (deck, pad) in HOT_CUE_NOTES.items()
    for layer in (0, 8)
}
PAD_OUTPUTS.update({
    (0x97 + deck, bank.note_base + offset): (0x96 + deck, index * 16 + offset)
    for index, bank in enumerate(BANKS) if index
    for deck in (0, 1) for offset in range(16)
})

# The Mixer-port values of every pad mode are Rekordbox color indexes; the one table
# (16 reference colors, nearest others) lives in pad_colors.py. Hot Cue shows black as neutral.
REKORDBOX_HOT_CUE_COLORS = dict(BRIGHT_BY_INDEX)


BANK_NAMES = ("HotCue", "PadFx1", "Slicer", "Sampler", "SlicerLoop", "PadFx2", "VelocitySampler", "BeatJump")


def profile_bindings():
    """The output-only rows expected in the saved optional profile."""
    for (status, note), (channel, address) in PAD_OUTPUTS.items():
        bank, offset = divmod(address, 16)
        name = f"PAD{(offset & 7) + 1}_{BANK_NAMES[bank]}"
        if offset & 8:
            name += "+Shift"
        yield name, "DdjSx2Pad", "OUT", channel - 0x95, f"{status:02X}{note:02X}"


class MixerPadFeedback:
    LOAD_PAIR_SECONDS = .1

    def __init__(self, pads, palette=None):
        self.pads = pads
        pads.rgb_only_banks = RGB_ONLY_BANKS
        pads.wait_for_cue_color = True
        if palette and any(not 1 <= value < 127 for value in palette):
            raise ValueError("Measured SX2 color values must be in 01–7E; 00/7F are binary.")
        self.palette = PAD_CODE_BY_INDEX | (palette or {})
        self.cue_palette = REKORDBOX_HOT_CUE_COLORS | (palette or {})
        self.loaded = [False, False]
        self.pending = [None, None]

    def set_loaded(self, deck, loaded):
        self.loaded[deck] = loaded
        self.pads.deck_loaded[deck] = loaded

    def invalidate(self, deck):
        self.pending[deck] = None
        self.set_loaded(deck, False)
        self.pads.slicer_color[deck] = None
        self.pads.loading[deck] = False
        return self.pads.clear_banks(deck, range(len(BANKS)))

    def load(self, deck, loaded, source, now):
        """Rekordbox sends 00, then the new track's data, then 7F.

        Only the first 00 of a load (the second port's 00 follows within
        LOAD_PAIR_SECONDS) discards old data; data arriving after it belongs
        to the new track. 7F never clears, it only marks the deck as loaded.
        """
        if loaded:
            self.pending[deck] = None
            if source != "color":
                return ()
            self.set_loaded(deck, True)
            return self.pads.end_load(deck)
        previous = self.pending[deck]
        paired = (previous is not None and previous[0] != source
                  and 0 <= now - previous[1] <= self.LOAD_PAIR_SECONDS)
        if paired:
            self.pending[deck] = None
            return ()
        self.pending[deck] = (source, now)
        self.set_loaded(deck, False)
        return self.pads.begin_load(deck)

    def primary_load(self, deck, loaded, now=None):
        return self.load(deck, loaded, "primary", perf_counter() if now is None else now)

    def receive(self, packet, now=None):
        if len(packet) != 3:
            return ()
        status, note, value = packet
        kind = status & 0xF0
        if kind not in (0x80, 0x90) or note > 127 or value > 127:
            return ()
        if status in (0x8B, 0x9B) and note < 2 and (kind == 0x80 or value in (0, 127)):
            return self.load(note, kind == 0x90 and value == 127, "color",
                             perf_counter() if now is None else now)
        address = PAD_OUTPUTS.get((status | 0x10, note))
        if address is None:
            return ()
        deck, bank = address[0] - 0x96, address[1] // 16
        if bank == 0 and address in self.pads.cue_off and kind == 0x90 and value:
            if value in self.cue_palette:
                self.pads.hold_cue_color(address, self.cue_palette[value])
            return ()
        if kind == 0x80 or value == 0:
            # Generic binary-only rows must not obscure the working SX state.
            # Once the RGB source has spoken for this address, its off is real.
            if address not in self.pads.pad_colors:
                return ()
            color = 0
        elif value == 127:
            if address not in self.pads.pad_colors:
                return ()
            color = None
        elif value in self.palette:
            color = (self.cue_palette if bank == 0 else self.palette)[value]
        else:
            return ()
        led = self.pads.set_pad_color(address, color)
        leds = [led] if led is not None else []
        if color and self.pads.learn_slicer_color(address, color):
            leds.extend(self.pads.refresh_bank(deck, SLICER_BANK))
        return tuple(leds)
