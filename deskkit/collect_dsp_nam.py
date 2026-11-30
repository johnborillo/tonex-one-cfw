#!/usr/bin/env python3
"""Collect live-transport NAM fixture measurements from a --dsp-nam image.

The fixture is a 48 kHz model and the transport runs at 44.1 kHz, so the firmware
never sends NAM output to the DAC; this measures numerical agreement (captures for
tools/check_live_nam.py on the server) and scheduling cost/stack only.
Restores the given normal image afterwards. No playing/listening claim.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import verify_dsp as v


def main():
    import serial
    import desk_load as loader
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--restore-elf', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--continuity-seconds', type=int, default=60)
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    result = {'elf_sha256': hashlib.sha256(args.elf.read_bytes()).hexdigest(),
              'restore_elf_sha256': hashlib.sha256(args.restore_elf.read_bytes()).hexdigest(),
              'runs': [], 'restored': False}
    log = []

    def run_load(path, muted):
        command = [sys.executable, '-B', '-u', str(Path(__file__).with_name('desk_load.py')), '--elf', str(path.resolve())]
        if muted:
            command.append('--muted')
        r = subprocess.run(command, capture_output=True, text=True, timeout=100)
        log.append(r.stdout + r.stderr)
        if r.returncode:
            raise RuntimeError(r.stdout + r.stderr)

    def status(s, seconds=1.1):
        report = loader.read_for(s, seconds)
        dsp = re.findall(r'^(DSP [^\r\n]+)\r?\n', report, re.M)
        state = re.findall(r'^(\[a [^\r\n]+)\r?\n', report, re.M)
        if not dsp or not state:
            raise ValueError('Missing DSP/audio status')
        return v.parse_dsp(dsp[-1]), state[-1]

    def command(s, text, **want):
        s.reset_input_buffer()
        s.write(text.encode())
        deadline = time.monotonic() + 4
        while True:
            d, state = status(s)
            if all(str(d.get(k)) == str(val) for k, val in want.items()) or time.monotonic() > deadline:
                break
        for k, val in want.items():
            if str(d.get(k)) != str(val):
                raise ValueError(f'{text}: {k}={d.get(k)} expected {val}')
        return d, state

    def capture(s, name):
        s.reset_input_buffer()
        s.write(b'!C')
        report = ''
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and f'CAP {v.NFRAMES - 1} ' not in report:
            report += loader.read_for(s, 0.3)
        v.parse_pairs(report)                       # complete and ordered
        (out / f'{name}.txt').write_text(report)

    def check(d, state, name, guard_ok=False):
        if 'err rx=0 tx=0' not in state:
            raise ValueError(f'{name}: FIFO errors: {state}')
        if d['late'] or d['skipped'] or d['unpublished'] or d['nonfinite'] or (d['guard'] and not guard_ok):
            raise ValueError(f'{name}: DSP faults: {d}')

    def dwell(s, seconds, name):
        t0, rows = time.monotonic(), []
        while time.monotonic() - t0 < seconds:
            d, state = status(s, 5)
            check(d, state, name)
            if d['proc'] != 'nam+0dB':
                raise ValueError(f'{name}: processor fell back: {d}')
            peaks = re.search(r'\| OUT ([0-9a-f ]+) \|', state).group(1).split()
            if any(int(x, 16) for x in peaks):
                raise ValueError(f'{name}: NAM output reached DAC words: {state}')
            rows.append(d)
        return rows

    try:
        run_load(args.elf, True)
        with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
            s.dtr = True
            loader.read_for(s, 0.6)
            d, _ = status(s)
            if d.get('mode') != 'dry' or 'stack_used' not in d:
                raise ValueError('Not a DSP image with stack reporting')
            loader.verify_audio(s, False)

            # Deferred NAM on the deterministic test vector: two captures + continuity.
            command(s, '!O0!l-12!sNAM!r1!m1', mode='deferred', src='test', proc='nam+0dB')
            time.sleep(1.0)
            capture(s, 'deferred-test-1')
            time.sleep(5.0)
            capture(s, 'deferred-test-2')
            rows = dwell(s, args.continuity_seconds, 'deferred test continuity')
            end = rows[-1]
            result['runs'].append({'run': 'deferred NAM, test vector, DAC zero', 'seconds': args.continuity_seconds,
                                   'blocks': end['blocks'], 'processed': end['processed'],
                                   'proc_max_cycles': end['proc_max'], 'isr_max_cycles': end['isr_max'],
                                   'deadline_cycles_44k1': end['deadline_cycles'], 'stack_used_bytes': end['stack_used'],
                                   'late': end['late'], 'skipped': end['skipped'], 'guard': end['guard']})
            print(json.dumps(result['runs'][-1]), flush=True)

            # Deferred NAM on the real ADC input with sample output ON: DAC words must stay zero.
            command(s, '!sNAM!r0!m1!O1', mode='deferred', src='adc', proc='nam+0dB')
            rows = dwell(s, 30, 'deferred adc')
            end = rows[-1]
            result['runs'].append({'run': 'deferred NAM, ADC input, output ON but DAC words zero', 'seconds': 30,
                                   'blocks': end['blocks'], 'processed': end['processed'],
                                   'proc_max_cycles': end['proc_max'], 'isr_max_cycles': end['isr_max'],
                                   'stack_used_bytes': end['stack_used'], 'dac_words_zero': True})
            print(json.dumps(result['runs'][-1]), flush=True)
            command(s, '!O0', )

            # Inline NAM is expected to exceed the FIFO slack: guard must fall back to bypass.
            command(s, '!sNAM!r1!m2', mode='inline')
            time.sleep(3.0)
            s.reset_input_buffer()
            d, state = status(s)
            err = re.search(r'err rx=(\d+) tx=(\d+)', state)
            result['runs'].append({'run': 'inline NAM, test vector, DAC zero (expected guard fallback)',
                                   'guard': d['guard'], 'proc_after': d['proc'], 'proc_max_cycles': d['proc_max'],
                                   'isr_max_cycles': d['isr_max'], 'rxerr': int(err.group(1)), 'txerr': int(err.group(2)),
                                   'late': d['late'], 'stack_used_bytes': d['stack_used']})
            print(json.dumps(result['runs'][-1]), flush=True)
            s.write(b'!A')
            time.sleep(1.0)
            loader.read_for(s, 0.5)
            loader.verify_audio(s, False)
            d, _ = status(s)
            result['final_stack_used_bytes'] = d['stack_used']
    finally:
        try:
            run_load(args.restore_elf, False)
            result['restored'] = True
        finally:
            (out / 'loads.log').write_text('\n'.join(log))
            (out / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'restored': result['restored'], 'runs': len(result['runs'])}), flush=True)


if __name__ == '__main__':
    main()
