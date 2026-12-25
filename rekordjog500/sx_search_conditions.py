"""Rekordbox search comparison at fixed grid and Quantize settings."""

import csv
from time import perf_counter

from .app_probe import BASE, Trial, audio_paths, capture_audio, report_audio, run_full, windows_timer
from .definitions import TargetCC
from .position_probe import load_points, read_actions
from .sx_final_probe import position_jumps

CONDITIONS = (("90qoff", 90, False), ("90qon", 90, True), ("120qoff", 120, False))
SLOT = 1.65
FINE_REVERSE = 0x40
FINE_FORWARD = 0x41


def condition_trials(deck, label, *, fine=False):
    """Render the same command times and bytes under each application condition."""
    trials = []

    def add(name, packets, phases=()):
        end = max(.08, packets[-1][0]) if packets else .08
        trials.append(Trial(f"{label}-{name}", BASE, True, end, tuple(packets), phases, direct=True))

    add("control", ())
    for name, count, gap in (("single", 1, 0.), ("burst6", 6, .003), ("spaced6", 6, .120)):
        for direction in (1, -1):
            turn = "cw" if direction > 0 else "ccw"
            add(f"cc1f-{name}-{turn}", [(i * gap, (0xB0 + deck, TargetCC.JOG_SEARCH, 64 + direction))
                                       for i in range(count)])

    if fine:
        def clicks(directions):
            packets = []
            for index, direction in enumerate(directions):
                note = FINE_FORWARD if direction > 0 else FINE_REVERSE
                status = 0x97 + deck
                start = index * .035
                packets.extend(((start, (status, note, 127)), (start + .012, (status, note, 0))))
            return packets

        for sign, turn in ((1, "cw"), (-1, "ccw")):
            add(f"fine-single-{turn}", clicks([sign]))
            add(f"fine-dozen-{turn}", clicks([sign] * 12))
        add("fine-reverse-stop", clicks([1] * 6 + [-1] * 6),
            phases=((.210, "reverse-ccw"), (.385, "last-motion"), (.397, "release")))
    return trials


def recordings(base):
    return tuple((label, bpm, quantize, base.with_name(f"{base.stem}.{label}{base.suffix}"))
                 for label, bpm, quantize in CONDITIONS)


def run_conditions(sink, latency, base, *, deck=1, fine=False, line_input=False):
    stages = recordings(base)
    if any(path.exists() for _, _, _, wav in stages for path in (wav, *audio_paths(wav))):
        raise ValueError(f"{base}: Choose a new name for the measurement files.")
    if base.with_suffix(".conditions.csv").exists():
        raise ValueError(f"{base}: Choose a new name for the comparison.")
    sequence = 0
    for label, bpm, quantize, wav in stages:
        state = "AN" if quantize else "AUS"       # data values of the logs, not translated
        fine_now = fine and label == "90qoff"
        pad = " Select Beat Jump FINE in the pad panel." if fine_now else ""
        input(f"Deck {deck}: test track, grid {bpm} BPM, Q {state}, tempo 0, SYNC/SLIP OFF (AUS)."
              f"{pad} Start playback near the beginning, then Enter. ")
        latency.mark("app_probe_context", detail=f"{label} deck={deck} grid_bpm={bpm} "
                                               f"quantize={state} source=operator")
        trials = condition_trials(deck - 1, label, fine=fine_now)
        with capture_audio(wav, len(trials) * SLOT, line_input=line_input):
            sequence = run_full(sink, latency, trials, clock=perf_counter, timer=windows_timer,
                                slot=SLOT, sequence=sequence)


def report_conditions(base, midi, *, deck=1):
    rows = []
    fields = ("label", "probe_integrity", "quality", "acknowledged_wire",
              "settled_track_shift_ms", "audio_after_last_input_ms")
    for label, _, _, wav in recordings(base):
        report_audio(wav, midi, deck=deck, label_prefix=f"{label}-")
        _, position_path, actions_path, summary_path = audio_paths(wav)
        points = load_points(position_path)
        actions = read_actions(actions_path)
        with summary_path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                jumps = ""
                if (row["probe_integrity"] == "complete" and "-cc1f-" in row["label"]
                        and row["quality"] in ("audio-change", "track-shift-only", "no-audio-change")):
                    start, stop, _, following, _ = actions[row["label"]]
                    hits = position_jumps(points, start, min(stop + .49, following - .05))
                    jumps = " ".join(f"{value * 1000:+.1f}" for value in hits) or "-"
                rows.append((row, jumps))
    comparable = {}
    for row, _ in rows:
        if row["probe_integrity"] == "complete" and row["settled_track_shift_ms"]:
            label, test = row["label"].split("-", 1)
            comparable[label, test] = float(row["settled_track_shift_ms"])
    output = base.with_suffix(".conditions.csv")
    with output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow((*fields, "detected_jumps_ms", "ratio_to_90qoff"))
        for row, jumps in rows:
            label, test = row["label"].split("-", 1)
            reference = comparable.get(("90qoff", test), 0.)
            measured = comparable.get((label, test))
            ratio = "" if (label == "90qoff" or abs(reference) < 20 or measured is None
                           or reference * measured <= 0) else f"{measured / reference:.4f}"
            writer.writerow((*(row[field] for field in fields), jumps, ratio))
    print(f"DDJ-SX search comparison: {output}")
