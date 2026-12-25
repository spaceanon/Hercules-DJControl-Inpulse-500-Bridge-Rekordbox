import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rekordjog500.pad_direct import fx_lower_target
from rekordjog500.pad_mapping import PAD_FX_FUNCTIONS
from rekordjog500 import settings as settings_file
from rekordjog500.live_settings import QUIET_S, LiveSettings, relight_leds
from rekordjog500.pad_groups import (DEFAULT_SLOTS, GROUPS, SLOT_LABELS, assignment_for)
from rekordjog500.pad_mapping import (BANKS, DEFAULT_ASSIGNMENT, DEVICE_BANK_FUNCTION, PadCommands,
                                      PadFeedback, PadLayout, ShiftLayer)
from rekordjog500.settings import DEFAULT_SETTINGS, Settings


def press(controls, deck, device, pad=None, layer=0, value=127):
    """The hardware message of a mode key (pad None) or of a pad of that device bank."""
    if pad is None:
        return controls.translate((0x91 + deck, 0x0F + device, value))
    return controls.translate((0x96 + deck, 16 * device + layer + pad, value))


class DefaultsTest(unittest.TestCase):
    def test_default_is_todays_arrangement(self):
        self.assertEqual(assignment_for(DEFAULT_SLOTS), DEFAULT_ASSIGNMENT)
        self.assertEqual(DEFAULT_ASSIGNMENT.device_bank_function, DEVICE_BANK_FUNCTION)
        self.assertEqual(DEFAULT_SLOTS, ("hot_cue", "pad_fx_1", "beat_jump", "sampler",
                                         "slicer_loop", "pad_fx_2", "slicer", "sampler"))
        self.assertEqual(len(SLOT_LABELS), 8)

    def test_every_group_names_a_real_bank(self):
        self.assertEqual({group.function for group in GROUPS if group.function < 8}, set(range(8)) - {6})
        self.assertEqual({group.function for group in GROUPS if group.function >= 8}, set(range(8, 15)))
        self.assertNotIn("velocity_sampler", [group.key for group in GROUPS])

    def test_default_translation_is_unchanged(self):
        """Pads, mode keys and lamps with the default assignment: exactly the Phase 27 result."""
        controls, layout = PadCommands(), PadLayout()
        for deck in (0, 1):
            for device, function in enumerate(DEVICE_BANK_FUNCTION):
                bank = BANKS[function]
                self.assertEqual(press(controls, deck, device), ((0x90 + deck, bank.selector, 127),))
                press(controls, deck, device, value=0)
                self.assertEqual(press(controls, deck, device, 3), ((0x97 + deck, bank.note_base + 3, 127),))
                press(controls, deck, device, 3, value=0)


