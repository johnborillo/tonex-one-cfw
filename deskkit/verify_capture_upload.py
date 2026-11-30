#!/usr/bin/env python3
"""Silent runtime A2 slot acceptance: upload/replay, active swaps and rejection tests.
All model audio stays muted. Restores the normal image muted even after failure.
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
import zlib

from capture_protocol import convert_model, encode_metadata, frame_header, parse_upload
from capture_upload import CaptureClient
import verify_dsp as v


def main():
    import serial
    import desk_load as loader
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--elf', type=Path, required=True)
    p.add_argument('--restore-elf', type=Path, required=True)
    p.add_argument('--models', type=Path, nargs=3, required=True, help='demo, Matchless A, Matchless J')
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--dwell', type=int, default=30)
    p.add_argument('--verify-auto-code', action='store_true', help='check runtime mono ITCM / stereo DTCM selection')
    args = p.parse_args()
    out = args.output_dir; out.mkdir(parents=True, exist_ok=False)
    models = [convert_model(f.read_bytes(), f.stem) for f in args.models]
    result = {'elf_sha256':hashlib.sha256(args.elf.read_bytes()).hexdigest(),
              'scope':'runtime-slot machine checks, output muted; no listening claim',
              'models':[m[2] for m in models], 'checks':[], 'passed':False, 'restored':False}
    loads = []

    def load(path):
        run = subprocess.run([sys.executable,'-B','-u',str(Path(__file__).with_name('desk_load.py')),
                              '--elf',str(path.resolve()),'--muted'],capture_output=True,text=True,timeout=100)
        loads.append(run.stdout+run.stderr)
        if run.returncode:
            raise RuntimeError(run.stdout+run.stderr)

    def record(name, **data):
        item = {'test':name,'passed':True,**data}; result['checks'].append(item)
        print(json.dumps(item),flush=True)

    try:
        load(args.elf)
        with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.1,write_timeout=5) as s, (out/'status.log').open('w') as log:
            s.dtr=True; loader.read_for(s,0.6)
            def log_line(line): log.write(line+'\n');log.flush()
            client = CaptureClient(s,log_line)

            def status():
                d = v.parse_dsp(client.wait(lambda x:x.startswith('DSP ')))
                if d['late'] or d['skipped'] or d['unpublished'] or d['nonfinite'] or d['guard'] or d['dac']:
                    raise ValueError('DSP fault or audible output: '+str(d))
                return d

            def capture(name):
                s.reset_input_buffer(); s.write(b'!C'); report=''; deadline=time.monotonic()+12
                while time.monotonic()<deadline and 'CAP 4095 ' not in report:
                    report += loader.read_for(s,0.2)
                v.parse_pairs(report)
                (out/(name+'.txt')).write_text(report)
                state = status()
                record('capture '+name,proc_max=state['proc_max'],stack=state['stack_used'])

            def rejected(operation, text):
                try: operation()
                except ValueError as error:
                    if text not in str(error): raise
                else: raise ValueError('Expected rejection: '+text)
                status();record('reject '+text)

            if any(vv['valid'] for vv in client.slots()): raise ValueError('Slots not empty at boot')
            rejected(lambda:client.action(0,'S'),'empty')
            record('empty boot and unselectable empty slot')
            s.write(b'!~48!l-18!z060');client.wait(lambda x:x.startswith('DSP rate=48000 '))
            for index,(blob,meta,provenance) in enumerate(models):
                client.add(0,blob,meta)
                live=client.slots()[0]
                if live['crc32']!=f'{zlib.crc32(blob):08x}' or live['sha256']!=provenance['source_sha256']:
                    raise ValueError('Stored capture identity mismatch')
                client.action(0,'S')
                s.write(b'!sA2N!r1!m1');client.wait(lambda x:x.startswith('DSP ') and 'src=test' in x and 'proc=nam+0dB' in x)
                status()
                if args.verify_auto_code:
                    client.wait(lambda x:x.startswith('A2 ') and 'a2_stereo=0' in x and 'a2_code=itcm' in x)
                capture(f'model-{index}')
                if index==0:
                    old=client.slots()[0]
                    bad=bytearray(frame_header(0,blob));bad[-1]^=1
                    s.write(bad);client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U ready'))
                    s.write(b'!q!O1!~44'+blob[9:])
                    reply=client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U crc'))
                    rejected(lambda:client.action(0,'A'),'not_staged')
                    # The embedded reset/unmute/rate commands above must remain payload bytes.
                    status();record('bad CRC with embedded console commands rejected')
                    bad_nan=struct.pack('<I',0x7fc00000)+blob[4:]
                    rejected(lambda:client.frame(0,bad_nan),'nonfinite')
                    s.write(frame_header(0,blob));client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U ready'))
                    s.write(blob[:97])
                    client.wait(lambda x:x.startswith('UPLOAD slot=0 kind=U timeout'),seconds=5)
                    rejected(lambda:client.action(0,'A'),'not_staged')
                    record('short upload timed out')
                    for header,error in ((b'!U0'+struct.pack('<II',0xffffffff,0),'length'),
                                         (b'!U9'+struct.pack('<II',len(blob),0),'slot')):
                        s.write(header)
                        client.wait(lambda x:x.startswith('UPLOAD ') and f' {error} ' in x)
                        record('reject header '+error)
                    if client.slots()[0]!=old: raise ValueError('Rejected upload changed live slot')
                    capture('model-0-after-rejections')
                record('verified model identity '+str(index))

            # Both models exist: exercise stereo replacements while processing, without
            # resetting counters so a hidden late block cannot be erased by mode changes.
            client.add(0,*models[1][:2]);client.add(1,*models[2][:2])
            s.write(b'!sA2M!r1!m1');client.wait(lambda x:x.startswith('DSP ') and 'nam_model=a2dual ' in x)
            if args.verify_auto_code:
                client.wait(lambda x:x.startswith('A2 ') and 'a2_stereo=1' in x and 'a2_code=dtcm(itcm_ready)' in x)
                record('automatic mono ITCM / stereo DTCM code selection')
            for index in (0,1,0,1):
                client.add(index,*models[1+index][:2]);status()
            record('four active stereo replacements, no reset of counters',**status())
            s.write(b'!sKLC');capture('pair-left')
            s.write(b'!sKRC');capture('pair-right')
            start=time.monotonic();worst=0
            while time.monotonic()-start<args.dwell:
                d=status();worst=max(worst,d['proc_max'])
            record('stereo dwell',seconds=args.dwell,max_cycles=worst)
            client.frame(1,encode_metadata(name='quoted "capture"',balance_db=3),'u');client.action(1,'E')
            if client.slots()[1]['balance_db']!=3:raise ValueError('Optional balance not stored')
            s.write(b'!sKRC!m1');capture('pair-right-balanced')
            client.frame(1,encode_metadata(),'u');client.action(1,'E')
            if client.slots()[1]['balance_db']:raise ValueError('Absent balance did not restore native')
            record('optional metadata edit and native defaults')
            client.action(0,'S');client.action(1,'X')
            if status()['proc']!='nam+0dB':raise ValueError('Removing inactive slot stopped live model')
            client.action(0,'X')
            if status()['proc']!='bypass+0dB':raise ValueError('Removing active slot did not fall back to dry')
            rejected(lambda:client.action(0,'S'),'empty')
            if any(vv['valid'] for vv in client.slots()):raise ValueError('Removal failed')
            record('remove inactive/active and reject empty selection')
            client.add(0,*models[0][:2])
        load(args.elf)
        with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.1) as s:
            s.dtr=True
            if any(vv['valid'] for vv in CaptureClient(s).slots()):raise ValueError('Reload retained RAM captures')
        record('RAM captures cleared by reload')
        result['passed']=True
    except Exception as error:
        result['failure']=str(error)
        raise
    finally:
        try:
            load(args.restore_elf);result['restored']=True
        finally:
            (out/'loads.log').write_text('\n'.join(loads))
            (out/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
            print(json.dumps(result),flush=True)


if __name__=='__main__':main()
