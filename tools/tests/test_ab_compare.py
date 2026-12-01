"""A/B compare (tools/ab_compare.py) on synthetic recordings: it must recover the latency and
level, call an identical model identical, and clearly flag a different one."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))

try:
    import numpy as np
except ImportError:                                   # pragma: no cover
    np = None


@unittest.skipUnless(np is not None, 'needs numpy')
class AbCompare(unittest.TestCase):
    def setUp(self):
        import ab_compare
        self.ab = ab_compare
        r = np.random.default_rng(1)
        n = 48000 * 2
        t = np.arange(n) / 48000
        di = 0.3 * np.sin(2 * np.pi * 110 * t) * np.exp(-3 * (t % 0.5)) + 0.01 * r.standard_normal(n)
        self.nam = np.tanh(3 * di)                                    # stand-in for the model output
        self.other = np.tanh(6 * di) * 0.7                            # a different "amp"
        self.n = n

    def recording(self, y, lag, gain, noise_db):
        r = np.random.default_rng(2)
        rec = np.zeros(self.n + 24000)
        rec[lag:lag + self.n] = gain * y
        return rec + 10 ** (noise_db / 20) * r.standard_normal(len(rec))

    def test_identical_model_recovers_lag_gain(self):
        res, _, _ = self.ab.compare(self.nam, self.recording(self.nam, 1234, 0.37, -90))
        self.assertEqual(res['lag_samples'], 1234)
        self.assertAlmostEqual(res['gain'], 0.37, delta=0.001)
        self.assertLess(res['diff_db_re_signal'], -60)
        self.assertTrue(all(abs(v) < 0.2 for v in res['tone_pedal_minus_nam_db'].values()))

    def test_different_model_is_flagged(self):
        res, _, _ = self.ab.compare(self.nam, self.recording(self.other, 800, 0.5, -90))
        self.assertGreater(res['diff_db_re_signal'], -25)


if __name__ == '__main__':
    unittest.main()
