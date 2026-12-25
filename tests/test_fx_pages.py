import unittest

from rekordjog500.pad_groups import DEFAULT_SLOTS, assignment_for
from rekordjog500.pad_direct import (DIRECT_BY_KEY, DIRECT_STATUS, PAGE_PAIR, DirectLights, ModeLamps, csv_rows,
                                     fx_lower_rows)
from rekordjog500.pad_mapping import BANKS, PadCommands, PadLayout

FX1, FX2 = 1, 5
# (status, note, deck) -> name of the rows of effects 9 to 16
LOWER = {(int(row[4 + deck][:2], 16), int(row[4 + deck][2:], 16), deck): row[0] for row in fx_lower_rows() for deck in (0, 1)}
CUES = DIRECT_BY_KEY["hot_cue_2"].function
SELECT = {function: BANKS[function].selector for function in (FX1, FX2)}


def key(controls, deck, device, value=127):
    return controls.translate((0x91 + deck, 0x0F + device, value))


def pad(controls, deck, device, number, value=127):
    return controls.translate((0x96 + deck, 16 * device + number, value))


class PadFxCase(unittest.TestCase):
    slots = DEFAULT_SLOTS

    def setUp(self):
        self.controls = PadCommands(assignment_for(self.slots))   # default: key 1 (LOOP) Pad FX 1, key 5 (SHIFT LOOP) Pad FX 2
        self.now = 10.
        self.controls.clock = lambda: self.now
        self.controls.scroll = {}                       # the display: PadFxDisplayTest
        self.turned = []
        self.controls.on_fx = lambda *args: self.turned.append(args)

    def tap(self, deck, device):
        down = key(self.controls, deck, device)
        key(self.controls, deck, device, 0)
        return down

    def sent(self, deck, device, number):
        """What a pad sends: note 10-17/50-57 (DDJ-SX port, effects 1-8), or the name PADn_PadFx (own port, 9-16).
        Its release has to go to the same address."""
        down = pad(self.controls, deck, device, number)
        self.assertEqual(pad(self.controls, deck, device, number, 0), ((*down[-1][:2], 0),))
        self.assertEqual(len(down), 1)
        status, note, _ = down[0]
        if status in DIRECT_STATUS:
            return LOWER[status, note, deck]
        self.assertEqual((status, note & 8), (0x97 + deck, 0))     # note + 8 there is effect 1 to 8 once more
        return note


