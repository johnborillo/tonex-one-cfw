#!/usr/bin/env python3
"""Extended muted A2 stereo upload stress, followed by steady processing and replay captures."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import time
import zlib

from capture_protocol import convert_model, encode_metadata, frame_header
from capture_upload import CaptureClient
import verify_dsp as v


def main():
    import serial
    import desk_load as loader
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--elf',type=Path,required=True)
    p.add_argument('--restore-elf',type=Path,required=True)
    p.add_argument('--models',type=Path,nargs=3,required=True,help='demo, Matchless A, Matchless J')
    p.add_argument('--seconds',type=int,default=600)
    p.add_argument('--mixed-seconds',type=int,default=420)
    p.add_argument('--interval',type=int,default=10)
    p.add_argument('--output-dir',type=Path,required=True)
    args=p.parse_args()
    if not 10 <= args.mixed_seconds <= args.seconds or args.interval<1:p.error('invalid durations')
    out=args.output_dir;out.mkdir(parents=True,exist_ok=False)
    models=[convert_model(path.read_bytes(),path.stem) for path in args.models]
    result={'started_at_utc':datetime.now(timezone.utc).isoformat(),
      'elf_sha256':hashlib.sha256(args.elf.read_bytes()).hexdigest(),
      'scope':'extended runtime slot stress; model output muted; no listening claim',
      'target_seconds':args.seconds,'mixed_seconds':args.mixed_seconds,
      'operations':{},'passed':False,'restored_muted':False}
    loads=[];status_count=0;audio_count=0;max_cycles=0;max_stack=0;last_dsp={}
    uptime=None;last_frame=None;last_audio_at=None
    def load(path):
        r=subprocess.run([sys.executable,'-B','-u',str(Path(__file__).with_name('desk_load.py')),
           '--elf',str(path.resolve()),'--muted'],capture_output=True,text=True,timeout=100)
        loads.append(r.stdout+r.stderr)
        if r.returncode:raise RuntimeError(r.stdout+r.stderr)
    def count(name):result['operations'][name]=result['operations'].get(name,0)+1
    try:
        load(args.elf)
        with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.1,write_timeout=5) as s, (out/'status.log').open('w') as log:
            s.dtr=True;loader.read_for(s,0.6)
            def audit(line):
                nonlocal status_count,audio_count,max_cycles,max_stack,last_dsp,uptime,last_frame,last_audio_at
                log.write(line+'\n');log.flush()
                if line.startswith('[a '):
                    if 'err rx=0 tx=0' not in line or 'out=muted' not in line:raise ValueError('Audio fault: '+line)
                    peaks=re.search(r'\| OUT ([0-9a-f ]+) \|',line)
                    if not peaks or any(int(x,16) for x in peaks[1].split()):raise ValueError('Nonzero DAC words: '+line)
                    frame=int(re.search(r'frames=(\d+)',line)[1])
                    if last_frame is not None and frame<=last_frame:raise ValueError('Audio frame reset/stall')
                    last_frame=frame;last_audio_at=time.monotonic();audio_count+=1
                elif line.startswith('AUDIO '):
                    if 'ready=1 i2cerr=0' not in line:raise ValueError('Initialization fault: '+line)
                    value=int(re.search(r'uptime_ms=(\d+)',line)[1])
                    if uptime is not None and value<=uptime:raise ValueError('Firmware reset/stall')
                    uptime=value
                elif line.startswith('DSP '):
                    d=v.parse_dsp(line)
                    for key in ('late','skipped','unpublished','guard','clips','nonfinite','dac'):
                        if d[key]:raise ValueError(f'{key} fault: '+line)
                    if d['stack_used']>3584:raise ValueError('Observed stack margin below 512 bytes')
                    status_count+=1;max_cycles=max(max_cycles,d['proc_max']);max_stack=max(max_stack,d['stack_used']);last_dsp=d
            client=CaptureClient(s,audit)
            def status():
                client.wait(lambda line:line.startswith('DSP '))
                if last_audio_at is None or time.monotonic()-last_audio_at>4:raise ValueError('Missing fresh audio status')
                return dict(last_dsp)
            def capture(name):
                s.reset_input_buffer();client.pending=b'';s.write(b'!C');report='';deadline=time.monotonic()+12
                while time.monotonic()<deadline and 'CAP 4095 ' not in report:report+=loader.read_for(s,0.2)
                v.parse_pairs(report);(out/(name+'.txt')).write_text(report)
                for line in report.splitlines():
                    if line.startswith(('[a ','AUDIO ','DSP ')):audit(line)
            def replace(slot,index):
                client.add(slot,*models[index][:2]);count('replace')
            def reject(kind):
                slot=0;blob=models[1][0];before=client.slots()[slot]
                if kind==0:
                    header=bytearray(frame_header(slot,blob));header[-1]^=1;s.write(header)
                    client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U ready'))
                    s.write(blob);client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U crc'))
                    count('bad_crc')
                elif kind==1:
                    try:client.frame(slot,struct.pack('<I',0x7fc00000)+blob[4:])
                    except ValueError as e:
                        if 'nonfinite' not in str(e):raise
                    else:raise ValueError('NaN upload accepted')
                    count('nan')
                elif kind==2:
                    s.write(frame_header(slot,blob));client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U ready'))
                    s.write(blob[:73]);client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U timeout'),seconds=5)
                    count('short')
                else:
                    metadata=bytearray(encode_metadata());metadata[0]=255
                    try:client.frame(slot,metadata,'u')
                    except ValueError as e:
                        if 'metadata' not in str(e):raise
                    else:raise ValueError('Invalid metadata accepted')
                    count('bad_metadata')
                try:client.action(slot,'A')
                except ValueError as e:
                    if 'not_staged' not in str(e):raise
                else:raise ValueError('Rejected transaction committed')
                if client.slots()[slot]!=before:raise ValueError('Rejected upload changed live slot')
            replace(0,1);replace(1,2)
            s.write(b'!~48!l-18!z060!sA2M!r1!m1')
            client.wait(lambda x:x.startswith('DSP rate=48000 ') and 'nam_model=a2dual ' in x)
            status();capture('before-left');s.write(b'!sKRC');capture('before-right')
            started=time.monotonic();next_op=started;next_progress=started+30;iteration=0
            while time.monotonic()-started<args.seconds:
                now=time.monotonic()
                if now>=next_op and now-started<args.mixed_seconds:
                    slot=iteration%2;replace(slot,iteration%3)
                    reject(iteration%4)
                    client.frame(slot,encode_metadata(name=f'stress {iteration}',balance_db=iteration%16),'u')
                    client.action(slot,'E');count('edit')
                    if iteration%6==5:
                        client.action(slot,'X');count('remove')
                        replace(slot,1+slot);s.write(b'!sA2M')
                    iteration+=1;next_op+=args.interval
                status()
                if time.monotonic()>=next_progress:
                    print(json.dumps({'elapsed_seconds':round(time.monotonic()-started,1),
                       'operations':result['operations'],'max_cycles':max_cycles,'status_count':status_count}),flush=True)
                    next_progress+=30
            result.update(elapsed_seconds=round(time.monotonic()-started,3),mixed_iterations=iteration,
                          stress_end_state=status())
            # Preserve pre-reset stress counters above; then reset stream for deterministic replay.
            replace(0,1);replace(1,2)
            s.write(b'!sA2M!r1!m1!sKLC');client.wait(lambda x:x.startswith('DSP ') and 'nam_model=a2dual ' in x)
            capture('after-left');s.write(b'!sKRC');capture('after-right');status()
            result.update(status_records=status_count,audio_records=audio_count,max_block_cycles=max_cycles,
              max_block_deadline_fraction=max_cycles/400000,stack_used_bytes_observed=max_stack,passed=True)
    except Exception as e:
        result['failure']=str(e);raise
    finally:
        try:load(args.restore_elf);result['restored_muted']=True
        finally:
            (out/'loads.log').write_text('\n'.join(loads))
            (out/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
            print(json.dumps(result),flush=True)


if __name__=='__main__':main()
