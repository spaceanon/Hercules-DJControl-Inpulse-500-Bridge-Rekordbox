"""Start with Windows, the icon next to the clock, waiting for the Hercules, one window at a time."""
import gc
import ctypes as C
import os
import queue
import tempfile
import threading
import unittest
from unittest import mock
import uuid
import winreg
from pathlib import Path
from types import SimpleNamespace

from rekordjog500 import autostart, settings as settings_file
from rekordjog500.single_instance import ShowSignal
from rekordjog500.system_status import RekordboxState
from rekordjog500.texte import set_language
from tests.test_window import SETUP_CHECKS, FakeBridge, make_root

TEST_KEY = r"Software\RekordJogTest\Run" + uuid.uuid4().hex[:8]


class RegistryTest(unittest.TestCase):
    def tearDown(self):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_KEY)
        except OSError:
            pass

    def values(self):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TEST_KEY) as handle:
                return [winreg.EnumValue(handle, index)[0] for index in range(winreg.QueryInfoKey(handle)[1])]
        except OSError:
            return []

    def test_set_and_remove_leave_nothing_behind(self):
        self.assertFalse(autostart.is_set(TEST_KEY))
        autostart.enable(TEST_KEY)
        self.assertTrue(autostart.is_set(TEST_KEY))
        self.assertEqual(self.values(), ["Inpulse 500 Bridge Rekordbox"])
        autostart.enable(TEST_KEY)                                   # twice is still one value
        self.assertEqual(self.values(), ["Inpulse 500 Bridge Rekordbox"])
        autostart.disable(TEST_KEY)
        self.assertFalse(autostart.is_set(TEST_KEY))
        self.assertEqual(self.values(), [])
        autostart.disable(TEST_KEY)                                  # removing again is fine
        autostart.disable(TEST_KEY + "Nope")                         # a key that never existed too

    def test_an_entry_of_another_folder_or_edition_does_not_count(self):
        """Number 23 of the audit: a moved folder showed a tick, but nothing started."""
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, TEST_KEY) as handle:
            winreg.SetValueEx(handle, autostart.VALUE_NAME, 0, winreg.REG_SZ, r'"C:\Old folder\Old.exe" --autostart')
        self.assertFalse(autostart.is_set(TEST_KEY))
        autostart.enable(TEST_KEY)
        self.assertTrue(autostart.is_set(TEST_KEY))
        self.assertEqual(self.values(), ["Inpulse 500 Bridge Rekordbox"])

    def old_entry(self):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, TEST_KEY) as handle:
            winreg.SetValueEx(handle, "RekordJog", 0, winreg.REG_SZ, r'"C:\Old folder\RekordJog.exe" --autostart')

    def test_an_entry_with_the_old_name_is_replaced_and_never_stays_beside_the_new_one(self):
        self.assertFalse(autostart.replace_old(TEST_KEY))            # nobody asked for a start with Windows
        self.assertEqual(self.values(), [])
        self.old_entry()
        self.assertTrue(autostart.replace_old(TEST_KEY))
        self.assertEqual(self.values(), [autostart.VALUE_NAME])
        self.assertTrue(autostart.is_set(TEST_KEY))                  # it starts this program, not the old one
        self.assertFalse(autostart.replace_old(TEST_KEY))
        for change, left in ((autostart.replace_old, [autostart.VALUE_NAME]), (autostart.enable, [autostart.VALUE_NAME]),
                             (autostart.disable, [])):
            self.old_entry()
            change(TEST_KEY)
            self.assertEqual(self.values(), left)

    def test_the_command_starts_the_window_without_console_and_marks_the_windows_start(self):
        text = autostart.command("C:/Python/python.exe", "C:/Pfad mit Leerzeichen/RekordJog")
        self.assertTrue(text.startswith('"'))
        self.assertIn('Fenster.pyw" --autostart', text)
        self.assertIn("Pfad mit Leerzeichen", text)
        self.assertEqual(autostart.RUN_KEY, r"Software\Microsoft\Windows\CurrentVersion\Run")   # per user, no administrator


class FakeTray:
    instances = []

    def __init__(self, on_command, labels, tip):
        self.on_command, self.labels, self.stopped, self.started = on_command, labels, False, False
        FakeTray.instances.append(self)

    def start(self):
        self.started = True
        return True

    def stop(self):
        self.stopped = True


class FakeAutostart:
    def __init__(self, on=False):
        self.on, self.calls, self.fail = on, [], False

    def is_set(self):
        return self.on

    def enable(self):
        if self.fail:
            raise OSError("kein Zugriff")
        self.on = True
        self.calls.append("on")

    def disable(self):
        self.on = False
        self.calls.append("off")


