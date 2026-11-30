#!/usr/bin/env python3
"""Repeat stock-to-RAM loads and save machine verification (not a listening test).

Requires a connected pedal, matching desk_load.py and audio ELF. All loads are
RAM-only. These are software resets, explicitly not physical power-cycle tests.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--cycles', type=int, default=5)
    parser.add_argument('--output-dir',type=Path,required=True)
    args = parser.parse_args()
    if not 1 <= args.cycles <= 20:
        parser.error('cycles must be 1..20')
    args.output_dir.mkdir(parents=True,exist_ok=False)
    summary = {'started_at_utc':datetime.now(timezone.utc).isoformat(),
               'elf_sha256':hashlib.sha256(args.elf.read_bytes()).hexdigest(),
               'test':'software-reset stock-to-RAM loads; full codec PDN reset each boot',
               'physical_power_cycles_tested':False,'listening_verified':False,'cycles':[]}
    for number in range(1,args.cycles+1):
        started=time.monotonic()
        result=subprocess.run([sys.executable,'-B','-u',str(Path(__file__).with_name('desk_load.py')),
                               '--elf',str(args.elf.resolve())],capture_output=True,text=True,timeout=100)
        (args.output_dir/f'pass-{number:02d}.log').write_text(result.stdout+result.stderr,encoding='utf-8')
        record={'number':number,'seconds':round(time.monotonic()-started,3),
                'returncode':result.returncode,'passed':result.returncode==0}
        summary['cycles'].append(record)
        (args.output_dir/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        print(json.dumps(record),flush=True)
        if result.returncode:
            print(result.stdout+result.stderr,flush=True)
            raise SystemExit('Startup verification failed; inspect saved log')
    print('All software-reset loads verified. Listening and physical power-cycle checks remain.',flush=True)


if __name__=='__main__':
    main()
