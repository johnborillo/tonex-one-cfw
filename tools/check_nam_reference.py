#!/usr/bin/env python3
"""Compare the embedded LSTM kernel with pinned upstream NAM on host vectors.
The upstream render target must already be built (its core objects are reused).
Binary vectors/executables belong in an ignored _build directory.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def f32(values):return b''.join(struct.pack('<f',x) for x in values)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--reference-build',type=Path,required=True)
    parser.add_argument('--fixture-dir',type=Path,default=ROOT/'fw/dsp/_build')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'analysis/nam/_build')
    args=parser.parse_args();out=args.output_dir.resolve();out.mkdir(parents=True,exist_ok=True)
    subprocess.run([sys.executable,'-B',str(ROOT/'tools/prepare_nam_fixture.py'),
                    '--reference',str(args.reference),'--output-dir',str(args.fixture_dir)],check=True,stdout=subprocess.DEVNULL)
    fixture=json.loads((args.fixture_dir/'fixture.json').read_text())
    objects=list((args.reference_build/'tools/CMakeFiles/render.dir/__/NAM').rglob('*.o'))
    if not objects:raise ValueError('Build the upstream render target first')
    subprocess.run(['c++','-std=c++20','-O2','-I'+str(args.reference),
                    '-I'+str(args.reference/'Dependencies/eigen'),
                    '-I'+str(args.reference/'Dependencies/nlohmann'),str(ROOT/'tools/nam_reference_main.cpp'),
                    *map(str,objects),'-o',str(out/'nam_reference')],check=True)
    subprocess.run(['cc','-std=c11','-O2','-ffp-contract=off',
                    '-I'+str(ROOT/'fw/dsp'),'-I'+str(args.fixture_dir.resolve()),
                    str(ROOT/'tools/nam_kernel_main.c'),'-lm','-o',str(out/'nam_kernel')],check=True)
    rate=int(fixture['sample_rate'])
    random=[];seed=0x12345678
    for _ in range(8192):
        seed=(1664525*seed+1013904223)&0xffffffff
        random.append(((seed>>8)-0x800000)/8388608.0)
    inputs=[0.0]*256+[1.0]+[0.0]*1023
    inputs += [0.25*math.sin(2*math.pi*220*i/rate) for i in range(4800)]
    inputs += [(i/4799)*2-1 for i in range(4800)]+random+[0.0]*4800
    data=f32(inputs);(out/'input.f32').write_bytes(data)
    # Separate PRNG vector is also used by the isolated MCU benchmark.
    (out/'mcu-input.f32').write_bytes(f32(random[:256]))
    results=[]
    for stem in ('input','mcu-input'):
        subprocess.run([str(out/'nam_reference'),str(args.reference/'example_models/lstm.nam'),str(out/(stem+'.f32')),str(out/(stem+'-reference.f32'))],check=True)
        subprocess.run([str(out/'nam_kernel'),str(out/(stem+'.f32')),str(out/(stem+'-kernel.f32'))],check=True)
        a=(out/(stem+'-reference.f32')).read_bytes();b=(out/(stem+'-kernel.f32')).read_bytes()
        assert len(a)==len(b)>0
        x=struct.unpack('<'+'f'*(len(a)//4),a);y=struct.unpack('<'+'f'*(len(b)//4),b)
        assert all(math.isfinite(v) for v in (*x,*y))
        errors=[abs(u-v) for u,v in zip(x,y)]
        result={'vector':stem,'samples':len(x),'max_abs_error':max(errors),
                'rms_error':math.sqrt(sum(v*v for v in errors)/len(errors)),
                'tolerance_max_abs':1e-5,'passed':max(errors)<=1e-5,
                'reference_sha256':hashlib.sha256(a).hexdigest()}
        results.append(result)
        if not result['passed']:raise ValueError('Embedded kernel differs from upstream: '+str(result))
    report={'fixture':fixture,'prewarm':False,'block_frames':32,'host_vectors':results,
            'scope':'host numerical comparison; does not establish MCU speed or live NAM audio'}
    (out/'comparison.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
