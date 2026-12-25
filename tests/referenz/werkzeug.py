"""Reference recordings: one folder per Rekordbox version, played through the bridge by tests/test_referenz.py.

    midi.csv.gz       what the Hercules and Rekordbox sent in a device test of the user (from a bridge log)
    speicher.json.gz  what the bridge read from this Rekordbox while both decks played (addresses and bytes)
    soll.json.gz      what the bridge has to answer

Nothing here starts or reads Rekordbox: both recordings come out of the logs of the user's own device tests. The bridge
writes the memory recording there while both decks play (rekordjog500/memory_sample.py), once per version.
No names, music paths or user names are in these files (`clean_path`). Commands, from the project folder:

    python -B tests/referenz/werkzeug.py midi 7.3.0 captures/rekordjog-....csv      cut a new recording out of a log
    python -B tests/referenz/werkzeug.py speicher captures/rekordjog-....csv        take the memory recording out of a log
    python -B tests/referenz/werkzeug.py vergleich                                compare all versions
    python -B tests/referenz/werkzeug.py soll 7.3.0                               accept the present answer as the expected one

Rule of the user (24.12.2026): after every change all versions run. "soll" only for a change that was ordered, and only
after `vergleich` showed that nothing else is different.
"""

import base64
import contextlib
import csv
import gzip
import io
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

FOLDER = Path(__file__).resolve().parent
ROOT = FOLDER.parent.parent
sys.path.insert(0, str(ROOT))

VERSIONS = ("7.2.14", "7.3.0")
SX_STAGES = {"pad_rx", "pad_mode_rx", "midi_out_loaded", "midi_out_play", "midi_out_cue", "midi_out_slip",
             "midi_out_vinyl", "guide_rx", "native_state_rx", "controller_feedback"}
OWN_STAGES = {"mixer_pad_rx", "direct_rx", "quantize_rx", "mixer_utility_rx"}
BLINKING = {(status, note) for status in range(0x90, 0x94) for note in (0x0B, 0x0C, 0x47)} | {
    (0xB0, 0x02), (0xB1, 0x02), (0x9C, 0x24), (0x9F, 0x24)}        # B0/B1 02: level meters
BLINKS = 24                 # so many reports of a blinking lamp stay in the recording of the whole bridge
GAP_S = .05                 # longer breaks between two events are cut to this
CHECK_EVERY = 60            # events between two looks at the lamps
SETTLE_S = .3


