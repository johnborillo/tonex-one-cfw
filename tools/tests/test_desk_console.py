import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('desk_console',Path(__file__).resolve().parents[2]/'deskkit'/'desk_console.py')
console=importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)


class ConsoleControlsTests(unittest.TestCase):
    def test_gain_and_volume_are_separate(self):
        self.assertEqual(console.control_tokens(gain_db=-6,volume_db=-12),['l-06','v30'])

    def test_explicit_mute_and_timeout(self):
        self.assertEqual(console.control_tokens(timeout_minutes=90,output=False),['z090','O0'])

    def test_positive_gain_format(self):
        self.assertEqual(console.control_tokens(gain_db=12,output=True),['l+12','O1'])

    def test_invalid_gain_is_rejected(self):
        for gain in (-54,18,5):
            with self.assertRaises(ValueError):console.control_tokens(gain_db=gain)

    def test_invalid_volume_is_rejected(self):
        for volume in (1,-61,-0.25):
            with self.assertRaises(ValueError):console.control_tokens(volume_db=volume)


if __name__=='__main__':unittest.main()
