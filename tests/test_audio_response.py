import csv
import math
import unittest
import wave
from array import array
from pathlib import Path
from tempfile import TemporaryDirectory

from rekordjog500.app_probe import full_trials, run
from rekordjog500.audio_response import assess, reference_changes, reversal
from rekordjog500.position_probe import (
    HZ_PER_SECOND, RATE, REFERENCE_HZ, START_HZ, Point, position_points, write_actions,
)


class AudioResponseTest(unittest.TestCase):
    def test_waveform_checks_control_and_known_small_displacement(self):
        cases = ((0, "no-audio-change"), (.007, "audio-change"), (.010, "track-shift-only"))
        with TemporaryDirectory() as work:
            path = Path(work) / "probe.wav"
            for step, expected in cases:
                delay = .055
                start = .60
                samples = array("h")
                for i in range(round(1.3 * RATE)):
                    t = i / RATE
                    p = 4 + t + (step if t >= start + delay else 0)
                    phase = START_HZ * p + HZ_PER_SECOND * p * p / 2
                    samples.extend(round(600 * math.sin(math.tau * phase))
                                   for phase in (REFERENCE_HZ * p, phase))
                with wave.open(str(path), "wb") as stream:
                    stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
                    stream.writeframes(samples.tobytes())
                status, onset, _, end = assess(position_points(path), reference_changes(path),
                                               start, start + .046, 0, 1.3)
                self.assertEqual(status, expected)
                if expected == "audio-change":
                    self.assertAlmostEqual(onset, delay, delta=.00501)
                else:
                    self.assertIsNone(onset)
                self.assertAlmostEqual(end, step, delta=.002)

    def test_reversal_requires_consecutive_signed_position_changes(self):
        points = [Point(i * .008, 1 + .016 * i if i < 10 else 1.32 - .016 * i)
                  for i in range(25)]
        self.assertAlmostEqual(reversal(points, .072, .19, 0), 8)
        self.assertIsNone(reversal(points[::3], .07, .19, 0))

    def test_probe_counts_actual_ticks_without_counting_notes_or_controls(self):
        with TemporaryDirectory() as work:
            source = Path(work) / "midi.csv"
            source.write_text("seconds,stage,input,detail\n"
                              "0.100,app_probe_start,,shift\n"
                              "0.100,input,B4 09 02,\n"
                              "0.150,input,91 08 7F,\n"
                              "0.170,input,B4 09 7D,\n"
                              "0.170,app_probe_stop,,shift\n"
                              "0.250,app_probe_start,,control\n"
                              "0.350,app_probe_stop,,control\n", encoding="utf-8")
            output = source.with_name("actions.csv")
            write_actions(source, output, 1, -.02)
            rows = list(csv.DictReader(output.read_text().splitlines()))
            self.assertEqual([row["ticks"] for row in rows], ["5", "0"])

    def test_full_probe_routes_and_restores_vinyl_with_zero_midi_controls(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        time = SimpleNamespace(now=0.)
        log = SimpleNamespace(current=None, labels={})
        outputs = []
        def mark(stage, timestamp=None, detail=""):
            if stage == "app_probe_start":
                log.labels[detail] = []
        log.mark = mark
        def sink(message):
            outputs.append(message)
            if log.current is not None:
                next(reversed(log.labels.values())).append(message)

        @contextmanager
        def timer():
            def wait_until(deadline):
                time.now = deadline
            yield wait_until
        run(sink, log, clock=lambda: time.now, timer=timer, suite="full", repeats=2)
        self.assertEqual(len(log.labels), len(full_trials(2)))
        self.assertEqual(log.labels["01-control"], [])
        self.assertEqual(log.labels["02-touch-vinyl-off"], [])
        self.assertEqual(log.labels["01-touch-vinyl-on"], [(0x90, 0x36, 127), (0x90, 0x36, 0)])
        self.assertEqual({code for _, code, _ in log.labels["02-platter-vinyl-off"]}, {0x23})
        self.assertEqual({code for _, code, _ in log.labels["02-shift-bend-vinyl-off"]}, {0x21})
        self.assertEqual({value > 64 for status, _, value in log.labels["01-scratch-reverse-hold"]
                          if status == 0xB0}, {True, False})
        self.assertEqual(outputs[-2:], [(0x90, 0x17, 127), (0x90, 0x17, 0)])
