"""Hot Cue A-H and I-P on the HOT CUE key, and the experiment that scrolls the display of Rekordbox along."""
import contextlib
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rekordjog500 import settings as settings_file
from rekordjog500.bridge_process import BRIDGE_ARGUMENTS, CREATE_NO_WINDOW
from rekordjog500.hot_cue_pages import HOT_CUE_2, HotCuePage2
from rekordjog500.live_settings import LiveSettings
from rekordjog500.pad_colors import hot_cue_code
from rekordjog500.pad_direct import DIRECT_BY_KEY, DISPLAY_SCROLL, csv_rows, scroll_rows
from rekordjog500.pad_groups import DEFAULT_SLOTS, GROUPS, assignment_for
from rekordjog500.pad_mapping import UNKNOWN_CUE_COLOR, PadCommands, PadLayout
from rekordjog500.pad_metadata import CUE_KINDS_2, cue_colors, cue_revisions
from rekordjog500.settings import Settings

SELECT = 0x1B            # HOT CUE of the DDJ-SX
A_TO_H = [(f"PAD{n}_HotCue", f"PAD{n}_HotCue+Shift") for n in range(1, 9)]
NAMES = {(int(field[:2], 16), int(field[2:], 16)): row[0] for row in csv_rows() + scroll_rows() for field in row[4:6] if field}


def key(controls, deck, value=127, device=0):
    return controls.translate((0x91 + deck, 0x0F + device, value))


def pad(controls, deck, number, value=127):
    return controls.translate((0x96 + deck, number, value))


class CommandsTest(unittest.TestCase):
    def setUp(self):
        self.controls = PadCommands()
        self.now = 10.
        self.controls.clock = lambda: self.now
        self.controls.scroll = {first: False for first in DISPLAY_SCROLL}

    def tap(self, deck=0, device=0):
        down = key(self.controls, deck, 127, device)
        key(self.controls, deck, 0, device)
        return down

    def test_the_key_turns_between_the_pages_and_each_deck_remembers_its_own(self):
        self.assertEqual(self.tap(), ((0x90, SELECT, 127),))
        self.assertEqual(pad(self.controls, 0, 2), ((0x97, 2, 127),))
        self.assertEqual(pad(self.controls, 0, 2, 0), ((0x97, 2, 0),))
        self.assertEqual(self.tap(), ((0x90, SELECT, 127),))                 # page 2: the same key command as always
        self.assertEqual(pad(self.controls, 0, 2), ((0x9C, 0x72, 127),))
        self.assertEqual(pad(self.controls, 0, 2, 0), ((0x9C, 0x72, 0),))
        self.tap(1)
        self.assertEqual(pad(self.controls, 1, 2), ((0x98, 2, 127),))        # deck 2 is still on A to H
        pad(self.controls, 1, 2, 0)
        self.tap(0, 3)                                                       # Sampler in between: the page stays
        self.tap()
        self.assertEqual(pad(self.controls, 0, 2)[-1], (0x9C, 0x72, 127))
        pad(self.controls, 0, 2, 0)
        self.tap()
        self.assertEqual(pad(self.controls, 0, 2), ((0x97, 2, 127),))

    def test_shift_deletes_only_the_cues_of_the_active_page(self):
        """Never the wrong cue: on page 2 no command of A to H may leave the bridge, and the other way round."""
        for deck in (0, 1):
            for order in ("press", "hold over the change"):
                for page in (1, 2):
                    self.setUp()
                    for _ in range(page):
                        self.tap(deck)
                    for number in range(8):
                        sent = [*pad(self.controls, deck, 8 + number)]
                        if order != "press":
                            self.tap(deck)            # the key turns while SHIFT + pad is held
                        sent += pad(self.controls, deck, 8 + number, 0)
                        if order != "press":
                            self.tap(deck)
                        self.assertEqual(len(sent), 2)
                        for status, note, _ in sent:
                            if page == 1:
                                self.assertEqual((status, note), (0x97 + deck, 8 + number))
                            else:
                                self.assertEqual(NAMES[status, note], f"PAD{9 + number}_HotCue+Shift")
                                self.assertEqual(status, (0x9C, 0x9F)[deck])

    def test_the_profile_rows_of_page_2_name_only_i_to_p(self):
        names = [row[0] for row in csv_rows() if "_HotCue" in row[0] and row[0].startswith("PAD")]
        self.assertEqual(names, [f"PAD{n}_HotCue" for n in range(9, 17)] + [f"PAD{n}_HotCue+Shift" for n in range(9, 17)])

    def test_without_durchwechseln_everything_stays_as_it_was(self):
        self.controls.cycle = False
        for _ in range(3):
            self.assertEqual(self.tap(), ((0x90, SELECT, 127),))
            self.assertEqual(pad(self.controls, 0, 1), ((0x97, 1, 127),))
            pad(self.controls, 0, 1, 0)

    def test_the_first_pad_after_another_group_puts_rekordbox_on_the_hot_cue_page(self):
        self.tap()
        self.tap()
        self.controls.direct_mode = [None, None]
        self.assertEqual(pad(self.controls, 0, 0), ((0x90, SELECT, 127), (0x90, SELECT, 0), (0x9C, 0x70, 127)))

    def test_no_entry_of_its_own_in_the_list_and_a_restart_goes_back_to_a(self):
        self.assertNotIn(HOT_CUE_2, {group.function for group in GROUPS})
        self.tap()
        self.tap()
        self.controls.forget_pages()
        self.tap()
        self.assertEqual(pad(self.controls, 0, 0), ((0x97, 0, 127),))


