import csv
import unittest
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rekordjog500.app_probe import audio_paths, run_full
from rekordjog500.jog_diagnostics import rim_shift_groups
from rekordjog500.latency import LatencyLog
from rekordjog500.probe_integrity import audit
from rekordjog500.sx_search_conditions import CONDITIONS, condition_trials, recordings, report_conditions


class SearchConditionsTest(unittest.TestCase):
    def test_controlled_pipelines_use_identical_cc1f_at_all_settings(self):
        for deck in (0, 1):
            reference = condition_trials(deck, CONDITIONS[0][0])
            self.assertEqual(len(reference), 7)
            for label, _, _ in CONDITIONS[1:]:
                other = condition_trials(deck, label)
                self.assertEqual([x.events for x in reference], [x.events for x in other])
            self.assertEqual({packet[:2] for trial in reference for _, packet in trial.events},
                             {(0xB0 + deck, 0x1F)})

    def test_optional_fine_pad_trials_pair_buttons_and_use_the_correct_deck(self):
        for deck in (0, 1):
            fine = [t for t in condition_trials(deck, "90qoff", fine=True) if "-fine-" in t.label]
            self.assertEqual(len(fine), 5)
            self.assertEqual({(p[0], p[1]) for t in fine for _, p in t.events},
                             {(0x97 + deck, 0x40), (0x97 + deck, 0x41)})
            for trial in fine:
                for (at, press), (released, release) in zip(trial.events[::2], trial.events[1::2]):
                    self.assertLess(at, released)
                    self.assertEqual(release, (*press[:2], 0))
                    self.assertEqual(press[2], 127)

    def test_integrity_of_three_stages_and_release_if_a_pad_test_is_interrupted(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "probe.csv"
            interrupted = False
            emitted = []
            now = 0.

            @contextmanager
            def timer():
                def wait(deadline):
                    nonlocal now
                    now = max(now, deadline)
                    if interrupted:
                        raise KeyboardInterrupt
                yield wait

            with LatencyLog(path) as log:
                now = log.started

                def record(message):
                    log.mark("sdk_end", timestamp=now, output=message)
                sequence = 0
                for label, _, _ in CONDITIONS:
                    sequence = run_full(record, log, condition_trials(1, label, fine=label == "90qoff"),
                                        clock=lambda: now, timer=timer, slot=1.65, sequence=sequence)
            with path.open(newline="") as stream:
                result = audit(list(csv.DictReader(stream)))
            self.assertEqual(len(result), 26)
            self.assertEqual({row[0] for row in result.values()}, {"complete"})
            self.assertEqual(sum(row[4] for row in result.values()), 154)

            trial = condition_trials(1, "90qoff", fine=True)[7]

            def sink(message):
                nonlocal interrupted
                emitted.append(message)
                interrupted = True

            with LatencyLog(Path(folder) / "interrupt.csv") as log:
                now = log.started
                with self.assertRaises(KeyboardInterrupt):
                    run_full(sink, log, [trial], clock=lambda: now, timer=timer)
            self.assertEqual(emitted, [(0x98, 0x41, 127), (0x98, 0x41, 0)])

    @unittest.skipUnless(Path("captures/rim-shift-comparison-01.csv").is_file(), "local raw capture absent")
    def test_groups_cover_all_real_rim_ticks_and_separate_shift(self):
        rows = list(csv.DictReader(StringIO(rim_shift_groups(Path("captures/rim-shift-comparison-01.csv")))))
        self.assertEqual(len(rows), 12)
        self.assertEqual(sum(int(row["packets"]) for row in rows if row["shift"] == "0"), 1073)
        self.assertEqual(sum(int(row["packets"]) for row in rows if row["shift"] == "1"), 2118)
        self.assertEqual({row["max_abs_tick"] for row in rows}, {"1"})

    def test_summary_compares_only_validated_same_direction_shifts(self):
        with TemporaryDirectory() as folder:
            base = Path(folder) / "comparison.wav"
            for (label, _, _, wav), shift in zip(recordings(base), (666.667, 666.600, 500.0)):
                _, points, actions, summary = audio_paths(wav)
                points.write_text("time_s,position_s\n.48,2\n.50,2.02\n", encoding="utf-8")
                actions.write_text(f"label,start_s,stop_s,ticks\n{label}-cc1f-single-cw,.49,.51,0\n"
                                   f"{label}-cc1f-single-ccw,.80,.85,0\n", encoding="utf-8")
                summary.write_text(
                    "label,probe_integrity,quality,acknowledged_wire,settled_track_shift_ms,"
                    "audio_after_last_input_ms\n"
                    f"{label}-cc1f-single-cw,complete,audio-change,1,{shift},40\n"
                    f"{label}-cc1f-single-ccw,incomplete,audio-change,0,{-shift},40\n", encoding="utf-8")
            with patch("rekordjog500.sx_search_conditions.report_audio"):
                report_conditions(base, Path(folder) / "midi.csv")
            with base.with_suffix(".conditions.csv").open(newline="") as stream:
                ratios = {row["label"]: row["ratio_to_90qoff"] for row in csv.DictReader(stream)}
        self.assertEqual(ratios["90qon-cc1f-single-cw"], "0.9999")
        self.assertEqual(ratios["120qoff-cc1f-single-cw"], "0.7500")
        self.assertEqual(ratios["120qoff-cc1f-single-ccw"], "")
