"""tools/check_live_nam.py against a synthetic, firmware-equivalent capture."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import check_live_nam as c  # noqa: E402


@unittest.skipUnless(shutil.which('cc') and (ROOT / 'fw/dsp/_build/nam_fixture.h').exists(),
                     'host compiler and generated fixture required')
class CheckLiveNamTest(unittest.TestCase):
    def test_synthetic_capture_round_trip(self):
        start = 12345
        with tempfile.TemporaryDirectory() as d:
            exe = c.build_kernel(d)
            xs = c.test_inputs(start + 4096)
            ys = c.run_kernel(exe, xs, d)
            words = [c.v.test_word(s) for s in self.states(start, 4096)]
            outs = [c.expected_word(ys[start + i - 64]) for i in range(4096)]
            result = c.check_capture(list(zip(words, outs)), exe, d)
            self.assertEqual(result['capture_start_frame'], start)
            self.assertEqual(result['exact_words'], 4096)
            self.assertTrue(result['passed'])
            outs[2000] += 1 << 20
            self.assertFalse(c.check_capture(list(zip(words, outs)), exe, d)['passed'])

    def test_synthetic_model_replay(self):
        start = 777
        with tempfile.TemporaryDirectory() as d:
            exe = c.build_kernel(d, 12)
            ys = c.run_kernel(exe, c.test_inputs(start + 4096), d)
            self.assertTrue(all(abs(y) < 8 for y in ys))
            words = [c.v.test_word(s) for s in self.states(start, 4096)]
            outs = [c.expected_word(ys[start + i - 64]) for i in range(4096)]
            self.assertTrue(c.check_capture(list(zip(words, outs)), exe, d)['passed'])

    @staticmethod
    def states(start, count):
        s = 1
        for _ in range(start + 1):
            s = c.v.lcg_next(s)
        for _ in range(count):
            yield s
            s = c.v.lcg_next(s)


if __name__ == '__main__':
    unittest.main()
