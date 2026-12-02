#!/usr/bin/env python3
"""Listening renders of the pedal chain on the host: DI -> [gate] -> [compressor] -> NAM A2-Lite
(the pedal's kernel) -> [stereo reverb] -> stereo 32-bit float WAV, at the pedal's native level.
    python3 tools/render_fx.py --nam A.nam --out clip.wav [--di di.wav] [--gate -55] [--comp -24:4]
        [--reverb DECAY:WET_DB[:DAMP_HZ[:PREDELAY_MS]]]
Every stage is the exact C the firmware uses (fw/dsp), so this is what the pedal will compute."""
import argparse, ctypes, struct, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import nam_conformance as nc  # noqa: E402

def lib(d, src, name, defines=()):
    so = Path(d) / name
    subprocess.run(['cc', '-std=c11', '-O2', '-ffp-contract=fast', '-mfma', '-shared', '-fPIC', *[f'-D{v}' for v in defines], '-I', str(ROOT / 'fw/dsp'),
                    str(ROOT / 'tools/tests' / src), '-o', str(so), '-lm'], check=True)
    return ctypes.CDLL(str(so))

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--nam', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--di', type=Path, help='mono 48 kHz DI (default: NAM core example input)')
    ap.add_argument('--gate', type=float, help='gate threshold dBFS (hysteresis 6, hold 50 ms, release 80 ms, range -40)')
    ap.add_argument('--comp', help='THRESHOLD_DB:RATIO (knee 6, attack 5 ms, release 120 ms, makeup = auto half the reduction)')
    ap.add_argument('--reverb', help='DECAY_S:WET_DB[:DAMP_HZ[:PREDELAY_MS]]')
    ap.add_argument('--reverb-mod', type=float, default=0, help='hall modulation depth, percent')
    ap.add_argument('--reverb-rate', type=float, default=1, help='hall LFO rate multiplier')
    ap.add_argument('--reverb-lines', type=int, choices=(2, 4), default=2, help='modulated hall lines; current RAM build uses 2 for CPU headroom')
    ap.add_argument('--reverb-depth-max', type=int, choices=(12, 24, 48), default=48, help='hall headroom, samples; current RAM build is 48')
    ap.add_argument('--spring', help='DECAY_S:WET_DB[:TONE_HZ] (exclusive with --reverb)')
    ap.add_argument('--spring-original', action='store_true', help='render the previous metallic spring for comparison')
    ap.add_argument('--spring-candidate', action='store_true', help='compatibility alias for the retuned spring')
    ap.add_argument('--reverb-low', type=float, default=1, help='hall low decay multiplier')
    ap.add_argument('--tail', type=float, default=2.0, help='seconds of silence appended (reverb tail)')
    ap.add_argument('--normalize', type=float, metavar='PEAK_DBFS', help='scale for listening (not the pedal level)')
    a = ap.parse_args()
    if a.reverb and a.spring:
        ap.error('--reverb and --spring are exclusive')
    if a.spring_candidate and a.spring_original:
        ap.error('--spring-candidate and --spring-original are exclusive')
    if a.spring_original and not a.spring:
        ap.error('--spring-original requires --spring')
    if a.spring_candidate and not a.spring:
        ap.error('--spring-candidate requires --spring')
    di = nc.read_wav_mono(a.di) if a.di else nc.read_wav_mono(nc.CORE / 'example_audio/input.wav')
    di += [0.0] * int(a.tail * nc.RATE)
    if not nc.KERNEL.exists():
        nc.setup()
    sys.path.insert(0, str(ROOT / 'deskkit'))
    from capture_protocol import convert_model
    with tempfile.TemporaryDirectory() as d:
        x = (ctypes.c_float * len(di))(*di)
        if a.gate is not None or a.comp:
            dyn = lib(d, 'dynamics_host.c', 'dyn.so')
            if a.gate is not None:
                dyn.gate_init.argtypes = [ctypes.c_float] * 5
                dyn.gate_init(a.gate, 6, 50, 80, -40); dyn.gate_run(x, len(di))
            if a.comp:
                thr, ratio = (float(v) for v in a.comp.split(':'))
                dyn.comp_init.argtypes = [ctypes.c_float] * 6
                dyn.comp_init(thr, ratio, 6, 5, 120, 0); dyn.comp_run(x, len(di))
        w = Path(d) / 'w.f32'; w.write_bytes(convert_model(a.nam.read_bytes(), a.nam.stem)[0])
        amp = nc.run(lambda i, o: [str(nc.KERNEL), str(w), i, o], list(x), d)
        amp = [v * 10 ** (-18 / 20) for v in amp]                 # the pedal's fixed native -18 dB output
        L = (ctypes.c_float * len(amp))(*amp); R = (ctypes.c_float * len(amp))(*amp)
        if a.reverb:
            rv = lib(d, 'reverb_host.c', 'rv.so', [f'RV_MOD_MAX={a.reverb_depth_max}u', f'RV_MOD_LINES={a.reverb_lines}'])
            p = [float(v) for v in a.reverb.split(':')] + [6000.0, 12.0][len(a.reverb.split(':')) - 2:]
            rv.rv_init_hall.argtypes = [ctypes.c_float] * 7
            rv.rv_init_hall(p[0], p[2], p[1], p[3], a.reverb_mod, a.reverb_rate, a.reverb_low); rv.rv_run(L, R, len(amp))
        if a.spring:
            sp = lib(d, 'spring_host.c', 'sp.so', ['SPRING_ORIGINAL'] if a.spring_original else [])
            p = [float(v) for v in a.spring.split(':')]
            if len(p) == 2: p.append(6000.0)
            if len(p) != 3: ap.error('--spring expects DECAY:WET_DB[:TONE_HZ]')
            sp.sp_init.argtypes = [ctypes.c_float] * 3
            sp.sp_init(p[0], p[2], p[1]); sp.sp_run(L, R, len(amp))
        k = 1.0
        if a.normalize is not None:
            k = 10 ** (a.normalize / 20) / max(max(abs(v) for v in L), max(abs(v) for v in R))
        data = b''.join(struct.pack('<ff', l * k, r * k) for l, r in zip(L, R))
        fmt = struct.pack('<HHIIHH', 3, 2, nc.RATE, nc.RATE * 8, 8, 32)
        a.out.write_bytes(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(data)) + b'WAVE' + b'fmt ' +
                          struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(data)) + data)
    print('wrote', a.out)

if __name__ == '__main__':
    main()
