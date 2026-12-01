"""Flash capture bank: Python builder <-> C parser (fw/dsp/a2_bank.h), corruptions, staging."""
import ctypes
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
import capture_bank as cb  # noqa: E402
from capture_protocol import encode_metadata, WEIGHT_BYTES  # noqa: E402

OK, EMPTY, HEADER, ENTRY, MODE = range(5)


def weights(seed):
    return struct.pack('<1871f', *[((i * 37 + seed) % 101 - 50) / 100.0 for i in range(1871)])


def entry(slot, seed, **kw):
    return dict(slot=slot, weights=weights(seed), metadata=encode_metadata(f'amp {slot}', 'ab' * 32, -20.5, 3 if slot else None), **kw)


class Bank(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        lib = Path(cls.temp.name) / 'bank.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'),
                        str(Path(__file__).with_name('a2_bank_host.c')), '-o', str(lib)], check=True)
        cls.c = ctypes.CDLL(str(lib))
        cls.c.slot_weight.restype = ctypes.c_float
        cls.c.slot_crc.restype = ctypes.c_uint

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def parse(self, blob):
        buf = (ctypes.c_ubyte * cb.REGION).from_buffer_copy(blob.ljust(cb.REGION, b'\xff'))
        self._keep = buf
        return self.c.parse(buf)

    def test_stereo_bank_round_trip(self):
        blob = cb.build([entry(0, 1, input_db=2.5, output_db=-1), entry(1, 2, output_db=1.5)], 'stereo', -3.5, 6)
        self.assertEqual(len(blob), 64 + 2 * cb.ENTRY)
        self.assertEqual(self.parse(blob), OK)
        self.assertEqual((self.c.info_count(), self.c.info_mode(), self.c.info_output(), self.c.info_trim()), (2, 3, -7, 12))
        self.assertEqual([(self.c.entry_slot(k), self.c.entry_in(k), self.c.entry_out(k)) for k in (0, 1)], [(0, 5, -2), (1, 0, 3)])
        self.assertEqual(self.c.load_all(), 0)
        for s, seed in ((0, 1), (1, 2)):
            self.assertTrue(self.c.slot_valid(s))
            self.assertEqual(self.c.slot_crc(s), zlib.crc32(weights(seed)))
            self.assertAlmostEqual(self.c.slot_weight(s, 5), struct.unpack('<1871f', weights(seed))[5])
        self.assertEqual(self.c.slot_balance(1), 3)
        p = cb.parse(blob)
        self.assertEqual((p['mode'], p['output_db'], p['trim_db']), ('stereo', -3.5, 6.0))
        self.assertEqual([(e['slot'], e['input_db'], e['output_db'], e['name']) for e in p['entries']],
                         [(0, 2.5, -1.0, 'amp 0'), (1, 0.0, 1.5, 'amp 1')])

    def test_mono_and_empty(self):
        self.assertEqual(self.parse(cb.build([entry(1, 3)], 'b')), OK)
        self.assertEqual(self.c.info_mode(), 2)
        self.assertEqual(self.parse(cb.build([], None)), OK)
        self.assertEqual(self.parse(b'\xff' * 64), EMPTY)
        self.assertEqual(cb.parse(b'\xff' * 64), {'empty': True})

    def test_corruptions_rejected(self):
        good = cb.build([entry(0, 1), entry(1, 2)], 'stereo')
        def flip(off):
            b = bytearray(good); b[off] ^= 1; return bytes(b)
        self.assertEqual(self.parse(flip(0)), HEADER)                     # magic
        self.assertEqual(self.parse(flip(20)), HEADER)                    # mode, header CRC stale
        self.assertEqual(self.parse(flip(40)), HEADER)                    # reserved
        self.assertEqual(self.parse(flip(64)), ENTRY)                     # slot byte
        self.assertEqual(self.parse(flip(64 + 100)), ENTRY)               # metadata byte
        self.assertEqual(self.parse(flip(64 + 4000)), ENTRY)              # weight
        self.assertEqual(self.parse(flip(64 + cb.ENTRY + 7000)), ENTRY)   # second entry weight
        self.assertEqual(self.parse(good[:64 + cb.ENTRY]), ENTRY)         # truncated (rest erased)
        for blob in (flip(0), flip(64 + 4000)):
            with self.assertRaises(ValueError):
                cb.parse(blob)

    def test_resealed_semantic_errors(self):
        def reseal_header(b):
            b[60:64] = struct.pack('<I', zlib.crc32(bytes(b[:60]))); return bytes(b)
        b = bytearray(cb.build([entry(0, 1)], 'a')); b[20] = 3                      # stereo needs B
        self.assertEqual(self.parse(reseal_header(b)), MODE)
        b = bytearray(cb.build([entry(0, 1)], 'a')); struct.pack_into('<i', b, 24, 13)
        self.assertEqual(self.parse(reseal_header(b)), HEADER)                         # output > +6 dB
        b = bytearray(cb.build([entry(0, 1)], 'a')); struct.pack_into('<i', b, 28, -49)
        self.assertEqual(self.parse(reseal_header(b)), HEADER)                         # trim < -24 dB
        # NaN weight with consistent CRCs is still refused
        e = entry(0, 1); w = bytearray(e['weights']); w[0:4] = struct.pack('<I', 0x7fc00000); e['weights'] = bytes(w)
        self.assertEqual(self.parse(cb.build([e], 'a')), ENTRY)
        # duplicate slot
        b = bytearray(cb.build([entry(0, 1), entry(1, 2)], 'stereo')); off = 64 + cb.ENTRY
        b[off] = 0; b[off + cb.ENTRY - 4:off + cb.ENTRY] = struct.pack('<I', zlib.crc32(bytes(b[off:off + cb.ENTRY - 4])))
        self.assertEqual(self.parse(bytes(b)), ENTRY)

    def test_builder_refuses_bad_input(self):
        with self.assertRaises(ValueError):
            cb.build([entry(0, 1)], 'stereo')
        with self.assertRaises(ValueError):
            cb.build([entry(0, 1), entry(0, 2)], 'a')
        with self.assertRaises(ValueError):
            cb.build([entry(0, 1, input_db=24.5)], 'a')
        with self.assertRaises(ValueError):
            cb.build([entry(0, 1)], 'a', output_db=6.5)
        with self.assertRaises(ValueError):
            cb.build([dict(slot=0, weights=bytes(WEIGHT_BYTES - 4), metadata=encode_metadata('x'))], 'a')


