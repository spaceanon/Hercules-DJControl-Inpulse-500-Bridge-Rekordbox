"""The pad lamps right after the assignment changed (profile, pad group) while the bridge runs, on both decks.

Slicer and Slicer Loop: Rekordbox reports their pads only while the mode is on. Direct groups (Key Shift, Stems, Active
Censor ...): Rekordbox reports only changes. Nothing may go to Rekordbox because of a new assignment.
"""
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "referenz")]

from rekordjog500.pad_direct import DIRECT_BY_KEY, DIRECT_STATUS, DirectLights, pad_note, weak_color
from rekordjog500.pad_groups import DEFAULT_SLOTS, assignment_for
from rekordjog500.pad_mapping import SLICER_COLOR, PadFeedback, dim_color
from rekordjog500.performance_feedback import MixerPadFeedback

WEAK = dim_color(SLICER_COLOR)


def slots(**changes):
    return tuple(changes.get(f"s{index}", key) for index, key in enumerate(DEFAULT_SLOTS))


class SlicerWaitsTest(unittest.TestCase):
    SELECTOR = {2: 0x20, 4: 0x6D}
    WIRE = {2: 0x20, 4: 0x60}                    # note of pad 1 as Rekordbox sends it

    def loaded(self):
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads)
        for deck in (0, 1):
            mixer.primary_load(deck, True, now=1)
            mixer.receive((0x9B, deck, 127), now=1.01)
        return pads, mixer

    def shown(self, pads, deck, bank):
        return [pads.pad_color((0x96 + deck, bank * 16 + pad)) for pad in range(8)]

    def test_weak_until_rekordbox_is_in_the_mode_then_exactly_what_it_reports(self):
        for deck in (0, 1):
            for bank, selector in self.SELECTOR.items():
                pads, mixer = self.loaded()
                pads.receive((0x90 + deck, 0x1B, 0x7F))                              # Rekordbox is in Hot Cue
                leds = pads.slicers_not_on()
                self.assertEqual({led for led in leds if led[1] >> 4 == bank and led[0] == 0x96 + deck},
                                 {(0x96 + deck, bank * 16 + pad, WEAK) for pad in range(8)})
                self.assertEqual(self.shown(pads, deck, bank), [WEAK] * 8)
                on = (0x90 + deck, selector, 0x7F)
                pads.receive(on)
                pads.slicer_is_on(on)
                for pad in range(8):                                                 # log 541.67: all blue
                    mixer.receive((0x97 + deck, self.WIRE[bank] + pad, 0x01))
                self.assertEqual(self.shown(pads, deck, bank), [SLICER_COLOR] * 8)
                mixer.receive((0x97 + deck, self.WIRE[bank] + 3, 0))                 # the slice that plays
                self.assertEqual(self.shown(pads, deck, bank)[3], WEAK if bank == 2 else 0)

    def test_what_was_left_over_from_the_last_time_is_not_shown(self):
        pads, mixer = self.loaded()
        pads.receive((0x91, 0x6D, 0x7F))
        for pad in range(8):
            mixer.receive((0x98, 0x60 + pad, 0x01))
        pads.receive((0x91, 0x69, 0x7F))                                             # Beat Jump: 60 to 67 stay as they are
        pads.slicers_not_on()
        self.assertEqual(self.shown(pads, 1, 4), [WEAK] * 8)
        leds = pads.slicer_is_on((0x91, 0x6D, 0x7F))                                 # back: nothing new is reported
        self.assertEqual({led[2] for led in leds}, {SLICER_COLOR})
        self.assertEqual(self.shown(pads, 1, 4), [SLICER_COLOR] * 8)

    def test_a_running_mode_that_only_moves_to_another_key_stays_as_reported(self):
        pads, mixer = self.loaded()
        pads.receive((0x90, 0x6D, 0x7F))
        mixer.receive((0x97, 0x62, 0x01))
        pads.slicers_not_on()
        self.assertEqual(self.shown(pads, 0, 4), [0, 0, SLICER_COLOR, 0, 0, 0, 0, 0])

    def test_a_lit_pad_also_proves_the_mode_an_unloaded_deck_stays_dark(self):
        pads, mixer = self.loaded()
        pads.slicers_not_on()                                                        # the mode is not known at all
        self.assertEqual(pads.slicer_is_on((0x97, 0x60, 0)), [])
        self.assertEqual(self.shown(pads, 0, 4), [WEAK] * 8)
        mixer.receive((0x97, 0x60, 0x01))
        self.assertTrue(pads.slicer_is_on((0x97, 0x60, 0x01)))
        self.assertEqual(self.shown(pads, 0, 4), [SLICER_COLOR, 0, 0, 0, 0, 0, 0, 0])
        mixer.primary_load(1, False, now=5)
        self.assertEqual(self.shown(pads, 1, 2) + self.shown(pads, 1, 4), [0] * 16)

    def test_without_a_change_nothing_is_different(self):
        pads, _mixer = self.loaded()
        self.assertEqual(pads.slicer_is_on((0x90, 0x6D, 0x7F)), [])
        self.assertEqual(self.shown(pads, 0, 4), [0] * 8)


