#!/usr/bin/env python3
"""Compare muted-MCU benchmark samples to the pinned host reference.
The capture is text from !y on a TONEX_NAM_BENCH image. Reports inference cost,
not live NAM latency or support for larger architectures.
"""
import argparse
import json
import math
from pathlib import Path
import re
import struct


def parse_capture(text,expected):
    if 'NAM_ERROR' in text:raise ValueError('MCU reported a benchmark error')
    bench=re.findall(r'^NAM_BENCH ([^\r\n]+)',text,re.M)
    model=re.findall(r'^NAM_MODEL sha256=(\w+) revision=(\w+)',text,re.M)
    pairs=re.findall(r'^NAM_OUT (\d+) ([0-9a-fA-F]{8})',text,re.M)
    if len(bench)!=1 or len(model)!=1 or 'NAM_END 256' not in text:
        raise ValueError('Incomplete or repeated benchmark')
    values={key:int(value) for key,value in re.findall(r'(\w+)=(\d+)',bench[0])}
    for key in ('hidden','weights','rate','frames','blocks','cpu_hz','avg_cycles','max_cycles','deadline_cycles'):
        if key not in values or values[key]<=0:raise ValueError('Invalid benchmark metadata')
    if values['max_cycles'] < values['avg_cycles'] or values['deadline_cycles'] != values['cpu_hz']*values['frames']//values['rate']:
        raise ValueError('Inconsistent cycle/deadline metadata')
    if model[0]!=(expected['model_sha256'],expected['reference_revision']):
        raise ValueError('Model/revision differs from the numerical reference')
    if (values['hidden'],values['weights'],values['rate'])!=(expected['hidden'],expected['weights'],int(expected['sample_rate'])):
        raise ValueError('MCU model shape/rate differs')
    if [int(i) for i,_ in pairs]!=list(range(256)):
        raise ValueError('Missing, duplicated, or out-of-order MCU samples')
    output=[struct.unpack('<f',struct.pack('<I',int(bits,16)))[0] for _,bits in pairs]
    if not all(math.isfinite(x) for x in output):raise ValueError('Non-finite MCU output')
    return values,output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',type=Path,required=True)
    parser.add_argument('--fixture',type=Path,default=Path('fw/dsp/_build/fixture.json'))
    parser.add_argument('--reference-output',type=Path,default=Path('analysis/nam/_build/mcu-input-reference.f32'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();fixture=json.loads(args.fixture.read_text())
    metadata,output=parse_capture(args.capture.read_text(),fixture)
    stack=re.findall(r'^NAM_STACK used_bytes=(\d+) reserved_bytes=(\d+)',args.capture.read_text(),re.M)
    if len(stack)!=1:raise ValueError('Missing stack watermark')
    stack_used,stack_reserved=map(int,stack[0])
    if stack_used<=0 or stack_reserved-stack_used<512:raise ValueError('Insufficient observed stack margin')
    raw=args.reference_output.read_bytes();reference=struct.unpack('<256f',raw)
    errors=[abs(a-b) for a,b in zip(reference,output)]
    report={'fixture':fixture,'mcu':metadata,'samples_checked':len(output),'max_abs_error':max(errors),
            'stack_used_bytes_observed':stack_used,'stack_reserved_bytes':stack_reserved,
            'rms_error':math.sqrt(sum(x*x for x in errors)/len(errors)),
            'tolerance_max_abs':1e-5,'numerical_passed':max(errors)<=1e-5,
            'maximum_block_deadline_fraction':metadata['max_cycles']/metadata['deadline_cycles'],
            'average_block_deadline_fraction':metadata['avg_cycles']/metadata['deadline_cycles'],
            'scope':'isolated inference with audio ISR running, output muted; no live NAM/audio-latency claim'}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
    if not report['numerical_passed']:raise SystemExit(1)


if __name__=='__main__':main()
