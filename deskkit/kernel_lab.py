#!/usr/bin/env python3
"""Kernel lab: time the A2 kernel optimisation options on the pedal (unattended, ~4 min).

    python kernel_lab.py --output-dir lab-1                 (pedal plugged in, booted as usual)

RAM only: nothing is written to flash. Unplug/replug afterwards returns to the installed NAM.
1. Baseline: the installed NAM (running from flash) block cost, as it plays your amps.
2. Loads passthrough-dev.elf (the lab-capable image), starts your amps from the flash bank (output muted) and for each
   option mask measures the live stereo and mono block cost (average/max cycles, real audio
   interrupts included) and an offline bench with output CRCs: every mask must give the same
   CRC (bit-identical audio) or it is rejected.
3. The same with gate + compressor + reverb on (their real cost), then CPU pipeline probes.
Everything is saved to OUTPUT_DIR (summary.json, console.txt).
A block has 400,000 cycles at 48 kHz (32 frames at 600 MHz).
"""
import argparse
import json
from pathlib import Path
import re
import time

MASKS = [0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x2F, 0x3F, 0x6F, 0x7F, 0xBF, 0xFF]
NAMES = {1: 'SEED', 2: 'FUSE', 4: 'HEAD', 8: 'ODD', 16: 'CONV2F', 32: 'COPY', 64: 'POST2F', 128: 'SEED2F'}
DEADLINE = 400000


def label(m):
    return '+'.join(v for k, v in NAMES.items() if m & k) or 'baseline'


def fields(line):
    return dict(re.findall(r'(\w+)=(\S+)', line))


