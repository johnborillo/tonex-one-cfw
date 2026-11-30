"""tools/prepare_a2_model.py shape validation and weight permutation (no upstream files)."""
from pathlib import Path
import copy
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_a2_model as p  # noqa: E402


def a2_model(c=3):
    layer = {'input_size': 1, 'condition_size': 1, 'channels': c, 'bottleneck': c,
             'kernel_sizes': list(p.KERNELS), 'dilations': list(p.DILATIONS),
             'activation': [{'type': 'LeakyReLU', 'negative_slope': 0.01}] * 23,
             'gating_mode': ['none'] * 23, 'secondary_activation': [None] * 23,
             'head1x1': {'active': False, 'out_channels': 1, 'groups': 1},
             'layer1x1': {'active': True, 'groups': 1},
             'head': {'out_channels': 1, 'kernel_size': 16, 'bias': True}}
    return {'architecture': 'WaveNet', 'sample_rate': 48000,
            'config': {'layers': [layer], 'head': None, 'head_scale': 0.01},
            'weights': [float(i) for i in range(p.weight_count(c))]}


class PrepareA2Test(unittest.TestCase):
    def test_counts_match_upstream_example(self):
        self.assertEqual(p.weight_count(3), 1871)
        self.assertEqual(p.weight_count(8), 12146)

    def test_accepts_a2_and_rejects_variants(self):
        self.assertEqual(p.check_a2(a2_model(3)), 3)
        self.assertEqual(p.check_a2(a2_model(8)), 8)
        for mutate in (lambda m: m['config']['layers'][0].update(gating_mode=['gated'] * 23),
                       lambda m: m['config']['layers'][0].update(dilations=[1] * 23),
                       lambda m: m['config']['layers'][0].update(bottleneck=4),
                       lambda m: m['config'].update(condition_dsp={'x': 1}),
                       lambda m: m['weights'].pop()):
            m = copy.deepcopy(a2_model(3))
            mutate(m)
            with self.assertRaises(ValueError):
                p.check_a2(m)

    def test_permutation_is_a_bijection_with_expected_first_layer(self):
        c = 3
        w = list(range(p.weight_count(c)))
        out = p.permute(w, c)
        self.assertEqual(sorted(out), w)
        self.assertEqual(out[:3], [0, 1, 2])                       # rechannel
        # upstream conv order i, j, k (K=6): element (i=0, j=1, k=2) is stream index 3 + 0*18 + 1*6 + 2
        self.assertEqual(out[3 + 2 * 9 + 0 * 3 + 1], 3 + 1 * 6 + 2)
        self.assertEqual(out[-2:], w[-2:])                         # head bias, head_scale


if __name__ == '__main__':
    unittest.main()
