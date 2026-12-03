"""Cab IR files, upload store and flash block (fw/dsp/ir_store.h, deskkit/ir_files.py): WAV reading,
resampling, trimming, normalising, payload rules in C and Python, every refusal path, the upload
store (with an ASan/UBSan fuzz run), the IR block next to the capture bank, older banks unchanged."""
import ctypes
import io
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deskkit'))
import ir_files as irf  # noqa: E402
import capture_bank  # noqa: E402
from capture_protocol import WEIGHT_BYTES, encode_metadata  # noqa: E402

OK_, READY, OK, LENGTH, SLOT, CRC, NONFINITE, METADATA, TIMEOUT, DISCONNECTED = range(10)
BUF = ctypes.c_char_p


def wav_bytes(chans, rate, kind='pcm16'):
    """A WAV file in memory: kind pcm16 / pcm24 / pcm32 / float32 / ext24 (WAVE_FORMAT_EXTENSIBLE)."""
    ch, n = len(chans), len(chans[0])
    width = {'pcm16': 2, 'pcm24': 3, 'pcm32': 4, 'float32': 4, 'ext24': 3}[kind]
    data = bytearray()
    for i in range(n):
        for c in range(ch):
            v = max(-1.0, min(1.0, chans[c][i]))
            if kind == 'float32':
                data += struct.pack('<f', v)
            else:
                full = 1 << (8 * width - 1)
                data += int(max(-full, min(full - 1, round(v * full)))).to_bytes(width, 'little', signed=True)
    tag = 3 if kind == 'float32' else 1
    fmt = struct.pack('<HHIIHH', 0xFFFE if kind == 'ext24' else tag, ch, rate, rate * ch * width, ch * width, 8 * width)
    if kind == 'ext24':
        fmt += struct.pack('<HHIH', 22, 8 * width, 0, 1) + bytes(14)
    body = b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(data)) + bytes(data)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def cab(n, rate=48000, delay=0, seed=3):
    import random
    r = random.Random(seed)
    return [0.0] * delay + [r.gauss(0, 1) * math.exp(-i / (n / 5)) * 0.5 for i in range(n)]


def tiny_bank():
    w = bytes(WEIGHT_BYTES)
    return capture_bank.build([dict(slot=0, weights=w, metadata=encode_metadata(name='A'))], 'a')


