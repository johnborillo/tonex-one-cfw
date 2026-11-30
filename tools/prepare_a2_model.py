#!/usr/bin/env python3
"""Export one A2 WaveNet (A2-Lite: 3 channels, A2-Full: 8) for fw/dsp/nam_a2.h.

Accepts a plain WaveNet .nam or an A2 SlimmableContainer (Lite + Full submodels).
Validates the exact A2 shape (same checks as upstream wavenet/a2_fast.cpp
is_a2_shape), permutes the upstream weight stream into the kernel layout, and
writes:
  <out>/nam_a2_model.h        weights + metadata for firmware/host builds
  <out>/a2_submodel.nam       the selected submodel as a standalone WaveNet .nam
                              (input for the unmodified upstream reference)
  <out>/a2_model.json         provenance (source hash, submodel, rate, counts)
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct

KERNELS = [6] * 14 + [15, 15] + [6] * 7
DILATIONS = [1, 3, 7, 17, 41, 101, 239] * 2 + [1, 13] + [1, 3, 7, 17, 41, 101, 239]
HEAD_K = 16


def weight_count(c):
    return c + sum(k * c * c + c + c + c * c + c for k in KERNELS) + HEAD_K * c + 2


def check_a2(model):
    """Return channel count if `model` (a WaveNet .nam dict) has the exact A2 shape."""
    if model.get('architecture') != 'WaveNet':
        raise ValueError('not a WaveNet')
    cfg = model['config']
    if len(cfg.get('layers', [])) != 1 or cfg.get('head') is not None or cfg.get('condition_dsp') is not None:
        raise ValueError('A2 requires one layer array, no post-stack head, no condition DSP')
    if cfg.get('in_channels', 1) != 1 or not isinstance(cfg.get('head_scale'), (int, float)):
        raise ValueError('A2 requires mono input and a numeric head_scale')
    la = cfg['layers'][0]
    c = la.get('channels')
    if c not in (3, 8) or la.get('bottleneck') != c:
        raise ValueError('A2 requires channels == bottleneck in {3, 8}')
    if la.get('input_size') != 1 or la.get('condition_size') != 1:
        raise ValueError('A2 requires input/condition size 1')
    if la.get('kernel_sizes') != KERNELS or la.get('dilations') != DILATIONS:
        raise ValueError('kernel sizes / dilations differ from A2')
    acts = la.get('activation')
    if not isinstance(acts, list) or len(acts) != 23 or any(
            not isinstance(a, dict) or a.get('type') != 'LeakyReLU' or abs(a.get('negative_slope', 0) - 0.01) > 1e-7
            for a in acts):
        raise ValueError('A2 requires LeakyReLU(0.01) on every layer')
    gm = la.get('gating_mode')
    if gm is not None and (len(gm) != 23 or any(g != 'none' for g in gm)):
        raise ValueError('gated layers are not A2')
    if la.get('gated') is True:
        raise ValueError('gated layers are not A2')
    sa = la.get('secondary_activation')
    if sa is not None and (len(sa) != 23 or any(x is not None for x in sa)):
        raise ValueError('secondary activations are not A2')
    if isinstance(la.get('head1x1'), dict) and la['head1x1'].get('active'):
        raise ValueError('head1x1 is not A2')
    l1 = la.get('layer1x1')
    if not isinstance(l1, dict) or not l1.get('active') or l1.get('groups', 1) != 1:
        raise ValueError('A2 requires an active, ungrouped layer1x1')
    head = la.get('head')
    if not isinstance(head, dict) or head.get('out_channels') != 1 or head.get('kernel_size') != HEAD_K \
            or head.get('head_dilation', 1) != 1 or not head.get('bias'):
        raise ValueError('A2 head must be out=1, kernel 16, bias')
    for key in ('conv_pre_film', 'conv_post_film', 'input_mixin_pre_film', 'input_mixin_post_film',
                'activation_pre_film', 'activation_post_film', 'layer1x1_post_film', 'head1x1_post_film'):
        v = la.get(key)
        if v not in (None, False) and not (isinstance(v, dict) and not v.get('active', False)):
            raise ValueError('FiLM is not A2')
    if la.get('groups_input', 1) != 1 or la.get('groups_input_mixin', 1) != 1 or la.get('slimmable') is not None:
        raise ValueError('grouped/slimmable layers are not A2')
    w = model['weights']
    if len(w) != weight_count(c) or not all(math.isfinite(x) for x in w):
        raise ValueError(f'expected {weight_count(c)} finite weights, got {len(w)}')
    rate = model.get('sample_rate')
    if not isinstance(rate, (int, float)) or not 8000 <= rate <= 192000:
        raise ValueError('known sample rate required')
    return c


def permute(w, c):
    """Upstream stream order -> kernel layout (see fw/dsp/nam_a2.h)."""
    it = iter(w)
    out = [next(it) for _ in range(c)]                                   # rechannel
    for k_size in KERNELS:
        conv = [[[0.0] * c for _ in range(c)] for _ in range(k_size)]   # [k][i][j]
        for i in range(c):
            for j in range(c):
                for k in range(k_size):
                    conv[k][i][j] = next(it)
        out += [v for tap in conv for row in tap for v in row]
        out += [next(it) for _ in range(c)]                              # conv bias
        out += [next(it) for _ in range(c)]                              # input mixin
        out += [next(it) for _ in range(c * c)]                          # layer1x1 [i][j]
        out += [next(it) for _ in range(c)]                              # layer1x1 bias
    head = [[0.0] * c for _ in range(HEAD_K)]
    for j in range(c):
        for k in range(HEAD_K):
            head[k][j] = next(it)
    out += [v for tap in head for v in tap]
    out += [next(it), next(it)]                                          # head bias, head_scale
    if next(it, None) is not None:
        raise ValueError('trailing weights')
    return out


def select(model, channels):
    if model.get('architecture') == 'SlimmableContainer':
        for index, sub in enumerate(model['config']['submodels']):
            m = sub['model']
            if m.get('architecture') == 'WaveNet' and m['config']['layers'][0].get('channels') == channels:
                m = dict(m)
                m.setdefault('sample_rate', model.get('sample_rate'))
                return m, f'submodels[{index}] (max_value={sub.get("max_value")})'
        raise ValueError(f'no {channels}-channel WaveNet submodel in container')
    return model, 'top-level WaveNet'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', type=Path)
    parser.add_argument('--channels', type=int, choices=(3, 8), default=3)
    parser.add_argument('--output-dir', type=Path, default=Path('fw/dsp/_build'))
    args = parser.parse_args()
    raw = args.model.read_bytes()
    model, where = select(json.loads(raw), args.channels)
    c = check_a2(model)
    weights = [struct.unpack('<f', struct.pack('<f', v))[0] for v in model['weights']]
    permuted = permute(weights, c)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256(raw).hexdigest()
    rate = int(model['sample_rate'])
    text = ('/* Generated by tools/prepare_a2_model.py; never edit. Kernel layout, see nam_a2.h. */\n'
            '#ifndef TONEX_NAM_A2_MODEL_H\n#define TONEX_NAM_A2_MODEL_H\n'
            f'#define NAM_A2_C {c}\n#include "nam_a2.h"\n'
            f'#define NAM_A2_MODEL_SHA256 "{sha}"\n#define NAM_A2_MODEL_RATE {rate}u\n'
            'static const float nam_a2_weights[NAM_A2_WEIGHTS] = {\n')
    text += '\n'.join('  ' + ', '.join(float(v).hex() + 'f' for v in permuted[i:i + 4]) + ','
                      for i in range(0, len(permuted), 4))
    text += f'\n}};\nstatic const nam_a2_model nam_a2_model_data = {{nam_a2_weights, {rate}u}};\n#endif\n'
    (args.output_dir / 'nam_a2_model.h').write_text(text)
    standalone = {k: v for k, v in model.items()}
    standalone['sample_rate'] = model['sample_rate']
    (args.output_dir / 'a2_submodel.nam').write_text(json.dumps(standalone))
    meta = {'source': args.model.name, 'source_sha256': sha, 'submodel': where, 'channels': c,
            'variant': 'A2-Lite' if c == 3 else 'A2-Full', 'weights': len(weights), 'sample_rate': rate,
            'head_scale_weight': permuted[-1], 'prewarm_samples': 1 + sum((k - 1) * d for k, d in zip(KERNELS, DILATIONS)) + HEAD_K - 1}
    (args.output_dir / 'a2_model.json').write_text(json.dumps(meta, indent=2) + '\n')
    print(json.dumps(meta, indent=2))


if __name__ == '__main__':
    main()
