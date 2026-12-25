import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from rekordjog500.latency import LatencyLog
from rekordjog500.mixer_value_probe import VALUES, packets_for, run


class MixerValueProbeTest(unittest.TestCase):
    def test_probe_formats_use_deck_and_split_bytes_correctly(self):
        self.assertEqual(packets_for("high", 2, "native-14", 8193),
                         ((0xB1, 0x07, 64), (0xB1, 0x27, 1)))
        self.assertEqual(packets_for("gain", 1, "native-reversed", 8193),
                         ((0xB0, 0x24, 1), (0xB0, 0x04, 64)))
        self.assertEqual(packets_for("mid", 2, "native-msb", 8193), ((0xB1, 0x0B, 64),))
        self.assertEqual(packets_for("filter", 2, "native-center", 8192),
                         ((0xB6, 0x18, 64), (0xB6, 0x38, 0), (0x96, 0x75, 0)))
        self.assertEqual(packets_for("low", 1, "learn-14", 8193),
                         ((0xBF, 0x10, 64), (0xBF, 0x30, 1)))
        self.assertEqual(packets_for("low", 1, "learn-7", 8193), ((0xBF, 0x10, 64),))

    def test_probe_sweeps_in_both_directions_and_restores_midpoint(self):
        log, sink, wait = Mock(), Mock(), Mock()
        run(sink, log, control="gain", deck=1, format_name="native-14", hold=1., wait=wait)
        checkpoints = [int(call.kwargs["detail"].rsplit("|", 1)[1]) for call in log.mark.call_args_list
                       if call.args == ("mixer_probe_checkpoint",)]
        self.assertEqual(checkpoints, list(VALUES) + list(reversed(VALUES)))
        packets = [call.args[0] for call in sink.call_args_list]
        self.assertEqual(packets[2 * len(VALUES) - 2:2 * len(VALUES)],
                         [(0xB0, 4, 127), (0xB0, 0x24, 127)])
        self.assertEqual(packets[-2:], [(0xB0, 4, 64), (0xB0, 0x24, 0)])
        self.assertEqual(wait.call_args_list[0].args, (.004,))

    def test_timestamped_log_names_are_exclusive_even_at_same_clock_value(self):
        with TemporaryDirectory() as folder:
            base = Path(folder) / "probe.csv"
            base.write_text("existing", encoding="utf-8")
            with patch("rekordjog500.latency.datetime") as clock:
                clock.now.return_value = datetime(2026, 12, 13, tzinfo=timezone.utc)
                with LatencyLog(base, timestamped=True) as a, LatencyLog(base, timestamped=True) as b:
                    self.assertNotEqual(a.path, b.path)
                    self.assertTrue(a.path.name.startswith("probe-20261213"))
                    self.assertTrue(b.path.stem.endswith("-2"))
            self.assertEqual(base.read_text(encoding="utf-8"), "existing")

