"""DDJ-SX pad banks and Inpulse 500 palette translation."""

import json
from threading import Lock, RLock
from colorsys import rgb_to_hsv
from dataclasses import dataclass
from math import cos, sin, tau
from time import perf_counter

from .pad_colors import WEAK_OF
from .pad_direct import (fx_lower_place, fx_lower_target, DIRECT_BY_FUNCTION, DISPLAY_SCROLL, DIRECT_BY_KEY, DIRECT_STATUS, FUNCTION_COUNT, PAGE_PAIR, PAGE_SPECS, PAGE_STEP_S,
                         effective_functions, mode_note,
                         page_packets, page_token, pad_entry, pad_note, pad_status, BEAT_JUMP_FUNCTION)
from .page_file import SETTLE_S


@dataclass(frozen=True)
class Bank:
    selector: int
    note_base: int
    color: int
    shift_action: bool = True


# Inpulse banks 1–8 in physical order. Colors express binary active feedback.
BANKS = (
    Bank(0x1B, 0x00, 0x60),         # Hot Cue
    Bank(0x1E, 0x10, 0x1F),         # Pad FX 1
    Bank(0x20, 0x20, 0x1C, False),  # Slicer
    Bank(0x22, 0x30, 0x63),         # Sampler
    Bank(0x6D, 0x60, 0x7C, False),  # Slicer Loop
    Bank(0x6B, 0x50, 0x03),         # Pad FX 2
    Bank(0x41, 0x70, 0x74),         # Velocity Sampler
    Bank(0x69, 0x40, 0x7F),         # Beat Jump
)

BANK_BY_SELECTOR = {bank.selector: i for i, bank in enumerate(BANKS)}
BANK_BY_BASE = {bank.note_base: i for i, bank in enumerate(BANKS)}

# What the device banks (= mode keys, with SHIFT the keys 5-8) do. Everything inside the bridge
# and everything Rekordbox sees counts in the BANKS order above (the function); only the
# addresses on the Inpulse (pad notes 16 * device bank + pad, key lamps 0F + device bank) differ.
# Standard (Phase 27), changeable in the settings (pad_groups.py):
#   HOT CUE: Hot Cue / Slicer Loop    LOOP: Pad FX 1 / Pad FX 2
#   SLICER: Beat Jump / Slicer        SAMPLER: Sampler / Sampler
# A function without a place gets no key (Velocity Sampler by default).
DEVICE_BANK_FUNCTION = (0, 1, 7, 3, 4, 5, 2, 3)
MODE_LAMP_STATUSES = (0x91, 0x92)


class PadAssignment:
    """Which function (BANKS index) each of the eight device banks carries. Never changed once built."""

    def __init__(self, device_bank_function=DEVICE_BANK_FUNCTION):
        self.device_bank_function = tuple(device_bank_function)
        if len(self.device_bank_function) != 8 or not all(
                isinstance(function, int) and 0 <= function < FUNCTION_COUNT
                for function in self.device_bank_function):
            raise ValueError("An assignment needs eight functions from the bank list.")
        self.function_device_banks = {
            function: tuple(device for device, carried in enumerate(self.device_bank_function)
                            if carried == function)
            for function in range(FUNCTION_COUNT)}

    def device_addresses(self, status, note):
        """The device LED addresses (status, note) a function-order pad or mode-lamp address lands on."""
        if status in (0x96, 0x97) and note < 0x80:
            return tuple((status, device * 16 + (note & 15))
                         for device in self.function_device_banks[note >> 4])
        if status in MODE_LAMP_STATUSES and 0x0F <= note <= 0x16:
            return tuple((status, 0x0F + device) for device in self.function_device_banks[note - 0x0F])
        return ()

    def __eq__(self, other):
        return isinstance(other, PadAssignment) and self.device_bank_function == other.device_bank_function

    def __hash__(self):
        return hash(self.device_bank_function)


# Pad FX 1 and 2 have 16 effects each: 1 to 8 on the DDJ-SX port, 9 to 16 below them (also the pads with SHIFT) are
# functions of their own on the port of the bridge (pad_direct.FX_LOWER_NOTE). Lights: note + 8 of the bank.
PAD_FX_FUNCTIONS = (1, 5)

DEFAULT_ASSIGNMENT = PadAssignment()
FUNCTION_DEVICE_BANKS = DEFAULT_ASSIGNMENT.function_device_banks


class PadLayout:
    """Translate LED packets from function banks to the device banks of the Inpulse."""

    def __init__(self, assignment=DEFAULT_ASSIGNMENT):
        self.lock = Lock()
        self.assignment = assignment
        # A function on several places (e.g. the Sampler by default) lights the key of the place
        # that was pressed last, per deck.
        self.pressed_key = [{}, {}]
        self.lamp_on = [{}, {}]
        self.flipped = [set(), set()]   # per deck: device banks showing the other of a pair (shared with PadCommands)
        self.lower = [set(), set()]     # per deck: Pad FX functions showing their lower half (shared too)

    def banks_of(self, deck, function):
        """The device banks that show a function on a deck now."""
        flipped = tuple(self.flipped[deck])
        if not flipped:
            return self.assignment.function_device_banks[function]
        return tuple(bank for bank, carried in enumerate(effective_functions(self.assignment, flipped)) if carried == function)

    def set_assignment(self, assignment):
        with self.lock:
            self.assignment = assignment
            self.pressed_key = [{}, {}]

    def lit_key(self, deck, function, banks):
        key = self.pressed_key[deck].get(function)
        return key if key in banks else banks[0]

    def to_device(self, led):
        status, note, value = led
        assignment = self.assignment
        if status in (0x96, 0x97) and note < 0x80:
            deck, function = status - 0x96, note >> 4
            if function in self.lower[deck]:
                # The pads without SHIFT carry effects 9 to 16 there; ShiftLayer copies them to the SHIFT layer.
                if not note & 8:
                    return ()
                note &= 0xF7
            return tuple((status, device * 16 + (note & 15), value)
                         for device in self.banks_of(deck, function))
        if status in MODE_LAMP_STATUSES and 0x0F <= note <= 0x16:
            function = note - 0x0F
            banks = self.banks_of(status - 0x91, function)
            if len(banks) > 1:
                deck = status - 0x91
                with self.lock:
                    self.lamp_on[deck][function] = bool(value)
                    key = self.lit_key(deck, function, banks)
                return ((status, 0x0F + key, value),
                        *((status, 0x0F + device, 0) for device in banks if device != key))
            return tuple((status, 0x0F + device, value) for device in banks)
        return (led,)

    def mode_pressed(self, deck, key):
        """A mode key went down: lamp correction when a function with several keys moves between them."""
        assignment = self.assignment
        function = assignment.device_bank_function[key]
        banks = assignment.function_device_banks[function]
        if len(banks) < 2 or function in DIRECT_BY_FUNCTION:
            return ()
        with self.lock:
            old = self.lit_key(deck, function, banks)
            self.pressed_key[deck][function] = key
            lit = self.lamp_on[deck].get(function, False)
        if key == old or not lit:
            return ()
        return ((0x91 + deck, 0x0F + key, 0x7F), (0x91 + deck, 0x0F + old, 0))

