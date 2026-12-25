import gc
import os
import subprocess
import sys
import tempfile
import textwrap
import tkinter as tk
import os
import unittest
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

from rekordjog500 import settings as settings_file
from rekordjog500.bridge_process import BRIDGE_ARGUMENTS, ROOT, BridgeProcess, bridge_command
from rekordjog500.settings import DEFAULT_SETTINGS, Settings
from rekordjog500.single_instance import acquire, release
from rekordjog500.system_status import RekordboxState, hercules_connected, rekordbox_state
from rekordjog500.window_link import WindowLink, parse_event


def wait_for(condition, seconds=10.):
    end = monotonic() + seconds
    while monotonic() < end:
        if condition():
            return True
        sleep(.02)
    return condition()


class StartFileTest(unittest.TestCase):
    def test_window_starts_the_bridge_exactly_like_the_batch_file(self):
        text = (ROOT / "1 - REKORDJOG STARTEN.bat").read_text(encoding="ascii")
        line = next(item for item in text.splitlines() if "Start-RekordJog.bat" in item and item.startswith("call"))
        arguments = line.split('Start-RekordJog.bat"', 1)[1].split()
        self.assertEqual(tuple(arguments), BRIDGE_ARGUMENTS)
        self.assertEqual(bridge_command()[-1], "--fenster")
        self.assertEqual(tuple(bridge_command()[5:-1]), BRIDGE_ARGUMENTS)

    def test_window_batch_file_exists_and_the_old_one_is_untouched(self):
        text = (ROOT / "2 - START WINDOW.bat").read_text(encoding="ascii")
        self.assertIn("intern\\Fenster.pyw", text)
        self.assertIn("rekordjog500", (ROOT / "intern" / "Fenster.pyw").read_text(encoding="utf-8"))
        self.assertNotIn("taskkill", text.lower())


class WindowLinkTest(unittest.TestCase):
    def test_stop_line_calls_stop_once(self):
        stops = []
        stdin = iter(["noch nicht\n", "STOP\n", "danach\n"])
        link = WindowLink(lambda: stops.append(1), stdin=stdin, stdout=SimpleNamespace())
        link.read_commands()
        self.assertEqual(stops, [1])
        link.stop()
        self.assertEqual(stops, [1])

    def test_closed_pipe_stops_like_ctrl_c(self):
        stops = []
        WindowLink(lambda: stops.append(1), stdin=iter([]), stdout=SimpleNamespace()).read_commands()
        self.assertEqual(stops, [1])

    def test_unreadable_pipe_stops_too(self):
        def broken():
            raise OSError("Pipe weg")
            yield
        stops = []
        WindowLink(lambda: stops.append(1), stdin=broken(), stdout=SimpleNamespace()).read_commands()
        self.assertEqual(stops, [1])

    def test_events_are_written_by_their_own_thread_and_never_block(self):
        class Slow:
            def __init__(self):
                self.lines, self.release = [], Event()

            def write(self, text):
                self.release.wait(5)
                self.lines.append(text)

            def flush(self):
                pass

        out = Slow()
        link = WindowLink(lambda: None, stdin=iter([]), stdout=out)
        link.start()
        started = monotonic()
        for index in range(1000):
            link.event(f"MODUS 1 {index % 8}")           # a stuck window: the caller must not wait
        self.assertLess(monotonic() - started, 1.)
        out.release.set()
        self.assertTrue(wait_for(lambda: any("@@MODUS" in line for line in out.lines)))
        link.close()

    def test_parse_event(self):
        self.assertEqual(parse_event("@@MODUS 2 5"), ("MODUS", ["2", "5"]))
        self.assertEqual(parse_event("@@BEREIT"), ("BEREIT", []))
        self.assertIsNone(parse_event("normale Zeile"))
        self.assertIsNone(parse_event("@@"))


FAKE_BRIDGE = textwrap.dedent('''
    import sys, time
    sys.path.insert(0, {root!r})
    from rekordjog500.window_link import WindowLink
    marker = {marker!r}
    def on_stop():
        open(marker, "a").write("gestoppt\\n")
        time.sleep(.1)
        import os
        os._exit(0)
    link = WindowLink(on_stop)
    link.start()
    print("Bruecke startet", flush=True)
    link.event("BEREIT")
    link.event("MODUS 1 2")
    while True:
        time.sleep(.05)
''')

