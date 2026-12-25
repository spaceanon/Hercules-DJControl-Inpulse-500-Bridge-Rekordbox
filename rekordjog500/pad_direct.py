"""Pad groups that do not use the DDJ-SX banks: Rekordbox gets them through the "Inpulse 500 Bridge Rekordbox" port.

The DDJ-SX profile of Rekordbox 7.2.14 has only eight pad banks. The other groups go over the bridge's own
Rekordbox profile (`mappings/Inpulse 500 Bridge Rekordbox.midi.csv`). **Rule for the names (device finding 20.12.2026):**
a row's function is its name in column 1, column 2 stays empty, exactly as Rekordbox saves a row made with ADD +
LEARN; invented names or names only in column 2 do nothing. The names come from the ADD list of the MIDI window
(`<COMMAND ... csvname=...>` in rekordbox.exe, read only), table with certainty: docs/PAD_GRUPPEN_QUELLEN.md.

* Groups with a mode (Beat Loop, Keyboard, Key Shift, Stems, Active Censor): the mode key sends the mode
  button row (Rekordbox switches the pad page on screen), the pads send `PADn_<Group>` rows. Before a pad
  press the bridge sends the mode row once if it did not do so since the deck left the old groups.
* Memory Cue has no mode: four buttons.

Wire addresses on the port: status 9C (deck 1) / 9F (deck 2), notes below. No other row of the profile uses
status 9C or 9F. Rows have an output too (same address): what Rekordbox sends back there steers the pad lights
(`DirectLights.reported`); without any report the bridge shows used pads weak, pressed bright, unused dark.
"""

from dataclasses import dataclass

from .pad_colors import WEAK_OF

DIRECT_FIRST = 8                 # function index of the first direct group (pad_mapping.BANKS has 0-7)
DIRECT_STATUS = (0x9C, 0x9F)     # input status per deck on the Hercules port
MODE_NOTE = 0x60                 # + index of the group: the mode button of a group with a mode
ROW_FIELDS = 15
FEEDBACK_STATUS = (0x8C, 0x9C, 0x8F, 0x9F)

# How sure the function names of a group are (report and docs/PAD_GRUPPEN_QUELLEN.md):
#   device  = row saved by Rekordbox itself on the device (20.12.2026)
#   program = name read from the ADD list that sits in rekordbox.exe (csvname), not yet tried on the device
#   derived = taken from a pattern that is proven for other numbers
#   unsure  = derived, and a LEARN attempt on the device failed (Stems): kept apart from everything else
DEVICE, PROGRAM, DERIVED, UNSURE = "device", "program", "derived", "unsure"


@dataclass(frozen=True)
class DirectPad:
    name: str           # row name in the profile = the Rekordbox function (column 2 stays empty)
    label: str          # what the pad does (German, for the window and the guide)
    color: int          # bright Hercules color code (WEAK_OF knows its weak step)
    kind: str = "DdjSxPad"      # row type as Rekordbox saves it ("Pad" is rewritten to "DdjSxPad")
    global_: bool = False       # Rekordbox function without a deck: one address in the input column
    press_only: bool = False    # only the press is sent, never the release (delete)
    certainty: str = PROGRAM

    @property
    def function(self):
        return self.name


@dataclass(frozen=True)
class DirectGroup:
    key: str
    label: str
    index: int                       # position in DIRECT_GROUPS
    normal: tuple                    # eight DirectPad or None
    shift: tuple                     # eight DirectPad or None (the SHIFT layer of the pads)
    mode_name: str | None = None     # name of the mode row (Rekordbox switches the pad page), None: no mode
    mode_certainty: str = PROGRAM
    source: str = ""
    unsure: bool = False             # kept apart: missing or failing rows must not touch other groups
    shares: str | None = None        # key of the group whose mode row and pad notes this group uses (Beat Loop 2)
    page_right: DirectPad | None = None   # press of the mode key of an active group: next page
    page_left: DirectPad | None = None    # back to the first page after the last one (when the bridge has to)
    profile: tuple = ()              # (SHIFT layer, DirectPad) in the order of the profile rows, when the pads lie differently
    listed: bool = True              # False: no entry of the list, only reached as the second page of a key (Hot Cue I-P)
    hot_cue_page: bool = False       # no mode row of its own: Rekordbox must show the HOT CUE page (Memory Cue)

    @property
    def function(self):
        return DIRECT_FIRST + self.index

    @property
    def slot(self):
        return self.mode_name is not None

    @property
    def shift_shows_normal(self):
        """Holding SHIFT leaves the pad lights alone (the user, 23.12.2026): only the mode key changes the color."""
        return self.key in ("beat_loop", "beat_loop_2")