# Documented Hercules MIDI palette with approximate RGB values for quantization.
HERCULES_PALETTE = {
    0x00: 0x000000, 0x02: 0x000088, 0x03: 0x0000FF, 0x10: 0x008800,
    0x12: 0x008888, 0x1C: 0x00FF00, 0x1F: 0x00FFFF, 0x30: 0x228800,
    0x40: 0x880000, 0x42: 0x880088, 0x4C: 0x882200, 0x50: 0x888800,
    0x52: 0x888888, 0x5C: 0x88FF00, 0x60: 0xFF0000, 0x63: 0xFF00FF,
    0x74: 0xFF8800, 0x7C: 0xFFFF00, 0x7F: 0xFFFFFF,
}


# Weak (inactive) step for each bright code: one table for all modes (pad_colors.py).
DIM_OF = dict(WEAK_OF)
BRIGHT_OF = {}
for _bright, _dim in DIM_OF.items():
    BRIGHT_OF.setdefault(_dim, _bright)    # two colors may share a weak step: the older one wins
# Beat Jump pad colors (function bank 7, by pad 0-7), as Rekordbox shows the jumps (user,
# 20.12.2026): 4 back/forward orange, 8 red, 16 red, 32 orange. Rest: weak (dim_color), while a
# pad is pressed: bright. The colors are fixed here, whatever index Rekordbox reports.
BEAT_JUMP_COLORS = (0x74, 0x74, 0x60, 0x60, 0x60, 0x60, 0x74, 0x74)
# Banks with a weak stage: Pad FX 1, Sampler, Pad FX 2, Velocity Sampler
# (weak while a stored slot color exists) and Beat Jump (weak on a loaded deck).
DIM_BANKS = (1, 3, 5, 6)
BEAT_JUMP_BANK = 7
SAMPLER_BANK = 3
# Slicer: Rekordbox sends one color for the current slice (18.12. capture: index 01)
# and 00 for the rest. On a loaded deck the other pads show that color weakly.
SLICER_BANK = 2
# Rekordbox flashes a single Slicer pad white (SX2 index 40, log 19.12. 1336.083, 0.19 s long)
# when a slice is cut. That is no deck color: learning it dimmed all other pads white.
SLICER_HIGHLIGHT = 0x7F
# Slicer and Slicer Loop colors come only from the RGB (mixer) port. The binary 7F
# of the main port would flash a stand-in color just before the real one.
RGB_ONLY_BANKS = (2, 4)
SLICER_COLOR = 0x03            # index 01, the color Rekordbox uses for both (logs)


# Banks whose lights belong to the loaded track. While a load runs they are hidden;
# Rekordbox's last reported state per pad is kept and shown again when the load ends.
TRACK_BANKS = (0, 2, 4, 7)
# Hot Cue pads: how long to wait for the real color (mixer port) after the binary
# "pad occupied" before a stored or neutral color is shown. Never red as a guess.
HOT_CUE_COLOR_WAIT_S = .08
UNKNOWN_CUE_COLOR = 0x7F
# After a cue was deleted, a color within STRAY_CUE_COLOR_S is a late echo of the old cue
# and is dropped (SHIFT-delete guard). A later one is a newly set cue whose color came
# before the binary "occupied" report: it is held for HELD_CUE_COLOR_S until that follows.
STRAY_CUE_COLOR_S = .15
HELD_CUE_COLOR_S = .25


class ShiftLayer:
    """The SHIFT layer of every pad bank always shows what the normal layer of the same bank shows.

    The Inpulse 500 shows the LEDs at address + 8 while SHIFT is held. Rekordbox reports that
    layer on its own (sometimes empty, sometimes something else, e.g. only pads 5 and 6 of the
    Slicer); those reports are dropped. Every change of a normal pad LED (96/97, pad 0-7 of a
    bank) is mirrored to address + 8, once per change.
    """

    PAD_STATUSES = (0x96, 0x97)

    def __init__(self):
        self.last = {}
        self.lock = Lock()

    def expand(self, led):
        """The LED packets to send for one pad-feedback packet (status, note, color)."""
        status, note, color = led
        if status not in self.PAD_STATUSES:
            return (led,)
        if note & 8:
            return ()                      # Rekordbox's own SHIFT layer: never shown
        mirror = (status, note + 8)
        with self.lock:
            if self.last.get(mirror, 0) == color:
                return (led,)              # nothing new on the SHIFT layer
            self.last[mirror] = color
        return (led, (*mirror, color))

    def forget(self):
        with self.lock:
            self.last.clear()


