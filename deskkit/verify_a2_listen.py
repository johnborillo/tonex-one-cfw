#!/usr/bin/env python3
"""Silent machine checks of the A2-Lite listening image before any user listening.

1. 48 kHz, !sA2N (measure only): prewarm time, cost, capture for host replay with
   prewarm (tools/check_live_nam.py --kernel ... --kernel-flags p).
2. 48 kHz, !sA2L with the test vector: capture for replay with prewarm + DC blocker
   (--kernel-flags pd). The test source never reaches the DAC.
3. DAC gating with sample output ON but nothing model-derived reaching the DAC:
   !sA2N at 48 kHz (measure-only), and !sA2L at 44.1 kHz (rate mismatch) must both
   report dac=0 with zero OUT peaks. !A must clear listening and return to 44.1 kHz.
A2 output is never sent to the headphones by this script. Restores the normal image.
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
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    result = {'elf_sha256': hashlib.sha256(args.elf.read_bytes()).hexdigest(),
              'restore_elf_sha256': hashlib.sha256(args.restore_elf.read_bytes()).hexdigest(),
              'checks': [], 'restored': False}
    log = []

    def record(item):
        result['checks'].append(item)
        print(json.dumps(item), flush=True)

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
        d = v.parse_dsp(dsp[-1])
        a2 = re.findall(r'^(A2 [^\r\n]+)\r?\n', report, re.M)   # A2 fields on their own line (CDC 512 B)
        if a2:
            d.update(v.parse_dsp(a2[-1]))
        return d, state

    def command(s, text, **want):
        s.reset_input_buffer()
        s.write(text.encode())
        deadline = time.monotonic() + 6
        while True:
            d, state = status(s)
            if all(str(d.get(k)) == str(val) for k, val in want.items()) or time.monotonic() > deadline:
                break
        for k, val in want.items():
            if str(d.get(k)) != str(val):
                raise ValueError(f'{text}: {k}={d.get(k)} expected {val}: {d}')
        return d, state

    def capture(s, name):
        s.reset_input_buffer()
        s.write(b'!C')
        report = ''
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and f'CAP {v.NFRAMES - 1} ' not in report:
            report += loader.read_for(s, 0.3)
        v.parse_pairs(report)
        (out / f'{name}.txt').write_text(report)

    def out_peaks_zero(state):
        return not any(int(x, 16) for x in re.search(r'\| OUT ([0-9a-f ]+) \|', state).group(1).split())

    def healthy(d, state, name):
        if d['late'] or d['skipped'] or d['unpublished'] or d['nonfinite'] or d['guard'] or 'err rx=0 tx=0' not in state:
            raise ValueError(f'{name}: {d} {state}')

    try:
        run_load(args.elf, True)
        with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
            s.dtr = True
            loader.read_for(s, 0.6)
            loader.verify_audio(s, False)
            d, _ = status(s)
            if d.get('nam_model') != 'a2ready':
                raise ValueError(f'A2 unavailable: {d}')
            s.write(b'!~48')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)

            for name, token, model in (('measure', 'A2N', 'a2model'), ('listen', 'A2L', 'a2listen')):
                d, state = command(s, f'!O0!l-12!sT+0!s{token}!r1!m1', rate=48000, mode='deferred', src='test',
                                   nam_model=model, dac=0)
                time.sleep(1.0)
                capture(s, f'a2-{name}-test')
                time.sleep(5.0)
                s.reset_input_buffer()
                d, state = status(s)
                healthy(d, state, name)
                record({'check': f'48 kHz {model}, test vector, DAC zero', 'prewarm_cycles': d['a2_prewarm_cycles'],
                        'prewarm_ms': d['a2_prewarm_cycles'] / 600000.0, 'proc_max_cycles': d['proc_max'],
                        'fraction': d['proc_max'] / d['deadline_cycles'], 'stack_used_bytes': d['stack_used'],
                        'capture': f'a2-{name}-test.txt', 'dac': d['dac'], 'out_peaks_zero': out_peaks_zero(state)})

            # Gating: sample output ON, but no model output may reach the DAC.
            d, state = command(s, '!sA2N!r0!m1!O1', rate=48000, nam_model='a2model', src='adc', dac=0)
            time.sleep(1.5)
            s.reset_input_buffer()
            d, state = status(s)
            if d['dac'] != 0 or not out_peaks_zero(state) or 'out=ON' not in state:
                raise ValueError(f'measure-only A2 reached the DAC: {d} {state}')
            record({'check': '48 kHz A2N, ADC, output ON: dac=0, OUT peaks zero', 'passed': True})
            s.write(b'!O0!A')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)
            d, state = command(s, '!sA2L!r0!m1!O1', rate=44100, nam_model='a2listen', src='adc', dac=0)
            time.sleep(1.5)
            s.reset_input_buffer()
            d, state = status(s)
            if d['dac'] != 0 or not out_peaks_zero(state):
                raise ValueError(f'A2 listen at 44.1 kHz reached the DAC: {d} {state}')
            record({'check': '44.1 kHz A2L, ADC, output ON: dac=0 (rate gate), OUT peaks zero', 'passed': True})
            s.write(b'!O0!A')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)
            d, _ = status(s)
            if d['nam_model'] == 'a2listen' or d['rate'] != 44100 or d['mode'] != 'dry':
                raise ValueError(f'!A did not clear listening: {d}')
            record({'check': '!A clears listening, dry 44.1 kHz, muted', 'passed': True})
    finally:
        try:
            run_load(args.restore_elf, False)
            result['restored'] = True
        finally:
            (out / 'loads.log').write_text('\n'.join(log))
            (out / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'restored': result['restored'], 'checks': len(result['checks'])}), flush=True)


if __name__ == '__main__':
    main()