def slot_group(key, label, name, color, source, index, device_pad, *, mode_certainty=DEVICE, pages=False,
               color_2=None):
    """Beat Loop, Keyboard, Key Shift: 16 pads = 8 pads + the same 8 with SHIFT (PAD9 ... PAD16, in `color_2`)."""
    def layer(offset):
        return tuple(DirectPad(f"PAD{offset + pad + 1}_{name}", f"Pad {offset + pad + 1}",
                               color_2 if offset and color_2 is not None else color,
                               certainty=DEVICE if offset + pad + 1 == device_pad else DERIVED)
                     for pad in range(8))
    right = DirectPad(f"Parameter1Right_{name}", "Seite weiter", color, certainty=PROGRAM) if pages else None
    left = DirectPad(f"Parameter1Left_{name}", "Seite zurück", color, certainty=PROGRAM) if pages else None
    return DirectGroup(key, label, index, layer(0), layer(8), name, mode_certainty, source,
                       page_right=right, page_left=left)


def single_group(key, label, normal, shift, source, index, *, mode_name=None, unsure=False, hot_cue_page=False):
    def padded(pads):
        return tuple(pads) + (None,) * (8 - len(pads))
    return DirectGroup(key, label, index, padded(normal), padded(shift if shift is not None else normal),
                       mode_name, PROGRAM, source, unsure, hot_cue_page=hot_cue_page)