class Base(unittest.TestCase):
    def setUp(self):
        gc.collect()         # windows of earlier tests go here, never in a background thread
        from rekordjog500 import fenster

        environment = mock.patch.dict(os.environ, REKORDJOG_LANG="de")
        environment.start()
        self.addCleanup(environment.stop)
        set_language("de")
        self.addCleanup(set_language, "de")
        self.fenster = fenster
        FakeTray.instances = []
        FakeBridge.instances = []
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "RekordJog" / "settings.json"
        self.informed, self.fronted, self.running = [], [], False
        self.root = None

    def start(self, *, on=False, from_windows=False, signal=None):
        if self.root is not None:
            self.root.destroy()
        self.root = make_root()
        self.addCleanup(self.destroy)
        self.api = FakeAutostart(on)
        self.app = self.fenster.App(
            self.root, bridge_factory=FakeBridge, settings_path=self.path, start_status_thread=False,
            rekordbox_check=lambda: self.running, opener=lambda p: None, setup_check=lambda: SETUP_CHECKS,
            inform=lambda title, text: self.informed.append(title), ask=lambda *_: True,
            tray_factory=FakeTray, autostart_api=self.api, from_windows=from_windows, show_signal=signal,
            driver_hint=lambda done: done(False))
        self.app.show_window = lambda: self.fronted.append(1)
        return self.app

    def destroy(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def status(self, hercules, rekordbox_running=False):
        self.app.status_queue.put((hercules, RekordboxState(rekordbox_running, "7.2.14", True)))
        self.app.poll()


class WindowAutostartTest(Base):
    def test_default_is_off_and_there_is_no_icon(self):
        app = self.start()
        self.assertFalse(app.autostart_var.get())
        self.assertEqual(FakeTray.instances, [])
        self.assertIsNone(app.tray)

    def test_ticking_sets_the_entry_and_shows_the_icon_unticking_removes_both(self):
        app = self.start()
        app.autostart_var.set(True)
        app.autostart_ticked()
        self.assertEqual(self.api.calls, ["on"])
        self.assertIsNotNone(app.tray)
        self.assertTrue(settings_file.load(self.path)[0].autostart)
        app.autostart_var.set(False)
        app.autostart_ticked()
        self.assertEqual(self.api.calls, ["on", "off"])
        self.assertIsNone(app.tray)
        self.assertTrue(FakeTray.instances[0].stopped)
        self.assertFalse(settings_file.load(self.path)[0].autostart)

    def test_a_failing_change_is_reported_and_the_tick_goes_back(self):
        app = self.start()
        self.api.fail = True
        app.autostart_var.set(True)
        app.autostart_ticked()
        self.assertFalse(app.autostart_var.get())
        self.assertIsNone(app.tray)
        self.assertEqual(len(self.informed), 1)

    def test_the_entry_is_the_truth_at_start(self):
        app = self.start(on=True)
        self.assertTrue(app.autostart_var.get())
        self.assertIsNotNone(app.tray)

    def test_x_minimizes_to_the_icon_says_so_once_and_otherwise_closes(self):
        app = self.start(on=True)
        app.on_close()
        self.assertFalse(app.closing)
        self.assertEqual(self.informed, ["Inpulse 500 Bridge Rekordbox läuft weiter"])
        self.assertEqual(self.root.state(), "withdrawn")
        app.on_close()
        self.assertEqual(len(self.informed), 1)                       # only the first time
        self.assertFalse(app.closing)
        self.assertTrue(settings_file.load(self.path)[0].tray_hint_shown)
        app.handle_tray("quit")                                       # really ends, and takes the icon away
        self.assertTrue(app.closing)
        self.assertTrue(FakeTray.instances[0].stopped)

    def test_without_the_tick_x_closes_as_before(self):
        app = self.start()
        app.on_close()
        self.assertTrue(app.closing)
        self.assertEqual(self.informed, [])

    def test_menu_commands_open_start_stop_quit(self):
        app = self.start(on=True)
        tray = FakeTray.instances[0]
        for command in ("open", "start"):
            tray.on_command(command)
        app.poll()
        self.assertEqual(self.fronted, [1])
        self.assertEqual(len(FakeBridge.instances), 1)
        self.assertTrue(FakeBridge.instances[0].alive)
        tray.on_command("stop")
        app.poll()
        self.assertFalse(FakeBridge.instances[0].alive)
        self.assertEqual(tray.labels["quit"], "Beenden")


class PollTest(Base):
    def test_an_error_in_one_step_neither_stops_the_others_nor_the_next_round(self):
        app = self.start()
        said, planned = [], []

        def broken():
            raise ValueError("kaputt")

        broken.__name__ = "poll_tray"
        app.log_line = lambda text, *_: said.append(text)
        app.poll_tray = broken
        with mock.patch.object(app.root, "after", lambda *call: planned.append(call)):
            self.status("DJControl Inpulse 500")
            self.status("DJControl Inpulse 500")
        self.assertEqual(app.hercules, "DJControl Inpulse 500")                   # a later step still ran
        self.assertEqual(len([call for call in planned if call[1:] == (app.poll,)]), 2)
        self.assertEqual(len([text for text in said if "ValueError: kaputt" in text]), 1)       # named once

    def test_the_bridge_end_reaches_the_window_although_a_line_before_it_was_bad(self):
        app = self.start()
        ended = []
        app.bridge_ended = ended.append
        app.take_line = mock.Mock(side_effect=RuntimeError("Zeile"))
        app.lines.put("bad")
        app.lines.put((None, 1))
        app.poll()
        app.poll()
        self.assertEqual(ended, [1])


class WaitingTest(Base):
    def test_started_by_windows_waits_quietly_then_starts_when_the_hercules_is_there(self):
        app = self.start(on=True, from_windows=True)
        self.status(False)
        self.status(False)
        self.assertEqual(FakeBridge.instances, [])
        self.assertEqual(self.informed, [])                           # no error window
        self.assertEqual(app.log.get("1.0", "end").count("Waiting for the Hercules"), 1)
        self.status(True)
        self.assertEqual(len(FakeBridge.instances), 1)
        self.assertIn("Hercules detected", app.log.get("1.0", "end"))
        self.assertFalse(self.running)                                # Rekordbox is never opened by this

    def test_rekordbox_running_first_shows_the_known_hint_once_and_starts_nothing(self):
        self.start(on=True, from_windows=True)
        self.status(True, rekordbox_running=True)
        self.status(True, rekordbox_running=True)
        self.assertEqual(FakeBridge.instances, [])
        self.assertEqual(self.informed, ["Rekordbox ist noch offen"])
        self.assertEqual(self.fronted, [1])

    def test_a_normal_start_does_not_start_by_itself(self):
        self.start()
        self.status(True)
        self.assertEqual(FakeBridge.instances, [])

    def test_unplugged_and_plugged_in_again(self):
        app = self.start(on=True, from_windows=True)
        self.status(True)
        app.take_line("@@BEREIT")
        self.status(False)
        self.assertIn("The Hercules is gone", app.log.get("1.0", "end"))
        self.assertTrue(FakeBridge.instances[0].alive)                # the bridge is not touched
        FakeBridge.instances[0].running = False                       # it ends by itself
        app.bridge_ended(1)
        self.assertEqual(self.informed, [])                           # no error window under Windows start
        self.status(False)
        self.assertEqual(len(FakeBridge.instances), 1)
        self.status(True)
        self.assertEqual(len(FakeBridge.instances), 2)                # starts again by itself

    def test_a_bridge_that_never_gets_ready_is_not_restarted_for_ever(self):
        app = self.start(on=True, from_windows=True)
        for _ in range(3):
            self.status(True)
            FakeBridge.instances[-1].running = False
            started = len(FakeBridge.instances)
            go_on = threading.Event()
            app.driver_probe = lambda: go_on.wait(10)
            app.bridge_ended(1)
            self.status(True)                                         # still testing the driver: no new start
            self.assertEqual(len(FakeBridge.instances), started)
            go_on.set()
            app.probe_done(app.probe_queue.get(timeout=10))
        self.assertEqual(len(FakeBridge.instances), 3)
        self.assertEqual(self.informed, ["Die Brücke wurde beendet"])
        self.status(True)
        self.assertEqual(len(FakeBridge.instances), 3)

    def test_user_stop_is_respected(self):
        app = self.start(on=True, from_windows=True)
        self.status(True)
        app.take_line("@@BEREIT")
        app.stop()
        self.status(True)
        self.assertEqual(len(FakeBridge.instances), 1)


class OneWindowTest(Base):
    def test_a_second_start_rings_the_first_window_to_the_front(self):
        name = "Local\\RekordJogTest" + uuid.uuid4().hex
        first, second = ShowSignal(name), ShowSignal(name)
        try:
            self.assertFalse(first.rung())
            second.ring()
            self.assertTrue(first.rung())
            self.assertFalse(first.rung())                            # once per ring
        finally:
            first.close()
            second.close()

    def test_the_window_shows_itself_when_rung(self):
        rings = [True, False]
        signal = SimpleNamespace(rung=lambda: rings.pop(0) if rings else False)
        app = self.start(signal=signal)
        app.poll()
        self.assertEqual(self.fronted, [1])
        app.poll()
        self.assertEqual(self.fronted, [1])


class RealTrayTest(unittest.TestCase):
    def test_the_icon_can_be_created_used_and_removed(self):
        from rekordjog500.tray import WM_COMMAND, Tray

        commands = queue.Queue()
        tray = Tray(commands.put, {"open": "a", "start": "b", "stop": "c", "quit": "d"})
        if not tray.start():
            self.skipTest(f"no notification area here: {tray.error}")
        try:
            post = C.windll.user32.PostMessageW
            post.argtypes = (C.c_void_p, C.c_uint, C.c_size_t, C.c_ssize_t)
            for number, name in ((1, "open"), (2, "start"), (3, "stop"), (4, "quit")):
                post(tray.hwnd, WM_COMMAND, number, 0)
                self.assertEqual(commands.get(timeout=3), name)
        finally:
            tray.stop()
        self.assertIsNone(tray.hwnd)
        self.assertFalse(tray.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
