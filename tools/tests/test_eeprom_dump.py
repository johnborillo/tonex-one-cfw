"""Transport-integrity checks for a backup that must never be accepted partial."""
import importlib.util
from pathlib import Path
import unittest
import zlib

spec = importlib.util.spec_from_file_location(
    "eeprom_dump", Path(__file__).resolve().parents[1] / "eeprom_dump.py")
dump = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dump)


class EepromDumpTests(unittest.TestCase):
    def setUp(self):
        self.image = bytes(range(256)) * 256
        self.lines = [b"[a unrelated status]\r\n", b"EEPROM_BEGIN 53 0000 10000 0040\r\n"]
        self.lines += [(f"EEPROM {offset:04x} {self.image[offset:offset+64].hex()}\r\n").encode()
                       for offset in range(0, len(self.image), 64)]
        self.lines += [f"EEPROM_END 10000 {zlib.crc32(self.image):08x}\r\n".encode()]

    def test_complete_crc_checked_image(self):
        self.assertEqual(dump.read_image(self.lines), self.image)

    def test_missing_row_is_rejected(self):
        del self.lines[20]
        with self.assertRaisesRegex(ValueError, "out-of-order"):
            dump.read_image(self.lines)

    def test_corruption_is_rejected(self):
        self.lines[2] = self.lines[2].replace(b"00010203", b"ff010203")
        with self.assertRaisesRegex(ValueError, "CRC32"):
            dump.read_image(self.lines)

    def test_disconnect_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Missing EEPROM_END"):
            dump.read_image(self.lines[:-1])

    def test_device_failure_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "EEPROM_ERROR"):
            dump.read_image(self.lines[:3] + [b"EEPROM_ERROR 0040 MSR=00000400\r\n"])


if __name__ == "__main__":
    unittest.main()
