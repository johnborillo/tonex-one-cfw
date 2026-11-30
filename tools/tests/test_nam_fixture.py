import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('prepare_nam',Path(__file__).resolve().parents[1]/'prepare_nam_fixture.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)


class NamFixtureTests(unittest.TestCase):
    def model(self):
        return {'architecture':'LSTM','config':{'input_size':1,'hidden_size':3,'num_layers':1},
                'sample_rate':48000,'weights':[0.0]*70}

    def test_supported_shape(self):self.assertEqual(fixture.validate_model(self.model()),3)

    def test_bad_weight_count(self):
        m=self.model();m['weights'].pop()
        with self.assertRaises(ValueError):fixture.validate_model(m)

    def test_nonfinite_weight(self):
        m=self.model();m['weights'][0]=float('nan')
        with self.assertRaises(ValueError):fixture.validate_model(m)

    def test_unsupported_architecture(self):
        m=self.model();m['architecture']='WaveNet'
        with self.assertRaises(ValueError):fixture.validate_model(m)

    def test_unknown_rate(self):
        m=self.model();del m['sample_rate']
        with self.assertRaises(ValueError):fixture.validate_model(m)


if __name__=='__main__':unittest.main()
