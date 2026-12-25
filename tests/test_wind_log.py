import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rekordjog500 import settings as settings_file
from rekordjog500.__main__ import WindLog
from rekordjog500.settings import DEFAULT_SETTINGS
from tests.test_search_speed import translator


class WindLogTest(unittest.TestCase):
    def test_positions_are_logged_only_while_and_shortly_after_winding(self):
        t = translator()
        rows = []
        source = SimpleNamespace(state=lambda index, now: SimpleNamespace(position_s=12.5, length_s=300.))
        log = WindLog(t, source, SimpleNamespace(mark=lambda stage, **k: rows.append((stage, k["detail"]))))
        log.sample(1.)
        self.assertEqual(rows, [])
        t.feed((0x91, 8, 127), 2.)
        t.feed((0x91, 4, 127), 2.)
        t.feed((0xB4, 10, 1), 2.)
        log.sample(2.06)
        self.assertEqual(rows, [("wind_position", "deck=1 position=12.500 length=300.0 search=100")])
        log.sample(2.07)                                   # at most every 50 ms
        self.assertEqual(len(rows), 1)
        log.sample(9.)
        self.assertEqual(len(rows), 1)


class RemovedSmoothWindingTest(unittest.TestCase):
    def test_a_settings_file_with_smooth_winding_loads_without_a_notice_as_native(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text('{"version": 1, "search_fluid": true, "fluid_percent": 800}', encoding="utf-8")
            settings, notice = settings_file.load(path)
            self.assertEqual((settings, notice), (DEFAULT_SETTINGS, None))
            settings_file.save(settings, path)
            self.assertNotIn("fluid", path.read_text(encoding="utf-8"))
