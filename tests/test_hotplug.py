"""The Hercules goes away and comes back: detection, reconnect, lamps and the whole bridge (simulated device)."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from rekordjog500 import hotplug
from rekordjog500.control_sync import ControlSync
from rekordjog500.input_events import InputEvents

ROOT = Path(__file__).resolve().parent.parent


class Output:
    def __init__(self):
        self.sent, self.dead, self.closed = [], False, False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True
        if self.dead:
            raise OSError("midiOutClose: error 6")

    def send(self, message):
        if self.dead:
            raise OSError("midiOutShortMsg: error 6")
        self.sent.append(tuple(message))


class LedPortTest(unittest.TestCase):
    def test_remembers_every_lamp_but_not_the_query_and_a_failed_send_marks_it_broken(self):
        made = []
        port = hotplug.LedPort(lambda _name: made.append(Output()) or made[-1], "x")
        port.open()
        port.send((0x91, 0x07, 0x7F))
        port.send((0x91, 0x07, 0))
        port.send((0xB0, 0x7F, 0x7F))
        self.assertEqual(port.lamps(), [(0x91, 0x07, 0)])
        made[0].dead = True
        port.send((0x91, 0x05, 0x7F))                       # raises nothing
        self.assertTrue(port.broken)
        port.close()                                        # closing a dead device raises nothing
        port.send((0x91, 0x06, 0x7F))                       # while gone: only remembered
        port.open()
        self.assertFalse(port.broken)
        self.assertEqual(port.lamps(), [(0x91, 0x07, 0), (0x91, 0x05, 0x7F), (0x91, 0x06, 0x7F)])

    def test_keepalive_sends_lamps_as_they_are_one_after_the_other(self):
        output = Output()
        port = hotplug.LedPort(lambda _name: output, "x")
        port.keepalive()
        port.open()
        port.send((0x91, 0x01, 1))
        port.send((0x91, 0x02, 2))
        output.sent.clear()
        for _ in range(3):
            port.keepalive()
        self.assertEqual(output.sent, [(0x91, 0x01, 1), (0x91, 0x02, 2), (0x91, 0x01, 1)])


class WatchTest(unittest.TestCase):
    def test_presence_standby_and_a_list_that_changes_while_read(self):
        clock, wall, present, alive = [0.], [1000.], [True], []
        watch = hotplug.HardwareWatch(lambda: present[0], lambda: alive.append(1),
                                      clock=lambda: clock[0], wall=lambda: wall[0])
        wall[0] += .5
        watch.tick()
        self.assertEqual((watch.present, watch.resumed, alive), (True, False, []))
        clock[0], wall[0], present[0] = 3., wall[0] + .5, False
        watch.tick()
        self.assertEqual((watch.present, watch.resumed, alive), (False, False, [1]))

        def changing():
            raise OSError("bad device id")

        watch.look, present[0] = changing, True
        wall[0] += 7200                                     # two hours of standby
        watch.tick()
        self.assertEqual((watch.present, watch.resumed), (False, True))


class ReconnectorTest(unittest.TestCase):
    def setUp(self):
        self.watch = type("W", (), {"present": True, "resumed": False})()
        self.calls, self.fail, self.broken = [], [], None

        def connect():
            if self.fail:
                raise OSError(self.fail[0])
            self.calls.append("connect")

        self.link = hotplug.Reconnector(self.watch, lost=lambda: self.broken,
                                        disconnect=lambda reason: self.calls.append(("lost", reason)),
                                        connect=connect, relight=lambda: self.calls.append("lamps"),
                                        report=lambda text: self.calls.append(("retry", text)))

    def test_gone_then_back_waits_a_moment_and_lights_twice(self):
        self.link.step(0.)
        self.watch.present = False
        self.link.step(1.)
        self.link.step(2.)
        self.assertEqual(self.calls, [("lost", "the device is no longer there")])
        self.watch.present = True
        self.link.step(10.)
        self.link.step(10.5)
        self.assertEqual(len(self.calls), 1)                # the device gets a second to start
        self.link.step(11.1)
        self.link.step(13.)
        self.assertEqual(self.calls[1:], ["connect", "lamps", "lamps"])

    def test_a_failed_attempt_is_said_once_and_tried_again(self):
        self.broken = "the connection broke"
        self.link.step(0.)
        self.broken, self.fail = None, ["busy"]
        for now in (1., 2.1, 3.2, 4.3):
            self.link.step(now)
        self.assertEqual(self.calls, [("lost", "the connection broke"), ("retry", "busy")])
        self.fail.clear()
        self.link.step(6.)
        self.assertTrue(self.link.connected)

    def test_after_standby_it_reconnects_even_if_the_name_never_vanished(self):
        self.watch.resumed = True
        self.link.step(0.)
        self.assertEqual(self.calls, [("lost", "the PC was in standby")])
        self.link.step(.1)
        self.link.step(1.3)
        self.assertEqual(self.calls[1:], ["connect", "lamps"])


class SmallPartsTest(unittest.TestCase):
    def test_the_queue_forgets_the_device_but_keeps_reports_of_rekordbox(self):
        events = InputEvents(touch="note", acknowledged_vinyl=True)
        events.put(0., 0, (0x91, 0x08, 0x7F))
        events.put(0., 0, (0xB1, 0x0A, 1))
        events.put_vinyl_feedback(0., 0, True)
        events.forget_device()
        self.assertEqual([event.vinyl_feedback for event in events.pending], [(0, True)])
        self.assertEqual((events.jog_counts, events.touched, events.motion), ([0, 0], [False, False], [None, None]))

    def test_knob_positions_are_asked_again_only_once_rekordbox_has_been_heard(self):
        sync = ControlSync()
        sync.reconnected(5.)
        self.assertIsNone(sync.deadline())
        sync.rekordbox_ready(0.)
        sync.poll(2., lambda: 0, lambda _q: None, lambda *_a: None)
        sync.poll(3., lambda: 0, lambda _q: None, lambda *_a: None)
        self.assertIsNone(sync.deadline())
        sync.reconnected(10.)
        self.assertEqual(sync.deadline(), 11.)


@unittest.skipUnless(sys.platform == "win32", "WinMM is only available on Windows")
class WholeBridgeTest(unittest.TestCase):
    def test_unplug_replug_standby_and_end_without_the_device(self):
        done = subprocess.run([sys.executable, "-B", "-m", "tests.hotplug_scenario"], cwd=ROOT, capture_output=True,
                              text=True, timeout=90)
        self.assertEqual(done.returncode, 0, done.stderr)
        result = json.loads(done.stdout.strip().splitlines()[-1])
        output = result.pop("output")
        self.assertEqual(result.pop("exit_code"), 0, output)
        self.assertEqual([name for name, good in result.items() if not good], [], output)
        self.assertEqual(len(result), 18, output)
        for words in ("Hercules disconnected (the device is no longer there)", "Hercules is back",
                      "15 controls read from the device, 0 known values sent again, 3 moved meanwhile",
                      "Hercules disconnected (the PC was in standby)"):
            self.assertIn(words, output)
        self.assertNotIn("RekordJog: midiIn", output)


if __name__ == "__main__":
    unittest.main()
