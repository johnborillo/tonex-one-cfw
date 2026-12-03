"""Cab IR convolution (fw/dsp/ir_conv.h): FFT against numpy, partitioned convolution against a
float64 direct FIR (< -100 dB error), impulse in = IR out, no added latency, short IRs, dry/wet,
memory. Bit-exactness on the Cortex-M7: tools/qemu_a2/fx_cost.py ir (test_qemu_fx.py)."""
import ctypes
from pathlib import Path
import subprocess
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
F = ctypes.POINTER(ctypes.c_float)


def cab_like(taps, seed=1):
    """A plausible cab IR: decaying noise through a few resonances, peak 1."""
    r = np.random.default_rng(seed)
    t = np.arange(taps)
    h = r.standard_normal(taps) * np.exp(-t / (taps / 6))
    h = np.convolve(h, [1.0, 0.6, -0.3])[:taps]
    return (h / np.max(np.abs(h))).astype(np.float32)


class IrConv(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        lib = Path(cls.tmp.name) / 'irc.so'
        subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror', '-Wfloat-equal',
                        '-shared', '-fPIC', '-I', str(ROOT / 'fw/dsp'), str(Path(__file__).with_name('ir_conv_host.c')), '-o', str(lib)],
                       check=True)
        c = cls.c = ctypes.CDLL(str(lib))
        c.ir_run.argtypes = [F, ctypes.c_uint, ctypes.c_float, ctypes.c_float]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def ptr(a):
        return a.ctypes.data_as(F)

    def run_c(self, h, x, wet=1.0, dry=0.0):
        h = np.ascontiguousarray(h, np.float32)
        self.c.ir_set(self.ptr(h), len(h))
        y = np.ascontiguousarray(x, np.float32).copy()
        self.c.ir_run(self.ptr(y), len(y), wet, dry)
        return y

    def test_fft_matches_numpy(self):
        r = np.random.default_rng(2)
        for _ in range(20):
            x = r.standard_normal(64).astype(np.float32)
            re, im = np.zeros(33, np.float32), np.zeros(33, np.float32)
            self.c.ir_rfft(self.ptr(x), self.ptr(re), self.ptr(im))
            want = np.fft.rfft(x.astype(np.float64))
            self.assertLess(np.max(np.abs(re + 1j * im - want)), 1e-5)
            back = np.zeros(64, np.float32)
            self.c.ir_irfft(self.ptr(re), self.ptr(im), self.ptr(back))
            self.assertLess(np.max(np.abs(back / 32 - x)), 1e-6)

    def test_matches_direct_fir(self):
        r = np.random.default_rng(3)
        for taps in (1024, 1000, 512, 33, 32, 1):
            h = cab_like(taps, taps)
            x = (0.5 * r.standard_normal(48 * 128)).astype(np.float32)
            y = self.run_c(h, x)
            ref = np.convolve(x.astype(np.float64), h.astype(np.float64))[:len(x)]
            err = 20 * np.log10(np.sqrt(np.mean((y - ref) ** 2)) / np.sqrt(np.mean(ref ** 2)))
            self.assertLess(err, -100, taps)

    def test_impulse_gives_the_ir_with_no_latency(self):
        h = cab_like(1024, 7)
        x = np.zeros(32 * 40, np.float32); x[0] = 1.0
        y = self.run_c(h, x)
        self.assertLess(np.max(np.abs(y[:1024] - h)), 1e-6)            # sample 0 out = h[0]: no added delay
        self.assertLess(np.max(np.abs(y[1024:])), 1e-6)
        x = np.zeros(32 * 40, np.float32); x[77] = 1.0                    # mid-block impulse
        y = self.run_c(h, x)
        self.assertLess(np.max(np.abs(y[77:77 + 1024] - h)), 1e-6)

    def test_partitions_and_truncation(self):
        for taps, parts in ((1, 1), (32, 1), (33, 2), (512, 16), (1024, 32), (2000, 32)):
            h = np.ones(taps, np.float32)
            self.c.ir_set(self.ptr(h), taps)
            self.assertEqual(self.c.ir_parts(), parts, taps)

    def test_dry_wet(self):
        h = cab_like(256, 9)
        r = np.random.default_rng(4)
        x = r.standard_normal(32 * 50).astype(np.float32)
        wet = self.run_c(h, x, 1.0, 0.0)
        mix = self.run_c(h, x, 0.25, 0.75)
        self.assertLess(np.max(np.abs(mix - (0.75 * x + 0.25 * wet))), 1e-5)
        self.assertTrue(np.array_equal(self.run_c(h, x, 0.0, 1.0), x))  # fully dry: the input, bit for bit

    def test_check_crc(self):
        """fw/dsp/ir_check.h, the pedal's !sVIR: the RT1062 must print this CRC (kernel_lab.py --effects-only)."""
        self.c.ir_check_crc.restype = ctypes.c_uint
        self.assertEqual(self.c.ir_check_crc(), 0xe70fa0fc)

    def test_memory(self):
        self.assertLessEqual(self.c.ir_sizes(0) + self.c.ir_sizes(1), 17200)   # per channel; two fit ITCM


if __name__ == '__main__':
    unittest.main()
