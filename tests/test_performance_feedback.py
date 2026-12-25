import csv
import ctypes as C
import os
import subprocess
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory
from uuid import uuid4

from rekordjog500.pad_mapping import (BANKS, RGB_ONLY_BANKS, BEAT_JUMP_COLORS, DIM_OF, PadFeedback, dim_color,
                                      nearest_color)
from rekordjog500.pad_metadata import (KEY_SOURCE, SQLCIPHER, HOT_CUE_PROFILES, SnapshotLibrary, TrackMatch, cue_colors,
                                      cue_indexed_color, fx_colors, indexed_color, library_key, sampler_colors, sampler_slots)
from rekordjog500.performance_feedback import (MixerPadFeedback, PAD_OUTPUTS, REKORDBOX_HOT_CUE_COLORS)
from rekordjog500.sx2_led_probe import HOT_CUE_NOTES

CUE_NOTE = {(deck, pad): note for note, (deck, pad) in HOT_CUE_NOTES.items()}


class PerformanceFeedbackTest(unittest.TestCase):
    def test_every_physical_pad_bank_and_layer_has_independent_rgb_and_dim_state(self):
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads, {0x41: 0x40})  # Explicitly calibrated dark red.
        self.assertEqual(len(PAD_OUTPUTS), 256)
        self.assertEqual(len(set(PAD_OUTPUTS.values())), 256)
        for deck in (0, 1):
            mixer.primary_load(deck, True, now=1)
            mixer.receive((0x9B, deck, 127), now=1.01)
        for (status, note), (channel, address) in PAD_OUTPUTS.items():
            deck, bank, offset = channel - 0x96, address // 16, address % 16
            native = (0x97 + deck, BANKS[bank].note_base + offset)
            if bank == 2 and offset < 8:
                continue  # Slicer pads learn a color and dim their neighbors: own test below
            # Slicer and Slicer Loop colors come from the RGB port only, no stand-in color.
            # Hot Cue: a binary "occupied" never shows red, the real color follows.
            if bank == 7:
                # Beat Jump: weak at rest, the fixed pad color while pressed, Rekordbox's index is ignored.
                bright = BEAT_JUMP_COLORS[offset & 7]
                self.assertEqual(pads.receive((*native, 127)), (channel, address, bright))
                self.assertEqual(mixer.receive((status, note, 42)), ())
                self.assertEqual(mixer.receive((status - 0x10, note, 127)), ())
                self.assertEqual(mixer.receive((status, note, 0)), ())
                self.assertEqual(pads.receive((*native, 0)), (channel, address, dim_color(bright)))
                continue
            stand_in = None if bank in RGB_ONLY_BANKS or bank == 0 else (channel, address, BANKS[bank].color)
            self.assertEqual(pads.receive((*native, 127)), stand_in)
            self.assertEqual(mixer.receive((status, note, 1)), ((channel, address, 3),)
                             if BANKS[bank].color != 3 else ())
            self.assertEqual(mixer.receive((status, note, 42)), ((channel, address, 0x60),))
            self.assertEqual(mixer.receive((status, note, 0x41)), ((channel, address, 0x40),))
            self.assertEqual(mixer.receive((status, note, 0x41)), ())
            self.assertEqual(mixer.receive((status, note, 0x7E)), ())
            if bank == 0:
                self.assertEqual(pads.receive((*native, 0)), (channel, address, 0))
                self.assertEqual(mixer.receive((status, note, 42)), ())  # Delayed old cue color.
                self.assertEqual(mixer.receive((status - 0x10, note, 127)), ())
            else:
                self.assertIsNone(pads.receive((*native, 0)))  # Binary cannot replace explicit dim RGB.
                released = dim_color(BEAT_JUMP_COLORS[offset & 7]) if bank == 7 else 0  # loaded deck: weak Beat Jump
                self.assertEqual(mixer.receive((status - 0x10, note, 127)),
                                 () if released == 0x40 else ((channel, address, released),))
            self.assertEqual(mixer.receive((status, note, 0)), ())
            self.assertEqual(mixer.receive((status, note, 127)), ())
            self.assertEqual(pads.receive((*native, 127)), stand_in)

    def test_load_pair_and_color_conflict_keep_decks_and_sampler_independent(self):
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads)
        # Real order: 00 on both ports, data of the NEW track, then 7F.
        mixer.receive((0x9B, 0, 0), now=1)
        mixer.primary_load(0, False, now=1.005)
        mixer.receive((0x9B, 1, 0), now=1)
        # The track banks stay hidden until 7F; what Rekordbox reports is remembered.
        self.assertEqual(mixer.receive((0x9E, 0x24, 1)), ())
        self.assertEqual(mixer.receive((0x9D, 0x24, 42)), ())
        mixer.receive((0x9E, 0x26, 42))
        mixer.receive((0x97, 0x30, 0x40))  # Sampler white: no track bank, shown at once.
        mixer.primary_load(0, True, now=1.7)  # Late primary 7F ends nothing.
        self.assertEqual(pads.last.get((0x96, 0), 0), 0)
        self.assertEqual(pads.last[0x96, 0x30], 0x7F)
        pads.receive((0x97, 0, 127))
        shown = mixer.receive((0x9B, 0, 127), now=2.0)
        self.assertEqual(shown[:2], [(0x96, 0, 3), (0x96, 8, 0x60)])
        self.assertEqual(shown[2:], [(0x96, 0x70 + n, dim_color(BEAT_JUMP_COLORS[n & 7])) for n in range(16)])
        self.assertEqual(pads.last[0x96, 0], 3)
        self.assertEqual(mixer.receive((0x9E, 0x24, 0)), ((0x96, 0, 0),))
        self.assertEqual(mixer.receive((0x9E, 0x24, 1)), ((0x96, 0, 3),))
        mixer.receive((0x9B, 1, 127), now=3.0)
        self.assertEqual(pads.last[0x97, 0], 0x60)
        # Deck 1 is untouched by deck 0's load; the second port's 00 hides nothing twice.
        cleared = mixer.receive((0x9B, 0, 0), now=5)
        self.assertIn((0x96, 0, 0), cleared)
        self.assertIn((0x96, 0x70, 0), cleared)
        self.assertEqual(mixer.primary_load(0, False, now=5.005), ())
        self.assertEqual(mixer.receive((0x9E, 0x24, 1)), ())  # Unchanged pad: hidden, not forgotten.
        self.assertEqual(len(mixer.receive((0x9B, 0, 127), now=6.2)), 18)
        self.assertEqual(pads.last[0x96, 0], 3)
        # Same track reloaded: Rekordbox repeats only changes; the other pads stay.
        mixer.receive((0x9B, 0, 0), now=9)
        self.assertEqual(pads.last[0x96, 0], 0)
        mixer.receive((0x9E, 0x25, 1))
        mixer.receive((0x9B, 0, 127), now=9.5)
        self.assertEqual((pads.last[0x96, 4], pads.last[0x96, 0]), (3, 3))
        # Track without cues: Rekordbox switches every lit pad off, nothing stays.
        mixer.receive((0x9B, 0, 0), now=12)
        for pad in (0, 4):
            for status in (0x9E, 0x9D):
                mixer.receive((status, CUE_NOTE[0, pad], 0))
            pads.receive((0x97, pad, 0))
            pads.receive((0x97, pad + 8, 0))
        mixer.receive((0x9B, 0, 127), now=12.1)
        self.assertEqual([pads.last.get((0x96, n), 0) for n in range(16)], [0] * 16)
        self.assertEqual(pads.last[0x97, 0], 0x60)

    def test_weak_stage_fx_sampler_and_beat_jump(self):
        old = {0x60: 0x40, 0x1C: 0x10, 0x03: 0x02, 0x1F: 0x12, 0x74: 0x4C,
               0x63: 0x42, 0x7C: 0x50, 0x7F: 0x52, 0x5C: 0x30}
        self.assertEqual({code: DIM_OF[code] for code in old}, old)     # the other banks keep their steps
        for bank in (1, 3, 5, 6):
            pads = PadFeedback()
            pads.deck_loaded[0] = True
            a = 0x96, bank * 16 + 1
            self.assertEqual(pads.set_metadata_colors(0, bank, {1: 0x1F}), [(*a, 0x12)])  # stored -> weak
            self.assertEqual(pads.receive((0x97, BANKS[bank].note_base + 1, 127)), (*a, 0x1F))  # active
            self.assertEqual(pads.receive((0x97, BANKS[bank].note_base + 1, 0)), (*a, 0x12))
            self.assertEqual(pads.set_metadata_colors(0, bank, {}), [(*a, 0)])  # empty slot off
            self.assertEqual(pads.set_metadata_colors(1, bank, {}), [])
        pads = PadFeedback()
        pads.set_metadata_colors(0, 1, {2: 0x42})  # already weak code stays weak, active is bright
        self.assertEqual(pads.pad_color((0x96, 0x12)), 0x42)
        pads.receive((0x97, 0x12, 127))
        self.assertEqual(pads.pad_color((0x96, 0x12)), 0x63)
        pads.receive((0x97, 0x12, 0))
        self.assertEqual(pads.pad_color((0x96, 0x12)), 0x42)
        # Deck separation, SHIFT layer and unchanged output.
        self.assertEqual(pads.pad_color((0x97, 0x12)), 0)
        self.assertEqual(pads.set_metadata_colors(0, 1, {2: 0x42}), [])
        # Beat Jump: weak on loaded deck, bright while pressed, off when unloaded.
        pads2 = PadFeedback()
        mixer2 = MixerPadFeedback(pads2)
        mixer2.receive((0x9B, 0, 127), now=1)
        self.assertEqual(pads2.last[0x96, 0x70], 0x4C)   # pads 1, 2: orange, weak
        self.assertEqual(pads2.last[0x96, 0x72], 0x40)   # pads 3-6: red, weak
        self.assertEqual(pads2.last[0x96, 0x76], 0x4C)   # pads 7, 8: orange
        self.assertEqual(pads2.last[0x96, 0x78], 0x4C)  # SHIFT layer
        self.assertNotIn((0x97, 0x70), pads2.last)  # other deck untouched
        self.assertEqual(mixer2.receive((0x97, 0x40, 0x2A)), ((0x96, 0x70, 0x74),))   # pressed: bright orange
        self.assertEqual(mixer2.receive((0x97, 0x40, 0)), ((0x96, 0x70, 0x4C),))
        self.assertEqual(mixer2.receive((0x97, 0x40, 0)), ())
        off = mixer2.invalidate(0)
        self.assertEqual({(a, n) for a, n, v in off if v == 0 and 0x70 <= n}, {(0x96, n) for n in range(0x70, 0x80)})
        self.assertEqual(pads2.pad_color((0x96, 0x72)), 0)

    def test_persisted_metadata_only_colors_occupied_pads_and_yields_to_live_rgb(self):
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads)
        mixer.receive((0x9B, 0, 127), now=1)
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x5C, 8: 0x5C}), [])
        self.assertEqual(pads.receive((0x97, 0, 127)), (0x96, 0, 0x5C))
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x74}), [(0x96, 0, 0x74)])
        self.assertEqual(mixer.receive((0x9E, 0x24, 1)), ((0x96, 0, 3),))
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x1C}), [])
        self.assertEqual(mixer.receive((0x9E, 0x24, 127)), ((0x96, 0, 0x1C),))
        self.assertEqual(pads.receive((0x97, 0, 0)), (0x96, 0, 0))
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x1C}), [])  # Old DB snapshot.
        self.assertIsNone(pads.receive((0x97, 0, 127)))  # Color unknown: never a red guess.
        self.assertEqual(pads.poll(pads.clock() + 1), [(0x96, 0, 0x7F)])  # Nothing came: neutral.
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x1C}), [])
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x74}), [(0x96, 0, 0x74)])
        self.assertEqual(pads.receive((0x97, 0, 0)), (0x96, 0, 0))
        self.assertEqual(pads.set_metadata_colors(0, 0, {0: 0x74}), [])
        mixer.primary_load(0, True, now=2)
        self.assertNotIn((0x96, 0), pads.metadata_colors)
        measured = PadFeedback({8: 0x74})
        measured.set_metadata_colors(0, 1, {0: 0x1C})
        self.assertEqual(measured.receive((0x97, 0x10, 8)), (0x96, 0x10, 0x74))
        self.assertEqual(measured.receive((0x97, 0x10, 127)), (0x96, 0x10, 0x1C))

    def test_track_identity_requires_new_generation_and_stable_path(self):
        match = TrackMatch()
        self.assertFalse(match.ready(0, "A"))
        self.assertTrue(match.ready(0, "A"))
        self.assertFalse(match.ready(0, "B"))
        self.assertFalse(match.ready(0, "B"))
        self.assertFalse(match.ready(1, "A"))  # Old path after new load.
        self.assertFalse(match.ready(1, "A"))
        self.assertFalse(match.ready(1, "B"))
        self.assertTrue(match.ready(1, "B"))
        self.assertFalse(match.ready(2, None))
        self.assertFalse(match.ready(2, "B"))
        self.assertTrue(match.ready(2, "B"))  # Same track after observed unload.

    def test_saved_cue_rows_and_fx_color_table(self):
        rows = [("1", "26", "100", "-1"), ("2", None, "100", "500"),
                ("3", None, "500", "-1"), ("0", "42", "1", "-1")]
        self.assertEqual(cue_colors(rows), {0: 0x5C, 8: 0x5C})
        self.assertEqual(cue_colors(rows, "cdj"), {0: 0x5C, 8: 0x5C, 1: 0x74, 9: 0x74, 2: 0x1C, 10: 0x1C})
        for profile, indexes in HOT_CUE_PROFILES.items():
            self.assertEqual(cue_colors(rows, profile)[1], 0x74)  # Hot Loop default.
            self.assertEqual(cue_colors(rows, profile)[2], cue_indexed_color(indexes[2]))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "PadFxSettings.xml"
            path.write_text('<PROPERTIES><PADFXINFO_500 deckNo="1" modeIndex="0" padIndex="0" colorTableIndex="42"/>'
                            '<PADFXINFO_500 deckNo="2" modeIndex="1" padIndex="7" colorTableIndex="1"/>'
                            '<PADFXINFO_500 deckNo="1" modeIndex="0" padIndex="8" colorTableIndex="26"/>'
                            '</PROPERTIES>', encoding="utf-8")
            self.assertEqual(fx_colors(path), {(0, 1): {0: 0x60, 8: 0x5C}, (0, 5): {}, (1, 1): {}, (1, 5): {7: 3}})
        for rgb, value in ((0x880000, 0x40), (0x008800, 0x10), (0x888888, 0x52), (0xFFFFFF, 0x7F)):
            self.assertEqual(nearest_color(rgb), value)
        self.assertEqual(nearest_color(0x5073FF), 3)  # A blue cue must not turn gray.
        self.assertEqual(indexed_color(14), cue_indexed_color(14))     # one table for all modes

    def test_sampler_mode_and_manual_color_override_from_saved_slots(self):
        from types import SimpleNamespace

        with TemporaryDirectory() as directory:
            path = Path(directory) / "SamplerSettings1.xml"
            path.write_text('<PROPERTIES><VALUE name="visibleBankL" val="1"/><VALUE name="SamplerSet"><SamplerSet>'
                            '<Track idx="16" id="abc"/><Track idx="24" id="def"/><Track idx="31" id="-1"/>'
                            '<Track idx="0" id="other"/></SamplerSet></VALUE></PROPERTIES>', encoding="utf-8")
            slots, mode = sampler_slots(path, {"SamplerSlotIs16": "1", "SamplerColorType": "0"})
            self.assertEqual(slots, {0: "abc", 8: "def"})
            self.assertEqual(mode, 0)
            self.assertEqual(sampler_slots(path, {"SamplerSlotIs16": "0", "SamplerColorType": "0"}), ({}, None))
        info = SimpleNamespace(sampler_info=lambda _: {"abc": str((42 << 8) | 0x71),
                                                        "def": str((1 << 16) | (26 << 8) | 0x71)})
        self.assertEqual(sampler_colors(info, slots, 0), {0: {0: 0x60, 8: 0x60}, 1: {0: 3, 8: 3}})
        self.assertEqual(sampler_colors(info, slots, 1), {0: {0: indexed_color(56), 8: indexed_color(56)},
                                                          1: {0: 3, 8: 3}})

    @unittest.skipUnless(sys.platform == "win32" and SQLCIPHER.is_file() and KEY_SOURCE.is_file(),
                         "local SQLCipher build and key source required")
    def test_readonly_snapshot_observes_committed_wal_changes_without_touching_source(self):
        dll = C.CDLL(str(SQLCIPHER))
        ptr = C.c_void_p
        dll.sqlite3_open_v2.argtypes = (C.c_char_p, C.POINTER(ptr), C.c_int, C.c_char_p)
        dll.sqlite3_key.argtypes = (ptr, C.c_char_p, C.c_int)
        dll.sqlite3_exec.argtypes = (ptr, C.c_char_p, ptr, ptr, ptr)
        dll.sqlite3_close.argtypes = (ptr,)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "master.db"
            writer = ptr()
            self.assertEqual(dll.sqlite3_open_v2(str(path).encode(), C.byref(writer), 6, None), 0)
            try:
                key = library_key()
                self.assertEqual(dll.sqlite3_key(writer, key, len(key)), 0)

                def execute(sql):
                    self.assertEqual(dll.sqlite3_exec(writer, sql.encode(), None, None, None), 0)

                execute("PRAGMA journal_mode=WAL; CREATE TABLE djmdContent(ID TEXT, AnalysisDataPath TEXT, rb_local_deleted INTEGER);"
                        "CREATE TABLE djmdCue(ContentID TEXT, Kind INTEGER, ColorTableIndex INTEGER, InMsec INTEGER, OutMsec INTEGER, rb_local_deleted INTEGER, ID TEXT, updated_at TEXT);"
                        "INSERT INTO djmdContent VALUES('1','/PIONEER/USBANLZ/ANLZ0000.DAT',0);"
                        "INSERT INTO djmdCue VALUES('1',1,26,0,-1,0,'cue1','first');")
                track = path.parent / "share/PIONEER/USBANLZ/ANLZ0000.DAT"
                wal = path.with_name(path.name + "-wal")
                original = path.read_bytes(), wal.read_bytes()
                with SnapshotLibrary(path) as library:
                    self.assertEqual(cue_colors(library.cue_rows(track)), {0: 0x5C, 8: 0x5C})
                    self.assertEqual((path.read_bytes(), wal.read_bytes()), original)
                    execute("UPDATE djmdCue SET ColorTableIndex=42")
                    changed = path.read_bytes(), wal.read_bytes()
                    library.refresh()
                    self.assertEqual(cue_colors(library.cue_rows(track)), {0: 0x60, 8: 0x60})
                    self.assertEqual((path.read_bytes(), wal.read_bytes()), changed)
                    execute("DELETE FROM djmdCue")
                    library.refresh()
                    self.assertEqual(cue_colors(library.cue_rows(track)), {})
            finally:
                dll.sqlite3_close(writer)

    @unittest.skipUnless(sys.platform == "win32" and os.getenv("REKORDJOG_TEST_VIRTUAL_MIDI") == "1",
                         "requires Windows and virtual MIDI driver")
    def test_virtual_ports_deliver_all_bank_colors_without_feedback_echo(self):
        # A fresh WinMM client avoids the device-enumeration cache affecting
        # the later existing driver test in the unittest process.
        check = ("import runpy,sys; runpy.run_path(sys.argv[1])"
                 "['PerformanceFeedbackTest']().check_virtual_pad_midi()")
        result = subprocess.run([sys.executable, "-B", "-c", check, __file__],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def check_virtual_pad_midi(self):
        from rekordjog500.controller_mapping import led_sender
        from rekordjog500.environment import wait_for_rekordbox_ports
        from rekordjog500.virtualmidi import VirtualMidiDevice
        from rekordjog500.winmm import Midi, choose

        hardware_packets, errors = Queue(), []
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads)

        def receive(packet):
            for led in mixer.receive(packet):
                enqueue(led)

        with ExitStack() as stack:
            hardware = stack.enter_context(VirtualMidiDevice(f"RJ17 H {uuid4().hex[:8]}", hardware_packets.put))
            app = stack.enter_context(VirtualMidiDevice(f"RJ17 A {uuid4().hex[:8]}", receive))
            wait_for_rekordbox_ports(hardware.name, app.name)
            midi = Midi()
            output = stack.enter_context(midi.output(choose(midi.ports("Out"), hardware.name, "LED")))
            enqueue = stack.enter_context(led_sender(output.send, errors.append))
            app_out = stack.enter_context(midi.output(choose(midi.ports("Out"), app.name, "App OUT")))
            app_in = stack.enter_context(midi.input(choose(midi.ports("In"), app.name, "App IN")))
            for deck in (0, 1):
                app_out.send((0x9B, deck, 127))
            for _ in range(32):  # weak Beat Jump stage of both loaded decks
                hardware_packets.get(timeout=1)
            for deck in (0, 1):  # Slicer learns its color (01) and shows the other pads weakly
                app_out.send((0x97 + deck, 0x20, 1))
                packets = [hardware_packets.get(timeout=1) for _ in range(8)]
                self.assertEqual(sorted(packets), sorted([bytes((0x96 + deck, 0x20, 3)),
                                 *(bytes((0x96 + deck, 0x20 + n, 2)) for n in range(1, 8))]))
                app_out.send((0x97 + deck, 0x20, 0))
                self.assertEqual(hardware_packets.get(timeout=1), bytes((0x96 + deck, 0x20, 2)))
            for address, target in PAD_OUTPUTS.items():
                slicer = target[1] >> 4 == 2 and target[1] & 15 < 8
                jump = target[1] >> 4 == 7
                app_out.send((*address, 1))
                first = BEAT_JUMP_COLORS[target[1] & 7] if jump else 3        # Beat Jump: fixed pad color
                self.assertEqual(hardware_packets.get(timeout=1), bytes((*target, first)))
                app_out.send((*address, 1))
                if not slicer and not jump:
                    app_out.send((*address, 42))
                    self.assertEqual(hardware_packets.get(timeout=1), bytes((*target, 0x60)))
                app_out.send((*address, 0))
                off = (dim_color(BEAT_JUMP_COLORS[target[1] & 7]) if target[1] >> 4 == 7
                       else 2 if slicer else 0)
                self.assertEqual(hardware_packets.get(timeout=1), bytes((*target, off)))
            with self.assertRaises(Empty):
                app_in.events.get(timeout=.05)
            with self.assertRaises(Empty):
                hardware_packets.get(timeout=.05)
            self.assertEqual(app.sent, 0)
        self.assertEqual(errors, [])


