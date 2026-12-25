"""Inspect Rekordbox transport and ANLZ readback without sending MIDI."""

import argparse
import hashlib
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter, sleep

from .errors import describe
from .runtime_analysis import read_exported_colors, read_grid
from .runtime_memory import SAMPLE_RATE, WindowsProcess, read_pair


class AnalysisCache:
    def __init__(self):
        self.files = {}

    def get(self, path, reader):
        if path is None:
            return None
        try:
            stat = path.stat()
            stamp = stat.st_mtime_ns, stat.st_size
            if path not in self.files or self.files[path][0] != stamp:
                self.files[path] = stamp, reader(path)
            return self.files[path][1]
        except (OSError, ValueError):
            return None


def deck_report(transport, cache):
    path = transport.analysis_path
    position = None if transport.sample is None else transport.sample / SAMPLE_RATE
    grid = cache.get(path, read_grid)
    colors = cache.get(path.with_suffix(".EXT") if path else None, read_exported_colors)
    phase = grid.phase(position * 1000) if grid and position is not None else None
    return {
        "track_analysis_id": hashlib.sha256(str(path).casefold().encode()).hexdigest()[:16] if path else None,
        "bpm": transport.bpm,
        "position_s": position,
        "grid_beats": len(grid.times_ms) if grid else None,
        "grid_phase": phase,
        "exported_hot_cue_rgb": colors,
        "playing": None, "on_air": None, "quantize": None, "master_tempo": None,
        "mixer": None,
    }


def snapshot(process, cache, mixer_sources=None):
    decks, start, end = read_pair(process)
    reports = [deck_report(deck, cache) for deck in decks]
    a, b = [deck["grid_phase"] for deck in reports]
    delta = (b - a + .5) % 1 - .5 if a is not None and b is not None and end - start <= .005 else None
    frame = {"pid": process.pid, "profile": process.build.version, "qpc": (start + end) / 2,
             "read_ms": (end - start) * 1000, "decks": reports, "grid_phase_delta": delta,
             "master_deck": None, "master_level": None}
    if mixer_sources is not None:
        from .runtime_mixer import read_mixer

        before = perf_counter()
        try:
            frame["mixer_engine"] = read_mixer(process, *mixer_sources)
        except (OSError, ValueError):
            frame["mixer_engine"] = None
        frame["mixer_qpc"] = (before + perf_counter()) / 2
    return frame


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=1)
    parser.add_argument("--out", type=Path, help="new JSONL file (QPC for matching to the MIDI log)")
    parser.add_argument("--mixer-state", action="store_true", help="also read internal mixer positions")
    parser.add_argument("--replay", type=Path, help="existing runtime file instead of memory access")
    parser.add_argument("--midi-log", type=Path, help="CSV MIDI feedback of the same session")
    parser.add_argument("--quantize-note", choices=("0B", "35", "6A"), default="0B")
    args = parser.parse_args(argv)
    if bool(args.replay) != bool(args.midi_log):
        parser.error("--replay and --midi-log must be given together.")
    if args.replay and args.mixer_state:
        parser.error("--mixer-state applies only to a running Rekordbox instance.")
    if not 0 < args.seconds <= 120:
        parser.error("--seconds must be greater than 0 and at most 120.")
    if sys.platform != "win32" and not args.replay:
        parser.exit(1, "The Rekordbox runtime diagnosis requires Windows.\n")
    try:
        if args.replay:
            from .runtime_feedback import join

            destination = args.out.open("x", encoding="utf-8") if args.out else nullcontext(sys.stdout)
            with destination as stream:
                for state in join(args.replay, args.midi_log, int(args.quantize_note, 16)):
                    print(json.dumps(state), file=stream)
            return
        with WindowsProcess() as process:
            mixer_sources = None
            if args.mixer_state:
                from .runtime_mixer import locate_mixer

                mixer_sources = locate_mixer(process)
            cache = AnalysisCache()
            destination = args.out.open("x", encoding="utf-8") if args.out else nullcontext(sys.stdout)
            with destination as stream:
                start = perf_counter()
                while True:
                    state = snapshot(process, cache, mixer_sources)
                    print(json.dumps(state), file=stream, flush=True)
                    remaining = start + args.seconds - perf_counter()
                    if remaining <= 0:
                        break
                    sleep(min(.05, remaining))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Rekordbox runtime diagnosis: {describe(error)}\n")


if __name__ == "__main__":
    main()
