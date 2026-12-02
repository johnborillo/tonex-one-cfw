"""Stereo reverb (fw/dsp/reverb.h): bypass exactness, float64 reference, RT60, stereo width,
stability. Bit-exactness on the Cortex-M7 is checked by tools/qemu_a2/fx_cost.py."""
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
import reverb_ref  # noqa: E402

FS = 48000


class Reverb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'rv.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', *getattr(cls, 'DEFINES', ()), '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
                        '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('reverb_host.c')), '-o', str(lib), '-lm'], check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.rv_init.argtypes = [ctypes.c_float] * 4
        c.rv_init_v1.argtypes = [ctypes.c_float] * 4
        c.rv_init_hall.argtypes = [ctypes.c_float] * 7
        for f in ('rv_gain', 'rv_damp', 'rv_wet'):
            getattr(c, f).restype = ctypes.c_float
        c.rv_gain.argtypes = [ctypes.c_uint]
        c.rv_check_crc.restype = ctypes.c_uint

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_c(self, l, r):
        n = len(l)
        L, R = (ctypes.c_float * n)(*l), (ctypes.c_float * n)(*r)
        self.c.rv_run(L, R, n)
        return list(L), list(R)

    def test_off_is_bit_identical(self):
        self.c.rv_init(2.0, 6000.0, -80.0, 10.0)
        rnd = random.Random(1)
        l = [rnd.uniform(-1, 1) for _ in range(4800)]; r = [rnd.uniform(-1, 1) for _ in range(4800)]
        L, R = self.run_c(l, r)
        f32 = lambda xs: list((ctypes.c_float * len(xs))(*xs))
        self.assertEqual((L, R), (f32(l), f32(r)))

    def test_matches_float64_reference(self):
        self.c.rv_init(1.5, 5000.0, -6.0, 12.0)
        g = [self.c.rv_gain(i) for i in range(8)]
        rnd = random.Random(2)
        n = 12000
        l = [rnd.gauss(0, 0.2) if k < 3000 else 0.0 for k in range(n)]; r = [v * 0.5 for v in l]
        L, R = self.run_c(l, r)
        RL, RR = reverb_ref.process(l, r, g, self.c.rv_damp(), self.c.rv_wet(), self.c.rv_pre())
        err = max(max(abs(a - b) for a, b in zip(L, RL)), max(abs(a - b) for a, b in zip(R, RR)))
        peak = max(abs(v) for v in RL)
        self.assertLess(20 * math.log10(err / peak), -100, err)     # float32 vs float64: rounding only

    def test_neutral_is_bit_exact_v1(self):
        rnd = random.Random(11)
        n = FS * 2 + 17
        l = [rnd.uniform(-0.8, 0.8) if k < FS else 0.0 for k in range(n)]
        r = [rnd.uniform(-0.5, 0.5) if k < FS else 0.0 for k in range(n)]
        for decay, tone, pre in ((0.2, 1000, 0), (1.8, 6000, 10), (10, 30000, 39)):
            self.c.rv_init_hall(decay, tone, -8, pre, 0, 1, 1)
            self.c.rv_init_v1(decay, tone, -8, pre)
            L, R = (ctypes.c_float * n)(*l), (ctypes.c_float * n)(*r)
            self.c.rv_run_v1(L, R, n)
            actual = self.run_c(l, r)
            self.assertEqual(bytes((ctypes.c_float * n)(*actual[0])), bytes(L))
            self.assertEqual(bytes((ctypes.c_float * n)(*actual[1])), bytes(R))

    def test_modulated_bypass_freezes_state(self):
        self.c.rv_init_hall(10, 1000, -80, 39, 100, 3, 2)
        self.assertEqual(self.c.rv_state_unchanged_when_off(), 1)
        self.assertLess(self.c.rv_state_size(), 76 * 1024)

    def test_extreme_hall_stable_for_30_seconds(self):
        self.c.rv_init_hall(10, 30000, 0, 39, 100, 3, 2)
        rnd = random.Random(7)
        drive = [rnd.uniform(-1, 1) for _ in range(FS)]
        rms = []
        for second in range(30):
            x = drive if second < 10 else [0.0] * FS
            l, r = self.run_c(x, x)
            self.assertTrue(all(math.isfinite(v) for v in l + r))
            self.assertLess(max(abs(v) for v in l + r), 50)
            rms.append(math.sqrt(sum(v * v for v in l + r) / (2 * FS)))
        self.assertLess(rms[9], 3 * rms[1])
        self.assertLess(rms[-1], 0.01 * rms[10])

    def test_diagnostic_checksum_and_block_boundaries(self):
        # Also measured on the RT1062 with !sVRV: identical interleaved float32 bytes.
        self.assertEqual(self.c.rv_check_crc(), getattr(self, 'CHECKSUM', 0x64bb0357))
        n = 24017
        rnd = random.Random(9)
        x = [rnd.uniform(-0.5, 0.5) for _ in range(n)]
        self.c.rv_init_hall(2.5, 6000, -8, 15, 50, 1, 1.5)
        l, r = self.run_c(x, x)
        self.c.rv_init_hall(2.5, 6000, -8, 15, 50, 1, 1.5)
        L, R = (ctypes.c_float * n)(*x), (ctypes.c_float * n)(*x)
        self.c.rv_run_once(L, R, n)
        self.assertEqual(bytes(L), bytes((ctypes.c_float * n)(*l)))
        self.assertEqual(bytes(R), bytes((ctypes.c_float * n)(*r)))

    def test_band_decay(self):
        # Two cascaded Butterworth biquads, implemented here with stdlib only: no scipy
        # requirement for the test suite. Analyse the wet impulse response in octave bands.
        def band(xs, lo, hi):
            def biquad(xs, hz, high):
                w = 2 * math.pi * hz / FS
                c, a = math.cos(w), math.sin(w) / math.sqrt(2)
                b0 = (1 + c) / 2 if high else (1 - c) / 2
                b1 = -(1 + c) if high else 1 - c
                b2 = b0
                a0, a1, a2 = 1 + a, -2 * c, 1 - a
                z1 = z2 = 0.0
                out = []
                for x in xs:
                    y = b0 / a0 * x + z1
                    z1 = b1 / a0 * x - a1 / a0 * y + z2
                    z2 = b2 / a0 * x - a2 / a0 * y
                    out.append(y)
                return out
            for _ in range(2):
                xs = biquad(biquad(xs, lo, True), hi, False)
            return xs

        def estimate(xs):
            e, total = [], 0.0
            for x in reversed(xs):
                total += x * x; e.append(total)
            db = [10 * math.log10(max(v / total, 1e-30)) for v in reversed(e)]
            t5 = next(i for i, v in enumerate(db) if v <= -5)
            t25 = next(i for i, v in enumerate(db) if v <= -25)
            return 3 * (t25 - t5) / FS

        for low in (0.5, 1, 1.5, 2):
            decay = 2
            self.c.rv_init_hall(decay, 30000, 0, 0, 50, 1, low)
            n = int(FS * decay * max(low, 1) * 1.5)
            x = [0.0] * n; x[0] = 1
            l, r = self.run_c(x, [0.0] * n)
            l[0] -= 1                         # remove dry impulse
            bass = estimate(band(l, 63, 125))
            mid = estimate(band(l, 800, 1600))
            self.assertAlmostEqual(bass / (decay * low), 1, delta=0.15, msg=(low, bass))
            self.assertAlmostEqual(mid / decay, 1, delta=0.15, msg=(low, mid))

    def rt60(self, decay):
        self.c.rv_init(decay, 30000.0, 0.0, 0.0)                     # no damping, unity wet
        n = int(FS * decay * 1.2)
        l = [0.0] * n; l[0] = 1.0
        L, R = self.run_c(l, [0.0] * n)
        tail = [a for a in L[1:]]                                   # wet only after the impulse sample
        e = [v * v for v in tail]
        acc, sch = 0.0, [0.0] * len(e)                               # Schroeder backward integration
        for i in range(len(e) - 1, -1, -1):
            acc += e[i]; sch[i] = acc
        db = [10 * math.log10(v / sch[0]) if v > 0 else -200 for v in sch]
        t5 = next(i for i, v in enumerate(db) if v <= -5); t25 = next(i for i, v in enumerate(db) if v <= -25)
        return 3 * (t25 - t5) / FS                                   # T20 extrapolated to 60 dB

    def test_rt60_follows_setting(self):
        for decay in (0.8, 2.0):
            self.assertAlmostEqual(self.rt60(decay) / decay, 1.0, delta=0.2, msg=decay)

    def test_stereo_decorrelated(self):
        self.c.rv_init(2.0, 8000.0, 0.0, 0.0)
        n = FS
        l = [0.0] * n; l[0] = 1.0
        L, R = self.run_c(l, [0.0] * n)
        a, b = L[2000:], R[2000:]
        corr = sum(x * y for x, y in zip(a, b)) / math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
        self.assertLess(abs(corr), 0.3, corr)

    def test_stable_and_decays(self):
        self.c.rv_init(10.0, 30000.0, 0.0, 39.0)                     # longest decay, no damping
        rnd = random.Random(3)
        n = 5 * FS
        l = [rnd.uniform(-1, 1) if k < 2 * FS else 0.0 for k in range(n)]
        L, R = self.run_c(l, list(l))
        self.assertTrue(all(math.isfinite(v) for v in L + R))
        self.assertLess(max(abs(v) for v in L + R), 50.0)
        tail = lambda xs, a, b: math.sqrt(sum(v * v for v in xs[a:b]) / (b - a))
        self.assertLess(tail(L, n - FS // 4, n), tail(L, 2 * FS, 2 * FS + FS // 4))   # it decays


if __name__ == '__main__':
    unittest.main()