def dim_color(code):
    return DIM_OF.get(code, code)


def bright_color(code):
    return BRIGHT_OF.get(code, code)


def color_coordinates(rgb):
    hue, saturation, brightness = rgb_to_hsv(*(((rgb >> shift) & 255) / 255 for shift in (16, 8, 0)))
    # Circular hue coordinates preserve color families and keep brightness
    # separate, so a light blue is not matched to dark gray by RGB distance.
    return saturation * cos(hue * tau), saturation * sin(hue * tau), brightness


PALETTE_COORDINATES = {code: color_coordinates(rgb) for code, rgb in HERCULES_PALETTE.items()}


def nearest_color(rgb):
    coordinates = color_coordinates(rgb)
    return min(PALETTE_COORDINATES, key=lambda code: sum(
        (component - target) ** 2 for component, target in zip(coordinates, PALETTE_COORDINATES[code])))


def read_color_map(path):
    colors = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(colors, dict):
        raise ValueError(f"{path}: A JSON object with MIDI values and RGB colors is expected.")
    palette = {}
    for key, value in colors.items():
        if not (len(key) == 2 and isinstance(value, str) and len(value) == 7 and value.startswith("#")
                and all(char in "0123456789abcdefABCDEF" for char in key + value[1:])):
            raise ValueError(f"{path}: Color values must have the form \"08\": \"#ff8800\".")
        note_value = int(key, 16)
        if not 0 < note_value < 128 or note_value in palette:
            raise ValueError(f"{path}: Use MIDI color values 01–7F exactly once.")
        palette[note_value] = nearest_color(int(value[1:], 16))
    return palette


SHARED_PAGE_FUNCTIONS = (3,)    # the Sampler bank exists once in Rekordbox (log of 22.12.2026: both decks report)
PAGE_HOLD_S = .08      # press and release of a page row go out this far apart (Rekordbox ignores both at once)
# The bridge never turns a page by itself: a group shows the page Rekordbox shows. For the way back after the last page
# it has to know that page: from Rekordbox's settings files (page_file.py), else it counts its own presses from here.
# Keyboard: Rekordbox opened it on page 2 (device finding 22.12.2026). Beat Jump: page 5 is the value of decks that were
# never used. A wrong start corrects itself at the first way back (Rekordbox stays on its first and last page).
PAGE_GUESS = {DIRECT_BY_KEY["keyboard"].function: 1, BEAT_JUMP_FUNCTION: 4}


