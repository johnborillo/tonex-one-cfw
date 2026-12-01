"""Noise gate and compressor (fw/dsp/dynamics.h) and their math (fw/dsp/fx_math.h)."""
import ctypes
import math
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FS = 48000
f32 = lambda xs: list((ctypes.c_float * len(xs))(*xs))
db = lambda v: 20 * math.log10(v)


class Dynamics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'dyn.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
                        '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('dynamics_host.c')), '-o', str(lib), '-lm'], check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.gate_init.argtypes = [ctypes.c_float] * 5
        c.comp_init.argtypes = [ctypes.c_float] * 6
        for f in ('comp_curve', 'flog2', 'fexp2'):
            getattr(c, f).restype = ctypes.c_float; getattr(c, f).argtypes = [ctypes.c_float]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def apply(self, fn, xs):
        buf = (ctypes.c_float * len(xs))(*xs)
        fn(buf, len(xs))
        return list(buf)

    def test_math(self):
        for x in [1e-6, 1e-3, 0.1, 0.5, 0.9999, 1.0, 1.5, 2.0, 7.3, 1000.0]:
            self.assertAlmostEqual(self.c.flog2(x), math.log2(x), delta=5e-6)
        self.assertEqual(self.c.fexp2(0.0), 1.0)
        for x in [-20.0, -3.3, -1.0, -0.25, 0.1, 0.5, 0.999, 1.0, 4.7]:
            self.assertAlmostEqual(self.c.fexp2(x) / 2 ** x, 1.0, delta=5e-7)

    def test_gate_off_and_open_are_transparent(self):
        rnd = random.Random(1)
        x = [rnd.uniform(-0.5, 0.5) for _ in range(9600)]
        self.c.gate_init(-130.0, 6, 50, 80, -40)                     # off
        self.assertEqual(self.apply(self.c.gate_run, x), f32(x))
        self.c.gate_init(-50.0, 6, 50, 80, -40)                      # loud signal: open the whole time
        self.assertEqual(self.apply(self.c.gate_run, x), f32(x))

    def test_gate_closes_to_range_after_hold(self):
        self.c.gate_init(-50.0, 6, 50, 20, -40)
        n = FS
        x = [0.3 * math.sin(2 * math.pi * 200 * k / FS) if k < FS // 4 else 1e-4 * math.sin(2 * math.pi * 200 * k / FS) for k in range(n)]
        y = self.apply(self.c.gate_run, x)
        ratio = lambda a, b: max(abs(v) for v in y[a:b]) / max(abs(v) for v in x[a:b])
        stop = FS // 4
        self.assertAlmostEqual(ratio(stop + 960, stop + 1920), 1.0, delta=0.05)   # 20-40 ms: still in the 50 ms hold (env release)
        self.assertAlmostEqual(db(ratio(n - 4800, n)), -40.0, delta=1.0)           # long after: at the -40 dB range

    def test_gate_hysteresis_no_chatter(self):
        self.c.gate_init(-40.0, 10, 0, 5, -60)
        # open with a loud burst, then sit at -45 dB (between close -50 and open -40): must stay open
        x = [0.5 if k < 480 else 10 ** (-45 / 20) for k in range(FS // 2)]
        y = self.apply(self.c.gate_run, x)
        self.assertEqual(y[-4800:], f32(x[-4800:]))

    def curve_ref(self, level, thr, ratio, knee):
        over, h, s = level - thr, knee / 2, 1 / ratio - 1
        if over <= -h: return 0.0
        if over < h: return s * (over + h) ** 2 / (2 * knee)
        return s * over

    def test_comp_static_curve(self):
        self.c.comp_init(-24, 4, 6, 5, 120, 0)
        for lvl in (-40, -27, -24, -21, -12, -3):
            self.assertAlmostEqual(self.c.comp_curve(lvl), self.curve_ref(lvl, -24, 4, 6), delta=1e-4)
        for a in (-3.0001, 2.9999):                                  # continuous at the knee edges
            self.assertAlmostEqual(self.c.comp_curve(-24 + a), self.curve_ref(-24 + a, -24, 4, 6), delta=1e-3)
        for lvl in (-30, -18, -6):                                   # settled output of a constant input
            self.c.comp_init(-24, 4, 6, 5, 120, 6)
            v = 10 ** (lvl / 20)
            y = self.apply(self.c.comp_run, [v] * FS)
            want = lvl + self.curve_ref(lvl, -24, 4, 6) + 6
            self.assertAlmostEqual(db(y[-1]), want, delta=0.01, msg=lvl)

    def test_comp_off_and_below_threshold_are_transparent(self):
        rnd = random.Random(2)
        x = [rnd.uniform(-0.05, 0.05) for _ in range(9600)]          # peaks < -26 dBFS
        self.c.comp_init(-24, 1, 6, 5, 120, 0)                       # ratio 1 = off
        self.assertEqual(self.apply(self.c.comp_run, x), f32(x))
        self.c.comp_init(-20, 4, 6, 5, 120, 0)                       # knee from -23: never reached
        self.assertEqual(self.apply(self.c.comp_run, x), f32(x))

    def test_comp_attack_time(self):
        self.c.comp_init(-30, 10, 0, 10, 200, 0)
        x = [0.001] * 4800 + [0.5] * 9600                            # step from -60 to -6 dBFS
        y = self.apply(self.c.comp_run, x)
        target = self.curve_ref(db(0.5), -30, 10, 0)                 # final gain reduction (dB)
        gr = [db(abs(v) / 0.5) for v in y[4800:]]
        t63 = next(i for i, g in enumerate(gr) if g <= 0.632 * target)
        self.assertAlmostEqual(t63 / FS * 1000, 10.0, delta=1.0)     # ~ attack time constant


if __name__ == '__main__':
    unittest.main()
