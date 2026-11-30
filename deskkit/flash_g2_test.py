#!/usr/bin/env python3
"""FLASH GATE G2: prove erase/write/verify tooling in a blank, unused flash range only.

Writes ONLY inside 0xFC0000-0xFCFFFF (16 x 4 KB sectors in the range ToneX left blank
in two dumps). Never touches the boot header, IK code/data, fuses or EEPROM.

1. ROM loader -> flashloader -> configure FlexSPI from this unit's FCFB (RAM writes only)
2. full read-only dump BEFORE; abort unless the test range is all 0xFF
3. erase test range -> read back all 0xFF
4. write a pseudo-random 64 KB pattern -> read back identical
5. erase test range -> read back all 0xFF
6. full read-only dump AFTER; must be byte-identical to BEFORE
7. reset -> the pedal must boot stock ToneX (1963:00d1)

Usage: python flash_g2_test.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --out-dir g2-20261130
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import struct
import subprocess
import sys
import time

import desk_load as loader
from flash_readonly import enter_sdp

SDP = ['-u', '0x1fc9,0x0135', '--']
BL = ['-u', '0x15a2,0x0073', '--']
FLASH, FLASH_SIZE, SECTOR = 0x60000000, 0x1000000, 0x1000
TEST_START, TEST_LEN = 0x60FC0000, 0x10000            # the ONLY range this tool may erase/write


def guard(args):
    """Whitelist: erase/write only inside the test range, sector-aligned; never fuses."""
    line = ' '.join(str(a) for a in args)
    if re.search(r'fuse|efuse|flash-erase-all|receive-sb|load-image|program-once', line, re.I):
        raise SystemExit('REFUSED: ' + line)
    if args and args[0] in ('flash-erase-region', 'write-memory'):
        addr = int(str(args[1]), 0)
        if args[0] == 'write-memory' and addr < 0x60000000:
            return                                    # RAM (flashloader config buffer)
        length = int(str(args[2]), 0) if args[0] == 'flash-erase-region' else Path(args[2]).stat().st_size
        if not (TEST_START <= addr and addr + length <= TEST_START + TEST_LEN and addr % SECTOR == 0 and length % SECTOR == 0):
            raise SystemExit(f'REFUSED (outside G2 test range or unaligned): {line}')


def blhost(args, timeout=60):
    guard(args)
    r = subprocess.run([sys.executable, '-m', 'spsdk.apps.blhost'] + BL + [str(a) for a in args],
                       capture_output=True, text=True, timeout=timeout)
    out = r.stdout + r.stderr
    if args[0] != 'reset' and (r.returncode or 'Success' not in out):
        raise RuntimeError(f'blhost {args[0]} failed: {out[-400:]}')
    return out


def sdphost(args, timeout=60):
    r = subprocess.run([sys.executable, '-m', 'spsdk.apps.sdphost'] + SDP + [str(a) for a in args],
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode:
        raise RuntimeError(f'sdphost {args[0]} failed: {r.stdout}{r.stderr}')


def read(addr, length, path, timeout=1800):
    blhost(['read-memory', hex(addr), hex(length), path, '9'], timeout)
    data = Path(path).read_bytes()
    if len(data) != length:
        raise SystemExit(f'short read {len(data)} != {length}')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--flashloader', type=Path, required=True)
    parser.add_argument('--fcfb', type=Path, required=True, help="IK's on-flash FCFB (compared, never written)")
    # Flashloader configuration exactly as IK's own updater does it (USB capture
    # incoming/captures/tonex-one-fwupdate.pcapng): option words 0xC1000207, 0x40010000
    # at RAM 0x20202000, then configure-memory 9. IK's on-flash FCFB only defines a read
    # sequence, so configuring from it makes erase work but stalls page programming.
    parser.add_argument('--out-dir', type=Path, required=True)
    args = parser.parse_args()
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=False)
    fcfb = args.fcfb.read_bytes()
    if len(fcfb) != 512 or fcfb[:4] != b'FCFB':
        raise SystemExit('bad fcfb.bin')
    (out / 'ik-option-words.bin').write_bytes(struct.pack('<2I', 0xC1000207, 0x40010000))
    log = {'test_range': [hex(TEST_START), hex(TEST_START + TEST_LEN - 1)], 'steps': []}

    def step(name, **info):
        log['steps'].append(dict(step=name, t=round(time.monotonic() - t0, 1), **info))
        (out / 'g2.json').write_text(json.dumps(log, indent=2) + '\n')
        print(json.dumps(log['steps'][-1]), flush=True)

    t0 = time.monotonic()
    enter_sdp()
    sdphost(['write-file', '0x20000000', args.flashloader])
    sdphost(['jump-address', '0x20000400'])
    for _ in range(30):
        r = subprocess.run([sys.executable, '-m', 'spsdk.apps.blhost'] + BL + ['get-property', '1'],
                           capture_output=True, text=True, timeout=10)
        if 'Current Version' in r.stdout:
            break
        time.sleep(0.5)
    else:
        raise SystemExit('flashloader did not start')
    blhost(['write-memory', '0x20202000', out / 'ik-option-words.bin'])   # RAM only, as IK does
    blhost(['configure-memory', '9', '0x20202000'])
    step('flashloader ready')

    before = read(FLASH, FLASH_SIZE, out / 'before.bin')
    off = TEST_START - FLASH
    step('dump before', sha256=hashlib.sha256(before).hexdigest(), fcfb_matches=before[:512] == fcfb,
         test_range_blank=before[off:off + TEST_LEN] == b'\xff' * TEST_LEN)
    if before[:512] != fcfb or before[off:off + TEST_LEN] != b'\xff' * TEST_LEN:
        raise SystemExit('PRECONDITION FAILED: nothing written')

    blank = b'\xff' * TEST_LEN
    blhost(['flash-erase-region', hex(TEST_START), hex(TEST_LEN), '0'])   # memory id 0 = mapped, as IK
    step('erase 1', blank=read(TEST_START, TEST_LEN, out / 'erase1.bin') == blank)
    rng = random.Random(0x62)                      # deterministic, no all-0xFF pages
    pattern = bytes(rng.randrange(256) for _ in range(TEST_LEN))
    (out / 'pattern.bin').write_bytes(pattern)
    blhost(['write-memory', hex(TEST_START), out / 'pattern.bin', '0'], 120)
    step('write pattern', readback_identical=read(TEST_START, TEST_LEN, out / 'readback.bin') == pattern,
         pattern_sha256=hashlib.sha256(pattern).hexdigest())
    blhost(['flash-erase-region', hex(TEST_START), hex(TEST_LEN), '0'])   # memory id 0 = mapped, as IK
    step('erase 2', blank=read(TEST_START, TEST_LEN, out / 'erase2.bin') == blank)

    after = read(FLASH, FLASH_SIZE, out / 'after.bin')
    diff = [hex(FLASH + i) for i in range(0, FLASH_SIZE, SECTOR) if before[i:i + SECTOR] != after[i:i + SECTOR]]
    step('dump after', sha256=hashlib.sha256(after).hexdigest(), identical_to_before=after == before,
         differing_sectors=diff[:20])
    blhost(['reset'])
    ok = loader.wait(lambda: loader.port_for(0x1963) is not None, 30, 'stock ToneX after reset')
    step('reset -> stock ToneX enumerated', ok=bool(ok))
    passed = all(s.get(k, True) for s in log['steps'] for k in ('blank', 'readback_identical', 'identical_to_before', 'ok', 'test_range_blank'))
    log['passed'] = passed
    (out / 'g2.json').write_text(json.dumps(log, indent=2) + '\n')
    print('G2', 'PASSED' if passed else 'FAILED', flush=True)


if __name__ == '__main__':
    main()
