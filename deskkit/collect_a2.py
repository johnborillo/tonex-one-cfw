#!/usr/bin/env python3
"""Measure an A2 WaveNet image (--dsp-a2 / --dsp-a2-full-synth) at 48 kHz.

Loads the image muted, switches to 48 kHz, confirms the FlexRAM check passed
(nam_model=a2ready), runs !sA2N as the deferred processor on the deterministic
test vector (DAC words always zero). If it keeps up: two captures for host replay
(tools/check_live_nam.py --kernel ...) and a dwell with worst-case cycles; if it
misses a block, the guard falls back to bypass and the observed block cost is
recorded. Restores the normal image afterwards. No sound/latency claim.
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
    parser.add_argument('--dwell', type=int, default=30)
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    result = {'elf_sha256': hashlib.sha256(args.elf.read_bytes()).hexdigest(),
              'restore_elf_sha256': hashlib.sha256(args.restore_elf.read_bytes()).hexdigest(),
              'rate': 48000, 'restored': False}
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
        d = v.parse_dsp(dsp[-1])
        a2 = re.findall(r'^(A2 [^\r\n]+)\r?\n', report, re.M)   # A2 fields on their own line (CDC 512 B)
        if a2:
            d.update(v.parse_dsp(a2[-1]))
        return d, state

    def command(s, text, **want):
        s.reset_input_buffer()
        s.write(text.encode())
        deadline = time.monotonic() + 5
        while True:
            d, state = status(s)
            if all(str(d.get(k)) == str(val) for k, val in want.items()) or time.monotonic() > deadline:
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

    try:
        run_load(args.elf, True)
        with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
            s.dtr = True
            loader.read_for(s, 0.6)
            loader.verify_audio(s, False)
            d, _ = status(s)
            result['flexram_check'] = d.get('nam_model')
            if d.get('nam_model') != 'a2ready':
                raise ValueError(f'A2 unavailable (FlexRAM check): {d}')
            s.write(b'!~48')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)
            before, _ = status(s)
            d, state = command(s, '!O0!l-12!sA2N!r1!m1', rate=48000, mode='deferred', src='test', proc='nam+0dB')
            time.sleep(1.5)
            s.reset_input_buffer()
            d, state = status(s)
            name = d.get('nam_model')
            # A model that misses its first block trips the guard at once (back to bypass,
            # nam_model=a2ready); that is a valid over-budget result, not a selection failure.
            tripped = d['guard'] > before['guard']
            if name not in ('a2model', 'a2synth') and not tripped:
                raise ValueError(f'A2 not selected: {d}')
            result.update(model=name if not tripped else 'tripped', channels=d['nam_hidden'],
                          deadline_cycles=d['deadline_cycles'])
            if tripped or d['proc'] != 'nam+0dB':
                result.update(fits=False, observed_block_cycles=d['proc_max'],
                              fraction=d['proc_max'] / d['deadline_cycles'], fallback=d['proc'],
                              late=d['late'], stack_used_bytes=d['stack_used'])
            else:
                capture(s, 'a2-test-1')
                time.sleep(3)
                capture(s, 'a2-test-2')
                t0, worst = time.monotonic(), d
                while time.monotonic() - t0 < args.dwell:
                    worst, state = status(s, 5)
                    if worst['late'] or worst['skipped'] or worst['unpublished'] or worst['nonfinite'] \
                            or worst['proc'] != 'nam+0dB' or 'err rx=0 tx=0' not in state:
                        raise ValueError(f'A2 dwell fault: {worst} {state}')
                    peaks = re.search(r'\| OUT ([0-9a-f ]+) \|', state).group(1).split()
                    if any(int(x, 16) for x in peaks):
                        raise ValueError('A2 output reached DAC words')
                result.update(fits=True, proc_max_cycles=worst['proc_max'],
                              fraction=worst['proc_max'] / worst['deadline_cycles'],
                              blocks=worst['blocks'], processed=worst['processed'], late=worst['late'],
                              isr_max_cycles=worst['isr_max'], stack_used_bytes=worst['stack_used'],
                              dwell_seconds=args.dwell)
            print(json.dumps(result), flush=True)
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
    print(json.dumps({'restored': result['restored']}), flush=True)


if __name__ == '__main__':
    main()
