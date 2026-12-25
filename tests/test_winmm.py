import contextlib
import ctypes
import io
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from subprocess import CompletedProcess
from unittest.mock import patch
from queue import Empty, Queue
from time import perf_counter
from uuid import uuid4

from rekordjog500.__main__ import live, main
from rekordjog500.definitions import DDJ_SX_PORT, OUTPUT_NAME
from rekordjog500.ddj_sx_protocol import SXGeometry
from rekordjog500.translate import Translator

if sys.platform == "win32":
    from rekordjog500.virtualmidi import VirtualMidiDevice
    from rekordjog500.winmm import Midi, Port, choose
    from rekordjog500.windows_timing import WindowsTimer


@unittest.skipUnless(sys.platform == "win32", "WinMM is only available on Windows")
class WindowsMidiTest(unittest.TestCase):
    def test_port_set_waits_for_both_sides_in_one_fresh_client(self):
        from rekordjog500.environment import wait_for_rekordbox_ports

        with patch("rekordjog500.environment.sleep"), patch("rekordjog500.environment.subprocess.run") as launch:
            launch.side_effect = [
                CompletedProcess([], 0, b'[["SX","Q"],["SX"]]'),
                CompletedProcess([], 0, b'[["SX","SX","Q"],["SX","Q"]]'),
                CompletedProcess([], 0, b'[["SX","Q"],["SX","Q"]]'),
            ]
            wait_for_rekordbox_ports("SX", "Q")
        self.assertEqual(launch.call_count, 3)

    def test_exact_hardware_name_wins_over_neutral_loopmidi_port(self):
        hardware = Port(1, "DJControl Inpulse 500")
        virtual = Port(2, "RekordJog Inpulse 500")
        self.assertEqual(choose([virtual, hardware], None, "IN"), hardware)
        with self.assertRaisesRegex(ValueError, "not found"):
            choose([virtual], None, "IN")

    def test_port_selection_and_ambiguity(self):
        port = Port(1, "DJControl Inpulse 500")
        self.assertEqual(choose([Port(0, "Other"), port], None, "IN"), port)
        self.assertEqual(choose([port], port.name.upper(), "IN"), port)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            choose([port, Port(2, port.name)], None, "IN")
        with self.assertRaisesRegex(ValueError, "not found"):
            choose([port], "Other", "IN")

    def test_existing_ddj_sx_loopback_is_rejected_before_opening_any_port(self):
        for direction in ("In", "Out"):
            with self.subTest(direction=direction):
                ports = {"In": [Port(0, "DJControl Inpulse 500")],
                         "Out": [Port(0, OUTPUT_NAME)]}
                ports[direction].append(Port(1, DDJ_SX_PORT.lower()))
                error = io.StringIO()
                with patch("rekordjog500.winmm.Midi") as midi, contextlib.redirect_stderr(error):
                    midi.return_value.ports.side_effect = ports.__getitem__
                    self.assertEqual(main(["--ddj-sx-jog-test"]), 1)
                    midi.return_value.input.assert_not_called()
                    midi.return_value.output.assert_not_called()
                self.assertIn("old loopMIDI port", error.getvalue())

    def test_running_rekordbox_is_rejected_before_creating_a_new_ddj_sx_port(self):
        error = io.StringIO()
        with patch("rekordjog500.winmm.Midi") as midi, contextlib.redirect_stderr(error):
            with patch("rekordjog500.environment.rekordbox_running", return_value=True):
                midi.return_value.ports.side_effect = {
                    "In": [Port(0, "DJControl Inpulse 500")],
                    "Out": [Port(1, OUTPUT_NAME)],
                }.__getitem__
                self.assertEqual(main(["--ddj-sx-jog-test"]), 1)
                midi.return_value.input.assert_not_called()
                midi.return_value.output.assert_not_called()
        self.assertIn("Close Rekordbox completely", error.getvalue())

    def test_a_run_without_the_two_own_ports_no_longer_exists(self):
        with contextlib.redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            main([])
        self.assertIn("--ddj-sx-jog-test", error.getvalue())

    def test_sdk_send_reports_false_and_counts_only_success(self):
        device = VirtualMidiDevice.__new__(VirtualMidiDevice)
        device.name, device.handle, device.sent = "Test", 1, 0

        def fail(*_):
            ctypes.set_last_error(6)
            return False

        device.send_data = fail
        with self.assertRaisesRegex(OSError, r"B0 22 41.*FALSE, GetLastError=6"):
            device.send((0xB0, 0x22, 65))
        self.assertEqual(device.sent, 0)
        device.send_data = lambda *_: True
        device.send((0xB0, 0x22, 65))
        self.assertEqual(device.sent, 1)

    @unittest.skipUnless(os.environ.get("REKORDJOG_TEST_VIRTUAL_MIDI") == "1",
                         "run explicitly with Rekordbox closed")
    def test_virtual_midi_through_windows_driver(self):
        received = Queue()
        name = f"RJ500 IO {uuid4().hex[:8]}"
        hardware_name = f"RJ500 slow in {uuid4().hex[:8]}"
        midi = Midi()
        with VirtualMidiDevice(name, received.put) as device, VirtualMidiDevice(hardware_name) as raw:
            midi.wait_for_duplex_port(name)
            source = choose(midi.ports("In"), name, "IN")
            target = choose(midi.ports("Out"), name, "OUT")
            translator = Translator(ddj_sx_jog=True)
            feedback = [(0x90, 0x0B, 127), (0x91, 0x0B, 0), (0xB0, 0x02, 64)]
            with midi.output(target) as output, midi.input(source) as handle:
                # Rekordbox MIDI OUT should reach the device, never its own MIDI IN.
                for packet in feedback:
                    output.send(packet)
                self.assertEqual([received.get(timeout=1) for _ in feedback], list(map(bytes, feedback)))
                with self.assertRaises(Empty):
                    handle.events.get(timeout=0.05)

                for packet in [(0xB1, 0x09, 1), (0x92, 8, 0x7F), (0xB2, 0x0A, 0x7F),
                               (0xB1, 8, 0x40), (0xB1, 0x28, 0x16)]:
                    device.send(packet)
                translated = []
                live(handle, translator, translated.append, perf_counter() + 0.2)
                translated.extend(translator.release())
                self.assertEqual(translated, [(0xB0, 0x22, 65), (0x91, 0x36, 127),
                                             (0xB1, 0x22, 63), (0xB0, 0, 63),
                                             (0xB0, 32, 105), (0x91, 0x36, 0)])
                with self.assertRaises(Empty):
                    received.get(timeout=0.05)

                for sampling, every, expected in (
                    ("legacy", 4, [(0xB0, 0x21, 0x46), (0xB0, 0x21, 0x46), (0xB0, 0x21, 0x3A)]),
                    ("aggregate", 2, [(0xB0, 0x21, 68), (0xB0, 0x21, 72),
                                      (0xB0, 0x21, 72), (0xB0, 0x21, 60)]),
                    ("cadence", 1, [(0xB0, 0x21, 68), (0xB0, 0x21, 72),
                                    (0xB0, 0x21, 72), (0xB0, 0x21, 60)]),
                ):
                    with self.subTest(sampling=sampling):
                        sample = Translator(ddj_sx_jog=True, ddj_sx_bend="native", jog_gain=4,
                                            jog_sampling=sampling, jog_every=every)
                        for i, value in enumerate((1, 1, 1, 1, 1, 127)):
                            for packet in sample.feed((0xB1, 9, value), i * .002):
                                device.send(packet)
                        self.assertEqual([handle.events.get(timeout=1).message for _ in expected],
                                         expected)
                        with self.assertRaises(Empty):
                            handle.events.get(timeout=.03)
                        with self.assertRaises(Empty):
                            received.get(timeout=.03)
            with midi.output(target), midi.input(source):
                pass
            self.assert_slow_native_translation(midi, raw, device)

    def assert_slow_native_translation(self, midi, source, target):
        observed = []
        with ExitStack() as stack:
            for device in (source, target):
                midi.wait_for_duplex_port(device.name)
            ports = midi.ports("In")
            hardware = stack.enter_context(midi.input(choose(ports, source.name, "IN"), touch="note",
                                                        observe_input=lambda _, msg: observed.append(msg)))
            receiver = stack.enter_context(midi.input(choose(ports, target.name, "IN")))
            timer = stack.enter_context(WindowsTimer(with_input=True))
            sender_timer = stack.enter_context(WindowsTimer())
            translator = Translator(vinyl=False, ddj_sx_jog=True, ddj_sx_bend="native",
                                    sx_geometry=SXGeometry())
            for deck in range(2):
                translator.follow_vinyl(deck, False)
            test_inputs = []
            received = []
            hardware.events.set_waker(timer.signal)
            with ThreadPoolExecutor(max_workers=1) as pool:
                work = pool.submit(live, hardware, translator, target.send, perf_counter() + 1.5,
                                   jog_max_age=.008, wake=timer.wait)
                try:
                    for axis, target_cc in ((9, 0x21), (10, 0x23)):
                        for direction in (1, -1):
                            for _ in range(3):
                                for deck in range(2):
                                    packet = (0xB1 + deck, axis, direction % 128)
                                    test_inputs.append(packet)
                                    source.send(packet)
                                    reply = receiver.events.get(timeout=.25).message
                                    self.assertEqual(reply[:2], (0xB0 + deck, target_cc))
                                    received.append(reply)
                                sender_timer.wait(perf_counter() + .035)
                    work.result(timeout=2)
                finally:
                    hardware.events.set_waker(None)
            self.assertEqual(observed, test_inputs)
            self.assertEqual(hardware.events.drops, {})
            self.assertEqual(translator.native_motion.discarded(), {})
            self.assertEqual([msg[2] - 64 for msg in received], [2, 2, 3, 3, 3, 3, -2, -2, -3, -3, -3, -3] * 2)