if __name__ == '__main__':
    unittest.main()


class FromLibrary(unittest.TestCase):
    def test_library_bank_matches_app_upload(self):
        sys.path.insert(0, str(Path(__file__).parent))
        from test_nam_app import a2_capture
        import nam_app
        from capture_protocol import convert_model
        with tempfile.TemporaryDirectory() as d:
            lib = nam_app.Library(d)
            a = lib.add(a2_capture('Amp A', scale=0.01), 'a.nam')
            b = lib.add(a2_capture('Amp B', scale=0.02), 'b.nam')
            lib.assign(0, a['id']); lib.assign(1, b['id'])
            lib.set_amp(b['id'], input_db=1.5, output_db=-2)
            lib.set_mode('stereo')
            p = cb.parse(cb.from_library(lib))
            self.assertEqual(p['mode'], 'stereo')
            self.assertEqual([(e['slot'], e['name'], e['input_db'], e['output_db']) for e in p['entries']],
                             [(0, 'Amp A', 0.0, 0.0), (1, 'Amp B', 1.5, -2.0)])
            blob = cb.from_library(lib)
            w, m, _ = convert_model(lib.raw(b['id']), 'Amp B', 'Amp B')       # what the app uploads
            off = 64 + cb.ENTRY + 4
            self.assertEqual(blob[off:off + 72], m)
            self.assertEqual(blob[off + 72:off + 72 + len(w)], w)
            lib.assign(1, None)                                               # stereo no longer possible
            self.assertIsNone(cb.parse(cb.from_library(lib))['mode'])
            self.assertEqual(cb.parse(cb.from_library(lib, mode='a'))['mode'], 'a')


class SaveToPedalJob(unittest.TestCase):
    def test_job_builds_bank_and_calls_installer_with_whitelisted_args(self):
        sys.path.insert(0, str(Path(__file__).parent))
        from test_nam_app import a2_capture
        from unittest import mock
        import shutil as sh
        import nam_app
        with tempfile.TemporaryDirectory() as d:
            kit = Path(d) / 'kit'
            kit.mkdir()
            for name in ('imxrt106x-flashloader.bin', 'fcfb.bin', 'boot-sector-original.bin', 'boot-sector-nam-nam-default.bin'):
                (kit / name).write_bytes(b'x')
            sh.copy(ROOT / 'deskkit' / 'nam_app.py', kit / 'nam_app.py')
            (kit / 'flash_install.py').write_text('')
            lib = nam_app.Library(Path(d) / 'lib')
            a = lib.add(a2_capture('Amp A'), 'a.nam')
            lib.assign(0, a['id']); lib.set_mode('a')
            pedal = nam_app.Pedal(lib, '/nonexistent.elf')
            calls = []

            def fake_run(cmd, **kw):
                calls.append(cmd)
                bank = Path(cmd[cmd.index('--capture-bank') + 1]).read_bytes()
                self.assertEqual(cb.parse(bank)['mode'], 'a')
                return mock.Mock(stdout='INSTALL STEP PASSED\n', stderr='')
            with mock.patch.object(nam_app, '__file__', str(kit / 'nam_app.py')), \
                    mock.patch('subprocess.run', fake_run):
                result = pedal.job_save_to_pedal()
            self.assertEqual(result['saved']['entries'][0]['name'], 'Amp A')
            cmd = calls[0]
            self.assertIn('--known-sector', cmd)
            for forbidden in ('--image-a', '--image-b', '--boot-sector', '--restore-stock'):
                self.assertNotIn(forbidden, cmd)
            with mock.patch.object(nam_app, '__file__', str(kit / 'nam_app.py')), \
                    mock.patch('subprocess.run', lambda cmd, **kw: mock.Mock(stdout='STOPPED', stderr='')):
                with self.assertRaises(RuntimeError):
                    pedal.job_save_to_pedal()
            lib.assign(0, None)
            with mock.patch.object(nam_app, '__file__', str(kit / 'nam_app.py')):
                with self.assertRaises(ValueError):
                    pedal.job_save_to_pedal()
