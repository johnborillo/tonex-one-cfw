#!/usr/bin/env python3
"""Build the flash boot selector and the NAM boot-header sector (FLASH_INSTALL_PLAN G4).

Outputs (fw/boot_selector/_build/):
  selector-flash.elf / selector-ram.elf     same code linked at 0x60001500 and the RAM test address
  boot-sector-nam-tonex-default.bin         4 KB sector for G5 (selector defaults to ToneX)
  boot-sector-nam-nam-default.bin           4 KB sector for G6 (selector defaults to NAM)
  ram-test/*.bin                            the same sector with RAM-test configs + SDP IVTs
  selector.json                             hashes and the checks below

Checks (any failure aborts):
  - host unit tests of sel_logic.h pass
  - no undefined symbols, no RAM variables, code <= 0xA00 bytes
  - the flash and RAM links differ ONLY in the vector-table words (code is position-independent),
    so the bytes RAM-tested on the pedal are the bytes that go into flash
  - sector bytes 0x000-0x467 equal IK's original header except the IVT entry word, so the ROM
    runs IK's DCD byte-for-byte; and the layout passes flash_g3_boot_sector.check_sector_layout
"""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'fw/boot_selector'
OUT = SRC / '_build'
sys.path.insert(0, str(ROOT / 'deskkit'))
from flash_g3_boot_sector import check_sector_layout   # noqa: E402
import sel_image   # noqa: E402

FLASH_SECTOR = 0x60001000
SEL_OFF, CFG_OFF, DCD_END = 0x500, 0xF00, 0x468
RAM_SECTOR = 0x20250000            # RAM test: sector image, IVT at +0x1000
RAM_IVT = RAM_SECTOR + 0x1000
RAM_IMAGE_A, RAM_IMAGE_B = 0x20210000, 0x20230000
SLOT_LEN = 0x20000
FLASH_IMAGE_A, FLASH_IMAGE_B = 0x60FC0000, 0x60FE0000
IK_VECTORS, LOAD_ADDR, GPR17 = 0x60002000, 0x20000000, 0xFFFFAAAA
CFLAGS = ['-mcpu=cortex-m7', '-mthumb', '-Os', '-ffreestanding', '-nostdlib', '-fno-builtin',
          '-fno-common', '-fno-pic', '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wshadow',
          '-ffunction-sections', '-Wl,--gc-sections', '-Wl,--no-warn-rwx-segments']


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw).stdout


def host_tests():
    exe = OUT / 'test_sel_logic'
    run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-O1', str(SRC / 'test_sel_logic.c'), '-o', str(exe)])
    out = run([str(exe)])
    if not out.strip().endswith('0 failures'):
        raise SystemExit('host tests failed:\n' + out)
    return out.strip()


def link(base, name):
    elf = OUT / f'{name}.elf'
    run(['arm-none-eabi-gcc', *CFLAGS, f'-Wl,--defsym=SEL_BASE={base:#x}', '-T', str(SRC / 'selector.ld'),
         str(SRC / 'sel_start.S'), str(SRC / 'selector.c'), '-o', str(elf)])
    binf = OUT / f'{name}.bin'
    run(['arm-none-eabi-objcopy', '-O', 'binary', '-j', '.text', str(elf), str(binf)])
    undefined = run(['arm-none-eabi-nm', '-u', str(elf)]).strip()
    if undefined:
        raise SystemExit(f'undefined symbols in {name}: {undefined}')
    code = binf.read_bytes()
    if len(code) > CFG_OFF - SEL_OFF:
        raise SystemExit('selector too large')
    sp, reset = struct.unpack('<2I', code[:8])
    if sp != 0x20280000 or reset != base + 0x40 + 1:
        raise SystemExit(f'{name}: unexpected vectors {sp:#x} {reset:#x}')
    return code


config = sel_image.config_block      # same code the installer uses on the user's PC
sector = sel_image.build_sector


def sdp_ivt(entry):
    """IVT for an SDP jump-address at RAM_IVT (same layout desk_load uses), no DCD."""
    return struct.pack('<8I', 0x412000D1, entry, 0, 0, RAM_IVT + 0x20, RAM_IVT, 0, 0) + \
        struct.pack('<3I', RAM_SECTOR, 0x2000, 0)


