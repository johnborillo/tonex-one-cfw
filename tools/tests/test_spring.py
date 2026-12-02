"""Spring reverb (fw/dsp/spring.h): bypass exactness, float64 reference, RT60, dispersion (the
chirp), stereo, stability. Cortex-M7 bit-exactness: tools/qemu_a2/fx_cost.py spring."""
import ctypes
import math
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FS = 48000
LEN, STAGES, K, A = [1597, 1871], 16, 3, -0.72


def reference(l, r, g, lp, wet):
    """float64, independent code: same structure as spring.h."""
    lines = [[0.0] * n for n in LEN]; w = [0, 0]
    xs = [[[0.0] * K for _ in range(STAGES)] for _ in range(2)]; ys = [[[0.0] * K for _ in range(STAGES)] for _ in range(2)]
    lps, hx, hy, k = [0.0, 0.0], [0.0, 0.0], [0.0, 0.0], 0
    L, R = list(l), list(r)
    for f in range(len(L)):
        x = 0.5 * (L[f] + R[f]); out = []
        for c in range(2):
            fb = lines[c][w[c]]
            lps[c] = (1 - lp) * fb + lp * lps[c]
            v = x + g[c] * lps[c]
            for i in range(STAGES):
                y = xs[c][i][k] + A * (v - ys[c][i][k])
                xs[c][i][k], ys[c][i][k] = v, y
                v = y
            lines[c][w[c]] = v; w[c] = (w[c] + 1) % LEN[c]
            h = (fb - hx[c]) + 0.995 * hy[c]; hx[c], hy[c] = fb, h
            out.append(h)
        k = (k + 1) % K
        L[f] += wet * out[0]; R[f] += wet * out[1]
    return L, R


class Spring(unittest.TestCase):
    DEFINES = ['-DSPRING_ORIGINAL']
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'sp.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror', '-Wfloat-equal',
                        *getattr(cls, 'DEFINES', ()), '-shared', '-fPIC',
                        '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('spring_host.c')), '-o', str(lib)], check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.sp_init.argtypes = [ctypes.c_float] * 3
        for f in ('sp_g', 'sp_lp', 'sp_wet'):
            getattr(c, f).restype = ctypes.c_float
        c.sp_g.argtypes = [ctypes.c_uint]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_c(self, l, r):
        n = len(l); L, R = (ctypes.c_float * n)(*l), (ctypes.c_float * n)(*r)
        self.c.sp_run(L, R, n)
        return list(L), list(R)

    def impulse(self, decay=2.0, tone=30000.0, n=FS):
        self.c.sp_init(decay, tone, 0.0)
        l = [0.0] * n; l[0] = 1.0
        L, R = self.run_c(l, [0.0] * n)
        return L[1:], R[1:]

    def test_off_is_bit_identical(self):
        self.c.sp_init(2.0, 5000.0, -80.0)
        rnd = random.Random(1)
        l = [rnd.uniform(-1, 1) for _ in range(4800)]; r = [rnd.uniform(-1, 1) for _ in range(4800)]
        f32 = lambda xs: list((ctypes.c_float * len(xs))(*xs))
        self.assertEqual(self.run_c(l, r), (f32(l), f32(r)))

    def test_matches_float64_reference(self):
        self.c.sp_init(1.5, 4000.0, -6.0)
        rnd = random.Random(2)
        n = 9600
        l = [rnd.gauss(0, 0.2) if k < 2400 else 0.0 for k in range(n)]; r = [v * 0.3 for v in l]
        L, R = self.run_c(l, r)
        RL, RR = reference(l, r, [self.c.sp_g(0), self.c.sp_g(1)], self.c.sp_lp(), self.c.sp_wet())
        err = max(max(abs(a - b) for a, b in zip(L, RL)), max(abs(a - b) for a, b in zip(R, RR)))
        wet = max(abs(a - b) for a, b in zip(RL, l))
        self.assertLess(20 * math.log10(err / wet), -100, err)

    def rt60(self, decay):
        L, _ = self.impulse(decay, 30000.0, int(FS * decay * 1.3))
        e = [v * v for v in L]; acc = 0.0; sch = [0.0] * len(e)
        for i in range(len(e) - 1, -1, -1):
            acc += e[i]; sch[i] = acc
        db = [10 * math.log10(v / sch[0]) if v > 0 else -200 for v in sch]
        t5 = next(i for i, v in enumerate(db) if v <= -5); t25 = next(i for i, v in enumerate(db) if v <= -25)
        return 3 * (t25 - t5) / FS

    def test_rt60_follows_setting(self):
        for decay in (1.0, 2.5):
            self.assertAlmostEqual(self.rt60(decay) / decay, 1.0, delta=0.25, msg=decay)

    def test_dispersion_chirp(self):
        """The spring's first echo arrives at different times for low and high frequencies."""
        import numpy as np
        L, _ = self.impulse(2.0, 30000.0, 8192)
        x = np.array(L)
        X = np.fft.rfft(x[:4096], 1 << 14); f = np.fft.rfftfreq(1 << 14, 1 / FS)
        gd = -np.gradient(np.unwrap(np.angle(X)), 2 * np.pi * f[1])          # group delay (s)
        lo = np.median(gd[(f > 200) & (f < 400)]); hi = np.median(gd[(f > 3000) & (f < 5000)])
        self.assertGreater(abs(lo - hi) * 1000, 0.5, (lo, hi))                # > 0.5 ms spread

    def test_stereo_decorrelated(self):
        L, R = self.impulse(2.0, 6000.0, FS)
        a, b = L[3000:], R[3000:]
        corr = sum(x * y for x, y in zip(a, b)) / math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
        self.assertLess(abs(corr), 0.3, corr)

    def test_stable_and_decays(self):
        self.c.sp_init(10.0, 30000.0, 0.0)
        rnd = random.Random(3)
        n = 4 * FS
        l = [rnd.uniform(-1, 1) if k < 2 * FS else 0.0 for k in range(n)]
        L, R = self.run_c(l, list(l))
        self.assertTrue(all(math.isfinite(v) for v in L + R))
        self.assertLess(max(abs(v) for v in L + R), 50.0)
        rms = lambda xs: math.sqrt(sum(v * v for v in xs) / len(xs))
        self.assertLess(rms(L[-FS // 4:]), rms(L[2 * FS:2 * FS + FS // 4]))


if __name__ == '__main__':
    unittest.main()
