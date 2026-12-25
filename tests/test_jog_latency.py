"""The running time of a scratch through the bridge. The replays only compare what is sent, not when."""

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))      # started as a file by BridgeLatencyTest

from rekordjog500.__main__ import live
from rekordjog500.bridge_process import BRIDGE_ARGUMENTS, CREATE_NO_WINDOW
from rekordjog500.ddj_sx_protocol import SXGeometry
from rekordjog500.input_events import InputEvents
from rekordjog500.jog_latency import LIMIT_99_MS, LIMIT_MEDIAN_MS, analyse, pair, share
from rekordjog500.translate import Translator

ROOT = Path(__file__).resolve().parent.parent


def gesture(seconds):
    """(time, message) of scratching on deck 1: to and fro, slow and fast, the hand stays on the platter."""
    events, at, way = [(0., (0x91, 8, 0x7F))], .02, 1
    while at < seconds:
        for step in range(120):
            events.append((at, (0xB1, 0x0A, 1 if way > 0 else 0x7F)))
            at += .0012 + .008 * abs(step - 60) / 60
        way = -way
    return [*events, (at, (0x91, 8, 0))]


def play(events, send):
    """Send in real time; returns the (time, deck) of every wheel step."""
    from rekordjog500.windows_timing import WindowsTimer

    steps = []
    with WindowsTimer() as timer:
        start = perf_counter() + .05
        for at, message in events:
            while perf_counter() < start + at:
                timer.wait(start + at)
            now = perf_counter()
            if message[0] == 0xB1:
                steps.append((now, 0))
            send(now, message)
    return steps


class AnalysisTest(unittest.TestCase):
    ROWS = [["0.0", "clock_origin", "", "", "", "", "", ""],
            ["1.000", "input", "1", "1000", "1", "B1 0A 01", "", ""], ["1.0001", "dequeue", "1", "1000", "1", "B1 0A 01", "", ""],
            ["1.001", "sdk_end", "1", "1000", "1", "B1 0A 01", "B0 22 43", ""],
            ["1.012", "input", "2", "1010", "2", "B1 0A 01", "", ""], ["1.020", "sdk_end", "", "", "", "", "B0 22 43", ""],
            ["2.000", "input", "3", "2000", "1", "B4 0A 01", "", ""], ["2.001", "sdk_end", "", "", "", "", "B0 1F 43", ""]]

    def test_the_log_gives_the_three_times(self):
        result = analyse(self.ROWS)
        self.assertEqual([round(value, 3) for value in result.send], [1., 8.])
        self.assertEqual([round(value, 3) for value in result.driver], [0., 2.])
        self.assertEqual([round(value, 3) for value in result.wait], [.1])
        self.assertEqual(result.peak, 2)
        self.assertTrue(result.slow)
        self.assertIn("SLOWER", result.text())
        self.assertIn("no scratching", analyse(self.ROWS[-2:]).text())


@unittest.skipUnless(os.name == "nt", "Windows timer")
class LoopLatencyTest(unittest.TestCase):
    """The main loop with the real queue, timer and jog path, without ports."""

    def measure(self, control_timer=None):
        from rekordjog500.windows_timing import WindowsTimer

        source = type("Source", (), {"error": None})()
        source.events = InputEvents(touch="note", jog_limit=6, jog_40_is_motion=True, acknowledged_vinyl=True)
        translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=SXGeometry())
        translator.follow_vinyl(0, True)
        sent, failed = [], []

        def loop():
            try:
                live(source, translator, lambda message: sent.append((perf_counter(), message)), perf_counter() + 2.6,
                     jog_max_age=.008, wake=timer.wait, control_timer=control_timer)
            except BaseException as error:
                failed.append(error)

        with WindowsTimer(with_input=True) as timer:
            source.events.set_waker(timer.signal)
            worker = threading.Thread(target=loop)
            worker.start()
            steps = play(gesture(2.), lambda now, message: source.events.put(now, 0, message))
            worker.join()
            source.events.set_waker(None)
        self.assertEqual(failed, [])
        return pair(steps, ([at for at, message in sent if message[:2] == (0xB0, 0x22)], []))

    def test_a_scratch_leaves_the_main_loop_at_once(self):
        # The computer may be busy with other things for a moment: the best of three runs counts.
        runs = []
        for _ in range(3):
            times = self.measure()
            self.assertGreater(len(times), 300)
            runs.append((share(times, .5), share(times, .99)))
            if runs[-1][0] <= LIMIT_MEDIAN_MS and runs[-1][1] <= LIMIT_99_MS:
                return
        self.fail(f"scratching is late, (median, 99 %) in ms: {runs}")

    def test_the_measurement_notices_work_that_holds_up_the_loop(self):
        times = self.measure(lambda now: time.sleep(.006))
        self.assertGreater(share(times, .5), LIMIT_MEDIAN_MS)


