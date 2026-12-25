import subprocess
import sys
import unittest

from rekordjog500.mixer_mapping import MixerCommands


class MasterOptionTest(unittest.TestCase):
    def test_default_never_sends_master_level(self):
        mixer = MixerCommands()
        self.assertIsNone(mixer.translate((0xB0, 3, 64), 0))
        self.assertIsNone(mixer.translate((0xB0, 0x23, 1), 0))
        self.assertEqual(mixer.flush(1.), [])
        self.assertNotIn((0xB6, 8), [p[:2] for p in mixer.initialize_crossfader(True)])

    def test_option_restores_forwarding(self):
        mixer = MixerCommands(software_master=True)
        self.assertEqual(mixer.translate((0xB0, 0x23, 1), 0), ())
        self.assertEqual(mixer.translate((0xB0, 3, 64), .001), ((0xB6, 8, 64), (0xB6, 0x28, 1)))

    def test_option_exists_and_needs_mixer_utility(self):
        out = subprocess.run([sys.executable, "-B", "-m", "rekordjog500", "--master-software"],
                             capture_output=True, text=True)
        self.assertIn("--master-software requires --mixer-utility", out.stderr)
        helptext = subprocess.run([sys.executable, "-B", "-m", "rekordjog500", "--help"],
                                  capture_output=True, text=True).stdout
        self.assertIn("--master-software", helptext)


if __name__ == "__main__":
    unittest.main()
