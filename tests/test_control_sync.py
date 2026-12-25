import unittest

from rekordjog500.control_sync import (QUERY, SETTLE_S, WINDOW_S, ControlSync, control_key,
                                       resend_known)
from rekordjog500.mixer_mapping import MixerCommands
from rekordjog500.translate import Translator


class Run:
    """One control loop: records what poll() did."""

    def __init__(self, sync):
        self.sync, self.sent, self.reports, self.resends = sync, [], [], 0

    def poll(self, now):
        def resend():
            self.resends += 1
            return 3
        self.sync.poll(now, resend, self.sent.append, lambda *a: self.reports.append(a))


class ControlSyncTest(unittest.TestCase):
    def test_bridge_before_rekordbox_transfers_once_after_settling(self):
        sync = ControlSync()
        run = Run(sync)
        run.poll(5.)
        self.assertEqual(run.sent, [])                  # Rekordbox not ready: nothing at bridge start
        sync.rekordbox_ready(10.)
        run.poll(10. + SETTLE_S - .1)
        self.assertEqual(run.sent, [])
        self.assertEqual(sync.deadline(), 10. + SETTLE_S)
        run.poll(10. + SETTLE_S)
        self.assertEqual((run.sent, run.resends), ([QUERY], 1))
        run.poll(10. + SETTLE_S + WINDOW_S)
        self.assertEqual(run.reports, [(0, 3)])

    def test_no_second_transfer_while_running(self):
        sync = ControlSync()
        run = Run(sync)
        for t in (10., 11., 12.):
            sync.rekordbox_ready(t)            # Rekordbox keeps sending lamps
        run.poll(11.5)
        run.poll(20.)
        for t in (30., 40.):
            sync.rekordbox_ready(t)
            run.poll(t + 5)
        self.assertEqual((run.sent, run.resends), ([QUERY], 1))
        self.assertIsNone(sync.deadline())

    def test_rekordbox_restart_gets_its_own_transfer(self):
        sync = ControlSync()
        run = Run(sync)
        sync.rekordbox_ready(10.)
        run.poll(12.)
        run.poll(13.)
        sync.rekordbox_ready(20.)              # old process still sends while closing: ignored
        run.poll(30.)
        self.assertEqual(len(run.sent), 1)
        sync.arm()                              # watcher: the process generation changed
        run.poll(31.)
        self.assertEqual(len(run.sent), 1)      # armed only, waits for the new Rekordbox
        sync.rekordbox_ready(40.)
        run.poll(40. + SETTLE_S)
        self.assertEqual((len(run.sent), run.resends), (2, 2))

    def test_only_knobs_and_faders_pass_during_the_window(self):
        sync = ControlSync()
        run = Run(sync)
        sync.rekordbox_ready(0.)
        run.poll(SETTLE_S)
        now = SETTLE_S + .1
        passing = [(0xB1, 0x00, 5), (0xB1, 0x20, 5), (0xB2, 0x02, 9), (0xB1, 0x03, 1), (0xB2, 0x24, 1),
                   (0xB1, 0x05, 1), (0xB1, 0x01, 1), (0xB0, 0x00, 1), (0xB0, 0x20, 1),
                   (0xB1, 0x08, 1), (0xB2, 0x28, 1)]          # incl. tempo MSB/LSB
        for message in passing:
            self.assertFalse(sync.swallow(message, now), message)
        dropped = [(0x91, 0x07, 0x7F), (0x92, 0x0D, 0), (0x96, 0x00, 0x7F), (0x97, 0x14, 0),
                   (0xB1, 0x09, 1), (0xB2, 0x0A, 0x7F), (0xB4, 0x09, 1), (0xB1, 0x0E, 1),
                   (0xB0, 0x03, 5), (0xB0, 0x23, 5),          # master
                   (0xB0, 0x04, 5), (0xB0, 0x05, 5), (0xB0, 0x06, 5), (0xB0, 0x0A, 5),  # phones, mix, mic, aux
                   (0x90, 0x01, 0x7F), (0xB0, 0x7F, 0x7F)]
        for message in dropped:
            self.assertTrue(sync.swallow(message, now), message)
        self.assertFalse(sync.swallow((0x91, 0x07, 0x7F), SETTLE_S + WINDOW_S + .01))   # window closed
        run.poll(SETTLE_S + WINDOW_S + .01)
        self.assertEqual(run.reports[0][0], 9)      # 9 distinct controls answered

    def test_master_only_with_software_option(self):
        self.assertIsNone(control_key((0xB0, 0x03, 5)))
        self.assertIsNone(control_key((0xB0, 0x23, 5)))
        self.assertEqual(control_key((0xB0, 0x23, 5), True), (0xB0, 3))

    def test_no_answer_is_reported_and_nothing_else_happens(self):
        sync = ControlSync()
        run = Run(sync)
        sync.rekordbox_ready(0.)
        run.poll(SETTLE_S)
        run.poll(SETTLE_S + WINDOW_S)
        self.assertEqual(run.reports, [(0, 3)])
        self.assertEqual(len(run.sent), 1)
        run.poll(100.)
        self.assertEqual((len(run.sent), len(run.reports)), (1, 1))


