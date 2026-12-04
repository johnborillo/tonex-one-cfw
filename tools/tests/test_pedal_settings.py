"""Pedal-saved settings (fw/dsp/pedal_settings.h) against a NOR simulator with power cuts,
plus the Python twin (deskkit/pedal_settings.py) byte for byte."""
import ctypes
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
import pedal_settings as ps  # noqa: E402

OK, VALUES, ERASE, PROGRAM, VERIFY = range(5)
BANK = 0x12345678


def vals(*v):
    return (ctypes.c_int * 8)(*v)


def v3_record(pairs, seq, bank=BANK):
    """A 128-byte v3 record as the 2026-12-01..02 firmware saved it (up to 36 (id, int16) pairs)."""
    import struct, zlib
    body = struct.pack('<IIIBBH', 0x3253504E, seq, bank, 3, len(pairs), 0)
    body += b''.join(struct.pack('<Bh', k, v) for k, v in pairs.items())
    body += bytes(124 - len(body))
    return body + struct.pack('<I', zlib.crc32(body))


class Settings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        lib = Path(cls.temp.name) / 'ps.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'),
                        str(Path(__file__).with_name('pedal_settings_host.c')), '-o', str(lib)], check=True)
        cls.c = ctypes.CDLL(str(lib))
        cls.c.sim_area.restype = ctypes.POINTER(ctypes.c_ubyte * 8192)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.c.sim_reset()

    def area(self):
        return bytes(self.c.sim_area().contents)

    def load(self, bank=BANK):
        out = (ctypes.c_int * 10)()
        return list(out) if self.c.load(bank, out) else None

    def test_empty_and_round_trip(self):
        self.assertIsNone(self.load())
        self.assertEqual(self.c.save(3, vals(6, -4, 2, -2, 0, 10, -24, 24), BANK), OK)
        self.assertEqual(self.load(), [1, 3, 6, -4, 2, -2, 0, 10, -24, 24])
        self.assertIsNone(self.load(BANK + 1))                       # other captures: ignored
        self.assertEqual(self.c.save(1, vals(0, 0, 0, 0, 1, 1, 1, 1), BANK), OK)
        self.assertEqual(self.load()[:3], [2, 1, 0])

    def test_rejects_out_of_range(self):
        for v in ((241, 0, 0, 0, 0, 0, 0, 0), (0, -241, 0, 0, 0, 0, 0, 0), (0, 0, 121, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0, 0, -121)):
            self.assertEqual(self.c.save(1, vals(*v), BANK), VALUES)
        self.assertEqual(self.c.save(4, vals(*[0] * 8), BANK), VALUES)
        self.assertEqual(self.c.save(0, vals(*[0] * 8), BANK), VALUES)
        self.assertEqual(self.area(), b'\xff' * 8192)                # nothing written

    def test_append_then_wrap_wear(self):
        for i in range(16):                                           # first sector (16 pages): no erase at all
            self.assertEqual(self.c.save(1 + i % 3, vals(i % 48, 0, 0, 0, 0, 0, 0, 0), BANK), OK)
        self.assertEqual((self.c.sim_erases(0), self.c.sim_erases(1)), (0, 0))
        self.assertEqual(self.c.save(2, vals(*[1] * 8), BANK), OK)    # 17th: starts the blank sector 1
        self.assertEqual((self.c.sim_erases(0), self.c.sim_erases(1)), (0, 0))
        for i in range(15):
            self.c.save(1, vals(*[2] * 8), BANK)
        self.assertEqual(self.c.save(3, vals(*[3] * 8), BANK), OK)    # 33rd: erases sector 0 only
        self.assertEqual((self.c.sim_erases(0), self.c.sim_erases(1)), (1, 0))
        self.assertEqual(self.load()[:3], [33, 3, 3])
        for i in range(1000):
            self.assertEqual(self.c.save(1 + i % 3, vals(*[i % 24] * 8), BANK), OK)
        self.assertEqual(self.load()[0], 1033)
        self.assertLessEqual(max(self.c.sim_erases(0), self.c.sim_erases(1)), 1033 // 32 + 1)   # 1 erase / 32 saves / sector

    def test_garbage_area(self):
        self.c.sim_fill(0x00)                                         # e.g. never erased, all zero
        self.assertIsNone(self.load())
        self.assertEqual(self.c.save(1, vals(*[0] * 8), BANK), OK)
        self.assertEqual(self.load()[:2], [1, 1])

    def test_power_cut_fuzz(self):
        for seed in (1, 2, 3, 99, 12345):
            cuts = ctypes.c_uint()
            self.assertEqual(self.c.fuzz(6000, seed, ctypes.byref(cuts)), 0, seed)
            self.assertGreater(cuts.value, 900)                       # really exercised

    def test_power_cut_every_step(self):
        # empty, mid-sector append, the save that starts sector 1, and the one that erases sector 0
        for prefill in (0, 10, 15, 16, 31, 32, 33, 100):
            self.assertEqual(self.c.sweep(prefill), 0, prefill)

    def test_python_twin(self):
        rec = (ctypes.c_ubyte * 256)()
        v = (5, -6, 7, -8, 240, -240, 120, -120)
        self.c.encode(7, 2, vals(*v), BANK, rec)
        ids = (0x10, 0x11, 0x12, 0x13, 0x18, 0x19, 0x1A, 0x1B)
        s = ps.Settings(params={0x01: 2, **dict(zip(ids, v))}, bank_crc=BANK)
        self.assertEqual(ps.encode(s, seq=7), bytes(rec))
        back = ps.decode(bytes(rec))
        self.assertEqual((back.seq, back.bank_crc, back.params[0x01], back.params[0x1B]), (7, BANK, 2, -120))
        for i in range(150):                                          # newest-record search agrees with C
            self.c.save(1 + i % 3, vals(*[i % 24] * 8), BANK)
        got = ps.load(self.area(), BANK)
        self.assertEqual(got.seq, self.load()[0])
        self.assertIsNone(ps.load(self.area(), BANK ^ 1))

    def test_python_rejects_and_registry(self):
        with self.assertRaises(ValueError):
            ps.encode(ps.Settings(params={0x12: 121}, bank_crc=1), seq=1)         # bass > +12 dB (0.1 dB units)
        with self.assertRaises(ValueError):
            ps.to_value('a_level', 0.25)                                         # not 0.1 dB steps
        self.assertEqual(ps.to_value('a_level', -3.7), (0x10, -37))
        self.assertEqual(ps.to_value('mode', 'stereo'), (0x01, 3))
        self.assertEqual(ps.set_token(0x10, -37), '#10ffdb')
        self.assertEqual(ps.parse_prm('PRM 01=3 10=-37 1b=120'), {1: 3, 0x10: -37, 0x1B: 120})
        ps.encode(ps.Settings(params={0x7F: -100}, bank_crc=1), seq=1)           # unknown ids pass (newer saves)
        good = ps.encode(ps.Settings(params={0x01: 1}, bank_crc=1), seq=1)
        self.assertEqual(len(good), 256)
        for i in range(256):                                          # any flipped byte is caught
            bad = bytearray(good); bad[i] ^= 0x40
            self.assertIsNone(ps.decode(bytes(bad)), i)

    def test_v2_records_still_read(self):
        """A settings record saved by the 2026-12-01 v2 firmware (int8 values, amp dB in half-dB)."""
        import struct, zlib
        body = struct.pack('<IIIBBH', 0x3253504E, 2, BANK, 2, 3, 0) + struct.pack('<BbBbBb', 0x01, 2, 0x12, 6, 0x30, 1)
        body += bytes(124 - len(body)); rec = body + struct.pack('<I', zlib.crc32(body))
        s = ps.decode(rec)
        self.assertEqual((s.version, s.params), (2, {0x01: 2, 0x12: 6, 0x30: 1}))
        self.assertEqual(ps.normalised(s), {0x01: 2, 0x12: 30, 0x30: 1})            # bass +3 dB = 30 tenths
        area = bytearray(b'\xff' * 8192); area[0:128] = rec
        self.c.sim_reset()
        for i, b in enumerate(rec):
            self.c.sim_area().contents[i] = b
        self.assertEqual(self.load()[:2], [2, 2])                                    # C reads v2 too
        self.assertEqual(self.c.save(1, vals(*[0] * 8), BANK), OK)                    # next save appends v3 after it
        self.assertEqual(self.load()[0], 3)

    def test_registry_twin_matches_c(self):
        src = (ROOT / 'fw/dsp/pedal_params.h').read_text()
        import re
        rows = re.findall(r'\{PP_(\w+), (-?\d+), (-?\d+), (-?\d+), "(\w+)"\}', src)
        enum = dict((k, int(v, 16)) for k, v in re.findall(r'PP_(\w+) = (0x[0-9A-Fa-f]+)', src))
        c = {enum[k]: (name, int(lo), int(hi), int(d)) for k, lo, hi, d, name in rows}
        self.assertEqual(c, ps.PARAMS)

    def test_old_v3_save_restores_new_hall_defaults(self):
        old = {k: d[3] for k, d in ps.PARAMS.items() if k < 0x36}
        old[0x32] = 35
        rec = v3_record(old, 1)
        for i, b in enumerate(rec):
            self.c.sim_area().contents[i] = b
        for pid, value in ((0x36, 30), (0x37, 10), (0x38, 10), (0x32, 35)):
            self.assertEqual(self.c.restore_param(BANK, pid), value)
        self.assertEqual(ps.to_value('rev_mod_rate', 2.3), (0x37, 23))
        self.assertEqual(ps.to_value('rev_low', 1.5), (0x38, 15))

    def test_save_before_output_level_restores_native(self):
        """A record from before the output level setting (0x03, 2026-12-04) restores 0 dB (native);
        a saved +18 dB comes back as 180 tenths."""
        old = {k: d[3] for k, d in ps.PARAMS.items() if k != 0x03}
        rec = v3_record({k: v for k, v in old.items() if k < 0x36}, 1)
        for i, b in enumerate(rec):
            self.c.sim_area().contents[i] = b
        self.assertEqual(self.c.restore_param(BANK, 0x03), 0)
        self.assertEqual(ps.to_value('out_level', 18), (0x03, 180))
        self.assertFalse(ps.valid(0x03, 181))
        self.assertFalse(ps.valid(0x03, -1))

    def test_spring_save_loads_as_hall(self):
        """A record saved while the (removed) spring was selected: rev_type = 1 restores the hall (0)
        and every other value in the record still loads."""
        pairs = {0x01: 3, 0x30: 1, 0x31: -8, 0x32: 35, 0x33: 4, 0x35: 1, 0x12: 25}
        rec = v3_record(pairs, 9)
        for i, b in enumerate(rec):
            self.c.sim_area().contents[i] = b
        self.assertEqual(self.c.restore_param(BANK, 0x35), 0)                       # clamped to the hall
        for pid, value in pairs.items():
            if pid != 0x35:
                self.assertEqual(self.c.restore_param(BANK, pid), value, hex(pid))
        s = ps.load(self.area(), BANK)                                               # Python reads it too
        self.assertEqual(s.params[0x35], 1)
        self.assertFalse(ps.valid(0x35, 1))
        self.assertTrue(ps.valid(0x35, 0))
        with self.assertRaises(ValueError):
            ps.to_value('rev_type', 1)

    def put_area(self, at, data):
        for i, b in enumerate(data):
            self.c.sim_area().contents[at + i] = b

    def test_v3_log_then_v4(self):
        """A log written by the v3 firmware (128-byte records): the newest v3 loads, the next save appends
        a v4 page after it, and C and Python agree on the newest record at every step."""
        for i in range(5):
            self.put_area(128 * i, v3_record({0x01: 1 + i % 3, 0x12: 10 * i}, i + 1))
        self.assertEqual(self.load()[:2], [5, 2])                            # mode 1 + 4 % 3
        self.assertEqual(self.c.save(2, vals(*[7] * 8), BANK), OK)
        a = self.area()
        self.assertEqual(a[640:768], b'\xff' * 128)                   # v3 #5 ends at 640: v4 #6 at the next page
        self.assertEqual(ps.decode(a[768:4096]).version, 4)
        self.assertEqual((self.load()[:2], ps.load(a, BANK).seq), ([6, 2], 6))

    def test_v3_in_last_slot_moves_to_other_sector(self):
        """The newest v3 is in the last 128 bytes of sector 0: no room for a page, so sector 1 starts."""
        self.put_area(0, v3_record({0x01: 1}, 1))
        self.put_area(31 * 128, v3_record({0x01: 2}, 2))
        self.assertEqual(self.c.save(3, vals(*[0] * 8), BANK), OK)
        self.assertEqual((self.c.sim_erases(0), self.c.sim_erases(1)), (0, 0))
        self.assertEqual(self.load()[:2], [3, 3])
        self.assertEqual(ps.decode(self.area()[4096:]).seq, 3)
        for _ in range(16):                                            # sector 1 full: erases sector 0 only
            self.assertEqual(self.c.save(1, vals(*[0] * 8), BANK), OK)
        self.assertEqual((self.c.sim_erases(0), self.c.sim_erases(1), self.load()[0]), (1, 0, 19))

    def test_misaligned_v4_is_ignored(self):
        rec = ps.encode(ps.Settings(params={0x01: 2}, bank_crc=BANK), 4)
        self.put_area(128, rec)                                        # never written there by the pedal
        self.assertIsNone(self.load())
        self.assertIsNone(ps.load(self.area(), BANK))

    def test_whole_registry_fits(self):
        """Every registry value (EQ and IR included) fits one v4 record with room to spare."""
        allp = {k: d[3] for k, d in ps.PARAMS.items()}
        self.assertLessEqual(len(allp) + 20, ps.MAX_V4)
        rec = ps.encode(ps.Settings(params=allp, bank_crc=BANK), 1)
        self.put_area(0, rec)
        for k, d in ps.PARAMS.items():
            self.assertEqual(self.c.restore_param(BANK, k), d[3], hex(k))
        many = {0x80 + i: -i for i in range(ps.MAX_V4)}                    # unknown (future) ids
        self.assertEqual(ps.decode(ps.encode(ps.Settings(params=many, bank_crc=1), 2)).params, many)
        with self.assertRaises(ValueError):
            ps.encode(ps.Settings(params={**many, 250: 0}, bank_crc=1), 2)


if __name__ == '__main__':
    unittest.main()
