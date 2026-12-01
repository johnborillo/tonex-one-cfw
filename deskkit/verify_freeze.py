#!/usr/bin/env python3
"""Guided pedal test for freeze mode (knob lock). RAM only: nothing is written to flash, and
unplugging the pedal returns it to the NAM installed in flash.

    python verify_freeze.py --elf passthrough-dev.elf --output-dir freeze-test-1

Loads the image, starts it the way a flash boot does (48 kHz, your amps from the flash bank,
pedal controls), then asks you to hold/turn/tap things and checks the firmware's state after
each step. Output stays muted unless --listen is given. Results go to OUTPUT_DIR/summary.json.
"""
import argparse
import json
from pathlib import Path
import re
import time

PARAMS = ('vol', 'drive', 'bass', 'treble', 'ampA', 'ampB')


def parse_ctl(text):
    lines = re.findall(r'^CTL [^\r\n]+', text, re.M)
    if not lines:
        return None
    f = dict(re.findall(r'(\w+)=(\S+)', lines[-1]))
    f['knobs'] = [int(v) for v in f['knobs'].split('/')]
    return f


class Pedal:
    def __init__(self, s, loader):
        self.s, self.loader = s, loader

    def send(self, *tokens):
        self.s.write(''.join('!' + t for t in tokens).encode())

    def ctl(self):
        for _ in range(5):
            self.s.reset_input_buffer()
            self.send('sCTS')
            f = parse_ctl(self.loader.read_for(self.s, 0.35))
            if f:
                return f
        raise RuntimeError('no CTL status line from the pedal')

    def wait(self, what, pred, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            f = self.ctl()
            if pred(f):
                return f
        raise TimeoutError(what)


def ask(question):
    while True:
        a = input(question + ' [y/n] ').strip().lower()
        if a in ('y', 'n'):
            return a == 'y'


def main():
    import serial
    import desk_load as loader
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--elf', default='passthrough-dev.elf')
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--listen', action='store_true', help='unmute the output (your amps at the bank level)')
    p.add_argument('--no-load', action='store_true', help='the image is already running')
    args = p.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    records = []

    def record(name, passed, **extra):
        records.append(dict(test=name, passed=bool(passed), **extra))
        print(('PASS ' if passed else 'FAIL ') + name, flush=True)
        (args.output_dir / 'summary.json').write_text(json.dumps({'elf': args.elf, 'tests': records}, indent=2) + '\n')

    if not args.no_load:
        loader.load(args.elf)
    loader.wait(lambda: loader.port_for(0xCAFE) is not None, 25, 'test firmware (USB cafe:4007)')
    time.sleep(1.5)
    with serial.Serial(loader.port_for(0xCAFE), 115200, timeout=0.1) as s:
        s.dtr = True
        loader.read_for(s, 0.6)
        ped = Pedal(s, loader)
        # what a flash boot does (dsp_pedal_mode_start), with the output muted
        ped.send('O0', '~48'); loader.read_for(s, 2.5)
        ped.send('l-18', 'z120', 'sMT1', 's+00', 'r0', 'm1'); loader.read_for(s, 0.8)
        ped.send('sNOR'); loader.read_for(s, 1.0)     # RAM session: set up flash reads (ROM driver, no write)
        s.reset_input_buffer(); ped.send('sCBL')
        bank = loader.read_for(s, 3.0)
        m = re.search(r'BANK src=flash result=(\w+) mode=(\d+) count=(\d+)', bank)
        record('bank from flash', m and m.group(1) == 'ok', line=m.group(0) if m else bank[-200:])
        count = int(m.group(3)) if m else 0
        ped.send('sCT1'); loader.read_for(s, 0.5)
        if args.listen:
            ped.send('O1')
        f = ped.ctl()
        record('controls on, not frozen', f['on'] == '1' and f.get('frozen') == '0', ctl=f)
        if 'frozen' not in f:
            raise SystemExit('this image has no freeze mode (CTL line lacks frozen=) - wrong --elf?')

        # unattended: the test command toggles freeze
        ped.send('sCTF'); f = ped.ctl(); record('command freeze', f['frozen'] == '1')
        ped.send('sCTf'); f = ped.ctl(); record('command unfreeze', f['frozen'] == '0')
        time.sleep(1.0)

        print('\n--- Guided part: keep your hands off the knobs until asked. ---')
        input('1) Press Enter, then HOLD ALT (alone) until the LEDs flash white quickly (~3 s), then let go.')
        f = ped.wait('freeze by ALT hold', lambda f: f['frozen'] == '1', 30)
        record('ALT hold freezes', True, layer=f['layer'])
        record('frozen returns to the normal layer', f['layer'] == '0')
        record('freeze LEDs: fast white flash (you)', ask('Did all four LEDs flash white quickly?'))
        ped.wait('ALT released', lambda f: f['alt'] == '0', 15)
        before = ped.ctl()
        snap = {k: before[k] for k in PARAMS}

        input('2) Press Enter, then turn EACH of the four knobs a good amount (one at a time).')
        moved = [False] * 4
        bad = None
        end = time.monotonic() + 60
        while time.monotonic() < end and not all(moved):
            f = ped.ctl()
            moved = [moved[i] or abs(f['knobs'][i] - before['knobs'][i]) > 150 for i in range(4)]
            changed = {k: (snap[k], f[k]) for k in PARAMS if f[k] != snap[k]}
            if changed and bad is None:
                bad = changed
        record('all four knobs seen moving', all(moved), moved=moved)
        record('frozen knobs change nothing', bad is None, changed=bad)
        record('nudge LEDs: short white flash per knob (you)', ask('Did the LEDs flash white briefly when you turned a knob?'))

        # Short presses can fall between status polls, so these steps watch the result, not the press.
        input('3) Press Enter, then TAP ALT once within 5 s (it must be ignored).')
        time.sleep(5.0)
        f = ped.ctl()
        record('ALT tap ignored while frozen', f['layer'] == '0' and f['frozen'] == '1', layer=f['layer'])

        mode0 = f['mode']
        input('4) Press Enter, then TAP the footswitch once.')
        if count >= 2:
            try:
                f = ped.wait('mode change', lambda f: f['mode'] != mode0, 10)
            except TimeoutError:
                f = ped.ctl()
        else:
            time.sleep(3.0); f = ped.ctl()
        if count >= 2:
            record('footswitch still works while frozen', f['mode'] != mode0, mode=(mode0, f['mode']))
        else:
            record('footswitch while frozen (one capture: mode cannot change)', f['frozen'] == '1', mode=f['mode'])
        record('still frozen after footswitch', f['frozen'] == '1')

        input('5) Press Enter, then HOLD ALT ~3 s again to unfreeze (LEDs: 3 slower flashes in the mode colour).')
        f = ped.wait('unfreeze by ALT hold', lambda f: f['frozen'] == '0', 30)
        record('ALT hold unfreezes', True)
        record('unfreeze LEDs: 3 flashes in the mode colour (you)', ask('Did the LEDs flash 3 times in the mode colour?'))
        ped.wait('ALT released', lambda f: f['alt'] == '0', 15)
        time.sleep(0.3)
        f = ped.ctl()
        record('no jump at unfreeze', all(f[k] == snap[k] for k in PARAMS),
               before=snap, after={k: f[k] for k in PARAMS})
        record('pickup re-armed on moved knobs', '0' in f['live'], live=f['live'])

        input('6) Press Enter, then sweep the LEFT (drive) knob slowly end to end once.')
        f = ped.wait('drive knob picked up', lambda f: f['live'][1] == '1' and f['drive'] != snap['drive'], 45)
        record('knob takes over again after pickup', True, drive=(snap['drive'], f['drive']))

        input('7) Press Enter, then TAP ALT once (positive check: now it must change the layer).')
        try:
            f = ped.wait('layer change', lambda f: f['layer'] != '0', 10)
        except TimeoutError:
            f = ped.ctl()
        record('ALT tap works again after unfreeze', f['layer'] != '0' and f['frozen'] == '0', layer=f['layer'])

        ped.send('O0')
    print('\nDone. Results:', args.output_dir / 'summary.json')
    print('Not covered here: freeze is not kept over a power cycle (code: every start is unfrozen).')
    print('Unplug and replug the pedal to go back to the NAM installed in flash.')
    if not all(r['passed'] for r in records):
        raise SystemExit('some checks FAILED - see summary.json')


if __name__ == '__main__':
    main()