class LateAnswerTest(unittest.TestCase):
    """After plugging in again. The order of the answer is the one of the real device (hotplug_scenario.ANSWER)."""

    def setUp(self):
        from tests.hotplug_scenario import ANSWER

        self.answer = ANSWER
        self.sync, self.sent, self.passed, self.reports, self.asked = ControlSync(), [], [], [], []
        self.sync.rekordbox_ready(0.)
        self.poll(1.)
        self.poll(2.)
        self.reports.clear(), self.asked.clear()
        self.sync.reconnected(100.)

    def poll(self, now):
        self.sync.poll(now, lambda: 15, lambda _query: self.asked.append(now), lambda *a: self.reports.append((now, *a)),
                       self.passed.append)

    def run_to(self, end, start=None):
        """The main loop: wakes up when `deadline` says so."""
        now = self.now if start is None else start
        while (wake := self.sync.deadline()) is not None and wake <= end:
            now = max(now, wake)
            self.poll(now)
        self.now = end

    now = 100.

    def feed(self, now, *message):
        self.run_to(now)
        if not self.sync.swallow(message, now):
            self.passed.append(message)
        self.poll(now)

    def answer_at(self, now, value=0x11):
        for index, (status, code) in enumerate(self.answer):
            self.feed(now + index * .0001, status, code, value)

    def last(self, status, code):
        return next((message[2] for message in reversed(self.passed) if message[:2] == (status, code)), None)

    def test_the_answer_after_3_6_seconds_is_taken_over_and_reported_once(self):
        self.run_to(103.6)
        self.assertEqual((self.asked, self.reports), ([101.], []))
        self.answer_at(103.6)
        self.run_to(120.)
        self.assertEqual(self.asked, [101.])                                    # no second question
        self.assertEqual([report[1:] for report in self.reports], [(15, 15, 0)])
        self.assertLess(self.reports[0][0], 103.7)
        self.assertEqual([self.last(*place) for place in self.answer], [0x11] * 48)
        self.assertIsNone(self.sync.deadline())

    def test_asked_once_more_after_four_seconds_and_silence_is_said_after_six(self):
        self.run_to(130.)
        self.assertEqual(self.asked, [101., 104.])
        self.assertEqual(self.reports, [(106., 0, 15, 0)])
        self.assertIsNone(self.sync.deadline())
        self.assertFalse(self.sync.swallow((0xB1, 0x00, 5), 131.))

    def test_an_answer_to_the_second_question_counts(self):
        self.run_to(104.5)
        self.answer_at(104.5)
        self.run_to(120.)
        self.assertEqual([report[1:] for report in self.reports], [(15, 15, 0)])

    def test_every_control_the_user_moved_keeps_the_position_of_the_user(self):
        places = [place for place in self.answer if control_key((*place, 0)) is not None and place[1] < 0x20]
        self.assertEqual(len(places), 15)
        for status, code in places:
            self.setUp()
            self.now = 100.
            for step, value in enumerate((0x40, 0x50, 0x60)):
                self.feed(102. + step * .1, status, code, value)
                self.feed(102.001 + step * .1, status, code + 0x20, 1)
            self.answer_at(103.6)
            self.run_to(120.)
            self.assertEqual((self.last(status, code), self.last(status, code + 0x20)), (0x60, 1), (status, code))
            self.assertEqual({self.last(*place) for place in places if place != (status, code)}, {0x11})
            self.assertEqual(self.reports[0][1:], (15, 15, 1))

    def test_a_control_still_moving_when_the_answer_comes(self):
        for status, code in ((0xB0, 0x00), (0xB2, 0x00), (0xB1, 0x08)):
            for before in (.0002, .001, .005, .015):
                self.setUp()
                self.now = 100.
                for step in range(20):
                    self.feed(103.6 - before - (19 - step) * .004, status, code, 0x20 + step)
                    self.feed(103.6 - before - (19 - step) * .004 + .00005, status, code + 0x20, step)
                self.answer_at(103.6)
                self.assertEqual((self.last(status, code), self.last(status, code + 0x20)), (0x33, 19), (status, code, before))
                self.feed(103.62, status, code, 0x55)                           # goes on moving
                self.feed(103.6201, status, code + 0x20, 2)
                self.run_to(120.)
                self.assertEqual((self.last(status, code), self.last(status, code + 0x20)), (0x55, 2))

    def test_an_answer_that_comes_twice_does_not_undo_a_movement_in_between(self):
        self.answer_at(101.05)
        self.feed(102., 0xB1, 0x00, 0x44)
        self.feed(102.001, 0xB1, 0x20, 0)
        self.answer_at(103.6, 0x12)
        self.run_to(120.)
        self.assertEqual((self.last(0xB1, 0x00), self.last(0xB2, 0x00)), (0x44, 0x12))
        self.assertEqual(len(self.reports), 1)

    def test_wheels_pads_and_buttons_pass_all_the_time(self):
        for now in (100.1, 101.2, 103.6005, 103.63, 105.):
            if now == 103.6005:
                self.answer_at(103.6)
            for message in ((0xB1, 0x09, 1), (0xB2, 0x0A, 0x7F), (0xB4, 0x09, 1), (0xB1, 0x0C, 3), (0x91, 0x07, 0x7F),
                            (0x96, 0x00, 0x7F), (0x91, 0x08, 0x7F), (0xB1, 0x01, 1) if now > 104 else (0x92, 0x0D, 0)):
                self.assertFalse(self.sync.swallow(message, max(now, self.now)), (now, message))

    def test_turning_two_knobs_at_once_is_no_answer(self):
        for step in range(200):
            now = 101.5 + step * .002
            self.feed(now, 0xB1 + step % 2, 0x03, step % 100)
            self.feed(now + .0001, 0xB1 + step % 2, 0x23, 0)
        self.assertEqual(self.reports, [])
        self.run_to(120.)
        self.assertEqual((self.asked, self.reports[0][1:]), ([101., 104.], (0, 15, 0)))

    def test_unplugged_again_or_a_new_rekordbox_ends_the_waiting(self):
        self.run_to(102.)
        self.sync.lost()
        self.assertIsNone(self.sync.deadline())
        self.sync.reconnected(110.)
        self.sync.arm()
        self.sync.rekordbox_ready(112.)
        self.assertEqual(self.sync.deadline(), 113.)
        self.poll(113.)
        self.assertTrue(self.sync.swallow((0x91, 0x07, 0x7F), 113.1))           # the transfer at the start: as ever
        self.poll(113.7)
        self.assertEqual(self.reports, [(113.7, 0, 15)])