def build():
    # Stems: one color per column as in Rekordbox (the user's order, 23.12.2026): green, red, pink, blue violet.
    # The rows of the profile keep their old order and notes (no new import).
    parts = {"Vocal": ("Vocals", 0x1C), "Inst": ("Instrumente", 0x60), "Bass": ("Bass", 0x63), "Drums": ("Drums", 0x2B)}
    stem = {part: DirectPad(f"ActivePart{part}", f"{label} ein/aus", color, certainty=DEVICE)
            for part, (label, color) in parts.items()}
    stem_fx = {part: DirectPad(f"FXPartSelect{part}On", f"Effekt auf {label}", color, global_=True)
               for part, (label, color) in parts.items()}
    old_order = ("Vocal", "Inst", "Drums", "Bass")
    # Short loops (PAD1-8) green, long loops (PAD9-16) blue: with one color the turned page could not be seen on the
    # device (user, 23.12.2026), and the display of Rekordbox does not scroll along.
    beat_loop = slot_group("beat_loop", "Beat Loop 1", "BeatLoop", 0x1C, "Geraet: BeatLoop, PAD4_BeatLoop", 0, 4,
                           color_2=0x03)
    return (
        beat_loop,
        slot_group("keyboard", "Keyboard", "Keyboard", 0x03, "Geraet: Keyboard, PAD5_Keyboard", 1, 5, pages=True),
        slot_group("key_shift", "Key Shift", "KeyShift", 0x63, "Geraet: KeyShift, PAD6_KeyShift", 2, 6, pages=True),
        # Pads 1-4 the parts, 5-8 the effect on them; with SHIFT all eight pads are the effect row.
        DirectGroup("stems", "Stems", 3, (*stem.values(), *stem_fx.values()), (*stem_fx.values(), *stem_fx.values()),
                    "Stems", DEVICE, "ADD-Liste STEMS in rekordbox.exe", unsure=True,
                    profile=(*((0, stem[part]) for part in old_order), *((1, stem_fx[part]) for part in old_order))),
        single_group(
            "memory_cue", "Memory Cue",
            (DirectPad("Parameter1Left_HotCue", "vorheriger Memory Cue", 0x7C, "Button"),
             DirectPad("Parameter1Right_HotCue", "nächster Memory Cue", 0x7C, "Button"),
             DirectPad("Memory", "Memory Cue setzen", 0x1C, "Button"),
             DirectPad("Delete", "Memory Cue löschen", 0x60, "Button", press_only=True)),
            None, "ADD-Liste MemoryCue in rekordbox.exe", 4, hot_cue_page=True),
        single_group(
            "active_censor", "Active Censor",
            tuple(DirectPad(f"PAD{n}_ActiveCensor", f"Effekt {n}", 0x60) for n in range(1, 9)),
            None, "ADD-Liste ActiveCensor in rekordbox.exe", 5, mode_name="ActiveCensor"),
        # Beat Loop 2 (Phase 32): the same 16 pads and the same rows, the layers swapped: PAD9-16 without SHIFT.
        DirectGroup("beat_loop_2", "Beat Loop 2", 6, beat_loop.shift, beat_loop.normal, beat_loop.mode_name,
                    beat_loop.mode_certainty, "wie Beat Loop 1, Ebenen vertauscht", shares="beat_loop"),
        # Hot Cue I to P (Phase 46): page 2 of the HOT CUE key, no entry of its own. SHIFT deletes I to P only.
        # DdjSx2Pad: the row type with which Rekordbox reports the color of A to H. Lights: hot_cue_pages.py.
        DirectGroup("hot_cue_2", "Hot Cue I-P", 7,
                    tuple(DirectPad(f"PAD{n}_HotCue", f"Pad {n}", 0x60, "DdjSx2Pad") for n in range(9, 17)),
                    tuple(DirectPad(f"PAD{n}_HotCue+Shift", f"Pad {n}", 0x60, "DdjSx2Pad") for n in range(9, 17)),
                    source="ADD-Liste HotCue in rekordbox.exe", listed=False, hot_cue_page=True),
    )


DIRECT_GROUPS = build()
DIRECT_BY_FUNCTION = {group.function: group for group in DIRECT_GROUPS}
DIRECT_BY_KEY = {group.key: group for group in DIRECT_GROUPS}
FUNCTION_COUNT = DIRECT_FIRST + len(DIRECT_GROUPS)

# Two entries of the list that one key turns between with "Durchwechseln" (page 1 = the function of the entry, page 2 =
# its partner), like the paged groups: Beat Loop 1/2 (the short and the long loops, the same rows), Hot Cue A-H/I-P.
# Pad FX 1 and 2 are NOT a pair (user, 24.12.2026): each key only turns inside its own group, PadCommands.fx_lower.
PAGE_PAIR = {DIRECT_BY_KEY["beat_loop"].function: DIRECT_BY_KEY["beat_loop_2"].function,
             DIRECT_BY_KEY["beat_loop_2"].function: DIRECT_BY_KEY["beat_loop"].function,
             0: DIRECT_BY_KEY["hot_cue_2"].function, DIRECT_BY_KEY["hot_cue_2"].function: 0}      # Hot Cue A-H / I-P


def effective_functions(assignment, flipped):
    """The eight functions of the device banks, the pairs swapped on the flipped banks (a set of banks)."""
    return tuple(PAGE_PAIR.get(function, function) if bank in flipped else function
                 for bank, function in enumerate(assignment.device_bank_function))


# Not built (reason in docs/PAD_GRUPPEN_QUELLEN.md): shown in the report, never offered.
NOT_POSSIBLE = {
    "Seq. Call": "Nicht gebaut, nicht angefragt: Die Namen (SequenceCall, PADn_SequenceCall) stehen in der ADD-Liste, "
                 "setzen aber aufgezeichnete Sequenzen und die Sequencer-Tasten voraus.",
}


