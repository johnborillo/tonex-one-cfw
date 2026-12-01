"""A2 kernel optimisation options are bit-identical on a Cortex-M7 (QEMU mps2-an500), with
32-frame and varied (1..32) block sizes. Skipped where QEMU or the ARM toolchain is missing."""
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('qemu-system-arm') and shutil.which('arm-none-eabi-gcc'), 'needs qemu-system-arm + arm-none-eabi-gcc')
class QemuA2(unittest.TestCase):
    def test_all_options_bit_identical(self):
        for seed in (1, 2):
            r = subprocess.run([sys.executable, str(ROOT / 'tools/qemu_a2/run.py'), '--random-weights', str(seed), '--frames', '9600',
                                '--varied', '--opts', '0', '1', '2', '4', '8', '16', '32', '64', '47', '127', '255', '191'],
                               capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout.count('varied=same'), 12, r.stdout)
            self.assertNotIn('MISMATCH', r.stdout)


if __name__ == '__main__':
    unittest.main()
