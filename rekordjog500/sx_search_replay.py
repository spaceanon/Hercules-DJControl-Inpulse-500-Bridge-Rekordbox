"""Re-evaluate saved SX search captures using the right-channel position chirp."""

import argparse
import csv
import io
import json
import math
import statistics
import wave
from pathlib import Path

from .errors import describe
from .position_probe import HZ_PER_SECOND, MAX_DURATION, START_HZ, aligned_offset
from .probe_integrity import audit
from .sx_search_conditions import recordings

SAMPLE_STEP = .005
SHORT_WINDOW = .024
LONG_WINDOW = .120
MIN_JUMP = .120


class Chirp:
    def __init__(self, path, clock_path):
        import numpy as np

        with wave.open(str(path), "rb") as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if wav.getnchannels() != 2 or wav.getsampwidth() != 2 or rate < 24_000:
                raise ValueError(f"{path}: Stereo WAV with 16 bit PCM and at least 24 kHz required.")
            samples = np.frombuffer(wav.readframes(frames), dtype="<i2")
        clock = json.loads(clock_path.read_text(encoding="utf-8"))
        if (rate, frames, len(samples)) != (clock["sample_rate"], clock["frames"], 2 * frames):
            raise ValueError(f"{path}: WAV format or frame count does not fit the audio clock.")
        times = np.arange(frames) / rate
        # Removing the expected sweep leaves a tone at 100 Hz per second of track offset.
        phase = START_HZ * times + HZ_PER_SECOND / 2 * times**2
        oscillator = np.exp(-2j * np.pi * phase)
        left, right = samples[::2].astype(float), samples[1::2].astype(float)
        self.signal = right * oscillator
        # A second view can cancel interference shared by both channels. The
        # added 800 Hz from the left channel is below the chirp search band.
        self.difference = (right - left) * oscillator
        self.rate = rate
        self.duration = frames / rate
        self.windows = {}
        for width in (SHORT_WINDOW, LONG_WINDOW):
            window = np.hanning(round(width * rate))
            fft_length = 1 << (4 * len(window) - 1).bit_length()
            bin_hz = rate / fft_length
            exclusion = math.ceil(2 / (width * bin_hz))
            self.windows[width] = window, fft_length, bin_hz, exclusion

    def offset_at(self, at, width, *, difference=False):
        import numpy as np

        window, fft_length, bin_hz, exclusion = self.windows[width]
        start = round(at * self.rate) - len(window) // 2
        end = start + len(window)
        if start < 0 or end > len(self.signal):
            return None
        signal = self.difference if difference else self.signal
        spectrum = np.abs(np.fft.fftshift(np.fft.fft(signal[start:end] * window, n=fft_length)))
        zero = fft_length // 2
        low = zero + math.ceil(-at * HZ_PER_SECOND / bin_hz)
        high = zero + math.floor((MAX_DURATION - at) * HZ_PER_SECOND / bin_hz) + 1
        low, high = max(1, low), min(fft_length - 1, high)
        if low >= high:
            return None
        peak = int(np.argmax(spectrum[low:high])) + low
        background = max(spectrum[low:max(low, peak - exclusion)].max(initial=0),
                         spectrum[min(high, peak + exclusion + 1):high].max(initial=0))
        prominence = 2 if width == LONG_WINDOW else 1.25
        if spectrum[peak] < max(40 * window.sum() / 2, prominence * background):
            return None
        left, middle, right = np.log(np.maximum(spectrum[peak - 1:peak + 2], 1e-10))
        curvature = left + right - 2 * middle
        adjustment = .5 * (left - right) / curvature if curvature < 0 else 0
        if abs(adjustment) > .5:
            return None
        return (peak - zero + adjustment) * bin_hz / HZ_PER_SECOND


def plateau(chirp, start, end):
    centers = (start + LONG_WINDOW / 2 + i * .025 for i in range(6))
    offsets = [offset for at in centers if at + LONG_WINDOW / 2 <= end
               if (offset := chirp.offset_at(at, LONG_WINDOW)) is not None]
    if len(offsets) < 3 or max(offsets) - min(offsets) > .012:
        return None
    return statistics.median(offsets)


def steps(chirp, start, end):
    # A plateau must survive three consecutive 5 ms estimates. Short-lived peaks
    # when a window overlaps an edit do not establish another track position.
    groups = []
    current = []
    for i in range(math.floor((end - start) / SAMPLE_STEP) + 1):
        time = start + i * SAMPLE_STEP
        offset = chirp.offset_at(time, SHORT_WINDOW)
        if offset is None:
            offset = chirp.offset_at(time, SHORT_WINDOW, difference=True)
        if offset is None or (current and abs(offset - current[0][1]) > .060):
            if len(current) >= 3:
                groups.append(current)
            current = []
        if offset is not None:
            current.append((time, offset))
    if len(current) >= 3:
        groups.append(current)

    jumps = []
    for before, after in zip(groups, groups[1:]):
        previous = statistics.median(offset for _, offset in before)
        following = statistics.median(offset for _, offset in after)
        gap = after[0][0] - before[-1][0]
        if abs(following - previous) >= MIN_JUMP and gap <= .040:
            jumps.append(((before[-1][0] + after[0][0]) / 2, following - previous))
    return jumps