class PadFxPagesTest(PadFxCase):
    """User, 24.12.2026: each Pad FX on its own key, which only turns between its effects 1-8 and 9-16."""

    KEYS = ((1, FX1, 0x10), (5, FX2, 0x50))              # key, the Pad FX on it, first note

    def test_pad_fx_is_no_pair(self):
        one, two = (DIRECT_BY_KEY[name].function for name in ("beat_loop", "beat_loop_2"))
        self.assertEqual(PAGE_PAIR, {one: two, two: one, 0: CUES, CUES: 0})
        self.assertEqual(BANKS[FX1].note_base, 0x10)
        self.assertEqual(BANKS[FX2].note_base, 0x50)

    def test_each_key_turns_only_inside_its_own_group(self):
        for deck in (0, 1):
            for device, function, first in self.KEYS:
                for step in range(7):
                    lower = [f"PAD{n}_PadFx{1 if function == FX1 else 2}" for n in range(9, 17)]
                    shown = lower if step % 2 else list(range(first, first + 8))
                    self.assertEqual(self.tap(deck, device), ((0x90 + deck, SELECT[function], 127),))
                    self.assertEqual([self.sent(deck, device, n) for n in range(8)], shown)
                    # SHIFT + pad: always the lower 8
                    self.assertEqual([self.sent(deck, device, 8 + n) for n in range(8)], lower)

    def test_every_turn_tells_the_lights(self):
        self.tap(0, 1)
        self.assertEqual(self.turned, [])
        for count in range(1, 5):
            self.tap(0, 1)
            self.assertEqual(self.turned, [(0, 1)] * count)

    def test_the_place_is_kept_per_deck_and_group(self):
        self.tap(0, 1)
        self.tap(0, 1)                                      # deck 1: Pad FX 1 bottom
        self.tap(0, 5)
        self.assertEqual(self.sent(0, 5, 0), 0x50)          # Pad FX 2 has a place of its own
        self.tap(1, 1)
        self.assertEqual(self.sent(1, 1, 0), 0x10)          # and so has deck 2
        self.tap(0, 0)
        self.tap(0, 1)                                      # selects, no turn
        self.assertEqual(self.sent(0, 1, 0), "PAD9_PadFx1")
        self.tap(0, 5)
        self.assertEqual(self.sent(0, 5, 0), 0x50)

    def test_the_same_group_on_two_keys_has_one_place(self):
        self.controls.replace_assignment(assignment_for((*DEFAULT_SLOTS[:2], "pad_fx_1", *DEFAULT_SLOTS[3:])))
        self.tap(0, 1)
        self.tap(0, 1)
        self.tap(0, 2)
        self.assertEqual((self.sent(0, 2, 0), self.sent(0, 1, 0)), ("PAD9_PadFx1", "PAD9_PadFx1"))

    def test_switched_off_there_is_no_turning_and_a_turned_page_goes_back(self):
        for device, function, first in self.KEYS:
            self.setUp()
            self.tap(0, device)
            self.tap(0, device)
            self.controls.cycle = False
            for _ in range(2):
                self.assertEqual(self.tap(0, device), ((0x90, SELECT[function], 127),))
                self.assertEqual(self.sent(0, device, 0), first)
            self.assertEqual(self.controls.fx_lower, [set(), set()])

    def test_a_new_assignment_and_a_restart_start_on_the_first_place(self):
        for again in (lambda: self.controls.replace_assignment(assignment_for(DEFAULT_SLOTS)),
                      lambda: self.controls.forget_pages()):
            for _ in range(4):
                self.tap(0, 1)
            self.tap(0, 5)
            self.tap(0, 5)
            self.assertEqual(self.controls.fx_lower, [{FX1, FX2}, set()])
            again()
            self.assertEqual((self.controls.fx_flipped, self.controls.fx_lower), ([set(), set()], [set(), set()]))
            self.setUp()

    def test_holding_the_key_does_not_turn_twice(self):
        self.tap(0, 1)
        key(self.controls, 0, 1)
        self.assertEqual(key(self.controls, 0, 1), ())            # a repeated press without release: ignored
        key(self.controls, 0, 1, 0)
        self.assertEqual(self.turned, [(0, 1)])

    def test_no_effect_ever_hangs(self):
        """Any order of pads, SHIFT and keys: an effect runs from the press to the release of its pad, never longer."""
        import random

        for seed in range(300):
            self.setUp()
            chance, down, running = random.Random(seed), {}, set()

            def take(packets):
                for status, note, value in packets:
                    if status in (0x97, 0x98) or (status, note, 0) in LOWER or (status, note, 1) in LOWER:
                        (running.add if value else running.discard)((status, note))

            for _ in range(120):
                deck, number = chance.randrange(2), chance.randrange(8)
                if chance.random() < .35:
                    device = chance.choice((0, 1, 1, 1, 5))
                    take(key(self.controls, deck, device))
                    if chance.random() < .3:             # a pad let go while the key is still down
                        take(pad(self.controls, deck, device, number, 0))
                        down.pop((deck, number), None)
                    take(key(self.controls, deck, device, 0))
                elif (deck, number) in down:
                    # the Inpulse may name another bank or layer than at the press
                    take(pad(self.controls, deck, chance.choice((1, 5)), number + chance.choice((0, 8)), 0))
                    del down[deck, number]
                else:
                    down[deck, number] = True
                    take(pad(self.controls, deck, chance.choice((1, 5)), number + chance.choice((0, 8))))
                self.assertEqual(len(running), len(down), seed)
            for deck, number in list(down):
                take(pad(self.controls, deck, 1, number, 0))
            self.assertEqual(running, set(), seed)
            take(pad(self.controls, 0, 1, 2))
            take(self.controls.release())                # device unplugged, bridge ends
            self.assertEqual(running, set(), seed)