class LoadMemoryTest(unittest.TestCase):
    """Rekordbox sends only the pads that changed against its previous state."""

    # (SX2 index sent by Rekordbox, Hercules code)
    CUES = ((0x1A, 0x5C), (0x38, 0x43), (0x17, 0x5C), (0x3C, 0x4B), (0x13, 0x1D), (0x2B, 0x60), (0x01, 0x03), (0x31, 0x63))

    def setUp(self):
        self.pads = PadFeedback()
        self.mixer = MixerPadFeedback(self.pads)
        self.now = 10.0

    def pad_on(self, deck, pad, index):
        for status in (0x9E, 0x9D):
            self.mixer.receive((status, CUE_NOTE[deck, pad], index))
        self.pads.receive((0x97 + deck, pad, 127))
        self.pads.receive((0x97 + deck, pad + 8, 127))

    def pad_off(self, deck, pad):
        for status in (0x9E, 0x9D):
            self.mixer.receive((status, CUE_NOTE[deck, pad], 0))
        self.pads.receive((0x97 + deck, pad, 0))
        self.pads.receive((0x97 + deck, pad + 8, 0))

    def load_start(self, deck):
        self.now += 1
        self.mixer.receive((0x9B, deck, 0), now=self.now)
        self.mixer.primary_load(deck, False, now=self.now + .003)

    def load_end(self, deck):
        self.now += .05
        self.mixer.primary_load(deck, True, now=self.now)
        return self.mixer.receive((0x9B, deck, 127), now=self.now)

    def shown(self, deck=0):
        return [self.pads.last.get((0x96 + deck, pad), 0) for pad in range(16)]

    def full_deck(self, deck=0):
        self.load_start(deck)
        for pad, (index, _) in enumerate(self.CUES):
            self.pad_on(deck, pad, index)
        self.load_end(deck)
        self.assertEqual(self.shown(deck), [code for _, code in self.CUES] * 2)

    def test_only_changed_pads_after_load_keep_the_other_cues(self):  # log 147.48
        self.full_deck()
        self.load_start(0)
        self.assertEqual(self.shown(), [0] * 16)  # hidden while loading
        self.pad_on(0, 0, 0x2B)
        self.pad_on(0, 1, 0x08)
        self.assertEqual(self.shown(), [0] * 16)
        self.load_end(0)
        expected = [0x60, 0x13] + [code for _, code in self.CUES[2:]]
        self.assertEqual(self.shown(), expected * 2)

    def test_load_without_any_pad_message_shows_the_remembered_cues(self):  # log 566.25, 589.35
        self.full_deck()
        self.load_start(0)
        leds = self.load_end(0)
        self.assertEqual(self.shown(), [code for _, code in self.CUES] * 2)
        self.assertEqual(len([led for led in leds if led[1] < 16]), 16)

    def test_single_changed_pad(self):  # log 507.18, 513.66
        self.full_deck()
        for index, code in ((0x16, 0x1C), (0x08, 0x13)):
            self.load_start(0)
            self.pad_on(0, 1, index)
            self.load_end(0)
            self.assertEqual(self.shown()[:8], [self.CUES[0][1], code] + [c for _, c in self.CUES[2:]])

    def test_pad_reported_after_7f_is_taken(self):  # log 63.83: pad A follows the 7F
        self.load_start(0)
        for pad in range(1, 8):
            self.pad_on(0, pad, self.CUES[pad][0])
        self.load_end(0)
        self.assertEqual(self.shown()[:8], [0] + [c for _, c in self.CUES[1:]])
        self.pad_on(0, 0, self.CUES[0][0])
        self.assertEqual(self.shown()[:8], [c for _, c in self.CUES])

    def test_same_track_again_and_decks_stay_separate(self):
        self.full_deck(0)
        self.full_deck(1)
        self.load_start(0)
        self.assertEqual(self.shown(1)[:8], [c for _, c in self.CUES])
        self.load_end(0)
        self.load_start(1)
        self.load_end(1)
        self.assertEqual((self.shown(0)[:8], self.shown(1)[:8]), ([c for _, c in self.CUES],) * 2)

    def test_real_off_clears_exactly_that_pad_and_track_without_cues_is_dark(self):
        self.full_deck()
        self.load_start(0)
        self.pad_off(0, 3)
        self.load_end(0)
        self.assertEqual(self.shown()[:8], [c if n != 3 else 0 for n, (_, c) in enumerate(self.CUES)])
        self.load_start(0)
        for pad in range(8):
            self.pad_off(0, pad)
        self.load_end(0)
        self.assertEqual(self.shown(), [0] * 16)
        self.load_start(0)  # next track brings one cue: no ghosts of older cues
        self.pad_on(0, 2, 0x17)
        self.load_end(0)
        self.assertEqual(self.shown()[:8], [0, 0, 0x5C, 0, 0, 0, 0, 0])

    def test_session_end_discards_the_remembered_state(self):
        self.full_deck()
        self.assertTrue(self.mixer.invalidate(0))
        self.assertEqual(self.shown(), [0] * 16)
        self.load_start(0)
        self.pad_on(0, 1, 0x08)
        self.load_end(0)
        self.assertEqual(self.shown()[:8], [0, 0x13, 0, 0, 0, 0, 0, 0])

    def test_pad_fx_and_sampler_are_untouched_by_a_load(self):
        self.mixer.receive((0x97, 0x10, 0x2A))
        self.mixer.receive((0x97, 0x30, 0x2A))
        self.assertEqual((self.pads.last[0x96, 0x10], self.pads.last[0x96, 0x30]), (0x60, 0x60))
        self.load_start(0)
        self.assertEqual((self.pads.last[0x96, 0x10], self.pads.last[0x96, 0x30]), (0x60, 0x60))
        self.load_end(0)
        self.assertEqual((self.pads.last[0x96, 0x10], self.pads.last[0x96, 0x30]), (0x60, 0x60))

    def test_slicer_keeps_its_state_through_a_load(self):
        self.mixer.receive((0x9B, 0, 127), now=1)
        self.mixer.receive((0x97, 0x23, 1))
        self.assertEqual(self.pads.last[0x96, 0x23], 3)
        self.load_start(0)
        self.assertEqual(self.pads.last[0x96, 0x23], 0)
        self.load_end(0)
        self.assertEqual((self.pads.last[0x96, 0x23], self.pads.last[0x96, 0x20]), (3, 2))

    def test_no_red_while_the_color_is_unknown(self):  # log 63.793, 561.788
        self.load_start(0)
        self.load_end(0)
        self.assertIsNone(self.pads.receive((0x97, 0, 127)))
        self.assertEqual(self.pads.last.get((0x96, 0), 0), 0)
        # Real order 1: binary first, color 1 ms later.
        self.assertEqual(self.mixer.receive((0x9E, CUE_NOTE[0, 0], 0x2B)), ((0x96, 0, 0x60),))
        self.assertEqual(self.pads.poll(self.pads.clock() + 5), [])
        # Real order 2: color first, binary after it.
        self.mixer.receive((0x9E, CUE_NOTE[0, 1], 0x08))
        self.assertIsNone(self.pads.receive((0x97, 1, 127)))
        self.assertEqual(self.pads.last[0x96, 1], 0x13)       # index 08 = light blue

    def test_unknown_color_falls_back_to_the_stored_color_then_to_neutral(self):
        self.pads.receive((0x97, 0, 127))
        self.pads.receive((0x97, 1, 127))
        deadline = self.pads.next_deadline()
        self.assertIsNotNone(deadline)
        self.assertEqual(self.pads.poll(deadline - .001), [])
        self.assertEqual(sorted(self.pads.poll(deadline + .001)), [(0x96, 0, 0x7F), (0x96, 1, 0x7F)])
        self.assertIsNone(self.pads.next_deadline())
        self.assertEqual(self.pads.set_metadata_colors(0, 0, {0: 0x74}), [(0x96, 0, 0x74)])
        self.assertEqual(self.mixer.receive((0x9E, CUE_NOTE[0, 1], 0x17)), ((0x96, 1, 0x5C),))
        self.assertNotIn(0x60, [led for led in self.shown()[:2]])

    def test_hot_cue_color_table_and_stored_colors_agree(self):
        # The 16 colors released on 19.12.2026: Rekordbox index -> (bright, weak).
        table = {0x31: (0x63, 0x42), 0x38: (0x43, 0x22), 0x3C: (0x4B, 0x2A), 0x3E: (0x2B, 0x06),
                 0x01: (0x03, 0x02), 0x05: (0x13, 0x0A), 0x09: (0x1F, 0x12), 0x0E: (0x1E, 0x0D),
                 0x12: (0x1D, 0x11), 0x16: (0x1C, 0x10), 0x1A: (0x5C, 0x30), 0x1E: (0x7C, 0x50),
                 0x20: (0x78, 0x50), 0x26: (0x74, 0x4C), 0x2A: (0x60, 0x40), 0x2D: (0x61, 0x41)}
        for index, (bright, weak) in table.items():
            self.assertEqual(REKORDBOX_HOT_CUE_COLORS[index], bright, f"{index:02X}")
            self.assertEqual(cue_indexed_color(index), bright)       # stored colors: the same result
            self.assertEqual(DIM_OF[bright], weak)
        # Confirmed by eye: 27 orange, 2B red, 22 yellowish and different from 27.
        for index, code in ((0x27, 0x74), (0x2B, 0x60), (0x22, 0x78)):
            self.assertEqual((REKORDBOX_HOT_CUE_COLORS[index], cue_indexed_color(index)), (code, code))
        self.assertNotEqual(REKORDBOX_HOT_CUE_COLORS[0x22], REKORDBOX_HOT_CUE_COLORS[0x27])
        # Bit fields: red bits 5-6, green bits 2-4, blue bits 0-1; the weak step never exceeds the bright one.
        for bright, weak in DIM_OF.items():
            for shift, mask in ((5, 3), (2, 7), (0, 3)):
                self.assertLessEqual((weak >> shift) & mask, (bright >> shift) & mask, f"{bright:02X}")
        bright = set(DIM_OF)
        self.assertTrue(set(REKORDBOX_HOT_CUE_COLORS.values()) - {0x7F} <= bright)  # weak counterpart exists
        for index in range(1, 63):
            self.assertIn(cue_indexed_color(index), bright)
            self.assertEqual(cue_indexed_color(index), REKORDBOX_HOT_CUE_COLORS[index])
        self.assertEqual((cue_indexed_color(63), cue_indexed_color(64), cue_indexed_color(99)), (0, 0x7F, None))
        self.assertEqual(cue_indexed_color(36), 0x74)
        self.assertEqual(cue_indexed_color(42), 0x60)
        self.assertEqual(len({code for index, code in REKORDBOX_HOT_CUE_COLORS.items() if index < 63}), 16)


