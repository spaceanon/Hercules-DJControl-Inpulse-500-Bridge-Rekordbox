"""Reconcile scheduled gestures with command admission and driver acknowledgments."""

import csv
from bisect import bisect_right
from collections import Counter
from pathlib import Path


def audit(rows):
    labels = sorted((float(row["seconds"]), row["detail"]) for row in rows
                    if row["stage"] == "app_probe_start")
    if not labels:
        return {}
    starts, names = zip(*labels)
    plans, timing = {}, {}
    finished = set()
    skipped = Counter()
    counts = Counter()
    owners = {}
    for row in rows:
        stage, detail = row["stage"], row["detail"]
        if stage == "app_probe_plan":
            label, events, sends = detail.split("|")
            plans[label] = int(events), int(sends) if sends else None
        elif stage == "app_probe_timing":
            label, slip, stretched = detail.split("|")
            timing[label] = float(slip), stretched == "1"
        elif stage == "app_probe_stop":
            finished.add(detail)
        elif stage == "app_probe_late":
            skipped[detail] += 1
        elif stage in ("input", "app_probe_command") and row["id"]:
            index = bisect_right(starts, float(row["seconds"]) + .0000001) - 1
            if index >= 0:
                label = names[index]
                owners[row["id"]] = label
                counts[label] += 1

    if not plans:
        # Older native-search logs used a fixed matrix and did not store their manifest.
        from .app_probe import native_search_trials

        for repeats in (1, 2):
            trials = native_search_trials(repeats)
            if set(names) == {trial.label for trial in trials}:
                plans = {trial.label: (len(trial.events), len(trial.events)) for trial in trials}
                break

    acknowledged = Counter(owners[row["id"]] for row in rows
                           if row["stage"] in ("sdk_end", "winmm_end") and row["id"] in owners)
    result = {}
    for label in names:
        expected, expected_wire = plans.get(label, (None, None))
        slip, stretched = timing.get(label, (None, False))
        if (label not in finished or skipped[label] or (expected is not None and counts[label] != expected)
                or (expected_wire is not None and acknowledged[label] != expected_wire)):
            quality = "incomplete"
        elif stretched:
            quality = "timing-stretched"
        elif expected is None:
            quality = "unverified"
        else:
            quality = "complete"
        result[label] = (quality, expected, counts[label], expected_wire, acknowledged[label],
                         skipped[label], slip)
    return result


FIELDS = ("probe_integrity", "expected_inputs", "admitted_inputs", "expected_wire",
          "acknowledged_wire", "skipped_inputs", "peak_schedule_slip_ms")


def write_audit(path: Path, out) -> None:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        result = audit(list(csv.DictReader(stream)))
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("label", *FIELDS))
    for label, values in result.items():
        writer.writerow((label, *values))
