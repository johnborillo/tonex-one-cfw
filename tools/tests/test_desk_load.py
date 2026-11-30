"""Reject unsafe/unverified images before the desk loader enables sample output."""
import importlib.util
from pathlib import Path
import struct
import unittest

spec = importlib.util.spec_from_file_location(
    "desk_load", Path(__file__).resolve().parents[2] / "deskkit" / "desk_load.py")
loader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loader)


class DeskLoadTests(unittest.TestCase):
    def report(self, enabled=False):
        return ("[a 4x32 sync=1slot FSE=0 bcp=1 txfse=0] frames=123 err rx=0 tx=0 "
                f"out={'ON' if enabled else 'muted'} route=1 gain=-12dB | pat=1111 tone=0\n"
                "AUDIO fw=clean-start-1 ready=1 i2cerr=0 uptime_ms=1000 cpu_hz=600000000\n"
                "CODEC " + loader.EXPECTED_CODEC.hex(' ') + "\n"
                "MEM 401b8000=00000001\nMEM 401b8004=00000209\n")

    def elf(self, memory_size=128):
        data = bytearray(256)
        data[:6] = b'\x7fELF\x01\x01'
        struct.pack_into('<H',data,18,40)
        struct.pack_into('<I',data,24,0x20000001)
        struct.pack_into('<I',data,28,52)
        struct.pack_into('<HH',data,42,32,1)
        struct.pack_into('<IIIIII',data,52,1,128,0x20000000,0x20000000,128,memory_size)
        return bytes(data)

    def test_verified_muted_start(self):
        loader.verify_audio_report(self.report(),False)

    def test_verified_playing_state(self):
        loader.verify_audio_report(self.report(True),True)

    def test_unmute_is_checked(self):
        with self.assertRaises(ValueError):
            loader.verify_audio_report(self.report(),True)

    def test_wrong_dac_routing_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'Codec differs'):
            loader.verify_audio_report(self.report().replace('18 ff 18 ff','18 18 18 18'),False)

    def test_failed_init_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'initialization'):
            loader.verify_audio_report(self.report().replace('ready=1','ready=0'),False)

    def test_missing_rail_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'GPIO'):
            loader.verify_audio_report(self.report().replace('401b8000=00000001','401b8000=00000000'),False)

    def test_small_ram_elf(self):
        entry,blob,size=loader.extract_elf(self.elf())
        self.assertEqual((entry,len(blob),size),(0x20000001,128,128))

    def test_ivt_overlap_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'overlap'):
            loader.extract_elf(self.elf(0x1e000))

    def test_truncated_elf_is_rejected(self):
        with self.assertRaises(ValueError):
            loader.extract_elf(self.elf()[:150])

    def test_wrong_architecture_is_rejected(self):
        data=bytearray(self.elf());struct.pack_into('<H',data,18,62)
        with self.assertRaisesRegex(ValueError,'ARM ELF'):
            loader.extract_elf(bytes(data))

    def test_non_thumb_entry_is_rejected(self):
        data=bytearray(self.elf());struct.pack_into('<I',data,24,0x20000000)
        with self.assertRaises(ValueError):loader.extract_elf(bytes(data))


if __name__ == '__main__':
    unittest.main()