def owner(group):
    """The group that owns the rows and notes of `group` (itself unless it shares them)."""
    return DIRECT_BY_KEY[group.shares] if group.shares else group


def allocate(group):
    """{(layer, pad): note} and {name: note} for one group (the same function shares one note)."""
    if group.shares:
        by_name = allocate(owner(group))[1]
        return {(layer, pad): by_name[entry.name]
                for layer, pads in enumerate((group.normal, group.shift))
                for pad, entry in enumerate(pads) if entry is not None}, by_name
    notes, by_name = {}, {}
    base = group.index * 16
    for _, entry in group.profile:
        by_name[entry.name] = base + len(by_name)
    for layer, pads in enumerate((group.normal, group.shift)):
        for pad, entry in enumerate(pads):
            if entry is None:
                continue
            if entry.name not in by_name:
                by_name[entry.name] = base + len(by_name)
            notes[layer, pad] = by_name[entry.name]
    return notes, by_name


WIRE = {group.function: allocate(group)[0] for group in DIRECT_GROUPS}


def pad_note(function, layer, pad):
    """The wire note of a pad of a direct group, or None when that pad does nothing."""
    return WIRE[function].get((layer, pad))


def pad_entry(function, layer, pad):
    group = DIRECT_BY_FUNCTION[function]
    return (group.shift if layer else group.normal)[pad]


def pad_status(function, layer, pad, deck):
    """The wire status of a pad: functions without a deck always use the deck 1 address."""
    entry = pad_entry(function, layer, pad)
    return DIRECT_STATUS[0] if entry is not None and entry.global_ else DIRECT_STATUS[deck]


HOT_CUE_PAGE = "HOTCUE"      # what the bridge remembers per deck while Rekordbox shows the HOT CUE page for Memory Cue


def page_token(group):
    """Which page of Rekordbox the group needs: its mode row name, "HOTCUE" for Memory Cue, else None."""
    return group.mode_name or (HOT_CUE_PAGE if group.hot_cue_page else None)


def mode_note(group):
    return MODE_NOTE + owner(group).index if group.mode_name else None


PAGE_NOTE = 0x66     # + 2 per paged function: right, left

# How many pages a paged group has in Rekordbox 7.2.14: counted by the user on the device (22.12.2026, Beat Jump
# 23.12.2026), not read from the program. Which page is shown: page_file.py (Beat Jump, Sampler), else the bridge's own
# count, which does not see a page turned with the mouse. After the last page Rekordbox does not go back to page 1 by
# itself (checked with Key Shift), so the bridge goes back with Page Left.
PAGE_COUNT = {"keyboard": 5, "key_shift": 4, "beat_jump": 9, "sampler": 4}
BEAT_JUMP_FUNCTION, SAMPLER_FUNCTION_INDEX = 7, 3      # pad_mapping.BANKS order (old groups, DDJ-SX banks)


@dataclass(frozen=True)
class PageSpec:
    """The page rows of one paged function: Page Right / Page Left (Rekordbox names from the ADD list)."""
    function: int
    key: str
    label: str
    right: DirectPad
    left: DirectPad
    count: int
    note: int                      # wire note of Page Right, Page Left is note + 1


def _pages():
    specs = []
    for group in DIRECT_GROUPS:
        if group.page_right is not None:
            specs.append((group.function, group.key, group.label, group.page_right, group.page_left))
    # Old banks (DDJ-SX): the names exist in the ADD list too: BeatJump Page Right/Left, Sampler Bank Up/Down.
    for function, key, label, name, color in ((BEAT_JUMP_FUNCTION, "beat_jump", "Beat Jump", "BeatJump", 0x7F),
                                              (SAMPLER_FUNCTION_INDEX, "sampler", "Sampler", "Sampler", 0x63)):
        specs.append((function, key, label,
                      DirectPad(f"Parameter1Right_{name}", "Seite weiter", color, "Button"),
                      DirectPad(f"Parameter1Left_{name}", "Seite zurück", color, "Button")))
    return {function: PageSpec(function, key, label, right, left, PAGE_COUNT[key], PAGE_NOTE + 2 * index)
            for index, (function, key, label, right, left) in enumerate(specs)}


