#!/usr/bin/env python3
"""Close the loop on the chip: the pedal's kernel-lab bench CRCs (deskkit/kernel_lab.py ->
summary.json) must equal a host replica of the same bench (tools/lab_crc_host.c) on the same
capture. Then pedal == host kernel bit for bit, and tools/nam_conformance.py shows the host
kernel == official NAM Lite (about -130 dB).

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
    with tempfile.TemporaryDirectory() as d:
        for nam in a.nam:
            w = Path(d) / 'w.f32'; w.write_bytes(convert_model(nam.read_bytes(), nam.stem)[0])
            out = subprocess.run([str(BIN), str(w)], capture_output=True, text=True, check=True).stdout
            f = dict(x.split('=') for x in out.split())
            host[f['wcrc']] = (nam.stem, f['crc'])
    bench = json.loads(a.summary.read_text()).get('bench', {})
    ok = True
    for where, per in bench.items():
        for mask, rec in per.items():
            name, want = host.get(rec.get('wcrc', ''), (None, None))
            if name is None:
                print(f'{where} {mask}: slot A capture (wcrc {rec.get("wcrc")}) not among --nam'); ok = False; continue
            good = rec['crc'] == want
            ok &= good
            print(f'{where:8s} mask {mask}: {name}: pedal {rec["crc"]} host {want} {"MATCH" if good else "MISMATCH"}')
    print('pedal == host kernel (bit-identical):', 'YES' if ok else 'NO')
    sys.exit(0 if ok else 1)

if __name__ == '__main__':
    main()
