import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('input_gain', Path(__file__).resolve().parents[2] / 'deskkit/input_gain.py')
gain = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gain)


class InputGainTests(unittest.TestCase):
    def test_datasheet_steps_and_other_channel_preserved(self):
        for db, code in [(-6, 0), (-3, 1), (0, 2), (3, 3), (6, 4), (9, 5),
                         (12, 6), (15, 7), (18, 8), (21, 9), (24, 10), (27, 11)]:
            for right in range(12):
                self.assertEqual(gain.gain_register(db, 0x20 | right), code * 16 + right)

    def test_undefined_steps_rejected(self):
        for db in (-9, -5, 1, 7, 28, 30):
            with self.assertRaises(ValueError):
                gain.gain_register(db, 0x22)

    def test_short_or_invalid_readback_rejected(self):
        for line in ('CODEC 37 fd', 'CODEC ' + '22 ' * 20 + 'eeff', 'CODECX ' + '22 ' * 21):
            with self.assertRaises(ValueError):
                gain.codec_map(line)

    def test_readback_failure_rolls_back_without_unmuting(self):
        old = [0x37, 0xfd, 0x1c, 0, 0x22] + [0] * 16
        mismatched = old.copy()
        mismatched[5] = 0x44  # wrong channel changed
        connection = Mock()
        with patch.object(gain, 'read_codec', side_effect=[old, mismatched]), \
             patch.object(gain, 'wait_line'), patch.object(gain.time, 'sleep'):
            with self.assertRaises(ValueError):
                gain.set_gain(connection, 6, listen=True)
        sent = [call.args[0] for call in connection.write.call_args_list]
        self.assertEqual(sent, [b'!O0', b'!W0442', b'!O0!W0422'])

    def test_no_write_before_mute_acknowledgement(self):
        old = [0x37, 0xfd, 0x1c, 0, 0x22] + [0] * 16
        connection = Mock()
        with patch.object(gain, 'read_codec', return_value=old), \
             patch.object(gain, 'wait_line', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                gain.set_gain(connection, 6, listen=True)
        connection.write.assert_called_once_with(b'!O0')


if __name__ == '__main__':
    unittest.main()
