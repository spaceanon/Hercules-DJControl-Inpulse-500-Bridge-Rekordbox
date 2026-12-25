"""The real driver test, the list of the Setup tab, the mapping guide and the jog tab."""

import gc
import tempfile
import threading
import unittest
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from rekordjog500 import driver_check, einrichtung
from rekordjog500 import settings as settings_file
from rekordjog500.single_instance import single_instance
from rekordjog500.texte import set_language, t
from rekordjog500.virtualmidi import DriverMissing, VirtualMidiDevice
from tests.test_window import NO_AUTOSTART, SETUP_CHECKS, FakeBridge, make_root


class DriverCheckTest(unittest.TestCase):
    def test_a_running_bridge_is_not_disturbed(self):
        def run(*_args, **_kwargs):
            raise AssertionError("no test port next to a running bridge")

        self.assertTrue(driver_check.driver_works(run=run, running=lambda: True))

    def test_the_answer_of_the_test_process_counts(self):
        for code, good in ((0, True), (1, False)):
            run = lambda command, **kwargs: SimpleNamespace(returncode=code)
            self.assertEqual(driver_check.driver_works(run=run, running=lambda: False), good)

        def broken(*_args, **_kwargs):
            raise OSError("nothing")

        self.assertFalse(driver_check.driver_works(run=broken, running=lambda: False))

    def test_looking_for_a_bridge_creates_no_mutex(self):
        name = "Local\\RekordJogTestMutex"
        self.assertFalse(driver_check.bridge_running(name))
        with single_instance(name) as first:
            self.assertTrue(first)                       # the look before did not create it
            self.assertTrue(driver_check.bridge_running(name))
        self.assertFalse(driver_check.bridge_running(name))

    def test_the_test_port_has_its_own_short_name(self):
        name = driver_check.TEST_PORT.format(pid=4294967295)
        self.assertLessEqual(len(name), 31)

    def test_a_missing_driver_is_its_own_error_even_with_the_dll_there(self):
        import ctypes

        device = VirtualMidiDevice.__new__(VirtualMidiDevice)
        device.name, device.callback = "x", None

        def create(*_args):
            ctypes.set_last_error(3)                     # what Windows says without the driver
            return None

        device.create = create
        self.assertRaises(DriverMissing, device.__enter__)


class Window(unittest.TestCase):
    def setUp(self):
        gc.collect()         # windows of earlier tests go here, never in a background thread
        from rekordjog500 import fenster

        self.fenster = fenster
        self.root = make_root()
        self.addCleanup(self.root.destroy)
        self.addCleanup(set_language, "de")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.told, self.asked, self.opened, self.installs, self.copied = [], [], [], [], []
        self.answer = False
        self.rekordbox = False
        self.checks = list(SETUP_CHECKS)

    def start(self, language="de", **extra):
        path = self.folder / "settings.json"
        settings_file.save(settings_file.Settings(language=language, setup_seen=True), path)

        def installer():
            self.installs.append(1)
            return ("started", "setup.exe")

        extra.setdefault("setup_check", lambda: self.checks)
        return self.fenster.App(self.root, bridge_factory=FakeBridge, settings_path=path, start_status_thread=False,
                                autostart_api=NO_AUTOSTART, rekordbox_check=lambda: self.rekordbox,
                                inform=lambda title, text: self.told.append(text),
                                ask=lambda title, text: self.asked.append(text) or self.answer,
                                opener=self.opened.append, loopmidi_installer=installer,
                                copier=self.copied.append, driver_hint=lambda done: done(False), **extra)


