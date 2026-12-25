import unittest

from rekordjog500.beat_feedback import (DeckNumbers, NUMBER_RUN_HOLD_S, TRACK_END_FAST_S, TRACK_END_SLOW_S,
                                        BEAT_MATCH_ENTER_MS, BEAT_MATCH_EXIT_MS, GUIDE_BEAT_OK, GUIDE_FWD,
                                        GUIDE_HOLD_S, GUIDE_NOTES, GUIDE_REV, GUIDE_TEMPO_UP,
                                        GUIDE_TEMPO_OK, GUIDE_TEMPO_DOWN, TEMPO_MATCH_ENTER_BPM,
                                        TEMPO_MATCH_EXIT_BPM, BeatFeedback, BeatGuide, Hysteresis)
from rekordjog500.controller_mapping import LedFeedback
from rekordjog500.beat_source import BeatState


def beat(bpm=128., phase=.3, running=True, beat_s=None):
    return BeatState(running, 2, phase, (60 / bpm) if beat_s is None and running else beat_s, bpm, 10., 1.)


def lit(result):
    return {(status, note) for (status, note), value in result.items() if value}


class HysteresisTest(unittest.TestCase):
    def test_match_needs_a_dead_band_and_a_hold_time(self):
        h = Hysteresis(.1, .2, "up", "down", hold=.25)
        self.assertEqual(h.update(.05, 0), "match")
        self.assertEqual(h.update(.15, .1), "match")          # inside the band: no change
        self.assertEqual(h.update(.25, .2), "match")          # outside, but not held yet
        self.assertEqual(h.update(.25, .3), "match")
        self.assertEqual(h.update(.25, .46), "up")            # held 0.26 s
        self.assertEqual(h.update(.15, .6), "up")             # between enter and exit: arrow stays
        self.assertEqual(h.update(.05, .7), "up")
        self.assertEqual(h.update(.05, .96), "match")
        self.assertEqual(h.update(-.3, 1.0), "match")
        self.assertEqual(h.update(-.3, 1.3), "down")

    def test_a_short_glitch_does_not_flicker(self):
        h = Hysteresis(.1, .2, "up", "down", hold=.25)
        h.update(0, 0)
        for step in range(1, 40):
            value = .5 if step % 8 == 0 else 0
            self.assertEqual(h.update(value, step * .01), "match")


