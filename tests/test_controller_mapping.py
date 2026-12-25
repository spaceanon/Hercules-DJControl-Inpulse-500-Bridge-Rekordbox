import csv
import os
import subprocess
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue
from time import perf_counter
from uuid import uuid4


class ControllerMappingTest(unittest.TestCase):
    def test_commands_for_both_decks_and_shift_layers(self):
        from rekordjog500.controller_mapping import ControllerCommands

        commands = ControllerCommands()
        for deck in (0, 1):
            for shifted in (False, True):
                source_status = (0x94 if shifted else 0x91) + deck
                other_layer = (0x91 if shifted else 0x94) + deck
                for code, normal, shift in ((7, 0x0B, 0x47), (6, 0x0C, 0x48), (5, 0x58, 0x5C)):
                    address = (0x90 + deck, shift if shifted else normal)
                    self.assertEqual(commands.translate((source_status, code, 127)), ((*address, 127),))
                    self.assertEqual(commands.translate((other_layer, code, 127)), ())
                    self.assertEqual(commands.translate((other_layer - 0x10, code, 64)), ((*address, 0),))
                    self.assertEqual(commands.translate((source_status, code, 0)), ())
                load = (0x96, deck + (0x58 if shifted else 0x46))
                self.assertEqual(commands.translate((source_status, 13, 127)), ((*load, 127),))
                self.assertEqual(commands.translate((source_status, 13, 0)), ((*load, 0),))
        for source, target in ((0xB0, 0x40), (0xB3, 0x64)):
            for value in (1, 0x40, 0x7F):
                self.assertEqual(commands.translate((source, 1, value)), ((0xB6, target, value),))
        self.assertEqual(commands.translate((0x90, 0, 127)), ((0x96, 0x41, 127),))
        self.assertEqual(commands.translate((0x93, 0, 0)), ((0x96, 0x41, 0),))
        self.assertEqual(commands.translate((0x93, 0, 127)), ((0x96, 0x65, 127),))
        self.assertEqual(commands.release(), [(0x96, 0x65, 0)])
        self.assertIsNone(commands.translate((0xB1, 9, 1)))
        self.assertIsNone(commands.translate((0x91, 3, 127)))

    @unittest.skipUnless(Path("captures/sx-search-20261213-131201.csv").is_file(), "local capture absent")
    def test_vinyl_feedback_from_recording_and_ui(self):
        from rekordjog500.controller_mapping import LedFeedback

        feedback = LedFeedback()
        capture = Path("captures/sx-search-20261213-131201.csv")
        observed = set()
        with capture.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["stage"] == "midi_out_vinyl":
                    packet = bytes.fromhex(row["output"])
                    if packet[0] in (0x90, 0x91):
                        result = feedback.receive(packet)
                        if result:
                            observed.add(result)
        self.assertIn((0x91, 3, 127), observed)
        self.assertIn((0x92, 3, 127), observed)
        self.assertEqual(feedback.receive(bytes.fromhex("90 0D 00")), (0x91, 3, 0))
        self.assertIsNone(feedback.receive(bytes.fromhex("80 0D 7F")))
        self.assertEqual(feedback.receive(bytes.fromhex("81 0D 7F")), (0x92, 3, 0))
        self.assertIsNone(feedback.receive(bytes.fromhex("90 17 7F")))

    def test_feedback_for_transport_and_load(self):
        from rekordjog500.controller_mapping import LedFeedback

        feedback = LedFeedback()
        for deck in (0, 1):
            for original, led in ((0x0B, (1, 7)), (0x47, (4, 7)), (0x0C, (1, 6)),
                                  (0x48, (4, 6)), (0x58, (1, 5)), (0x5C, (4, 5))):
                address = (0x90 + deck + led[0], led[1])
                self.assertEqual(feedback.receive((0x90 + deck, original, 127)), (*address, 127))
                self.assertEqual(feedback.receive((0x90 + deck, original, 0)), (*address, 0))
            self.assertIsNone(feedback.receive((0x9B, deck, 127)))
            self.assertIsNone(feedback.receive((0x96, 0x58 + deck, 127)))
        self.assertIsNone(feedback.receive((0x96, 0x41, 127)))
        self.assertIsNone(feedback.receive((0x92, 0x0D, 127)))

    def test_vinyl_feedback_mirrors_both_layers_with_deck_isolation(self):
        from rekordjog500.controller_mapping import LedFeedback

        feedback = LedFeedback(decks=True)
        for deck in (0, 1):
            for value in (127, 0):
                self.assertEqual(feedback.hardware_packets((0x90 + deck, 13, value)),
                                 ((0x91 + deck, 3, value), (0x94 + deck, 3, value)))
                self.assertEqual(feedback.hardware_packets((0x90 + deck, 13, value)), ())
        self.assertEqual(feedback.hardware_packets((0x90, 0x1A, 127)), ((0x94, 2, 127),))
        self.assertEqual(feedback.hardware_packets((0x91, 0x35, 127), quantize_port=True),
                         ((0x92, 2, 127),))
        self.assertEqual(feedback.hardware_packets((0x90, 0x1A, 0)), ((0x94, 2, 0),))

    def test_shift_edges_and_button_releases_do_not_retarget(self):
        from rekordjog500.controller_mapping import ControllerCommands

        commands = ControllerCommands(decks=True, effects=True)
        self.assertIsNone(commands.translate((0x91, 4, 127)))
        self.assertIsNone(commands.translate((0x91, 4, 127)))
        self.assertEqual(commands.translate((0x94, 2, 127)), ((0x90, 0x1A, 127),))
        self.assertEqual(commands.translate((0x92, 2, 127)), ((0x91, 0x35, 127),))
        self.assertEqual(commands.translate((0x93, 0x16, 127)), ((0x96, 0x4D, 127),))
        self.assertIsNone(commands.translate((0x81, 4, 64)))
        self.assertEqual(commands.translate((0x91, 2, 0)), ((0x90, 0x1A, 0),))
        self.assertEqual(commands.translate((0x92, 2, 0)), ((0x91, 0x35, 0),))
        self.assertEqual(commands.translate((0x90, 0x16, 0)), ((0x96, 0x4D, 0),))
        self.assertEqual(commands.release(), [])

    @unittest.skipUnless(sys.platform == "win32" and os.getenv("REKORDJOG_TEST_VIRTUAL_MIDI") == "1",
                         "requires Windows and virtual MIDI driver")
    def test_virtual_midi_transport_and_leds_use_separate_ports(self):
        # Isolate WinMM device enumeration from the other virtual-port test.
        check = ("import runpy, sys; "
                 "case = runpy.run_path(sys.argv[1])['ControllerMappingTest']; "
                 "case().check_virtual_midi()")
        result = subprocess.run([sys.executable, "-B", "-c", check, __file__],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def check_virtual_midi(self):
        from rekordjog500.__main__ import live
        from rekordjog500.controller_mapping import ControllerCommands, LedFeedback, led_sender
        from rekordjog500.environment import wait_for_rekordbox_ports
        from rekordjog500.mixer_mapping import MixerCommands
        from rekordjog500.pad_mapping import PadCommands, PadFeedback
        from rekordjog500.sx2_led_probe import MixerCueFeedback
        from rekordjog500.translate import Translator
        from rekordjog500.virtualmidi import VirtualMidiDevice
        from rekordjog500.winmm import Midi, choose

        commands, feedback = (ControllerCommands(mixer=True, effects=True),
                              LedFeedback(mixer=True, effects=True))
        mixer = MixerCommands()
        pads, pad_feedback = PadCommands(), PadFeedback({8: 0x74})
        mixer_cues = MixerCueFeedback(pad_feedback)
        hardware_leds = Queue()
        errors = []

        def receive(packet):
            for led in feedback.hardware_packets(packet):
                enqueue(led)
            if (led := pad_feedback.receive(packet)) is not None:
                enqueue(led)

        def receive_mixer(packet):
            for led in mixer_cues.receive(packet):
                enqueue(led)
            for led in feedback.hardware_packets(packet):
                enqueue(led)

        with ExitStack() as stack:
            hardware = stack.enter_context(VirtualMidiDevice(f"RJ500 H {uuid4().hex[:8]}", hardware_leds.put))
            app = stack.enter_context(VirtualMidiDevice(f"RJ500 A {uuid4().hex[:8]}", receive))
            utility = stack.enter_context(VirtualMidiDevice(f"RJ500 M {uuid4().hex[:8]}", receive_mixer))
            wait_for_rekordbox_ports(hardware.name, app.name, utility.name)
            midi = Midi()
            source = choose(midi.ports("In"), hardware.name, "IN")
            output = choose(midi.ports("Out"), hardware.name, "OUT")
            source_handle = stack.enter_context(midi.input(source))
            leds = stack.enter_context(midi.output(output))
            enqueue = stack.enter_context(led_sender(leds.send, errors.append))
            app_in = choose(midi.ports("In"), app.name, "IN")
            app_out = choose(midi.ports("Out"), app.name, "OUT")

            def controls(message):
                packets = pads.translate(message)
                if packets is None:
                    packets = commands.translate(message)
                if packets is None:
                    packets = mixer.translate(message, perf_counter())
                if packets is None:
                    return False
                for packet in packets:
                    app.send(packet)
                return True

            def flush_mixer(now):
                for packet in mixer.flush(now):
                    app.send(packet)
                return mixer.deadline

            with midi.input(app_in) as receiver, midi.output(app_out) as return_path:
                for packet in ((0x91, 7, 127), (0x91, 7, 127), (0x91, 7, 0), (0x92, 13, 127),
                               (0x92, 13, 0), (0xB0, 1, 127), (0xB2, 0, 75), (0xB2, 0x20, 22),
                               (0x96, 3, 127), (0x91, 0x10, 127),
                               (0x96, 0x13, 127), (0x96, 0x13, 0), (0x91, 0x10, 0),
                               (0x90, 0x14, 127), (0x90, 0x14, 0), (0xB1, 1, 72)):
                    hardware.send(packet)
                live(source_handle, Translator(), self.fail, perf_counter() + .15,
                     controls=controls, control_timer=flush_mixer)
                expected = [(0x90, 0x0B, 127), (0x90, 0x0B, 0), (0x96, 0x47, 127),
                            (0x96, 0x47, 0), (0xB6, 0x40, 127), (0xB1, 0x13, 75), (0xB1, 0x33, 22),
                            (0x97, 3, 127), (0x90, 0x1E, 127), (0x97, 3, 0), (0x90, 0x1E, 0),
                            (0x94, 0x47, 127), (0x94, 0x47, 0),
                            (0xB6, 0x17, 72), (0xB6, 0x37, 0)]
                self.assertEqual([receiver.events.get(timeout=1).message for _ in expected], expected)
                for packet in ((0x90, 0x0D, 127), (0x91, 0x0D, 127), (0x90, 0x0D, 0),
                               (0x91, 0x54, 127), (0xB0, 2, 89), (0xB1, 2, 17), (0x98, 3, 8),
                               (0x98, 3, 0), (0x91, 0x69, 127), (0x94, 0x47, 127), (0x91, 0x37, 127)):
                    return_path.send(packet)
                led_packets = [(0x91, 3, 127), (0x94, 3, 127), (0x92, 3, 127),
                               (0x95, 3, 127), (0x91, 3, 0), (0x94, 3, 0),
                               (0x92, 0x0C, 127), (0xB1, 0x40, 89), (0xB2, 0x40, 17),
                               (0x97, 3, 0x74), (0x97, 3, 0), (0x92, 0x16, 127),
                               (0x90, 0x14, 127)]
                self.assertEqual([hardware_leds.get(timeout=1) for _ in led_packets],
                                 list(map(bytes, led_packets)))
                utility_out = choose(midi.ports("Out"), utility.name, "OUT")
                utility_in = choose(midi.ports("In"), utility.name, "IN")
                with midi.input(utility_in) as utility_receiver, midi.output(utility_out) as mixer_return:
                    for packet in ((0x9B, 0, 127), (0xBB, 4, 127), (0x9E, 0x24, 1),
                                   (0x9E, 0x24, 42), (0x9B, 0, 0), (0xBB, 4, 0)):
                        mixer_return.send(packet)
                    expected = ((0x91, 0x30, 127), (0x96, 0, 3), (0x96, 8, 3),
                                (0x96, 0, 0x60), (0x96, 8, 0x60), (0x96, 0, 0), (0x96, 8, 0),
                                (0x91, 0x30, 0))
                    self.assertEqual([hardware_leds.get(timeout=1) for _ in expected], list(map(bytes, expected)))
                    with self.assertRaises(Empty):
                        utility_receiver.events.get(timeout=.05)
                    self.assertEqual(utility.sent, 0)
                with self.assertRaises(Empty):
                    hardware_leds.get(timeout=.05)
                for handle in (receiver, source_handle):
                    with self.assertRaises(Empty):
                        handle.events.get(timeout=.05)
        self.assertEqual(errors, [])
