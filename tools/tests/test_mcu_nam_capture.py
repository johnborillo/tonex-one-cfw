import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('check_mcu',Path(__file__).resolve().parents[1]/'check_mcu_nam.py')
mcu=importlib.util.module_from_spec(spec);spec.loader.exec_module(mcu)


class McuNamCaptureTests(unittest.TestCase):
    def fixture(self):
        return {'model_sha256':'a'*64,'reference_revision':'b'*40,'hidden':3,'weights':70,'sample_rate':48000}

    def capture(self):
        return ('NAM_BENCH hidden=3 weights=70 rate=48000 frames=32 blocks=1024 '
                'cpu_hz=600000000 avg_cycles=32000 max_cycles=64000 deadline_cycles=400000\n'
                +'NAM_MODEL sha256='+'a'*64+' revision='+'b'*40+'\n'
                +''.join(f'NAM_OUT {i} 00000000\n' for i in range(256))+'NAM_END 256\n')

    def test_complete(self):
        meta,output=mcu.parse_capture(self.capture(),self.fixture())
        self.assertEqual(len(output),256);self.assertEqual(meta['rate'],48000)

    def test_missing_output(self):
        with self.assertRaises(ValueError):mcu.parse_capture(self.capture().replace('NAM_OUT 5 00000000\n',''),self.fixture())

    def test_wrong_model(self):
        f=self.fixture();f['model_sha256']='c'*64
        with self.assertRaises(ValueError):mcu.parse_capture(self.capture(),f)

    def test_nonfinite_output(self):
        with self.assertRaises(ValueError):mcu.parse_capture(self.capture().replace('NAM_OUT 5 00000000','NAM_OUT 5 7fc00000'),self.fixture())

    def test_inconsistent_clock(self):
        with self.assertRaises(ValueError):mcu.parse_capture(self.capture().replace('deadline_cycles=400000','deadline_cycles=800000'),self.fixture())


if __name__=='__main__':unittest.main()