def main():
    import serial
    import desk_load as loader
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--elf', default='passthrough-dev.elf')
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--seconds', type=float, default=4.0, help='live measurement per mask and mode')
    ap.add_argument('--skip-baseline', action='store_true')
    a = ap.parse_args()
    a.output_dir.mkdir(parents=True, exist_ok=False)
    log, result = [], {'elf': a.elf, 'deadline_cycles': DEADLINE, 'live': {}, 'bench': {}, 'probes': None}

    def save():
        (a.output_dir / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
        (a.output_dir / 'console.txt').write_text(''.join(log))

    def open_port():
        loader.wait(lambda: loader.port_for(0xCAFE) is not None, 30, 'NAM firmware (USB cafe:4007)')
        time.sleep(1.0)
        s = serial.Serial(loader.port_for(0xCAFE), 115200, timeout=0.1)
        s.dtr = True
        loader.read_for(s, 0.5)
        return s

    def send(s, *tokens, wait=0.4):
        s.reset_input_buffer()
        s.write(''.join('!' + t for t in tokens).encode())
        text = loader.read_for(s, wait)
        log.append(text)
        return text

    # 1. installed firmware baseline (pedal mode from flash, your amps)
    if not a.skip_baseline and loader.port_for(0xCAFE):
        with open_port() as s:
            send(s, 'i000', wait=a.seconds)                 # stats reset (load 0), then play on
            dsp = re.findall(r'^DSP [^\r\n]+', send(s, 'Q', wait=1.0), re.M)
            if dsp:
                f = fields(dsp[-1])
                result['installed'] = {k: f.get(k) for k in ('proc_win', 'proc_max', 'isr_max', 'late', 'guard')}
                print('installed firmware:', result['installed'], flush=True)
        save()

    # 2. lab image
    loader.load(a.elf)
    s = open_port()
    try:
        send(s, 'O0', '~48', wait=2.5)
        send(s, 'l-18', 'z120', 's+00', 'r0', 'm1', wait=0.8)
        send(s, 'sNOR', wait=1.0)                   # RAM session: set up flash reads (ROM driver, no write)
        bank = send(s, 'sCBL', wait=3.0)
        m = re.search(r'BANK src=flash result=(\w+) mode=(\d+) count=(\d+)', bank)
        if not m or m.group(1) != 'ok':
            raise SystemExit('needs your capture bank in flash: ' + bank[-200:])
        stereo_ok = m.group(3) == '2'
        for mode in (('stereo', ['sA2S', 'r0', 'm1']) if stereo_ok else None, ('mono', ['sU0S', 'sA2L', 'r0', 'm1'])):
            if not mode:
                continue
            name, tokens = mode
            send(s, *tokens, wait=1.5)
            for mask in MASKS:
                send(s, f'sO{mask:02x}', 'i000', wait=a.seconds)
                ks = re.findall(r'^KS [^\r\n]+', send(s, 'sVST', wait=0.5), re.M)
                if not ks:
                    raise SystemExit('no KS line: is this the lab image?')
                f = fields(ks[-1])
                rec = {k: int(f[k]) for k in ('blocks', 'proc_avg', 'proc_max', 'isr_avg', 'isr_max', 'late', 'guard')}
                result['live'].setdefault(name, {})[f'{mask:02x}'] = rec
                print(f'{name:6s} {mask:02x} {label(mask):34s} avg {rec["proc_avg"]:7d} ({100 * rec["proc_avg"] / DEADLINE:5.1f}%)'
                      f'  max {rec["proc_max"]:7d}  isr_avg {rec["isr_avg"]}', flush=True)
                save()
        # effects on (gate + compressor + reverb), kernel options as fastest so far: their real cost
        live0 = result['live'].get('stereo') or result['live']['mono']
        fast = min(live0, key=lambda k: live0[k]['proc_avg'])
        for name, tokens in ((('stereo', ['sA2S', 'r0', 'm1']) if stereo_ok else None), ('mono', ['sU0S', 'sA2L', 'r0', 'm1'])):
            if not name:
                continue
            send(s, *tokens, wait=1.5)
            send(s, f'sO{fast}', '#200001', '#280001', '#300001', 'i000', wait=a.seconds)
            ks = re.findall(r'^KS [^\r\n]+', send(s, 'sVST', wait=0.5), re.M)
            if ks:
                f = fields(ks[-1])
                rec = {k: int(f[k]) for k in ('blocks', 'proc_avg', 'proc_max', 'isr_avg', 'isr_max', 'late', 'guard')}
                result.setdefault('effects_on', {})[name] = dict(rec, mask=fast)
                print(f'{name:6s} {fast} + gate/comp/reverb      avg {rec["proc_avg"]:7d} ({100 * rec["proc_avg"] / DEADLINE:5.1f}%)'
                      f'  max {rec["proc_max"]:7d}  late {rec["late"]}', flush=True)
            send(s, '#200000', '#280000', '#300000', wait=0.5)
            save()
        send(s, 'sO00', wait=0.3)
        # offline bench + CRC exactness on the chip
        for mask in MASKS:
            text = send(s, f'sQ{mask:02x}', wait=4.0)
            for line in re.findall(r'^KB [^\r\n]+', text, re.M):
                f = fields(line)
                result['bench'].setdefault(f['where'], {})[f'{mask:02x}'] = {k: f[k] for k in ('min', 'med', 'max', 'crc', 'wcrc') if k in f}
            save()
        crc_ok = True
        for where, per in result['bench'].items():
            crcs = {v['crc'] for v in per.values()}
            print(f'bench {where}: ' + ('all masks bit-identical' if len(crcs) == 1 else f'CRC MISMATCH {per}'), flush=True)
            crc_ok &= len(crcs) == 1
        result['bench_bit_identical'] = crc_ok
        probe = re.findall(r'^KP [^\r\n]+', send(s, 'sVPR', wait=1.0), re.M)
        result['probes'] = fields(probe[-1]) if probe else None
        print('probes (cycles per 32 repetitions):', result['probes'], flush=True)
        live = result['live'].get('stereo') or result['live']['mono']
        best = min(live, key=lambda k: live[k]['proc_avg'])
        result['best_mask'] = best
        print(f'\nfastest ({"stereo" if "stereo" in result["live"] else "mono"} average): {best} = {label(int(best, 16))}, '
              f'{live[best]["proc_avg"]} vs {live["00"]["proc_avg"]} cycles for mask 00', flush=True)
        save()
    finally:
        try:
            send(s, 'sO00', 'O0', wait=0.3)
        except Exception:
            pass
        s.close()
    print('\nSaved:', a.output_dir / 'summary.json')
    print('Unplug and replug the pedal to go back to the installed NAM.')
    if not result.get('bench_bit_identical'):
        raise SystemExit('a mask changed the audio on the chip: do not use it (see summary.json)')


if __name__ == '__main__':
    main()