def milliseconds(seconds):
    return "" if seconds is None else f"{1000 * seconds:.1f}"


def report(midi, out, conditions):
    with midi.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    integrity = audit(rows)
    if not integrity:
        raise ValueError(f"{midi}: No marked test gestures found.")
    starts = {row["detail"]: float(row["seconds"]) for row in rows if row["stage"] == "app_probe_start"}
    stops = {row["detail"]: float(row["seconds"]) for row in rows if row["stage"] == "app_probe_stop"}
    sends = sorted(float(row["seconds"]) for row in rows
                   if row["stage"] in ("sdk_end", "winmm_end") and row["id"] and row["output"])
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("label", "grid_bpm", "quantize", "midi_integrity", "wire_packets", "quality",
                     "baseline_offset_ms", "settled_offset_ms", "track_shift_ms", "steps_ms",
                     "steps_since_start_ms", "first_step_since_first_send_ms",
                     "last_step_since_last_send_ms"))
    for tag, bpm, quantize, wav in recordings(midi.with_suffix(".wav")):
        bpm, quantize = conditions.get(tag, (bpm, "AN" if quantize else "AUS"))
        clock = wav.with_suffix(".clock.json")
        offset = aligned_offset(midi, clock, None)
        chirp = Chirp(wav, clock)
        gestures = sorted((start, label) for label, start in starts.items() if label.startswith(f"{tag}-"))
        previous = -math.inf
        for i, (start, label) in enumerate(gestures):
            next_start = gestures[i + 1][0] + offset if i + 1 < len(gestures) else chirp.duration
            wire_status, _, _, _, count, _, _ = integrity[label]
            row = (label, bpm, quantize, wire_status, count)
            stop = stops.get(label)
            if wire_status != "complete" or stop is None:
                writer.writerow((*row, "midi-unresolved", *[""] * 7))
                continue
            sent = [at + offset for at in sends if start - .000001 <= at <= stop + .015]
            start += offset
            stop += offset
            before = plateau(chirp, max(start - .27, previous + .10, 0), start - .025)
            after = plateau(chirp, stop + .15, min(stop + .49, next_start - .05))
            previous = stop
            if before is None or after is None:
                writer.writerow((*row, "plateau-unresolved", milliseconds(before), milliseconds(after),
                                 *[""] * 5))
                continue
            shift = after - before
            jumps = steps(chirp, start - .08, min(stop + .22, next_start - .05))
            step_sum = sum(value for _, value in jumps)
            quality = "measured" if abs(step_sum - shift) <= .080 else "steps-unresolved"
            first = jumps[0][0] - sent[0] if sent and jumps else None
            last = jumps[-1][0] - sent[-1] if sent and jumps else None
            writer.writerow((*row, quality, *(milliseconds(value) for value in (before, after, shift)),
                             " ".join(f"{1000 * value:+.1f}" for _, value in jumps),
                             " ".join(milliseconds(at - start) for at, _ in jumps),
                             milliseconds(first), milliseconds(last)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("midi", type=Path, help="common MIDI log of the three WAV recordings")
    parser.add_argument("output", type=Path, help="new result CSV")
    parser.add_argument("--condition", action="append", nargs=3, default=[],
                        metavar=("FILE_CODE", "BPM", "QUANTIZE"),
                        help="actual condition, e.g. 120qoff 120 AN")
    args = parser.parse_args(argv)
    labels = {tag for tag, *_ in recordings(args.midi)}
    conditions = {}
    for tag, bpm, quantize in args.condition:
        if tag not in labels or not bpm.isdecimal() or int(bpm) <= 0 or quantize not in ("AN", "AUS"):
            parser.error("--condition expects a known file code, positive whole BPM and AN or AUS (ON/OFF, the values stay German).")
        conditions[tag] = (int(bpm), quantize)
    try:
        result = io.StringIO()
        report(args.midi, result, conditions)
        with args.output.open("x", encoding="utf-8", newline="") as out:
            out.write(result.getvalue())
    except ModuleNotFoundError as error:
        if error.name != "numpy":
            raise
        parser.exit(1, "The offline evaluation needs NumPy.\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Offline evaluation: {describe(error)}\n")


if __name__ == "__main__":
    main()
