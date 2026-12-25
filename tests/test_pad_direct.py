import csv
import json
import tempfile
import unittest
from pathlib import Path

from rekordjog500 import mapping_check, pad_direct, settings as settings_file
from rekordjog500.pad_direct import (DIRECT_BY_KEY, DIRECT_GROUPS, DIRECT_STATUS, DirectLights, ModeLamps,
                                     csv_rows, csv_text)
from rekordjog500.pad_groups import DEFAULT_SLOTS, GROUPS, assignment_for
from rekordjog500.pad_mapping import BANKS, PadCommands, PadLayout, ShiftLayer
from rekordjog500.settings import DEFAULT_SETTINGS

PROFILE = Path(__file__).resolve().parent.parent / "mappings" / "Inpulse 500 Bridge Rekordbox.midi.csv"
BEFORE = Path(__file__).resolve().parent.parent / "mappings" / "alt" / "Hercules Inpulse 500 vor Pad-Gruppen.midi.csv"


LISTED = [group for group in DIRECT_GROUPS if group.listed]       # Hot Cue I-P is only the second page of a key


def before_bytes():
    """The profile from before the pad groups, with the device name of today (the port was renamed later)."""
    return BEFORE.read_bytes().replace(b"@file,1,Hercules Inpulse 500", b"@file,1,Inpulse 500 Bridge Rekordbox", 1)


def key(controls, deck, device, value=127):
    return controls.translate((0x91 + deck, 0x0F + device, value))


def pad(controls, deck, device, number, layer=0, value=127):
    return controls.translate((0x96 + deck, 16 * device + layer + number, value))


def with_group(group_key, slot):
    slots = list(DEFAULT_SLOTS)
    slots[slot] = group_key
    return assignment_for(slots)


