#!/usr/bin/env python3
"""Unattended RAM dry run of "save from the pedal" (no hands needed, nothing written to flash).

    python verify_pedal_settings.py --elf passthrough-dev.elf --output-dir ps-test-1

Loads the image and starts it like a flash boot (your amps from the flash bank, output muted).
Saves go to a RAM copy of the settings area (bank RAM test + 0xE000) with NOR semantics.
Checks: live parameter edits (!#IIVV / !sPRM), save -> scramble -> restore gives back the exact
per-amp values and mode (and the EQ), the log wraps across both sectors over 130 saves, the flash copy is only read, and audio keeps
running without errors meanwhile. Results: OUTPUT_DIR/summary.json.
"""
import argparse
import json
from pathlib import Path
import re
import time


def fields(line):
    return dict(re.findall(r'(\w+)=(\S+)', line))


def main():
    import serial
    import desk_load as loader
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--elf', default='passthrough-dev.elf')
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--no-load', action='store_true')
    args = p.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    records, log = [], []

    def record(name, passed, **extra):
        records.append(dict(test=name, passed=bool(passed), **extra))
        print(('PASS ' if passed else 'FAIL ') + name, extra if not passed else '', flush=True)
        (args.output_dir / 'summary.json').write_text(json.dumps({'elf': args.elf, 'tests': records}, indent=2) + '\n')

    if not args.no_load:
        loader.load(args.elf)
    loader.wait(lambda: loader.port_for(0xCAFE) is not None, 25, 'test firmware (USB cafe:4007)')
    time.sleep(1.5)
    with serial.Serial(loader.port_for(0xCAFE), 115200, timeout=0.1) as s:
        s.dtr = True
        loader.read_for(s, 0.6)

        def send(*tokens, wait=0.3):
            s.reset_input_buffer()
            s.write(''.join('!' + t for t in tokens).encode())
            text = loader.read_for(s, wait)
            log.append(text)
            return text

        def ps(op):
            for _ in range(4):
                lines = re.findall(r'^PS [^\r\n]+', send('sPS' + op), re.M)
                if lines:
                    return fields(lines[-1])
            raise RuntimeError('no PS line for ' + op)

        def amps(f):
            return f['A'], f['B'], f['mode']

        send('O0', '~48', wait=2.5)
        send('l-18', 'z120', 'sMT1', 's+00', 'r0', 'm1', wait=0.8)
        send('sNOR', wait=1.0)                         # RAM session: set up flash reads (ROM driver, no write)
        m = re.search(r'BANK src=flash result=(\w+) mode=(\d+) count=(\d+)', send('sCBL', wait=3.0))
        record('bank from flash', m and m.group(1) == 'ok', line=m.group(0) if m else None)
        if not m or m.group(1) != 'ok':
            raise SystemExit('needs the capture bank in flash (it is installed on your pedal)')
        send('sCT1', wait=0.5)
        time.sleep(2.0)                                # past the start-up re-arm window
        err0 = re.findall(r'err rx=(\d+) tx=(\d+)', send('Q', wait=1.0))

        def prm(token):
            for _ in range(4):
                lines = re.findall(r'^PRM[^\r\n]*', send(token), re.M)
                if lines:
                    return dict((int(k, 16), int(v)) for k, v in re.findall(r'([0-9a-f]{2})=(-?\d+)', lines[-1]))
            raise RuntimeError('no PRM line for ' + token)

        regs = prm('sPRM')
        record('parameter registry answers', set(regs) >= {0x01, 0x10, 0x11, 0x12, 0x13, 0x18, 0x19, 0x1A, 0x1B}, prm=regs)
        record('live edit: A bass +3.1 dB (0.1 dB steps)', prm('#12001f').get(0x12) == 31)
        record('live edit: B treble -2.7 dB', prm('#1bffe5').get(0x1B) == -27)
        record('live edit: A level -1.3 dB', prm('#10fff3').get(0x10) == -13)
        record('out-of-range value refused', prm('#12007a').get(0x12) == 31)
        prm('#120000'); prm('#1b0000'); prm('#100000')
        record('effects default off', all(regs.get(k) == 0 for k in (0x20, 0x28, 0x30)), prm=regs)
        record('reverb on, decay 3.5 s, mix -9 dB', prm('#300001').get(0x30) == 1 and prm('#320023').get(0x32) == 35
               and prm('#31fff7').get(0x31) == -9)
        record('gate + compressor on', prm('#200001').get(0x20) == 1 and prm('#280001').get(0x28) == 1)
        def sai_errors():                              # retry: a status reply can be missed while lines stream
            for _ in range(4):
                e = re.findall(r'err rx=(\d+) tx=(\d+)', send('Q', wait=1.0))
                if e:
                    return e[-1]
            return None
        err_a = sai_errors()
        time.sleep(2.0)                                # effects running on your amps (output muted)
        err_b = sai_errors()
        record('effects running: no new SAI errors', err_a is not None and err_a == err_b, before=err_a, after=err_b)
        p = prm('#350001')                             # 0x35 is reserved (the spring was removed): refused
        record('reverb type 1 (old spring) refused, hall keeps running', 0x35 not in p and p.get(0x30) == 1, prm=p)
        mtr = re.findall(r'^MTR [^\r\n]*', send('sMT1', wait=1.0), re.M)
        record('meter line carries compressor gain reduction', bool(mtr) and 'gr=' in mtr[-1] and 'gate=' in mtr[-1], line=mtr[-1] if mtr else None)
        send('sMT0', wait=0.2)
        record('effects off again', all(prm(t).get(k) == 0 for t, k in (('#300000', 0x30), ('#200000', 0x20), ('#280000', 0x28))))
        eq0 = prm('sPRM')
        record('EQ registered, off by default', all(k in eq0 for k in range(0x40, 0x46)) and all(k in eq0 for k in range(0x48, 0x52))
               and eq0.get(0x40) == 0 and eq0.get(0x41) == 1, prm=eq0)
        e_a = sai_errors()
        for pos in ('0000', '0001'):                    # every stage on, pre then post, on your amps (muted)
            prm('#4d' + 'ffdd'); prm('#480078'); prm('#510078'); prm('#420001'); prm('#430078'); prm('#440001'); prm('#450041')
            q = prm('#41' + pos); q = prm('#400001')
            record(f'EQ on, position {int(pos)}', q.get(0x40) == 1 and q.get(0x41) == int(pos) and q.get(0x4D) == -35 and q.get(0x45) == 65, prm=q)
            time.sleep(1.5)
        e_b = sai_errors()
        record('EQ running: no new SAI errors', e_a is not None and e_a == e_b, before=e_a, after=e_b)
        record('EQ out-of-range refused', prm('#4d0079').get(0x4D) == -35 and prm('#430013').get(0x43) == 120)
        eq_saved = {0x40: 1, 0x41: 1, 0x42: 1, 0x43: 120, 0x44: 1, 0x45: 65, 0x48: 120, 0x4D: -35, 0x51: 120}

        f = ps('S')
        flash0 = f['flash']                            # whatever real saves the pedal holds: must stay as is
        record('flash copy read (left untouched by this test)', True, flash=flash0)
        f = ps('E')
        record('RAM area erased', f['ram'].startswith('-1'), ps=f)

        send('sE34', 'sG2a', 'sF2e', 'sH32')          # in A +2 dB, out A -3 dB, in B -1 dB, out B +1 dB
        t = ps('T')                                    # bass/treble pattern + one mode cycle
        want = amps(t)
        record('test values set', t['A'] == '-30/20/31/-23' and t['B'] == '10/-10/-40/57', ps=t)   # 0.1 dB
        w = ps('W')
        record('save #1', w['save'] == '0' and w['seq'] == '1' and w['ram'] == '0/1', ps=w)
        z = ps('Z')
        record('values scrambled', amps(z) != want, ps=z)
        r = ps('R')
        record('restore gives back the exact values and mode', r['applied'] == '1' and amps(r) == want,
               want=want, got=amps(r))

        for i in range(129):
            w = ps('W')
            if w['save'] != '0':
                record(f'save #{i + 2}', False, ps=w)
                break
        record('130 saves wrap both sectors', w['save'] == '0' and w['seq'] == '130' and w['ram'] == '2/130', ps=w)   # v4: 16 pages per sector; #130 = page 1 of sector 0 = slot 2
        ps('Z')
        r = ps('R')
        record('restore after the wrap', r['applied'] == '1' and amps(r) == want and r['seq'] == '130', got=amps(r))
        for t in ('#400000', '#410000', '#420000', '#430050', '#440000', '#450050', '#480000', '#4d0000', '#510000'):
            prm(t)                                      # EQ back to defaults, then restore the saved record
        ps('R')
        got = prm('sPRM')
        record('EQ restored from the saved record (v4)', all(got.get(k) == v for k, v in eq_saved.items()),
               want=eq_saved, got={k: got.get(k) for k in eq_saved})
        for t in ('#400000', '#420000', '#440000', '#480000', '#4d0000', '#510000', '#430050', '#450050'):
            prm(t)
        f = ps('S')
        record('flash copy still untouched', f['flash'] == flash0, before=flash0, after=f['flash'])

        err1 = re.findall(r'err rx=(\d+) tx=(\d+)', send('Q', wait=1.0))
        record('audio ran on: no new SAI errors during the saves', bool(err0 and err1) and err0[-1] == err1[-1],
               before=err0[-1:], after=err1[-1:])
        send('O0')
    (args.output_dir / 'console.txt').write_text(''.join(log))
    print('\nResults:', args.output_dir / 'summary.json')
    print('Unplug and replug the pedal to go back to the NAM installed in flash.')
    if not all(r['passed'] for r in records):
        raise SystemExit('some checks FAILED - see summary.json')


if __name__ == '__main__':
    main()
