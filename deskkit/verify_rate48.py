#!/usr/bin/env python3
"""Digital-only checks of the 48 kHz profile on a --dsp-nam image (output muted).

1. baseline frame rate at 44.1 kHz;
2. !~48: full clean startup, codec/GPIO/ready verification, measured frame rate,
   FIFO errors, padding bits, idle-input level;
3. exact deferred bypass on the test vector and on the idle ADC input (captured
   words are computed even while muted; the DAC receives zero samples);
4. deferred NAM fixture at its native 48 kHz on the test vector: captures for
   tools/check_live_nam.py and a continuity/cost run (DAC words always zero);
5. !A returns to 44.1 kHz (re-measured), then the restore image is loaded.
No listening, analog-quality or latency claim.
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


def rate_pairs(report):
    """(frames, uptime_ms) from each status line followed by its AUDIO line."""
    return [(int(f), int(u)) for f, u in re.findall(
        r'^\[a [^\r\n]*? frames=(\d+) [^\r\n]*\r?\nAUDIO [^\r\n]*? uptime_ms=(\d+) ', report, re.M)]


def measured_rate(pairs):
    (f0, u0), (f1, u1) = pairs[0], pairs[-1]
    if u1 - u0 < 5000 or f1 <= f0:
        raise ValueError('Rate window too short or frames not advancing')
    return (f1 - f0) * 1000.0 / (u1 - u0)


def main():
    import serial
    import desk_load as loader
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--restore-elf', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--seconds', type=int, default=60)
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
        return v.parse_dsp(dsp[-1]), state[-1], report

    def command(s, text, **want):
        s.reset_input_buffer()
        s.write(text.encode())
        deadline = time.monotonic() + 5
        while True:
            d, state, _ = status(s)
            if all(str(d.get(k)) == str(val) for k, val in want.items()) or time.monotonic() > deadline:
                break
        for k, val in want.items():
            if str(d.get(k)) != str(val):
                raise ValueError(f'{text}: {k}={d.get(k)} expected {val}')
        return d, state

    def capture(s):
        s.reset_input_buffer()
        s.write(b'!C')
        report = ''
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and f'CAP {v.NFRAMES - 1} ' not in report:
            report += loader.read_for(s, 0.3)
        return report, v.parse_pairs(report)

    def window(s, seconds, name):
        """Status for `seconds`; returns rate, last DSP status and input statistics."""
        s.reset_input_buffer()
        report = loader.read_for(s, seconds)
        states = re.findall(r'^(\[a [^\r\n]+)\r?\n', report, re.M)
        dsp = [v.parse_dsp(x) for x in re.findall(r'^(DSP [^\r\n]+)\r?\n', report, re.M)]
        if not states or not dsp:
            raise ValueError(f'{name}: no status')
        for st in states:
            if 'err rx=0 tx=0' not in st:
                raise ValueError(f'{name}: FIFO errors: {st}')
        peaks = [re.search(r's1=([0-9a-f]{6})/([0-9a-f]{2})', st).groups() for st in states]
        if any(pad != '00' for _, pad in peaks):
            raise ValueError(f'{name}: nonzero padding bits in input slot 1')
        return {'measured_rate_hz': measured_rate(rate_pairs(report)),
                'input_slot1_peak_max': max(int(p, 16) for p, _ in peaks),
                'input_slot1_peak_median': sorted(int(p, 16) for p, _ in peaks)[len(peaks) // 2]}, dsp[-1]

    try:
        run_load(args.elf, True)
        with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
            s.dtr = True
            loader.read_for(s, 0.6)
            loader.verify_audio(s, False)
            base, d = window(s, 20, 'baseline 44.1k')
            if d.get('rate') != 44100:
                raise ValueError('Image did not start at 44.1 kHz')
            record(dict(check='baseline 44.1 kHz, dry, muted', **base))

            s.write(b'!~48')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)             # codec map, GPIO, ready, zero errors, muted
            d, _ = command(s, '!O0', rate=48000, mode='dry')
            stats, d = window(s, args.seconds, '48k dry')
            if abs(stats['measured_rate_hz'] - 48000) > 48000 * 2e-4:
                raise ValueError(f'48 kHz rate not measured: {stats}')
            record(dict(check='48 kHz clean startup, dry, muted', codec_gpio_verified=True,
                        deadline_cycles=d['deadline_cycles'], **stats))

            for name, src in (('test vector', 1), ('idle ADC (muted, computed words)', 0)):
                command(s, f'!O0!l-12!s+00!r{src}!m1', rate=48000, mode='deferred', src=('adc', 'test')[src])
                _, pairs = capture(s)
                if src:
                    v.check_test_vector([a for a, _ in pairs])
                v.check_lagged(pairs, 2, 0)
                d, state, _ = status(s)
                if d['late'] or d['skipped'] or d['unpublished'] or 'err rx=0 tx=0' not in state:
                    raise ValueError(f'48k bypass {name}: {d} {state}')
                record({'check': f'48 kHz deferred bypass exact, {name}', 'samples_checked': v.NFRAMES - v.LAG,
                        'latency_frames': v.LAG})

            command(s, '!O0!l-12!sNAM!r1!m1', rate=48000, mode='deferred', src='test', proc='nam+0dB')
            time.sleep(1.0)
            for k in (1, 2):
                report, _ = capture(s)
                (out / f'nam48-test-{k}.txt').write_text(report)
                time.sleep(3.0)
            stats, d = window(s, 30, '48k nam')
            if d['late'] or d['skipped'] or d['unpublished'] or d['guard'] or d['nonfinite'] or d['proc'] != 'nam+0dB':
                raise ValueError(f'48k NAM faults: {d}')
            record(dict(check='48 kHz deferred NAM fixture, test vector, DAC zero', blocks=d['blocks'],
                        processed=d['processed'], proc_max_cycles=d['proc_max'], isr_max_cycles=d['isr_max'],
                        deadline_cycles=d['deadline_cycles'], proc_max_fraction=d['proc_max'] / d['deadline_cycles'],
                        stack_used_bytes=d['stack_used'], measured_rate_hz=stats['measured_rate_hz']))

            s.write(b'!A')
            time.sleep(1.5)
            loader.read_for(s, 0.4)
            loader.verify_audio(s, False)
            back, d = window(s, 20, 'back to 44.1k')
            if d.get('rate') != 44100 or abs(back['measured_rate_hz'] - 44100) > 44100 * 2e-4:
                raise ValueError(f'!A did not restore 44.1 kHz: {back} {d}')
            record(dict(check='!A returns to 44.1 kHz, dry, muted', **back))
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