class EveryDirectGroupTest(unittest.TestCase):
    def test_each_group_on_each_place_and_deck_sends_only_the_own_port(self):
        for group in LISTED:
            for slot in range(8):
                controls = PadCommands(with_group(group.key, slot))
                controls.scroll = {}            # the display experiment: test_hot_cue_pages.py
                controls.cycle = False          # Beat Loop 2 alone would start on page 1 (test_fx_pages.py)
                for deck in (0, 1):
                    with self.subTest(group=group.key, slot=slot, deck=deck):
                        status = DIRECT_STATUS[deck]
                        pressed = key(controls, deck, slot)
                        if group.mode_name:
                            self.assertEqual(pressed, ((status, pad_direct.mode_note(group), 127),))
                            self.assertEqual(key(controls, deck, slot, 0), ((status, pad_direct.mode_note(group), 0),))
                        elif group.hot_cue_page:        # Memory Cue: Rekordbox is put on the HOT CUE page
                            selector = (0x90 + deck, BANKS[0].selector)
                            self.assertEqual(pressed, ((*selector, 127),))
                            self.assertEqual(key(controls, deck, slot, 0), ((*selector, 0),))
                        else:
                            self.assertEqual((pressed, key(controls, deck, slot, 0)), ((), ()))
                        seen = []
                        for layer in (0, 8):
                            for number in range(8):
                                down = pad(controls, deck, slot, number, layer)
                                up = pad(controls, deck, slot, number, layer, 0)
                                note = pad_direct.pad_note(group.function, layer // 8, number)
                                if note is None:
                                    self.assertEqual((down, up), ((), ()))
                                    continue
                                entry = pad_direct.pad_entry(group.function, layer // 8, number)
                                wire = pad_direct.pad_status(group.function, layer // 8, number, deck)
                                self.assertEqual(wire, DIRECT_STATUS[0] if entry.global_ else status)
                                self.assertEqual(down[-1], (wire, note, 127))
                                self.assertEqual(up, () if entry.press_only else ((wire, note, 0),))
                                seen.append(note)
                        self.assertTrue(seen)
                        # Never anything for the DDJ-SX side: no 0x90/0x91 selector, no 0x97/0x98 bank note.
                        self.assertEqual(controls.held, {})

    def test_no_pad_of_a_new_group_reaches_the_ddj_sx_path(self):
        for group_key in ("stems", "active_censor", "memory_cue", "beat_loop"):
            controls = PadCommands(with_group(group_key, 0))
            for deck in (0, 1):
                packets = [*key(controls, deck, 0), *pad(controls, deck, 0, 1), *pad(controls, deck, 0, 7, 8)]
                if group_key == "memory_cue":      # only the HOT CUE page selector of the SX side, nothing else
                    packets = [packet for packet in packets if packet[1] != BANKS[0].selector]
                self.assertTrue(all(packet[0] in DIRECT_STATUS for packet in packets), packets)

    def test_names_follow_the_rule_found_on_the_device(self):
        """Function = name in column 1, column 2 empty (rows learned by Rekordbox itself looked like this)."""
        for group in DIRECT_GROUPS:
            for row in pad_direct.group_rows(group):
                self.assertEqual(row[1], "", row)
                self.assertNotEqual(row[0], "NoFunction")
                self.assertIn(row[2], ("Button", "DdjSxPad") if group.listed else ("DdjSx2Pad",))
                self.assertEqual(row[4:6] + row[9:11] if not row[3] else row[3:4] + row[8:9],
                                 [row[4], row[5], row[9], row[10]] if not row[3] else [row[3], row[8]])
        rows = {row[0]: row for row in csv_rows()}
        for line in ("BeatLoop,,Button,,9C60,,,,,9C60,,,,Fast;,", "Keyboard,,Button,,9C61,,,,,9C61,,,,Fast;,",
                     "KeyShift,,Button,,9C62,,,,,9C62,,,,Fast;,", "PAD4_BeatLoop,,DdjSxPad,,9C03,,,,,9C03,,,,Fast;,",
                     "PAD5_Keyboard,,DdjSxPad,,9C14,,,,,9C14,,,,Fast;,",
                     "PAD6_KeyShift,,DdjSxPad,,9C25,,,,,9C25,,,,Fast;,"):
            name = line.split(",")[0]
            ours = rows[name]
            # same type, same deck 1 address on input and output as the row Rekordbox saved; deck 2 added
            self.assertEqual((ours[0], ours[1], ours[2], ours[4], ours[9], ours[13]),
                             tuple(line.split(",")[i] for i in (0, 1, 2, 4, 9, 13)), name)
            self.assertEqual((ours[5], ours[10]), (ours[4].replace("9C", "9F"), ours[9].replace("9C", "9F")))

    def test_group_content_is_what_the_report_says(self):
        names = lambda pads: [entry.name for entry in pads if entry]
        self.assertEqual(names(DIRECT_BY_KEY["stems"].normal),
                         ["ActivePartVocal", "ActivePartInst", "ActivePartBass", "ActivePartDrums",
                          "FXPartSelectVocalOn", "FXPartSelectInstOn", "FXPartSelectBassOn", "FXPartSelectDrumsOn"])
        self.assertEqual(names(DIRECT_BY_KEY["stems"].shift), names(DIRECT_BY_KEY["stems"].normal)[4:] * 2)
        self.assertEqual(DIRECT_BY_KEY["stems"].mode_name, "Stems")
        self.assertEqual(names(DIRECT_BY_KEY["memory_cue"].normal),
                         ["Parameter1Left_HotCue", "Parameter1Right_HotCue", "Memory", "Delete"])
        self.assertEqual(names(DIRECT_BY_KEY["active_censor"].normal), [f"PAD{n}_ActiveCensor" for n in range(1, 9)])
        self.assertEqual(DIRECT_BY_KEY["active_censor"].mode_name, "ActiveCensor")
        for slot_key, mode, name in (("beat_loop", "BeatLoop", "BeatLoop"), ("keyboard", "Keyboard", "Keyboard"),
                                     ("key_shift", "KeyShift", "KeyShift")):
            group = DIRECT_BY_KEY[slot_key]
            self.assertEqual(group.mode_name, mode)
            self.assertEqual(names(group.normal), [f"PAD{n}_{name}" for n in range(1, 9)])
            self.assertEqual(names(group.shift), [f"PAD{n}_{name}" for n in range(9, 17)])
        # the device found these addresses itself: 9C60-62 modes, PAD4_BeatLoop 9C03, PAD5_Keyboard 9C14, PAD6_KeyShift 9C25
        self.assertEqual([pad_direct.mode_note(DIRECT_BY_KEY[k]) for k in ("beat_loop", "keyboard", "key_shift")],
                         [0x60, 0x61, 0x62])
        self.assertEqual((pad_direct.pad_note(8, 0, 3), pad_direct.pad_note(9, 0, 4), pad_direct.pad_note(10, 0, 5)),
                         (0x03, 0x14, 0x25))
        self.assertEqual(pad_direct.pad_note(8, 1, 0), 0x08)       # PAD9_BeatLoop = SHIFT + pad 1

    def test_stems_are_kept_apart_from_everything_else(self):
        self.assertEqual([group.key for group in DIRECT_GROUPS if group.unsure], ["stems"])
        stems_names = {row[0].casefold() for row in pad_direct.group_rows(DIRECT_BY_KEY["stems"])}
        required = {rule[0] for rule in pad_direct.required_bindings()}
        self.assertFalse(stems_names & required)
        self.assertTrue(stems_names <= {rule[0] for rule in pad_direct.required_bindings(unsure=True)})
        names = [row[0] for row in csv_rows()]
        self.assertEqual(names[-49:-40][0], "Stems")      # Stems, then eight page rows, Hot Cue I-P, Pad FX 9-16
        # the notes of Stems overlap with no other group
        notes = {}
        for group in DIRECT_GROUPS:
            if group.shares:
                continue
            for note in set(pad_direct.WIRE[group.function].values()):
                self.assertNotIn(note, notes)
                notes[note] = group.key
        for group in DIRECT_GROUPS:
            if group.page_right is not None:
                for note in pad_direct.page_notes(group) + (pad_direct.mode_note(group),):
                    self.assertNotIn(note, notes)
                    notes[note] = group.key

    def test_delete_is_sent_on_the_press_only_and_never_twice(self):
        controls = PadCommands(with_group("memory_cue", 4))
        key(controls, 0, 4)
        key(controls, 0, 4, 0)
        self.assertEqual(pad(controls, 0, 4, 3), ((0x9C, 0x43, 127),))
        self.assertEqual(pad(controls, 0, 4, 3), ())                    # repeated press while held: nothing
        self.assertEqual(pad(controls, 0, 4, 3, 0, 0), ())               # no release value either
        self.assertEqual(controls.held, {})
        self.assertEqual(pad(controls, 1, 4, 3, 8)[-1], (0x9F, 0x43, 127))   # SHIFT layer: same single press
        self.assertEqual(controls.release(), [])                         # leaving never sends a late release
        # set (pad 3) is an ordinary button: press and release
        self.assertEqual(pad(controls, 0, 4, 2), ((0x9C, 0x42, 127),))
        self.assertEqual(pad(controls, 0, 4, 2, 0, 0), ((0x9C, 0x42, 0),))

    def test_rekordbox_is_put_into_the_right_mode_before_a_pad(self):
        controls = PadCommands(with_group("keyboard", 1))
        # no mode key pressed yet (device bank chosen by the controller): the mode row goes first
        self.assertEqual(pad(controls, 0, 1, 2),
                         ((0x9C, 0x61, 127), (0x9C, 0x61, 0), (0x9C, 0x12, 127)))
        pad(controls, 0, 1, 2, 0, 0)
        self.assertEqual(pad(controls, 0, 1, 3), ((0x9C, 0x13, 127),))      # once is enough
        pad(controls, 0, 1, 3, 0, 0)
        self.assertEqual(pad(controls, 1, 1, 2), ((0x9F, 0x61, 127), (0x9F, 0x61, 0), (0x9F, 0x12, 127)))
        pad(controls, 1, 1, 2, 0, 0)
        # an ordinary group in between: Rekordbox's page changed by itself, the next pad sends the mode again
        key(controls, 0, 2)
        key(controls, 0, 2, 0)
        self.assertEqual(pad(controls, 0, 1, 2),
                         ((0x9C, 0x61, 127), (0x9C, 0x61, 0), (0x9C, 0x12, 127)))
        pad(controls, 0, 1, 2, 0, 0)
        # the mode key itself counts as sent
        key(controls, 0, 1)
        key(controls, 0, 1, 0)
        self.assertEqual(pad(controls, 0, 1, 2), ((0x9C, 0x12, 127),))

    def test_memory_cue_needs_no_mode(self):
        controls = PadCommands(with_group("memory_cue", 0))
        self.assertEqual(pad(controls, 0, 0, 0)[-1], (0x9C, 0x40, 127))

    def test_stems_pads_send_the_rows_of_the_imported_profile(self):
        """The pads moved (Phase 44), the notes did not: the profile the user imported stays right."""
        rows = {row[0]: row for row in csv_rows()}
        self.assertEqual([rows[name][4] or rows[name][3] for name in (
            "ActivePartVocal", "ActivePartInst", "ActivePartBass", "ActivePartDrums",
            "FXPartSelectVocalOn", "FXPartSelectInstOn", "FXPartSelectBassOn", "FXPartSelectDrumsOn")],
            ["9C30", "9C31", "9C33", "9C32", "9C34", "9C35", "9C37", "9C36"])
        controls = PadCommands(with_group("stems", 3))
        key(controls, 0, 3)
        key(controls, 0, 3, 0)
        for index, note in enumerate((0x30, 0x31, 0x33, 0x32, 0x34, 0x35, 0x37, 0x36)):
            self.assertEqual(pad(controls, 0, 3, index), ((0x9C, note, 127),))
            self.assertEqual(pad(controls, 0, 3, index, 0, 0), ((0x9C, note, 0),))

    def test_stems_lights_have_one_color_per_column_and_show_on_and_off(self):
        sent, assignment = [], with_group("stems", 3)
        lights = DirectLights(sent.append)
        lights.show(assignment)
        weak = [color for status, note, color in sent if status == 0x96 and 0x30 <= note < 0x38]
        self.assertEqual(weak, [0x10, 0x40, 0x42, 0x06] * 2)              # green, red, pink, blue violet
        sent.clear()
        for note in range(0x30, 0x38):
            lights.reported(assignment, (0x9C, note, 0x7F))
        bright = {note: color for status, note, color in sent if status == 0x96 and 0x30 <= note < 0x38}
        self.assertEqual([bright[note] for note in sorted(bright)], [0x1C, 0x60, 0x63, 0x2B] * 2)
        lights.reported(assignment, (0x9C, 0x33, 0))                      # Rekordbox: bass off = pad 3 weak
        self.assertEqual(sent[-1], (0x96, 0x32, 0x42))

    def test_stems_effects_of_deck_2_use_the_deck_1_address(self):
        controls = PadCommands(with_group("stems", 3))
        self.assertEqual(key(controls, 1, 3), ((0x9F, 0x63, 127),))
        key(controls, 1, 3, 0)
        self.assertEqual(pad(controls, 1, 3, 1, 8), ((0x9C, 0x35, 127),))
        pad(controls, 1, 3, 1, 8, 0)
        self.assertEqual(pad(controls, 1, 3, 1), ((0x9F, 0x31, 127),))

    def test_switching_old_to_new_and_back_in_both_directions(self):
        slots = list(DEFAULT_SLOTS)
        slots[0], slots[1] = "beat_loop", "memory_cue"
        controls = PadCommands(assignment_for(slots))
        hot_cue, pad_fx = BANKS[0], BANKS[1]
        # old group (slot 2 = Beat Jump function 7): selector, then pads as before
        self.assertEqual(key(controls, 0, 2), ((0x90, BANKS[7].selector, 127),))
        key(controls, 0, 2, 0)
        self.assertEqual(pad(controls, 0, 2, 3), ((0x97, BANKS[7].note_base + 3, 127),))
        pad(controls, 0, 2, 3, 0, 0)
        # new group
        self.assertEqual(key(controls, 0, 0), ((0x9C, 0x60, 127),))
        key(controls, 0, 0, 0)
        self.assertEqual(pad(controls, 0, 0, 3), ((0x9C, 3, 127),))       # the mode was sent with the key
        pad(controls, 0, 0, 3, 0, 0)
        # and back to the old one: nothing of the new group remains
        self.assertEqual(key(controls, 0, 2), ((0x90, BANKS[7].selector, 127),))
        key(controls, 0, 2, 0)
        self.assertEqual(pad(controls, 0, 2, 0), ((0x97, BANKS[7].note_base, 127),))
        pad(controls, 0, 2, 0, 0, 0)
        self.assertEqual(controls.held, {})
        del hot_cue, pad_fx

    def test_held_pads_are_released_cleanly(self):
        controls = PadCommands(with_group("beat_loop", 3))
        self.assertEqual(pad(controls, 1, 3, 2), ((0x9F, 0x60, 127), (0x9F, 0x60, 0), (0x9F, 2, 127)))
        self.assertEqual(pad(controls, 1, 3, 2), ())           # a repeated press is not sent twice
        self.assertEqual(controls.release(), [(0x9F, 2, 0)])
        self.assertEqual(controls.held, {})
        self.assertEqual(pad(controls, 1, 3, 2, 0, 0), ())
        # SHIFT pressed after the pad and released first: the original note goes up
        self.assertEqual(pad(controls, 0, 3, 4), ((0x9C, 0x60, 127), (0x9C, 0x60, 0), (0x9C, 4, 127)))
        self.assertEqual(pad(controls, 0, 3, 4, 8, 0), ((0x9C, 4, 0),))

    def test_unused_pad_of_a_group_is_suppressed_but_held(self):
        controls = PadCommands(with_group("memory_cue", 5))
        self.assertEqual(pad(controls, 0, 5, 7), ())
        self.assertIn((0, "pad", 7), controls.held)
        self.assertEqual(pad(controls, 0, 5, 7, 0, 0), ())
        self.assertEqual(controls.held, {})

    def test_assignment_can_only_change_with_nothing_held(self):
        controls = PadCommands()
        key(controls, 0, 0)
        self.assertFalse(controls.replace_assignment(with_group("stems", 3)))
        key(controls, 0, 0, 0)
        self.assertTrue(controls.replace_assignment(with_group("stems", 3)))


class BeatLoopTwoTest(unittest.TestCase):
    def test_beat_loop_2_uses_the_rows_of_beat_loop_1_with_swapped_layers(self):
        one, two = DIRECT_BY_KEY["beat_loop"], DIRECT_BY_KEY["beat_loop_2"]
        self.assertEqual((one.label, two.label), ("Beat Loop 1", "Beat Loop 2"))
        for pad_number in range(8):
            self.assertEqual(pad_direct.pad_note(two.function, 0, pad_number), 8 + pad_number)   # PAD9 ... PAD16
            self.assertEqual(pad_direct.pad_note(two.function, 1, pad_number), pad_number)       # PAD1 ... PAD8
            self.assertEqual(two.normal[pad_number].name, f"PAD{9 + pad_number}_BeatLoop")
            self.assertEqual(two.shift[pad_number].name, f"PAD{1 + pad_number}_BeatLoop")
        self.assertEqual(pad_direct.mode_note(two), pad_direct.mode_note(one))
        self.assertEqual(pad_direct.group_rows(two), [])                       # no new row, nothing to import
        self.assertFalse([row for row in csv_rows() if "Beat Loop 2" in row[14]])
        # ... and the rows of Beat Loop 1 keep their old comments
        self.assertEqual(csv_rows()[0][14], "RekordJog: Beat Loop mode")

    def test_pads_send_the_right_notes_on_both_decks(self):
        controls = PadCommands(with_group("beat_loop_2", 0))
        controls.cycle = False
        key(controls, 0, 0)
        key(controls, 0, 0, 0)
        self.assertEqual(pad(controls, 0, 0, 0), ((0x9C, 8, 127),))          # pad 1 without SHIFT = PAD9
        pad(controls, 0, 0, 0, 0, 0)
        self.assertEqual(pad(controls, 1, 0, 3, 8)[-1], (0x9F, 3, 127))      # pad 4 with SHIFT = PAD4
        # Beat Loop 1 and 2 side by side: switching sends the (same) mode row again, pads follow the group
        slots = list(DEFAULT_SLOTS)
        slots[0], slots[1] = "beat_loop", "beat_loop_2"
        controls = PadCommands(assignment_for(slots))
        controls.scroll = {}
        key(controls, 0, 1)
        key(controls, 0, 1, 0)
        self.assertEqual(pad(controls, 0, 1, 0), ((0x9C, 8, 127),))
        pad(controls, 0, 1, 0, 0, 0)
        self.assertEqual(key(controls, 0, 0), ((0x9C, 0x60, 127),))
        key(controls, 0, 0, 0)
        self.assertEqual(pad(controls, 0, 0, 0), ((0x9C, 0, 127),))

    def test_lights_follow_the_layer_and_the_old_settings_stay_valid(self):
        sent = []
        lights = DirectLights(sent.append)
        assignment = with_group("beat_loop_2", 1)
        two = DIRECT_BY_KEY["beat_loop_2"]
        lights.reported(assignment, (0x9C, 8, 0x7F))              # Rekordbox: PAD9 on = pad 1 without SHIFT here
        self.assertEqual(sent[-1], (0x96, 16 + 0, two.normal[0].color))
        self.assertEqual(sent[-2], (0x96, 16 + 8, two.normal[0].color))       # while SHIFT is held: the same
        count = len(sent)
        lights.reported(assignment, (0x9C, 0, 0x7F))              # PAD1 = the other page: not shown here
        self.assertEqual(len(sent), count)
        self.assertEqual(settings_file.Settings(DEFAULT_SLOTS), settings_file.Settings(DEFAULT_SLOTS))
        slots = list(DEFAULT_SLOTS)
        slots[0] = "beat_loop"                                    # key of the old group unchanged
        self.assertTrue(assignment_for(slots))


KEYBOARD = DIRECT_BY_KEY["keyboard"].function


class PagingTest(unittest.TestCase):
    def setUp(self):
        slots = list(DEFAULT_SLOTS)
        slots[0], slots[1], slots[2], slots[3] = "keyboard", "key_shift", "beat_loop", "memory_cue"
        self.controls = PadCommands(assignment_for(slots))
        self.controls.scroll = {}                                    # test_hot_cue_pages.py
        self.controls.page = [{KEYBOARD: 0}, {KEYBOARD: 0}]          # Rekordbox shows page 1
        self.now = 100.
        self.controls.clock = lambda: self.now

    def tap(self, deck, device, seconds=.1):
        down = key(self.controls, deck, device)
        self.now += seconds
        return down, key(self.controls, deck, device, 0)

    def test_first_press_selects_then_each_press_turns_a_page_at_once(self):
        self.assertEqual(self.tap(0, 0), (((0x9C, 0x61, 127),), ((0x9C, 0x61, 0),)))     # selects Keyboard
        self.assertEqual(self.tap(0, 0, .05), (((0x9C, 0x66, 127),), ()))  # Page Right on the press, no wait for the release
        self.assertEqual(self.controls.poll(self.now), [])                  # the row's release: 80 ms later
        self.assertEqual(self.controls.next_deadline(self.now), self.now + .03)
        self.assertEqual(self.controls.poll(self.now + .08), [(0x9C, 0x66, 0)])
        self.assertEqual(self.controls.held, {})

    def test_the_real_page_counts(self):
        self.assertEqual({key: spec.count for spec in pad_direct.PAGE_SPECS.values() for key in (spec.key,)},
                         {"keyboard": 5, "key_shift": 4, "beat_jump": 9, "sampler": 4})

    def test_after_the_last_page_the_bridge_pages_back_with_page_left_80_ms_apart(self):
        self.tap(0, 0)                                        # selects Keyboard
        for _ in range(4):                                    # Keyboard has five pages: pages 2, 3, 4, 5
            self.tap(0, 0)
            self.controls.poll(self.now + 1)
        self.assertEqual(self.controls.page[0][KEYBOARD], 4)
        down = key(self.controls, 0, 0)
        key(self.controls, 0, 0, 0)
        self.assertEqual(down, ((0x9C, 0x67, 127),))          # the first of four steps back
        self.assertEqual([(round(when - self.now, 2), packet) for when, packet in self.controls.pending],
                         [(.08, (0x9C, 0x67, 0)), (.16, (0x9C, 0x67, 127)), (.24, (0x9C, 0x67, 0)),
                          (.32, (0x9C, 0x67, 127)), (.4, (0x9C, 0x67, 0)), (.48, (0x9C, 0x67, 127)),
                          (.56, (0x9C, 0x67, 0))])
        self.assertEqual(self.controls.page[0][KEYBOARD], 0)         # page 1 again: the next press goes right again
        self.now += 1
        self.controls.poll(self.now)
        self.assertEqual(key(self.controls, 0, 0), ((0x9C, 0x66, 127),))

    def test_a_press_during_the_way_back_follows_it_and_nothing_overtakes(self):
        self.tap(0, 0)
        for _ in range(4):
            self.tap(0, 0)
            self.controls.poll(self.now + 1)
        start = self.now
        sent = list(key(self.controls, 0, 0))                 # the way back starts
        key(self.controls, 0, 0, 0)
        self.now = start + .2                                 # a press while it is under way
        sent += list(key(self.controls, 0, 0))
        key(self.controls, 0, 0, 0)
        sent += self.controls.poll(start + 5)
        self.assertEqual([p[1] for p in sent if p[2]], [0x67] * 4 + [0x66])    # four steps back, then the new Right
        order = [p[2] for p in sent]
        for index in range(len(order)):
            self.assertLessEqual(order[:index + 1].count(127) - order[:index + 1].count(0), 1)
        self.assertEqual(self.controls.page[0][KEYBOARD], 1)
        self.assertEqual(self.controls.pending, [])

    def test_a_longer_way_back_is_one_press_every_160_ms(self):
        spec = pad_direct.PAGE_SPECS[3]                       # Sampler: four pages
        controls = PadCommands()
        controls.clock = lambda: self.now
        key(controls, 0, 3)                                   # selects the Sampler
        key(controls, 0, 3, 0)
        sent = []
        for _ in range(3):                                    # pages 2, 3, 4
            sent += list(key(controls, 0, 3))
            key(controls, 0, 3, 0)
            self.now += .2
            sent += controls.poll(self.now)
        self.assertEqual([p[:2] for p in sent if p[2]], [(0x9C, spec.note)] * 3)
        sent = list(key(controls, 0, 3))                      # after the last page: three steps back
        key(controls, 0, 3, 0)
        self.assertEqual(sent, [(0x9C, spec.note + 1, 127)])
        self.assertEqual([(round(when - self.now, 2), packet) for when, packet in controls.pending],
                         [(.08, (0x9C, spec.note + 1, 0)), (.16, (0x9C, spec.note + 1, 127)),
                          (.24, (0x9C, spec.note + 1, 0)), (.32, (0x9C, spec.note + 1, 127)),
                          (.4, (0x9C, spec.note + 1, 0))])
        self.assertEqual(controls.page[0][3], 0)

    def test_switch_off_means_pressing_again_changes_nothing(self):
        self.controls.cycle = False
        self.tap(0, 0)
        self.assertEqual(self.tap(0, 0), (((0x9C, 0x61, 127),), ((0x9C, 0x61, 0),)))
        self.assertIsNone(self.controls.next_deadline(self.now))

    def test_there_is_no_long_press_any_more(self):
        self.tap(0, 0)
        self.assertEqual(self.tap(0, 0, 2.)[0], ((0x9C, 0x66, 127),))
        self.assertFalse(hasattr(self.controls, "long_press_s"))
        self.assertFalse(hasattr(self.controls, "paging"))

    def test_key_shift_has_its_own_rows_and_deck_2_uses_9f(self):
        self.assertEqual(self.tap(1, 1)[0], ((0x9F, 0x62, 127),))
        self.assertEqual(self.tap(1, 1)[0], ((0x9F, 0x68, 127),))
        self.controls.poll(self.now + 1)
        for _ in range(2):                                    # Key Shift has four pages: pages 3 and 4
            self.assertEqual(self.tap(1, 1)[0], ((0x9F, 0x68, 127),))
            self.controls.poll(self.now + 1)
        self.assertEqual(self.tap(1, 1)[0], ((0x9F, 0x69, 127),))     # then back

    def test_fast_presses_page_as_often_and_no_release_is_lost(self):
        self.tap(0, 0)                                                    # selects
        sent = []
        for _ in range(4):                                                # four quick taps, 20 ms apart
            sent += list(self.tap(0, 0, .02)[0])
            self.now += .02
        sent += self.controls.poll(self.now + 1)
        self.assertEqual(sent.count((0x9C, 0x66, 127)), 4)
        self.assertEqual(sent.count((0x9C, 0x66, 0)), 4)
        order = [packet[2] for packet in sent]
        for index in range(len(order)):                       # a new press first lets go of the old one
            self.assertLessEqual(order[:index + 1].count(127) - order[:index + 1].count(0), 1)

    def test_both_decks_page_independently_and_stop_flushes_the_releases(self):
        self.tap(0, 0)
        self.tap(1, 0)
        self.tap(0, 0)
        self.tap(1, 0)
        self.assertEqual(sorted(self.controls.release()), [(0x9C, 0x66, 0), (0x9F, 0x66, 0)])
        self.assertEqual(self.controls.pending, [])

    def test_another_group_in_between_selects_again_and_the_page_is_remembered(self):
        self.tap(0, 0)
        self.tap(0, 0)                                        # Keyboard on page 2
        self.tap(0, 2)                                        # Beat Loop 1 (no pages)
        self.assertEqual(self.tap(0, 0)[0], ((0x9C, 0x61, 127),))        # selects again, no paging
        self.assertEqual(self.controls.page[0][KEYBOARD], 1)
        self.assertEqual(self.tap(0, 0)[0][-1][1], 0x66)                  # the next press: page 3
        # the decks are independent
        self.tap(1, 0)
        self.assertEqual(self.tap(0, 0)[0][-1][1], 0x66)

    def test_old_groups_page_too_beat_jump_and_both_sampler_keys(self):
        controls = PadCommands()
        controls.clock = lambda: self.now
        beat_jump = pad_direct.PAGE_SPECS[7]
        self.assertEqual(key(controls, 0, 2), ((0x90, BANKS[7].selector, 127),))     # SLICER key = Beat Jump: selects
        key(controls, 0, 2, 0)
        self.assertEqual(key(controls, 0, 2), ((0x9C, beat_jump.note, 127),))        # Page Right
        key(controls, 0, 2, 0)
        sampler = pad_direct.PAGE_SPECS[3]
        key(controls, 1, 3)
        key(controls, 1, 3, 0)
        self.assertEqual(key(controls, 1, 3), ((0x9F, sampler.note, 127),))
        key(controls, 1, 3, 0)
        key(controls, 1, 7)                                   # the SHIFT place of the Sampler: same function, other key
        key(controls, 1, 7, 0)
        self.assertEqual(controls.page[1][3], 1)              # a selection, the page is kept
        self.assertEqual(key(controls, 1, 7)[-1], (0x9F, sampler.note, 127))
        self.assertEqual(controls.page[1][3], 2)

    def test_groups_without_a_page_command_never_page(self):
        for function in (0, 1, 2, 4, 5, 6):                   # Hot Cue, Pad FX 1/2, Slicer, Slicer Loop, Velocity Sampler
            self.assertNotIn(function, pad_direct.PAGE_SPECS)
        for group in DIRECT_GROUPS:
            self.assertEqual(group.function in pad_direct.PAGE_SPECS, group.key in ("keyboard", "key_shift"))

    def test_no_page_blinks_the_lamp_only_page_rows_wait_for_a_time(self):
        for _ in range(3):                                    # selects Keyboard, then pages 2 and 3
            self.tap(0, 0)
        self.assertFalse(hasattr(self.controls, "blink_poll"))
        self.controls.poll(self.now + 5)
        self.assertIsNone(self.controls.next_deadline(self.now + 5))     # nothing left that would touch a lamp

    def test_groups_without_pages_just_select_again(self):
        self.assertEqual(self.tap(0, 2)[0], ((0x9C, 0x60, 127),))
        self.assertEqual(self.tap(0, 2), (((0x9C, 0x60, 127),), ((0x9C, 0x60, 0),)))

    def test_a_page_press_still_lights_the_mode_key_and_never_repeats(self):
        calls = []
        self.controls.on_mode = lambda deck, device: calls.append((deck, device))
        self.tap(0, 0)
        key(self.controls, 0, 0)
        self.assertEqual(key(self.controls, 0, 0), ())        # key repeat while held: nothing
        key(self.controls, 0, 0, 0)
        self.assertEqual(calls, [(0, 0), (0, 0)])

    def test_pad_keeps_working_after_paging(self):
        self.tap(0, 0)
        self.tap(0, 0)
        self.assertEqual(pad(self.controls, 0, 0, 1), ((0x9C, 0x11, 127),))     # no mode row again


class MemoryCuePageTest(unittest.TestCase):
    def setUp(self):
        slots = list(DEFAULT_SLOTS)
        slots[0], slots[1] = "memory_cue", "keyboard"
        self.controls = PadCommands(assignment_for(slots))

    def test_selecting_puts_rekordbox_on_the_hot_cue_page(self):
        selector = BANKS[0].selector
        self.assertEqual(key(self.controls, 0, 0), ((0x90, selector, 127),))
        self.assertEqual(key(self.controls, 0, 0, 0), ((0x90, selector, 0),))
        self.assertEqual(pad(self.controls, 0, 0, 1), ((0x9C, 0x41, 127),))     # page is right already: no prefix
        pad(self.controls, 0, 0, 1, 0, 0)
        self.assertEqual(key(self.controls, 1, 0), ((0x91, selector, 127),))

    def test_after_another_group_the_next_pad_selects_the_page_again(self):
        selector = BANKS[0].selector
        key(self.controls, 0, 0)
        key(self.controls, 0, 0, 0)
        key(self.controls, 0, 1)                                                # Keyboard in between
        key(self.controls, 0, 1, 0)
        self.assertEqual(pad(self.controls, 0, 0, 0),
                         ((0x90, selector, 127), (0x90, selector, 0), (0x9C, 0x40, 127)))
        pad(self.controls, 0, 0, 0, 0, 0)
        self.assertEqual(pad(self.controls, 0, 0, 2), ((0x9C, 0x42, 127),))
        # and Keyboard pads put Rekordbox back on its own page
        pad(self.controls, 0, 0, 2, 0, 0)
        self.assertEqual(pad(self.controls, 0, 1, 0)[0], (0x9C, 0x61, 127))

    def test_the_lamp_stays_on_the_memory_cue_key_while_rekordbox_reports_the_hot_cue_page(self):
        lamps = ModeLamps()
        self.assertFalse(lamps.holds((0x91, 0x0F, 0x7F)))               # nothing pressed yet: Rekordbox decides
        lit = lamps.pressed(0, 0)
        self.assertEqual([lamp for lamp in lit if lamp[2]], [(0x91, 0x0F, 0x7F)])
        for report in ((0x91, 0x0F, 0x7F), (0x91, 0x10, 0), (0x91, 0x0F + 3, 0x7F)):
            self.assertTrue(lamps.holds(report), report)
        self.assertFalse(lamps.holds((0x92, 0x0F, 0x7F)))               # the other deck is not affected
        self.assertFalse(lamps.holds((0x96, 0x0F, 0x7F)))               # pad lights are not lamps


class LightsTest(unittest.TestCase):
    def test_used_pads_weak_pressed_bright_unused_dark(self):
        sent = []
        lights = DirectLights(sent.append)
        assignment = with_group("memory_cue", 4)
        lights.show(assignment)
        by_address = {(status, note): color for status, note, color in sent}
        weak = pad_direct.weak_color
        for deck in (0, 1):
            for layer in (0, 8):
                for number in range(8):
                    color = by_address[(0x96 + deck, 4 * 16 + layer + number)]
                    entry = DIRECT_BY_KEY["memory_cue"].normal[number]
                    self.assertEqual(color, weak(entry.color) if entry else 0)
        sent.clear()
        lights.pressed(0, 4, DIRECT_BY_KEY["memory_cue"].function, 0, 2, True)
        lights.pressed(0, 4, DIRECT_BY_KEY["memory_cue"].function, 0, 2, False)
        lights.pressed(0, 4, DIRECT_BY_KEY["memory_cue"].function, 0, 7, True)     # unused: nothing
        entry = DIRECT_BY_KEY["memory_cue"].normal[2]
        self.assertEqual(sent, [(0x96, 66, entry.color), (0x96, 66, pad_direct.weak_color(entry.color))])
        sent.clear()
        lights.clear(assignment)
        self.assertTrue(sent and all(color == 0 for _, _, color in sent))

    def test_reports_of_rekordbox_steer_the_lights(self):
        sent = []
        lights = DirectLights(sent.append)
        assignment = with_group("beat_loop", 2)             # device bank 2
        group = DIRECT_BY_KEY["beat_loop"]
        # PAD4_BeatLoop = note 3 on deck 1: on -> bright, off -> weak again
        self.assertEqual(lights.reported(assignment, (0x9C, 3, 0x7F)), 1)
        self.assertEqual(sent[-1], (0x96, 2 * 16 + 3, group.normal[3].color))
        lights.reported(assignment, (0x9C, 3, 0))
        self.assertEqual(sent[-1], (0x96, 2 * 16 + 3, pad_direct.weak_color(group.normal[3].color)))
        # PAD9 = note 8 = pad 1 of page 2
        lights.reported(assignment, (0x9F, 8, 0x7F))
        self.assertEqual(lights.state[1, 8], True)              # remembered for page 2; SHIFT shows page 1 all the time
        # a held pad stays bright when Rekordbox reports "off"
        lights.pressed(0, 2, group.function, 0, 3, True)
        lights.reported(assignment, (0x9C, 3, 0))
        self.assertEqual(sent[-1][2], group.normal[3].color)
        lights.pressed(0, 2, group.function, 0, 3, False)
        self.assertEqual(sent[-1][2], pad_direct.weak_color(group.normal[3].color))
        # note off statuses count as off; notes of no pad and other statuses change nothing
        lights.reported(assignment, (0x9C, 3, 0x7F))
        lights.reported(assignment, (0x8C, 3, 0x40))
        self.assertEqual(sent[-1][2], pad_direct.weak_color(group.normal[3].color))
        count = len(sent)
        self.assertEqual(lights.reported(assignment, (0x9C, 0x50, 0x7F)), 0)
        self.assertEqual(lights.reported(assignment, (0x90, 3, 0x7F)), 0)
        self.assertEqual(lights.reported(with_group("stems", 0), (0x9C, 3, 0x7F)), 0)   # group not on a place
        self.assertEqual(len(sent), count)
        # a function without a deck (Stems effect) lights both decks
        sent.clear()
        stems = with_group("stems", 3)
        self.assertEqual(lights.reported(stems, (0x9C, 0x35, 0x7F)), 6)     # pad 6, with SHIFT pads 2 and 6, both decks
        self.assertEqual({packet[0] for packet in sent}, {0x96, 0x97})

    def test_only_direct_places_are_lit(self):
        sent = []
        DirectLights(sent.append).show(assignment_for(DEFAULT_SLOTS))
        self.assertEqual(sent, [])
        DirectLights(sent.append).show(with_group("stems", 0))
        self.assertEqual({note >> 4 for _, note, _ in sent}, {0})

    def test_every_color_has_a_weak_step(self):
        for group in DIRECT_GROUPS:
            for entry in (*group.normal, *group.shift):
                if entry:
                    self.assertIn(entry.color, pad_direct.WEAK_OF)

    def test_the_pads_belong_to_the_chosen_place_and_its_lamp_stays_on(self):
        """Fault of 0.9.8: SHIFT + SLICER = Beat Loop, but the pads triggered Beat Jump of SLICER.

        The stand-in does what the logs show: a lit lamp address 0F + n puts the pads of the deck on bank n.
        Rekordbox may send 7F/00 in turn on every lamp address."""
        for group in GROUPS:
            for place in range(8):
                slots = ["sampler" if group.key != "sampler" else "hot_cue"] * 8       # another group everywhere else
                slots[place] = group.key
                controls, layout, lamps, lit, bank = PadCommands(assignment_for(slots)), PadLayout(), ModeLamps(), {}, [0, 0]
                layout.assignment, layout.flipped = controls.assignment, controls.fx_flipped

                def send(led, device=False):                    # as enqueue_led in __main__.py
                    if not device and lamps.holds(led):
                        return
                    for status, note, value in (led,) if device else layout.to_device(led):
                        lit[status, note] = value
                        if value:
                            bank[status - 0x91] = note - 0x0F

                controls.on_mode = lambda deck, key: [send(led, True) for led in lamps.pressed(deck, key)]
                for deck in (0, 1):
                    for page in range(10):                      # more presses than any group has pages
                        bank[deck] = place                      # the key itself chooses the place
                        key(controls, deck, place)
                        key(controls, deck, place, 0)
                        for value in (0x7F, 0, 0x7F, 0):
                            for note in range(0x0F, 0x17):
                                send((0x91 + deck, note, value))
                        self.assertEqual([note for (status, note), on in lit.items() if status == 0x91 + deck and on],
                                         [0x0F + place], (group.key, place, page))
                        self.assertEqual(bank[deck], place, (group.key, place, page))
                        self.assertEqual(controls.assignment.device_bank_function[bank[deck]], group.function)

    def test_layout_leaves_direct_groups_alone(self):
        assignment = with_group("stems", 2)
        layout = PadLayout(assignment)
        self.assertEqual(layout.mode_pressed(0, 2), ())
        # Rekordbox packets of function banks never land on the direct place
        for function in range(8):
            for led in (layout.to_device((0x96, function * 16 + 1, 5)), layout.to_device((0x91, 0x0F + function, 0x7F))):
                self.assertFalse([packet for packet in led if packet[1] >> 4 == 2 and packet[0] in (0x96, 0x97)])
        shift = ShiftLayer()
        self.assertEqual(shift.expand((0x96, 0x21, 5)), ((0x96, 0x21, 5), (0x96, 0x29, 5)))


class ProfileTest(unittest.TestCase):
    @staticmethod
    def rows(path):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return [row for row in csv.reader(stream)]

    def test_new_rows_are_appended_and_the_old_ones_unchanged(self):
        old, new = PROFILE.read_bytes(), before_bytes()
        self.assertTrue(old.startswith(new))
        self.assertEqual(old[len(new):].decode("ascii"), csv_text())
        self.assertNotIn(b"\n", old.replace(b"\r\n", b""))

    def test_no_address_is_used_twice_and_the_old_ones_are_not_touched(self):
        rows = self.rows(PROFILE)
        old_addresses = {field.upper() for row in self.rows(BEFORE)[1:] for field in row[3:13]
                         if len(field) == 4 and field[:2].isalnum() and field[2:].isalnum()}
        new = csv_rows()
        used = {}
        for row in new:
            for column in (3, 4, 5):
                address = row[column]
                if not address:
                    continue
                self.assertNotIn(address, used, f"{address} doppelt")
                used[address] = row[0]
                self.assertNotIn(address, old_addresses)
                self.assertIn(address[:2], ("9C", "9F"))
            # the output repeats the input address
            self.assertEqual((row[3], row[4], row[5]), (row[8], row[9], row[10]))
        names = [row[0] for row in rows[2:] if row]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(mapping_check.inspect(PROFILE, mapping_check.HERCULES_PORT), [])
        self.assertTrue(all(len(row) == 15 for row in new))
        self.assertNotIn("NoFunction", names)

    def test_names_are_in_the_add_list_of_rekordbox(self):
        """Every name is a csvname of the ADD list inside rekordbox.exe (read only), or learned on the device."""
        import mmap
        import re

        exe = Path(r"C:\Program Files\rekordbox\rekordbox 7.2.14\rekordbox.exe")
        if not exe.is_file():
            self.skipTest("Rekordbox nicht installiert")
        with exe.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            listed = {name.decode() for name in re.findall(rb'csvname = "([^"]*)"', data)}
        if not listed:
            self.skipTest("ADD-Liste in dieser Version nicht lesbar")
        for row in csv_rows():
            self.assertIn(row[0], listed, row[0])
        # the names of the display experiment are in the program, but not in the ADD list
        for row in pad_direct.scroll_rows():
            self.assertNotIn(row[0], listed)

    def test_missing_rows_are_only_counted_per_group(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / f"{mapping_check.HERCULES_PORT}.midi.csv"
            target.write_bytes(before_bytes())
            issues = mapping_check.inspect(target, mapping_check.HERCULES_PORT)
            self.assertLess(len(issues), 5)
            self.assertIn("Beat Loop", issues[0])
            self.assertIn("Active Censor", issues[0])
            self.assertNotIn("Stems", issues[0])       # the unsure group is not demanded

    def test_pad_is_the_same_as_ddjsxpad_and_own_rows_are_no_error(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / f"{mapping_check.HERCULES_PORT}.midi.csv"
            text = PROFILE.read_bytes().decode("ascii").replace("DdjSxPad", "Pad")
            text += "MeinEigenerKnopf,,Button,,9C6F,,,,,9C6F,,,,Fast;,eigene Zeile\r\n"
            target.write_bytes(text.encode("ascii"))
            self.assertEqual(mapping_check.inspect(target, mapping_check.HERCULES_PORT), [])
            self.assertTrue(mapping_check.direct_profile_complete(folder))
            # without the unsure group the check stays green
            lines = [line for line in text.split("\r\n") if not line.startswith(
                ("Stems,", "ActivePart", "FXPartSelect"))]
            target.write_bytes("\r\n".join(lines).encode("ascii"))
            self.assertEqual(mapping_check.inspect(target, mapping_check.HERCULES_PORT), [])
            # what the device saved on 20.12.2026 for a deck 1 only row is accepted as far as it goes
            self.assertEqual(mapping_check.same_kind("DdjSxPad"), mapping_check.same_kind("Pad"))

    def test_missing_rows_in_rekordbox_are_found(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / f"{mapping_check.HERCULES_PORT}.midi.csv"
            self.assertFalse(mapping_check.direct_profile_complete(folder))
            target.write_bytes(before_bytes())
            self.assertFalse(mapping_check.direct_profile_complete(folder))
            notice = mapping_check.startup_notice(folder)
            self.assertTrue(any("imported into Rekordbox again" in line for line in notice))
            target.write_bytes(PROFILE.read_bytes())
            self.assertTrue(mapping_check.direct_profile_complete(folder))
            self.assertEqual(mapping_check.startup_notice(folder), [])


class SettingsTest(unittest.TestCase):
    def test_old_file_with_velocity_sampler_falls_back_to_the_default_of_the_place(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            slots = list(DEFAULT_SLOTS)
            slots[3] = "velocity_sampler"
            slots[6] = "velocity_sampler"
            path.write_text(json.dumps({"version": 1, "pad_slots": slots, "search_percent": 80}), encoding="utf-8")
            settings, notice, usable = settings_file.load_checked(path)
            self.assertTrue(usable)
            self.assertEqual(settings.pad_slots, DEFAULT_SLOTS)
            self.assertEqual(settings.search_percent, 80)
            self.assertIn("Velocity Sampler no longer exists", notice)

    def test_new_groups_are_saved_and_read_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            slots = tuple(group.key for group in DIRECT_GROUPS[:6]) + DEFAULT_SLOTS[6:]
            settings_file.save(settings_file.Settings(slots), path)
            self.assertEqual(settings_file.load(path), (settings_file.Settings(slots), None))
        self.assertEqual({group.key for group in GROUPS if group.function >= 8}, {g.key for g in LISTED})
        self.assertNotEqual(DEFAULT_SETTINGS.pad_slots, tuple(g.key for g in DIRECT_GROUPS[:6]) + DEFAULT_SLOTS[6:])


if __name__ == "__main__":
    unittest.main()


class NoAutomaticPagingTest(unittest.TestCase):
    """The first press of a mode key only selects the group (user's wish, 23.12.2026): no page command, in no group."""

    def test_no_group_turns_a_page_when_it_is_selected_or_a_pad_is_pressed(self):
        for group in GROUPS:
            slots = [group.key] * 8
            controls = PadCommands(assignment_for(slots))
            for deck in (0, 1):
                sent = [*key(controls, deck, 0), *key(controls, deck, 0, 0), *pad(controls, deck, 0, 1)]
                page_notes = {spec.note + side for spec in pad_direct.PAGE_SPECS.values() for side in (0, 1)}
                self.assertFalse([p for p in sent if p[0] in pad_direct.DIRECT_STATUS and p[1] in page_notes], group.key)
                self.assertEqual(controls.pending, [], group.key)


class Rekordbox:
    """The page of Beat Jump on deck 1 as Rekordbox 7.2.14 keeps it: stops at both ends, writes its file at once."""

    def __init__(self, controls, page, writes=True):
        self.controls, self.page, self.writes, self.revision = controls, page, writes, 1
        self.file = self.revision, page
        self.spec = pad_direct.PAGE_SPECS[7]

    def receive(self, packets):
        for status, note, value in packets:
            if status == 0x9C and value and note in (self.spec.note, self.spec.note + 1):
                self.set(min(8, self.page + 1) if note == self.spec.note else max(0, self.page - 1))

    def set(self, page):
        self.page = page
        if self.writes:
            self.revision += 1
            self.file = self.revision, page


class PageFromRekordboxTest(unittest.TestCase):
    def start(self, page, writes=True, tell=True):
        self.controls = PadCommands()                                  # default: SLICER = Beat Jump
        self.now = 100.
        self.controls.clock = lambda: self.now
        self.rekordbox = Rekordbox(self.controls, page, writes)

        class File:
            @staticmethod
            def page(key, deck):
                return self.rekordbox.file if tell and key == "beat_jump" and deck == 0 else None
        self.controls.page_file = File
        self.press()                                                   # selects

    def press(self, wait=10.):
        packets = list(key(self.controls, 0, 2))
        key(self.controls, 0, 2, 0)
        self.rekordbox.receive(packets)
        self.now += wait
        self.rekordbox.receive(self.controls.poll(self.now))
        return self.rekordbox.page + 1

    def test_the_selection_leaves_the_page_and_cycling_starts_from_it(self):
        self.start(5)
        self.assertEqual(self.rekordbox.page, 5)
        self.assertEqual([self.press() for _ in range(9)], [7, 8, 9, 1, 2, 3, 4, 5, 6])

    def test_a_page_turned_with_the_mouse_is_known(self):
        self.start(2)
        self.assertEqual(self.press(), 4)
        self.rekordbox.set(8)
        self.assertEqual(self.press(), 1)                               # was on the last page: back to page 1

    def test_quick_presses_count_although_the_file_is_only_read_now_and_then(self):
        self.start(5)
        stale = self.rekordbox.file
        live_page = self.controls.page_file.page
        self.controls.page_file.page = staticmethod(lambda key, deck: stale if key == "beat_jump" else None)
        self.assertEqual([self.press(.2) for _ in range(3)], [7, 8, 9])
        self.press(3.)                                                  # the way back, still with the old file
        self.assertEqual(self.rekordbox.page, 0)
        self.assertEqual(self.press(3.), 2)                             # a file that never moved is not believed
        self.controls.page_file.page = staticmethod(live_page)
        self.assertEqual(self.press(3.), 3)

    def test_without_the_file_the_count_corrects_itself_after_one_way_back(self):
        for real in range(9):
            self.start(real, tell=False)
            seen = [self.press() for _ in range(5)]
            self.assertEqual(seen[-1], 1, real)                         # assumed page 5: the fifth press goes back
            self.assertEqual([self.press() for _ in range(9)], [2, 3, 4, 5, 6, 7, 8, 9, 1], real)

    def test_a_restart_of_rekordbox_forgets_the_own_count(self):
        self.start(5)
        self.press()
        flipped = self.controls.fx_flipped[0]
        self.controls.forget_pages()
        self.assertIs(self.controls.fx_flipped[0], flipped)             # PadLayout shares the sets
        self.assertEqual((self.controls.page, self.controls.turned_at), ([{}, {}], {}))
        self.rekordbox.set(1)
        self.press()                                                    # selects
        self.assertEqual(self.press(), 3)


PAGE_SPECS = pad_direct.PAGE_SPECS


class SharedSamplerBankTest(unittest.TestCase):
    """The Sampler bank exists once in Rekordbox: one page for both decks."""

    def setUp(self):
        self.now = 10.
        self.controls = PadCommands()
        self.controls.clock = lambda: self.now
        self.changes = []
        self.controls.on_page = lambda *args: self.changes.append(args)

    def tap(self, deck, device=3):
        down = key(self.controls, deck, device)
        self.now += .1
        key(self.controls, deck, device, 0)
        self.now += .1
        return down

    def test_turning_on_one_deck_turns_the_bank_of_both(self):
        self.tap(0)
        self.tap(1)                                   # both decks show the Sampler
        self.tap(0)                                   # page 2, pressed on deck 1
        self.assertEqual([self.controls.page[0][3], self.controls.page[1][3]], [1, 1])
        self.controls.poll(self.now + 1)
        self.tap(1)                                   # page 3, pressed on deck 2
        self.assertEqual([self.controls.page[0][3], self.controls.page[1][3]], [2, 2])
        self.assertEqual([change[2] for change in self.changes], [1, 2])

    def test_the_way_back_is_taken_once_and_a_press_on_the_other_deck_waits_for_it(self):
        self.tap(0)
        self.tap(1)
        for _ in range(3):                            # pages 2, 3, 4
            self.tap(0)
            self.controls.poll(self.now + 1)
        self.now += 1
        start = self.now
        sent = list(self.tap(1))                      # after the last page: three Page Left
        self.assertEqual([packet[:2] for packet in sent], [(0x9F, PAGE_SPECS[3].note + 1)])
        self.assertEqual([self.controls.page[0][3], self.controls.page[1][3]], [0, 0])
        self.now = start + .2
        later = list(key(self.controls, 0, 3))        # the other deck presses during the way back
        key(self.controls, 0, 3, 0)
        self.assertEqual(later, [])                   # it waits, nothing overtakes
        sent = self.controls.poll(start + 5)
        self.assertEqual([p[:2] for p in sent if p[2]],
                         [(0x9F, PAGE_SPECS[3].note + 1)] * 2 + [(0x9C, PAGE_SPECS[3].note)])
        self.assertEqual([self.controls.page[0][3], self.controls.page[1][3]], [1, 1])

    def test_beat_jump_and_the_other_groups_stay_per_deck(self):
        self.controls.page = [{7: 0}, {7: 0}]
        self.tap(0, 2)
        self.tap(1, 2)
        self.tap(0, 2)
        self.assertEqual([self.controls.page[0].get(7, 0), self.controls.page[1].get(7, 0)], [1, 0])