class BeatGuideTest(unittest.TestCase):
    def run_guide(self, guide, states, master, start=0.):
        result = {}
        for step in range(40):
            result = guide.leds(states, master, start + step * .01)
        return result

    def test_slow_follower_gets_tempo_up_on_its_own_deck_only(self):
        guide = BeatGuide()
        result = self.run_guide(guide, [beat(128.), beat(126.)], 0)
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_DOWN)})
        guide = BeatGuide()
        result = self.run_guide(guide, [beat(126.), beat(128.)], 1)
        self.assertEqual(lit(result), {(0x91, GUIDE_TEMPO_DOWN)})

    def test_fast_follower_gets_tempo_down(self):
        result = self.run_guide(BeatGuide(), [beat(128.), beat(131.)], 0)
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_UP)})

    def test_matching_tempo_shows_ok_and_beat_arrows_follow_the_phase(self):
        guide = BeatGuide()
        # follower 40 ms ahead of the master beat (0.468 s beat): it must move back
        ahead = self.run_guide(guide, [beat(128., .30), beat(128., .30 + .04 / (60 / 128))], 0)
        self.assertEqual(lit(ahead), {(0x92, GUIDE_TEMPO_OK), (0x92, GUIDE_REV)})
        behind = self.run_guide(BeatGuide(), [beat(128., .50), beat(128., .50 - .04 / (60 / 128))], 0)
        self.assertEqual(lit(behind), {(0x92, GUIDE_TEMPO_OK), (0x92, GUIDE_FWD)})
        aligned = self.run_guide(BeatGuide(), [beat(128., .50), beat(128., .505)], 0)
        self.assertEqual(lit(aligned), {(0x92, GUIDE_TEMPO_OK), (0x92, GUIDE_BEAT_OK)})

    def test_phase_wraps_around_the_beat_edge(self):
        result = self.run_guide(BeatGuide(), [beat(128., .995), beat(128., .005)], 0)   # 4.7 ms apart across the beat edge
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_OK), (0x92, GUIDE_BEAT_OK)})

    def test_no_beat_arrows_while_the_tempo_is_off(self):
        result = self.run_guide(BeatGuide(), [beat(128., .2), beat(120., .7)], 0)
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_DOWN)})

    def test_roles_with_a_master_and_without_one(self):
        # With a master the other deck shows the hints, also when one deck stands still (tempo only).
        stopped = beat(126., running=False)
        self.assertEqual(lit(self.run_guide(BeatGuide(), [beat(128.), stopped], 0)),
                         {(0x92, GUIDE_TEMPO_DOWN)})
        self.assertEqual(lit(self.run_guide(BeatGuide(), [beat(128., running=False), beat(126.)], 0)),
                         {(0x92, GUIDE_TEMPO_DOWN)})
        # Nothing runs, a deck is missing, tempo unknown: no hint.
        self.assertEqual(self.run_guide(BeatGuide(), [beat(128., running=False), stopped], 0), {})
        self.assertEqual(self.run_guide(BeatGuide(), [beat(128.), None], 0), {})
        unknown = BeatState(True, 2, .3, .47, None, 10., 1.)
        self.assertEqual(self.run_guide(BeatGuide(), [beat(128.), unknown], 0), {})
        # No master and not both running: no hint. No master and both running: the later one.
        self.assertEqual(self.run_guide(BeatGuide(), [beat(128.), stopped], None), {})
        guide = BeatGuide()
        self.run_guide(guide, [beat(128.), beat(126., running=False)], None)
        self.assertEqual(lit(self.run_guide(guide, [beat(128.), beat(126.)], None, start=1.)),
                         {(0x92, GUIDE_TEMPO_DOWN)})   # deck 2 started last: it shows the hints
        guide = BeatGuide()
        self.run_guide(guide, [beat(128., running=False), beat(126.)], None)
        self.assertEqual(lit(self.run_guide(guide, [beat(128.), beat(126.)], None, start=1.)),
                         {(0x91, GUIDE_TEMPO_UP)})     # deck 1 started last: it is faster, so it must slow down

    def test_a_deck_without_beat_grid_gets_the_tempo_but_no_beat_align(self):
        gridless = BeatState(True, None, None, None, 128., 10., 1.)
        result = self.run_guide(BeatGuide(), [beat(128., .3), gridless], 0)
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_OK)})
        result = self.run_guide(BeatGuide(), [gridless, beat(130., .3)], 0)
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_UP)})

    def test_fwd_and_rev_signs_also_at_the_beat_change(self):
        # lag = turn the jog forward (FWD), ahead = turn it back (REV)
        cases = (((.50, .40), GUIDE_FWD), ((.40, .50), GUIDE_REV),
                 ((.02, .94), GUIDE_FWD),     # follower just before the beat, master just after
                 ((.97, .06), GUIDE_REV),     # follower just after the beat, master just before
                 ((.995, .005), GUIDE_BEAT_OK), ((.005, .995), GUIDE_BEAT_OK))
        for (master_phase, follower_phase), lamp in cases:
            for master in (0, 1):
                states = [beat(128., master_phase), beat(128., follower_phase)]
                if master == 1:
                    states.reverse()
                result = self.run_guide(BeatGuide(), states, master)
                self.assertEqual(lit(result), {(0x91 + 1 - master, GUIDE_TEMPO_OK), (0x91 + 1 - master, lamp)},
                                 (master_phase, follower_phase, master))

    def test_beat_align_needs_both_decks_running(self):
        result = self.run_guide(BeatGuide(), [beat(128., .5), beat(128., .2, running=False)], 0)
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_OK)})

    def test_constants_have_a_real_dead_band(self):
        self.assertLess(TEMPO_MATCH_ENTER_BPM, TEMPO_MATCH_EXIT_BPM)
        self.assertLess(BEAT_MATCH_ENTER_MS, BEAT_MATCH_EXIT_MS)
        self.assertGreater(GUIDE_HOLD_S, 0)