class OnlyPadFx2OnTheKeysTest(PadFxCase):
    """Only "Pad FX 2" is assigned: the key opens Pad FX 2 at once and never shows Pad FX 1."""

    slots = (DEFAULT_SLOTS[0], "keyboard", *DEFAULT_SLOTS[2:5], "pad_fx_2", *DEFAULT_SLOTS[6:])

    def test_the_first_press_opens_pad_fx_2(self):
        for cycle in (True, False):
            self.setUp()
            self.controls.cycle = cycle
            for deck in (0, 1):
                for step in range(4):
                    self.assertEqual(self.tap(deck, 5), ((0x90 + deck, SELECT[FX2], 127),))
                    self.assertEqual(self.sent(deck, 5, 0), "PAD9_PadFx2" if cycle and step % 2 else 0x50)


class PadFxDisplayTest(PadFxCase):
    """The display of Rekordbox follows: Page Right to the lower 8, Page Left back up, each for its own Pad FX."""

    def names(self, deck, device):
        from rekordjog500.pad_direct import scroll_rows

        names = {(int(row[4 + n][:2], 16), int(row[4 + n][2:], 16)): (row[0], n) for row in scroll_rows() for n in (0, 1)}
        self.now += .1
        packets = [*self.tap(deck, device), *self.controls.poll(self.now + .09)]
        return [(*names[p[:2]], p[2]) for p in packets if p[:2] in names]

    def setUp(self):
        super().setUp()
        self.controls.scroll = {FX1: True, FX2: True}

    def test_it_scrolls_only_when_the_half_changes(self):
        def press(name, deck):
            return [(name, deck, 127), (name, deck, 0)]

        for deck in (0, 1):
            for device, name in ((1, "PadFx1"), (5, "PadFx2")):
                self.assertEqual(self.names(deck, device), [])
                self.assertEqual(self.names(deck, device), press(f"PageRight_{name}", deck))
                self.assertEqual(self.names(deck, device), press(f"PageLeft_{name}", deck))
                self.assertEqual(self.names(deck, device), press(f"PageRight_{name}", deck))
            self.assertEqual(self.names(deck, 0), [])
            self.assertEqual(self.names(deck, 1), [])                              # back: the display is there already
            self.assertEqual(self.names(deck, 1), press("PageLeft_PadFx1", deck))
            self.assertEqual(self.names(deck, 5), [])                              # Pad FX 2 kept its own place

    def test_switched_off_the_pads_turn_without_the_display(self):
        self.controls.scroll = {FX1: False, FX2: False}
        for base in (0x10, "PAD9_PadFx1", 0x10, "PAD9_PadFx1"):
            self.assertEqual(self.names(0, 1), [])
            self.assertEqual(self.sent(0, 1, 0), base)