class EveryGroupOnEverySlotTest(unittest.TestCase):
    def test_each_group_on_each_place(self):
        for group in (group for group in GROUPS if group.function < 8):
            for slot in range(8):
                slots = list(DEFAULT_SLOTS)
                slots[slot] = group.key
                assignment = assignment_for(slots)
                controls, layout = PadCommands(assignment), PadLayout(assignment)
                controls.fx_started = [set(range(8)), set(range(8))]   # the first Pad FX selection: test_fx_pages
                bank = BANKS[group.function]
                for deck in (0, 1):
                    with self.subTest(group=group.key, slot=slot, deck=deck):
                        self.assertEqual(press(controls, deck, slot), ((0x90 + deck, bank.selector, 127),))
                        press(controls, deck, slot, value=0)
                        for layer in (0, 8):
                            for pad in range(8):
                                enabled = layer == 0 or bank.shift_action
                                target = (0x97 + deck, bank.note_base + layer + pad)
                                if layer and group.function in PAD_FX_FUNCTIONS:      # effects 9 to 16
                                    target = fx_lower_target(deck, group.function, pad)
                                self.assertEqual(press(controls, deck, slot, pad, layer),
                                                 ((*target, 127),) if enabled else ())
                                press(controls, deck, slot, pad, layer, value=0)
                        # Lights: the pads and the key lamp of the group land on its places.
                        function = group.function
                        places = assignment.function_device_banks[function]
                        self.assertIn(slot, places)
                        layout.mode_pressed(deck, slot)           # a function on two places lights the pressed one
                        lamp = layout.to_device((0x91 + deck, 0x0F + function, 0x7F))
                        self.assertIn((0x91 + deck, 0x0F + slot, 0x7F), lamp)
                        pad_led = layout.to_device((0x96 + deck, 16 * function + 5, 0x74))
                        self.assertIn((0x96 + deck, 16 * slot + 5, 0x74), pad_led)
                        self.assertTrue(all(0 <= (note >> 4) < 8 for _, note, _ in pad_led))

    def test_replaced_group_has_no_more_place(self):
        slots = list(DEFAULT_SLOTS)
        slots[2] = "hot_cue"          # Beat Jump leaves the SLICER key
        assignment = assignment_for(slots)
        self.assertEqual(assignment.function_device_banks[7], ())
        self.assertEqual(PadLayout(assignment).to_device((0x96, 0x73, 0x74)), ())
        self.assertEqual(PadLayout(assignment).to_device((0x91, 0x0F + 7, 0x7F)), ())

    def test_shift_layer_still_mirrors_whatever_group_is_on_a_place(self):
        slots = list(DEFAULT_SLOTS)
        slots[0] = "beat_jump"
        layout, shift = PadLayout(assignment_for(slots)), ShiftLayer()
        packets = [p for led in layout.to_device((0x96, 16 * 7 + 1, 0x60)) for p in shift.expand(led)]
        self.assertIn((0x96, 16 * 0 + 1, 0x60), packets)
        self.assertIn((0x96, 16 * 0 + 9, 0x60), packets)      # the SHIFT layer of the same place


class DoubleAssignmentTest(unittest.TestCase):
    def test_same_group_on_two_places(self):
        slots = list(DEFAULT_SLOTS)
        slots[1] = "hot_cue"
        slots[5] = "hot_cue"
        assignment = assignment_for(slots)
        controls, layout = PadCommands(assignment), PadLayout(assignment)
        self.assertEqual(assignment.function_device_banks[0], (0, 1, 5))
        # The pads show on every place that carries the group.
        self.assertEqual({led[1] >> 4 for led in layout.to_device((0x96, 3, 0x60))}, {0, 1, 5})
        # Lamp: the key that was pressed last.
        layout.to_device((0x91, 0x0F, 0x7F))
        self.assertEqual(layout.mode_pressed(0, 5), ((0x91, 0x0F + 5, 0x7F), (0x91, 0x0F + 0, 0)))
        self.assertEqual(layout.to_device((0x91, 0x0F, 0x7F))[0], (0x91, 0x0F + 5, 0x7F))
        self.assertEqual(layout.mode_pressed(0, 5), ())
        # Both places press the same Rekordbox bank.
        self.assertEqual(press(controls, 0, 1, 2), press(controls, 0, 5, 2)[:0] or ((0x97, 2, 127),))
        press(controls, 0, 1, 2, value=0)
        self.assertEqual(press(controls, 0, 5, 2), ((0x97, 2, 127),))


class SettingsFileTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "RekordJog" / "settings.json"

    def test_missing_file_is_the_default_without_notice(self):
        self.assertEqual(settings_file.load(self.path), (DEFAULT_SETTINGS, None))

    def test_round_trip_and_version(self):
        slots = list(DEFAULT_SLOTS)
        slots[3] = "stems"
        settings_file.save(Settings(tuple(slots)), self.path)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], settings_file.SETTINGS_VERSION)
        self.assertEqual(settings_file.load(self.path), (Settings(tuple(slots)), None))

    def test_damaged_files_give_defaults_and_never_raise(self):
        cases = {"kaputt": "{nicht json", "leer": "", "liste": "[1, 2]", "ohne version": "{}",
                 "neue version": '{"version": 99}', "bool": '{"version": true}'}
        for name, text in cases.items():
            with self.subTest(name):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(text, encoding="utf-8")
                settings, notice = settings_file.load(self.path)
                self.assertEqual(settings, DEFAULT_SETTINGS)
                self.assertIn("defaults", notice)
        self.path.write_bytes(b"\xff\xfe\x00\xd8")
        self.assertEqual(settings_file.load(self.path)[0], DEFAULT_SETTINGS)

    def test_unreadable_path_is_the_default(self):
        self.path.mkdir(parents=True)          # a folder where the file should be
        settings, notice = settings_file.load(self.path)
        self.assertEqual(settings, DEFAULT_SETTINGS)
        self.assertIn("defaults", notice)

    def test_partly_wrong_file_keeps_the_good_places(self):
        slots = list(DEFAULT_SLOTS)
        slots[0] = "sampler"
        slots[1] = "gibt es nicht"
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"version": 1, "pad_slots": slots}), encoding="utf-8")
        settings, notice = settings_file.load(self.path)
        self.assertEqual(settings.pad_slots[0], "sampler")
        self.assertEqual(settings.pad_slots[1], DEFAULT_SLOTS[1])
        self.assertIn("LOOP", notice)
        self.path.write_text(json.dumps({"version": 1, "pad_slots": ["hot_cue"]}), encoding="utf-8")
        self.assertEqual(settings_file.load(self.path)[0], DEFAULT_SETTINGS)

    def test_write_is_atomic(self):
        settings_file.save(DEFAULT_SETTINGS, self.path)
        before = self.path.read_text(encoding="utf-8")
        slots = list(DEFAULT_SLOTS)
        slots[0] = "sampler"
        with mock.patch("rekordjog500.settings.os.replace", side_effect=OSError("Absturz")):
            with self.assertRaises(OSError):
                settings_file.save(Settings(tuple(slots)), self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["settings.json"])

    def test_default_location_is_under_localappdata(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Beispiel\Local"}):
            self.assertEqual(settings_file.settings_path(), Path(r"C:\Beispiel\Local") / "RekordJog" / "settings.json")


class RelightTest(unittest.TestCase):
    def test_moved_group_goes_dark_at_the_old_place_and_lights_at_the_new(self):
        slots = list(DEFAULT_SLOTS)
        slots[2], slots[0] = "hot_cue", "beat_jump"        # swap Hot Cue and Beat Jump
        new = assignment_for(slots)
        lit = [(0x96, 0x03, 0x60), (0x96, 0x74, 0x74), (0x91, 0x0F, 0x7F)]   # Hot Cue pad 4, Beat Jump pad 5, Hot Cue key
        packets = relight_leds(DEFAULT_ASSIGNMENT, new, lit)
        off = [led for led, device in packets if device]
        on = [led for led, device in packets if not device]
        self.assertIn((0x91, 0x0F, 0), off)       # the key lamp of Hot Cue leaves its key
        self.assertIn((0x96, 0x03, 0), off)       # old Hot Cue place 0
        self.assertIn((0x96, 0x24, 0), off)       # old Beat Jump place 2
        self.assertEqual(on, lit)
        layout = PadLayout(new)
        self.assertEqual(layout.to_device((0x96, 0x03, 0x60)), ((0x96, 0x23, 0x60),))   # Hot Cue now on place 2
        self.assertEqual(layout.to_device((0x96, 0x74, 0x74)), ((0x96, 0x04, 0x74),))   # Beat Jump on place 0

    def test_unchanged_places_are_not_blanked(self):
        slots = list(DEFAULT_SLOTS)
        slots[1] = "slicer"
        packets = relight_leds(DEFAULT_ASSIGNMENT, assignment_for(slots), [(0x96, 0x03, 0x60)])
        self.assertEqual([led for led, device in packets if device], [])


class LiveChangeTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "settings.json"
        self.pads, self.layout, self.feedback = PadCommands(), PadLayout(), PadFeedback()
        self.reports, self.relit = [], []
        self.jog = [None]
        self.now = [100.]
        self.live = LiveSettings(self.path, self.pads, self.layout, self.relit.append,
                                 jog_active_at=lambda: self.jog[0], report=self.reports.append,
                                 clock=lambda: self.now[0])

    def write(self, **changes):
        slots = list(DEFAULT_SLOTS)
        for index, key in changes.items():
            slots[int(index[1:])] = key
        settings_file.save(Settings(tuple(slots)), self.path)
        self.live.check()

    def test_start_uses_the_file_and_reports_damage(self):
        self.path.write_text("{kaputt", encoding="utf-8")
        self.live.start()
        self.addCleanup(self.live.close)
        self.assertEqual(self.pads.assignment, DEFAULT_ASSIGNMENT)
        self.assertIn("defaults", self.reports[0])

    def test_start_applies_saved_places(self):
        settings_file.save(Settings(("sampler",) + DEFAULT_SLOTS[1:]), self.path)
        self.live.start()
        self.addCleanup(self.live.close)
        self.assertEqual(self.pads.assignment.device_bank_function[0], 3)
        self.assertEqual(self.layout.assignment, self.pads.assignment)

    def test_change_takes_effect_without_restart(self):
        self.live.signature = self.live.stat()
        self.write(s0="sampler")
        self.assertTrue(self.live.poll())
        self.assertEqual(press(self.pads, 0, 0), ((0x90, 0x22, 127),))     # the HOT CUE key now calls the Sampler
        self.assertEqual(len(self.relit), 1)
        self.assertIn("Pad assignment applied", self.reports[-1])
        self.assertFalse(self.live.poll())                                 # nothing pending any more

    def test_held_pad_delays_the_change_until_release(self):
        self.live.signature = self.live.stat()
        press(self.pads, 0, 2, 4)
        self.write(s2="hot_cue")
        self.assertFalse(self.live.poll())
        self.assertEqual(self.pads.assignment, DEFAULT_ASSIGNMENT)
        self.assertEqual(press(self.pads, 0, 2, 4, value=0), ((0x97, 0x44, 0),))   # released on the old bank
        self.assertTrue(self.live.poll())
        self.assertEqual(press(self.pads, 0, 2, 4), ((0x97, 4, 127),))

    def test_held_mode_key_also_delays(self):
        self.live.signature = self.live.stat()
        press(self.pads, 1, 1)
        self.write(s1="slicer")
        self.assertFalse(self.live.poll())
        press(self.pads, 1, 1, value=0)
        self.assertTrue(self.live.poll())

    def test_moving_jogwheel_delays_the_change(self):
        self.live.signature = self.live.stat()
        self.write(s3="hot_cue")
        self.jog[0] = self.now[0] - QUIET_S / 2
        self.assertFalse(self.live.poll())
        self.now[0] += QUIET_S
        self.assertTrue(self.live.poll())

    def test_only_the_last_saved_version_counts(self):
        self.live.signature = self.live.stat()
        self.write(s0="slicer")
        self.write(s0="sampler", s1="slicer")
        self.assertTrue(self.live.poll())
        self.assertEqual(self.pads.assignment.device_bank_function[:2], (3, 2))

    def test_damaged_file_in_operation_keeps_the_assignment_and_reports_once(self):
        self.live.signature = self.live.stat()
        self.write(s0="sampler")
        self.live.poll()
        self.path.write_text("{kaputt", encoding="utf-8")
        self.live.check()
        self.live.poll()
        self.assertEqual(self.pads.assignment.device_bank_function[0], 3)
        self.assertEqual([r for r in self.reports if "is damaged" in r].__len__(), 1)

    def test_same_settings_change_nothing(self):
        self.live.signature = self.live.stat()
        settings_file.save(DEFAULT_SETTINGS, self.path)
        self.live.check()
        self.assertFalse(self.live.poll())
        self.assertEqual(self.relit, [])


if __name__ == "__main__":
    unittest.main()
