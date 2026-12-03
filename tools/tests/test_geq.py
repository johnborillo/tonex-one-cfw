"""EQ module (fw/dsp/geq.h): off = bit-identical, coefficients and response against a float64
reference, band centres, cut filters, a measured sine, stability at the extremes, stage switching.
Bit-exactness on the Cortex-M7: tools/qemu_a2/fx_cost.py geq (test_qemu_fx.py)."""
import ctypes
import math
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
import geq_ref as ref  # noqa: E402

FS = 48000
FREQS = [20 * 2 ** (k / 12) for k in range(120)]                   # 20 Hz .. ~20 kHz, semitone steps


class Geq(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'geq.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror', '-Wfloat-equal',
                        '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('geq_host.c')), '-o', str(lib)],
                       check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.eq_init.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int, ctypes.c_float, ctypes.c_int, ctypes.c_float]
        c.eq_sincos.argtypes = [ctypes.c_float, ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float)]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def init(self, gains=(0,) * 10, lc=(0, 80.0), hc=(0, 8000.0), reset=True):
        self.c.eq_init((ctypes.c_int * 10)(*gains), lc[0], lc[1], hc[0], hc[1])
        if reset:
            self.c.eq_reset()

    def cascade(self):
        out, mask = [], self.c.eq_mask()
        for i in range(12):
            if mask >> i & 1:
                q = (ctypes.c_float * 5)()
                self.c.eq_coef(i, q)
                out.append(tuple(q))
        return out

    def run_c(self, xs):
        buf = (ctypes.c_float * len(xs))(*xs)
        self.c.eq_run(buf, len(xs))
        return list(buf)

    def test_sincos(self):
        s, c = ctypes.c_float(), ctypes.c_float()
        for k in range(2001):
            w = ctypes.c_float(math.pi * k / 2000).value                # the float the pedal sees
            self.c.eq_sincos(w, ctypes.byref(s), ctypes.byref(c))
            self.assertAlmostEqual(s.value, math.sin(w), delta=2e-7)
            self.assertAlmostEqual(c.value, math.cos(w), delta=2e-7)

    def test_off_is_bit_identical(self):
        self.init(gains=(0,) * 10, lc=(0, 300.0), hc=(0, 2000.0))
        self.assertEqual(self.c.eq_mask(), 0)
        rnd = random.Random(1)
        xs = list((ctypes.c_float * 4800)(*[rnd.uniform(-1, 1) for _ in range(4800)]))
        self.assertEqual(self.run_c(xs), xs)

    def test_zero_bands_are_skipped(self):
        self.init(gains=(0, 0, 30, 0, 0, 0, -5, 0, 0, 0), lc=(1, 80.0), hc=(0, 8000.0))
        self.assertEqual(self.c.eq_mask(), 0b1 | 1 << 3 | 1 << 7)

    def test_matches_float64_reference(self):
        rnd = random.Random(2)
        for case in range(40):
            gains = [rnd.choice((0, rnd.randint(-120, 120))) for _ in range(10)]
            lc = (rnd.randint(0, 1), float(rnd.randint(20, 300)))
            hc = (rnd.randint(0, 1), 100.0 * rnd.randint(20, 200))
            if case == 0:
                gains, lc, hc = [120] * 10, (1, 20.0), (1, 20000.0)
            if case == 1:
                gains, lc, hc = [-120] * 10, (1, 300.0), (1, 2000.0)
            self.init(gains, lc, hc)
            got, want = self.cascade(), ref.stages(gains, lc[0], lc[1], hc[0], hc[1])
            self.assertEqual(len(got), len(want))
            for f in FREQS:
                g, w = ref.response_db(got, f), ref.response_db(want, f)
                if w > -40:                                          # in the stop band, relative error is meaningless
                    self.assertAlmostEqual(g, w, delta=0.1, msg=(case, f, gains, lc, hc))

    def test_band_centres(self):
        for b, hz in enumerate(ref.BANDS[:9]):
            for g in (120, 60, 1, -1, -60, -120):
                gains = [0] * 10; gains[b] = g
                self.init(gains)
                self.assertAlmostEqual(ref.response_db(self.cascade(), hz), g / 10, delta=0.05 if hz > 40 else 0.1, msg=(hz, g))
        gains = [0] * 9 + [120]                                      # 16 kHz shelf: most of the gain at 16k, all of it near Nyquist
        self.init(gains)
        self.assertGreater(ref.response_db(self.cascade(), 16000), 9.0)
        self.assertAlmostEqual(ref.response_db(self.cascade(), 23900), 12.0, delta=0.2)
        self.assertLess(abs(ref.response_db(self.cascade(), 1000)), 0.1)

    def test_cut_filters(self):
        for hz in (20.0, 80.0, 300.0):
            self.init(lc=(1, hz))
            r = self.cascade()
            self.assertAlmostEqual(ref.response_db(r, hz), -3.01, delta=0.1, msg=hz)
            self.assertAlmostEqual(ref.response_db(r, hz / 2), -12.3, delta=0.3, msg=hz)
            self.assertLess(abs(ref.response_db(r, hz * 16)), 0.05)
        for hz in (2000.0, 8000.0, 20000.0):
            self.init(hc=(1, hz))
            r = self.cascade()
            self.assertAlmostEqual(ref.response_db(r, hz), -3.01, delta=0.1, msg=hz)
            self.assertLess(abs(ref.response_db(r, hz / 16)), 0.05)
        self.init(hc=(1, 2000.0))
        self.assertLess(ref.response_db(self.cascade(), 8000), -22)

    def test_measured_sine(self):
        gains = [0] * 10; gains[5] = 60                              # 1 kHz +6 dB
        self.init(gains)
        n = 48000
        xs = [0.1 * math.sin(2 * math.pi * 1000 * k / FS) for k in range(n)]
        ys = self.run_c(xs)
        rms = lambda v: math.sqrt(sum(t * t for t in v) / len(v))
        self.assertAlmostEqual(20 * math.log10(rms(ys[24000:]) / rms(xs[24000:])), 6.0, delta=0.05)

    def test_stable_at_extremes(self):
        rnd = random.Random(3)
        for gains, lc, hc in (([120] * 10, (1, 20.0), (1, 20000.0)), ([-120] * 10, (1, 300.0), (1, 2000.0)),
                              ([120, -120] * 5, (1, 20.0), (1, 2000.0)), ([-120, 120] * 5, (0, 20.0), (0, 2000.0))):
            self.init(gains, lc, hc)
            ys = self.run_c([rnd.uniform(-1, 1) for _ in range(48000)] + [0.0] * 96000)
            self.assertTrue(all(math.isfinite(y) for y in ys))
            self.assertLess(max(abs(y) for y in ys), 40.0)
            self.assertLess(max(abs(y) for y in ys[-4800:]), 1e-6, gains)   # rings down after 2 s of silence

    def test_check_crc(self):
        """fw/dsp/geq_check.h, the pedal's !sVEQ: the RT1062 must print this CRC (kernel_lab.py --effects-only)."""
        self.c.eq_check_crc.restype = ctypes.c_uint
        self.assertEqual(self.c.eq_check_crc(), 0xc3676c76)

    def test_stage_switched_in_starts_clean(self):
        gains = [0] * 10; gains[2] = 90
        self.init(gains)
        rnd = random.Random(4)
        xs = [rnd.uniform(-1, 1) for _ in range(960)]
        self.run_c(xs)                                               # 125 Hz band has state now
        self.init([0] * 10, reset=False)                             # band off: skipped
        self.run_c(xs)
        self.init(gains, reset=False)                                # back on: from zero, as a fresh start
        a = self.run_c(xs)
        self.init(gains)
        self.assertEqual(a, self.run_c(xs))


if __name__ == '__main__':
    unittest.main()
