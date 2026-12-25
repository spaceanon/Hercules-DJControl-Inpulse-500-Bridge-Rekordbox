"""Join transport samples to actual Rekordbox MIDI egress by the Windows QPC clock."""

import csv
import json

from .mixer_mapping import NATIVE_FADERS


NATIVE_NOTES = {0x1A: "master_tempo", 0x5C: "master_indicator"}
MIXER_PROBE_STAGES = {"mixer_probe_value", "mixer_probe_checkpoint", "mixer_probe_restore"}


def _update(row, quantize_note, decks, levels, halves):
    stage, seconds = row["stage"], float(row["seconds"])
    packet = bytes.fromhex(row["output"])
    if len(packet) != 3:
        return
    status, note, value = packet
    channel, kind = status & 15, status & 0xF0
    field, deck = None, None
    if kind in (0x80, 0x90) and channel < 2:
        if stage == "quantize_rx" and note == quantize_note:
            deck, field = channel, "quantize"
        elif stage in ("controller_feedback", "native_state_rx", "xone_sx2_rx") and note in NATIVE_NOTES:
            deck, field = channel, NATIVE_NOTES[note]
        elif stage == "xone_sx2_rx" and note == 0x6A:
            deck, field = channel, "quantize"
    elif stage == "native_state_rx" and status in (0x8B, 0x9B) and note in (0x0C, 0x0D):
        deck, field = note - 0x0C, "playing"
    elif stage in ("mixer_utility_rx", "native_state_rx", "controller_feedback", "xone_sx2_rx"):
        if status == 0xBB and note in (4, 5) and value in (0, 1, 127):
            decks[note - 4]["on_air"] = {"value": bool(value), "seconds": seconds, "source": stage}
    if field and (kind == 0x80 or value in (0, 127)):
        decks[deck][field] = {"value": kind == 0x90 and bool(value), "seconds": seconds, "source": stage}

    address = status, note & ~0x20
    if stage == "native_state_rx" and address in NATIVE_FADERS:
        level = NATIVE_FADERS[address]
    elif stage == "mixer_value_rx" and address == (0xB6, 8):
        level = "master_level"
    else:
        return
    if value > 127:
        return
    if not note & 0x20:
        halves[level] = value, seconds
    else:
        first = halves.pop(level, None)
        if first and 0 <= seconds - first[1] <= .05:
            levels[level] = {"value": (first[0] << 7) | value, "seconds": seconds, "source": stage}


def join(runtime, midi_log, quantize_note):
    with midi_log.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    origin_value = next((row["detail"] for row in rows if row["stage"] == "clock_origin"), None)
    if origin_value is None:
        raise ValueError("The MIDI log has no QPC time reference.")
    origin = float(origin_value)
    end = max(float(row["seconds"]) for row in rows)
    events = iter(sorted((row for row in rows if row["stage"] in (
        "controller_feedback", "quantize_rx", "mixer_utility_rx", "native_state_rx",
        "mixer_value_rx", "xone_sx2_rx")), key=lambda row: float(row["seconds"])))
    probe_events = iter(sorted((row for row in rows if row["stage"] in MIXER_PROBE_STAGES),
                               key=lambda row: float(row["seconds"])))
    decks, levels, halves = [{}, {}], {}, {}
    epoch, previous_at = None, -1.
    tracks = None
    row = next(events, None)
    probe_event = next(probe_events, None)
    checkpoint = None
    overlap = False
    with runtime.open(encoding="utf-8-sig") as stream:
        for line in stream:
            frame = json.loads(line)
            at = frame["qpc"] - origin
            current_epoch = frame["pid"], frame["profile"]
            if epoch not in (None, current_epoch) or at < previous_at:
                raise ValueError("Each runtime file needs exactly one process generation in time order.")
            epoch, previous_at = current_epoch, at
            if not 0 <= at <= end:
                continue
            overlap = True
            current = tuple(deck["track_analysis_id"] for deck in frame["decks"])
            while row is not None and float(row["seconds"]) <= at:
                _update(row, quantize_note, decks, levels, halves)
                row = next(events, None)
            if tracks is not None:
                for index, (old, new) in enumerate(zip(tracks, current)):
                    if old != new:
                        for field in ("on_air", "playing"):
                            decks[index].pop(field, None)
            tracks = current
            for index, (deck, feedback) in enumerate(zip(frame["decks"], decks), 1):
                deck["midi_evidence"] = dict(feedback)
                for field in ("playing", "on_air", "quantize", "master_tempo"):
                    if field in feedback:
                        deck[field] = feedback[field]["value"]
                if f"channel_fader_{index}" in levels:
                    deck["mixer"] = {"channel_fader": levels[f"channel_fader_{index}"]["value"]}
            master = [deck.get("master_indicator") for deck in decks]
            if all(master) and sum(entry["value"] for entry in master) == 1:
                frame["master_deck"] = 1 if master[0]["value"] else 2
            frame["master_level"] = levels.get("master_level", {}).get("value")
            frame["crossfader"] = levels.get("crossfader", {}).get("value")
            frame["mixer_midi_evidence"] = dict(levels)
            if "mixer_qpc" in frame:
                mixer_at = frame["mixer_qpc"] - origin
                while probe_event is not None and float(probe_event["seconds"]) <= mixer_at:
                    checkpoint = probe_event if probe_event["stage"] == "mixer_probe_checkpoint" else None
                    probe_event = next(probe_events, None)
                if checkpoint is not None:
                    index, control, deck, fmt, direction, requested = checkpoint["detail"].split("|")
                    field = f"eq_{control}" if control in ("high", "mid", "low") else control
                    inputs = (frame["mixer_engine"] or {}).get("input_channels", ())
                    value = next((channel.get(field) for channel in inputs if channel["channel"] == int(deck)), None)
                    frame["mixer_probe"] = {
                        "index": int(index), "control": control, "deck": int(deck), "format": fmt,
                        "direction": direction, "requested_14bit": int(requested), "engine_position": value,
                    }
            yield frame
    if not overlap:
        raise ValueError("The runtime log and the MIDI log do not overlap on the QPC time axis.")
