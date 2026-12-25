import gc
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from rekordjog500 import loopmidi

PAGE = ('<html><a href="/wp-content/uploads/2020/01/loopMIDISetup_1_0_16_27.zip">Download</a>'
        '<a href="https://evil.example/loopMIDISetup.exe">other</a><a href="http://www.tobias-erichsen.de/x/loopMIDISetup.exe">plain</a>'
        '<a href="/donate.html">Donate</a></html>')
EXE = b"MZ" + b"\x00" * 100


def zipped(name="loopMIDISetup_1_0_16_27.exe", data=EXE):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(name, data)
    return stream.getvalue()


class Answer(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def web(pages):
    """A replacement for urlopen: {url: bytes or Exception}; records what was asked."""
    asked = []

    def opener(request, timeout=None):
        asked.append((request.full_url, request.get_header("User-agent")))
        answer = pages[request.full_url]
        if isinstance(answer, Exception):
            raise answer
        return Answer(answer, request.full_url)

    opener.asked = asked
    return opener


ZIP_URL = "https://www.tobias-erichsen.de/wp-content/uploads/2020/01/loopMIDISetup_1_0_16_27.zip"


class LinkTest(unittest.TestCase):
    def test_only_an_https_setup_link_on_the_official_host_counts(self):
        self.assertEqual(loopmidi.find_installer_link(PAGE), ZIP_URL)
        self.assertIsNone(loopmidi.find_installer_link('<a href="https://evil.example/loopMIDISetup.exe">x</a>'))
        self.assertIsNone(loopmidi.find_installer_link('<a href="http://www.tobias-erichsen.de/loopMIDISetup.exe">x</a>'))
        self.assertIsNone(loopmidi.find_installer_link('<a href="https://tobias-erichsen.de.evil.example/loopMIDISetup.exe">x</a>'))
        self.assertIsNone(loopmidi.find_installer_link("<html>no link</html>"))
        self.assertIsNone(loopmidi.find_installer_link(None))

    def test_exe_is_preferred_to_zip(self):
        html = ('<a href="/a/loopMIDISetup_1.zip">z</a><a href="/a/loopMIDISetup_1.exe">e</a>')
        self.assertTrue(loopmidi.find_installer_link(html).endswith(".exe"))

    def test_the_official_page_is_the_one_from_the_brief(self):
        self.assertEqual(loopmidi.OFFICIAL_PAGE, "https://www.tobias-erichsen.de/software/loopmidi.html")


class DownloadTest(unittest.TestCase):
    def run_install(self, pages):
        started, opened = [], []
        with tempfile.TemporaryDirectory() as folder:
            opener = web(pages)
            result = loopmidi.install(opener=opener, start=started.append, open_page=opened.append, folder=folder)
            content = Path(result[1]).read_bytes() if result[0] == "started" else None
        return result, started, opened, opener, content

    def test_page_then_zip_then_installer_is_started_and_the_browser_stays_closed(self):
        result, started, opened, opener, content = self.run_install(
            {loopmidi.OFFICIAL_PAGE: PAGE.encode(), ZIP_URL: zipped()})
        self.assertEqual(result[0], "started")
        self.assertEqual(len(started), 1)
        self.assertTrue(started[0].endswith("loopMIDISetup.exe"))
        self.assertEqual(content, EXE)
        self.assertEqual(opened, [])
        self.assertEqual([url for url, _agent in opener.asked], [loopmidi.OFFICIAL_PAGE, ZIP_URL])
        self.assertEqual({agent for _url, agent in opener.asked}, {"Inpulse 500 Bridge Rekordbox"})       # nothing personal in the request

    def test_no_internet_opens_the_official_page(self):
        result, started, opened, _o, _c = self.run_install({loopmidi.OFFICIAL_PAGE: OSError("no internet")})
        self.assertEqual(result, ("page", "OSError"))
        self.assertEqual((started, opened), ([], [loopmidi.OFFICIAL_PAGE]))

    def test_a_changed_page_without_a_link_opens_the_official_page(self):
        result, started, opened, _o, _c = self.run_install({loopmidi.OFFICIAL_PAGE: b"<html>moved</html>"})
        self.assertEqual(result, ("page", "no setup link on the page"))
        self.assertEqual((started, opened), ([], [loopmidi.OFFICIAL_PAGE]))

    def test_something_that_is_no_installer_is_never_started(self):
        for data in (b"<html>error page</html>", zipped(data=b"not a program"), zipped(name="readme.txt"), b"PK broken"):
            result, started, opened, _o, _c = self.run_install({loopmidi.OFFICIAL_PAGE: PAGE.encode(), ZIP_URL: data})
            self.assertEqual(result[0], "page", data[:20])
            self.assertEqual((started, opened), ([], [loopmidi.OFFICIAL_PAGE]))

    def test_a_redirect_away_from_the_official_host_is_refused(self):
        class Redirected(Answer):
            pass

        def opener(request, timeout=None):
            if request.full_url == loopmidi.OFFICIAL_PAGE:
                return Answer(PAGE.encode(), request.full_url)
            return Redirected(zipped(), "https://evil.example/loopMIDISetup.zip")

        started, opened = [], []
        with tempfile.TemporaryDirectory() as folder:
            result = loopmidi.install(opener=opener, start=started.append, open_page=opened.append, folder=folder)
        self.assertEqual(result, ("page", "redirected away from tobias-erichsen.de"))
        self.assertEqual(started, [])

    def test_a_failing_start_also_falls_back_to_the_page(self):
        def refuse(_path):
            raise OSError("canceled")

        opened = []
        with tempfile.TemporaryDirectory() as folder:
            result = loopmidi.install(opener=web({loopmidi.OFFICIAL_PAGE: PAGE.encode(), ZIP_URL: zipped()}),
                                      start=refuse, open_page=opened.append, folder=folder)
        self.assertEqual(result[0], "page")
        self.assertEqual(opened, [loopmidi.OFFICIAL_PAGE])


class DriverWindowTest(unittest.TestCase):
    """The window: a clear note with the button when the driver is missing, install, look again, green."""

    def setUp(self):
        gc.collect()         # windows of earlier tests go here, never in a background thread
        from rekordjog500.einrichtung import Check
        from rekordjog500.texte import set_language
        from tests.test_window import SETUP_CHECKS, make_root
        self.Check = Check
        self.good = SETUP_CHECKS
        self.missing = [Check("driver", "missing", "setup.driver.missing") if check.key == "driver" else check
                        for check in SETUP_CHECKS]
        self.checks = self.missing
        self.root = make_root()
        self.addCleanup(self.root.destroy)
        self.addCleanup(set_language, "de")
        self.calls = []
        self.answer = ("started", Path("loopMIDISetup.exe"))
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def make(self, language="en"):
        from rekordjog500 import fenster
        from rekordjog500.settings import Settings
        from rekordjog500 import settings as settings_file
        from tests.test_window import NO_AUTOSTART, FakeBridge
        path = Path(self.folder.name) / "settings.json"
        settings_file.save(Settings(language=language), path)

        def installer():
            self.calls.append("install")
            return self.answer

        self.app = fenster.App(self.root, bridge_factory=FakeBridge, settings_path=path, start_status_thread=False,
                               setup_check=lambda: self.checks, autostart_api=NO_AUTOSTART,
                               rekordbox_check=lambda: False, loopmidi_installer=installer)
        return self.app

    def settle(self, app):
        import time
        for _ in range(100):
            app.poll()
            if not app.loopmidi_queue.empty() or app.driver_state != "working":
                break
            time.sleep(.02)
        app.poll()

    def test_missing_driver_shows_the_note_and_the_buttons_in_both_languages(self):
        for language, word in (("en", "virtual MIDI driver is missing"), ("de", "virtuelle MIDI-Treiber fehlt")):
            app = self.make(language)
            self.assertEqual(app.driver_state, "missing")
            self.assertIn(word, app.notice.cget("text"))
            self.assertIn("loopMIDI", app.notice.cget("text"))
            self.assertTrue(app.driver_button.winfo_manager())
            self.assertEqual(app.driver_button.cget("text"), "Install loopMIDI" if language == "en" else "loopMIDI installieren")
            self.assertTrue(app.setup_driver_button.winfo_manager())
            self.assertIn("port" if language == "en" else "Port", app.notice.cget("text"))   # no port needed in loopMIDI
            self.root.update_idletasks()

    def test_with_the_driver_there_is_no_note_and_no_button(self):
        self.checks = self.good
        app = self.make()
        self.assertIsNone(app.driver_state)
        self.assertNotIn("driver is missing", app.notice.cget("text"))
        self.assertFalse(app.driver_button.winfo_manager())
        self.assertFalse(app.setup_driver_button.winfo_manager())

    def test_install_then_the_window_finds_the_driver_and_turns_green(self):
        app = self.make()
        app.install_loopmidi()
        self.assertEqual(app.driver_state, "working")
        self.settle(app)
        self.assertEqual((self.calls, app.driver_state), (["install"], "started"))
        self.assertIn("installer is running", app.notice.cget("text"))
        self.assertTrue(any("installer started" in line for line in app.log.get("1.0", "end").splitlines()))
        self.checks = self.good                            # the user finished the installation
        app.setup_checked_at = 0.
        app.poll()
        self.assertIsNone(app.driver_state)
        self.assertEqual(app.setup_marks["driver"].cget("text"), "\u2714")
        self.assertIn("virtual MIDI driver was found", app.log.get("1.0", "end"))
        self.assertFalse(app.driver_button.winfo_manager())

    def test_a_failed_download_names_the_reason_and_keeps_looking(self):
        self.answer = ("page", "OSError")
        app = self.make()
        app.install_loopmidi()
        self.settle(app)
        self.assertEqual(app.driver_state, "page")
        self.assertIn("(OSError)", app.notice.cget("text"))
        self.assertIn("official loopMIDI page was opened", app.notice.cget("text"))
        self.assertTrue(app.driver_button.winfo_manager())          # one more try is possible
        self.checks = self.good
        app.setup_checked_at = 0.
        app.poll()
        self.assertIsNone(app.driver_state)

    def test_a_second_click_while_working_does_nothing(self):
        app = self.make()
        app.driver_state = "working"
        app.install_loopmidi()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
