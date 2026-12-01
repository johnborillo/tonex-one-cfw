"""CHECK 1 of tools/nam_conformance.py on NAM's own example A2 model: the pedal kernel equals
official NeuralAmpModelerCore (Lite) within float rounding on real guitar, sweep and noise.
Skipped until tools/_deps is set up (python3 tools/nam_conformance.py --setup ...)."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / 'tools/_deps/nam-core/example_models/A2.nam'
ORACLE = ROOT / 'tools/_deps/bin/nam_oracle'


@unittest.skipUnless(MODEL.exists() and ORACLE.exists(), 'tools/_deps (NAM core + oracle) not set up')
class NamConformance(unittest.TestCase):
    def test_pedal_kernel_is_nam_lite(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, str(ROOT / 'tools/nam_conformance.py'), '--nam', str(MODEL),
                                '--output-dir', d, '--no-wav'], capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads((Path(d) / 'report.json').read_text())
            self.assertTrue(rep['check1_passed'])
            for sig in ('di_guitar', 'di_guitar_+6dB', 'sweep_-12dBFS', 'noise_-18dBFS'):
                self.assertLessEqual(rep['captures']['A2'][sig]['check1_pedal_vs_nam_lite']['diff_db_re_signal'], -110, sig)


if __name__ == '__main__':
    unittest.main()
