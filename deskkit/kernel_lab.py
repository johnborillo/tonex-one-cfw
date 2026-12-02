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
--effects-only: two amps (stereo), gate + compressor + hall at hard settings, then the same with the EQ
(every stage on, pre and post), then with two 1024-tap cab IRs (stereo amps, and one amp with a stereo
IR); the hall, EQ and IR CRCs from the chip must match the host's. The IRs are RAM uploads only.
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


def lab_ir_payload(slot, chans):
    """A 1024-tap decaying noise IR (fixed generator, |x| < 1) for the CPU measurement."""
    import ir_files
    r, out = 12345 + slot, []
    for c in range(chans):
        h = []
        for i in range(ir_files.MAX_TAPS):
            r = (r * 1664525 + 1013904223) & 0xFFFFFFFF
            h.append(((r >> 8) / (1 << 23) - 1.0) * (1.0 - i / ir_files.MAX_TAPS))
        out.append(h)
    return ir_files.encode(f'lab {"AB"[slot]}', out)


def upload_ir(s, slot, payload):
    """RAM upload of a cab IR into pedal slot A/B (!Ua/!Ub), then commit (!sUaA/!sUbA)."""
    import desk_load as loader
    import ir_files
    side = 'ab'[slot]
    s.reset_input_buffer()
    s.write(ir_files.frame_header(slot, payload))
    text = loader.read_for(s, 0.5)
    if f'IRUPLOAD slot={side} ready' not in text:
        raise SystemExit('IR upload refused: ' + text[-200:])
    for off in range(0, len(payload), 256):
        s.write(payload[off:off + 256])
    text = loader.read_for(s, 1.5)
    if f'IRUPLOAD slot={side} ok' not in text:
        raise SystemExit('IR upload failed: ' + text[-200:])
    s.write(f'!sU{side}A'.encode())
    text = loader.read_for(s, 0.5)
    if f'IRSLOT slot={side} action=A ok' not in text:
        raise SystemExit('IR not taken: ' + text[-200:])


