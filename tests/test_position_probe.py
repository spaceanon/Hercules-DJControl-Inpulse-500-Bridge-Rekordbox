import csv
import json
import math
import unittest
import wave
from array import array
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from rekordjog500.position_probe import (
    HZ_PER_SECOND, RATE, REFERENCE_HZ, START_HZ, Point, aligned_offset, compare, motion_metrics, position_points,
    write_actions, write_points,
)


class PositionProbeTest(unittest.TestCase):
    def test_position_survives_forward_and_reverse_global_pitch_scaling(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.wav"
            for speed in (.7, -1.4):
                samples = array("h")
                for frame in range(RATE // 4):
                    source = 7 + speed * frame / RATE
                    samples.append(round(4000 * math.sin(math.tau * REFERENCE_HZ * source)))
                    phase = START_HZ * source + HZ_PER_SECOND * source ** 2 / 2
                    samples.append(round(4000 * math.sin(math.tau * phase)))
                with wave.open(str(path), "wb") as stream:
                    stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
                    stream.writeframes(samples.tobytes())
                positions = position_points(path)
                self.assertGreater(len(positions), 20)
                for point in positions:
                    self.assertIsNotNone(point.position)
                    self.assertAlmostEqual(point.position, 7 + speed * point.time, delta=.004)

    def test_motion_metrics_use_observed_baseline_and_require_valid_audio(self):
        self.assertEqual(motion_metrics([Point(0.01 * i, None) for i in range(100)], .20, .60),
                         (None, None, None))
        points = []
        for i in range(81):
            time = i * .008
            movement = min(max(0, time - .248), .16)
            points.append(Point(time, 5 + time + 2 * movement))
        delay, displacement, tail = motion_metrics(points, .20, .402)
        self.assertAlmostEqual(delay, 56, delta=8)
        self.assertAlmostEqual(displacement, .304, delta=.02)
        self.assertAlmostEqual(tail, .016, delta=.016)
        self.assertIsNone(motion_metrics(points, .20, .402, next_start=.426)[2])
        self.assertEqual(motion_metrics(points, .20, .402, previous_stop=.18),
                         (None, None, None))

    def test_extracts_jog_actions_and_maps_audio_offset(self):
        with TemporaryDirectory() as tmp:
            raw, markers = Path(tmp) / "raw.csv", Path(tmp) / "actions.csv"
            raw.write_text("seconds,status,data1,data2\n"
                           "0.100,B1,09,01\n0.105,B1,09,01\n0.110,B1,09,01\n"
                           "0.200,B1,09,7F\n0.205,B1,09,7D\n0.210,B1,09,7F\n",
                           encoding="utf-8")
            write_actions(raw, markers, 1, .05)
            self.assertEqual(markers.read_text().splitlines(), [
                "label,start_s,stop_s,ticks", "rim-cw-01,0.150000,0.160000,3",
                "rim-ccw-01,0.250000,0.260000,5",
            ])

    def test_action_labels_track_vinyl_and_surface_touch(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            midi = path / "raw.csv"
            midi.write_text("seconds,status,data1,data2\n0,91,08,7F\n"
                            "0.015,B1,0A,01\n0.02,B1,0A,01\n0.03,B1,0A,01\n"
                            "0.04,91,03,7F\n0.05,91,03,00\n"
                            "0.065,B1,0A,01\n0.07,B1,0A,01\n0.08,B1,0A,01\n", encoding="utf-8")
            output = path / "actions.csv"
            write_actions(midi, output, 1, 0, "on")
            data = list(csv.DictReader(output.read_text().splitlines()))
            self.assertEqual([row["label"] for row in data],
                             ["vinyl-on-scratch-cw-01", "vinyl-off-platter-cw-01"])

    def test_audio_and_midi_clocks_use_common_qpc_origin(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            audio, midi, clock = root / "audio.json", root / "midi.csv", root / "midi.json"
            audio.write_text(json.dumps({"first_sample_qpc": 214.50, "frames": 4810,
                                         "timestamp_discontinuities": 0}), encoding="utf-8")
            midi.write_text("stage,detail\nclock_origin,215.05\n", encoding="utf-8")
            clock.write_text('{"midi_origin_qpc": 214.2}', encoding="utf-8")
            self.assertAlmostEqual(aligned_offset(midi, audio, None), .55)
            self.assertAlmostEqual(aligned_offset(midi, audio, clock), -.30)
            audio.write_text(json.dumps({"first_sample_qpc": 214.50, "frames": 4810,
                                         "timestamp_discontinuities": 1}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "time base"):
                aligned_offset(midi, audio, None)

    def test_short_gesture_can_react_after_the_last_tick(self):
        points = [Point(i * .008, 1 + i * .008 + (.11 if i >= 34 else 0)) for i in range(65)]
        onset, _, tail = motion_metrics(points, .200, .245)
        self.assertAlmostEqual(onset, 72)
        self.assertAlmostEqual(tail, .11)

    def test_paired_audio_distinguishes_later_response_and_longer_tail(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            markers = root / "actions.csv"
            markers.write_text("label,start_s,stop_s,ticks\nrim-test,0.250,0.580,120\n",
                               encoding="utf-8")
            for name, onset, end in (("reference", .295, .580), ("test", .305, .608)):
                samples = array("h")
                for index in range(RATE):
                    time = index / RATE
                    position = 8 + time + .9 * min(max(0, time - onset), end - onset)
                    reference = REFERENCE_HZ * position
                    probe = START_HZ * position + HZ_PER_SECOND * position ** 2 / 2
                    samples.extend(round(4500 * math.sin(math.tau * phase))
                                   for phase in (reference, probe))
                recorded = root / f"{name}.wav"
                with wave.open(str(recorded), "wb") as stream:
                    stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
                    stream.writeframes(samples.tobytes())
                write_points(root / f"{name}.csv", position_points(recorded))
            output = StringIO()
            with redirect_stdout(output):
                compare(root / "reference.csv", markers, root / "test.csv", markers)
            result = next(csv.DictReader(output.getvalue().splitlines()))
            self.assertGreater(float(result["test_reaction_ms"]), float(result["reference_reaction_ms"]))
            self.assertGreater(float(result["test_tail_s"]) - float(result["reference_tail_s"]), .010)
            self.assertEqual(float(result["test_ticks"]), 120)
            self.assertAlmostEqual(float(result["test_displacement_ms_per_tick"]), 2, delta=.25)
