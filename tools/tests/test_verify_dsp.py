"""Analysis helpers of deskkit/verify_dsp.py (no hardware)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'deskkit'))
import verify_dsp as v  # noqa: E402


def firmware_vector(seed, n):
    words = []
    for _ in range(n):
        seed = v.lcg_next(seed)
        words.append(v.test_word(seed))
    return words


class VerifyDspTest(unittest.TestCase):
    def test_test_vector_continuity(self):
        words = firmware_vector(1, 4200)[100:4196]
        self.assertTrue(v.check_test_vector(words))
        with self.assertRaises(ValueError):
            v.check_test_vector(words[:2000] + words[2001:] + words[:1])

    def test_lagged_exact_and_clamp(self):
        words = firmware_vector(5, 4096)
        out = [0] * 64 + [v.expected_word(w, -2, 2) for w in words[:-64]]
        pairs = list(zip(words, out))
        self.assertGreater(v.check_lagged(pairs, -2, 2), 0)
        pairs[1000] = (pairs[1000][0], pairs[1000][1] ^ 0x100)
        with self.assertRaises(ValueError):
            v.check_lagged(pairs, -2, 2)

    def test_expected_word_floors_like_dry_shift(self):
        self.assertEqual(v.expected_word(-0x300, 2, 0), -0x300 >> 2)
        self.assertEqual(v.expected_word(0x7FFFFF00, -1, 0), v.LIMIT)
        self.assertEqual(v.expected_word(-0x80000000, 0, 0), -v.LIMIT)

    def test_parse_pairs_and_status(self):
        report = ''.join(f'CAP {i} {i * 256:08x} {(-i * 64) & 0xFFFFFFFF:08x}\r\n' for i in range(4096))
        pairs = v.parse_pairs(report)
        self.assertEqual(pairs[3], (768, -192))
        with self.assertRaises(ValueError):
            v.parse_pairs(report.split('CAP 4095')[0])
        d = v.parse_dsp('DSP mode=deferred src=test proc=gain+6dB late=0 proc_max=1234')
        self.assertEqual((d['mode'], d['late'], d['proc_max']), ('deferred', 0, 1234))


if __name__ == '__main__':
    unittest.main()