class PadCommands:
    def __init__(self, assignment=DEFAULT_ASSIGNMENT):
        self.held = {}
        self.on_mode = None            # called with (deck, device key) when a mode key goes down
        self.on_fx_pad = None          # (deck, Pad FX function, pad, down) for effects 9 to 16
        self.on_direct = None          # (deck, device bank, function, layer, pad, down) for direct groups
        self.direct_mode = [None, None]  # per deck: page (pad_direct.page_token) Rekordbox was last put on
        self.last_key = [None, None]   # per deck: device key of the last mode key (for paging)
        self.pending = []              # (due time, packet): releases of page rows still to send
        self.clock = perf_counter
        # Cycling through the pages with the mode key (Durchwechseln). The page the bridge believes a group is on
        # (per deck and function) is only what it sent itself: paging with the mouse on the screen is not seen.
        self.cycle = True              # setting: press the active group's key again = next page
        self.way_back_until = [0., 0.]  # per deck: the way back to page 1 (several Page Left) is under way until then
        self.page = [{}, {}]           # per deck: function -> page index (0 = first), kept when the group changes
        self.active_function = [None, None]   # per deck: function of the last mode key
        self.page_file = None          # page_file.PageFile: the pages Rekordbox itself has written down (read only)
        self.turned_at = {}            # (deck, function) -> (time the last own page press is out, file revision before it)
        self.turned = {}               # function -> pages turned so far, forwards minus back (Sampler bank guess)
        self.fx_flipped = [set(), set()]   # per deck: device banks (mode keys) showing the partner of their entry (Beat Loop, Hot Cue)
        self.fx_started = [set(), set()]   # per deck: keys of a pair already selected once
        self.fx_lower = [set(), set()]     # per deck: Pad FX functions (1, 5) showing effects 9 to 16
        self.on_fx = None              # (deck, device bank) after the key turned the page of a pair
        self.scroll = {first: True for first in DISPLAY_SCROLL}   # scroll Rekordbox's display along
        self.display = [{}, {}]        # per deck: first function of a pair, Pad FX 1, Pad FX 2 -> True while the display was sent to the bottom
        self.on_page = None            # (deck, function, page) after the bridge turned a page
        self.silent_release = set()    # held keys whose release is never sent (delete)
        self.assignment = assignment
        self.lock = RLock()

    def replace_assignment(self, assignment, allowed=lambda: True):
        """Use another assignment, but only while no pad or mode key is held and `allowed()` is true."""
        with self.lock:
            if self.held or not allowed():
                return False
            self.assignment = assignment
            self.direct_mode = [None, None]
            self.last_key = [None, None]
            self.active_function = [None, None]
            for flipped in (*self.fx_flipped, *self.fx_lower, *self.fx_started):
                flipped.clear()
            return True

    def forget_pages(self):
        """Rekordbox was restarted: what the bridge believed about its pad pages is no longer true."""
        with self.lock:
            self.pending = []
            self.way_back_until = [0., 0.]
            self.direct_mode = [None, None]
            self.last_key = [None, None]
            self.active_function = [None, None]
            self.page = [{}, {}]
            self.turned_at = {}
            self.display = [{}, {}]
            for state in (*self.fx_flipped, *self.fx_lower, *self.fx_started):
                state.clear()      # in place: PadLayout shares the fx_flipped and fx_lower sets

    def only_second_entry(self, function):
        """Only "Beat Loop 2" is on the keys: that key pages through both, and page 1 is the first."""
        first = PAGE_PAIR[function]
        return first < function and first not in self.assignment.device_bank_function

    def translate(self, message):
        status, code, value = message
        kind, channel = status & 0xF0, status & 15
        if kind not in (0x80, 0x90) or code > 0x7F or value > 0x7F:
            return None
        if not (channel in (6, 7) or channel in (1, 2, 4, 5) and 0x0F <= code <= 0x16):
            return None
        with self.lock:
            return self.translate_pad(message)

    def translate_pad(self, message):
        status, code, value = message
        kind, channel = status & 0xF0, status & 15
        deck_of = (channel - 6) if channel in (6, 7) else (channel - 1) % 3
        function_of = effective_functions(self.assignment, self.fx_flipped[deck_of] if deck_of in (0, 1) else ())
        flip = False                   # the key turned the page of a pair
        lower_pad = None               # (function, pad) of a Pad FX effect 9 to 16
        direct = None                  # (function, layer, pad) of a pad of a direct group (pad_direct.py)
        prefix = ()                    # the mode row of a direct group, sent once before its first pad
        press_only = False
        notify = False
        if channel in (6, 7):
            deck = channel - 6
            function = function_of[code >> 4]
            pad = code & 7
            key = (deck, "pad", pad)
            if function in DIRECT_BY_FUNCTION:
                layer = (code >> 3) & 1
                note = pad_note(function, layer, pad)
                target = (pad_status(function, layer, pad, deck), note) if note is not None else None
                enabled = target is not None
                direct = (function, layer, pad)
                if enabled:
                    group = DIRECT_BY_FUNCTION[function]
                    press_only = pad_entry(function, layer, pad).press_only
                    token = page_token(group)
                    if token and self.direct_mode[deck] != token:
                        if group.mode_name:
                            prefix = ((DIRECT_STATUS[deck], mode_note(group), 0x7F),
                                      (DIRECT_STATUS[deck], mode_note(group), 0))
                        else:        # Memory Cue: Rekordbox must show the HOT CUE page
                            selector = BANKS[0].selector
                            prefix = ((0x90 + deck, selector, 0x7F), (0x90 + deck, selector, 0))
            else:
                bank = BANKS[function]
                offset = code & 15
                if function in self.fx_lower[deck]:
                    offset |= 8        # the lower half is shown: effects 9 to 16, with SHIFT as well
                target = (0x97 + deck, bank.note_base + offset)
                enabled = not (code & 8) or bank.shift_action
                if function in PAD_FX_FUNCTIONS and offset & 8:
                    target = fx_lower_target(deck, function, pad)
                    lower_pad = function, pad
        elif channel in (1, 2, 4, 5) and 0x0F <= code <= 0x16:
            deck = (channel - 1) % 3
            function = function_of[code - 0x0F]
            key = (deck, "mode", (code - 0x0F) % 4)
            notify = True
            index = code - 0x0F
            if function in PAD_FX_FUNCTIONS and kind == 0x90 and value and key not in self.held:
                # Pad FX 1 and 2 stay on their own keys; the active key again turns between effects 1-8 and 9-16.
                lower = self.fx_lower[deck]
                if self.cycle and self.last_key[deck] == index and self.active_function[deck] == function:
                    lower.symmetric_difference_update({function})
                    flip = True
                elif not self.cycle and function in lower:
                    lower.discard(function)            # Durchwechseln switched off: back to the upper half
                    flip = True
            if (self.assignment.device_bank_function[index] in PAGE_PAIR and kind == 0x90 and value and key not in self.held):
                flipped = self.fx_flipped[deck]
                if not self.cycle and index in flipped:
                    flipped.discard(index)             # Durchwechseln switched off: back to the entry's own function
                    flip = True
                elif (self.cycle and self.last_key[deck] == index and self.active_function[deck] == function):
                    flipped.symmetric_difference_update({index})    # the active key again: the other of the pair
                    flip = True
                elif (self.cycle and index not in self.fx_started[deck]
                        and self.only_second_entry(self.assignment.device_bank_function[index])):
                    flipped.add(index)      # the first selection still shows page 1
                    flip = True
                self.fx_started[deck].add(index)
                function = function_of[index] if not flip else effective_functions(self.assignment, flipped)[index]
            if (self.cycle and function in PAGE_SPECS and kind == 0x90 and value and key not in self.held
                    and self.last_key[deck] == code - 0x0F and self.active_function[deck] == function
                    and (function not in DIRECT_BY_FUNCTION
                         or self.direct_mode[deck] == DIRECT_BY_FUNCTION[function].mode_name)):
                # The group is active already and this key was its last one: the press turns the page, it does not select.
                self.held[key] = None
                if self.on_mode is not None:
                    self.on_mode(deck, code - 0x0F)
                return self.turn_page(deck, function)
            if function in DIRECT_BY_FUNCTION:
                group = DIRECT_BY_FUNCTION[function]
                note = mode_note(group)
                if group.hot_cue_page:        # Memory Cue: show the HOT CUE page of Rekordbox
                    target = (0x90 + deck, BANKS[0].selector)
                else:
                    target = (DIRECT_STATUS[deck], note) if note is not None else None
                enabled = target is not None
            else:
                target = (0x90 + deck, BANKS[function].selector)
                enabled = True
                self.direct_mode[deck] = None   # the old groups switch Rekordbox's page themselves
        else:
            return None

        if kind == 0x90 and value:
            if key in self.held:
                return ()
            # Keep suppressed presses held too, so releasing SHIFT cannot fire a pad.
            self.held[key] = target if enabled else None
            if press_only:
                self.silent_release.add(key)
            if enabled and notify and function in DIRECT_BY_FUNCTION:
                self.direct_mode[deck] = page_token(DIRECT_BY_FUNCTION[function])
                self.last_key[deck] = code - 0x0F
                self.active_function[deck] = function
            elif notify:
                self.last_key[deck] = code - 0x0F
                self.active_function[deck] = function
            if prefix:
                self.direct_mode[deck] = page_token(DIRECT_BY_FUNCTION[function])
            if flip and self.on_fx is not None:
                self.on_fx(deck, code - 0x0F)
            if notify and self.on_mode is not None:
                self.on_mode(deck, code - 0x0F)
            if direct is not None and self.on_direct is not None:
                self.on_direct(deck, code >> 4, *direct, True)
            if lower_pad is not None and self.on_fx_pad is not None:
                self.on_fx_pad(deck, *lower_pad, True)
            if not enabled:
                return ()
            scroll = (self.scroll_display(deck, function)
                      if notify and (function in PAGE_PAIR or function in PAD_FX_FUNCTIONS) else ())
            return (*prefix, (*target, value), *scroll)
        target = self.held.pop(key, None)
        silent = key in self.silent_release
        self.silent_release.discard(key)
        if target is not None and self.on_fx_pad is not None and (place := fx_lower_place(*target)) is not None:
            self.on_fx_pad(*place, False)      # the effect that was pressed, whatever the key shows now
        if direct is not None and self.on_direct is not None and key not in self.held:
            self.on_direct(deck, code >> 4, *direct, False)
        return ((*target, 0),) if target is not None and not silent else ()

    def scroll_display(self, deck, function):
        """One Page Right / Page Left when the display of Rekordbox shows the other half of a group."""
        first = function if function in DISPLAY_SCROLL else PAGE_PAIR[function]
        if not self.scroll.get(first):
            return ()
        bottom = function in self.fx_lower[deck] if function in PAD_FX_FUNCTIONS else function != first
        if self.display[deck].get(first, False) == bottom:
            return ()
        self.display[deck][first] = bottom
        note = DISPLAY_SCROLL[first][2] + (0 if bottom else 1)
        early = self.flush_pages(deck)             # a release still waiting goes first
        self.pending.append((self.clock() + PAGE_HOLD_S, (DIRECT_STATUS[deck], note, 0)))
        return (*early, (DIRECT_STATUS[deck], note, 0x7F))

    def current_page(self, deck, function, now):
        """The page Rekordbox shows: from its own file; the bridge's count while the file cannot be up to date."""
        own = self.page[deck].get(function, PAGE_GUESS.get(function, 0))
        key = PAGE_SPECS[function].key
        told = self.page_file.page(key, deck) if self.page_file is not None else None
        if told is None:
            return own
        revision, page = told
        if (deck, function) in self.turned_at:
            sent_at, before = self.turned_at[deck, function]
            # Just turned, or the file has not moved since then although the page did: it is behind.
            if now - sent_at < SETTLE_S[key] or revision == before:
                return own
        return min(page, PAGE_SPECS[function].count - 1)

    def turn_page(self, deck, function):
        """One press of the key of an active, paged group. Returns the packets to send now; the rest is `pending`.

        Next page: Page Right. After the last page Rekordbox stays there (measured on the device, 22.12.2026), so the
        bridge goes back to page 1 with Page Left once per page (80 ms hold, 80 ms gap, like every page row)."""
        spec = PAGE_SPECS[function]
        now = self.clock()
        shared = function in SHARED_PAGE_FUNCTIONS      # one bank for both decks (Sampler): turning on one turns both
        old = page = self.current_page(deck, function, now)
        if page < spec.count - 1:
            steps, page = [False], page + 1
        else:
            steps, page = [True] * (spec.count - 1), 0
        busy_until = max(self.way_back_until) if shared else self.way_back_until[deck]
        if now < busy_until:
            # The way back to page 1 is still under way: this press follows it (nothing is cut short, nothing
            # overtakes), starting when its last step is done.
            start, early = busy_until, ()
        else:
            start, early = now, self.flush_pages(deck)    # nothing of an earlier turn is lost or reordered
        press, release = page_packets(deck, function, steps[0])
        if start > now:
            self.pending += [(start, press), (start + PAGE_HOLD_S, release)]
            press = None
        else:
            self.pending.append((start + PAGE_HOLD_S, release))
        for index, left in enumerate(steps[1:], 1):
            later_press, later_release = page_packets(deck, function, left)
            self.pending += [(start + index * PAGE_STEP_S, later_press),
                             (start + index * PAGE_STEP_S + PAGE_HOLD_S, later_release)]
        if len(steps) > 1:
            until = start + (len(steps) - 1) * PAGE_STEP_S + PAGE_HOLD_S + .08
            for each in ((0, 1) if shared else (deck,)):
                self.way_back_until[each] = until
        self.turned[function] = self.turned.get(function, 0) + page - old
        sent_at = start + (len(steps) - 1) * PAGE_STEP_S
        for each in ((0, 1) if shared else (deck,)):
            self.page[each][function] = page
            told = self.page_file.page(spec.key, each) if self.page_file is not None else None
            self.turned_at[each, function] = sent_at, None if told is None else told[0]
        if self.on_page is not None:
            self.on_page(deck, function, page)
        return (*early, *(() if press is None else (press,)))

    def flush_pages(self, deck):
        """The not yet sent page packets of a deck, in order (removed from `pending`)."""
        status = DIRECT_STATUS[deck]
        early = [packet for _when, packet in sorted(self.pending, key=lambda item: item[0]) if packet[0] == status]
        self.pending = [item for item in self.pending if item[1][0] != status]
        return early

    def poll(self, now):
        """The delayed page packets that are due, in order."""
        with self.lock:
            due = [packet for _when, packet in sorted((item for item in self.pending if item[0] <= now),
                                                      key=lambda item: item[0])]
            self.pending = [item for item in self.pending if item[0] > now]
        return due

    def next_deadline(self, now=None):
        with self.lock:
            return min((when for when, _packet in self.pending), default=None)

    def release(self):
        with self.lock:
            packets = [packet for _when, packet in sorted(self.pending, key=lambda item: item[0])
                       if not packet[2]]       # no release is ever lost; a press that was never sent is dropped
            self.pending = []
            self.way_back_until = [0., 0.]
            packets += [(*target, 0) for key, target in self.held.items()
                        if target is not None and key not in self.silent_release]
            self.held.clear()
            self.silent_release.clear()
        return packets