def playing(position, length=300., running=True, rate=1.):
    return BeatState(running, 1, .5, .47, 128., position, rate if running else 0., length)


class DeckNumbersTest(unittest.TestCase):
    def run_numbers(self, numbers, states, start, seconds, step=.01):
        history = []
        for index in range(int(seconds / step)):
            now = start + index * step
            history.append((now, numbers.wanted(states(now), now)[0]))
        return history

    def test_number_follows_on_air_and_play(self):
        numbers = DeckNumbers()
        self.assertEqual(numbers.wanted([playing(10.), None], 0.), [None, None])      # On Air unknown
        numbers.set_on_air(0, 4)                                                       # BB 04 04
        self.assertEqual(numbers.wanted([playing(10.), None], 0.)[0], True)
        self.assertEqual(numbers.wanted([None, None], 0.1)[0], False)                  # nothing known about a track
        numbers.set_loaded(0, True)
        self.assertEqual(numbers.wanted([None, None], 0.1)[0], True)                   # no beat source: On Air + loaded
        numbers.set_on_air(0, 0)
        self.assertEqual(numbers.wanted([playing(10.), None], 0.2)[0], False)          # fader closed
        numbers.set_on_air(0, 127)
        self.assertEqual(numbers.wanted([playing(10.), None], 0.3)[0], True)

    def test_empty_deck_is_always_dark_even_with_the_fader_open(self):
        numbers = DeckNumbers()
        numbers.set_on_air(0, 4)
        numbers.set_loaded(0, False)                    # 9B 00 00: empty deck
        for state in (None, playing(0., running=False), playing(5.)):
            self.assertFalse(numbers.wanted([state, None], 1.)[0])
        numbers.set_loaded(0, True)                     # 9B 00 7F: track loaded
        self.assertTrue(numbers.wanted([playing(5.), None], 1.1)[0])
        numbers.set_loaded(0, False)                    # track ejected while playing
        self.assertFalse(numbers.wanted([playing(5.), None], 1.2)[0])

    def test_pause_goes_out_at_once_when_the_play_lamp_goes_off(self):
        numbers = DeckNumbers()
        numbers.set_on_air(0, 4)
        numbers.set_loaded(0, True)
        numbers.set_play_led(0, True)
        self.assertTrue(numbers.wanted([playing(10.), None], 5.)[0])
        numbers.set_play_led(0, False)                  # PLAY lamp off = pause, track still moving for a moment
        self.assertFalse(numbers.wanted([playing(10.), None], 5.01)[0])      # no hold time
        numbers.set_play_led(0, True)                   # blink on-phase while paused: still not running
        self.assertFalse(numbers.wanted([playing(10., running=False), None], 5.5)[0])
        self.assertFalse(numbers.wanted([playing(10., running=False), None], 6.5)[0])
        self.assertTrue(numbers.wanted([playing(10.), None], 7.)[0])         # playing again
        self.assertTrue(numbers.wanted([playing(10.), None], 7.5)[0])

    def test_a_held_platter_keeps_the_number_on_until_pause_or_release_hold(self):
        touched = [False, False]
        numbers = DeckNumbers(lambda deck: touched[deck])
        numbers.set_on_air(0, 4)
        numbers.set_loaded(0, True)
        numbers.set_play_led(0, True)
        self.assertTrue(numbers.wanted([playing(10.), None], 0.)[0])
        touched[0] = True
        for step in range(1, 50):                       # held still for 5 s, track does not move
            self.assertTrue(numbers.wanted([playing(10., running=False), None], step * .1)[0], step)
        touched[0] = False                              # released: short hold, no flicker, then off
        self.assertTrue(numbers.wanted([playing(10., running=False), None], 5.0)[0])
        self.assertTrue(numbers.wanted([playing(10.), None], 5.2)[0])
        self.assertFalse(numbers.wanted([playing(10., running=False), None], 7.)[0])
        touched[0] = True
        numbers.set_play_led(0, False)                  # pause while touched: off
        self.assertFalse(numbers.wanted([playing(10., running=False), None], 8.)[0])

    def test_pause_switches_off_but_short_stops_do_not_flicker(self):
        numbers = DeckNumbers()
        numbers.set_on_air(0, 4)
        history = self.run_numbers(numbers, lambda now: [playing(10., running=now < 5. or 5.4 < now < 5.6), None], 4., 1.2)
        self.assertTrue(all(value for now, value in history if now < 5. + NUMBER_RUN_HOLD_S - .02))   # stop 0.4 s / 0.2 s
        history = self.run_numbers(numbers, lambda now: [playing(10., running=False), None], 6., 2.)
        self.assertFalse(history[-1][1])                                              # real pause: off
        self.assertTrue(numbers.wanted([playing(10.), None], 8.1)[0])                 # plays again: on

    def test_no_blinking_without_reliable_length_or_far_from_the_end(self):
        numbers = DeckNumbers()
        numbers.set_on_air(0, 4)
        for state in (playing(299., length=None), playing(100.)):
            history = self.run_numbers(numbers, lambda now: [state, None], 0., 3.)
            self.assertTrue(all(value for _, value in history))

    def test_slow_and_fast_blinking_in_real_time_at_the_current_tempo(self):
        numbers = DeckNumbers()
        numbers.set_on_air(0, 4)
        # 25 s of track left at rate 1: slow blink, once per second
        history = self.run_numbers(numbers, lambda now: [playing(275. + now), None], 0., 4.)
        edges = sum(1 for (_, a), (_, b) in zip(history, history[1:]) if a and not b)
        self.assertEqual(edges, 4)
        # 8 s left: fast, four times per second
        history = self.run_numbers(numbers, lambda now: [playing(292. + now), None], 0., 2.)
        edges = sum(1 for (_, a), (_, b) in zip(history, history[1:]) if a and not b)
        self.assertEqual(edges, 8)
        # Faster playback shortens the real time: 40 s of track at rate 2 = 20 s -> blinks
        self.assertAlmostEqual(DeckNumbers.remaining_s(playing(260., rate=2.)), 20.)
        self.assertEqual(sum(1 for _, v in self.run_numbers(numbers, lambda now: [playing(260. + 2 * now, rate=2.), None], 0., 3.)
                             if not v) > 0, True)
        # Slower playback: 40 s at rate .8 = 50 s -> still steady
        history = self.run_numbers(numbers, lambda now: [playing(260. + .8 * now, rate=.8), None], 0., 2.)
        self.assertTrue(all(value for _, value in history))

    def test_warning_stops_on_jump_back_new_track_and_reverse(self):
        numbers = DeckNumbers()
        numbers.set_on_air(0, 4)
        near = self.run_numbers(numbers, lambda now: [playing(285.), None], 0., 1.)
        self.assertFalse(all(v for _, v in near))
        self.assertTrue(numbers.wanted([playing(100.), None], 1.1)[0])                # cue jump back
        self.assertTrue(numbers.wanted([playing(285., length=900.), None], 1.2)[0])   # new, longer track
        self.assertIsNone(DeckNumbers.remaining_s(playing(285., rate=-1.)))           # backwards: no countdown
        self.assertIsNone(DeckNumbers.remaining_s(playing(285., running=False)))
        self.assertIsNone(DeckNumbers.remaining_s(playing(301.)))                     # beyond the end: nothing to warn about

    def test_constants(self):
        self.assertEqual((TRACK_END_SLOW_S, TRACK_END_FAST_S), (30., 10.))


