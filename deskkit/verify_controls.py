#!/usr/bin/env python3
"""Machine checks for CDC controls and exact digital passthrough (idle input).
Does not replace a guitar/headphone listening check. Saves a private baseline.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import time


def main():
    import serial
    import desk_load as loader
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args();args.output_dir.mkdir(parents=True,exist_ok=False)
    records=[]
    with serial.Serial(loader.port_for(0xcafe),115200,timeout=0.1) as s:
        s.dtr=True;loader.read_for(s,0.6)
        def check(name,command,required=()):
            s.reset_input_buffer();s.write(command.encode());report=''
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                report+=loader.read_for(s,0.25)
                if all(value in report for value in required) and 'err rx=0 tx=0' in report and 'ready=1 i2cerr=0' in report:
                    break
            for value in required:
                if value not in report:raise ValueError(name+': missing '+value)
            if 'err rx=0 tx=0' not in report or 'ready=1 i2cerr=0' not in report:
                raise ValueError(name+': device reports errors')
            records.append({'test':name,'passed':True});print(name,'PASS',flush=True)
            return report
        for db in (-48,0,12,-12):
            check(f'gain {db}',f'!l{db:+03d}',(f'gain={db:+d}dB',))
        check('reject invalid gain','!l+13',('gain=-12dB',))
        report=check('paired DAC volume','!v24!Q',('volume_reg=24',))
        codec=re.findall(r'CODEC ([0-9a-f ]+)',report)[-1].split()
        assert [int(codec[i],16) for i in (14,15,16,17)]==[0x24,0xff,0x24,0xff]
        check('reject DAC boost','!v00',('volume_reg=24',))
        check('restore DAC volume','!v18',('volume_reg=18',))
        check('diagnostic timeout','!z090',('timeout_ms=5400000',))
        check('reject disabled timeout','!z000',('timeout_ms=5400000',))
        for muted,db in ((True,-12),(False,-12),(False,6),(False,-48)):
            check(f'capture setup muted={muted} gain={db}',f'!l{db:+03d}!O{0 if muted else 1}',(f'gain={db:+d}dB',))
            s.write(b'!C');report=loader.read_for(s,4)
            pairs=[(int(i),int(a,16),int(b,16)) for i,a,b in re.findall(r'CAP (\d+) ([0-9a-f]{8}) ([0-9a-f]{8})',report)]
            assert [i for i,_,_ in pairs]==list(range(4096)),f'Incomplete capture: {len(pairs)}'
            def signed(v):return v-0x100000000 if v>=0x80000000 else v
            for _,raw,out in pairs:
                value=signed(raw)
                expected=0 if muted else (value >> (-db//6) if db<=0 else value*(1<<(db//6)))
                expected=max(-0x7fffff00,min(0x7fffff00,expected))
                assert signed(out)==expected,('Sample mismatch',db,raw,out,expected)
            record={'test':'exact digital capture','muted':muted,'gain_db':db,'samples':len(pairs),'passed':True}
            if not muted and db==-12:
                data=b''.join(struct.pack('<II',a,b) for _,a,b in pairs)
                (args.output_dir/'baseline-pairs.bin').write_bytes(data)
                record['baseline_sha256']=hashlib.sha256(data).hexdigest()
            records.append(record);print(json.dumps(record),flush=True)
        check('reapply profile','!O0!W143a!W0f18!W1118!R!Q',('gain=-12dB','volume_reg=18','out=muted'))
        loader.verify_audio(s,False)
        check('explicit output enable','!O1!O1',('out=ON',))
        loader.verify_audio(s,True)
    (args.output_dir/'summary.json').write_text(json.dumps({'input':'unattended idle ADC; no playing/listening claim','tests':records},indent=2)+'\n')


if __name__=='__main__':main()
