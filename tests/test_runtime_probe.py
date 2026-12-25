import csv
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rekordjog500.deck_mapping import QUANTIZE_NOTE, quantize_address
from rekordjog500.runtime_analysis import read_exported_colors, read_grid
from rekordjog500.runtime_memory import Transport, read_transport
from rekordjog500 import runtime_mixer
from rekordjog500.supported_builds import SUPPORTED_BUILDS
from rekordjog500.runtime_feedback import join
from rekordjog500.runtime_probe import AnalysisCache, deck_report


def tag(name, header_body, payload):
    return struct.pack(">4sII", name, 12 + len(header_body), 12 + len(header_body) + len(payload)) + header_body + payload


class RuntimeProbeTest(unittest.TestCase):
    def test_reads_typed_mixer_without_rounding_away_a_fine_eq_step(self):
        memory = {}
        base = 0x7FF600000000
        types = SUPPORTED_BUILDS[0].mixer_types

        def object_at(at, size, vtable, links=(), values=()):
            data = bytearray(size)
            for offset, target in ((0, base + vtable), *links):
                struct.pack_into("<Q", data, offset, target)
            for offset, fmt, value in values:
                struct.pack_into(fmt, data, offset, value)
            memory[at] = data

        mixer, graph_vector, output, cross = (0x10000, 0x20000, 0x30000, 0x40000)
        graphs = (0x50000, 0x60000, 0x70000, 0x80000)
        object_at(mixer, 0x2D0, types["mixer"],
                  ((0x2A0, graph_vector), (0x2A8, graph_vector + 32), (0x2C8, output)))
        memory[graph_vector] = struct.pack("<4Q", *graphs)
        memory[output + 0x410] = struct.pack("<Q", cross)
        object_at(cross, 0x44, types["cross"], values=((0x40, "<f", 127.5),))
        for index, graph in enumerate(graphs[:2]):
            iso, eq, trim, fader = (graph + off for off in (0x1000, 0x2000, 0x3000, 0x4000))
            object_at(graph, 0x448, types["graph"], ((0x428, trim), (0x430, iso), (0x440, fader)))
            object_at(iso, 0x50, types["eq_iso"], ((0x30, eq),))
            object_at(eq, 0x3C, types["eq_nxs2"],
                      values=((0x20, "<f", 127.5), (0x2C, "<f", 127.507782 if not index else 127.5)))
            object_at(trim, 0x24, types["trim"],
                      values=((0x1C, "<I", index), (0x20, "<f", 127.5)))
            object_at(fader, 0x34, types["fader"],
                      values=((0x1C, "<I", index), (0x30, "<f", index * 1023)))
        process = SimpleNamespace(base=base, build=SUPPORTED_BUILDS[0], read=lambda at, n: memory[at][:n])
        report = runtime_mixer.read_mixer(process, mixer)
        left, right = report["input_channels"]
        self.assertAlmostEqual(left["eq_mid"], 8192 / 16383, places=8)
        self.assertEqual(right["eq_mid"], .5)
        self.assertEqual(left["gain"], .5)
        self.assertEqual(left["channel_fader"], 0)
        self.assertEqual(right["channel_fader"], 1)
        self.assertEqual(report["crossfader"], .5)
        struct.pack_into("<I", memory[0x64000], 0x1C, 0)
        with self.assertRaises(ValueError):
            runtime_mixer.read_mixer(process, mixer)
        process.build = SUPPORTED_BUILDS[1]             # 7.3.0: not measured, so it is refused, never tried
        with self.assertRaisesRegex(ValueError, "not available"):
            runtime_mixer.read_mixer(process, mixer)

    def test_midi_readback_join_uses_egress_and_clears_track_local_states(self):
        events = [
            (0., "clock_origin", "", "1000.0"),
            (.1, "sdk_end", "90 1A 7F", ""),
            (.2, "controller_feedback", "91 1A 7F", ""),
            (.3, "mixer_utility_rx", "BB 04 01", ""),
            (.4, "controller_feedback", "90 0B 7F", ""),
            (.5, "native_state_rx", "B0 13 40", ""),
            (.51, "native_state_rx", "B0 33 12", ""),
            (.6, "quantize_rx", "90 0B 7F", ""),
            (.7, "native_state_rx", "9B 0C 7F", ""),
            (3., "queue_summary", "", ""),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            midi = path / "events.csv"
            runtime = path / "runtime.jsonl"
            with midi.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("seconds", "stage", "output", "detail"))
                writer.writerows(events)
            frames = [{"qpc": at, "profile": "test", "pid": 42, "decks": [
                {"track_analysis_id": track}, {"track_analysis_id": "deck 2"}]}
                for at, track in ((1001, "first"), (1002, "next"))]
            runtime.write_text("".join(json.dumps(frame) + "\n" for frame in frames), encoding="utf-8")
            first, next_track = join(runtime, midi, 0x0B)
            self.assertTrue(first["decks"][0]["on_air"])
            self.assertTrue(first["decks"][0]["playing"])
            self.assertTrue(first["decks"][0]["quantize"])
            self.assertNotIn("master_tempo", first["decks"][0])
            self.assertTrue(first["decks"][1]["master_tempo"])
            self.assertEqual(first["decks"][0]["mixer"]["channel_fader"], 0x2012)
            self.assertNotIn("on_air", next_track["decks"][0])
            self.assertNotIn("playing", next_track["decks"][0])
            self.assertTrue(next_track["decks"][0]["quantize"])

    def test_mixer_probe_uses_its_own_clock_and_drops_checkpoint_on_next_value(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            midi = path / "events.csv"
            runtime = path / "frames.jsonl"
            midi.write_text(
                "seconds,stage,output,detail\n"
                "0,clock_origin,,1000\n"
                "1,mixer_probe_checkpoint,,1|high|2|native-14|up|8192\n"
                "2,mixer_probe_value,,2|high|2|native-14|up|8193\n"
                "3,mixer_probe_restore,,high|2|native-14|8192\n", encoding="utf-8")
            frames = [
                {"qpc": at, "mixer_qpc": measured_at, "profile": "test", "pid": 42,
                 "decks": [{"track_analysis_id": None}, {"track_analysis_id": None}],
                 "mixer_engine": {"input_channels": [{"channel": 1, "eq_high": .3}, {"channel": 2, "eq_high": .5}]}}
                for at, measured_at in ((1000.99, 1001.001), (1001.99, 1002.001))
            ]
            runtime.write_text("".join(json.dumps(frame) + "\n" for frame in frames), encoding="utf-8")
            at_checkpoint, during_move = join(runtime, midi, 0x0B)
            self.assertEqual(at_checkpoint["mixer_probe"]["engine_position"], .5)
            self.assertEqual(at_checkpoint["mixer_probe"]["requested_14bit"], 8192)
            self.assertNotIn("mixer_probe", during_move)

    def test_reads_sample_and_bpm_without_claiming_unobserved_state(self):
        reads = {(0x10000, 8): struct.pack("<Q", 0x20000),
                 (0x10008, 8): struct.pack("<Q", 0x30000),
                 (0x30000, 500): b"C:/Analysis/ANLZ0000.DAT".ljust(500, b"\0")}
        memory = bytearray(0x74)
        struct.pack_into("<q", memory, 0, 66150)
        struct.pack_into("<f", memory, 0x70, 127.75)
        reads[0x20130, 0x74] = memory
        read = lambda address, length: reads[address, length]
        frame = read_transport(read, 0x10000, ((0,), (8,)))
        self.assertEqual(frame.bpm, 127.75)
        summary = deck_report(frame, AnalysisCache())
        self.assertEqual(summary["position_s"], 1.5)
        self.assertIsNotNone(summary["track_analysis_id"])
        self.assertIsNone(summary["playing"])
        self.assertIsNone(summary["quantize"])
        self.assertIsNone(summary["on_air"])
        reads[0x10000, 8] = bytes(8)
        self.assertIsNone(read_transport(read, 0x10000, ((0,), (8,))).bpm)

    def test_loaded_track_change_during_read_discards_sample(self):
        path_names = iter((b"C:/First/ANLZ0000.DAT", b"C:/Next/ANLZ0000.DAT"))

        def read(address, nbytes):
            if nbytes == 500:
                return next(path_names).ljust(nbytes, b"\0")
            return struct.pack("<Q", 0x20000) if nbytes == 8 else bytes(nbytes)

        self.assertEqual(read_transport(read, 0x10000, ((0,), (8,))), Transport())

    def test_reads_real_grid_offsets_and_explicit_exported_rgb(self):
        ticks = b"".join(struct.pack(">HHI", i + 1, 12000, ms) for i, ms in enumerate((250, 750, 1250)))
        grid_tag = tag(b"PQTZ", struct.pack(">III", 0, 0x80000, 3), ticks)
        cue = bytearray(48)
        struct.pack_into(">4sIII", cue, 0, b"PCP2", 12, 48, 3)
        cue[45:] = b"\xde\x44\xcf"
        color_tag = tag(b"PCO2", struct.pack(">IHH", 1, 1, 0), cue)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ANLZ0000.DAT"
            path.write_bytes(tag(b"PMAI", bytes(16), grid_tag + color_tag))
            grid = read_grid(path)
            self.assertEqual(grid.phase(875), .25)
            self.assertIsNone(grid.phase(1))
            self.assertEqual(read_exported_colors(path), {3: "#de44cf"})
            cue[44:48] = bytes((1, 0, 0, 0))
            color_tag = tag(b"PCO2", struct.pack(">IHH", 1, 1, 0), cue)
            path.write_bytes(tag(b"PMAI", bytes(16), grid_tag + color_tag))
            self.assertEqual(read_exported_colors(path), {3: "#305aff"})
            cue[44] = 0
            color_tag = tag(b"PCO2", struct.pack(">IHH", 1, 1, 0), cue)
            path.write_bytes(tag(b"PMAI", bytes(16), grid_tag + color_tag))
            self.assertEqual(read_exported_colors(path), {})
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaises(ValueError):
                read_grid(path)

    def test_quantize_has_its_own_note_beside_the_native_play_note(self):
        self.assertTrue(quantize_address(0x90, QUANTIZE_NOTE))
        self.assertFalse(quantize_address(0x90, 0x0B))  # Native PLAY stays on the SX port.
