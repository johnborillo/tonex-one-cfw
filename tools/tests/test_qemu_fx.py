"""Effects (reverb, EQ, cab IR, gate, compressor) and the EQ view analyser give the same bits on QEMU's Cortex-M7 (firmware flags, -Os and
-O3) as on x86. Skipped where QEMU or the ARM toolchain is missing."""
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('qemu-system-arm') and shutil.which('arm-none-eabi-gcc'), 'needs qemu-system-arm + arm-none-eabi-gcc')
class QemuFx(unittest.TestCase):
    def test_effects_bit_identical_on_m7(self):
        for fx in ('reverb', 'reverb_mod', 'reverb_wide', 'geq', 'ir', 'gate', 'comp', 'spectrum'):
            r = subprocess.run([sys.executable, str(ROOT / 'tools/qemu_a2/fx_cost.py'), fx, '--frames', '24000' if fx in ('reverb_mod', 'reverb_wide') else '9600'],
                               capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(r.stdout.count('bit-identical to x86: yes'), 2, r.stdout)


if __name__ == '__main__':
    unittest.main()
