#!/usr/bin/env python3
"""NAM flash install / switch / restore, in ONE flashloader session (gates G5/G6 and after).

Writes only:
  - NAM image slots 0xFC0000-0xFDFFFF (A) and 0xFE0000-0xFFFFFF (B)   (ToneX never uses them)
  - the capture bank 0x180000-0x18FFFF (your power-up amps; outside IK's ranges and BEE)
  - the 4 KB boot-header sector 0x1000-0x1FFF                          (the NAM/ToneX switch)
Never sector 0 (FCFB + BEE key blob), never IK code/data/presets, never fuses or EEPROM.
Everything runs through spsdk's McuBoot API in this process, so the boot sector's
erase -> program -> verify takes milliseconds (the old blhost-per-step path took 1-2 s).

Safety sequence:
 1. ROM loader -> flashloader -> IK's option words (RAM only)
 2. full dump BEFORE; FCFB must match; the live boot sector must be stock or one we built
 3. image slot (if any): erase, write, read back == file, and the selector's own checks pass
 4. boot sector (if any): checked (IK header + DCD byte-identical except the IVT entry,
    selector config sane, and a NAM-default sector only if the slot it boots is valid);
    erase+write+read back; up to 3 tries; if still wrong, write the STOCK sector back and
    verify; never reset while the boot sector is not a verified good one
 5. full dump AFTER must equal BEFORE with exactly the intended changes
 6. reset; with --expect-tonex the stock ToneX device must enumerate

If anything goes wrong the pedal is still recoverable without this tool working: hold the
footswitch while plugging in -> ROM USB loader (hardware boot mode, independent of flash).

  python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin \
      --stock-sector boot-sector-original.bin --image-a nam-a.bin \
      --boot-sector boot-sector-nam-tonex-default.bin --expect-tonex --out-dir g5-...
  python flash_install.py ... --restore-stock --expect-tonex --out-dir restore-...
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import time

import desk_load as loader
from flash_readonly import enter_sdp
from flash_g3_boot_sector import check_sector_layout
import sel_image

FLASH, FLASH_SIZE, SECTOR = 0x60000000, 0x1000000, 0x1000
BOOT = 0x60001000
SLOTS = {'a': 0x60FC0000, 'b': 0x60FE0000}
SLOT_LEN = 0x20000
BANK, BANK_LEN = 0x60180000, 0x10000
OPTION_ADDR, OPTION_WORDS = 0x20202000, struct.pack('<2I', 0xC1000207, 0x40010000)   # IK's updater
STOCK_SECTOR_SHA = 'ea2f5463'


def read_register(addr):
    """32-bit read through the ROM loader (SDP READ_REGISTER)."""
    import re
    r = subprocess.run([sys.executable, '-m', 'spsdk.apps.sdphost', '-u', '0x1fc9,0x0135', '--',
                        'read-register', hex(addr), '32', '4'], capture_output=True, text=True, timeout=15)
    first = (r.stdout.strip().splitlines() or [''])[0]
    m = re.fullmatch(r'\s*((?:[0-9a-fA-F]{2}\s+){3}[0-9a-fA-F]{2})\s*', first)
    if not m:
        raise SystemExit(f'cannot read {addr:#x} through the ROM: {first}')
    return int.from_bytes(bytes.fromhex(m.group(1).replace(' ', '')), 'little')


def allowed(addr, length):
    """The only flash ranges this tool may erase or program."""
    if addr % SECTOR or length % SECTOR or length <= 0:
        return False
    if addr == BOOT and length == SECTOR:
        return True
    if BANK <= addr and addr + length <= BANK + BANK_LEN:
        return True
    return any(base <= addr and addr + length <= base + SLOT_LEN for base in SLOTS.values())


# IK-owned sectors that IK's firmware itself writes (settings/crash log, presets/models).
# Cells left half-programmed there (a power cut during an IK write) can read differently on
# every read (G5: sector 0x140000). Our tools never write these ranges. A mismatch there is
# tolerated ONLY if re-reads of that sector disagree with each other (proving unstable reads);
# a stable difference is a real change and stops the tool. IK's tag sector 0x150000 is exact.
IK_UNSTABLE_OK = [(0x140000, 0x150000), (0x151000, 0x160000), (0x200000, 0xFC0000)]   # not <0x140000: IK updates write there


def ik_unstable_ok(offset):
    return any(lo <= offset < hi for lo, hi in IK_UNSTABLE_OK)


def classify_mismatch(bad_offsets, rereads):
    """bad_offsets: sector offsets where after != expected. rereads: offset -> 3 fresh reads."""
    unstable = [o for o in bad_offsets if o in rereads and len(set(rereads[o])) > 1]
    real = [o for o in bad_offsets if o not in unstable]
    return {'unstable_ik_sectors': [hex(o) for o in unstable], 'real_changes': [hex(o) for o in real]}


class Session:
    def __init__(self, mb, log):
        self.mb, self.log = mb, log

    def erase(self, addr, length):
        if not allowed(addr, length):
            raise SystemExit(f'REFUSED erase {addr:#x}+{length:#x}')
        if not self.mb.flash_erase_region(addr, length, 0):
            raise RuntimeError(f'erase {addr:#x} failed: {self.mb.status_string}')

    def program(self, addr, data):
        if not allowed(addr, len(data) + (-len(data) % SECTOR)):
            raise SystemExit(f'REFUSED write {addr:#x}+{len(data):#x}')
        if not self.mb.write_memory(addr, data, 0):
            raise RuntimeError(f'write {addr:#x} failed: {self.mb.status_string}')

    def read(self, addr, length):
        data = self.mb.read_memory(addr, length, 9)
        if data is None or len(data) != length:
            raise RuntimeError(f'read {addr:#x}+{length:#x} failed')
        return bytes(data)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--flashloader', type=Path, required=True)
    ap.add_argument('--fcfb', type=Path, required=True)
    ap.add_argument('--stock-sector', type=Path, required=True, help="this unit's original 0x1000 sector")
    ap.add_argument('--image-a', type=Path)
    ap.add_argument('--image-b', type=Path)
    ap.add_argument('--capture-bank', type=Path, help='bank from capture_bank.py (written to 0x180000)')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--boot-sector', type=Path, help='NAM boot sector from tools/build_selector.py')
    g.add_argument('--restore-stock', action='store_true', help='write the stock boot sector back')
    ap.add_argument('--known-sector', type=Path, action='append', default=[],
                    help='NAM sectors that may be live already (besides stock)')
    ap.add_argument('--expect-tonex', action='store_true', help='after reset, stock ToneX must enumerate')
    ap.add_argument('--dry-run', action='store_true', help='all checks and the BEFORE dump, no writes')
    ap.add_argument('--out-dir', type=Path, required=True)
    a = ap.parse_args(argv)
    out = a.out_dir
    out.mkdir(parents=True, exist_ok=False)

    fcfb, stock = a.fcfb.read_bytes(), a.stock_sector.read_bytes()
    if len(fcfb) != 512 or fcfb[:4] != b'FCFB':
        raise SystemExit('bad fcfb.bin')
    if hashlib.sha256(stock).hexdigest()[:8] != STOCK_SECTOR_SHA or not check_sector_layout(stock):
        raise SystemExit('stock sector is not this unit\'s original boot header')
    new_sector = stock if a.restore_stock else (a.boot_sector.read_bytes() if a.boot_sector else None)
    images = {k: p.read_bytes() for k, p in (('a', a.image_a), ('b', a.image_b)) if p}
    known = {hashlib.sha256(stock).hexdigest()} | {hashlib.sha256(p.read_bytes()).hexdigest() for p in a.known_sector}
    if a.boot_sector:
        known.add(hashlib.sha256(new_sector).hexdigest())
        problems = sel_image.nam_sector_problems(new_sector, stock)
        if problems or not check_sector_layout(new_sector):
            raise SystemExit('boot sector refused: ' + '; '.join(problems or ['IVT layout']))
        cfg = sel_image.parse_cfg(new_sector)
    else:
        cfg = dict(load_addr=0x20000000, slot_len=SLOT_LEN)
    for k, img in images.items():
        if len(img) > SLOT_LEN or not sel_image.image_valid(img, cfg):
            raise SystemExit(f'image {k} would be rejected by the selector')
    bank = a.capture_bank.read_bytes() if a.capture_bank else None
    if bank is not None:
        import capture_bank
        if len(bank) > BANK_LEN or capture_bank.parse(bank).get('empty'):
            raise SystemExit('capture bank refused (too large or empty)')

    log = {'args': {k: str(v) for k, v in vars(a).items()}, 'steps': []}
    t0 = time.monotonic()

    def step(name, **info):
        log['steps'].append(dict(step=name, t=round(time.monotonic() - t0, 2), **info))
        (out / 'install.json').write_text(json.dumps(log, indent=2) + '\n')
        print(json.dumps(log['steps'][-1]), flush=True)

    enter_sdp()
    sdp = [sys.executable, '-m', 'spsdk.apps.sdphost', '-u', '0x1fc9,0x0135', '--']
    # SNVS LP general-purpose registers, read through the ROM. IK's bootloader uses LPGPR1;
    # the selector keeps its state in LPGPR3 and must not collide with anything IK leaves there.
    gpr = {f'lpgpr{n}': read_register(0x400D4090 + 4 * n) for n in range(4)}
    step('SNVS before', **{k: hex(v) for k, v in gpr.items()})
    if gpr['lpgpr3'] and (gpr['lpgpr3'] & 0xFFFF0000) != 0x5E1C0000:
        raise SystemExit('SNVS LPGPR3 holds a value that is not ours: IK may use it; nothing written')
    subprocess.run(sdp + ['write-file', '0x20000000', str(a.flashloader)], check=True, capture_output=True, timeout=60)
    subprocess.run(sdp + ['jump-address', '0x20000400'], check=True, capture_output=True, timeout=60)
    from spsdk.mboot.mcuboot import McuBoot
    from spsdk.mboot.interfaces.usb import MbootUSBInterface
    for _ in range(40):
        found = MbootUSBInterface.scan(device_id='0x15a2:0x0073')
        if found:
            break
        time.sleep(0.5)
    else:
        raise SystemExit('flashloader did not start')
    with McuBoot(found[0]) as mb:
        s = Session(mb, log)
        if not (mb.write_memory(OPTION_ADDR, OPTION_WORDS, 0) and mb.configure_memory(OPTION_ADDR, 9)):
            raise SystemExit('flashloader configuration failed')
        step('flashloader ready (IK option words)')

        before = s.read(FLASH, FLASH_SIZE)
        (out / 'before.bin').write_bytes(before)
        live = before[BOOT - FLASH:BOOT - FLASH + SECTOR]
        live_sha = hashlib.sha256(live).hexdigest()
        step('dump before', sha256=hashlib.sha256(before).hexdigest(), fcfb_matches=before[:512] == fcfb,
             live_boot_sector=live_sha, live_is_stock=live == stock)
        if before[:512] != fcfb or live_sha not in known:
            raise SystemExit('PRECONDITION FAILED (FCFB or unknown live boot sector): nothing written')
        expected = bytearray(before)
        if a.boot_sector and sel_image.parse_cfg(new_sector)['default_mode'] == 1:
            slot_now = {k: before[v - FLASH:v - FLASH + SLOT_LEN] for k, v in SLOTS.items()}
            slot_now.update(images)
            if not any(sel_image.image_valid(slot_now[k], cfg) for k in 'ab'):
                raise SystemExit('refusing a NAM-default sector with no valid NAM image: nothing written')
        if a.dry_run:
            step('dry run: stop before any write')
            mb.reset(reopen=False)                 # nothing written: back to normal boot, no replug needed
            step('reset')
            return

        for k, img in images.items():
            addr = SLOTS[k]
            s.erase(addr, SLOT_LEN)
            s.program(addr, img)
            back = s.read(addr, SLOT_LEN)
            want = img + b'\xff' * (SLOT_LEN - len(img))
            step(f'image {k} written', addr=hex(addr), bytes=len(img), readback_ok=back == want,
                 selector_accepts=sel_image.image_valid(back, cfg))
            if back != want:
                raise SystemExit(f'image {k} read back wrong (boot path untouched; pedal still boots as before)')
            expected[addr - FLASH:addr - FLASH + SLOT_LEN] = want

        if bank is not None:
            s.erase(BANK, BANK_LEN)
            s.program(BANK, bank)
            back = s.read(BANK, BANK_LEN)
            want = bank + b'\xff' * (BANK_LEN - len(bank))
            step('capture bank written', bytes=len(bank), readback_ok=back == want)
            if back != want:
                raise SystemExit('capture bank read back wrong (boot path untouched; NAM ignores a bad bank)')
            expected[BANK - FLASH:BANK - FLASH + BANK_LEN] = want

        if new_sector is not None and new_sector != live:
            good = False
            for attempt in range(1, 4):
                t1 = time.perf_counter()
                s.erase(BOOT, SECTOR)
                s.program(BOOT, new_sector)
                window_ms = round((time.perf_counter() - t1) * 1000, 1)
                back = s.read(BOOT, SECTOR)
                step(f'boot sector attempt {attempt}', window_ms=window_ms, readback_ok=back == new_sector)
                if back == new_sector:
                    good = True
                    break
            if not good:
                for attempt in range(1, 4):
                    s.erase(BOOT, SECTOR)
                    s.program(BOOT, stock)
                    if s.read(BOOT, SECTOR) == stock:
                        step('new sector failed; STOCK boot sector restored and verified')
                        raise SystemExit(2)
                step('STOPPED WITHOUT RESET: boot sector not verified; flashloader left running')
                raise SystemExit(3)
            expected[BOOT - FLASH:BOOT - FLASH + SECTOR] = new_sector
        elif new_sector is not None:
            step('boot sector already as requested: not rewritten')

        after = s.read(FLASH, FLASH_SIZE)
        (out / 'after.bin').write_bytes(after)
        changed = [hex(FLASH + i) for i in range(0, FLASH_SIZE, SECTOR) if before[i:i + SECTOR] != after[i:i + SECTOR]]
        step('dump after', sha256=hashlib.sha256(after).hexdigest(), equals_expected=after == bytes(expected),
             changed_sectors=changed[:80], changed_count=len(changed))
        if after != bytes(expected):
            bad = [i for i in range(0, FLASH_SIZE, SECTOR) if after[i:i + SECTOR] != expected[i:i + SECTOR]]
            rereads = {i: [s.read(FLASH + i, SECTOR) for _ in range(3)] for i in bad if ik_unstable_ok(i)}
            verdict = classify_mismatch(bad, rereads)
            step('after-dump mismatch classified', **verdict)
            if verdict['real_changes']:
                step('STOPPED WITHOUT RESET: flash differs from expected')
                raise SystemExit(3)
        mb.reset(reopen=False)
    step('reset')
    if a.expect_tonex:
        loader.wait(lambda: loader.port_for(0x1963) is not None, 40, 'stock ToneX after reset')
        step('stock ToneX enumerated', ok=True)
    log['passed'] = True
    (out / 'install.json').write_text(json.dumps(log, indent=2) + '\n')
    print('INSTALL STEP PASSED', flush=True)


if __name__ == '__main__':
    main()