def fx_shift_echo(packet):
    """A report of the DDJ-SX port on "PADn_PadFx+Shift": the same effect 1 to 8 once more, never 9 to 16."""
    return packet[0] & 0x0F in (7, 8) and packet[1] < 0x80 and packet[1] & 0x78 in (0x18, 0x58)


class LowerEffects:
    """Lights of effects 9 to 16 (Pad FX): bright while the pad is held or Rekordbox reports the effect as running,
    else the weak stored color. The LEDs (96/97, note + 8 of the bank) come in function order."""

    def __init__(self, feedback):
        self.feedback = feedback
        self.held, self.running = set(), set()

    def show(self, place):
        deck, function, pad = place
        lit = place in self.held or place in self.running
        led = self.feedback.receive((0x97 + deck, BANKS[function].note_base + 8 + pad, 0x7F if lit else 0))
        return () if led is None else (led,)

    def pressed(self, deck, function, pad, down):
        place = deck, function, pad
        (self.held.add if down else self.held.discard)(place)
        return self.show(place)

    def receive(self, packet):
        """A report of Rekordbox; None: not an address of effects 9 to 16."""
        status, note, value = packet
        if (place := fx_lower_place(status, note)) is None:
            return None
        (self.running.add if value and status & 0xF0 == 0x90 else self.running.discard)(place)
        return self.show(place)

    def clear(self):
        """Nothing is held or running any more (Hercules unplugged, Rekordbox restarted)."""
        places = self.held | self.running
        self.held.clear()
        self.running.clear()
        return [led for place in sorted(places) for led in self.show(place)]


