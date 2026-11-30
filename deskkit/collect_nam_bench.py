#!/usr/bin/env python3
"""Load an isolated NAM test image, collect !y, restore normal passthrough.
Optionally wait for a named idle-monitor summary before touching the pedal.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def main():
    import serial
    import desk_load as loader
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf',type=Path,required=True)
    parser.add_argument('--restore-elf',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--await-idle-summary',type=Path)
    args=parser.parse_args();args.output_dir.mkdir(parents=True,exist_ok=False)
    if args.await_idle_summary:
        deadline=time.monotonic()+2100
        while not args.await_idle_summary.exists():
            if time.monotonic()>deadline:raise SystemExit('Idle monitor did not complete in time; pedal untouched')
            time.sleep(1)
        summary=json.loads(args.await_idle_summary.read_text())
        if not summary['passed']:raise SystemExit('Idle monitor failed; not starting another hardware test')
    log=[];result={'elf_sha256':hashlib.sha256(args.elf.read_bytes()).hexdigest(),
                   'restore_elf_sha256':hashlib.sha256(args.restore_elf.read_bytes()).hexdigest(),
                   'capture_complete':False,'restored':False}
    def run_load(path,muted):
        command=[sys.executable,'-B','-u',str(Path(__file__).with_name('desk_load.py')),'--elf',str(path.resolve())]
        if muted:command.append('--muted')
        r=subprocess.run(command,capture_output=True,text=True,timeout=100)
        log.append(r.stdout+r.stderr)
        if r.returncode:raise RuntimeError(r.stdout+r.stderr)
    try:
        run_load(args.elf,True)
        with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.1) as s:
            s.dtr=True;loader.read_for(s,0.7);s.write(b'!y')
            capture='';deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                line=s.readline().decode('ascii',errors='replace')
                capture+=line
                if 'NAM_ERROR' in line:raise RuntimeError(line)
                if line.strip()=='NAM_END 256':
                    result['capture_complete']=True;break
            (args.output_dir/'mcu-capture.log').write_text(capture)
            if not result['capture_complete']:raise RuntimeError('Incomplete MCU benchmark capture')
            print(next(line for line in capture.splitlines() if line.startswith('NAM_BENCH')),flush=True)
            loader.read_for(s,0.6);loader.verify_audio(s,False)
    finally:
        try:
            run_load(args.restore_elf,False);result['restored']=True
        finally:
            (args.output_dir/'loads.log').write_text('\n'.join(log))
            (args.output_dir/'capture.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':main()
