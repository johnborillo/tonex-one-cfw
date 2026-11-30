#!/usr/bin/env python3
"""FLASH GATE G4: run the boot selector from RAM and check every decision on the pedal.

No flash access at all. The pedal must be in the ROM USB loader entered by HARDWARE
(footswitch held while plugging in): then every reset comes back to the loader, so each
scenario is: load into RAM -> jump -> see what runs -> reset -> read the selector's SNVS
state word through the ROM (READ_REGISTER). Unplug when finished to return to ToneX.

RAM layout (see tools/build_selector.py): ToneX stand-in (stock passthrough image) at
0x20000000, NAM slot A 0x20210000, slot B 0x20230000, selector sector 0x20250000 (same code
bytes as the flash sector; only the vector words and the config differ), IVT 0x20251000.

  python selector_ram_test.py --dir sel-g4 --out sel-g4/result.json
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import serial
import desk_load as loader

SDP = [sys.executable, '-m', 'spsdk.apps.sdphost', '-u', '0x1fc9,0x0135', '--']
STANDIN, SLOT_A, SLOT_B, SECTOR, IVT = 0x20000000, 0x20210000, 0x20230000, 0x20250000, 0x20251000
LPGPR3, LPGPR1 = 0x400D409C, 0x400D4094
M = 0x5E1C0000

# name, sector, ivt, slot A, slot B, firmware expected, SNVS word after reset, then (optional)
#   firmware check: (expected !sBTS state after 4 s, command to send: 'BTT'/'BTN'/'BTI'/None)
SCENARIOS = [
    ('ToneX default, untouched state -> ToneX, nothing written', 'tonex-default', 'reset', 'old', 'blank', 'standin', 0, None),
    ('NAM default, A valid -> NAM A (attempt 1)', 'nam-default', 'reset', 'old', 'blank', 'nam', M | 0x61, None),
    ('again, image never confirms -> NAM A (attempt 2)', 'nam-default', 'reset', 'old', 'blank', 'nam', M | 0x62, None),
    ('counter at max -> ToneX failsafe, counter reset', 'nam-default', 'reset', 'old', 'blank', 'standin', M | 0x30, None),
    ('A corrupt, B valid -> NAM B', 'nam-default', 'reset', 'corrupt', 'old', 'nam', M | 0x71, None),
    ('A corrupt, B blank -> ToneX no-image', 'nam-default', 'reset', 'corrupt', 'blank', 'standin', M | 0x40, None),
    # invalid config: the selector ignores the (RAM stand-in) config and jumps to IK's real
    # vector table 0x60002000; with no flash set up in this loader-only state the chip resets
    # back into the ROM loader, so 'loader' = no firmware appears, loader returns by itself.
    ('config CRC bad -> ToneX bad-config (real IK address)', 'bad-config', 'reset', 'old', 'old', 'loader', M | 0x50, None),
    ('ToneX default with our state -> ToneX, recorded', 'tonex-default', 'reset', 'old', 'old', 'standin', M | 0x10, None),
    ('fault handler entry -> ToneX fault', 'nam-default', 'fault', 'old', 'old', 'standin', M | 0x80, None),
    ('new image confirms start (counter 0), then ToneX-next', 'nam-default', 'reset', 'new', 'blank', 'nam', M | 0x160, (M | 0x60, 'BTT')),
    ('ToneX-next one-shot -> ToneX request', 'nam-default', 'reset', 'new', 'new', 'standin', M | 0x20, None),
    ('NAM default again, then NAM-next', 'nam-default', 'reset', 'new', 'blank', 'nam', M | 0x260, (M | 0x60, 'BTN')),
    ('ToneX default + NAM-next -> NAM A', 'tonex-default', 'reset', 'new', 'blank', 'nam', M | 0x60, (M | 0x60, None)),
    ('NAM-next consumed -> ToneX default', 'tonex-default', 'reset', 'new', 'new', 'standin', M | 0x10, None),
    ('NAM default, then IK USB-loader request', 'nam-default', 'reset', 'new', 'blank', 'nam', M | 0x60, (M | 0x60, 'BTI')),
    ('IK loader request pending -> ToneX path, state untouched', 'nam-default', 'reset', 'new', 'new', 'standin', M | 0x60, None),
]


def sdp(*args, timeout=60):
    r = subprocess.run(SDP + [str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f'sdphost {args[0]} failed: {r.stdout}{r.stderr}')
    return r.stdout


def read_reg(addr):
    out = sdp('read-register', hex(addr), '32', '4', timeout=15).strip().splitlines()[0]
    m = re.fullmatch(r'\s*((?:[0-9a-fA-F]{2}\s+){3}[0-9a-fA-F]{2})\s*', out)
    if not m:
        raise RuntimeError('unreadable register: ' + out)
    return int.from_bytes(bytes.fromhex(m.group(1).replace(' ', '')), 'little')


def to_loader():
    """Back to the ROM loader: with BOOT_MODE latched by the footswitch, any reset lands there."""
    if loader.sdp_present():
        return
    port = loader.port_for(0xcafe)
    if not port:
        raise SystemExit('neither the ROM loader nor the CFW console is present')
    with serial.Serial(port, 115200, timeout=0.2) as s:
        s.dtr = True
        s.write(b'!q')
    loader.wait(loader.sdp_present, 20, 'ROM loader after reset (hardware boot mode must be latched)')


def observe(check, want):
    """Wait for our firmware, tell stand-in from NAM image, optionally query/command it."""
    t_jump = time.monotonic()
    if want == 'loader':
        end = time.monotonic() + 12
        while time.monotonic() < end:
            if loader.port_for(0xcafe):
                return 'firmware', 0, None, 'firmware appeared'
            time.sleep(0.5)
        loader.wait(loader.sdp_present, 30, 'ROM loader to come back by itself')
        return 'loader', round(time.monotonic() - t_jump, 1), None, ''
    loader.wait(lambda: loader.port_for(0xcafe) is not None, 25, 'firmware after selector jump')
    t_enum = time.monotonic() - t_jump
    time.sleep(0.5)
    text, st = '', None
    with serial.Serial(loader.port_for(0xcafe), 115200, timeout=0.1) as s:
        s.dtr = True
        end = time.monotonic() + 4.5                    # NAM images confirm the start after 3 s uptime
        while time.monotonic() < end:
            text += s.read(4096).decode('ascii', 'replace')
        kind = 'nam' if 'A2 a2_models' in text else 'standin'
        if check:
            s.write(b'!sBTS')
            end = time.monotonic() + 1.5
            while time.monotonic() < end and 'SEL st=' not in text.split('!sBTS')[-1]:
                text += s.read(4096).decode('ascii', 'replace')
            m = re.findall(r'SEL st=([0-9a-f]{8}) ik=([0-9a-f]{8})', text)
            st = int(m[-1][0], 16) if m else None
            if check[1]:
                s.write(b'!s' + check[1].encode())     # firmware resets itself -> ROM loader
    if not (check and check[1]):
        to_loader()
    loader.wait(loader.sdp_present, 20, 'ROM loader after reset')
    return kind, round(t_enum, 1), st, text[-600:]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dir', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--only', type=int, nargs='*', help='scenario numbers (1-based), default all in order')
    a = ap.parse_args()
    d = a.dir
    _, standin, _ = loader.extract_elf((d / 'standin.elf').read_bytes())
    (d / 'standin.bin').write_bytes(standin)
    (d / 'blank.bin').write_bytes(b'\xff' * 64)
    log = {'start_state': None, 'scenarios': []}
    to_loader()
    log['start_state'] = {'lpgpr3': hex(read_reg(LPGPR3)), 'lpgpr1': hex(read_reg(LPGPR1)),
                          'sbmr2': hex(read_reg(0x400F801C))}
    print(json.dumps(log['start_state']), flush=True)
    if (read_reg(0x400F801C) >> 24) & 3 != 1:
        raise SystemExit('boot mode is not latched to the USB loader: unplug, hold the footswitch, plug in')
    picks = a.only or range(1, len(SCENARIOS) + 1)
    for n in picks:
        name, sector, ivt, ia, ib, want_fw, want_st, check = SCENARIOS[n - 1]
        to_loader()
        for addr, f in ((STANDIN, 'standin.bin'), (SLOT_A, f'nam-{ia}.bin' if ia != 'blank' else 'blank.bin'),
                        (SLOT_B, f'nam-{ib}.bin' if ib != 'blank' else 'blank.bin'),
                        (SECTOR, f'sector-{sector}.bin'), (IVT, f'ivt-{ivt}.bin')):
            sdp('write-file', hex(addr), d / f)
        sdp('jump-address', hex(IVT))
        kind, t_enum, fw_st, tail = observe(check, want_fw)
        st, ik = read_reg(LPGPR3), read_reg(LPGPR1)
        ok = kind == want_fw and st == want_st and (not check or fw_st == check[0])
        rec = dict(n=n, name=name, ok=ok, ran=kind, want=want_fw, state=hex(st), want_state=hex(want_st),
                   fw_state=hex(fw_st) if fw_st is not None else None, ik_lpgpr1=hex(ik), enum_s=t_enum)
        if not ok:
            rec['console_tail'] = tail
        log['scenarios'].append(rec)
        a.out.write_text(json.dumps(log, indent=2) + '\n')
        print(json.dumps({k: v for k, v in rec.items() if k != 'console_tail'}), flush=True)
        if not ok:
            raise SystemExit(f'scenario {n} FAILED')
    log['passed'] = True
    a.out.write_text(json.dumps(log, indent=2) + '\n')
    print('SELECTOR RAM TEST PASSED', flush=True)


if __name__ == '__main__':
    main()
