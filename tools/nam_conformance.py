#!/usr/bin/env python3
"""NAM conformance: does the pedal sound like NAM? Run after every optimisation or feature.

    python3 tools/nam_conformance.py --nam A.nam [--nam B.nam ...] --output-dir conf-1 [--baseline conf-0/report.json]

For each A2 capture and test signal it runs three renders through the same input:
  pedal  = the pedal's kernel (fw/dsp/nam_a2.h, A2-Lite weights exactly as uploaded to the pedal)
  lite   = official NeuralAmpModelerCore, Lite submodel (what the pedal is meant to compute)
  full   = official NeuralAmpModelerCore, default size (what NAM players run by default)
and reports:
  CHECK 1 (pass/fail) pedal vs lite: the difference must stay below -100 dB relative to the
          signal (float rounding is ~-130 dB; -100 dB is far below audibility).
  CHECK 2 (tracked)   lite vs full: ESR (NAM's training metric), level and 1/3-octave tone
          differences: what the Lite size costs against your computer. With --baseline, any
          change > 0.1 dB / ESR x1.05 is flagged (the models are fixed, so it must not move).
WAVs (32-bit float) of input, pedal, lite and full go to OUTPUT_DIR/wav for listening.
Needs tools/_deps (fetched and built on first use; see --setup).
"""
import argparse
import json
import math
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
DEPS = ROOT / 'tools/_deps'
CORE = DEPS / 'nam-core'
CORE_REV = 'd3189ed482ded880c128bf312941266c4fa5ceec'
ORACLE = DEPS / 'bin/nam_oracle'
KERNEL = DEPS / 'bin/nam_kernel_host'
RATE = 48000
PASS_DB = -100.0


def setup():
    """Fetch NeuralAmpModelerCore at the pinned revision and build both host programs."""
    if not CORE.exists():
        subprocess.run(['git', 'clone', '-q', 'https://github.com/sdatkinson/NeuralAmpModelerCore.git', str(CORE)], check=True)
    subprocess.run(['git', '-C', str(CORE), 'checkout', '-q', CORE_REV], check=True)
    subprocess.run(['git', '-C', str(CORE), 'submodule', 'update', '--init', '--depth', '1'], check=True, capture_output=True)
    (DEPS / 'bin').mkdir(parents=True, exist_ok=True)
    if not ORACLE.exists():
        srcs = [str(p) for p in sorted((CORE / 'NAM').glob('*.cpp')) + sorted((CORE / 'NAM').glob('*/*.cpp'))]
        subprocess.run(['g++', '-std=c++20', '-O2', '-DNDEBUG', '-I', str(CORE), '-I', str(CORE / 'Dependencies/eigen'),
                        '-I', str(CORE / 'Dependencies/nlohmann'), str(ROOT / 'tools/nam_oracle.cpp'), *srcs, '-o', str(ORACLE)], check=True)
    subprocess.run(['cc', '-std=gnu11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror',
                    '-I', str(ROOT / 'fw/dsp'), str(ROOT / 'tools/nam_kernel_host.c'), '-o', str(KERNEL)], check=True)


def read_wav_mono(path):
    with wave.open(str(path)) as w:
        assert w.getnchannels() == 1 and w.getframerate() == RATE
        width, raw = w.getsampwidth(), w.readframes(w.getnframes())
    if width == 3:
        return [int.from_bytes(raw[i:i + 3], 'little', signed=True) / 8388608.0 for i in range(0, len(raw), 3)]
    if width == 2:
        return [v / 32768.0 for v in struct.unpack(f'<{len(raw) // 2}h', raw)]
    raise ValueError('16- or 24-bit WAV expected')


def write_wav_f32(path, xs):
    """32-bit float WAV (format 3), mono 48 kHz."""
    data = struct.pack(f'<{len(xs)}f', *xs)
    fmt = struct.pack('<HHIIHH', 3, 1, RATE, RATE * 4, 4, 32)
    path.write_bytes(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(data)) + b'WAVE' +
                     b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(data)) + data)


def signals():
    di = read_wav_mono(CORE / 'example_audio/input.wav')
    db = lambda xs, g: [v * 10 ** (g / 20) for v in xs]
    sweep, n = [], 4 * RATE                                    # 20 Hz..20 kHz log sweep, -12 dBFS
    k = math.log(20000 / 20)
    for i in range(n):
        t = i / RATE
        sweep.append(0.25 * math.sin(2 * math.pi * 20 * 4 / k * (math.exp(k * t / 4) - 1)))
    r = random.Random(7)
    return {
        'di_guitar': di, 'di_guitar_+6dB': db(di, 6), 'di_guitar_-12dB': db(di, -12),
        'sweep_-12dBFS': sweep,
        'impulse': [0.5] + [0.0] * (RATE - 1),
        'noise_-18dBFS': [r.gauss(0, 0.125) for _ in range(RATE)],
        'silence': [0.0] * RATE,
    }


def run(cmd, xs, d):
    src, dst = Path(d) / 'x.f32', Path(d) / 'y.f32'
    src.write_bytes(struct.pack(f'<{len(xs)}f', *xs))
    subprocess.run(cmd(str(src), str(dst)), check=True)
    return list(struct.unpack(f'<{len(xs)}f', dst.read_bytes()))


def rms(xs):
    return math.sqrt(sum(v * v for v in xs) / max(len(xs), 1))


def db(v, floor=1e-12):
    return 20 * math.log10(max(v, floor))


