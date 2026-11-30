#!/usr/bin/env python3
"""Compare the C A2 kernel (tools/nam_a2_main.c) with unmodified upstream NAM.

Upstream reference executables are tools/nam_reference_main.cpp linked against the
pinned NeuralAmpModelerCore sources (one build without, one with NAM_ENABLE_A2_FAST);
both run with prewarm disabled and 32-frame blocks, like the kernel.
"""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile


def vectors(rate):
    def lcg_noise(n, seed=1):
        s, out = seed, []
        for _ in range(n):
            s = (1664525 * s + 1013904223) & 0xFFFFFFFF
            v = s - (1 << 32) if s >= 1 << 31 else s
            out.append(((v >> 10) * 256 >> 8) / 8388608.0)      # firmware test vector
        return out
    n = rate
    return {
        'silence': [0.0] * 8192,
        'impulse': [0.5] + [0.0] * 8191,
        'sine_1k_-12dB': [0.25 * math.sin(2 * math.pi * 1000 * i / rate) for i in range(n)],
        'sine_110_-6dB': [0.5 * math.sin(2 * math.pi * 110 * i / rate) for i in range(n)],
        'firmware_test_vector': lcg_noise(n),
        'ramp': [-1.0 + 2.0 * i / 9999 for i in range(10000)],
    }


def run_flags(exe, xs, d, extra):
    src, dst = Path(d) / 'x.f32', Path(d) / 'y.f32'
    src.write_bytes(struct.pack(f'<{len(xs)}f', *xs))
    subprocess.run(exe + [str(src), str(dst)] + extra, check=True)
    return struct.unpack(f'<{len(xs)}f', dst.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True, help='standalone a2_submodel.nam')
    parser.add_argument('--reference', type=Path, action='append', required=True)
    parser.add_argument('--rate', type=int, default=48000)
    parser.add_argument('--prewarm', action='store_true', help='upstream prewarm on both sides')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = {'model': str(args.model.name), 'prewarm': args.prewarm, 'cases': {}}
    with tempfile.TemporaryDirectory() as d:
        for name, xs in vectors(args.rate).items():
            mine = run_flags([str(args.kernel)], xs, d, ['p'] if args.prewarm else [])
            case = {'samples': len(xs), 'kernel_peak': max(abs(v) for v in mine)}
            for ref in args.reference:
                theirs = run_flags([str(ref), str(args.model)], xs, d, ['prewarm'] if args.prewarm else [])
                err = [abs(a - b) for a, b in zip(mine, theirs)]
                # Relative to the output peak, floored at 0.01 (-40 dBFS): near-silent outputs
                # (a prewarmed model idling) would otherwise turn 1e-8 differences into "large" ratios.
                peak = max(max(abs(v) for v in theirs), 0.01)
                case[ref.name] = {'max_abs_error': max(err), 'max_error_rel_peak': max(err) / peak,
                                  'rms_error': math.sqrt(sum(e * e for e in err) / len(err)), 'reference_peak': peak}
            report['cases'][name] = case
            print(name, json.dumps(case), flush=True)
    worst = max(v['max_error_rel_peak'] for c in report['cases'].values() for k, v in c.items() if isinstance(v, dict))
    report['worst_error_rel_peak'] = worst
    report['tolerance_rel_peak'] = 1e-4
    report['passed'] = worst <= 1e-4
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