class ScrollTest(CommandsTest):
    """One Page Right / Page Left of the group when the page really changes; nothing else, and never a Memory Cue call."""

    def setUp(self):
        super().setUp()
        self.controls = PadCommands(assignment_for(("hot_cue", *DEFAULT_SLOTS[1:6], "beat_loop", DEFAULT_SLOTS[7])))
        self.controls.clock = lambda: self.now

    def page_names(self, packets):
        self.now += .1
        packets = [*packets, *self.controls.poll(self.now)]
        return [(NAMES[p[:2]], p[2]) for p in packets if NAMES.get(p[:2], "").startswith(("Page", "Parameter"))]

    def tap_names(self, deck=0, device=0):
        return self.page_names(self.tap(deck, device))

    # the tests of the base class that compare whole answers run there, without the experiment
    test_the_key_turns_between_the_pages_and_each_deck_remembers_its_own = None
    test_shift_deletes_only_the_cues_of_the_active_page = None

    def test_page_2_is_the_bottom_page_1_the_top(self):
        for device, name in ((0, "HotCue"), (6, "BeatLoop")):
            for deck in (0, 1):
                self.assertEqual(self.tap_names(deck, device), [])
                self.assertEqual(self.tap_names(deck, device), [(f"PageRight_{name}", 127), (f"PageRight_{name}", 0)])
                self.assertEqual(self.tap_names(deck, device), [(f"PageLeft_{name}", 127), (f"PageLeft_{name}", 0)])

    def test_the_command_goes_to_the_deck_of_the_key_after_the_mode(self):
        self.tap(1)
        self.assertEqual(self.tap(1), ((0x91, SELECT, 127), (0x9F, 0x46, 127)))

    def test_coming_back_to_a_group_does_not_scroll_again(self):
        self.tap_names()
        self.tap_names()
        self.tap_names(0, 3)
        self.assertEqual(self.tap_names(), [])             # still page 2, the display is there already
        self.assertEqual(self.tap_names(), [("PageLeft_HotCue", 127), ("PageLeft_HotCue", 0)])

    def test_two_keys_for_beat_loop_1_and_2_scroll_too(self):
        self.controls = PadCommands(assignment_for((*DEFAULT_SLOTS[:4], "beat_loop", "beat_loop_2", *DEFAULT_SLOTS[6:])))
        self.controls.clock = lambda: self.now
        self.assertEqual(self.tap_names(0, 4), [])
        self.assertEqual(self.tap_names(0, 5)[0], ("PageRight_BeatLoop", 127))
        self.assertEqual(self.tap_names(0, 4)[0], ("PageLeft_BeatLoop", 127))

    def test_the_one_switch_counts_for_all_groups_and_old_files_with_three_stay_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            for loop, cue, effects in itertools.product((True, False), repeat=3):
                path.write_text(json.dumps({"version": 1, "scroll_beat_loop": loop, "scroll_hot_cue": cue,
                                            "scroll_pad_fx": effects}), encoding="utf-8")
                self.assertEqual(settings_file.load(path), (Settings(scroll_display=loop or cue or effects), None))
            path.write_text(json.dumps({"version": 1, "scroll_hot_cue": False}), encoding="utf-8")       # the others were on
            self.assertTrue(settings_file.load(path)[0].scroll_display)
            settings_file.save(Settings(), path)
            live = LiveSettings(path, self.controls, PadLayout(), lambda old: None, report=lambda text: None)
            live.start()
            self.addCleanup(live.close)
            self.controls.replace_assignment(assignment_for((*DEFAULT_SLOTS[:6], "beat_loop", DEFAULT_SLOTS[7])))
            self.tap_names(0, 6)
            self.assertEqual(self.tap_names(0, 6)[0][0], "PageRight_BeatLoop")
            live.signature = live.stat()
            settings_file.save(Settings(scroll_display=False), path)
            live.check()
            self.assertTrue(live.poll())
            self.assertEqual(self.tap_names(0, 6), [])
            self.tap_names()
            self.assertEqual(self.tap_names(), [])


