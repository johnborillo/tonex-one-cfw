"""Host checks for fw/dsp/dsp_block.h (compiled with the host C compiler)."""
from fractions import Fraction
import math
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
LIMIT = 0x7FFFFF00


def dry_word(word, shift, gain_steps):
    """Exact product with 6 dB-step gains, floored like the dry path's arithmetic shift."""
    value = math.floor(Fraction(word) * Fraction(2) ** (gain_steps - shift))
    return max(-LIMIT, min(LIMIT, value))


@unittest.skipUnless(shutil.which('cc'), 'host C compiler required')
class DspBlockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = Path(cls.tmp.name) / 'dsp_block_host'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-I', str(ROOT / 'fw/dsp'),
                        str(ROOT / 'tools/tests/dsp_block_host.c'), '-o', str(cls.exe)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def ring(self, delay, frames=640):
        out = subprocess.run([str(self.exe), 'ring', str(delay), str(frames)], capture_output=True, text=True, check=True).stdout
        rows = [tuple(map(int, line.split()[1:])) for line in out.splitlines() if line.startswith('Y ')]
        late = int(out.split('LATE ')[1])
        return rows, late

    def test_inline_and_on_time_processing_has_exact_two_block_latency(self):
        for delay in (0, 1, 31):
            rows, late = self.ring(delay)
            self.assertEqual(late, 0, delay)
            self.assertTrue(all(match for _, match, _ in rows), delay)

    def test_late_block_is_whole_block_of_zeros_never_partial(self):
        rows, late = self.ring(33)    # processing finishes after its playback started
        self.assertGreater(late, 0)
        for start in range(64, len(rows), 32):
            block = rows[start:start + 32]
            self.assertTrue(all(zero for _, _, zero in block), start)

    def test_model_equals_dry_shift_for_processor_bypass(self):
        for word in (0x7FFFFF00, -0x80000000, 12345 * 256, -12345 * 256, -256):
            for shift in range(-2, 9):
                dry = word >> shift if shift >= 0 else word * (1 << -shift)
                self.assertEqual(dry_word(word, shift, 0), max(-LIMIT, min(LIMIT, dry)))

    def test_conversion_matches_dry_integer_path(self):
        rng = random.Random(7)
        cases = []
        for _ in range(4000):
            word = (rng.randrange(-(1 << 23), 1 << 23)) * 256
            cases.append((word, rng.randrange(-2, 9), rng.choice((0, 0, 1, 2, -1, -8))))
        cases += [(0x7FFFFF00, -2, 0), (-0x80000000, 0, 0), (-0x80000000, -1, 0), (256, 8, 0), (-256, 8, 0)]
        text = ''.join(f'{w} {s} {g}\n' for w, s, g in cases)
        out = subprocess.run([str(self.exe), 'words'], input=text, capture_output=True, text=True, check=True).stdout.splitlines()
        got = [int(v) for v in out[:len(cases)]]
        want = [dry_word(*c) for c in cases]
        self.assertEqual(got, want)
        clips = sum(1 for (w, s, g) in cases if abs(w * 2.0 ** (g - s)) > LIMIT)
        self.assertEqual(out[len(cases)], f'CLIPS {clips} NONFINITE 0')
        self.assertEqual(out[len(cases) + 1], 'NF 0 0 2')


if __name__ == '__main__':
    unittest.main()
