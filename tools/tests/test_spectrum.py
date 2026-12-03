"""EQ view spectrum (fw/dsp/spectrum.h): a sine reads its level at its frequency in both bands,
the two taps stay apart in the shared FFT, silence reads -120 dB, ring positions wrap.
Bit-exactness on the Cortex-M7: tools/qemu_a2/fx_cost.py spectrum (test_qemu_fx.py)."""
import ctypes
import math
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FS = 48000
FREQ = [20 * 2 ** (i / 12) for i in range(120)]


def level(byte):
    return byte / 2 - 120


class Spectrum(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'spx.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror', '-Wfloat-equal',
                        '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('spectrum_host.c')), '-o', str(lib)],
                       check=True)
        cls.c = ctypes.CDLL(str(lib))
        cls.span = cls.c.spx_span()
        assert cls.c.spx_bins_n() == 120

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_spx(self, a, b, end=None):
        n = len(a)
        fa, fb = (ctypes.c_float * n)(*a), (ctypes.c_float * n)(*b)
        oa, ob = (ctypes.c_uint8 * 120)(), (ctypes.c_uint8 * 120)()
        self.c.spx_run(fa, fb, n, ctypes.c_uint32(n if end is None else end), oa, ob)
        return list(oa), list(ob)

    @staticmethod
    def sine(f, amp, n, phase=0.3):
        return [amp * math.sin(2 * math.pi * f * k / FS + phase) for k in range(n)]

    def nearest(self, f):
        return min(range(120), key=lambda i: abs(math.log2(FREQ[i] / f)))

    def test_silence(self):
        a, b = self.run_spx([0.0] * self.span, [0.0] * self.span)
        self.assertEqual(a, [0] * 120)
        self.assertEqual(b, [0] * 120)

    def test_sine_level_and_place(self):
        for f in (82.4, 110.0, 196.0, 440.0, 1000.0, 1760.0, 3000.0, 7040.0, 12000.0):
            for amp in (0.5, 0.05):
                a, _ = self.run_spx(self.sine(f, amp, self.span), [0.0] * self.span)
                want = 20 * math.log10(amp)
                peak = max(range(120), key=lambda i: a[i])
                df = 11.72 if f < 1500 else 46.9                   # FFT spacing: below ~200 Hz it is wider than 1/12 octave
                self.assertLessEqual(abs(FREQ[peak] - f), max(0.0595 * f, 1.5 * df), f'{f} Hz peak at {FREQ[peak]:.0f} Hz')
                self.assertLess(abs(level(a[peak]) - want), 1.6, f'{f} Hz {amp}: {level(a[peak]):.1f} vs {want:.1f} dB')
                far = [i for i in range(120) if abs(math.log2(FREQ[i] / f)) > 1.0]
                self.assertLess(max(level(a[i]) for i in far), want - 40, f'{f} Hz leaks')

    def test_taps_stay_apart(self):
        a, b = self.run_spx(self.sine(150, 0.3, self.span), self.sine(4000, 0.3, self.span))
        self.assertLess(level(a[self.nearest(4000)]), -70)
        self.assertLess(level(b[self.nearest(150)]), -70)
        self.assertGreater(level(a[self.nearest(150)]), -12)
        self.assertGreater(level(b[self.nearest(4000)]), -12)

    def test_eq_shape_shows(self):
        """white noise in, the same noise 6 dB lower out: the after-tap reads ~6 dB below everywhere"""
        r = random.Random(3)
        x = [r.uniform(-0.3, 0.3) for _ in range(self.span)]
        a, b = self.run_spx(x, [v * 0.5 for v in x])
        diffs = [level(a[i]) - level(b[i]) for i in range(120)]
        self.assertTrue(all(abs(d - 6.02) < 0.6 for d in diffs), diffs)

    def test_ring_wraps(self):
        x = self.sine(440, 0.25, self.span)
        ref = self.run_spx(x, x)
        for end in (8192 * 3 + 100, 2 ** 32 - 37, 5000):
            self.assertEqual(self.run_spx(x, x, end), ref, end)

    def test_dc_removed(self):
        a, _ = self.run_spx([0.5] * self.span, [0.0] * self.span)
        self.assertLess(max(level(v) for v in a[3:]), -60)


if __name__ == '__main__':
    unittest.main()