def spectrum_bands(xs):
    """1/3-octave band levels in dB (numpy if available, else None)."""
    try:
        import numpy as np
    except ImportError:
        return None
    x = np.asarray(xs, dtype=np.float64)
    N = 8192
    if len(x) < N:
        return None
    win = np.hanning(N)
    segs = [x[s:s + N] * win for s in range(0, len(x) - N + 1, N // 2)]
    p = np.mean([np.abs(np.fft.rfft(s)) ** 2 for s in segs], axis=0)
    f = np.fft.rfftfreq(N, 1 / RATE)
    out = {}
    for i in range(28):
        c = 31.5 * 2 ** (i / 3)
        m = (f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))
        if m.any():
            out[f'{c:.0f}'] = float(10 * np.log10(p[m].sum() + 1e-30))
    return out


def compare(a, b):
    """Difference of b against reference a: level (dB re a's RMS), ESR, max abs."""
    diff = [x - y for x, y in zip(a, b)]
    ra, rd = rms(a), rms(diff)
    return {'diff_db_re_signal': round(db(rd) - db(ra), 2) if ra > 0 else round(db(rd), 2),
            'esr': (rd * rd) / (ra * ra) if ra > 0 else None,
            'max_abs': max((abs(v) for v in diff), default=0.0),
            'level_change_db': round(db(rms(b)) - db(ra), 3) if ra > 0 else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--nam', type=Path, action='append', required=True)
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--baseline', type=Path, help='earlier report.json to compare CHECK 2 against')
    ap.add_argument('--no-wav', action='store_true')
    ap.add_argument('--setup', action='store_true', help='(re)fetch and build tools/_deps first')
    a = ap.parse_args()
    if a.setup or not ORACLE.exists() or not KERNEL.exists():
        setup()
    else:                                                     # the kernel changes often: always rebuild it
        subprocess.run(['cc', '-std=gnu11', '-O2', '-ffp-contract=fast', '-mfma', '-Wall', '-Wextra', '-Werror',
                        '-I', str(ROOT / 'fw/dsp'), str(ROOT / 'tools/nam_kernel_host.c'), '-o', str(KERNEL)], check=True)
    sys.path.insert(0, str(ROOT / 'deskkit'))
    from capture_protocol import convert_model
    a.output_dir.mkdir(parents=True, exist_ok=True)
    wavdir = a.output_dir / 'wav'
    report = {'nam_core': CORE_REV, 'pass_db': PASS_DB, 'captures': {}}
    ok = True
    sigs = signals()
    with tempfile.TemporaryDirectory() as d:
        for nam in a.nam:
            weights = Path(d) / 'w.f32'
            weights.write_bytes(convert_model(nam.read_bytes(), nam.stem)[0])
            cap = report['captures'][nam.stem] = {}
            for name, xs in sigs.items():
                pedal = run(lambda i, o: [str(KERNEL), str(weights), i, o], xs, d)
                lite = run(lambda i, o: [str(ORACLE), str(nam), i, o, 'lite', 'prewarm'], xs, d)
                full = run(lambda i, o: [str(ORACLE), str(nam), i, o, 'full', 'prewarm'], xs, d)
                c1, c2 = compare(lite, pedal), compare(full, lite)
                c1['pass'] = c1['diff_db_re_signal'] <= PASS_DB or c1['max_abs'] < 1e-6
                ok &= c1['pass']
                rec = {'check1_pedal_vs_nam_lite': c1, 'check2_lite_vs_nam_full': c2}
                if name == 'di_guitar':
                    bl, bf = spectrum_bands(lite), spectrum_bands(full)
                    if bl and bf:
                        rec['tone_lite_minus_full_db'] = {k: round(bl[k] - bf[k], 2) for k in bl}
                cap[name] = rec
                print(f'{nam.stem:28s} {name:18s} pedal-vs-NAM-lite {c1["diff_db_re_signal"]:8.1f} dB '
                      f'{"PASS" if c1["pass"] else "FAIL"}   lite-vs-full ESR {c2["esr"] if c2["esr"] is None else round(c2["esr"], 5)} '
                      f'(diff {c2["diff_db_re_signal"]} dB, level {c2["level_change_db"]} dB)', flush=True)
                if not a.no_wav and name in ('di_guitar', 'di_guitar_+6dB'):
                    wavdir.mkdir(exist_ok=True)
                    for tag, ys in (('input', xs), ('pedal', pedal), ('nam_lite', lite), ('nam_full', full)):
                        write_wav_f32(wavdir / f'{nam.stem}__{name}__{tag}.wav', ys)
    report['check1_passed'] = ok
    if a.baseline:
        base = json.loads(a.baseline.read_text())
        drift = []
        for cname, cases in report['captures'].items():
            for sname, rec in cases.items():
                old = base.get('captures', {}).get(cname, {}).get(sname)
                if not old:
                    continue
                n2, o2 = rec['check2_lite_vs_nam_full'], old['check2_lite_vs_nam_full']
                if n2['esr'] and o2['esr'] and (n2['esr'] > o2['esr'] * 1.05 or abs(n2['level_change_db'] - o2['level_change_db']) > 0.1):
                    drift.append(f'{cname}/{sname}')
        report['check2_drift'] = drift
        ok &= not drift
        print('CHECK 2 vs baseline:', 'unchanged' if not drift else f'CHANGED: {drift}')
    (a.output_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('CHECK 1 (pedal = NAM Lite):', 'PASS' if report['check1_passed'] else 'FAIL', '| report:', a.output_dir / 'report.json')
    if not ok:
        sys.exit(1)


if __name__ == '__main__':
    main()
