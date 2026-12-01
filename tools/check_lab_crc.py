#!/usr/bin/env python3
"""Close the loop on the chip: the pedal's kernel-lab bench CRCs (deskkit/kernel_lab.py ->
summary.json) must equal a replica of the same bench on QEMU's Cortex-M7
(tools/qemu_a2/lab_crc_main.c) for the same capture: then the pedal computes exactly what the M7
build computes. (An x86 replica, tools/lab_crc_host.c, is shown for information: x86 fuses a few
multiply-adds differently, about -130 dB apart, so it is not bit-identical. 2026-12-01: chip ==
QEMU M7, and M7 vs official NAM Lite on the user's capture -132 dB.)

    python3 tools/check_lab_crc.py --summary lab-1/summary.json --nam A.nam [--nam B.nam]
The capture in slot A is found by its weights CRC (wcrc).
"""
import argparse, json, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'tools/_deps/bin/lab_crc_host'

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--summary', type=Path, required=True)
    ap.add_argument('--nam', type=Path, action='append', required=True)
    a = ap.parse_args()
    subprocess.run(['cc', '-std=gnu11', '-O2', '-ffp-contract=fast', '-mfma', '-I', str(ROOT / 'fw/dsp'),
                    str(ROOT / 'tools/lab_crc_host.c'), '-o', str(BIN)], check=True)
    sys.path.insert(0, str(ROOT / 'deskkit'))
    from capture_protocol import convert_model
    host = {}
    sys.path.insert(0, str(ROOT / 'tools/qemu_a2'))
    import run as qrun
    with tempfile.TemporaryDirectory() as d:
        elf = Path(d) / 'lab.elf'
        subprocess.run(['arm-none-eabi-gcc', *qrun.CFLAGS, '-I', str(ROOT / 'fw/dsp'), '-T', str(ROOT / 'tools/qemu_a2/link.ld'),
                        str(ROOT / 'tools/qemu_a2/start.c'), str(ROOT / 'tools/qemu_a2/lab_crc_main.c'), '-o', str(elf)], check=True)
        for nam in a.nam:
            w = Path(d) / 'weights.bin'; w.write_bytes(convert_model(nam.read_bytes(), nam.stem)[0])
            out = subprocess.run([str(BIN), str(w)], capture_output=True, text=True, check=True).stdout
            f = dict(x.split('=') for x in out.split())
            q = subprocess.run(['qemu-system-arm', '-M', 'mps2-an500', '-cpu', 'cortex-m7', '-nographic', '-monitor', 'none',
                                '-semihosting-config', 'enable=on,target=native', '-kernel', str(elf)],
                               cwd=d, capture_output=True, text=True, timeout=600)
            m7 = [t.split('=')[1] for t in (q.stdout + q.stderr).split() if t.startswith('crc=')]
            if len(m7) != 2 or m7[0] != m7[1]:
                raise SystemExit(f'QEMU replica failed: {q.stdout}{q.stderr}')
            host[f['wcrc']] = (nam.stem, m7[0])
            print(f'{nam.stem}: QEMU M7 {m7[0]}, x86 {f["crc"]} (x86 for information)')
    bench = json.loads(a.summary.read_text()).get('bench', {})
    ok = True
    for where, per in bench.items():
        for mask, rec in per.items():
            name, want = host.get(rec.get('wcrc', ''), (None, None))
            if name is None:
                print(f'{where} {mask}: slot A capture (wcrc {rec.get("wcrc")}) not among --nam'); ok = False; continue
            good = rec['crc'] == want
            ok &= good
            print(f'{where:8s} mask {mask}: {name}: pedal {rec["crc"]} M7 {want} {"MATCH" if good else "MISMATCH"}')
    print('pedal == M7 build of the kernel (bit-identical):', 'YES' if ok else 'NO')
    sys.exit(0 if ok else 1)

if __name__ == '__main__':
    main()