class LightsTest(unittest.TestCase):
    def setUp(self):
        self.cues, self.now = HotCuePage2(), [100.]
        self.cues.feedback.clock = lambda: self.now[0]

    def colors(self, deck=0):
        return [color for _, _, color in self.cues.page(deck)]

    def test_colors_of_rekordbox_and_delete(self):
        green = hot_cue_code(22)
        self.assertEqual(self.cues.receive((0x9C, 0x70, 22)), [(0x96, 0, green)])
        self.assertEqual(self.cues.receive((0x9F, 0x77, 22)), [(0x97, 7, green)])
        self.assertEqual(self.cues.receive((0x9C, 0x78, 22)), [])              # the SHIFT row adds nothing
        self.assertIsNone(self.cues.receive((0x9C, 0x60, 0x7F)))               # not a Hot Cue address
        self.assertEqual(self.cues.receive((0x9C, 0x70, 0))[0], (0x96, 0, 0))
        self.assertEqual(self.colors(), [0] * 8)
        self.assertEqual(self.cues.receive((0x9C, 0x70, 43)), [(0x96, 0, hot_cue_code(43))])      # set again at once

    def test_only_occupied_gives_the_stored_color_else_white(self):
        self.cues.set_stored(0, {0: 0x1C, 8: 0x1C})
        self.assertEqual(self.cues.receive((0x9C, 0x70, 0x7F)), [(0x96, 0, 0x1C)])
        self.assertEqual(self.cues.receive((0x9C, 0x71, 0x7F)), [])            # no color known: short wait, no guess
        self.now[0] += 1
        self.assertEqual(self.cues.poll(self.now[0]), [(0x96, 1, UNKNOWN_CUE_COLOR)])
        self.assertEqual(self.cues.set_stored(0, {1: 0x60, 9: 0x60})[-1], (0x96, 1, 0x60))      # the library follows later

    def test_a_new_track_brings_its_own_colors(self):
        self.cues.receive((0x9C, 0x70, 22))
        self.cues.receive((0x9C, 0x71, 43))
        self.cues.load(0, False, "primary", 100.)
        self.assertEqual(self.colors(), [0] * 8)                               # hidden while loading
        self.cues.receive((0x9C, 0x71, 0))                                     # Rekordbox reports only what changed
        self.cues.receive((0x9C, 0x72, 22))
        self.cues.load(0, True, "color", 100.1)
        green = hot_cue_code(22)
        self.assertEqual(self.colors(), [green, 0, green, 0, 0, 0, 0, 0])

    def test_stored_kinds_of_i_to_p_never_mix_with_a_to_h(self):
        rows = [("9", "22", "0", "0", "1", "x"), ("10", "43", "0", "0", "2", "y"), ("17", None, "0", "0", "3", "z")]
        self.assertEqual(set(cue_colors(rows, "cold1")), {7, 15})
        second = cue_colors(rows, "cold1", CUE_KINDS_2)
        self.assertEqual(set(second), {0, 8, 7, 15})
        self.assertEqual(second[0], hot_cue_code(43))
        self.assertEqual(set(cue_revisions(rows, CUE_KINDS_2)), {0, 8, 7, 15})