class SetupListTest(Window):
    def rows(self, app, key):
        return app.setup_marks[key], app.setup_labels[key], app.setup_buttons[key]

    def test_five_lines_green_without_button_and_done_at_the_bottom(self):
        app = self.start()
        self.assertEqual(list(app.setup_marks), list(einrichtung.CHECK_KEYS))
        self.assertEqual(len(einrichtung.CHECK_KEYS), 5)
        for key in einrichtung.CHECK_KEYS:
            mark, _label, button = self.rows(app, key)
            self.assertEqual((mark.cget("text"), mark.cget("fg")), ("\u2714", self.fenster.GREEN), key)
            self.assertEqual(button.winfo_manager(), "grid" if key == "rekordbox" else "", key)     # choosing is always possible
        self.assertEqual(app.setup_summary.cget("text"), "Fertig, du kannst starten")
        self.assertFalse(hasattr(app, "step_var"))                     # nothing to select, no back and next

    def test_a_red_cross_has_exactly_its_own_button_and_no_done_line(self):
        checks = einrichtung.check_all(hercules=False, hercules_driver=False, driver=False, installs=[], mapping=False)
        app = self.start(setup_check=lambda: checks)
        for key, words in zip(einrichtung.CHECK_KEYS, ("Hercules-Treiber herunterladen", "loopMIDI installieren",
                                                       "Neu prüfen", "Auswählen …", "So geht’s")):
            mark, _label, button = self.rows(app, key)
            self.assertEqual((mark.cget("text"), mark.cget("fg")), ("\u2718", self.fenster.RED), key)
            self.assertEqual((button.winfo_manager(), button.cget("text")), ("grid", words))
        self.assertEqual(app.setup_summary.cget("text"), "")
        app.setup_buttons["hercules_driver"].invoke()
        self.assertIn("support.hercules.com", self.opened[-1])
        app.language_box.set("English")
        app.language_chosen()
        self.assertEqual(app.setup_labels["mapping"].cget("text"), "not in Rekordbox yet")
        self.assertEqual(app.setup_buttons["mapping"].cget("text"), "How to")

    def test_the_mapping_guide_opens_copies_the_path_and_follows_the_bridge(self):
        self.checks = [einrichtung.Check("mapping", "missing", "setup.mapping.missing")]
        app = self.start()
        self.assertEqual(app.mapping_guide.winfo_manager(), "")
        app.setup_buttons["mapping"].invoke()
        self.assertEqual(app.mapping_guide.winfo_manager(), "grid")
        self.assertTrue(app.guide_open.instate(["disabled"]))           # Rekordbox only after the bridge
        app.guide_start.invoke()
        self.assertEqual(app.guide_start_state.cget("text"), "warte auf „Brücke läuft“")
        app.take_line("@@BEREIT")
        self.assertEqual(app.guide_start_state.cget("text"), "✔ Brücke läuft")
        self.assertFalse(app.guide_open.instate(["disabled"]))
        app.copy_mapping_path()
        self.assertEqual([Path(p).name for p in self.copied], ["Inpulse 500 Bridge Rekordbox.midi.csv"])
        self.assertTrue(Path(self.copied[0]).is_file())
        self.checks = [einrichtung.Check("mapping", "ok", "setup.mapping.ok")]
        app.run_setup_check()
        self.assertEqual(app.setup_buttons["mapping"].winfo_manager(), "")
        self.assertEqual(app.mapping_guide.winfo_manager(), "grid")     # stays: the restart step is still to do
        app.toggle_guide()
        self.assertEqual(app.mapping_guide.winfo_manager(), "")

    def test_the_list_looks_again_by_itself_only_while_in_front_and_without_a_new_test_port(self):
        app = self.start()
        looked = []
        app.run_setup_check = lambda **kwargs: looked.append(kwargs)
        app.tabs.select(0)
        app.setup_checked_at = -100.
        app.setup_refresh_step()
        app.tabs.select(app.setup_tab)
        app.setup_refresh_step()
        self.assertEqual(looked, [{"auto": True}])

    def test_the_regular_round_skips_the_driver_test_once_it_was_fine(self):
        app = self.start()
        app.setup_check = None
        given = []
        app.setup_worker = lambda path_text, own, driver: given.append(driver)
        for known, auto in ((True, True), (False, True), (True, False)):
            app.driver_known, app.setup_busy = known, False
            app.run_setup_check(auto=auto)
        for thread in __import__("threading").enumerate():
            if thread.name == "setup":
                thread.join()
        self.assertEqual(given, [True, None, None])


