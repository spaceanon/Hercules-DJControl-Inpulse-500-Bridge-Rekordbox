import csv
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from rekordjog500.mixer_screen import MixerScreen, compare, pointer_angle, summarize


def knob(*angles):
    pixels = bytearray(31 * 31 * 4)
    for angle in map(math.radians, angles):
        for radius in range(7, 13):
            x = round(15 + math.sin(angle) * radius)
            y = round(15 - math.cos(angle) * radius)
            offset = (y * 31 + x) * 4
            pixels[offset:offset + 4] = bytes((20, 100, 230, 0))
    return pixels


class MixerScreenTest(unittest.TestCase):
    def test_extracts_pointer_angle_across_full_wrap(self):
        options = dict(center=(15, 15), radii=(6, 13), rgb=(230, 100, 20), tolerance=2)
        for angle in (-179, -128, -60, 0, 60, 128, 179):
            actual = pointer_angle(31, 31, knob(angle), **options)
            self.assertLess(abs((actual - angle + 180) % 360 - 180), 3)
        self.assertIsNone(pointer_angle(31, 31, knob(), **options))
        self.assertIsNone(pointer_angle(31, 31, knob(-60, 60), **options))

    def test_checkpoints_sync_with_capture_and_exclude_missing_or_ambiguous_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "probe.csv"
            profile = path.with_suffix(".json")
            profile.write_text(json.dumps(dict(control="high", deck=1, region=[20, 25, 31, 31],
                                               layout="test", client_size=[100, 100], center=[15, 15],
                                               radii=[6, 13], rgb=[230, 100, 20])), encoding="utf-8")
            logger, capture = Mock(), Mock()
            logger.path = path
            capture.capture.side_effect = [(31, 31, knob(0), 0.1, 0.2),
                                           (31, 31, knob(-128), 1.01, 1.03),
                                           (31, 31, knob(-128), 2.01, 2.03),
                                           (31, 31, knob(-95), 3.01, 3.03),
                                           (31, 31, knob(-128, 90), 4.01, 4.03),
                                           OSError("window lost")]
            screen = MixerScreen(profile, logger, control="high", deck=1, capture=capture)
            screen.sample("preflight", preflight=True)
            rows = []
            for index, value in enumerate((0, 127, 1638, 8192, 16383, 16383), 1):
                detail = f"{index}|high|1|native-14|up|{value}"
                rows.append((index, "mixer_probe_checkpoint", detail))
                if index == 6:
                    continue
                screen.sample(detail)
                call = logger.mark.call_args
                self.assertEqual(call.args[0], "mixer_screen_sample")
                rows.append((call.kwargs.get("timestamp", index), call.args[0], call.kwargs["detail"]))
            self.assertEqual(capture.capture.call_args.kwargs["client_size"], [100, 100])
            self.assertTrue((screen.folder / "001.bmp").read_bytes().startswith(b"BM"))
            self.assertFalse((screen.folder / "005.bmp").exists())
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("seconds", "stage", "detail"))
                writer.writerows(rows)
            result = summarize(path, resolution=2)
            self.assertEqual(result["measured"], 3)
            self.assertEqual(result["endpoints"][0]["first_distinguishable_value"], {"low": 1638})
            self.assertEqual(result["points"][0]["capture_delay_ms"], 20)
            self.assertEqual([p["status"] for p in result["points"][-3:]],
                             ["pointer-ambiguous", "capture-error", "missing"])
            paired = compare([path, path], resolution=2)["comparisons"][0]
            self.assertEqual(paired["status"], "ok")
            self.assertEqual(len(paired["points"]), 3)
            self.assertTrue(all(not p["distinguishable"] for p in paired["points"]))