class PadFeedback:
    def __init__(self, palette=None, *, ui_hot_cues=()):
        self.palette = palette or {}
        self.ui_hot_cues = ui_hot_cues
        self.last = {}
        self.cue_midi_states = {}
        self.cue_colors = {}
        self.pad_midi_states = {}
        self.native_explicit = set()
        self.pad_colors = {}
        self.metadata_colors = {}
        self.metadata_revisions = {}
        self.track_generation = [0, 0]
        self.cue_off = set()
        self.deleted_metadata = {}
        self.deck_loaded = [False, False]
        self.rgb_only_banks = ()
        self.slicer_color = [None, None]
        self.loading = [False, False]
        # Hot Cue pads known only from the binary port (color not yet known).
        self.cue_unknown = set()
        self.cue_wait = {}
        self.cue_waited = set()
        self.held_cue_colors = {}
        self.cue_off_since = {}
        self.wait_for_cue_color = False
        self.clock = perf_counter
        # Pages of the old groups (Beat Jump, Sampler): after the bridge turned a page, Rekordbox's reports of
        # the earlier page are no truth any more. Until it reports a pad itself, the pad shows "assigned": weak,
        # bright while pressed. (deck, bank) -> page index the bridge believes.
        self.page_unsure = {}
        self.mode = [None, None]       # per deck: the bank Rekordbox itself is in (its last report), None = a direct group
        self.waiting = set()           # (deck, bank) of Slicer and Slicer Loop: on a key, but not switched on in Rekordbox

    def slicers_not_on(self):
        """The assignment changed: Slicer and Slicer Loop show "assigned" (weak) until Rekordbox really is in that mode.

        Rekordbox reports these pads only while the mode is on and hears nothing of a new assignment, so what is
        remembered is old (log of 24.12.2026, 173.05: dark until the key at 189.07). The bridge must not switch the mode
        on itself: Slicer Loop starts to loop at once (manual of Rekordbox: back to the beginning of the range)."""
        self.waiting = {(deck, bank) for deck in (0, 1) for bank in RGB_ONLY_BANKS if self.mode[deck] != bank}
        return [led for deck in (0, 1) for bank in RGB_ONLY_BANKS for led in self.refresh_bank(deck, bank)]

    def slicer_is_on(self, packet):
        """A report that proves the mode is on (its lamp, or a lit pad) ends the waiting; returns the lamps to send."""
        if not self.waiting or len(packet) != 3 or not packet[2]:
            return []
        status, note, _ = packet
        if status in (0x90, 0x91) and note in BANK_BY_SELECTOR:
            place = status - 0x90, BANK_BY_SELECTOR[note]
        elif status in (0x97, 0x98) and note < 0x80:
            place = status - 0x97, BANK_BY_BASE[note & 0x70]
        else:
            return []
        if place not in self.waiting:
            return []
        self.waiting.discard(place)
        return self.refresh_bank(*place)

    def set_page(self, deck, bank, page):
        """The bridge turned the page of an old group (Beat Jump, Sampler); returns the lamp packets to send.

        Sampler: the bank exists once in Rekordbox, both decks follow (log of 22.12.2026: every page change is
        reported for both decks). Rekordbox reports only what changed against what it reported before, so the
        remembered states stay true for every pad it does not mention: nothing is cleared, nothing is guessed, a
        report of Rekordbox always wins. Pads Rekordbox never reported stay "assigned" (weak).
        Beat Jump: the colors are fixed per pad (`BEAT_JUMP_COLORS`) on every page; only a stale "pressed" goes."""
        if bank == SAMPLER_BANK:
            leds = []
            for each in (0, 1):
                self.page_unsure[(each, bank)] = page
                leds += self.refresh_bank(each, bank)
            return leds
        if bank != BEAT_JUMP_BANK:
            return []
        self.page_unsure[(deck, bank)] = page
        for note in range(bank * 16, bank * 16 + 16):
            address = (0x96 + deck, note)
            self.pad_midi_states.pop(address, None)
            self.native_explicit.discard(address)
            self.pad_colors.pop(address, None)
            self.metadata_colors.pop(address, None)
            self.metadata_revisions.pop(address, None)
        return self.refresh_bank(deck, bank)

    def learn_slicer_color(self, address, color):
        """Remember the slicer color of a deck; True if it changed."""
        deck, (bank, offset) = address[0] - 0x96, divmod(address[1] & 0x7F, 16)
        if (bank != SLICER_BANK or offset > 7 or not color or color == SLICER_HIGHLIGHT
                or self.slicer_color[deck] == color):
            return False
        self.slicer_color[deck] = color
        return True

    def begin_load(self, deck):
        """A track load starts: hide the track banks but keep Rekordbox's last reported state.

        Rekordbox sends only the pads that changed against its previous state, so
        the remembered colors are the truth for every pad it does not mention.
        Only the stored library colors and the delete guards belong to the old track.
        """
        self.loading[deck] = True
        self.track_generation[deck] += 1
        channel = 0x96 + deck
        for note in range(16):
            address = channel, note
            self.metadata_colors.pop(address, None)
            self.metadata_revisions.pop(address, None)
            self.deleted_metadata.pop(address, None)
            self.cue_off.discard(address)
        return [led for bank in TRACK_BANKS for led in self.refresh_bank(deck, bank)]

    def end_load(self, deck):
        """The load is complete: show the full remembered state of the track banks."""
        self.loading[deck] = False
        return [led for bank in TRACK_BANKS for led in self.refresh_bank(deck, bank)]

    def hold_cue_color(self, address, color):
        """A cue color for a deleted pad: an echo of the old cue is dropped, a new one held."""
        now = self.clock()
        if now - self.cue_off_since.get(address, -1e9) > STRAY_CUE_COLOR_S:
            self.held_cue_colors[address] = color, now

    def poll(self, now):
        """Show the stored or neutral color of Hot Cue pads whose real color never came."""
        due = [address for address, deadline in self.cue_wait.items() if deadline <= now]
        leds = []
        for address in due:
            del self.cue_wait[address]
            self.cue_waited.add(address)
            if (led := self.refresh(address)) is not None:
                leds.append(led)
        return leds

    def next_deadline(self):
        return min(self.cue_wait.values(), default=None)

    def refresh(self, address):
        """Send the current color if it differs; never a first-time off."""
        color = self.pad_color(address)
        if address not in self.last and not color:
            return None
        return self.changed(address, color)

    def refresh_bank(self, deck, bank):
        return [led for note in range(bank * 16, bank * 16 + 16)
                if (led := self.refresh((0x96 + deck, note))) is not None]

    def clear_banks(self, deck, banks):
        """Discard both sources and both SHIFT layers of those pad banks."""
        cleared = []
        for bank in banks:
            if bank == 0:
                self.track_generation[deck] += 1
            for note in range(bank * 16, bank * 16 + 16):
                address = (0x96 + deck, note)
                self.pad_midi_states.pop(address, None)
                self.native_explicit.discard(address)
                self.pad_colors.pop(address, None)
                self.metadata_colors.pop(address, None)
                self.metadata_revisions.pop(address, None)
                self.cue_unknown.discard(address)
                self.cue_wait.pop(address, None)
                self.cue_waited.discard(address)
                self.held_cue_colors.pop(address, None)
                self.cue_off.discard(address)
                self.deleted_metadata.pop(address, None)
                if bank == 0:
                    self.cue_midi_states.pop(address, None)
                    self.cue_colors.pop((address[0], note & 7), None)
                if (led := self.refresh(address)) is not None:
                    cleared.append(led)
        return cleared

    def set_pad_color(self, address, color):
        """Apply an explicit RGB-source value, or resume native binary feedback."""
        if color is None:
            self.pad_colors.pop(address, None)
        else:
            self.pad_colors[address] = color
            self.cue_wait.pop(address, None)
        return self.refresh(address)

    def pad_color(self, address):
        bank, offset = divmod(address[1] & 0x7F, 16)
        if bank in TRACK_BANKS and self.loading[address[0] - 0x96]:
            return 0
        if self.waiting and offset < 8 and (address[0] - 0x96, bank) in self.waiting:
            deck = address[0] - 0x96
            return dim_color(self.slicer_color[deck] or SLICER_COLOR) if self.deck_loaded[deck] else 0
        state = self.pad_midi_states.get(address, 0)
        if state and address not in self.native_explicit:
            state = self.metadata_colors.get(address, state)
        color = self.pad_colors.get(address, state)
        if (self.wait_for_cue_color and bank == 0 and address in self.cue_unknown
                and address not in self.pad_colors and address not in self.metadata_colors
                and address not in self.native_explicit):
            # Only "pad occupied" is known: the real color follows within milliseconds.
            # Never guess red; after a short wait show a neutral color.
            if address in self.cue_waited:
                return UNKNOWN_CUE_COLOR
            self.cue_wait.setdefault(address, self.clock() + HOT_CUE_COLOR_WAIT_S)
            return 0
        if (bank == SAMPLER_BANK and (address[0] - 0x96, bank) in self.page_unsure
                and not (state or address in self.pad_colors or address in self.pad_midi_states)):
            # The bridge turned the page and Rekordbox never reported this pad: assigned, weak (never a guessed
            # color). What Rekordbox reported, even "off", is shown as reported.
            return dim_color(BANKS[bank].color)
        if bank in DIM_BANKS:
            if color:
                # Explicit RGB values are used as sent; stored colors become bright.
                return color if address in self.pad_colors else bright_color(color)
            stored = self.metadata_colors.get(address)
            return dim_color(stored) if stored else 0
        if (bank == SLICER_BANK and offset < 8 and self.deck_loaded[address[0] - 0x96]
                and self.slicer_color[address[0] - 0x96]):
            return color or dim_color(self.slicer_color[address[0] - 0x96])
        if bank == BEAT_JUMP_BANK and self.deck_loaded[address[0] - 0x96]:
            bright = BEAT_JUMP_COLORS[offset & 7]
            pressed = self.pad_midi_states.get(address) or self.pad_colors.get(address)
            return bright if pressed else dim_color(bright)
        return color

    def set_metadata_colors(self, deck, bank, colors, revisions=None):
        """Use stored colors only where the native MIDI state says a pad is on."""
        changes = []
        revisions = revisions or {}
        for offset in range(16):
            address = (0x96 + deck, bank * 16 + offset)
            if address in self.deleted_metadata:
                # The stored database can lag a native delete notification.
                # Wait until that slot's stored value changes or disappears.
                if offset in colors and (colors[offset], revisions.get(offset)) == self.deleted_metadata[address]:
                    continue
                self.deleted_metadata.pop(address, None)
            if offset in colors:
                self.metadata_colors[address] = colors[offset]
                self.metadata_revisions[address] = revisions.get(offset)
            else:
                self.metadata_colors.pop(address, None)
                self.metadata_revisions.pop(address, None)
            if address in self.last or bank in DIM_BANKS:
                if (led := self.refresh(address)) is not None:
                    changes.append(led)
        return changes

    def clear_hot_cues(self, deck):
        self.track_generation[deck] += 1
        channel = 0x96 + deck
        for pad in range(8):
            self.cue_colors.pop((channel, pad), None)
        cleared = []
        for note in range(16):
            address = channel, note
            self.cue_midi_states.pop(address, None)
            self.pad_midi_states.pop(address, None)
            self.native_explicit.discard(address)
            self.metadata_colors.pop(address, None)
            self.metadata_revisions.pop(address, None)
            self.pad_colors.pop(address, None)
            self.cue_off.discard(address)
            self.cue_unknown.discard(address)
            self.cue_wait.pop(address, None)
            self.cue_waited.discard(address)
            self.held_cue_colors.pop(address, None)
            self.deleted_metadata.pop(address, None)
            if self.last.get(address):
                cleared.append(self.changed(address, 0))
        return cleared

    def set_hot_cue_color(self, deck, pad, color):
        channel = 0x96 + deck
        key = channel, pad
        if color is None:
            self.cue_colors.pop(key, None)
        else:
            self.cue_colors[key] = color
        result = []
        for note in (pad, pad + 8):
            address = channel, note
            value = self.cue_colors.get(key, self.cue_midi_states.get(address, 0))
            if (led := self.changed(address, value)) is not None:
                result.append(led)
        return result

    def changed(self, address, color):
        if self.last.get(address) == color:
            return None
        self.last[address] = color
        return (*address, color)

    def receive(self, packet):
        if len(packet) != 3:
            return None
        status, note, value = packet
        kind, channel = status & 0xF0, status & 15
        if kind not in (0x80, 0x90) or value > 0x7F or note > 0x7F:
            return None
        if kind == 0x80:
            value = 0
        if channel in (7, 8):
            bank = BANK_BY_BASE[note & 0x70]
            if bank == 0 and channel - 7 in self.ui_hot_cues:
                return None
            address = (0x96 + channel - 7, bank * 16 + (note & 15))
            if value == 0x7F and bank in self.rgb_only_banks:
                return None
            if not value:
                color = 0
            elif value in self.palette:
                color = self.palette[value]
            elif value == 0x7F:
                color = BANKS[bank].color
            else:
                return None
            if value not in (0, 127):
                self.native_explicit.add(address)
            else:
                self.native_explicit.discard(address)
            if bank == 0:
                self.cue_wait.pop(address, None)
                self.cue_waited.discard(address)
                if value == 0x7F and (address[0], note & 7) not in self.cue_colors:
                    self.cue_unknown.add(address)
                else:
                    self.cue_unknown.discard(address)
                if not value and self.cue_midi_states.get(address):
                    # The saved SX logs show this falling edge for a deleted
                    # cue, including a separate shifted output. Clear any
                    # older RGB and library metadata immediately.
                    self.cue_off.add(address)
                    self.cue_off_since[address] = self.clock()
                    self.pad_colors.pop(address, None)
                    if address in self.metadata_colors:
                        self.deleted_metadata[address] = (self.metadata_colors.pop(address),
                                                          self.metadata_revisions.pop(address, None))
                elif value:
                    self.cue_off.discard(address)
                    held = self.held_cue_colors.pop(address, None)
                    if held is not None and self.clock() - held[1] <= HELD_CUE_COLOR_S:
                        self.pad_colors[address] = held[0]
                if not value:
                    self.held_cue_colors.pop(address, None)
                self.cue_midi_states[address] = color
                color = self.cue_colors.get((address[0], note & 7), color)
            self.pad_midi_states[address] = color
            color = self.pad_color(address)
            if not color and address not in self.last:
                return None  # Nothing lit yet, nothing to switch off (also: color still unknown).
        elif channel in (0, 1) and note in BANK_BY_SELECTOR and value in (0, 0x7F):
            address = (0x91 + channel, 0x0F + BANK_BY_SELECTOR[note])
            color = value
            if value:
                self.mode[channel] = BANK_BY_SELECTOR[note]
        else:
            return None
        return self.changed(address, color)