PAGE_SPECS = _pages()

# Scroll the display of Rekordbox along when a key turns to the lower half of its group (Hot Cue and Beat Loop: works on
# the device, 24.12.2026; Pad FX: Phase 49). {function: (Page Right, Page Left, wire note of Page Right, name)}; Page Left
# is note + 1. The names stand in rekordbox.exe (7.2.14 and 7.3.0) next to the pad panels, but NOT in the ADD list.
# Never Parameter1Right/Left_HotCue here: that is the Memory Cue call, the track would jump.
# Switch: setting `scroll_display` -> PadCommands.scroll.
DISPLAY_SCROLL = {DIRECT_BY_KEY["beat_loop"].function: ("PageRight_BeatLoop", "PageLeft_BeatLoop", 0x44, "Beat Loop"),
                  0: ("PageRight_HotCue", "PageLeft_HotCue", 0x46, "Hot Cue"),
                  1: ("PageRight_PadFx1", "PageLeft_PadFx1", 0x48, "Pad FX 1"),
                  5: ("PageRight_PadFx2", "PageLeft_PadFx2", 0x4A, "Pad FX 2")}


# Effects 9 to 16 of Pad FX 1 and 2: functions of their own, PAD9 to PAD16 (ADD list of 7.2.14 and 7.3.0, factory files
# of the FLX4 and others). The DDJ-SX port cannot reach them: note + 8 there is "PADn+Shift", for Rekordbox the SAME
# effect 1 to 8 (it answers with both notes; log rekordjog-20261224-084300, 24.12.2026).
# {function: wire note of PAD9}; the notes are the free halves of the Stems and Active Censor banks.
FX_LOWER_NOTE = {1: 0x38, 5: 0x58}
FX_NAMES = {1: ("PadFx1", "Pad FX 1"), 5: ("PadFx2", "Pad FX 2")}


@dataclass(frozen=True)
class RowGroup:
    label: str


FX_LOWER_GROUP = RowGroup("Pad FX 9-16")      # name of these rows in the messages of the profile check


def fx_lower_target(deck, function, pad):
    """(status, note) of effect 9 + pad of a Pad FX group."""
    return DIRECT_STATUS[deck], FX_LOWER_NOTE[function] + pad


def fx_lower_place(status, note):
    """(deck, function, pad) of a report on such an address, else None."""
    if status | 0x10 in DIRECT_STATUS:
        for function, first in FX_LOWER_NOTE.items():
            if first <= note < first + 8:
                return DIRECT_STATUS.index(status | 0x10), function, note - first
    return None


def fx_lower_rows():
    return [_row(f"PAD{pad + 9}_{name}", "DdjSxPad", FX_LOWER_NOTE[function] + pad, f"RekordJog: {label} Pad {pad + 9}")
            for function, (name, label) in FX_NAMES.items() for pad in range(8)]


def scroll_rows():
    """The profile rows for scrolling (not demanded by the profile check: without them only the display stays)."""
    return [_row(name, "Button", note + side, f"RekordJog: display of {label} {where}")
            for right, left, note, label in DISPLAY_SCROLL.values()
            for side, (name, where) in enumerate(((right, "down"), (left, "up")))]


PAGE_STEP_S = .16      # between two page presses of one sequence (press, 80 ms hold, 80 ms gap)


def page_notes(group):
    """(right, left) wire notes of the page rows of a direct group with pages, else None."""
    spec = PAGE_SPECS.get(group.function) if group.page_right is not None else None
    return None if spec is None else (spec.note, spec.note + 1)