def walk(self, device, sx, rekordbox, lamps, main, own, settings):
    """The steps of the scenario. device: the Hercules; sx, rekordbox: what Rekordbox sends on the two ports."""
    def step(*packets, port=device):
        main.clear(), own.clear()
        for packet in packets:
            port.send(packet)
        time.sleep(.25)

    def shown(status=0x96, bank=0):
        return [[lamps.get((status, bank * 16 + layer + n), 0) for n in range(8)] for layer in (0, 8)]

    def lit(status=0x91):
        return [note for note in range(0x0F, 0x17) if lamps.get((status, note))]

    step((0x90, 0x0D, 0x7F), port=sx)
    time.sleep(2)                                   # knob positions first (control_sync.py)
    for port in (sx, rekordbox):
        step((0x9B, 0, 0), port=port)
    step((0x97, 0, 0x7F), port=sx)                  # A is set, in color 22; I in color 43
    step((0x9E, 0x24, 22), (0x9C, 0x70, 43), (0x9B, 0, 0x7F), port=rekordbox)
    a, i = hot_cue_code(22), hot_cue_code(43)
    page_1, page_2 = [[a] + [0] * 7] * 2, [[i] + [0] * 7] * 2
    hot_cue = (0x91, 0x0F, 0x7F), (0x91, 0x0F, 0)
    step(*hot_cue)
    self.assertEqual((shown(), lit()), (page_1, [0x0F]))
    step(*hot_cue)
    self.assertEqual((shown(), lit()), (page_2, [0x0F]))
    self.assertEqual(own, [(0x9C, 0x46, 0x7F), (0x9C, 0x46, 0)])      # the display experiment
    step((0x96, 8, 0x7F), (0x96, 8, 0))             # SHIFT + pad 1 on page 2: deletes I, nothing of A to H
    self.assertEqual((main, own), ([], [(0x9C, 0x78, 0x7F), (0x9C, 0x78, 0)]))
    step((0x9C, 0x70, 0), port=rekordbox)
    self.assertEqual(shown(), [[0] * 8] * 2)
    step((0x9E, 0x20, 43), port=rekordbox)          # a change on the hidden page stays hidden
    step((0x97, 1, 0x7F), port=sx)
    self.assertEqual(shown(), [[0] * 8] * 2)
    step(*hot_cue)
    self.assertEqual(shown(), [[a, i] + [0] * 6] * 2)
    step((0x96, 8, 0x7F), (0x96, 8, 0))             # page 1: only the old command
    self.assertEqual((main, own), ([(0x97, 8, 0x7F), (0x97, 8, 0)], []))

    # Beat Loop on SLICER + SHIFT: the colors change with the key, not with SHIFT; the lamp is steady
    loop = (0x91, 0x15, 0x7F), (0x91, 0x15, 0)
    step(*loop)
    self.assertEqual((shown(bank=6), lit()), ([[0x10] * 8] * 2, [0x15]))
    step(*loop)
    self.assertEqual((shown(bank=6), lit()), ([[0x02] * 8] * 2, [0x15]))
    for value in (0x7F, 0, 0x7F, 0):
        step((0x90, SELECT, value), port=sx)
        step((0x9C, 0x60, value), port=rekordbox)
        self.assertEqual(lit(), [0x15])
    # SHIFT + SLICER keeps the pads on its own bank: the lamp address is the pad mode of the Inpulse
    self.assertFalse(lamps.get((0x91, 0x11)))
    step((0x96, 0x60, 0x7F), (0x96, 0x60, 0))
    self.assertEqual((main, [packet[:2] for packet in own]), ([], [(0x9C, 8)] * 2))      # page 2: PAD9
    # another assignment: nothing of the old pages stays behind
    settings_file.save(Settings(pad_slots=("sampler", *DEFAULT_SLOTS[1:6], "hot_cue", "key_shift")), settings)
    time.sleep(1.5)
    self.assertEqual(shown(bank=6), [[a, i] + [0] * 6] * 2)
    self.assertEqual(lit(), [0x15])