class MappingSavedTest(unittest.TestCase):
    def test_only_the_complete_current_profile_counts(self):
        from rekordjog500.mapping_check import PROFILE_SOURCE

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / PROFILE_SOURCE.name
            self.assertIs(einrichtung.mapping_saved(folder), False)
            target.write_bytes(PROFILE_SOURCE.read_bytes())
            self.assertIs(einrichtung.mapping_saved(folder), True)
            lines = PROFILE_SOURCE.read_bytes().splitlines(keepends=True)
            target.write_bytes(b"".join(lines[:len(lines) // 2]))
            self.assertIs(einrichtung.mapping_saved(folder), False)


class HerculesGoneTest(Window):
    def test_the_status_says_disconnected_in_red_and_recovers(self):
        app = self.start()
        app.hercules = True
        for line, words, colour in (("@@BEREIT", "Verbunden", self.fenster.GREEN),
                                    ("@@GETRENNT", "Getrennt", self.fenster.RED),
                                    ("@@VERBUNDEN", "Verbunden", self.fenster.GREEN)):
            app.take_line(line)
            app.refresh_status()
            dot, label = app.dots[0], app.texts[0]
            self.assertIn(words, label.cget("text"))
            self.assertEqual(str(dot.cget("fg")), colour)
            lost = colour == self.fenster.RED
            self.assertEqual((app.banner.winfo_manager(), app.banner_dot.cget("fg") if lost else ""),
                             ("grid", self.fenster.RED) if lost else ("", ""))
            self.assertEqual("Hercules getrennt" in app.notice.cget("text"), lost)


def wait_probe(app):
    """The driver test runs beside the window; its answer comes with the next poll."""
    app.probe_done(app.probe_queue.get(timeout=10))


class BridgeWithoutDriverTest(Window):
    def test_a_failed_start_offers_loopmidi_instead_of_the_raw_error(self):
        app = self.start(driver_probe=lambda: False)
        self.checks = [einrichtung.Check("driver", "missing", "setup.driver.missing")]
        self.answer = True
        app.start()
        app.bridge_ended(1)
        wait_probe(app)
        self.assertEqual(self.told, [])
        self.assertIn("MIDI-Treiber fehlt", self.asked[0])
        for _ in range(100):
            app.poll()
            if self.installs:
                break
            self.root.after(20)
        self.assertEqual(self.installs, [1])

    def test_with_a_working_driver_the_usual_message_stays(self):
        app = self.start(driver_probe=lambda: True)
        app.start()
        app.bridge_ended(1)
        wait_probe(app)
        self.assertEqual((len(self.told), self.asked), (1, []))

    def test_the_window_does_not_wait_for_a_slow_driver_test(self):
        """Number 16 of the audit: up to 20 seconds of a frozen window."""
        go_on = threading.Event()
        app = self.start(driver_probe=lambda: go_on.wait(10))
        app.start()
        before = perf_counter()
        app.bridge_ended(1)
        app.poll()
        self.assertLess(perf_counter() - before, 2)
        self.assertEqual((self.told, self.asked, app.state), ([], [], "stopped"))
        go_on.set()
        wait_probe(app)
        self.assertEqual(len(self.told), 1)

    def test_a_new_start_meanwhile_makes_the_old_answer_worthless(self):
        app = self.start(driver_probe=lambda: False)
        app.start()
        FakeBridge.instances[-1].running = False
        app.bridge_ended(1)
        app.start()
        self.assertEqual(app.state, "starting")
        wait_probe(app)
        self.assertEqual((self.told, self.asked), ([], []))


class JogTabTest(Window):
    def test_names_and_each_slider_below_its_mode(self):
        for language, words in (("de", ("Spulen mit SHIFT + Oberseite", "Anschieben am Rand", "Stärke")),
                                ("en", ("Winding with SHIFT + platter top", "Nudge at the edge", "Strength"))):
            set_language(language)
            self.assertEqual((t("win.jog.title"), t("win.jog.bend.title"), t("win.jog.strength")), words)
        app = self.start()
        row = lambda widget: int(widget.master.grid_info()["row"])
        self.assertLess(row(app.scale), row(app.bend_scale))


if __name__ == "__main__":
    unittest.main()
