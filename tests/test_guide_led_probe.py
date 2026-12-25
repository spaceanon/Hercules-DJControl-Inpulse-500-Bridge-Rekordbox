import unittest

from rekordjog500.guide_led_probe import all_off, candidates, run


class GuideLedProbeTest(unittest.TestCase):
    def test_every_documented_lamp_of_both_sets_and_decks_is_tested(self):
        found = {(deck, name, channel, note) for deck, _, name, channel, note in candidates()}
        self.assertEqual(len(found), 24)
        self.assertIn((1, "Fwd", 0x91, 0x1C), found)       # Guide On
        self.assertIn((1, "Fwd", 0x91, 0x21), found)       # Guide Off
        self.assertIn((2, "Tempo", 0x92, 0x2C), found)
        self.assertIn((2, "Down", 0x92, 0x24), found)
        self.assertEqual(len(candidates((2,))), 12)

    def run_probe(self, answers):
        sent, records, queue = [], [], iter(answers)
        try:
            run(sent.append, lambda prompt: next(queue), lambda text: None,
                lambda *row: records.append(row))
        finally:
            return sent, records

    def test_lamps_are_lit_one_at_a_time_and_everything_ends_dark(self):
        sent, records = self.run_probe([""] * 100)
        self.assertEqual(len(records), 1 + 24)
        lit = [packet for packet in sent if packet[2] == 0x7F]
        self.assertEqual(len(lit), 24)
        on = None
        for packet in sent:  # never two test lamps on at once
            if packet[2]:
                self.assertIsNone(on)
                on = packet
            elif on is not None and packet[:2] == on[:2]:
                on = None
        self.assertEqual(sent[-len(all_off()):], all_off())
        self.assertFalse([packet for packet in sent if packet[:2] == (0x90, 0x01)])   # the button is the device's

    def test_answers_are_recorded_and_empty_means_nothing(self):
        answers = ["", "", "Pfeil oben links", "q"]
        sent, records = self.run_probe(answers)
        self.assertEqual(records[0][1], "Guide button")
        self.assertEqual(records[1][3], "nothing")
        self.assertEqual(records[2][3], "Pfeil oben links")
        self.assertEqual(records[-1][3], "ABORTED")
        self.assertEqual(sent[-len(all_off()):], all_off())

    def test_ctrl_c_switches_all_test_leds_off(self):
        sent = []

        def ask(prompt):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            run(sent.append, ask, lambda text: None, lambda *row: None)
        self.assertEqual(sent[-len(all_off()):], all_off())