def main():
    import serial
    import desk_load as loader
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--elf', default='passthrough-dev.elf')
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--seconds', type=float, default=4.0, help='live measurement per mask and mode')
    ap.add_argument('--skip-baseline', action='store_true')
    ap.add_argument('--effects-only', action='store_true', help='hall regression and maximum settings, live CPU and the hall CRC with production kernel mask 0x7f')
    ap.add_argument('--expect-hall-crc', help='host hall CRC (hex) to require during effects acceptance')
    ap.add_argument('--expect-eq-crc', default='c3676c76', help='host EQ CRC (hex, tools/tests/test_geq.py) to require')
    ap.add_argument('--expect-ir-crc', default='e70fa0fc', help='host cab IR CRC (hex, tools/tests/test_ir_conv.py) to require')
    ap.add_argument('--cap', type=float, default=70.0, help='CPU cap (max %% of a block) for effects acceptance (CONTRIBUTING.md)')
    ap.add_argument('--no-load', action='store_true', help='use an already RAM-loaded lab image')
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
    if not a.no_load:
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
        if a.effects_only:
            if not stereo_ok:
                raise SystemExit('effects acceptance needs captures in both A and B')
            send(s, 'sO7f', 'sA2S', 'r0', 'm1', 'sCT1', '#200001', '#280001', '#300001', wait=1.5)
            cases = (
                ('hall_neutral', 0, 10, 25, 6, -8),
                ('hall_mod100', 100, 10, 25, 6, -8),
                ('hall_max', 100, 20, 100, 20, 0),
                ('hall_max_eq_post', 100, 20, 100, 20, 0),
                ('hall_max_eq_pre', 100, 20, 100, 20, 0),
            )
            eq_all = ['#420001', '#430050', '#440001', '#450041'] + [f'#{0x48 + b:02x}{g & 0xffff:04x}' for b, g in
                                                                       enumerate((35, -60, 120, -120, 77, -5, 90, -110, 60, 120))]
            def measure(name):
                text = send(s, 'sVST', wait=0.5) + send(s, 'Q', wait=1.0)
                ks = re.findall(r'^KS [^\r\n]+', text, re.M)
                if not ks:
                    raise SystemExit('no KS line during effects test')
                f = fields(ks[-1])
                rec = {k: int(f[k]) for k in ('blocks', 'proc_avg', 'proc_max', 'isr_avg', 'isr_max', 'late', 'guard')}
                errors = re.findall(r'err rx=(\d+) tx=(\d+)', text)
                rec['audio_errors'] = [int(v) for v in errors[-1]] if errors else None
                rec['opts'] = f['opts']
                rec['max_percent'] = 100 * rec['proc_max'] / DEADLINE
                result.setdefault('effects_on', {})[name] = rec
                print(name, json.dumps(rec), flush=True)
                save()

            for name, mod, low, decay, tone, mix in cases:
                eq = ['#400000'] if 'eq' not in name else eq_all + ['#410001' if name.endswith('post') else '#410000', '#400001']
                send(s, *eq, wait=0.3)
                send(s, f'#36{mod:04x}', '#37001e', f'#38{low:04x}',
                     f'#32{decay:04x}', f'#33{tone:04x}', f'#31{mix & 0xffff:04x}', '#340027', 'i000', wait=a.seconds)
                measure(name)
            # cab IRs at the full 1024 taps, at 80% wet (both the convolution and the dry share), on top of
            # the hardest settings above (post EQ): two amps = two convolutions; one amp + stereo IR = two.
            for slot, chans in ((0, 2), (1, 1)):
                upload_ir(s, slot, lab_ir_payload(slot, chans))
            send(s, *(eq_all + ['#410001', '#400001', '#590050', '#580001']), wait=0.5)
            send(s, 'i000', wait=a.seconds)
            measure('hall_max_eq_post_ir_stereo')
            send(s, 'sU0S', 'sA2L', 'r0', 'm1', wait=1.5)        # amp A alone: its stereo IR widens the output
            send(s, 'i000', wait=a.seconds)
            measure('hall_max_eq_post_ir_mono_amp_stereo_ir')
            send(s, 'sA2S', 'r0', 'm1', '#580000', wait=1.5)
            check = send(s, 'sVRV', wait=2.0)
            crc = re.search(r'RVCHK frames=(\d+) mod=50 rate=10 low=15 crc=([0-9a-f]+)', check)
            result['reverb_check'] = {'frames': int(crc[1]), 'crc': crc[2]} if crc else None
            crc_ok = bool(crc)
            if a.expect_hall_crc:
                crc_ok &= int(crc[2], 16) == int(a.expect_hall_crc, 16)
            send(s, '#400000', wait=0.3)
            check = send(s, 'sVEQ', wait=2.0)
            eqc = re.search(r'EQCHK frames=(\d+) crc=([0-9a-f]+)', check)
            result['eq_check'] = {'frames': int(eqc[1]), 'crc': eqc[2], 'expected': a.expect_eq_crc} if eqc else None
            crc_ok &= bool(eqc) and int(eqc[2], 16) == int(a.expect_eq_crc, 16)
            print('EQ CRC:', result['eq_check'], flush=True)
            check = send(s, 'sVIR', wait=2.0)
            irc = re.search(r'IRCHK frames=(\d+) crc=([0-9a-f]+)', check)
            result['ir_check'] = {'frames': int(irc[1]), 'crc': irc[2], 'expected': a.expect_ir_crc} if irc else None
            crc_ok &= bool(irc) and int(irc[2], 16) == int(a.expect_ir_crc, 16)
            print('IR CRC:', result['ir_check'], flush=True)
            # Start the attended audition on the moderate wider hall; output stays muted.
            send(s, '#36003c', '#37000f', '#38000a', '#320019', '#330006',
                 '#31fff8', '#34000f', 'sMT1', wait=0.3)
            print('hall CRC:', result['reverb_check'], flush=True)
            result['effects_passed'] = crc_ok and all(
                r['max_percent'] <= a.cap and not r['late'] and not r['guard'] and r['audio_errors'] == [0, 0]
                for r in result['effects_on'].values())
            save()
            print('EFFECTS ACCEPTANCE:', 'PASS' if result['effects_passed'] else 'FAIL', flush=True)
            print('Saved:', a.output_dir / 'summary.json', flush=True)
            if not result['effects_passed']:
                raise SystemExit(1)
            return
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
            send(s, 'sO7f' if a.effects_only else 'sO00', 'O0', wait=0.3)
        except Exception:
            pass
        s.close()
    print('\nSaved:', a.output_dir / 'summary.json')
    print('Unplug and replug the pedal to go back to the installed NAM.')
    if not result.get('bench_bit_identical'):
        raise SystemExit('a mask changed the audio on the chip: do not use it (see summary.json)')


if __name__ == '__main__':
    main()
