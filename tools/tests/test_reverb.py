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
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
                        '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('reverb_host.c')), '-o', str(lib), '-lm'], check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.rv_init.argtypes = [ctypes.c_float] * 4
        for f in ('rv_gain', 'rv_damp', 'rv_wet'):
            getattr(c, f).restype = ctypes.c_float
        c.rv_gain.argtypes = [ctypes.c_uint]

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