class NumberFeedbackTest(unittest.TestCase):
    def test_lamp_packets_only_on_change_and_nothing_before_on_air_is_known(self):
        sent, numbers = [], DeckNumbers()
        feedback = BeatFeedback(Source(playing(10.), playing(10.)), Flags(None), sent.append, numbers=numbers)
        feedback.tick(0.)
        self.assertEqual(sent, [])
        numbers.set_on_air(1, 4)
        for step in range(5):
            feedback.tick(.01 * step)
        self.assertEqual(sent, [(0x92, 0x30, 127)])
        numbers.set_on_air(1, 0)
        feedback.tick(.1)
        self.assertEqual(sent[-1], (0x92, 0x30, 0))


class OnAirRoutingTest(unittest.TestCase):
    def test_sink_takes_over_the_number_lamp_but_not_other_lamps(self):
        feedback = LedFeedback(mixer=True, decks=True, effects=True)
        calls = []
        feedback.on_air_sink = lambda deck, value: calls.append((deck, value))
        self.assertFalse(feedback.hardware_packets((0xBB, 5, 4)))
        self.assertEqual(calls, [(1, 4)])
        feedback.on_air_sink = None
        self.assertEqual(list(feedback.hardware_packets((0xBB, 5, 4))), [(0x92, 0x30, 127)])