def page_packets(deck, function, left=False):
    """Press and release of a page row of a paged function: Page Right, or Page Left."""
    spec = PAGE_SPECS.get(function)
    if spec is None:
        return ()
    note = spec.note + (1 if left else 0)
    return ((DIRECT_STATUS[deck], note, 0x7F), (DIRECT_STATUS[deck], note, 0))


def _address(status, note):
    return f"{status:02X}{note:02X}"


def _row(name, kind, note, comment, *, global_=False):
    """One profile row as Rekordbox itself saves a learned row: function in column 1, column 2 empty,
    the address in the deck columns (or in the input column for functions without a deck), same on output."""
    fields = [name, "", kind] + [""] * 12
    if global_:
        fields[3] = fields[8] = _address(DIRECT_STATUS[0], note)
    else:
        for deck, status in enumerate(DIRECT_STATUS):
            fields[4 + deck] = fields[9 + deck] = _address(status, note)
    fields[13] = "Fast;"
    fields[14] = _ascii(_english(comment))
    assert len(fields) == ROW_FIELDS
    return fields


def group_rows(group):
    """The profile rows of one group: the mode row first, then each distinct function once."""
    if group.shares:
        return []                      # Beat Loop 2 uses the rows of Beat Loop 1
    _, by_name = allocate(group)
    rows = []
    if group.mode_name:
        rows.append(_row(group.mode_name, "Button", mode_note(group), f"RekordJog: {group.label.removesuffix(' 1')} Modus"))
    done = set()
    for layer, entry in group.profile or [(layer, entry) for layer, pads in enumerate((group.normal, group.shift))
                                          for entry in pads]:
        if entry is None or entry.name in done:
            continue
        done.add(entry.name)
        where = f"{entry.label}" + (" (SHIFT)" if layer else "")
        rows.append(_row(entry.name, entry.kind, by_name[entry.name], f"RekordJog: {group.label.removesuffix(' 1')} {where}",
                         global_=entry.global_))
    return rows


def names_of(group):
    """All row names of a group (mode, pads, pages)."""
    pads = [entry.name for entry in group.normal + group.shift + (group.page_right, group.page_left) if entry]
    return ([group.mode_name] if group.mode_name else []) + pads


def group_of_name(name):
    """The group a profile row name belongs to (None for other rows); shared rows belong to the owner."""
    for group in DIRECT_GROUPS:
        if not group.shares and name in names_of(group):
            return group
    return None


def csv_rows(*, unsure=True):
    """The profile rows of the direct groups in a fixed order; the unsure group (Stems) always last."""
    rows = []
    for group in sorted(DIRECT_GROUPS, key=lambda g: (g.unsure, g.index)):
        if group.listed and (unsure or not group.unsure):
            rows += group_rows(group)
    # The page rows come last, in the order of PAGE_SPECS (Keyboard, Key Shift: Phase 32; Beat Jump, Sampler: later):
    # everything above stays as it was.
    for spec in PAGE_SPECS.values():
        for entry, note in zip((spec.right, spec.left), (spec.note, spec.note + 1)):
            rows.append(_row(entry.name, entry.kind, note, f"RekordJog: {spec.label} {entry.label}"))
    for group in DIRECT_GROUPS:                # Hot Cue I to P (Phase 46)
        if not group.listed:
            rows += group_rows(group)
    return rows + fx_lower_rows()              # effects 9 to 16 of Pad FX 1 and 2 (0.9.13)


COMMENT_ENGLISH = (("vorheriger Memory Cue", "previous Memory Cue"), ("naechster Memory Cue", "next Memory Cue"),
                   ("nächster Memory Cue", "next Memory Cue"), ("Memory Cue setzen", "set Memory Cue"),
                   ("Memory Cue löschen", "delete Memory Cue"), ("Effekt auf Instrumente", "effect on Instruments"),
                   ("Effekt auf", "effect on"), ("Instrumente ein/aus", "Instruments on/off"), ("ein/aus", "on/off"),
                   ("Effekt ", "Effect "), (" Modus", " mode"), ("Seite weiter", "page right"),
                   ("Seite zurück", "page left"), ("Seite zurueck", "page left"))