def read_json(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def write_json(path, data):
    with gzip.GzipFile(path, "wb", mtime=0) as stream:
        stream.write(json.dumps(data, separators=(",", ":")).encode())


# ---- recording ------------------------------------------------------------------------------------------------------
def cut_midi(version, log):
    """Hercules input (H), reports of Rekordbox on the DDJ-SX port (S) and on the own port (R), pad assignment (P)."""
    from rekordjog500.pad_groups import GROUPS

    keys = {group.label: group.key for group in GROUPS}
    rows = []
    with open(log, encoding="utf-8", newline="") as stream:
        for row in csv.reader(stream):
            stage = row[1]
            if stage == "input":
                rows.append((row[0], "H", row[5]))
            elif stage in OWN_STAGES:
                rows.append((row[0], "R", row[6]))
            elif stage in SX_STAGES:
                status, note = (int(part, 16) for part in row[6].split()[:2])
                # the log names some reports twice: as themselves and as "controller_feedback"
                if stage == "controller_feedback" and (status == 0xBB or note in (0x0B, 0x0C, 0x0D, 0x3E, 0x40, 0x63)):
                    continue
                rows.append((row[0], "S", row[6]))
            elif stage == "settings_applied" and row[7].startswith("Pad assignment"):
                slots = [keys[part.split(": ")[1]] for part in row[7].split(": ", 1)[1].split("; ")]
                rows.append((row[0], "P", " ".join(slots)))
    with gzip.GzipFile(FOLDER / version / "midi.csv.gz", "wb", mtime=0) as stream:
        stream.write("\n".join(",".join(row) for row in rows).encode())
    print(version, len(rows), "events")


def cut_memory(log):
    """The `memory_sample` rows of a log as one recording: [time, what changed since the frame before]."""
    data, found = None, None
    with open(log, encoding="utf-8", newline="") as stream:
        for row in csv.reader(stream):
            if row[1] != "memory_sample":
                continue
            part = json.loads(row[7])
            if "version" in part:
                data = {"version": part["version"], "base": part["base"], "frames": [], "grids": {}}
            elif data is not None and "track" in part:
                data["grids"][part["track"]] = part["grid"]
            elif data is not None and "reads" in part:
                data["frames"].append([part["at"], part["reads"]])
            elif "end" in part:
                found = data
    return found


def take_memory(log):
    data = cut_memory(log)
    if data is None:
        print("no complete memory recording in this log: both decks have to play for 20 s")
        return
    write_json(FOLDER / data["version"] / "speicher.json.gz", data)
    print(data["version"], len(data["frames"]), "frames; look at `vergleich`, then write `soll`")


# ---- playing back ---------------------------------------------------------------------------------------------------
def midi_rows(version):
    with gzip.open(FOLDER / version / "midi.csv.gz", "rt", encoding="utf-8") as stream:
        for row in csv.reader(stream):
            yield float(row[0]), row[1], row[2] if row[1] == "P" else tuple(int(part, 16) for part in row[2].split())


def play_jog(version):
    """Wheels, tempo, Vinyl: the text of `--replay`, byte for byte."""
    from rekordjog500 import __main__ as program

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "jog.csv"
        lines = [",".join(program.CAPTURE_HEADER)]
        lines += [f"{at:.6f},{packet[0]:02X},{packet[1]:02X},{packet[2]:02X}" for at, kind, packet in midi_rows(version)
                  if kind == "H"]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            assert not program.main(["--replay", str(path), "--ddj-sx-jog-test", "--sx-protocol", "--hercules-port"])
    return output.getvalue().splitlines()


def play_mixer(version):
    """Knobs and faders with the times of the recording."""
    from rekordjog500.mixer_mapping import MixerCommands

    mixer, sent = MixerCommands(), []
    for at, kind, packet in midi_rows(version):
        if kind != "H" or packet[0] & 0xF0 != 0xB0:
            continue
        while mixer.deadline is not None and mixer.deadline <= at:
            sent += mixer.flush(mixer.deadline)
        for translate in (mixer.translate_effect, mixer.translate):
            if (packets := translate(packet, at)) is not None:
                sent += packets
                break
    return [" ".join(f"{part:02X}" for part in packet) for packet in sent]


def bridge_events(version):
    seen = {}
    for _at, kind, packet in midi_rows(version):
        if kind == "H" and (packet[0] & 0xE0 != 0x80 or packet[0] & 0x0F in (1, 2, 4, 5) and packet[1] in (0x08, 0x0C)):
            continue                                   # knobs, wheels and the touch of the wheels: play_mixer, play_jog
        if kind != "P" and kind != "H" and tuple(packet[:2]) in BLINKING:
            seen[packet[:2]] = seen.get(packet[:2], 0) + 1
            if seen[packet[:2]] > BLINKS:
                continue
        yield _at, kind, packet


@contextlib.contextmanager
def pretended_bridge(slots):
    """The complete bridge in this process, all ports pretended: touches no MIDI device and no Rekordbox."""
    from rekordjog500 import __main__ as program, settings as settings_file
    from rekordjog500.bridge_process import BRIDGE_ARGUMENTS
    from rekordjog500.input_events import InputEvents
    from rekordjog500.settings import Settings
    from rekordjog500.winmm import Port

    name, lamps, sent, devices, failed, started = "RJ Test Hercules", {}, {"main": [], "own": []}, {}, [], threading.Event()

    class Plain:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    class Hercules(Plain):
        error, started_at, more_data, lost, recoverable = None, 0., 0, False, False

        def __init__(self, **options):
            options.pop("observe_input", None)
            self.events = InputEvents(**options)

        def send(self, message):
            self.events.put(time.perf_counter(), 0, message)

        def close(self):
            pass

    class Lamps(Plain):
        def send(self, message):
            lamps[tuple(message[:2])] = message[2]

    class PretendedMidi:
        def ports(self, _direction):
            return [Port(0, name)]

        def input(self, _port, **options):
            devices["H"] = Hercules(**options)
            return devices["H"]

        def output(self, _port):
            return Lamps()

    class PretendedDevice(Plain):
        def __init__(self, port, feedback=None):
            self.sent = sent["main" if "PIONEER" in port else "own"]
            devices["S" if "PIONEER" in port else "R"] = type("Port", (), {
                "send": staticmethod(lambda packet: feedback(bytes(packet)))})

        def send(self, message):
            self.sent.append(tuple(message))

    with tempfile.TemporaryDirectory() as folder:
        settings = Path(folder) / "settings.json"

        def assign(keys):
            settings_file.save(Settings(pad_slots=tuple(keys)), settings)

        assign(slots)
        arguments = [value for value in BRIDGE_ARGUMENTS
                     if value not in ("--pad-metadata-colors", "--browser-ring-beat", "--beatmatch-guide")]
        arguments[arguments.index("--latency-log") + 1] = str(Path(folder) / "latency.csv")

        def run():
            try:
                program.main([*arguments, "--input", name, "--controller-led-output", name, "--settings-file", str(settings)])
            except BaseException as error:
                failed.append(error)

        with contextlib.ExitStack() as stack, mock.patch("rekordjog500.winmm.Midi", PretendedMidi), \
                mock.patch("rekordjog500.virtualmidi.VirtualMidiDevice", PretendedDevice), \
                mock.patch("rekordjog500.environment.rekordbox_running", lambda *args: False), \
                mock.patch("rekordjog500.environment.wait_for_rekordbox_ports", lambda *names: started.set()), \
                mock.patch("rekordjog500.environment.watch_rekordbox_session", lambda stop, _lost: stop.wait()), \
                mock.patch("rekordjog500.page_file.PageFile.start", lambda self: None), \
                mock.patch("rekordjog500.page_file.PageFile.close", lambda self: None), \
                mock.patch("rekordjog500.mapping_check.startup_notice", lambda: []), \
                mock.patch.object(program, "bridge_instance", lambda args: contextlib.nullcontext()):
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            try:
                assert started.wait(10), (failed, output.getvalue())
                time.sleep(.5)
                yield devices, lamps, sent, assign
            finally:
                if "H" in devices:
                    devices["H"].error = "end of the recording"
                worker.join(10)
        assert not failed, failed


def play_bridge(version):
    """Buttons, pads, pages and all reports of Rekordbox through the whole bridge. Per check: what was sent on each
    address, in order, and the lamps that are lit."""
    events = list(bridge_events(version))
    slots = next(packet for _at, kind, packet in events if kind == "P").split()
    checks = []
    with pretended_bridge(slots) as (devices, lamps, sent, assign):
        devices["S"].send((0x90, 0x0D, 0x7F))           # Rekordbox answers: knob positions first (control_sync.py)
        time.sleep(2)

        def check():
            time.sleep(SETTLE_S)
            result = {}
            for port, packets in sent.items():
                taken, packets[:] = packets[:], []
                for status, note, value in taken:
                    result.setdefault(f"{port} {status:02X} {note:02X}", []).append(value)
            checks.append([result, {f"{status:02X} {note:02X}": value for (status, note), value in sorted(lamps.items()) if value}])

        previous, assigned = None, slots
        for number, (at, kind, packet) in enumerate(events, 1):
            if previous is not None and at > previous:
                time.sleep(min(at - previous, GAP_S))
            previous = at
            if kind != "P":
                devices[kind].send(packet)
            elif packet.split() != assigned:
                assigned = packet.split()
                assign(assigned)
                time.sleep(1.2)
            if number % CHECK_EVERY == 0:
                check()
        check()
    return checks


class Grids:
    def __init__(self, grids):
        self.grids = grids

    def get(self, path, _reader):
        return None if path is None else self.grids.get(path.parent.name)


def play_memory(version, data=None):
    """Position, tempo and track as this version keeps them, then browser ring, guide and deck numbers."""
    from rekordjog500.beat_feedback import BeatFeedback, BeatGuide, BeatRing, DeckNumbers
    from rekordjog500.beat_source import BeatSource, MasterFlags
    from rekordjog500.runtime_analysis import BeatGrid
    from rekordjog500.runtime_memory import read_transport
    from rekordjog500.supported_builds import SUPPORTED_BUILDS

    data = data or read_json(FOLDER / version / "speicher.json.gz")
    reads = {}
    build = next(build for build in SUPPORTED_BUILDS if build.version == version + ".0")
    base, read_values, lights = data["base"], [], []
    source = BeatSource(grids=Grids({deck: BeatGrid(*map(tuple, grid)) for deck, grid in data["grids"].items() if grid}))
    source.connected = True
    master, numbers = MasterFlags(), DeckNumbers()
    master.receive((0x90, 0x5C, 0x7F))
    for deck in (0, 1):
        numbers.set_on_air(deck, 4)
        numbers.set_loaded(deck, True)
        numbers.set_play_led(deck, True)
    feedback = BeatFeedback(source, master, None, ring=BeatRing("hercules"), guide=BeatGuide(), numbers=numbers)
    for at, frame in data["frames"]:
        reads.update((address, base64.b64decode(value)) for address, value in frame.items())

        def read(address, size):
            if str(address - base) not in reads:
                raise OSError("this address was not read when the recording was made")
            return reads[str(address - base)].ljust(size, b"\0")

        decks = [read_transport(read, base, layout) for layout in build.deck_layout]
        read_values.append([at, *[[deck.sample, deck.bpm, None if deck.analysis_path is None
                                   else deck.analysis_path.parent.name] for deck in decks]])
        feedback.send = lambda packet, at=at: lights.append([at, *packet])
        source.ingest(decks, 100 + at)
        feedback.tick(100 + at)
    return {"read": read_values, "lights": lights}


PARTS = {"jog": play_jog, "mixer": play_mixer, "bridge": play_bridge, "memory": play_memory}


def play(version, parts=PARTS):
    return {part: json.loads(json.dumps(PARTS[part](version))) for part in parts
            if part != "memory" or (FOLDER / version / "speicher.json.gz").is_file()}


def differences(expected, got, where=""):
    """Every place where two answers differ, as short lines."""
    if type(expected) is not type(got):
        return [f"{where}: {expected} -> {got}"]
    if isinstance(expected, dict):
        return [line for key in sorted({*expected, *got})
                for line in ([] if key in expected and key in got and expected[key] == got[key] else
                             differences(expected.get(key), got.get(key), f"{where} {key}"))]
    if isinstance(expected, list):
        lines = [] if len(expected) == len(got) else [f"{where}: {len(expected)} -> {len(got)} entries"]
        if lines and not any(isinstance(item, (list, dict)) for item in expected + got):
            return [f"{where}: {expected[:12]} -> {got[:12]}"] if len(expected) < 40 else lines
        return lines + [line for index, (one, two) in enumerate(zip(expected, got)) if one != two
                        for line in differences(one, two, f"{where}[{index}]")]
    return [] if expected == got else [f"{where}: {expected} -> {got}"]


def compare(version, parts=PARTS):
    return differences({part: value for part, value in read_json(FOLDER / version / "soll.json.gz").items() if part in parts},
                       play(version, parts))


def main(arguments):
    command, *rest = arguments
    if command == "midi":
        (FOLDER / rest[0]).mkdir(exist_ok=True)
        cut_midi(*rest)
    elif command == "speicher":
        take_memory(rest[0])
    elif command == "soll":
        write_json(FOLDER / rest[0] / "soll.json.gz", play(rest[0]))
    elif command == "vergleich":
        for version in rest or VERSIONS:
            lines = compare(version)
            print(f"Rekordbox {version}: {'same as the reference' if not lines else f'{len(lines)} differences'}")
            print("\n".join(lines[:60]))


if __name__ == "__main__":
    main(sys.argv[1:])