class Flags:
    def __init__(self, deck):
        self.deck_value = deck

    def deck(self):
        return self.deck_value


class Source:
    def __init__(self, *states):
        self.states = list(states)

    def state(self, deck, now=None):
        return self.states[deck]


def lamps(sent):
    """Last value per guide lamp, the Guide button lamp left out; only lit lamps and changes matter."""
    result = {}
    for status, note, value in sent:
        if (status, note) != (0x90, 0x01):
            result[status, note] = value
    return {address: value for address, value in result.items() if value}


class GuideDiagnosticsTest(unittest.TestCase):
    def feedback(self, states, master):
        lines = []
        feedback = BeatFeedback(Source(*states), Flags(master), lambda packet: None, guide=BeatGuide(),
                                report=lines.append)
        return feedback, lines

    def test_one_line_per_change_with_reason(self):
        feedback, lines = self.feedback([beat(128.), beat(128.1, .5)], 0)
        for step in range(300):
            feedback.tick(step * .01)
        self.assertEqual(len(lines), 1, lines)         # steady state: one line, not one per tick
        self.assertIn("Guide | Master 1 | reference 1 | shows 2", lines[-1])
        self.assertIn("Tempo-OK", lines[-1])

    def test_small_drift_without_a_change_of_lamps_writes_nothing(self):
        states = [beat(128.), beat(128.1, .5)]
        feedback, lines = self.feedback(states, 0)
        for step in range(100):
            feedback.tick(step * .01)
        for bpm in (128.05, 128.08, 127.95, 128.04):
            states[1] = beat(bpm, .5)
            for step in range(100, 140):
                feedback.tick(step * .01)
        self.assertEqual(len(lines), 1, lines)

    def test_reason_when_nothing_is_shown(self):
        feedback, lines = self.feedback([beat(128.), None], 0)
        feedback.tick(0.)
        self.assertIn("no beat source data for deck 2", lines[-1])
        self.assertIn("LEDs none", lines[-1])
        feedback, lines = self.feedback([beat(128.), beat(126., running=False)], None)
        feedback.tick(0.)
        self.assertIn("no master and not both decks running", lines[-1])

    def test_a_failing_report_never_disturbs_the_lamps(self):
        sent = []
        def broken(text):
            raise OSError(text)
        feedback = BeatFeedback(Source(beat(128.), beat(126.)), Flags(0), sent.append, guide=BeatGuide(),
                                report=broken)
        for step in range(40):
            feedback.tick(step * .01)
        self.assertIn((0x92, GUIDE_TEMPO_DOWN, 127), sent)