def stock_sector(path):
    """IK's original boot sector: a 4 KB sector file, or bytes 0x1000-0x1FFF of a 16 MB stock backup."""
    data = Path(path).read_bytes()
    ik = data[0x1000:0x2000] if len(data) == 0x1000000 else data
    if len(ik) != 0x1000 or hashlib.sha256(ik).hexdigest()[:8] != 'ea2f5463':
        raise SystemExit(f'{path}: not the expected IK boot-header sector (or a stock backup containing it)')
    return ik


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--stock', type=Path, help='your original boot sector or a stock flash backup; without it only '
                    'the selector code is built (the installer makes the sectors on your PC)')
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    (OUT / 'ram-test').mkdir(exist_ok=True)
    report = {'host_tests': host_tests()}
    default = ROOT / 'backups/flash-readonly-20261130.bin'      # the developer's own backup, if present
    src = a.stock or (default if default.exists() else None)
    flash_base, ram_base = FLASH_SECTOR + SEL_OFF, RAM_SECTOR + SEL_OFF
    fcode, rcode = link(flash_base, 'selector-flash'), link(ram_base, 'selector-ram')
    if len(fcode) != len(rcode):
        raise SystemExit('flash and RAM links differ in size')
    diff = [i for i in range(0, len(fcode), 4) if fcode[i:i + 4] != rcode[i:i + 4]]
    if any(not (4 <= i < 64) for i in diff):
        raise SystemExit(f'code is not position-independent: words differ at {[hex(i) for i in diff]}')
    report['selector'] = {'bytes': len(fcode), 'differing_words_flash_vs_ram': [hex(i) for i in diff],
                          'code_sha256_after_vectors': hashlib.sha256(fcode[64:]).hexdigest(),
                          'selector_flash_bin': hashlib.sha256(fcode).hexdigest()}
    if src is None:
        report['sectors'] = 'skipped: no --stock given (selector-flash.bin is what the installer needs)'
        (OUT / 'selector.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps(report, indent=2))
        return
    ik = stock_sector(src)

    for mode, name in ((0, 'tonex-default'), (1, 'nam-default')):
        s = sector(ik, fcode, config(mode, FLASH_IMAGE_A, FLASH_IMAGE_B, IK_VECTORS), flash_base)
        if not check_sector_layout(s):
            raise SystemExit('sector fails the IVT layout check')
        changed = [hex(i) for i in range(DCD_END) if s[i] != ik[i]]
        if not changed or any(int(c, 16) not in range(4, 8) for c in changed):   # IVT entry word only
            raise SystemExit(f'IK header bytes changed beyond the entry word: {changed}')
        (OUT / f'boot-sector-nam-{name}.bin').write_bytes(s)
        report[f'boot-sector-nam-{name}'] = hashlib.sha256(s).hexdigest()

    # RAM tests: ToneX stand-in = a RAM image pre-loaded at 0x20000000 (its vector table).
    tests = {
        'tonex-default': config(0, RAM_IMAGE_A, RAM_IMAGE_B, LOAD_ADDR),
        'nam-default': config(1, RAM_IMAGE_A, RAM_IMAGE_B, LOAD_ADDR),
        'bad-config': config(1, RAM_IMAGE_A, RAM_IMAGE_B, LOAD_ADDR)[:-1] + b'\x00',
    }
    for name, cfg in tests.items():
        s = sector(ik, rcode, cfg, ram_base)
        (OUT / 'ram-test' / f'sector-{name}.bin').write_bytes(s)
    # SDP jump-address calls the IVT entry as code (Thumb address), as desk_load.py uses it;
    # the reset handler sets its own SP, so this runs the same instructions as a flash boot.
    reset, fault = struct.unpack('<2I', rcode[4:12])
    (OUT / 'ram-test' / 'ivt-reset.bin').write_bytes(sdp_ivt(reset))
    (OUT / 'ram-test' / 'ivt-fault.bin').write_bytes(sdp_ivt(fault))      # fault handler entry
    report['ram_test'] = {'sector': hex(RAM_SECTOR), 'ivt': hex(RAM_IVT), 'image_a': hex(RAM_IMAGE_A),
                          'image_b': hex(RAM_IMAGE_B), 'fault_handler': hex(fault)}
    (OUT / 'selector.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