def _english(text):
    """The comments in the profile file are English (like all logs); the labels stay German for the window."""
    for old, new in COMMENT_ENGLISH:
        text = text.replace(old, new)
    return text


def _ascii(text):
    for old, new in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(old, new)
    return text


def csv_text():
    """The rows as CSV text with CRLF line ends (what is appended to the profile file)."""
    import csv
    import io

    stream = io.StringIO()
    csv.writer(stream, lineterminator="\r\n").writerows(csv_rows() + scroll_rows())
    return stream.getvalue()


def required_bindings(*, unsure=False):
    """(name casefolded, type, 'IN'/'OUT', deck, address) for mapping_check; the unsure group only on request."""
    bindings = []
    for row in csv_rows(unsure=unsure):
        for direction, columns in (("IN", row[3:8]), ("OUT", row[8:13])):
            base, *decks = columns
            if base:
                bindings.append((row[0].casefold(), row[2], direction, 0, base))
            for deck, address in enumerate(decks, 1):
                if address:
                    bindings.append((row[0].casefold(), row[2], direction, deck, address))
    return bindings


def weak_color(code):
    return WEAK_OF.get(code, code)


GLOBAL_NOTES = {pad_note(group.function, layer, pad) for group in DIRECT_GROUPS
                for layer, pads in enumerate((group.normal, group.shift))
                for pad, entry in enumerate(pads) if entry is not None and entry.global_}


class DirectLights:
    """The lights of the direct groups: used pads weak, pressed bright, unused dark.

    Rekordbox reports on the output of each row (same address): a value above 0 means on (bright), 0 means
    off (weak, the pad is still assigned). `send(led)` takes a device-order LED packet (status 96/97,
    note = 16 * device bank + pad, + 8 on the SHIFT layer, color).
    """

    PAD_STATUS = (0x96, 0x97)

    def __init__(self, send):
        self.send = send
        # (deck, wire note) -> True while Rekordbox reports "on". Also for groups on no key now: Rekordbox reports only
        # changes, so a group that gets a key later has to know what was said before.
        self.state = {}
        self.down = set()          # (deck, bank, layer, pad) held
        self.flipped = [set(), set()]   # per deck: device banks showing the other of a pair (shared with PadCommands)

    def level(self, key, entry, note):
        return entry.color if key in self.down or self.state.get((key[0], note)) else weak_color(entry.color)

    def pad_color(self, deck, bank, group, layer, pad):
        """The color of a pad LED of the device (layer 1: what it shows while SHIFT is held)."""
        shown = 0 if group.shift_shows_normal else layer
        entry = (group.shift if shown else group.normal)[pad]
        if entry is None:
            return 0
        if group.shift_shows_normal and (deck, bank, 1 - layer, pad) in self.down:
            return entry.color                     # pressed with or without SHIFT: both layers show it
        return self.level((deck, bank, layer, pad), entry, pad_note(group.function, shown, pad))

    def bank_leds(self, deck, bank, group, *, lit=True):
        for layer in (0, 1):
            for pad in range(8):
                color = self.pad_color(deck, bank, group, layer, pad) if lit else 0
                yield (self.PAD_STATUS[deck], bank * 16 + layer * 8 + pad, color)

    def banks(self, assignment, deck):
        return [(device, DIRECT_BY_FUNCTION[function])
                for device, function in enumerate(effective_functions(assignment, tuple(self.flipped[deck])))
                if function in DIRECT_BY_FUNCTION and DIRECT_BY_FUNCTION[function].listed]

    def show(self, assignment):
        for deck in (0, 1):
            for bank, group in self.banks(assignment, deck):
                for led in self.bank_leds(deck, bank, group):
                    self.send(led)

    def show_bank(self, assignment, deck, device_bank):
        """The key of a pair turned its page: the lights of the other group."""
        for bank, group in self.banks(assignment, deck):
            if bank == device_bank:
                for led in self.bank_leds(deck, bank, group):
                    self.send(led)

    def clear(self, assignment):
        for deck in (0, 1):
            for bank, group in self.banks(assignment, deck):
                for led in self.bank_leds(deck, bank, group, lit=False):
                    self.send(led)
        self.down.clear()

    def pressed(self, deck, bank, function, layer, pad, down):
        group = DIRECT_BY_FUNCTION[function]
        if pad_entry(function, layer, pad) is None or not group.listed:
            return
        key = (deck, bank, layer, pad)
        (self.down.add if down else self.down.discard)(key)
        for each in (0, 1) if group.shift_shows_normal else (layer,):
            self.send((self.PAD_STATUS[deck], bank * 16 + each * 8 + pad, self.pad_color(deck, bank, group, each, pad)))

    def reported(self, assignment, packet):
        """A report of Rekordbox on 8C/9C/8F/9F (note, value): light the matching pads. Returns the pads touched."""
        status, note, value = packet
        if status not in FEEDBACK_STATUS or not 0 <= note < 0x80:
            return 0
        sender = 0 if status in (0x8C, 0x9C) else 1
        on = bool(value) and status & 0xF0 == 0x90
        touched = 0
        for deck in (0, 1) if note in GLOBAL_NOTES else (sender,):
            self.state[deck, note] = on
        for deck in (0, 1):
            for bank, group in self.banks(assignment, deck):
                for layer, pads in enumerate((group.normal, group.shift)):
                    for pad, entry in enumerate(pads):
                        if (entry is None or pad_note(group.function, layer, pad) != note
                                or deck != sender and not entry.global_):
                            continue
                        if group.shift_shows_normal:
                            if layer:
                                continue           # the other page: its lights show it once the key turned there
                            for each in (1, 0):
                                self.send((self.PAD_STATUS[deck], bank * 16 + each * 8 + pad,
                                           self.pad_color(deck, bank, group, each, pad)))
                        else:
                            self.send((self.PAD_STATUS[deck], bank * 16 + layer * 8 + pad,
                                       self.pad_color(deck, bank, group, layer, pad)))
                        touched += 1
        return touched


