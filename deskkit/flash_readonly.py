#!/usr/bin/env python3
"""READ-ONLY: dump the ToneX One's 16 MB QSPI flash and read boot/fuse registers.

Path (same as the 2026-11-27 stock backup): stock app -> NXP ROM serial downloader
(SDP, 1fc9:0135) -> ROM READ_REGISTER for boot/fuse words -> RAM flashloader
(15a2:0073) -> configure FlexSPI from this unit's own FCFB -> read-memory -> reset.

Nothing here erases or writes flash, EEPROM or fuses. The only writes are into RAM
(flashloader image, FCFB copy). A guard refuses to run if any command in the plan
could program flash or fuses. Unplug/replug at any time returns to stock ToneX.

Usage (desk kit folder, pedal on USB):
    python flash_readonly.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --out dump.bin
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import desk_load as loader

SDP = ['-u', '0x1fc9,0x0135', '--']
BL = ['-u', '0x15a2,0x0073', '--']
FLASH, FLASH_SIZE = 0x60000000, 0x1000000
# Boot/fuse words read through the ROM (it has the fuse controller clocked; reading
# these from our own firmware stalls the bus). Addresses: SRC and OCOTP shadows.
REGISTERS = {
    'SRC_SBMR1': 0x400F8004, 'SRC_SRSR': 0x400F8008, 'SRC_SBMR2': 0x400F801C,
    'SRC_GPR9': 0x400F8040, 'SRC_GPR10': 0x400F8044,
    'OCOTP_LOCK': 0x401F4400, 'OCOTP_CFG4_BOOT_CFG0': 0x401F4450,
    'OCOTP_CFG5_BOOT_CFG1_SEC': 0x401F4460, 'OCOTP_CFG6_BOOT_CFG2': 0x401F4470,
    'OCOTP_0x6D0': 0x401F46D0, 'OCOTP_0x6E0': 0x401F46E0,
}
FORBIDDEN = re.compile(r'(flash-erase|erase|fuse|efuse|program|write-memory\s+0x6|load-image|receive-sb)', re.I)


def tool(app):
    return [sys.executable, '-m', f'spsdk.apps.{app}']


def run(app, args, timeout=60, check=True):
    line = ' '.join(str(a) for a in args)
    if FORBIDDEN.search(line):
        raise SystemExit(f'REFUSED (read-only tool): {line}')
    result = subprocess.run(tool(app) + [str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f'{app} {line} failed: {result.stdout}{result.stderr}')
    return result.stdout + result.stderr


def enter_sdp():
    if loader.sdp_present():
        return
    import serial
    if loader.port_for(0xcafe):                           # our firmware (RAM or flash): stock first
        loader.leave_cfw()
        time.sleep(1.0)
    port = loader.port_for(0x1963)
    if not port:
        raise SystemExit('stock ToneX not found on USB')
    with serial.Serial(port, 115200, timeout=1) as s:
        s.write(loader.ENTER_SDP)                         # IK's own reboot-to-loader request
        time.sleep(0.3)
    loader.wait(loader.sdp_present, 15, 'NXP ROM loader (1fc9:0135)')


def read_registers():
    values = {}
    for name, address in REGISTERS.items():
        out = run('sdphost', SDP + ['read-register', hex(address), '32', '4'], timeout=15, check=False)
        first = out.strip().splitlines()[0] if out.strip() else ''
        data = re.fullmatch(r'\s*((?:[0-9a-fA-F]{2}\s+){3}[0-9a-fA-F]{2})\s*', first)   # 4 bytes, little-endian
        values[name] = ('0x%08x' % int.from_bytes(bytes.fromhex(data.group(1).replace(' ', '')), 'little')
                        if data else 'unreadable: ' + first[-80:])
    return values


def dump(flashloader, fcfb_path, out, registers=True, progress=print):
    """Read-only 16 MB dump to `out` (refuses to overwrite). Returns the report dict."""
    out = Path(out)
    if out.exists():
        raise SystemExit(f'{out} exists; refusing to overwrite a dump')
    fcfb = Path(fcfb_path).read_bytes()
    if len(fcfb) != 512 or fcfb[:4] != b'FCFB':
        raise SystemExit('fcfb.bin must be the 512-byte FCFB (starts with "FCFB")')
    enter_sdp()
    report = {'registers': read_registers()} if registers else {}
    run('sdphost', SDP + ['write-file', '0x20000000', flashloader])
    run('sdphost', SDP + ['jump-address', '0x20000400'])
    deadline = time.monotonic() + 15
    while 'Current Version' not in run('blhost', BL + ['get-property', '1'], timeout=10, check=False):
        if time.monotonic() > deadline:
            raise SystemExit('flashloader (15a2:0073) did not start')
        time.sleep(0.5)
    run('blhost', BL + ['write-memory', '0x20200000', fcfb_path])      # RAM only
    run('blhost', BL + ['configure-memory', '9', '0x20200000'])
    progress('reading 16 MB (a few minutes)...')
    run('blhost', BL + ['read-memory', hex(FLASH), hex(FLASH_SIZE), out, '9'], timeout=1800)
    data = out.read_bytes()
    if len(data) != FLASH_SIZE:
        raise SystemExit(f'short dump: {len(data)} bytes')
    report['sha256'] = hashlib.sha256(data).hexdigest()
    report['fcfb_matches'] = data[:512] == fcfb
    run('blhost', BL + ['reset'], check=False)
    out.with_suffix('.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--flashloader', type=Path, required=True)
    parser.add_argument('--fcfb', type=Path, required=True, help="this unit's FCFB (first 512 B of its stock flash)")
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--registers-only', action='store_true')
    args = parser.parse_args(argv)
    if args.registers_only:
        enter_sdp()
        print(json.dumps(read_registers(), indent=2), flush=True)
        return
    report = dump(args.flashloader, args.fcfb, args.out)
    print(json.dumps(report.get('registers', {}), indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != 'registers'}, indent=2))
    print('Read-only dump complete; the pedal returns to stock ToneX (unplug/replug if not).')


if __name__ == '__main__':
    main()