class GuideToleranceTest(unittest.TestCase):
    def test_hand_set_fader_values_count_as_matching(self):
        for diff in (.02, .08, -.1, .0):
            result = BeatGuideTestHelper.run(128., 128. - diff)
            self.assertIn((0x92, GUIDE_TEMPO_OK), lit(result), diff)
        for diff, lamp in ((.3, GUIDE_TEMPO_DOWN), (-.3, GUIDE_TEMPO_UP)):
            result = BeatGuideTestHelper.run(128., 128. - diff)
            self.assertEqual(lit(result), {(0x92, lamp)}, diff)

    def test_leaving_the_match_needs_the_exit_value(self):
        guide = BeatGuide()
        states = lambda bpm: [beat(128.), beat(bpm)]
        for step in range(40):
            guide.leds(states(128.), 0, step * .01)
        for step in range(40):
            result = guide.leds(states(127.87), 0, 1. + step * .01)       # .13 BPM: inside the band
        self.assertIn((0x92, GUIDE_TEMPO_OK), lit(result))
        for step in range(40):
            result = guide.leds(states(127.8), 0, 2. + step * .01)        # .2 BPM: beyond the exit value
        self.assertEqual(lit(result), {(0x92, GUIDE_TEMPO_DOWN)})

    def test_beat_align_enters_at_8_ms_and_leaves_beyond_15_ms(self):
        ms = lambda value: .5 + value / 1000 / (60 / 128)       # follower phase for a lead of `value` ms
        guide = BeatGuide()
        for step in range(40):
            result = guide.leds([beat(128., .5), beat(128., ms(7))], 0, step * .01)
        self.assertIn((0x92, GUIDE_BEAT_OK), lit(result))        # 7 ms: green
        guide = BeatGuide()
        for step in range(40):
            result = guide.leds([beat(128., .5), beat(128., ms(10))], 0, step * .01)
        self.assertIn((0x92, GUIDE_REV), lit(result))            # 10 ms from the start: arrow
        for step in range(40):
            result = guide.leds([beat(128., .5), beat(128., ms(7))], 0, 1. + step * .01)
        self.assertIn((0x92, GUIDE_BEAT_OK), lit(result))
        for step in range(40):
            result = guide.leds([beat(128., .5), beat(128., ms(13))], 0, 2. + step * .01)
        self.assertIn((0x92, GUIDE_BEAT_OK), lit(result))        # 13 ms: still green (exit 15)
        for step in range(40):
            result = guide.leds([beat(128., .5), beat(128., ms(17))], 0, 3. + step * .01)
        self.assertIn((0x92, GUIDE_REV), lit(result))            # 17 ms: arrow again


class BeatGuideTestHelper:
    @staticmethod
    def run(reference_bpm, follower_bpm):
        guide, result = BeatGuide(), {}
        for step in range(40):
            result = guide.leds([beat(reference_bpm), beat(follower_bpm)], 0, step * .01)
        return result