class IrFiles(unittest.TestCase):
    def test_wav_formats(self):
        x = cab(300)
        for kind in ('pcm16', 'pcm24', 'pcm32', 'float32', 'ext24'):
            rate, chans = irf.read_wav(wav_bytes([x], 48000, kind))
            self.assertEqual((rate, len(chans), len(chans[0])), (48000, 1, 300), kind)
            tol = {'pcm16': 4e-5}.get(kind, 2e-7)
            self.assertLess(max(abs(a - b) for a, b in zip(chans[0], x)), tol, kind)
        rate, chans = irf.read_wav(wav_bytes([x, [-v for v in x]], 44100))
        self.assertEqual((rate, len(chans)), (44100, 2))

    def test_wav_refusals(self):
        x = [0.1] * 10
        for bad, why in ((b'RIFX' + bytes(40), 'not a WAV'), (wav_bytes([x, x, x], 48000), 'channels'),
                         (wav_bytes([x], 22050), 'Hz'), (wav_bytes([x], 48000)[:44] , 'no samples')):
            with self.assertRaisesRegex(ValueError, why):
                irf.read_wav(bad)

    def test_resample_keeps_a_sine(self):
        for rate in (44100, 88200, 96000):
            x = [math.sin(2 * math.pi * 1000 * i / rate) for i in range(rate // 20)]
            y = irf.resample(x, rate)
            mid = y[len(y) // 4:3 * len(y) // 4]
            want = [math.sin(2 * math.pi * 1000 * (i + len(y) // 4) / 48000) for i in range(len(mid))]
            self.assertLess(max(abs(a - b) for a, b in zip(mid, want)), 2e-3, rate)
            self.assertAlmostEqual(len(y), len(x) * 48000 / rate, delta=1)

    def test_prepare_trims_truncates_and_normalises(self):
        x = cab(3000, delay=500)                              # 500 samples of silence, then a 62 ms tail
        out = irf.from_wav(wav_bytes([x], 48000, 'float32'))
        self.assertEqual(len(out), 1)
        self.assertEqual(len(out[0]), 1024)
        self.assertGreater(abs(out[0][2]), 0)                  # starts 2 samples before the first loud one
        self.assertAlmostEqual(sum(v * v for v in out[0]), 1.0, places=6)
        self.assertLess(abs(out[0][-1]), 1e-9)                # faded out
        short = irf.from_wav(wav_bytes([cab(200)], 48000, 'float32'))[0]
        self.assertEqual(len(short), 200)
        st = irf.from_wav(wav_bytes([cab(400, seed=1), [0.5 * v for v in cab(400, seed=1)]], 96000, 'pcm24'))
        self.assertEqual((len(st), len(st[0])), (2, 200))                    # 96 kHz -> 48 kHz
        e = [sum(v * v for v in c) for c in st]
        self.assertAlmostEqual(sum(e) / 2, 1.0, places=6)
        self.assertAlmostEqual(e[1] / e[0], 0.25, delta=0.001)  # L/R balance kept
        with self.assertRaisesRegex(ValueError, 'silent'):
            irf.from_wav(wav_bytes([[0.0] * 100], 48000))

    def test_payload_round_trip_and_refusals(self):
        p = irf.encode('Greenback 4x12', [[0.5, -0.25, 0.125]])
        self.assertEqual(len(p), 40 + 12)
        d = irf.decode(p)
        self.assertEqual((d['name'], d['channels'], d['taps'], d['data']), ('Greenback 4x12', 1, 3, [[0.5, -0.25, 0.125]]))
        for chans in ([], [[0.1]] * 3, [[0.1] * 1025], [[0.1], [0.1, 0.2]], [[float('nan')]], [[9.0]]):
            with self.assertRaises(ValueError):
                irf.encode('x', chans)
        with self.assertRaises(ValueError):
            irf.encode('caf\x07', [[0.1]])


class IrStoreC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'irs.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'),
                        str(Path(__file__).with_name('ir_store_host.c')), '-o', str(lib)], check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.st_tap.restype = ctypes.c_float
        c.st_name.restype = ctypes.c_char_p
        c.st_crc.restype = c.blk_crc.restype = ctypes.c_uint

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.c.st_init()

    def parse(self, p):
        return self.c.st_parse(p, len(p))

    def upload(self, slot, payload, length=None, crc=None):
        self.c.st_begin(slot)
        head = struct.pack('<II', len(payload) if length is None else length, zlib.crc32(payload) if crc is None else crc)
        r = self.c.st_feed(head, 8)
        if r != READY:
            return r
        return self.c.st_feed(payload, len(payload))

    def test_c_and_python_agree_on_payloads(self):
        good = irf.encode('V30', [[0.5] * 100, [-0.5] * 100])
        self.assertEqual(self.parse(good), 2 * 10000 + 100)
        bad = []
        for off, val in ((0, 0x4F), (4, 0), (4, 3), (5, 1), (6, 0), (8, 7), (40, None)):
            b = bytearray(good)
            if val is None:
                b[40:44] = struct.pack('<f', float('inf'))
            else:
                b[off] = val
            bad.append(bytes(b))
        b = bytearray(good); b[6:8] = struct.pack('<H', 1025); bad.append(bytes(b))
        b = bytearray(good); b[44:48] = struct.pack('<f', 8.5); bad.append(bytes(b))
        b = bytearray(good); b[8:12] = b'ab\0c'; bad.append(bytes(b))                       # text after the NUL
        bad.append(good[:-4]); bad.append(good + bytes(4))
        for b in bad:
            self.assertEqual(self.parse(b), -1, b[:12])
            with self.assertRaises(ValueError):
                irf.decode(b)

    def test_upload_commit_remove(self):
        p = irf.encode('Cab A', [[0.25, -0.5, 0.125]])
        self.assertEqual(self.upload(0, p), OK)
        self.assertFalse(self.c.st_commit(1))                               # wrong slot
        self.assertTrue(self.c.st_commit(0))
        self.assertEqual((self.c.st_valid(0), self.c.st_shape(0), self.c.st_crc(0), self.c.st_name(0)),
                         (1, 10003, zlib.crc32(p), b'Cab A'))
        self.assertEqual([self.c.st_tap(0, 0, i) for i in range(4)], [0.25, -0.5, 0.125, 0.0])
        self.assertFalse(self.c.st_commit(0))                               # staging consumed
        self.assertTrue(self.c.st_remove(0))
        self.assertFalse(self.c.st_valid(0))

    def test_upload_refusals_leave_live_irs(self):
        p = irf.encode('Live', [[0.1] * 64])
        self.assertEqual(self.upload(1, p), OK); self.assertTrue(self.c.st_commit(1))
        q = irf.encode('New', [[0.2] * 64])
        self.assertEqual(self.upload(1, q, crc=zlib.crc32(q) ^ 1), CRC)
        self.assertEqual(self.upload(1, q, length=8236 + 4), LENGTH)
        self.assertEqual(self.upload(1, q, length=42), LENGTH)
        self.assertEqual(self.upload(2, q), SLOT)
        bad = bytearray(q); bad[4] = 3
        self.assertEqual(self.upload(1, bytes(bad)), METADATA)
        self.c.st_begin(1); self.c.st_feed(struct.pack('<II', len(q), zlib.crc32(q)), 8); self.c.st_feed(q, 10)
        self.assertEqual(self.c.st_tick(5000, 1), TIMEOUT)
        self.c.st_begin(1); self.c.st_feed(struct.pack('<II', len(q), zlib.crc32(q)), 8)
        self.assertEqual(self.c.st_tick(102, 0), DISCONNECTED)
        self.assertFalse(self.c.st_commit(1))
        self.assertEqual((self.c.st_name(1), self.c.st_crc(1)), (b'Live', zlib.crc32(p)))

    @unittest.skipUnless(shutil.which('cc'), 'needs cc')
    def test_fuzz_under_sanitizers(self):
        exe = Path(self.tmp.name) / 'fuzz'
        flags = ['-fsanitize=address,undefined', '-fno-sanitize-recover=all']
        r = subprocess.run(['cc', '-std=c11', '-O1', '-g', *flags, '-I', str(ROOT / 'fw/dsp'),
                            str(Path(__file__).with_name('ir_store_fuzz.c')), '-o', str(exe)], capture_output=True, text=True)
        if r.returncode:                                                    # no sanitizer runtime here: plain build
            subprocess.run(['cc', '-std=c11', '-O1', '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('ir_store_fuzz.c')),
                            '-o', str(exe)], check=True)
        out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn('live IRs intact', out.stdout)

    def test_block_round_trip_c_and_python(self):
        bank = tiny_bank()
        bank_crc = struct.unpack('<I', bank[60:64])[0]
        a = irf.encode('Cab A', [[0.3] * 1024]); b = irf.encode('Cab B st', [[0.1] * 512, [-0.1] * 512])
        region = irf.with_irs(bank, {0: a, 1: b})
        self.assertEqual(len(region), 0x8000 + 32 + (12 + len(a)) + (12 + len(b)))
        self.assertEqual(capture_bank.parse(region)['entries'][0]['slot'], 0)        # the amps parse as before
        block = region[0x8000:] + b'\xff' * 64
        self.assertEqual(self.c.blk_parse(block, bank_crc), 2)
        self.assertEqual([self.c.blk_slot(k) for k in range(2)], [0, 1])
        self.assertEqual(self.c.blk_crc(1), zlib.crc32(b))
        self.assertEqual(self.c.blk_load(block, bank_crc), 2)
        self.assertEqual((self.c.st_shape(0), self.c.st_shape(1), self.c.st_name(1)), (11024, 20512, b'Cab B st'))
        info = irf.parse_block(block, bank_crc)
        self.assertEqual((info[0]['taps'], info[1]['channels'], info[1]['crc32']), (1024, 2, f'{zlib.crc32(b):08x}'))
        self.assertEqual(irf.with_irs(bank, {}), bank)                               # no IRs: the bank as before

    def test_block_refusals(self):
        bank_crc = 0x1234
        good = irf.build_block({0: irf.encode('A', [[0.2] * 40])}, bank_crc)
        self.assertEqual(self.c.blk_parse(good, bank_crc), 1)
        self.assertEqual(self.c.blk_parse(b'\xff' * 64, bank_crc), -1)               # erased: empty
        self.assertEqual(self.c.blk_parse(good, bank_crc ^ 1), -3)                   # other captures
        with self.assertRaisesRegex(ValueError, 'other captures'):
            irf.parse_block(good, bank_crc ^ 1)
        for i in range(len(good)):                                                    # any flipped byte is caught
            b = bytearray(good); b[i] ^= 0x10
            self.assertLess(self.c.blk_parse(bytes(b), bank_crc), 0, i)
            with self.assertRaises(ValueError):
                irf.parse_block(bytes(b), bank_crc)
        with self.assertRaises(ValueError):
            irf.build_block({2: irf.encode('A', [[0.1]])}, 1)
        big = irf.encode('B', [[0.1] * 1024] * 2)
        irf.build_block({0: big, 1: big}, 1)                                         # two stereo IRs fit
        bank = tiny_bank()
        region = bytearray(irf.with_irs(bank, {0: irf.encode('A', [[0.2] * 40])}))
        self.assertEqual(capture_bank.parse(bytes(region))['irs']['a']['taps'], 40)
        bad = bytearray(region); bad[0x8000 + 40] ^= 1                                # the installer refuses these
        with self.assertRaises(ValueError):
            capture_bank.parse(bytes(bad))
        bad = bytearray(region); bad[0x7000] = 0
        with self.assertRaisesRegex(ValueError, 'between'):
            capture_bank.parse(bytes(bad))
        with self.assertRaises(ValueError):
            irf.with_irs(bytes(0x8001), {0: big})


class LabHelpers(unittest.TestCase):
    """deskkit/kernel_lab.py: the 1024-tap IRs the CPU tests upload, and the upload handshake."""

    def test_lab_payload(self):
        import kernel_lab
        for slot, ch in ((0, 2), (1, 1)):
            d = irf.decode(kernel_lab.lab_ir_payload(slot, ch))
            self.assertEqual((d['channels'], d['taps']), (ch, 1024))
            self.assertTrue(all(abs(x) < 1.0 for c in d['data'] for x in c))
        self.assertNotEqual(kernel_lab.lab_ir_payload(0, 1), kernel_lab.lab_ir_payload(1, 1))

    def test_upload_handshake(self):
        import kernel_lab
        payload = kernel_lab.lab_ir_payload(1, 1)

        class Port:
            """Answers like the pedal: after the header, after the whole payload, after the commit."""
            def __init__(self, answers):
                self.answers, self.sent, self.out = list(answers), b'', b''

            def reset_input_buffer(self):
                self.out = b''

            def write(self, b):
                self.sent += b
                hdr = len(irf.frame_header(1, payload))
                if b.startswith(b'!U') or b.startswith(b'!sU') or len(self.sent) == hdr + len(payload):
                    self.out += self.answers.pop(0).encode() if self.answers else b''
                return len(b)

            def read(self, n):
                part, self.out = self.out, b''
                return part

        good = ['IRUPLOAD slot=b ready crc=ffffffff\r\n', f'IRUPLOAD slot=b ok crc={zlib.crc32(payload):08x}\r\n',
                'IRSLOT slot=b action=A ok\r\n']
        port = Port(good)
        kernel_lab.upload_ir(port, 1, payload)
        self.assertEqual(port.sent, irf.frame_header(1, payload) + payload + b'!sUbA')
        for bad in (['UPLOAD slot=255 kind=U slot crc=0\r\n'], good[:1] + ['IRUPLOAD slot=b crc crc=0\r\n'],
                    good[:2] + ['IRSLOT slot=b action=A not_staged\r\n']):
            with self.assertRaises(SystemExit):
                kernel_lab.upload_ir(Port(bad), 1, payload)


if __name__ == '__main__':
    unittest.main()