class PretendedPortsTest(unittest.TestCase):
    """The complete bridge in this process, all ports pretended: runs with Rekordbox open, touches no MIDI device."""

    def test_the_whole_bridge(self):
        from rekordjog500 import __main__ as program
        from rekordjog500.input_events import InputEvents
        from rekordjog500.winmm import Port

        lamps, main, own, devices, failed, started = {}, [], [], {}, [], threading.Event()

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
                return [Port(0, "RJ Test Hercules")]

            def input(self, _port, **options):
                devices["hercules"] = Hercules(**options)
                return devices["hercules"]

            def output(self, _port):
                return Lamps()

        class PretendedDevice(Plain):
            def __init__(self, name, feedback=None):
                self.feedback, self.sent = feedback, main if "PIONEER" in name else own
                devices[name] = type("Rekordbox", (), {"send": staticmethod(lambda packet: feedback(bytes(packet)))})

            def send(self, message):
                self.sent.append(tuple(message))

        with tempfile.TemporaryDirectory() as folder:
            settings = Path(folder) / "settings.json"
            settings_file.save(Settings(pad_slots=(*DEFAULT_SLOTS[:6], "beat_loop", "key_shift")), settings)
            log = Path(folder) / "latency.csv"
            arguments = [value for value in BRIDGE_ARGUMENTS
                         if value not in ("--pad-metadata-colors", "--browser-ring-beat", "--beatmatch-guide")]
            arguments[arguments.index("--latency-log") + 1] = str(log)

            def run():
                try:
                    program.main([*arguments, "--input", "RJ Test Hercules", "--controller-led-output", "RJ Test Hercules",
                                  "--settings-file", str(settings)])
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
                errors = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                try:
                    self.assertTrue(started.wait(10), (failed, output.getvalue(), errors.getvalue()))
                    time.sleep(.5)
                    self.assertEqual(failed, [])
                    walk(self, devices["hercules"], devices["PIONEER DDJ-SX"], devices["Inpulse 500 Bridge Rekordbox"],
                         lamps, main, own, settings)
                finally:
                    if "hercules" in devices:
                        devices["hercules"].error = "end of the test"
                    worker.join(10)
            self.assertEqual(failed, [])
            self.assertFalse(worker.is_alive())
            self.assertIn("end of the test", errors.getvalue())         # and no other error
            text = "".join(path.read_text(encoding="utf-8") for path in Path(folder).glob("latency*.csv"))
            self.assertIn("shows Hot Cue I-P", text)


@unittest.skipUnless(os.environ.get("REKORDJOG_TEST_VIRTUAL_MIDI") == "1", "needs the driver and a closed Rekordbox")
class BridgeTest(unittest.TestCase):
    def test_the_whole_bridge(self):
        # A process of its own, see test_jog_latency.py.
        child = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--bridge"], cwd=ROOT, timeout=90,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)


class BridgeScenario(unittest.TestCase):
    """The bridge as the user starts it, with a stand-in for the Hercules and for Rekordbox (run by BridgeTest only)."""

    NAME = "RJ Test Hercules"

    def runTest(self):
        from rekordjog500.virtualmidi import VirtualMidiDevice
        from rekordjog500.winmm import Midi

        midi, lamps, main, own = Midi(), {}, [], []

        def led(packet):
            if len(packet) == 3:
                lamps[packet[0], packet[1]] = packet[2]

        with tempfile.TemporaryDirectory() as folder, VirtualMidiDevice(self.NAME, led) as device:
            midi.wait_for_duplex_port(self.NAME)
            settings = Path(folder) / "settings.json"
            settings_file.save(Settings(pad_slots=(*DEFAULT_SLOTS[:6], "beat_loop", "key_shift")), settings)
            arguments = list(BRIDGE_ARGUMENTS)
            arguments[arguments.index("--latency-log") + 1] = str(Path(folder) / "latency.csv")
            with (Path(folder) / "out.txt").open("wb") as output:
                bridge = subprocess.Popen(
                    [sys.executable, "-u", "-B", "-m", "rekordjog500", *arguments, "--input", self.NAME,
                     "--controller-led-output", self.NAME, "--settings-file", str(settings), "--fenster"],
                    cwd=ROOT, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
            try:
                for _ in range(80):
                    text = (Path(folder) / "out.txt").read_text(encoding="utf-8", errors="replace")
                    if "BEREIT" in text or bridge.poll() is not None:
                        break
                    time.sleep(.25)
                self.assertIn("BEREIT", text)
                find = lambda way, name: next(p for p in midi.ports(way) if p.name == name)
                own_name = "Inpulse 500 Bridge Rekordbox"
                with midi.input(find("In", "PIONEER DDJ-SX"), observe_input=lambda at, m: main.append(m)), \
                        midi.input(find("In", own_name), observe_input=lambda at, m: own.append(m)), \
                        midi.output(find("Out", "PIONEER DDJ-SX")) as sx, midi.output(find("Out", own_name)) as rekordbox:

                    walk(self, device, sx, rekordbox, lamps, main, own, settings)
            finally:
                try:
                    bridge.communicate(b"STOP\n", 10)
                except subprocess.TimeoutExpired:
                    bridge.kill()
                    bridge.communicate()


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(loader.loadTestsFromTestCase(case)
                              for case in (CommandsTest, ScrollTest, LightsTest, PretendedPortsTest, BridgeTest))


if __name__ == "__main__":
    if "--bridge" in sys.argv:
        raise SystemExit(not unittest.TextTestRunner().run(BridgeScenario()).wasSuccessful())
    unittest.main()