class GuideFeedbackTest(unittest.TestCase):
    def make(self, master=0):
        sent = []
        feedback = BeatFeedback(Source(beat(128.), beat(126.)), Flags(master), sent.append, guide=BeatGuide())
        return feedback, sent

    def test_lamps_are_sent_at_once_without_any_switch_and_never_90_01(self):
        feedback, sent = self.make()
        for step in range(40):
            feedback.tick(step * .01)
        self.assertEqual(lamps(sent), {(0x92, GUIDE_TEMPO_DOWN): 127})
        self.assertFalse([packet for packet in sent if packet[:2] == (0x90, 0x01)])

    def test_all_lamps_are_sent_in_full_after_press_and_release(self):
        feedback, sent = self.make()
        for step in range(40):
            feedback.tick(step * .01)
        sent.clear()
        feedback.guide_button(1.0)                       # press: now and once more after 0.15 s
        feedback.tick(1.0)
        self.assertEqual(len(sent), 12)                  # every lamp of both decks
        self.assertIn((0x92, GUIDE_TEMPO_DOWN, 127), sent)
        self.assertIn((0x91, GUIDE_FWD, 0), sent)
        sent.clear()
        feedback.tick(1.05)
        self.assertEqual(sent, [])
        feedback.tick(1.16)                              # delayed resend of the press
        self.assertEqual(len(sent), 12)
        sent.clear()
        feedback.guide_button(1.30)                      # release
        feedback.tick(1.30)
        self.assertEqual(len(sent), 12)
        sent.clear()
        feedback.tick(1.36)
        self.assertEqual(sent, [])
        feedback.tick(1.46)
        self.assertEqual(len(sent), 12)

    def test_any_sequence_of_presses_keeps_the_right_lamps_and_never_sends_90_01(self):
        feedback, sent = self.make()
        now = 0.
        for presses in ((1,), (1, 1), (1, 1, 1), (2, 1, 3)):
            for count in presses:
                for _ in range(count):
                    feedback.guide_button(now)           # press
                    feedback.tick(now)
                    now += .05
                    feedback.guide_button(now)           # release
                    now += .3
                    for _ in range(40):
                        feedback.tick(now)
                        now += .01
        self.assertEqual(lamps(sent), {(0x92, GUIDE_TEMPO_DOWN): 127})
        self.assertEqual([packet for packet in sent if packet[2] and packet[:2] != (0x92, GUIDE_TEMPO_DOWN)], [])
        self.assertFalse([packet for packet in sent if packet[:2] == (0x90, 0x01)])

    def test_lamps_are_refreshed_about_once_a_second_with_nothing_else_between(self):
        feedback, sent = self.make()
        feedback.tick(0.0)
        sent.clear()
        counts = []
        for step in range(1, 301):
            feedback.tick(step * .01)
            counts.append(len(sent))
        self.assertEqual(len([1 for a, b in zip([0] + counts, counts) if b > a]), 3)   # refreshes at 1 s, 2 s and 3 s
        self.assertTrue(all(packet[0] in (0x91, 0x92) for packet in sent))

    def test_nothing_to_show_sends_dark_lamps_only(self):
        sent = []
        feedback = BeatFeedback(Source(beat(128.), None), Flags(0), sent.append, guide=BeatGuide())
        feedback.tick(0.)
        self.assertTrue(sent and all(value == 0 and status in (0x91, 0x92) for status, _, value in sent))

    def test_clear_returns_the_lit_lamps_for_shutdown(self):
        feedback, sent = self.make()
        for step in range(40):
            feedback.tick(step * .01)
        self.assertEqual(feedback.clear(), [(0x92, GUIDE_TEMPO_DOWN, 0)])
        self.assertEqual(feedback.clear(), [])

    def test_follower_swap_after_a_master_change_resets_the_state(self):
        sent, master = [], Flags(0)
        feedback = BeatFeedback(Source(beat(128.), beat(126.)), master, sent.append, guide=BeatGuide())
        for step in range(40):
            feedback.tick(step * .01)
        sent.clear()
        master.deck_value = 1
        for step in range(40, 80):
            feedback.tick(step * .01)
        self.assertEqual(lamps(sent), {(0x91, GUIDE_TEMPO_UP): 127})
        self.assertIn((0x92, GUIDE_TEMPO_DOWN, 0), sent)   # the old reference deck's lamp goes out


class AutoLoopDoesNotTouchTempoLampTest(unittest.TestCase):
    def test_no_native_feedback_reaches_the_tempo_lamp_2c(self):
        feedback = LedFeedback(mixer=True, decks=True, effects=True)
        for status in (0x80, 0x81, 0x90, 0x91):
            for note in range(128):
                for value in (0, 127):
                    for led in feedback.hardware_packets((status, note, value)):
                        self.assertNotIn(led[1], GUIDE_NOTES, (status, note, led))
                    feedback.last.clear()


if __name__ == "__main__":
    unittest.main()
