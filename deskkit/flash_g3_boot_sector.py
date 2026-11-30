#!/usr/bin/env python3
"""FLASH GATE G3 / boot-sector restore: write the 4 KB boot-header sector (0x1000-0x1FFF).

In G3 the bytes written are the ORIGINAL sector from this unit's backup, so nothing
changes functionally; it proves the exact operation that later switches the pedal back to
ToneX. The same tool is the verified way to restore the stock boot header.

Guard: erase/write allowed ONLY for 0x60001000-0x60001FFF. Never sector 0 (FCFB + BEE key
blob), never fuses. Flashloader configured exactly as IK's updater does (option words).

Sequence (exposure window = only between steps 5 and 6):
1. ROM loader -> flashloader -> IK option-word configuration (RAM only)
2. full read-only dump BEFORE
3. abort unless the image is 4096 bytes, has IK's IVT/DCD layout, and (with --expect-live)
   the live sector equals the reference
4. stage data; nothing written yet
5. erase the one sector  6. write 4 KB  7. read back
8. on mismatch: re-write up to twice; if still wrong STOP WITHOUT RESET (flashloader kept
   alive, so the chip never boots a bad header)
9. full dump AFTER: may differ from BEFORE only inside the sector, and must equal the image
10. reset -> stock ToneX must enumerate (only when --expect-stock-boot)

Usage (G3):
  python flash_g3_boot_sector.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin \
      --sector boot-sector-original.bin --expect-live --expect-stock-boot --out-dir g3-20261130
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

import desk_load as loader
from flash_readonly import enter_sdp

SDP = ['-u', '0x1fc9,0x0135', '--']
BL = ['-u', '0x15a2,0x0073', '--']
FLASH, FLASH_SIZE = 0x60000000, 0x1000000
SECTOR_ADDR, SECTOR_LEN = 0x60001000, 0x1000            # the ONLY range this tool may erase/write


def guard(args):
    line = ' '.join(str(a) for a in args)
    if re.search(r'fuse|efuse|flash-erase-all|receive-sb|load-image|program-once', line, re.I):
        raise SystemExit('REFUSED: ' + line)
    if args and args[0] in ('flash-erase-region', 'write-memory'):
        addr = int(str(args[1]), 0)
        if args[0] == 'write-memory' and addr < 0x60000000:
            return                                        # RAM (flashloader option words)
        length = int(str(args[2]), 0) if args[0] == 'flash-erase-region' else Path(args[2]).stat().st_size
        if not (addr == SECTOR_ADDR and length == SECTOR_LEN):
            raise SystemExit(f'REFUSED (only the 4 KB boot-header sector may be written): {line}')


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


def check_sector_layout(sector):
    """Same structure as IK's boot header: IVT at +0, boot data at +0x20, DCD at +0x30."""
    hdr, entry, _, dcd, boot_data, self_ptr = struct.unpack('<6I', sector[:24])
    # IVT header: tag 0xD1, length 0x0020 (big-endian), version 0x4x (IK's is 0x412000D1)
    ok = (hdr & 0xFF) == 0xD1 and ((hdr >> 8) & 0xFFFF) == 0x2000 and (hdr >> 28) == 0x4 \
        and self_ptr == SECTOR_ADDR and boot_data == SECTOR_ADDR + 0x20 \
        and dcd in (0, SECTOR_ADDR + 0x30) and 0x60000000 <= entry < 0x61000000
    start, size = struct.unpack('<2I', sector[0x20:0x28])
    return ok and start == FLASH and size <= FLASH_SIZE


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--flashloader', type=Path, required=True)
    parser.add_argument('--fcfb', type=Path, required=True, help="IK's on-flash FCFB (compared, never written)")
    parser.add_argument('--sector', type=Path, required=True, help='4096-byte image for 0x1000-0x1FFF')
    parser.add_argument('--expect-live', action='store_true', help='abort unless the live sector equals --sector')
    parser.add_argument('--expect-stock-boot', action='store_true', help='after reset, stock ToneX must enumerate')
    parser.add_argument('--out-dir', type=Path, required=True)
    args = parser.parse_args()
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=False)
    fcfb, sector = args.fcfb.read_bytes(), args.sector.read_bytes()
    if len(fcfb) != 512 or fcfb[:4] != b'FCFB':
        raise SystemExit('bad fcfb.bin')
    if len(sector) != SECTOR_LEN or not check_sector_layout(sector):
        raise SystemExit('sector image is not a 4 KB boot header with the expected IVT/boot-data layout')
    log = {'sector': hex(SECTOR_ADDR), 'image_sha256': hashlib.sha256(sector).hexdigest(), 'steps': []}
    t0 = time.monotonic()

    def step(name, **info):
        log['steps'].append(dict(step=name, t=round(time.monotonic() - t0, 1), **info))
        (out / 'g3.json').write_text(json.dumps(log, indent=2) + '\n')
        print(json.dumps(log['steps'][-1]), flush=True)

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
    (out / 'ik-option-words.bin').write_bytes(struct.pack('<2I', 0xC1000207, 0x40010000))
    blhost(['write-memory', '0x20202000', out / 'ik-option-words.bin'])   # RAM only, as IK does
    blhost(['configure-memory', '9', '0x20202000'])
    step('flashloader ready (IK option words)')

    before = read(FLASH, FLASH_SIZE, out / 'before.bin')
    off = SECTOR_ADDR - FLASH
    live = before[off:off + SECTOR_LEN]
    step('dump before', sha256=hashlib.sha256(before).hexdigest(), fcfb_matches=before[:512] == fcfb,
         live_sector_sha256=hashlib.sha256(live).hexdigest(), live_equals_image=live == sector)
    if before[:512] != fcfb or (args.expect_live and live != sector):
        raise SystemExit('PRECONDITION FAILED: nothing written')

    (out / 'sector.bin').write_bytes(sector)
    for attempt in range(1, 4):
        blhost(['flash-erase-region', hex(SECTOR_ADDR), hex(SECTOR_LEN), '0'])   # window opens
        blhost(['write-memory', hex(SECTOR_ADDR), out / 'sector.bin', '0'])      # window closes
        back = read(SECTOR_ADDR, SECTOR_LEN, out / f'readback{attempt}.bin')
        step(f'erase+write attempt {attempt}', readback_identical=back == sector)
        if back == sector:
            break
    else:
        step('STOPPED WITHOUT RESET: sector still wrong; flashloader left running for recovery')
        raise SystemExit(2)

    after = read(FLASH, FLASH_SIZE, out / 'after.bin')
    expected = before[:off] + sector + before[off + SECTOR_LEN:]
    outside = [hex(FLASH + i) for i in range(0, FLASH_SIZE, 0x1000)
               if not (off <= i < off + SECTOR_LEN) and before[i:i + 0x1000] != after[i:i + 0x1000]]
    step('dump after', sha256=hashlib.sha256(after).hexdigest(), equals_expected=after == expected,
         identical_to_before=after == before, changed_outside_sector=outside[:20])
    if after != expected:
        step('STOPPED WITHOUT RESET: flash differs from expected; flashloader left running')
        raise SystemExit(2)
    blhost(['reset'])
    if args.expect_stock_boot:
        loader.wait(lambda: loader.port_for(0x1963) is not None, 30, 'stock ToneX after reset')
        step('reset -> stock ToneX enumerated', ok=True)
    log['passed'] = True
    (out / 'g3.json').write_text(json.dumps(log, indent=2) + '\n')
    print('G3 PASSED', flush=True)


if __name__ == '__main__':
    main()