WINDOW_STUB = textwrap.dedent('''
    import subprocess, sys, time
    child = subprocess.Popen([sys.executable, {bridge!r}], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    print(child.pid, flush=True)
    time.sleep(60)
''')


class ProcessTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.marker = Path(self.directory.name) / "marker.txt"
        self.script = Path(self.directory.name) / "bridge.py"
        self.script.write_text(FAKE_BRIDGE.format(root=str(ROOT), marker=str(self.marker)), encoding="utf-8")

    def test_start_read_and_clean_stop(self):
        lines, exits = [], []
        bridge = BridgeProcess(lines.append, exits.append, command=[sys.executable, "-u", str(self.script)])
        bridge.start()
        self.addCleanup(bridge.stop, 3)
        self.assertTrue(wait_for(lambda: "@@MODUS 1 2" in lines))
        self.assertIn("Bruecke startet", lines)
        self.assertIn("@@BEREIT", lines)
        self.assertTrue(bridge.alive)
        self.assertTrue(bridge.stop(timeout=10))
        self.assertEqual(self.marker.read_text(), "gestoppt\n")
        self.assertTrue(wait_for(lambda: exits == [0]))
        self.assertFalse(bridge.alive)

    def test_bridge_that_does_not_answer_is_terminated(self):
        hang = Path(self.directory.name) / "hang.py"
        hang.write_text("import time\nprint('x', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
        bridge = BridgeProcess(lambda line: None, lambda code: None, command=[sys.executable, str(hang)])
        bridge.start()
        self.assertFalse(bridge.stop(timeout=.5))
        self.assertFalse(bridge.alive)

    def test_window_crash_ends_the_bridge(self):
        stub = Path(self.directory.name) / "stub.py"
        stub.write_text(WINDOW_STUB.format(bridge=str(self.script)), encoding="utf-8")
        window = subprocess.Popen([sys.executable, str(stub)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(window.kill)
        pid = int(window.stdout.readline())
        self.assertTrue(wait_for(lambda: not self.marker.exists() and pid_alive(pid)))
        window.kill()                                           # the window dies without any cleanup
        self.assertTrue(wait_for(lambda: self.marker.exists() and not pid_alive(pid), 15))


def pid_alive(pid):
    import ctypes
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


class SingleInstanceTest(unittest.TestCase):
    def test_second_holder_is_refused_until_the_first_leaves(self):
        name = f"Local\\RekordJogTest{os.getpid()}"
        first, was_first = acquire(name)
        self.assertTrue(was_first)
        second, again = acquire(name)
        self.assertFalse(again)
        release(second)
        release(first)
        third, free_again = acquire(name)
        self.assertTrue(free_again)
        release(third)

    def test_a_second_bridge_in_the_same_session_refuses_with_a_clear_message(self):
        from rekordjog500.__main__ import bridge_instance
        from rekordjog500.single_instance import BRIDGE_MUTEX

        args = SimpleNamespace(ddj_sx_jog_test=True, check=False, list=False, capture=None)
        handle, first = acquire(BRIDGE_MUTEX)
        self.assertTrue(first)
        try:
            with self.assertRaises(ValueError) as caught:
                with bridge_instance(args):
                    self.fail("must not run")
            self.assertIn("A bridge is already running", str(caught.exception))
        finally:
            release(handle)
        with bridge_instance(args):                      # free again afterwards
            pass

    def test_tools_that_are_no_bridge_ignore_the_lock(self):
        from rekordjog500.__main__ import bridge_instance
        from rekordjog500.single_instance import BRIDGE_MUTEX

        handle, _ = acquire(BRIDGE_MUTEX)
        try:
            with bridge_instance(SimpleNamespace(ddj_sx_jog_test=False, check=False, list=False, capture=None)):
                pass
            with bridge_instance(SimpleNamespace(ddj_sx_jog_test=True, check=False, list=True, capture=None)):
                pass
        finally:
            release(handle)


class StatusTest(unittest.TestCase):
    def test_hercules_listed_or_not(self):
        port = lambda name: SimpleNamespace(name=name)
        listed = SimpleNamespace(ports=lambda direction: [port("Microsoft GS Wavetable Synth"), port("DJControl Inpulse 500")])
        self.assertTrue(hercules_connected(listed))
        renamed = SimpleNamespace(ports=lambda direction: [port("2- DJControl Inpulse 500")])     # another USB socket
        self.assertTrue(hercules_connected(renamed))
        virtual_only = SimpleNamespace(ports=lambda direction: [port("Inpulse 500 Bridge Rekordbox")])
        self.assertFalse(hercules_connected(virtual_only))

    def test_rekordbox_versions(self):
        from rekordjog500.supported_builds import SUPPORTED_BUILDS, UnsupportedBuild

        def known(path):
            return SUPPORTED_BUILDS[0]

        def newer(path):
            raise UnsupportedBuild("7.3.0.0")

        def unreadable(path):
            raise UnsupportedBuild(None)

        self.assertEqual(rekordbox_state(Path("x"), identify=known), RekordboxState(True, "7.2.14", True))
        state = rekordbox_state(Path("x"), identify=newer)
        self.assertEqual((state.running, state.version, state.supported), (True, "7.3.0", False))
        self.assertIn("works without a few extras", state.notice)
        self.assertIn("Ring, Guide and the track-end warning are off", state.notice)
        self.assertEqual((rekordbox_state(Path("x"), identify=unreadable).version, ), (None,))


def make_root():
    try:
        root = tk.Tk()
    except tk.TclError:
        raise unittest.SkipTest("keine Bildschirmausgabe fuer tkinter")
    root.withdraw()
    return root


from rekordjog500.einrichtung import Check

SETUP_CHECKS = [Check("hercules_driver", "ok", "setup.hercules_driver.ok"), Check("hercules", "ok", "setup.hercules.ok"), Check("driver", "ok", "setup.driver.ok"),
                Check("rekordbox", "ok", "setup.rekordbox.ok", (("version", "7.2.14"),)),
                Check("mapping", "ok", "setup.mapping.ok")]


NO_AUTOSTART = SimpleNamespace(is_set=lambda: False, enable=lambda: None, disable=lambda: None)


class FakeBridge:
    instances = []

    def __init__(self, on_line, on_exit):
        self.on_line, self.on_exit = on_line, on_exit
        self.running = False
        self.stops = 0
        FakeBridge.instances.append(self)

    @property
    def alive(self):
        return self.running

    def start(self):
        self.running = True

    def request_stop(self):
        self.stops += 1
        self.running = False
        self.on_exit(0)

    def stop(self, timeout=0):
        self.request_stop()
        return True


class WindowTest(unittest.TestCase):
    def setUp(self):
        gc.collect()         # windows of earlier tests go here, never in a background thread
        from rekordjog500 import fenster

        from rekordjog500.texte import set_language

        os.environ["REKORDJOG_LANG"] = "de"
        set_language("de")
        self.addCleanup(set_language, "de")
        FakeBridge.instances = []
        self.fenster = fenster
        self.root = make_root()
        self.addCleanup(self.destroy_root)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "RekordJog" / "settings.json"
        self.asked, self.informed, self.opened = [], [], []
        self.answer = True
        self.rekordbox_open = False
        self.app = fenster.App(
            self.root, bridge_factory=FakeBridge, settings_path=self.path, start_status_thread=False,
            ask=lambda title, text: self.asked.append(title) or self.answer,
            inform=lambda title, text: self.informed.append((title, text)),
            rekordbox_check=lambda: self.rekordbox_open, opener=self.opened.append,
            setup_check=lambda: SETUP_CHECKS, autostart_api=NO_AUTOSTART, driver_hint=lambda done: done(False))

    def test_the_error_report_is_made_in_a_thread_and_shown(self):
        import time as clock

        made, shown = [], []

        def maker(version, **options):
            made.append((version, options))
            if len(made) == 2:
                raise OSError("disk full")
            return Path("Desktop") / "report.zip"

        self.app.report_maker, self.app.report_shower = maker, shown.append
        for count in (1, 2):
            self.app.report_button.invoke()
            self.assertEqual(str(self.app.report_button["state"]), "disabled")
            end = clock.monotonic() + 5
            while str(self.app.report_button["state"]) == "disabled" and clock.monotonic() < end:
                self.app.poll()
                clock.sleep(.01)
            self.assertEqual(len(made), count)
            self.assertEqual(str(self.app.report_button["state"]), "normal")
        self.assertEqual(shown, [Path("Desktop") / "report.zip"])
        self.assertEqual((made[0][0], made[0][1]["settings_path"]), (self.fenster.VERSION, self.path))
        self.assertEqual(len(self.informed), 1)
        self.assertEqual(self.app.report_button["text"], "Fehlerbericht erstellen")

    def test_the_window_starts_in_english_without_a_saved_language_and_keeps_a_saved_choice(self):
        import json
        from rekordjog500.texte import language

        saved_env = os.environ.pop("REKORDJOG_LANG", None)
        self.addCleanup(lambda: os.environ.__setitem__("REKORDJOG_LANG", saved_env or "de"))
        for saved, expected in ((None, "en"), ("de", "de"), ("en", "en")):
            folder = Path(self.directory.name) / f"lang-{saved}"
            path = folder / "RekordJog" / "settings.json"
            if saved is not None:
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"version": 1, "language": saved}), encoding="utf-8")
            root = make_root()
            self.addCleanup(root.destroy)
            app = self.fenster.App(root, bridge_factory=FakeBridge, settings_path=path, start_status_thread=False,
                                   rekordbox_check=lambda: False, setup_check=lambda: SETUP_CHECKS,
                                   autostart_api=NO_AUTOSTART)
            self.assertEqual(language(), expected, saved)
            app.stop_status.set()

    def destroy_root(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass                                    # the window closed itself in the test

    def pump(self):
        self.root.update()
        self.app.poll()
        self.root.update()

    def test_start_with_rekordbox_open_explains_and_ends_nothing(self):
        self.rekordbox_open = True
        self.app.start()
        self.assertEqual(FakeBridge.instances, [])
        self.assertIn("Es wurde nichts beendet", self.informed[0][1])
        self.assertIn("schließen", self.informed[0][1])

    def test_start_then_ready_event_shows_running(self):
        self.app.start()
        self.assertEqual(self.app.state, "starting")
        FakeBridge.instances[0].on_line("@@BEREIT")
        self.pump()
        self.assertEqual(self.app.state, "running")
        self.assertEqual(self.app.texts[1].cget("text"), "Läuft")
        self.assertEqual((self.app.run_button.cget("text"), self.app.run_button.instate(["!disabled"])), ("Stopp", True))

    def test_second_start_while_running_does_nothing(self):
        self.app.start()
        self.app.start()
        self.assertEqual(len(FakeBridge.instances), 1)

    def test_stop_asks_while_rekordbox_runs(self):
        self.app.start()
        self.app.rekordbox = RekordboxState(True, "7.2.14", True)
        self.answer = False
        self.app.stop()
        self.assertEqual(self.asked, ["Rekordbox läuft noch"])
        self.assertEqual(FakeBridge.instances[0].stops, 0)
        self.answer = True
        self.app.stop()
        self.assertEqual(FakeBridge.instances[0].stops, 1)
        self.pump()
        self.assertEqual(self.app.state, "stopped")
        self.assertEqual(self.informed, [])                       # a stop by the user is no error message

    def test_stop_without_rekordbox_does_not_ask(self):
        self.app.start()
        self.app.stop()
        self.assertEqual(self.asked, [])
        self.assertEqual(FakeBridge.instances[0].stops, 1)

    def test_closing_the_window_stops_the_bridge_and_asks_when_rekordbox_runs(self):
        self.app.start()
        self.app.rekordbox = RekordboxState(True, "7.2.14", True)
        self.answer = False
        self.app.on_close()
        self.assertEqual(self.asked, ["Rekordbox läuft noch"])
        self.assertTrue(FakeBridge.instances[0].alive)
        self.assertFalse(self.app.closing)
        self.answer = True
        self.app.on_close()
        self.assertEqual(FakeBridge.instances[0].stops, 1)
        self.assertTrue(self.app.closing)
        self.assertFalse(FakeBridge.instances[0].alive)
        self.app.stop_status.set()

    def test_unexpected_end_is_reported_with_the_last_message(self):
        self.app.start()
        bridge = FakeBridge.instances[0]
        bridge.on_line("Hercules nicht gefunden")
        bridge.running = False
        bridge.on_exit(1)
        self.pump()
        self.assertEqual(self.app.state, "stopped")
        self.assertIn("Hercules nicht gefunden", self.informed[-1][1])

    def test_mode_key_event_highlights_its_place_briefly(self):
        self.app.start()
        FakeBridge.instances[0].on_line("@@MODUS 1 6")
        self.pump()
        self.assertTrue(self.app.slot_boxes[6].cget("marked"))
        self.assertFalse(self.app.slot_boxes[5].cget("marked"))
        self.app.unhighlight(6)
        self.assertFalse(self.app.slot_boxes[6].cget("marked"))

    def test_events_are_not_shown_in_the_log_but_normal_lines_are(self):
        self.app.start()
        FakeBridge.instances[0].on_line("@@MODUS 1 1")
        FakeBridge.instances[0].on_line("Pad-Belegung uebernommen")
        self.pump()
        text = self.app.log.get("1.0", "end")
        self.assertIn("Pad-Belegung uebernommen", text)
        self.assertNotIn("@@", text)

    def test_a_changed_pad_group_is_saved_at_once(self):
        self.assertEqual(self.app.current_pads(), DEFAULT_SETTINGS.pad_slots)
        self.app.slot_boxes[0].set("Sampler")
        self.app.pads_changed()
        self.assertEqual(settings_file.load(self.path)[0].pad_slots[0], "sampler")
        self.assertIn("Als Kopie gespeichert", self.app.saved_note.cget("text"))      # Standard itself is fixed
        for name in ("pads_save", "save_pads", "pads_default", "pads_flx4"):
            self.assertFalse(hasattr(self.app, name), name)

    def test_no_group_is_marked_as_untested_and_velocity_sampler_is_gone(self):
        texts = self.fenster.group_texts()
        self.assertIn("Active Censor", texts)               # confirmed on the device on 24.12.2026
        self.assertFalse([text for text in (*texts, *self.fenster.t("win.pages.scroll").split()) if "(" in text])
        self.assertIn("Beat Loop 1", texts)
        self.assertIn("Beat Loop 2", texts)
        self.assertFalse([text for text in texts if "Velocity" in text])

    def test_running_rekordbox_with_the_bridge_off_shows_the_order_below_the_dot(self):
        self.app.rekordbox = RekordboxState(True, "7.2.14", True)
        self.app.refresh_status()
        self.assertEqual(self.app.notice.cget("text"),
                         "Rekordbox schließen, dann Start drücken, dann Rekordbox wieder öffnen.")
        self.assertEqual(self.app.dots[2].cget("fg"), self.fenster.ORANGE)
        self.assertTrue(self.app.notice.winfo_manager())
        self.app.start()
        self.pump()
        self.assertNotIn("Rekordbox schließen", self.app.notice.cget("text"))
        self.app.rekordbox = RekordboxState(False)
        self.app.state = "stopped"
        self.app.refresh_status()
        self.assertEqual(self.app.notice.cget("text"), "")

    def test_missing_new_mapping_is_explained_while_running(self):
        self.app.start()
        self.app.take_line("@@PROFIL")
        self.app.take_line("@@BEREIT")
        self.assertIn("neu importieren", self.app.notice.cget("text"))
        self.app.bridge_ended(0)
        self.assertNotIn("neu importieren", self.app.notice.cget("text"))

    def test_saving_one_tab_keeps_the_other_saved_value(self):
        settings_file.save(Settings(search_percent=60), self.path)
        self.app.load_settings_into_fields()
        self.app.slot_boxes[1].set("Slicer")
        self.app.pads_changed()
        saved = settings_file.load(self.path)[0]
        self.assertEqual((saved.pad_slots[1], saved.search_percent), ("slicer", 60))
        self.app.percent.set(130)
        self.app.jog_changed()
        self.app.save_jog()
        saved = settings_file.load(self.path)[0]
        self.assertEqual((saved.pad_slots[1], saved.search_percent), ("slicer", 130))

    def test_percent_limits_and_default(self):
        self.assertEqual((self.app.scale.cget("from"), self.app.scale.cget("to")), (25.0, 200.0))
        self.assertEqual(self.app.percent.get(), 100)

    def test_damaged_settings_file_gives_defaults_and_a_log_line(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)       # the first start already wrote the file
        self.path.write_text("{kaputt", encoding="utf-8")
        self.app.load_settings_into_fields()
        self.assertEqual(self.app.current_pads(), DEFAULT_SETTINGS.pad_slots)
        self.assertIn("damaged", self.app.log.get("1.0", "end"))

    def test_unsupported_version_shows_what_is_off(self):
        self.app.hercules = True
        self.app.rekordbox = RekordboxState(True, "7.3.0", False, "Rekordbox 7.3.0 ist noch nicht angepasst. "
                                            "Ring, Guide und Trackende-Warnung sind aus, alles andere laeuft.")
        self.app.state = "running"
        self.app.refresh_status()
        self.assertIn("7.3.0", self.app.texts[2].cget("text"))
        self.assertIn("Du kannst diese Version normal benutzen", self.app.notice.cget("text"))
        self.assertIn("sind aus: Browser-Ring im Takt, Beatmatch Guide, Trackende-Warnung", self.app.notice.cget("text"))
        self.assertEqual(self.app.dots[2].cget("fg"), self.app.dots[1].cget("fg"))         # connected like any other
        self.app.state = "stopped"
        self.app.refresh_status()
        self.assertIn("Rekordbox schließen, dann Start drücken", self.app.notice.cget("text"))

    def test_guide_and_log_folder_buttons(self):
        self.app.open_guide()
        self.assertEqual(self.opened, [str(ROOT / "ANLEITUNG.html")])

    @unittest.skipUnless(os.environ.get("REKORDJOG_TEST_FOREGROUND") == "1",
                         "needs the foreground (the window really comes forward): only with REKORDJOG_TEST_FOREGROUND=1")
    def test_window_is_brought_back_from_minimized(self):
        self.root.update()
        self.root.iconify()
        self.root.update()
        self.assertEqual(self.root.state(), "iconic")
        self.fenster.bring_to_front(self.root)
        self.root.update()
        self.assertEqual(self.root.state(), "normal")

    def test_labels_and_texts(self):
        self.assertEqual(self.root.title(), "Inpulse 500 Bridge Rekordbox")
        self.assertIn("Inoffizielles Projekt, nicht von Hercules oder AlphaTheta/Pioneer DJ",
                      [widget.cget("text") for widget, _option, key in self.app.texts_of if key == "unofficial.short"])
        self.assertIn(self.fenster.VERSION, self.app.version_label.cget("text"))
        self.assertEqual([self.app.tabs.tab(tab, "text") for tab in self.app.tabs.tabs()],
                         ["Pads", "Jogwheel", "Einrichtung", "Protokoll"])


class ComeToTheFrontTest(unittest.TestCase):
    """24.12.2026, 07:41: the window stayed blank. A tapped ALT key had opened its menu mode before it was drawn."""

    def test_no_key_is_ever_pressed(self):
        from unittest import mock

        from rekordjog500 import fenster

        root = mock.Mock()
        with mock.patch.object(fenster.ctypes, "windll") as windll:
            fenster.bring_to_front(root)
        used = {call[0].split(".")[-1] for call in windll.user32.mock_calls}
        self.assertIn("SetForegroundWindow", used)
        self.assertFalse(used & {"keybd_event", "SendInput"})
        windll.user32.mouse_event.assert_called_once_with(0, 0, 0, 0, 0)        # no move, no button
        for path in sorted((Path(fenster.__file__).parent).glob("*.py")):
            self.assertNotIn("keybd_event", path.read_text(encoding="utf-8"), path.name)


if __name__ == "__main__":
    unittest.main()
