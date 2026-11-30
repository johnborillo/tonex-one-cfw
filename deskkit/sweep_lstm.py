#!/usr/bin/env python3
"""LSTM size sweep at 48 kHz on a --dsp-nam image (deferred processor, DAC words zero).

For each hidden size the synthetic, untrained LSTM (fw/dsp/nam_synth.h) runs as the
live deferred block processor on the deterministic test vector. Sizes that keep
up get a capture (host replay: tools/check_live_nam.py --synthetic-hidden N) and
a dwell with worst-case cycles; sizes that miss a block trip the firmware guard
(fallback to bypass) and their observed block cost is recorded. Restores the
normal image afterwards. Cost only: untrained weights, no sound/latency claim.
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

SIZES = (1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 16, 20, 24)


def main():
    import serial
    import desk_load as loader
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--restore-elf', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--dwell', type=int, default=10)
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    result = {'elf_sha256': hashlib.sha256(args.elf.read_bytes()).hexdigest(),
              'restore_elf_sha256': hashlib.sha256(args.restore_elf.read_bytes()).hexdigest(),
              'rate': 48000, 'block_frames': 32, 'rows': [], 'restored': False}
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
        deadline = time.monotonic() + 5
        while True:
            d, state = status(s)
            if all(str(d.get(k)) == str(val) for k, val in want.items()) or time.monotonic() > deadline:
                return d, state

    def capture(s):
        s.reset_input_buffer()
        s.write(b'!C')
        report = ''
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and f'CAP {v.NFRAMES - 1} ' not in report:
            report += loader.read_for(s, 0.3)
        v.parse_pairs(report)
        return report

    try:
        run_load(args.elf, True)
        with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
            s.dtr = True
            loader.read_for(s, 0.6)
            loader.verify_audio(s, False)
            s.write(b'!~48')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)
            for label, token, hidden in [('fixture', 'NAM', 3)] + [(f'synth{h:02d}', f'L{h:02d}', h) for h in SIZES]:
                before, _ = status(s)
                d, state = command(s, f'!O0!l-12!s{token}!r1!m1', rate=48000, mode='deferred', src='test',
                                   nam_hidden=hidden, nam_model='fixture' if token == 'NAM' else 'synth')
                if d.get('nam_hidden') != hidden or d.get('rate') != 48000:
                    raise ValueError(f'{label}: selection not confirmed: {d}')
                time.sleep(1.5)
                s.reset_input_buffer()
                d, state = status(s)
                row = {'model': label, 'hidden': hidden,
                       'weights': 4 * hidden * (hidden + 1) + 7 * hidden + 1,
                       'deadline_cycles': d['deadline_cycles']}
                tripped = d['guard'] > before['guard'] or d['proc'] != 'nam+0dB'
                if tripped:
                    row.update(fits=False, observed_block_cycles=d['proc_max'],
                               fraction=d['proc_max'] / d['deadline_cycles'], fallback=d['proc'])
                else:
                    (out / f'{label}.txt').write_text(capture(s))
                    t0, worst = time.monotonic(), d
                    while time.monotonic() - t0 < args.dwell:
                        worst, state = status(s, 2.5)
                    healthy = (not worst['late'] and not worst['skipped'] and not worst['unpublished']
                               and worst['guard'] == before['guard'] and not worst['nonfinite']
                               and 'err rx=0 tx=0' in state and worst['proc'] == 'nam+0dB')
                    row.update(fits=healthy, proc_max_cycles=worst['proc_max'],
                               fraction=worst['proc_max'] / worst['deadline_cycles'],
                               blocks=worst['blocks'], processed=worst['processed'], late=worst['late'],
                               isr_max_cycles=worst['isr_max'], stack_used_bytes=worst['stack_used'],
                               clips=worst['clips'], capture=f'{label}.txt')
                result['rows'].append(row)
                print(json.dumps(row), flush=True)
            s.write(b'!A')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)
    finally:
        try:
            run_load(args.restore_elf, False)
            result['restored'] = True
        finally:
            (out / 'loads.log').write_text('\n'.join(log))
            (out / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'restored': result['restored'], 'rows': len(result['rows'])}), flush=True)


if __name__ == '__main__':
    main()
