#!/usr/bin/env python3
"""Compare stereo A2 listening-path cost with test input and DAC muted; ITCM vs DTCM code."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

from capture_protocol import convert_model
from capture_upload import CaptureClient
import verify_dsp as v


def main():
    import serial
    import desk_load as loader
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--elf',type=Path,nargs='+',required=True)
    p.add_argument('--models',type=Path,nargs=2,required=True)
    p.add_argument('--restore-elf',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=30)
    p.add_argument('--output-dir',type=Path,required=True)
    args=p.parse_args();out=args.output_dir;out.mkdir(parents=True,exist_ok=False)
    models=[convert_model(path.read_bytes(),path.stem) for path in args.models]
    result={'scope':'stereo listen processor including DC blockers; synthetic input, DAC muted; no listening claim',
            'phase_seconds':args.seconds,'images':[],'passed':False,'restored_muted':False};loads=[]
    def load(path):
        r=subprocess.run([sys.executable,'-B','-u','desk_load.py','--elf',str(path.resolve()),'--muted'],
                         capture_output=True,text=True,timeout=100)
        loads.append(r.stdout+r.stderr)
        if r.returncode:raise RuntimeError(r.stdout+r.stderr)
    try:
        for index,image in enumerate(args.elf):
            load(image)
            entry={'name':image.name,'elf_sha256':hashlib.sha256(image.read_bytes()).hexdigest(),'phases':[]}
            result['images'].append(entry)
            with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.1,write_timeout=5) as s, (out/f'image-{index}.log').open('w') as log:
                s.dtr=True;loader.read_for(s,0.6)
                client=CaptureClient(s,lambda line:(log.write(line+'\n'),log.flush()))
                for slot,model in enumerate(models):client.add(slot,*model[:2])
                s.write(b'!O0!~48!l-18!z060!sA2S!r1!m1')
                for code in ('IT','DT'):
                    s.write(f'!sX{code}!m1'.encode())
                    client.wait(lambda line:line.startswith('DSP rate=48000 ') and 'nam_model=a2duallisten ' in line)
                    started=time.monotonic();last_seen=started;samples=[];latest={}
                    while time.monotonic()-started<args.seconds:
                        line=s.readline().decode('ascii',errors='replace').strip()
                        if line:log.write(line+'\n');log.flush()
                        if line.startswith('[a ') and ('err rx=0 tx=0' not in line or 'out=muted' not in line):
                            raise ValueError('Audio state changed: '+line)
                        if line.startswith('DSP '):
                            d=v.parse_dsp(line)
                            if any(d[key] for key in ('late','skipped','unpublished','guard','clips','nonfinite','dac')):
                                raise ValueError('DSP fault or audible output: '+line)
                            if d['nam_model']!='a2duallisten' or d['src']!='test':raise ValueError('Lost model/test source')
                            samples.append(d['proc_last']);latest=d;last_seen=time.monotonic()
                        if time.monotonic()-last_seen>4:raise ValueError('Missing DSP status')
                    if len(samples)<args.seconds:raise ValueError('Insufficient continuous status')
                    for side in ('L','R'):
                        s.reset_input_buffer();client.pending=b'';s.write(f'!sK{side}C!C'.encode())
                        capture='';deadline=time.monotonic()+12
                        while time.monotonic()<deadline and 'CAP 4095 ' not in capture:capture+=loader.read_for(s,0.2)
                        v.parse_pairs(capture);(out/f'image-{index}-{code}-{side}.txt').write_text(capture)
                    # Include any extra USB/capture interference in the maximum.
                    latest=v.parse_dsp(client.wait(lambda line:line.startswith('DSP ')))
                    if any(latest[key] for key in ('late','skipped','unpublished','guard','clips','nonfinite','dac')):
                        raise ValueError('Post-capture DSP fault')
                    phase={'code':code,'elapsed_seconds':round(time.monotonic()-started,3),
                           'sampled_blocks':len(samples),'sampled_median_cycles':statistics.median(samples),
                           'sampled_mean_cycles':statistics.mean(samples),'max_cycles':latest['proc_max'],
                           'deadline_cycles':latest['deadline_cycles'],'max_fraction':latest['proc_max']/latest['deadline_cycles'],
                           'stack_used':latest['stack_used'],'late':latest['late'],'guard':latest['guard'],'dac':latest['dac']}
                    entry['phases'].append(phase);print(json.dumps({'image':index,**phase}),flush=True)
        result['passed']=True
    finally:
        try:load(args.restore_elf);result['restored_muted']=True
        finally:
            (out/'loads.log').write_text('\n'.join(loads))
            (out/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
            print(json.dumps(result),flush=True)


if __name__=='__main__':main()
