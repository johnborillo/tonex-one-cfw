#!/usr/bin/env python3
"""Machine checks for the experimental mono DSP block transport (-DTONEX_DSP image).

Loads the DSP image muted, then:
  1. exact digital checks with the deterministic test vector (DAC words are zero),
     deferred and inline scheduling, bypass/gain/clipping;
  2. a bounded synthetic-load sweep for scheduling headroom (test vector, DAC zero);
  3. an exact check and a continuity run on the real ADC input with output ON at
     -12 dB (the idle input the default passthrough already plays);
then reloads the restore image (normal passthrough). No playing/listening claim.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

LAG = 64
LIMIT = 0x7FFFFF00
NFRAMES = 4096


def signed(v):
    return v - 0x100000000 if v >= 0x80000000 else v


def parse_pairs(report):
    rows = [(int(i), signed(int(a, 16)), signed(int(b, 16)))
            for i, a, b in re.findall(r'CAP (\d+) ([0-9a-f]{8}) ([0-9a-f]{8})', report)]
    if [i for i, _, _ in rows] != list(range(NFRAMES)):
        raise ValueError(f'Incomplete capture: {len(rows)} rows')
    return [(a, b) for _, a, b in rows]


def expected_word(word, shift, gain_steps):
    """Exact product with 6 dB steps, floored like the dry path, symmetric clamp."""
    e = gain_steps - shift
    value = word << e if e >= 0 else word >> -e
    return max(-LIMIT, min(LIMIT, value))


def check_lagged(pairs, shift, gain_steps, lag=LAG):
    """out[n] must equal f(in[n-lag]) exactly; returns count of clamped samples."""
    clamped = 0
    for n in range(lag, len(pairs)):
        want = expected_word(pairs[n - lag][0], shift, gain_steps)
        if pairs[n][1] != want:
            raise ValueError(f'Sample {n}: got {pairs[n][1]:#x}, expected {want:#x}')
        clamped += abs(want) == LIMIT
    return clamped


def lcg_next(s):
    return (1664525 * s + 1013904223) & 0xFFFFFFFF


def test_word(s):
    return (signed(s) >> 10) * 256


def check_test_vector(words):
    """Inputs must be consecutive outputs of the firmware's LCG: no lost/duplicated frames."""
    top = (words[0] // 256) & 0x3FFFFF
    for low in range(1024):
        s = (top << 10) | low
        t, ok = s, True
        for w in words[1:9]:
            t = lcg_next(t)
            if test_word(t) != w:
                ok = False
                break
        if ok:
            for n, w in enumerate(words):
                if test_word(s) != w:
                    raise ValueError(f'Test-vector discontinuity at frame {n}')
                s = lcg_next(s)
            return True
    raise ValueError('Inputs are not the firmware test vector')


def parse_dsp(line):
    fields = dict(re.findall(r'(\w+)=(\S+)', line))
    return {k: (int(v) if re.fullmatch(r'-?\d+', v) else v) for k, v in fields.items()}


def main():
    import serial
    import desk_load as loader
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--restore-elf', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--continuity-seconds', type=int, default=60)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    results = {'elf_sha256': hashlib.sha256(args.elf.read_bytes()).hexdigest(),
               'restore_elf_sha256': hashlib.sha256(args.restore_elf.read_bytes()).hexdigest(),
               'tests': [], 'sweeps': {}, 'restored': False}
    log = []

    def run_load(path, muted):
        command = [sys.executable, '-B', '-u', str(Path(__file__).with_name('desk_load.py')), '--elf', str(path.resolve())]
        if muted:
            command.append('--muted')
        r = subprocess.run(command, capture_output=True, text=True, timeout=100)
        log.append(r.stdout + r.stderr)
        if r.returncode:
            raise RuntimeError(r.stdout + r.stderr)

    def status(s, seconds=1.2):
        report = loader.read_for(s, seconds)
        dsp = re.findall(r'^(DSP [^\r\n]+)\r?\n', report, re.M)      # complete lines only
        state = re.findall(r'^(\[a [^\r\n]+)\r?\n', report, re.M)
        if not dsp or not state:
            raise ValueError('Missing DSP/audio status')
        return parse_dsp(dsp[-1]), state[-1], report

    def command(s, text, **want):
        s.reset_input_buffer()
        s.write(text.encode())
        deadline = time.monotonic() + 4
        while True:
            d, state, _ = status(s, 1.1)
            if all(str(d.get(k)) == str(v) for k, v in want.items()) or time.monotonic() > deadline:
                break
        for k, v in want.items():
            if str(d.get(k)) != str(v):
                raise ValueError(f'{text}: {k}={d.get(k)} expected {v}')
        return d, state

    def capture(s):
        s.reset_input_buffer()
        s.write(b'!C')
        report = ''
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and f'CAP {NFRAMES - 1} ' not in report:
            report += loader.read_for(s, 0.3)
        return parse_pairs(report)

    def healthy(d, state, name):
        if 'err rx=0 tx=0' not in state:
            raise ValueError(f'{name}: FIFO errors: {state}')
        if d['late'] or d['nonfinite'] or d['skipped'] or d['unpublished']:
            raise ValueError(f'{name}: DSP faults: {d}')

    try:
        run_load(args.elf, True)
        with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
            s.dtr = True
            loader.read_for(s, 0.6)
            d, _, _ = status(s)
            if d.get('mode') != 'dry':
                raise ValueError('DSP image did not start in dry mode')
            loader.verify_audio(s, False)

            # 1. Exact digital checks on the deterministic test vector (DAC words zero).
            cases = [('deferred bypass', 1, -12, 0), ('deferred gain +6', 1, -12, 6),
                     ('deferred gain -48', 1, 12, -48), ('deferred clip +12/+12', 1, 12, 12),
                     ('inline bypass', 2, -12, 0), ('inline gain -6', 2, -12, -6)]
            for name, mode, out_db, proc_db in cases:
                command(s, f'!O0!l{out_db:+03d}!s{proc_db:+03d}!r1!m{mode}',
                        mode=('deferred', 'inline')[mode - 1], src='test')
                pairs = capture(s)
                check_test_vector([a for a, _ in pairs])
                clamped = check_lagged(pairs, -out_db // 6, proc_db // 6)
                d, state, _ = status(s)
                if clamped:
                    if d['clips'] == 0:
                        raise ValueError(f'{name}: clamped samples but clip counter is zero')
                    d = dict(d, clips=0)
                elif d['clips']:
                    raise ValueError(f'{name}: clip counter without clamped samples')
                healthy(d, state, name)
                if 'out=muted' not in state:
                    raise ValueError(f'{name}: output unexpectedly enabled')
                rec = {'test': name, 'source': 'test vector, DAC zero', 'mode': d['mode'], 'output_gain_db': out_db,
                       'processor_gain_db': proc_db, 'samples_checked': NFRAMES - LAG, 'latency_frames': LAG,
                       'clamped_samples': clamped, 'proc_max_cycles': d['proc_max'], 'isr_max_cycles': d['isr_max'],
                       'passed': True}
                results['tests'].append(rec)
                print(json.dumps(rec), flush=True)

            # 2. Synthetic-load headroom sweep (bounded; firmware guard clears load on failure).
            for mode, loads in ((1, (0, 50, 100, 150, 200, 250, 300, 350, 380, 400, 420, 430)),
                                (2, (0, 10, 20, 30, 40, 50, 60, 65, 70, 75, 80, 90, 100, 150, 200))):
                name = ('deferred', 'inline')[mode - 1]
                command(s, f'!O0!l-12!s+00!r1!m{mode}', mode=name)
                rows = []
                for k in loads:
                    before, _, _ = status(s, 1.1)
                    s.write(f'!i{k:03d}'.encode())   # a guard trip may clear it at once: that is the result
                    time.sleep(1.5)
                    s.reset_input_buffer()
                    d, state, _ = status(s)
                    err = re.search(r'err rx=(\d+) tx=(\d+)', state)
                    row = {'load_kcycles': k, 'deadline_cycles': d['deadline_cycles'],
                           'proc_max': d['proc_max'], 'isr_max': d['isr_max'],
                           'late_delta': d['late'] - before['late'], 'skipped': d['skipped'],
                           'unpublished': d['unpublished'], 'guard': d['guard'], 'load_after': d['load'],
                           'rxerr': int(err.group(1)), 'txerr': int(err.group(2))}
                    rows.append(row)
                    print(name, json.dumps(row), flush=True)
                    if row['late_delta'] or row['rxerr'] or row['txerr'] or row['load_after'] != k * 1000:
                        break
                passing = [r['load_kcycles'] for r in rows if not (r['late_delta'] or r['rxerr'] or r['txerr'] or r['guard'])
                           and r['load_after'] == r['load_kcycles'] * 1000]
                results['sweeps'][name] = {'rows': rows, 'max_passing_load_kcycles': max(passing),
                                           'first_failing_load_kcycles': rows[-1]['load_kcycles'] if rows[-1]['load_kcycles'] not in passing else None}
                command(s, '!i000', load=0)
                s.write(b'!A')   # clean profile: dry mode, SAI restart, counters cleared, muted
                time.sleep(1.0)
                loader.read_for(s, 0.5)
                loader.verify_audio(s, False)

            # 3. Real ADC input, deferred bypass, output ON at -12 dB.
            command(s, '!l-12!s+00!r0!m1!O1', mode='deferred', src='adc')
            pairs = capture(s)
            check_lagged(pairs, 2, 0)
            d, state, _ = status(s)
            healthy(d, state, 'adc exact')
            rec = {'test': 'adc deferred bypass exact', 'source': 'idle ADC input slot 1, output ON', 'output_gain_db': -12,
                   'samples_checked': NFRAMES - LAG, 'latency_frames': LAG, 'input_peak_word': max(abs(a) for a, _ in pairs),
                   'passed': True}
            results['tests'].append(rec)
            print(json.dumps(rec), flush=True)
            start, _, _ = status(s)
            t0 = time.monotonic()
            samples = []
            while time.monotonic() - t0 < args.continuity_seconds:
                d, state, _ = status(s, 5)
                healthy(d, state, 'continuity')
                samples.append(d)
            end = samples[-1]
            elapsed_blocks = end['blocks'] - start['blocks']
            rec = {'test': 'adc deferred continuity', 'seconds': args.continuity_seconds,
                   'blocks': elapsed_blocks, 'processed': end['processed'] - start['processed'],
                   'blocks_per_second': elapsed_blocks / (time.monotonic() - t0),
                   'late': end['late'], 'skipped': end['skipped'], 'isr_max_cycles': end['isr_max'],
                   'proc_max_cycles': end['proc_max'], 'deadline_cycles': end['deadline_cycles'], 'passed': True}
            results['tests'].append(rec)
            print(json.dumps(rec), flush=True)
            command(s, '!O0!m0', mode='dry')
            loader.verify_audio(s, False)
    finally:
        try:
            run_load(args.restore_elf, False)
            results['restored'] = True
        finally:
            (args.output_dir / 'loads.log').write_text('\n'.join(log))
            (args.output_dir / 'summary.json').write_text(json.dumps(results, indent=2) + '\n')
    print(json.dumps({'restored': results['restored'], 'tests': len(results['tests'])}), flush=True)


if __name__ == '__main__':
    main()
