import unittest
from time import perf_counter
from types import SimpleNamespace

from rekordjog500.__main__ import live
from rekordjog500.ddj_sx_protocol import SXGeometry
from rekordjog500.input_events import InputEvents
from rekordjog500.translate import Translator


class SXStateTest(unittest.TestCase):
    def native(self, *, vinyl=True):
        return Translator(ddj_sx_jog=True, ddj_sx_bend="native",
                          sx_geometry=SXGeometry(), vinyl=vinyl)

    def test_initial_feedback_releases_stale_normal_and_shift_touch_once(self):
        jig = self.native()
        self.assertEqual(jig.follow_vinyl(0, True), [(0x90, 0x36, 0), (0x90, 0x67, 0)])
        self.assertEqual(jig.follow_vinyl(0, True), [])
        self.assertEqual(jig.follow_vinyl(1, False), [(0x91, 0x36, 0), (0x91, 0x67, 0)])
        self.assertEqual(jig.feed((0xB2, 10, 1), .010), [(0xB1, 0x23, 66)])

    def test_surface_waits_for_confirmed_vinyl_mode_on_held_touch(self):
        jig = self.native(vinyl=False)
        jig.follow_vinyl(0, False)
        self.assertEqual(jig.feed((0x91, 8, 127), .01), [])
        self.assertEqual(jig.feed((0x91, 3, 127), .020), [(0x90, 0x17, 127), (0x90, 0x17, 0)])
        self.assertEqual(jig.feed((0xB1, 0x0A, 1), .022), [])
        self.assertEqual(jig.follow_vinyl(0, False), [])
        self.assertEqual(jig.follow_vinyl(0, True), [(0x90, 0x36, 127)])
        self.assertEqual(jig.feed((0xB1, 0x0A, 1), .045), [(0xB0, 0x22, 66)])
        jig.feed((0x91, 3, 0), .050)
        self.assertEqual(jig.feed((0x91, 3, 127), .060),
                         [(0x90, 0x36, 0), (0x90, 0x17, 127), (0x90, 0x17, 0)])
        self.assertEqual(jig.follow_vinyl(0, False), [])
        self.assertEqual(jig.feed((0xB1, 0x0A, 1), .090), [(0xB0, 0x23, 67)])

    def test_track_load_disarms_held_touch_only_on_the_affected_deck(self):
        jig = self.native()
        jig.follow_vinyl(0, True)
        jig.follow_vinyl(1, True)
        jig.feed((0x91, 0x08, 127), .01)
        jig.feed((0x92, 0x08, 127), .01)
        self.assertEqual(jig.track_loaded(0), [(0x90, 0x36, 0), (0x90, 0x67, 0)])
        self.assertEqual(jig.feed((0xB1, 10, 1), .020), [(0xB0, 0x23, 66)])
        self.assertEqual(jig.feed((0xB2, 10, 1), .020), [(0xB1, 0x22, 66)])
        self.assertEqual(jig.feed((0x91, 8, 127), .023), [])
        self.assertEqual(jig.feed((0x91, 8, 0), .024), [])
        self.assertEqual(jig.feed((0x91, 8, 127), .025), [(0x90, 0x36, 127)])

    def test_native_fallback_finishes_without_a_jog_generation(self):
        jig = self.native(vinyl=False)
        now = perf_counter()
        jig.follow_vinyl(0, False)
        jig.feed((0x91, 8, 127), now - .090)
        jig.feed((0x91, 3, 127), now - .080)
        fresh = []
        live(SimpleNamespace(events=InputEvents(touch="note"), error=None), jig, fresh.append,
             perf_counter() + .015)
        self.assertEqual(fresh, [(0x90, 0x36, 127)])
        self.assertEqual(jig.decks[0].vinyl_timeouts, 1)
        self.assertEqual(jig.follow_vinyl(0, True), [(0x90, 0x36, 0), (0x90, 0x36, 127)])
        self.assertEqual(jig.follow_vinyl(0, True), [])

    def test_contradictory_feedback_is_retained_and_late_ack_still_switches(self):
        jig = self.native(vinyl=False)
        jig.follow_vinyl(0, False)
        jig.feed((0x91, 8, 127), .010)
        jig.feed((0x91, 3, 127), .020)
        self.assertEqual(jig.follow_vinyl(0, False), [])
        self.assertEqual(jig.flush(.081), [])
        self.assertFalse(jig.decks[0].vinyl)
        self.assertEqual(jig.follow_vinyl(0, True), [(0x90, 0x36, 127)])

    def test_release_does_not_invalidate_jog_and_load_rising_edge_is_deck_local(self):
        events = InputEvents(touch="note", acknowledged_vinyl=True)
        events.put(0, 0, (0xB1, 9, 1))
        events.put(0, 0, (0x91, 3, 0))
        self.assertTrue(events.is_current(0, events.get(0).generation))
        self.assertEqual(events.get(0).message, (0x91, 3, 0))
        events.put(0, 0, (0xB1, 9, 1))
        events.put(0, 0, (0xB2, 9, 1))
        events.put_track_indicator(0, 0, True)
        events.put_track_indicator(0, 0, True)
        self.assertEqual(events.get(0).deck, 1)
        self.assertEqual(events.get(0).track_loaded, 0)
        self.assertEqual(events.drops, {"loaded-indicator": 1})