class ResendTest(unittest.TestCase):
    def test_known_positions_are_sent_again_including_tempo_resolution(self):
        mixer = MixerCommands()
        translator = Translator(vinyl=True, touch="note")
        out = []
        mixer.translate((0xB1, 0x00, 70), 0.)          # fader deck 1, MSB
        mixer.translate((0xB1, 0x20, 3), .001)         # LSB
        mixer.flush(.01)
        mixer.translate((0xB0, 0x03, 99), .02)         # master never forwarded
        translator.feed((0xB2, 0x08, 0x40), 0.)
        translator.feed((0xB2, 0x28, 0x11), 0.)
        self.assertEqual(resend_known(mixer, translator, lambda p, native=False: out.append(p)), 2)
        self.assertIn((0xB0, 0x13, 70), out)
        self.assertIn((0xB0, 0x33, 3), out)
        tempo = [p for p in out if p[0] == 0xB1]
        self.assertEqual(len(tempo), 2)                # MSB and LSB: full resolution
        self.assertFalse([p for p in out if p[:2] == (0xB6, 0x08)])
        out.clear()
        self.assertEqual(resend_known(mixer, translator, lambda p, native=False: out.append(p)), 2)

    def test_movement_during_transfer_wins(self):
        mixer = MixerCommands()
        translator = Translator(vinyl=True, touch="note")
        out = []
        for value in (10, 20):                         # answer, then the user moves the fader
            out.extend(mixer.translate((0xB1, 0x00, value), 0.) or ())
            out.extend(mixer.translate((0xB1, 0x20, 0), .001) or ())
            out.extend(mixer.flush(.01))
        self.assertEqual([p for p in out if p[1] == 0x13][-1][2], 20)
        again = []
        resend_known(mixer, translator, lambda p, native=False: again.append(p))
        self.assertIn((0xB0, 0x13, 20), again)