class DirectGroupsRememberTest(unittest.TestCase):
    def test_a_group_that_gets_a_key_later_shows_what_rekordbox_said_before(self):
        for name in ("keyboard", "key_shift", "stems", "active_censor", "beat_loop"):
            group = DIRECT_BY_KEY[name]
            for deck in (0, 1):
                sent = {}
                lights = DirectLights(lambda led: sent.__setitem__(led[:2], led[2]))
                without = assignment_for(("hot_cue",) * 8)
                with_it = assignment_for(("hot_cue",) * 3 + (name,) + ("hot_cue",) * 4)
                note = pad_note(group.function, 0, 1)
                self.assertEqual(lights.reported(without, (DIRECT_STATUS[deck], note, 0x7F)), 0)
                lights.clear(without)
                lights.show(with_it)
                self.assertEqual(sent[0x96 + deck, 0x31], group.normal[1].color, name)
                self.assertEqual(sent[0x96 + deck, 0x32], weak_color(group.normal[2].color), name)
                self.assertEqual(sent[0x97 - deck, 0x31], weak_color(group.normal[1].color), name)   # the other deck
                lights.clear(with_it)
                lights.reported(without, (DIRECT_STATUS[deck], note, 0))
                lights.show(with_it)
                self.assertEqual(sent[0x96 + deck, 0x31], weak_color(group.normal[1].color), name)


class WholeBridgeTest(unittest.TestCase):
    """The complete bridge with pretended ports (no MIDI device, no Rekordbox)."""

    def test_both_decks_and_nothing_goes_to_rekordbox(self):
        import werkzeug

        with werkzeug.pretended_bridge(DEFAULT_SLOTS) as (devices, lamps, sent, assign):
            devices["S"].send((0x90, 0x0D, 0x7F))
            for deck in (0, 1):
                devices["S"].send((0x9B, deck, 0x7F))
                devices["R"].send((0x9B, deck, 0x7F))
                devices["S"].send((0x90 + deck, 0x22, 0x7F))                         # Rekordbox is in Sampler
                devices["H"].send((0x91 + deck, 0x12, 0x7F))                         # and so is the Hercules
                devices["H"].send((0x91 + deck, 0x12, 0))
            time.sleep(2.5)
            for name, bank, selector in (("slicer_loop", 6, 0x6D), ("slicer", 2, 0x20)):
                for packets in sent.values():
                    packets.clear()
                assign(slots(s3=name))
                time.sleep(1.6)
                for deck in (0, 1):
                    self.assertEqual([lamps.get((0x96 + deck, 0x30 + pad)) for pad in range(8)], [WEAK] * 8, (name, deck))
                self.assertEqual({port: packets for port, packets in sent.items() if packets}, {}, name)
                for deck in (0, 1):                                                  # now the user presses the key
                    devices["H"].send((0x91 + deck, 0x12, 0x7F))
                    devices["H"].send((0x91 + deck, 0x12, 0))
                    devices["S"].send((0x90 + deck, selector, 0x7F))
                    for pad in range(8):
                        devices["R"].send((0x97 + deck, bank * 16 + pad, 0 if pad == 5 else 1))
                time.sleep(.5)
                for deck in (0, 1):
                    self.assertIn((0x90 + deck, selector, 0x7F), sent["main"])
                    shown = [lamps.get((0x96 + deck, 0x30 + pad)) for pad in range(8)]
                    self.assertEqual(shown, [SLICER_COLOR] * 5 + [WEAK if name == "slicer" else 0] + [SLICER_COLOR] * 2)


if __name__ == "__main__":
    unittest.main()
