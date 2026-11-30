#!/usr/bin/env python3
"""Check live-transport NAM fixture captures (deskkit/collect_dsp_nam.py) on the host.

The firmware resets the model, the block ring and its test-vector LCG together.
Each capture's inputs identify their absolute frame index in that stream, so the
host regenerates every input from the reset onward, runs the same kernel
(tools/nam_kernel_main.c, compiled for the host) and compares each captured output
word with the host output 64 frames earlier, at the capture's -12 dB output gain.
"""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'deskkit'))
import verify_dsp as v  # noqa: E402

OUTPUT_SHIFT = 2         # capture uses !l-12: output word = floor(y * 2^(31-2))
TOLERANCE = 1e-5         # same declared tolerance as the isolated MCU benchmark


def recover_state(words):
    """Full 32-bit LCG state that produced words[0] (low 10 bits found by search)."""
    top = (words[0] // 256) & 0x3FFFFF
    found = []
    for low in range(1024):
        s = t = (top << 10) | low
        if all(v.test_word(t := v.lcg_next(t)) == w for w in words[1:12]):
            found.append(s)
    if len(found) != 1:
        raise ValueError(f'Cannot identify test-vector state ({len(found)} candidates)')
    return found[0]


def frame_index(state, limit=50_000_000):
    """Frame n whose input word came from `state`; frame 0 uses lcg(1)."""
    s = 1
    for n in range(limit):
        s = v.lcg_next(s)
        if s == state:
            return n
    raise ValueError('State not reached from the firmware reset seed')


INPUT_TRIM_DB = 0.0  # set by --input-trim-db: firmware multiplies the model input by float32(10^(dB/20))
SLOT_INPUT_DB = 0.0  # --slot-input-db: per-amp drive; gain = float32(master gain * slot gain)
SLOT_OUTPUT_DB = 0.0  # --slot-output-db: per-amp level; out gain = float32(2^-shift * balance) * slot gain


def test_inputs(count):
    s, xs = 1, []
    f = lambda x: struct.unpack('<f', struct.pack('<f', x))[0]
    gain = f(f(10 ** (INPUT_TRIM_DB / 20)) * f(10 ** (SLOT_INPUT_DB / 20))) if (INPUT_TRIM_DB or SLOT_INPUT_DB) else None
    for _ in range(count):
        s = v.lcg_next(s)
        x = (v.test_word(s) >> 8) / 8388608.0
        if gain is not None:
            x = struct.unpack('<f', struct.pack('<f', x * gain))[0]   # float32 product, as on the MCU
        xs.append(x)
    return xs


BALANCE_DB = 0       # set by --balance-db: firmware multiplies by float32(2^-shift * float32(10^(-dB/20)))


def f32(v):
    return struct.unpack('<f', struct.pack('<f', v))[0]


def output_gain():
    g = f32(f32(10 ** (-BALANCE_DB / 20)) * 2.0 ** -OUTPUT_SHIFT) if BALANCE_DB else 2.0 ** -OUTPUT_SHIFT
    return f32(g * f32(10 ** (SLOT_OUTPUT_DB / 20))) if SLOT_OUTPUT_DB else g


def expected_word(y):
    if BALANCE_DB or SLOT_OUTPUT_DB:
        gain = output_gain()
        f = f32(f32(y) * gain) * 2.0 ** 31
        return max(-v.LIMIT, min(v.LIMIT, math.floor(f)))
    f = f32(y) * 2.0 ** (31 - OUTPUT_SHIFT)  # OUTPUT_SHIFT set by --output-db
    return max(-v.LIMIT, min(v.LIMIT, math.floor(f)))


def build_kernel(directory, hidden=None):
    """Host build of the MCU kernel: the fixture, or a synthetic LSTM of `hidden` units."""
    main = 'nam_synth_main.c' if hidden else 'nam_kernel_main.c'
    exe = Path(directory) / ('nam_synth' if hidden else 'nam_kernel')
    subprocess.run(['cc', '-std=c11', '-O2', '-I', str(ROOT / 'fw/dsp'), '-I', str(ROOT / 'fw/dsp/_build'),
                    str(ROOT / 'tools' / main), '-o', str(exe), '-lm'], check=True)
    return [str(exe), str(hidden)] if hidden else [str(exe)]


def run_kernel(exe, xs, directory):
    src, dst = Path(directory) / 'in.f32', Path(directory) / 'out.f32'
    src.write_bytes(struct.pack(f'<{len(xs)}f', *xs))
    flags = [e[len('__FLAGS__'):] for e in exe if e.startswith('__FLAGS__')]
    cmd = [e for e in exe if not e.startswith('__FLAGS__')]
    subprocess.run(cmd + [str(src), str(dst)] + flags, check=True)
    return list(struct.unpack(f'<{len(xs)}f', dst.read_bytes()))


def check_capture(pairs, exe, directory):
    words = [a for a, _ in pairs]
    v.check_test_vector(words)
    start = frame_index(recover_state(words))
    ys = run_kernel(exe, test_inputs(start + len(pairs)), directory)
    exact, errors, clamped = 0, [], 0
    for i, (_, word) in enumerate(pairs):
        m = start + i - v.LAG
        y = ys[m] if m >= 0 else 0.0
        want = expected_word(y)
        exact += word == want
        if abs(want) == v.LIMIT:        # clamped: compare words only, no float error
            clamped += 1
            if word != want:
                errors.append(float('inf'))
            continue
        scale = 2.0 ** 31 * output_gain()
        errors.append(abs(word / scale - y))
    return {'capture_start_frame': start, 'samples': len(pairs), 'exact_words': exact,
            'max_abs_error': max(errors), 'rms_error': math.sqrt(sum(e * e for e in errors) / len(errors)),
            'clamped': clamped, 'output_peak': max(abs(y) for y in ys[max(0, start - v.LAG):]),
            'passed': max(errors) <= TOLERANCE}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', type=Path, nargs='+')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--synthetic-hidden', type=int, help='replay fw/dsp/nam_synth.h weights instead of the fixture')
    parser.add_argument('--kernel', type=Path, help='prebuilt host kernel (e.g. tools/nam_a2_main.c build): <in.f32> <out.f32>')
    parser.add_argument('--kernel-flags', default='', help='extra argument for --kernel (nam_a2: p=prewarm, d=DC blocker)')
    parser.add_argument('--model-note', default=None, help='provenance text for the report (with --kernel)')
    parser.add_argument('--output-db', type=int, default=-12, help='firmware !l output gain during the capture (6 dB steps)')
    parser.add_argument('--input-trim-db', type=float, default=0.0, help='firmware model input trim (0.5 dB steps)')
    parser.add_argument('--slot-input-db', type=float, default=0.0, help='per-amp drive of the captured slot')
    parser.add_argument('--slot-output-db', type=float, default=0.0, help='per-amp level of the captured side')
    parser.add_argument('--balance-db', type=int, default=0, help='firmware balance attenuation (0..15 dB) on the captured side')
    parser.add_argument('--sample-rate', type=int, choices=(44100, 48000), help='actual transport rate for the report')
    parser.add_argument('--relative-tolerance', type=float, help='pass if max error <= this x output peak (instead of 1e-5 absolute)')
    args = parser.parse_args()
    global OUTPUT_SHIFT
    if args.output_db % 6:
        parser.error('--output-db must be a multiple of 6')
    OUTPUT_SHIFT = -args.output_db // 6
    global BALANCE_DB, INPUT_TRIM_DB, SLOT_INPUT_DB, SLOT_OUTPUT_DB
    BALANCE_DB = args.balance_db
    INPUT_TRIM_DB = args.input_trim_db
    SLOT_INPUT_DB = args.slot_input_db
    SLOT_OUTPUT_DB = args.slot_output_db
    if args.kernel:
        fixture = {'model': args.model_note or str(args.kernel)}
    elif args.synthetic_hidden:
        fixture = {'model': 'synthetic untrained LSTM (fw/dsp/nam_synth.h)', 'hidden': args.synthetic_hidden}
    else:
        fixture = json.loads((ROOT / 'fw/dsp/_build/fixture.json').read_text())
    report = {'fixture': fixture, 'tolerance_max_abs': TOLERANCE, 'latency_frames': v.LAG,
              'sample_rate': args.sample_rate,
              'scope': 'live block transport, deferred scheduling, deterministic test vector, '
                       'DAC words zero; numerical agreement only, not a sound/latency claim',
              'captures': {}}
    with tempfile.TemporaryDirectory() as directory:
        exe = [str(args.kernel.resolve())] if args.kernel else build_kernel(directory, args.synthetic_hidden)
        if args.kernel and args.kernel_flags:
            exe = exe + ['__FLAGS__' + args.kernel_flags]
        for path in args.captures:
            result = check_capture(v.parse_pairs(path.read_text()), exe, directory)
            if args.relative_tolerance is not None:
                result['relative_tolerance'] = args.relative_tolerance
                result['passed'] = result['max_abs_error'] <= args.relative_tolerance * max(result['output_peak'], 1e-12)
            report['captures'][path.name] = result
            print(path.name, json.dumps(report['captures'][path.name]), flush=True)
    report['passed'] = all(c['passed'] for c in report['captures'].values())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