class SlicerColorsTest(unittest.TestCase):
    CAPTURE = Path("captures/phase17-nachtest-20261218-175430-275252Z.csv")

    def loaded(self):
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads)
        mixer.primary_load(0, True, now=1)
        mixer.receive((0x9B, 0, 127), now=1.01)
        return pads, mixer

    def test_current_slice_is_bright_and_the_others_weak_in_the_same_color(self):
        pads, mixer = self.loaded()
        # Rekordbox: current slice = color index 01 (blue) on the RGB port.
        leds = mixer.receive((0x97, 0x20, 0x01))
        self.assertEqual(leds[0], (0x96, 0x20, 0x03))
        self.assertEqual({led for led in leds[1:]}, {(0x96, 0x20 + n, 0x02) for n in range(1, 8)})
        self.assertEqual(mixer.receive((0x97, 0x21, 0x01)), ((0x96, 0x21, 0x03),))
        self.assertEqual(mixer.receive((0x97, 0x20, 0x00)), ((0x96, 0x20, 0x02),))   # the previous one turns weak
        self.assertEqual(mixer.receive((0x97, 0x21, 0x00)), ((0x96, 0x21, 0x02),))   # none current: all weak
        self.assertEqual(pads.pad_color((0x96, 0x28)), 0)                            # SHIFT layer untouched
        self.assertEqual(pads.pad_color((0x97, 0x21)), 0)                            # other deck untouched

    def test_white_flash_of_one_slice_does_not_turn_the_other_pads_white(self):  # log 1336.083
        pads, mixer = self.loaded()
        mixer.receive((0x97, 0x20, 0x01))
        self.assertEqual(mixer.receive((0x97, 0x26, 0x40)), ((0x96, 0x26, 0x7F),))  # Rekordbox's own flash
        self.assertEqual([pads.last[0x96, 0x20 + n] for n in (1, 2, 3, 4, 5, 7)], [0x02] * 6)  # still weak blue
        self.assertEqual(pads.slicer_color[0], 0x03)
        leds = mixer.receive((0x97, 0x27, 0x01))
        self.assertEqual(leds[0], (0x96, 0x27, 0x03))
        self.assertNotIn(0x52, [led[2] for led in leds])
        self.assertEqual(mixer.receive((0x97, 0x26, 0x00)), ((0x96, 0x26, 0x02),))

    def test_no_stand_in_color_from_the_binary_port_and_no_color_without_a_loaded_deck(self):
        pads, mixer = self.loaded()
        self.assertIsNone(pads.receive((0x97, 0x22, 127)))        # Slicer 7F: no green flash
        self.assertIsNone(pads.receive((0x97, 0x6C, 127)))        # Slicer Loop 7F: no yellow flash
        self.assertNotIn((0x96, 0x4C), pads.last)
        self.assertEqual(mixer.receive((0x97, 0x22, 0x01))[0], (0x96, 0x22, 0x03))
        self.assertIsNone(pads.receive((0x97, 0x22, 0)))          # binary off does not override
        fresh, fresh_mixer = PadFeedback(), None
        fresh_mixer = MixerPadFeedback(fresh)
        self.assertEqual(fresh_mixer.receive((0x97, 0x20, 0x01)), ((0x96, 0x20, 0x03),))   # not loaded: only the pad
        self.assertEqual(fresh.pad_color((0x96, 0x21)), 0)

    def test_unload_and_session_end_switch_the_slicer_off(self):
        pads, mixer = self.loaded()
        mixer.receive((0x97, 0x20, 0x01))
        off = mixer.primary_load(0, False, now=5)
        self.assertEqual({n for _, n, v in off if v == 0 and 0x20 <= n < 0x30}, set(range(0x20, 0x28)))
        self.assertEqual(pads.pad_color((0x96, 0x21)), 0)
        # The color is a property of the mode: a new track shows weak pads at once.
        mixer.receive((0x9B, 0, 127), now=6)
        self.assertEqual(pads.pad_color((0x96, 0x21)), 0x02)
        mixer.invalidate(0)
        self.assertIsNone(pads.slicer_color[0])

    def test_slicer_loop_colors_are_shown_exactly_as_sent(self):
        pads, mixer = self.loaded()
        # Slicer Loop arrives on notes 60-6F and drives the Hercules addresses 40-4F.
        for index, note in ((0x1B, 0x6C), (0x01, 0x61), (0x2D, 0x62), (0x38, 0x63)):
            expected = mixer.palette[index]
            self.assertEqual(mixer.receive((0x97, note, index)), ((0x96, note - 0x20, expected),))
        self.assertEqual(mixer.receive((0x97, 0x61, 0)), ((0x96, 0x41, 0),))

    @unittest.skipUnless(CAPTURE.is_file(), "Capture fehlt")
    def test_real_capture_never_shows_a_stand_in_color_and_keeps_rekordbox_colors(self):
        pads = PadFeedback()
        mixer = MixerPadFeedback(pads)
        stand_in = rekordbox = 0
        with self.CAPTURE.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["stage"] not in ("pad_rx", "mixer_pad_rx", "midi_out_loaded") or len(row["output"].split()) != 3:
                    continue
                packet = tuple(int(byte, 16) for byte in row["output"].split())
                time = float(row["seconds"])
                if row["stage"] == "pad_rx":
                    led = pads.receive(packet)
                    leds = (led,) if led else ()
                elif row["stage"] == "mixer_pad_rx":
                    leds = mixer.receive(packet, time)
                    rekordbox += sum(1 for _, n, v in leds if 0x40 <= n < 0x50 and v)
                elif packet[0] in (0x8B, 0x9B) and packet[1] < 2 and (packet[0] == 0x8B or packet[2] in (0, 0x7F)):
                    leds = mixer.primary_load(packet[1], packet[0] == 0x9B and packet[2] == 0x7F, now=time)
                else:
                    continue
                if row["stage"] == "pad_rx":
                    stand_in += sum(1 for _, n, v in leds if (0x20 <= n < 0x30 or 0x40 <= n < 0x50) and v)
        self.assertEqual(stand_in, 0)
        self.assertGreater(rekordbox, 0)
