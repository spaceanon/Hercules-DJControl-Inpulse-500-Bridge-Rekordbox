"""The port test program: three results, nothing sent to Rekordbox, ports closed again, no run without Rekordbox."""
import tempfile
import unittest
from pathlib import Path

from rekordjog500 import anschluss_test
from rekordjog500.definitions import DDJ_SX_PORT, HERCULES_PORT
from rekordjog500.texte import set_language


class FakeDevice:
    created = []
    answers = {}

    def __init__(self, name, feedback):
        self.name, self.feedback, self.entered, self.closed, self.sent = name, feedback, False, False, []
        FakeDevice.created.append(self)

    def __enter__(self):
        self.entered = True
        for data in FakeDevice.answers.get(self.name, ()):
            self.feedback(data)
        return self

    def __exit__(self, *_):
        self.closed = True

    def send(self, message):
        self.sent.append(message)


class Clock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class AnschlussTest(unittest.TestCase):
    def setUp(self):
        set_language("de")
        self.addCleanup(set_language, "de")
        FakeDevice.created, FakeDevice.answers = [], {}
        self.out, self.clock = [], Clock()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def run_test(self, running=True, free=True):
        return anschluss_test.run(60, device_factory=FakeDevice, rekordbox_running=lambda: running, out=self.out.append,
                                  clock=self.clock, sleep=self.clock.sleep, bridge_free=lambda: free,
                                  log_path=Path(self.directory.name) / "log.txt")

    def text(self):
        return "\n".join(self.out)

    def test_detected_partly_not_detected(self):
        FakeDevice.answers = {DDJ_SX_PORT: [b"\x90\x01\x7f"], HERCULES_PORT: [b"\x9c\x00\x7f"]}
        self.assertEqual(self.run_test(), 0)
        self.assertIn("RESULT: detected.", self.text())
        FakeDevice.created.clear()
        self.out.clear()
        FakeDevice.answers = {HERCULES_PORT: [b"\x9c\x00\x7f"]}
        self.run_test()
        self.assertIn("partly detected", self.text())
        self.assertIn(HERCULES_PORT, self.text().split("partly")[1])
        self.out.clear()
        FakeDevice.answers = {}
        self.run_test()
        self.assertIn("not detected", self.text())
        self.assertIn("MIDI window", self.text())

    def test_it_creates_exactly_the_two_ports_sends_nothing_and_closes_them(self):
        self.run_test()
        self.assertEqual([d.name for d in FakeDevice.created], [DDJ_SX_PORT, HERCULES_PORT])
        self.assertTrue(all(d.entered and d.closed and d.sent == [] for d in FakeDevice.created))
        self.assertGreaterEqual(self.clock.now, 60)                      # the full minute
        self.assertTrue((Path(self.directory.name) / "log.txt").is_file())

    def test_without_rekordbox_or_with_a_bridge_nothing_is_created(self):
        self.assertEqual(self.run_test(running=False), 1)
        self.assertIn("Rekordbox is not running", self.text())
        self.assertEqual(self.run_test(free=False), 1)
        self.assertIn("A bridge is already running", self.text())
        self.assertEqual(FakeDevice.created, [])

    def test_a_missing_driver_is_explained(self):
        def broken(name, feedback):
            raise OSError("teVirtualMIDI-SDK-DLL fehlt oder ist inkompatibel.")

        code = anschluss_test.run(1, device_factory=broken, rekordbox_running=lambda: True, out=self.out.append,
                                  bridge_free=lambda: True, clock=self.clock, sleep=self.clock.sleep)
        self.assertEqual(code, 1)
        self.assertIn("driver", self.text())

    def test_english_and_the_files_exist(self):
        set_language("en")
        FakeDevice.answers = {}
        self.run_test()
        self.assertIn("RESULT: not detected", self.text())
        root = Path(__file__).resolve().parent.parent
        self.assertTrue((root / "intern" / "Anschluss-Test.bat").is_file())
        doc = (root / "docs" / "ANSCHLUSS_TEST.md").read_text(encoding="utf-8")
        self.assertIn("# Port test", doc)
        self.assertNotRegex(doc, "[äöüß]")

    def test_the_normal_bridge_check_is_untouched(self):
        main = (Path(__file__).resolve().parent.parent / "rekordjog500" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn('t("br.err.rb_running")', main)


if __name__ == "__main__":
    unittest.main()