@unittest.skipUnless(os.environ.get("REKORDJOG_TEST_VIRTUAL_MIDI") == "1", "needs the driver and a closed Rekordbox")
class BridgeLatencyTest(unittest.TestCase):
    """The complete bridge as it is started for the user, from the wheel to Rekordbox's port (measured outside)."""

    def test_from_the_wheel_to_the_port_of_rekordbox(self):
        # In a process of its own: afterwards Windows shows this process no new MIDI ports, other tests need them.
        child = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--bridge"], cwd=ROOT, timeout=90,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        print(child.stdout.strip())


class BridgeMeasurement(unittest.TestCase):
    """Run by BridgeLatencyTest only."""

    NAME = "RJ Test Hercules"

    def runTest(self):
        from rekordjog500.virtualmidi import VirtualMidiDevice
        from rekordjog500.winmm import Midi

        midi, got = Midi(), []
        with tempfile.TemporaryDirectory() as folder, VirtualMidiDevice(self.NAME) as device:
            midi.wait_for_duplex_port(self.NAME)
            arguments = list(BRIDGE_ARGUMENTS)
            arguments[arguments.index("--latency-log") + 1] = str(Path(folder) / "latency.csv")
            with (Path(folder) / "out.txt").open("wb") as output:
                bridge = subprocess.Popen(
                    [sys.executable, "-u", "-B", "-m", "rekordjog500", *arguments, "--input", self.NAME,
                     "--controller-led-output", self.NAME, "--settings-file", str(Path(folder) / "none.json"), "--fenster"],
                    cwd=ROOT, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
            try:
                for _ in range(80):
                    text = (Path(folder) / "out.txt").read_text(encoding="utf-8", errors="replace")
                    if "BEREIT" in text or bridge.poll() is not None:
                        break
                    time.sleep(.25)
                self.assertIn("BEREIT", text)
                port = {way: next(p for p in midi.ports(way) if p.name == "PIONEER DDJ-SX") for way in ("In", "Out")}
                with midi.input(port["In"], observe_input=lambda at, message: got.append((at, message))), \
                        midi.output(port["Out"]) as rekordbox:
                    rekordbox.send((0x90, 0x0D, 0x7F))             # the vinyl lamp, as Rekordbox reports it
                    time.sleep(2.)       # the bridge asks for the knob positions first (control_sync.py)
                    runs = []
                    for _ in range(3):
                        steps = play(gesture(2.), lambda now, message: device.send(message))
                        time.sleep(.2)
                        times = pair(steps, ([at for at, message in got if message[:2] == (0xB0, 0x22)], []))
                        self.assertGreater(len(times), 300)
                        runs.append((share(times, .5), share(times, .99)))
                        if runs[-1][0] <= LIMIT_MEDIAN_MS and runs[-1][1] <= LIMIT_99_MS:
                            break
            finally:
                try:
                    bridge.communicate(b"STOP\n", 10)
                except subprocess.TimeoutExpired:
                    bridge.kill()
                    bridge.communicate()
        print(f"scratch through the whole bridge, (median, 99 %) in ms: {[(round(a, 2), round(b, 2)) for a, b in runs]}")
        self.assertLessEqual(runs[-1][0], LIMIT_MEDIAN_MS, runs)
        self.assertLessEqual(runs[-1][1], LIMIT_99_MS, runs)


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(loader.loadTestsFromTestCase(case)
                              for case in (AnalysisTest, LoopLatencyTest, BridgeLatencyTest))


if __name__ == "__main__":
    if "--bridge" in sys.argv:
        raise SystemExit(not unittest.TextTestRunner().run(BridgeMeasurement()).wasSuccessful())
    unittest.main()
