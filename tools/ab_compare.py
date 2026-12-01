#!/usr/bin/env python3
"""A/B: the pedal's recorded analog output (deskkit/ab_record.py) against desktop NAM Lite for the
same DI at the same digital input level.

    python3 tools/ab_compare.py --record ab-1 --nam CAPTURE.nam [--loopback loop-1] --output-dir abc-1

1. Renders the played DI through official NeuralAmpModelerCore (Lite, prewarm), scaled so its
   peak equals the pedal's measured input peak (the model is nonlinear: level matters).
2. Aligns the recording to the render (cross-correlation: pedal + interface latency) and fits the
   gain (analog output level is unknown), then reports the residual: ESR (NAM's metric),
   difference level, and per-1/3-octave tone differences. With --loopback (interface out -> in,
   no pedal), the interface's own tone is reported and subtracted per band.
3. Writes level-matched, aligned WAVs: desktop_nam.wav, pedal.wav, and a blind pair X.wav / Y.wav
   (which is which: report.json, look after listening).
Limits: the pedal hears the DI through the interface output and its analog input (small tone and
phase changes the digital render does not have); the per-band table shows where differences sit.
"""
import argparse
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RATE = 48000


def read_wav(path, channel=0):
    import numpy as np
    import struct
    import wave
    raw = Path(path).read_bytes()
    if raw[20:22] == b'\x03\x00':                                     # float32 WAV (ab_record.py output)
        ch = struct.unpack('<H', raw[22:24])[0]
        data = raw[raw.index(b'data') + 8:]
        return np.frombuffer(data, dtype='<f4').reshape(-1, ch)[:, channel].astype(np.float64)
    with wave.open(str(path)) as w:
        ch, width, n = w.getnchannels(), w.getsampwidth(), w.getnframes()
        b = w.readframes(n)
    if width == 2:
        x = np.frombuffer(b, dtype='<i2') / 32768.0
    else:
        u = np.frombuffer(b, dtype=np.uint8).reshape(-1, 3)
        x = (u[:, 0].astype(np.int32) | (u[:, 1].astype(np.int32) << 8) | (u[:, 2].astype(np.int32) << 16))
        x = np.where(x >= 1 << 23, x - (1 << 24), x) / 8388608.0
    return x.reshape(-1, ch)[:, channel].astype(np.float64)


def align(ref, rec, max_lag):
    """Lag (samples, rec later than ref) maximising the cross-correlation."""
    import numpy as np
    n = 1 << int(np.ceil(np.log2(len(ref) + len(rec))))
    c = np.fft.irfft(np.fft.rfft(rec, n) * np.conj(np.fft.rfft(ref, n)), n)
    lags = np.concatenate([c[:max_lag + 1]])
    return int(np.argmax(np.abs(lags)))