class ModeLamps:
    """The mode key lamps: once a mode key was pressed, its lamp stays on, whatever Rekordbox reports.

    The Inpulse takes a lit lamp address as its pad mode: 0F to 12 are the four keys, 13 to 16 the same keys with
    SHIFT. Proven by the logs of 23.12.2026: after SHIFT + SLICER the pads came from bank 6 with 9x 15 7F (0.9.7) and
    from bank 2 (SLICER) with 9x 11 7F (0.9.8). So a key is ONLY ever lit at its own address. The Inpulse shows the
    SHIFT modes blinking; that cannot be changed without moving the pads to the wrong group.
    """

    LAMP_STATUS = (0x91, 0x92)
    FIRST, KEYS = 0x0F, 8

    def __init__(self):
        self.active = [None, None]       # per deck: device key (0-7) that was pressed last

    def address(self, led):
        """(deck, device key) of a mode lamp packet, else None."""
        status, note, _ = led
        if status not in self.LAMP_STATUS or not self.FIRST <= note < self.FIRST + self.KEYS:
            return None
        return self.LAMP_STATUS.index(status), note - self.FIRST

    def holds(self, led):
        """True for a mode lamp report of Rekordbox that must not reach the Hercules."""
        place = self.address(led)
        return place is not None and self.active[place[0]] is not None

    def lamps(self, deck):
        """All lamps of a deck for its active key: first the dark ones, the lit one last."""
        key, status = self.active[deck], self.LAMP_STATUS[deck]
        if key is None:
            return []
        lit = self.FIRST + key              # never the address of another key, see above
        return [*((status, note, 0) for note in range(self.FIRST, self.FIRST + self.KEYS) if note != lit),
                (status, lit, 0x7F)]

    def pressed(self, deck, key):
        self.active[deck] = key
        return self.lamps(deck)