if __name__ == "__main__":
    unittest.main()


class CrossfaderAssignmentTest(unittest.TestCase):
    def sent_by(self, mixer, translator, default):
        out = []
        resend_known(mixer, translator, lambda p, native=False: out.append(p), default)
        return out

    def test_assignment_goes_out_once_per_transfer_with_the_position(self):
        mixer, translator = MixerCommands(), Translator(vinyl=True, touch="note")
        mixer.translate((0xB0, 0x00, 60), 0.)
        mixer.translate((0xB0, 0x20, 2), .001)
        out = self.sent_by(mixer, translator, True)
        self.assertEqual([p for p in out if p[0] in (0x90, 0x91)],
                         [(0x90, 0x16, 127), (0x90, 0x16, 0), (0x91, 0x18, 127), (0x91, 0x18, 0)])
        self.assertEqual(out.count((0xB6, 0x1F, 60)), 1)                  # position once, not twice
        self.assertEqual(out.count((0xB6, 0x3F, 2)), 1)
        again = self.sent_by(mixer, translator, True)                     # the next Rekordbox start
        self.assertEqual(len([p for p in again if p[0] in (0x90, 0x91)]), 4)

    def test_crossfader_off_sends_the_off_assignment_and_no_position(self):
        mixer, translator = MixerCommands(), Translator(vinyl=True, touch="note")
        mixer.translate((0xB0, 0x00, 60), 0.)
        mixer.translate((0xB0, 0x20, 2), .001)
        out = self.sent_by(mixer, translator, False)
        self.assertEqual([p for p in out if p[0] in (0x90, 0x91)],
                         [(0x90, 0x1D, 127), (0x90, 0x1D, 0), (0x91, 0x1D, 127), (0x91, 0x1D, 0)])
        self.assertFalse([p for p in out if p[0] == 0xB6])

    def test_without_the_option_nothing_about_the_assignment_is_sent(self):
        out = self.sent_by(MixerCommands(), Translator(vinyl=True, touch="note"), None)
        self.assertEqual(out, [])