class PadFxLightsTest(unittest.TestCase):
    """The lights of the shown Pad FX go to the key's pads, the other bank's do not."""

    def setUp(self):
        self.layout = PadLayout()
        self.flipped = [set(), set()]
        self.layout.flipped = self.flipped

    def test_without_a_turn_nothing_changes(self):
        self.assertEqual(self.layout.to_device((0x96, 0x12, 0x1F)), ((0x96, 0x12, 0x1F),))
        self.assertEqual(self.layout.to_device((0x96, 0x52, 0x1F)), ((0x96, 0x52, 0x1F),))
        self.assertEqual(self.layout.to_device((0x91, 0x0F + FX2, 0x7F)), ((0x91, 0x0F + 5, 0x7F),))

    def test_the_lower_half_shows_effects_9_to_16_and_shift_changes_nothing(self):
        from rekordjog500.pad_mapping import ShiftLayer

        self.layout.lower = [{FX1}, set()]
        shift, lamps = ShiftLayer(), {}

        def show(*led):
            for packet in self.layout.to_device(led):
                for status, note, color in shift.expand(packet):
                    lamps[status, note] = color

        for number in range(8):
            show(0x96, 0x18 + number, 0x1C)              # effects 9 to 16 of Pad FX 1
            show(0x96, 0x10 + number, 0x60)              # effects 1 to 8: not visible now
            show(0x96, 0x58 + number, 0x03)              # the other key shows its upper half
        self.assertEqual(lamps, {(0x96, note): 0x1C for note in range(0x10, 0x20)})
        show(0x97, 0x12, 0x60)
        self.assertEqual((lamps[0x97, 0x12], lamps[0x97, 0x1A]), (0x60, 0x60))      # the other deck: upper half
        show(0x96, 0x52, 0x74)
        self.assertEqual((lamps[0x96, 0x52], lamps[0x96, 0x5A]), (0x74, 0x74))      # Pad FX 2 is still at the top
        self.assertEqual(lamps[0x96, 0x12], 0x1C)

    def test_the_mode_lamp_stays_on_its_own_key(self):
        self.layout.lower = [{FX1, FX2}, set()]
        for function, device in ((FX1, 1), (FX2, 5)):
            self.assertEqual(self.layout.to_device((0x91, 0x0F + function, 0x7F)), ((0x91, 0x0F + device, 0x7F),))


class LowerEffectsTest(PadFxCase):
    """Device test of 0.9.12: on note + 8 of the DDJ-SX port Rekordbox started effects 1 to 8. Now PAD9 to PAD16."""

    def test_the_rows_are_in_the_profile_and_their_addresses_are_free(self):
        rows = csv_rows()
        self.assertEqual([row[0] for row in fx_lower_rows()],
                         [f"PAD{n}_PadFx{group}" for group in (1, 2) for n in range(9, 17)])
        used = [address for row in rows for address in row[4:6] if address]
        self.assertEqual(len(used), len(set(used)))
        for row in fx_lower_rows():
            self.assertIn(row, rows)                       # demanded by the profile check: without them nothing sounds
            self.assertEqual(row[4:6], row[9:11])

    def test_a_pad_held_while_everything_changes_ends_its_own_effect(self):
        for turn in ((1,), (5,), (0,), (1, 1), (5, 5, 1)):
            for shift in (0, 8):
                self.setUp()
                told = []
                self.controls.on_fx_pad = lambda *args: told.append(args)
                self.tap(0, 1)
                self.tap(0, 1)                             # lower half
                (status, note, value), = pad(self.controls, 0, 1, 2 + shift)
                self.assertEqual((LOWER[status, note, 0], value), ("PAD11_PadFx1", 127))
                for device in turn:
                    self.tap(0, device)
                self.assertEqual(pad(self.controls, 0, turn[-1], 2, 0), ((status, note, 0),))
                self.assertEqual(told, [(0, FX1, 2, True), (0, FX1, 2, False)])

    def lights(self):
        from rekordjog500.pad_mapping import LowerEffects, PadFeedback

        feedback = PadFeedback()
        feedback.set_metadata_colors(0, FX1, {n: 0x1F for n in range(16)})
        return feedback, LowerEffects(feedback)

    def test_the_light_is_bright_while_held_or_reported(self):
        feedback, lower = self.lights()
        weak, bright = feedback.last[0x96, 0x1A], 0x1F
        self.assertNotEqual(weak, bright)
        self.assertEqual(lower.pressed(0, FX1, 2, True), ((0x96, 0x1A, bright),))
        self.assertEqual(lower.receive((0x9C, 0x3A, 0x7F)), ())            # the report changes nothing more
        self.assertEqual(lower.pressed(0, FX1, 2, False), ())              # Rekordbox says it still runs
        self.assertEqual(lower.receive((0x9C, 0x3A, 0)), ((0x96, 0x1A, weak),))
        lower.pressed(0, FX1, 2, True)                                     # without any report: the pad alone
        self.assertEqual(lower.pressed(0, FX1, 2, False), ((0x96, 0x1A, weak),))
        lower.pressed(0, FX1, 2, True)
        self.assertEqual(lower.clear(), [(0x96, 0x1A, weak)])              # unplugged
        for other in ((0x9C, 0x37, 1), (0x9C, 0x40, 1), (0x9F, 0x57, 1), (0x97, 0x3A, 1)):
            self.assertIsNone(lower.receive(other))

    def test_reports_for_note_plus_8_belong_to_the_upper_effects(self):
        from rekordjog500.pad_mapping import fx_shift_echo

        for note in range(0x80):
            for status in (0x87, 0x97, 0x98):
                self.assertEqual(fx_shift_echo((status, note, 9)), 0x18 <= note < 0x20 or 0x58 <= note < 0x60)
            self.assertFalse(fx_shift_echo((0x90, note, 9)))