def bands(x):
    import numpy as np
    N = 8192
    win = np.hanning(N)
    segs = [x[s:s + N] * win for s in range(0, len(x) - N + 1, N // 2)]
    p = np.mean([np.abs(np.fft.rfft(s)) ** 2 for s in segs], axis=0)
    f = np.fft.rfftfreq(N, 1 / RATE)
    out = {}
    for i in range(29):
        c = 31.5 * 2 ** (i / 3)
        m = (f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))
        if m.any():
            out[f'{c:.0f}'] = float(10 * np.log10(p[m].sum() + 1e-30))
    return out


def compare(nam_out, recorded, max_lag=RATE // 2, active=None):
    """Align + gain-fit `recorded` to `nam_out`; returns metrics and the aligned, scaled pair."""
    import numpy as np
    lag = align(nam_out, recorded, max_lag)
    rec = recorded[lag:lag + len(nam_out)]
    ref = nam_out[:len(rec)]
    sel = slice(None) if active is None else active
    g = float(np.dot(rec[sel], ref[sel]) / np.dot(ref[sel], ref[sel]))
    ref_g = g * ref
    e = rec - ref_g
    esr = float(np.sum(e[sel] ** 2) / np.sum(ref_g[sel] ** 2))
    br, bn = bands(rec[sel]), bands(ref_g[sel])
    top = max(bn.values())
    tone = {k: round(br[k] - bn[k], 2) for k in bn if bn[k] > top - 50}   # bands with real energy
    return {'lag_samples': lag, 'lag_ms': round(1000 * lag / RATE, 3), 'gain': g, 'esr': esr,
            'diff_db_re_signal': round(10 * np.log10(esr + 1e-30), 2), 'tone_pedal_minus_nam_db': tone}, ref_g, rec


def main():
    import numpy as np
    sys.path.insert(0, str(ROOT / 'tools'))
    import nam_conformance as nc
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--record', type=Path, required=True)
    ap.add_argument('--nam', type=Path, required=True)
    ap.add_argument('--loopback', type=Path)
    ap.add_argument('--channel', type=int, default=0, help='recorded channel holding the pedal output')
    ap.add_argument('--output-dir', type=Path, required=True)
    a = ap.parse_args()
    a.output_dir.mkdir(parents=True, exist_ok=True)
    if not nc.ORACLE.exists():
        nc.setup()
    meta = json.loads((a.record / 'meta.json').read_text())
    played = read_wav(a.record / 'played.wav')
    recorded = read_wav(a.record / 'recorded.wav', a.channel)
    if 'pedal_input_peak_dbfs' not in meta:
        raise SystemExit('meta.json has no pedal input peak (was this a loopback run?)')
    scale = 10 ** ((meta['pedal_input_peak_dbfs'] - 20 * np.log10(np.max(np.abs(played)) + 1e-12)) / 20)
    with tempfile.TemporaryDirectory() as d:
        nam_out = np.array(nc.run(lambda i, o: [str(nc.ORACLE), str(a.nam), i, o, 'lite', 'prewarm'],
                                  list((played * scale).astype(np.float32)), d))
    active = np.abs(played) > 1e-4                                          # where the DI plays
    act = np.convolve(active.astype(float), np.ones(4800), 'same') > 0      # plus the decay after notes
    res, ref_g, rec = compare(nam_out, recorded, active=act[:len(nam_out)])
    report = {'record': str(a.record), 'capture': a.nam.stem, 'model': 'NAM A2 Lite (official core, pinned)',
              'input_scale_db': round(20 * np.log10(scale), 2), 'pedal_params': meta.get('pedal_params'), **res}
    if meta.get('pedal_params'):
        import re
        regs = dict((int(k, 16), int(v)) for k, v in re.findall(r'([0-9a-f]{2})=(-?\d+)', meta['pedal_params']))
        off = {0x12: 0, 0x13: 0, 0x1A: 0, 0x1B: 0, 0x20: 0, 0x28: 0, 0x30: 0}
        changed = [hex(k) for k, v in off.items() if regs.get(k, 0) != v]
        report['warning'] = f'pedal EQ/effects not neutral during the recording: {changed}' if changed else None
    if a.loopback:
        lp, lr = read_wav(a.loopback / 'played.wav'), read_wav(a.loopback / 'recorded.wav', a.channel)
        lres, _, _ = compare(lp, lr)
        report['interface'] = {'esr': lres['esr'], 'tone_db': lres['tone_pedal_minus_nam_db']}
        report['tone_not_explained_by_interface_db'] = {k: round(v - lres['tone_pedal_minus_nam_db'].get(k, 0.0), 2)
                                                        for k, v in res['tone_pedal_minus_nam_db'].items()}
    peak = max(np.max(np.abs(ref_g)), np.max(np.abs(rec)))
    k = 10 ** (-3 / 20) / peak
    import struct
    def wav(path, x):
        data = np.asarray(x * k, dtype='<f4').tobytes()
        fmt = struct.pack('<HHIIHH', 3, 1, RATE, RATE * 4, 4, 32)
        path.write_bytes(b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE' + b'fmt ' + struct.pack('<I', 16) + fmt +
                         b'data' + struct.pack('<I', len(data)) + data)
    wav(a.output_dir / 'desktop_nam.wav', ref_g); wav(a.output_dir / 'pedal.wav', rec)
    x_is_pedal = random.SystemRandom().random() < 0.5
    wav(a.output_dir / 'X.wav', rec if x_is_pedal else ref_g); wav(a.output_dir / 'Y.wav', ref_g if x_is_pedal else rec)
    report['blind'] = {'X': 'pedal' if x_is_pedal else 'desktop NAM', 'Y': 'desktop NAM' if x_is_pedal else 'pedal'}
    (a.output_dir / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f'{a.nam.stem}: latency {res["lag_ms"]} ms, difference {res["diff_db_re_signal"]} dB re signal (ESR {res["esr"]:.4f})')
    print('tone pedal - desktop NAM (dB):', res['tone_pedal_minus_nam_db'])
    if report.get('warning'):
        print('WARNING:', report['warning'])
    print('listen: X.wav / Y.wav (answer in report.json), or desktop_nam.wav / pedal.wav')


if __name__ == '__main__':
    main()
