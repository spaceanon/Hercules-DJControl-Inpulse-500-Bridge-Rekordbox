import csv
import os
import subprocess
import sys
import unittest
from pathlib import Path

from rekordjog500.deck_mapping import hercules_route
from rekordjog500.definitions import HERCULES_PORT, OUTPUT_NAME, VIRTUAL_PORT_NAMES
from rekordjog500.mapping_check import inspect
from rekordjog500.pad_direct import csv_rows, scroll_rows
from rekordjog500.winmm import Port, choose, hardware

MERGED = Path("mappings") / f"{HERCULES_PORT}.midi.csv"


class ProfileTest(unittest.TestCase):
    def test_merged_profile_passes_the_check_and_has_no_double_codes(self):
        self.assertEqual(inspect(MERGED, HERCULES_PORT), [])

    def test_quantize_and_pad_statuses_do_not_collide_in_the_dispatcher(self):
        self.assertEqual(hercules_route((0x90, 0x0B, 0x7F)), "quantize")
        self.assertEqual(hercules_route((0x91, 0x0B, 0)), "quantize")
        for packet in ((0x97, 0x0B, 0x40), (0x9E, 0x0B, 0x40), (0x9B, 0x00, 0x7F), (0xBB, 0x04, 4), (0x90, 0x10, 1)):
            self.assertEqual(hercules_route(packet), "mixer", packet)
        # the reports of the pad group rows (9C/9F, any note, also 0B) never count as Quantize or as colors
        for packet in ((0x9C, 0x0B, 0x7F), (0x9F, 0x0B, 0), (0x9C, 0x60, 0x7F), (0x8C, 0x03, 0), (0x9F, 0x2B, 5)):
            self.assertEqual(hercules_route(packet), "direct", packet)


class MergedFileTest(unittest.TestCase):
    def setUp(self):
        with MERGED.open(newline="", encoding="ascii") as stream:
            self.rows = list(csv.reader(stream))

    def test_header_and_arity(self):
        self.assertEqual(self.rows[0], ["@file", "1", HERCULES_PORT])
        self.assertTrue(all(len(row) == 15 for row in self.rows[1:]))
        self.assertEqual(MERGED.read_bytes().count(b"\r\n"), len(self.rows))

    def test_every_row_has_a_german_comment_and_lights_are_marked(self):
        body = [row for row in self.rows[2:]]
        self.assertTrue(all(row[14].strip() for row in body))
        by_name = {row[0]: row for row in body}
        self.assertEqual(by_name["TempoSlider"][14], "Hercules: Tempofader")
        for row in body:
            output_only = not any(row[3:8]) and any(row[9:13])
            self.assertEqual(row[14].startswith("Nur Licht"), output_only and row[0] != "Quantize", row[0])
        self.assertIn("Nur Licht: Pad 1 Hot Cue", by_name["PAD1_HotCue"][14])

    def test_unused_rows_are_left_out(self):
        names = {row[0] for row in self.rows[2:]}
        self.assertFalse({"JogTouch", "JogScratch", "JogPitchBend", "JogSearch"} & names)
        # file line, header, 4 functions, 2 indicators, 128 pads, then the pad groups of Phase 30
        self.assertEqual(len(self.rows), 136 + len(csv_rows()) + len(scroll_rows()))


class RealDeviceNeverMixedUpTest(unittest.TestCase):
    PORTS = [Port(0, "DJControl Inpulse 500"), Port(1, HERCULES_PORT), Port(2, OUTPUT_NAME),
             Port(3, "PIONEER DDJ-SX"), Port(4, "RekordJog Mixer"), Port(5, "RekordJog Quantize")]

    def test_auto_detection_finds_the_device_with_and_without_the_virtual_port(self):
        self.assertEqual(choose(self.PORTS, None, "In").name, "DJControl Inpulse 500")
        self.assertEqual(choose(self.PORTS[:1] + self.PORTS[2:], None, "In").name, "DJControl Inpulse 500")

    def test_the_virtual_port_is_never_taken_as_the_device(self):
        only_virtual = self.PORTS[1:]
        with self.assertRaises(ValueError):
            choose(only_virtual, None, "Out")            # nothing else called Inpulse 500 is picked
        for name in VIRTUAL_PORT_NAMES:
            with self.assertRaises(ValueError):
                hardware(Port(9, name), "Hardware-Eingang")
        self.assertEqual(hardware(self.PORTS[0], "Hardware-Eingang").name, "DJControl Inpulse 500")
        self.assertEqual(hardware(Port(9, "Hercules DJControl Inpulse 500"), "x").name,
                         "Hercules DJControl Inpulse 500")

    def test_the_virtual_name_differs_from_the_device_name(self):
        self.assertNotEqual(HERCULES_PORT.casefold(), "djcontrol inpulse 500")
        self.assertNotIn(HERCULES_PORT.casefold(), {"djcontrol inpulse 500", "hercules djcontrol inpulse 500"})

    def test_port_name_is_the_new_one_and_fits_the_windows_limit(self):
        self.assertEqual(HERCULES_PORT, "Inpulse 500 Bridge Rekordbox")
        self.assertIn("PIONEER DDJ-SX", VIRTUAL_PORT_NAMES)        # the second port keeps its name
        self.assertLessEqual(len(HERCULES_PORT), 31)               # WinMM: MAXPNAMELEN 32 including the end mark
        self.assertTrue(HERCULES_PORT.isascii())
        self.assertEqual(MERGED.read_bytes().split(b"\r\n", 1)[0], b"@file,1," + HERCULES_PORT.encode())
        self.assertFalse(Path("mappings/Hercules Inpulse 500.midi.csv").exists())

    @unittest.skipUnless(os.environ.get("REKORDJOG_TEST_VIRTUAL_MIDI") == "1", "needs teVirtualMIDI (REKORDJOG_TEST_VIRTUAL_MIDI=1)")
    def test_windows_shows_the_port_name_in_full(self):
        # In a process of its own: a WinMM device list read here would disturb the other Windows-driver tests.
        script = (
            "import sys, time\n"
            "from rekordjog500.definitions import HERCULES_PORT\n"
            "from rekordjog500.virtualmidi import VirtualMidiDevice\n"
            "from rekordjog500.winmm import Midi\n"
            "with VirtualMidiDevice(HERCULES_PORT, None):\n"
            "    time.sleep(.5)\n"
            "    names = {d: [p.name for p in Midi().ports(d)] for d in ('In', 'Out')}\n"
            "sys.exit(0 if all(HERCULES_PORT in n for n in names.values()) else 1)\n")
        result = subprocess.run([sys.executable, "-B", "-c", script], cwd=Path(__file__).resolve().parent.parent,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

if __name__ == "__main__":
    unittest.main()