class BeatLoopPagesTest(unittest.TestCase):
    """Beat Loop 1 (1/64 to 2) and 2 (4 to 512): one key turns between them like Pad FX."""

    MODE = (0x9C, 0x60, 127)

    def controls_with(self, **places):
        slots = list(DEFAULT_SLOTS)
        for place, name in places.items():
            slots[int(place[1:])] = name
        controls = PadCommands(assignment_for(slots))
        controls.scroll = {}                            # the display experiment: test_hot_cue_pages.py
        self.lights, self.sent = DirectLights(lambda led: self.sent.append(led)), []
        self.lights.flipped = controls.fx_flipped
        controls.on_fx = lambda deck, bank: self.lights.show_bank(controls.assignment, deck, bank)
        return controls

    def tap(self, controls, device, deck=0):
        down = key(controls, deck, device)
        key(controls, deck, device, 0)
        return down

    def note(self, controls, device, number, deck=0):
        down = pad(controls, deck, device, number)
        self.assertEqual(pad(controls, deck, device, number, 0), ((*down[-1][:2], 0),))
        return down[-1][1]

    def test_the_key_turns_between_short_and_long_loops(self):
        controls = self.controls_with(p2="beat_loop")
        self.assertEqual(self.tap(controls, 2), (self.MODE,))
        self.assertEqual([self.note(controls, 2, number) for number in range(8)], list(range(8)))
        for _ in range(2):
            self.tap(controls, 2)                                        # page 2: PAD9 to PAD16, SHIFT the short ones
            self.assertEqual([self.note(controls, 2, number) for number in range(8)], list(range(8, 16)))
            self.assertEqual(self.note(controls, 2, 8), 0)
            self.tap(controls, 2)                                        # and back
            self.assertEqual(self.note(controls, 2, 0), 0)

    def test_the_other_deck_and_other_keys_keep_their_page(self):
        controls = self.controls_with(p2="beat_loop")
        self.tap(controls, 2)
        self.tap(controls, 2)
        self.assertEqual(self.note(controls, 2, 0, deck=1), 0)
        self.tap(controls, 0)
        self.tap(controls, 2)                                            # another group in between: the page stays
        self.assertEqual(self.note(controls, 2, 0), 8)

    def test_only_beat_loop_2_on_the_keys_starts_with_the_short_loops(self):
        controls = self.controls_with(p2="beat_loop_2")
        self.tap(controls, 2)
        self.assertEqual(self.note(controls, 2, 0), 0)
        self.tap(controls, 2)
        self.assertEqual(self.note(controls, 2, 0), 8)
        both = self.controls_with(p2="beat_loop_2", p3="beat_loop")
        self.tap(both, 2)
        self.assertEqual(self.note(both, 2, 0), 8)                       # both have a key: each starts with its own

    def test_without_durchwechseln_the_key_only_selects(self):
        controls = self.controls_with(p2="beat_loop")
        controls.cycle = False
        self.tap(controls, 2)
        self.assertEqual(self.tap(controls, 2), (self.MODE,))
        self.assertEqual(self.note(controls, 2, 0), 0)

    def test_a_pad_held_while_turning_is_released_where_it_was_pressed(self):
        controls = self.controls_with(p2="beat_loop")
        self.tap(controls, 2)
        self.assertEqual(pad(controls, 0, 2, 1), ((0x9C, 1, 127),))
        self.tap(controls, 2)
        self.assertEqual(pad(controls, 0, 2, 1, 0), ((0x9C, 1, 0),))

    def test_the_lights_follow_and_the_mode_lamp_never_blinks(self):
        controls = self.controls_with(p2="beat_loop")
        blue = DIRECT_BY_KEY["beat_loop_2"].normal[0].color
        self.lights.reported(controls.assignment, (0x9C, 9, 0x7F))       # loop of PAD10 runs: on the page not shown
        self.assertEqual(self.sent, [])
        self.tap(controls, 2)
        self.sent.clear()
        self.tap(controls, 2)
        lit = {note: color for status, note, color in self.sent if status == 0x96}
        self.assertEqual(sorted(lit), list(range(0x20, 0x30)))
        self.assertEqual([note for note, color in lit.items() if color == blue], [0x21, 0x29])      # with and without SHIFT
        self.assertEqual({status for status, _, _ in self.sent}, {0x96})                        # deck 1 only
        lamps = ModeLamps()
        for _ in range(3):
            self.assertEqual([led for led in lamps.pressed(0, 2) if led[2]], [(0x91, 0x11, 0x7F)])

    def test_holding_shift_never_changes_a_color(self):
        """User, 23.12.2026: the color changes with the mode key only. What SHIFT + pad sends stays as it was."""
        controls = self.controls_with(p2="beat_loop")
        lamps = {}
        self.lights.send = lambda led: lamps.__setitem__(led[:2], led[2])
        for page in range(3):
            self.tap(controls, 2)
            other = 0 if page % 2 else 8
            same = lambda: self.assertEqual([lamps[0x96, 0x20 + n] for n in range(8)],
                                            [lamps[0x96, 0x28 + n] for n in range(8)])
            self.lights.show_bank(controls.assignment, 0, 2)
            same()
            function = DIRECT_BY_KEY["beat_loop_2" if page % 2 else "beat_loop"].function
            for layer in (0, 1):
                self.lights.pressed(0, 2, function, layer, 3, True)
                same()
                self.lights.pressed(0, 2, function, layer, 3, False)
                same()
            for note in (3, 11):
                for value in (0x7F, 0):
                    self.lights.reported(controls.assignment, (0x9C, note, value))
                    same()
            self.assertEqual(self.note(controls, 2, 8), other)           # SHIFT + pad 1: the other half, as before

    def test_the_turned_page_can_be_seen_and_the_log_of_the_device_test_sends_the_long_loops(self):
        """Device test of 0.9.6: SLICER + SHIFT = Beat Loop 1; both pages were green, nobody could see the change."""
        controls = self.controls_with(p6="beat_loop")
        seen = []
        for _ in range(3):
            self.sent.clear()
            self.assertEqual(self.tap(controls, 6), (self.MODE,))
            seen.append(({color for status, note, color in self.sent if 0x60 <= note < 0x68}, self.note(controls, 6, 0)))
        self.assertEqual(seen, [(set(), 0), ({0x02}, 8), ({0x10}, 0)])   # weak blue = 4 to 512, weak green = 1/64 to 2
        one, two = DIRECT_BY_KEY["beat_loop"], DIRECT_BY_KEY["beat_loop_2"]
        self.assertEqual({p.color for p in one.normal + two.shift}, {0x1C})
        self.assertEqual({p.color for p in two.normal + one.shift}, {0x03})

    def test_a_restart_of_rekordbox_goes_back_to_page_1(self):
        controls = self.controls_with(p2="beat_loop")
        self.tap(controls, 2)
        self.tap(controls, 2)
        controls.forget_pages()
        self.tap(controls, 2)
        self.assertEqual(self.note(controls, 2, 0), 0)


if __name__ == "__main__":
    unittest.main()
