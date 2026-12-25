"""Paired Rekordbox trials with equal DDJ-SX rim packets and controlled search."""

import csv
from time import perf_counter

from .app_probe import BASE, Trial, audio_paths, capture_audio, report_audio, run_full, windows_timer
from .ddj_sx_protocol import SXGeometry
from .definitions import HardwareCC, HardwareNote, TargetCC
from .position_probe import load_points, read_actions
from .translate import Translator

SLOT = 1.65
PLATTER_STEP_DEGREES = 15


def pulses(deck, axis, count, gap, direction, *, start=0., shift=False):
    status = (0xB4 if shift else 0xB1) + deck
    return [(start + i * gap, (status, axis, direction % 128)) for i in range(count)]


def wire_packets(deck, events, **options):
    geometry = options.pop("geometry", SXGeometry())
    translator = Translator(ddj_sx_jog=True, ddj_sx_bend="native", sx_geometry=geometry,
                            jog_max_age=.008, **options)
    translator.follow_vinyl(deck, True)
    outgoing = []

    def flush(until):
        while translator.deadline is not None and translator.deadline <= until:
            at = translator.deadline
            outgoing.extend((at, packet) for packet in translator.flush(at))

    for at, message in events:
        flush(at)
        outgoing.extend((at, packet) for packet in translator.feed(message, at))
    flush(float("inf"))
    return tuple(outgoing)


def final_trials(deck):
    prefix = f"d{deck + 1}-"
    trials = []

    def add(name, packets, *, duration=None, phases=()):
        duration = max(.08, packets[-1][0] if packets else 0.) if duration is None else duration
        trials.append(Trial(prefix + name, BASE, True, duration, tuple(packets), phases, direct=True))

    add("control", ())
    # 24 ticks = 12 degrees. Only the MIDI address differs within each pair.
    for name, gap in (("slow", .035), ("mid", .007), ("fast", .0015)):
        for direction, turn in ((1, "cw"), (-1, "ccw")):
            gesture = pulses(deck, HardwareCC.JOG_EDGE, 24, gap, direction)
            for name_cc, options in (("21", {}), ("26", {"sx_rim_bend_cc26": True})):
                add(f"rim-{name}-{name_cc}-{turn}", wire_packets(deck, gesture, **options),
                    phases=((gesture[-1][0], "last-motion"),))

    # Direct search commands keep time, sign and payload controlled independently.
    for name, count, gap, units in (("single1", 1, 0., 1), ("single3", 1, 0., 3),
                                    ("burst6", 6, .003, 1), ("spaced6", 6, .12, 1)):
        for direction, turn in ((1, "cw"), (-1, "ccw")):
            add(f"cc1f-{name}-{turn}", [(i * gap, (0xB0 + deck, TargetCC.JOG_SEARCH,
                                                    64 + direction * units))
                                        for i in range(count)])

    shift, touch = (0x91 + deck, HardwareNote.SHIFT), (0x94 + deck, HardwareNote.JOG_TOUCH)
    reverse = .22
    outwards = pulses(deck, HardwareCC.JOG_TOP, 50, .003, 1, start=.06, shift=True)
    inwards = pulses(deck, HardwareCC.JOG_TOP, 50, .003, -1, start=reverse, shift=True)
    last = inwards[-1][0]
    release = last + .15
    gesture = [(0., (*shift, 127)), (.02, (*touch, 127)), *outwards, *inwards,
               (release, (*shift, 0)), (release + .02, (*touch, 0))]
    for name, options in (
            ("native", {}), ("wheel26", {"search_target": "wheel"}),
            ("detent", {"geometry": SXGeometry(platter_search_degrees=PLATTER_STEP_DEGREES)})):
        add(f"shift-{name}-reverse-stop", wire_packets(deck, gesture, **options),
            phases=((.06, "motion"), (reverse, "reverse-ccw"), (last, "last-motion"),
                    (release, "release")))
    return trials


def deck_recordings(wav):
    return tuple(wav.with_name(f"{wav.stem}.deck{deck}{wav.suffix}") for deck in (1, 2))


def run_final(sink, latency, wav, *, line_input=False):
    recordings = deck_recordings(wav)
    if wav.with_suffix(".comparison.csv").exists():
        raise ValueError(f"{wav}: Choose a new file name for the comparison.")
    for recording in recordings:
        if any(path.exists() for path in (recording, *audio_paths(recording))):
            raise ValueError(f"{recording}: Choose a new file name for the comparison.")
    sequence = 0
    for deck, recording in enumerate(recordings):
        input(f"Deck {deck + 1} only: play the stereo test track (vinyl ON, slip/SYNC OFF). "
              "Enter starts the measurement. ")
        trials = final_trials(deck)
        with capture_audio(recording, len(trials) * SLOT, line_input=line_input):
            sequence = run_full(sink, latency, trials, clock=perf_counter, timer=windows_timer,
                                slot=SLOT, sequence=sequence)


def position_jumps(points, start, end):
    """Find large discontinuities between nearby decoded positions at tempo zero."""
    readable = [point for point in points if start <= point.time <= end and point.position is not None]
    jumps = []
    for left, right in zip(readable, readable[1:]):
        gap = right.time - left.time
        jump = right.position - left.position - gap
        if 0 < gap <= .12 and abs(jump) >= .12:
            jumps.append(jump)
    return jumps


def report_final(wav, midi):
    """Summarize position, tail, wire integrity and detected jumps for both decks."""
    comparison = wav.with_suffix(".comparison.csv")
    rows = []
    fields = ("label", "probe_integrity", "quality", "acknowledged_wire", "jog_abs_steps",
              "settled_track_shift_ms", "audio_after_last_input_ms")
    for deck, recording in enumerate(deck_recordings(wav), start=1):
        report_audio(recording, midi, deck=deck, label_prefix=f"d{deck}-")
        _, position_path, actions_path, summary_path = audio_paths(recording)
        points = load_points(position_path)
        actions = read_actions(actions_path)
        with summary_path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                jumps = ""
                if row["probe_integrity"] == "complete" and row["quality"] in (
                        "audio-change", "track-shift-only", "no-audio-change") and (
                        "-cc1f-" in row["label"] or "-shift-" in row["label"]):
                    start, stop, _, following, _ = actions[row["label"]]
                    detected = position_jumps(points, start, min(stop + .49, following - .05))
                    jumps = " ".join(f"{value * 1000:+.1f}" for value in detected) or "-"
                rows.append([*(row[field] for field in fields), jumps])
    with comparison.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow((*fields, "detected_jumps_ms"))
        writer.writerows(rows)
    print(f"DDJ-SX comparison of both decks: {comparison}")
