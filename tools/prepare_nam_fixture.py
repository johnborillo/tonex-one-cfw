#!/usr/bin/env python3
"""Export the pinned upstream mono LSTM example for off-line/MCU comparisons.
This is a compatibility fixture, not a general model loader or a live NAM demo.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess

REFERENCE='d3189ed482ded880c128bf312941266c4fa5ceec'


def validate_model(model):
    config=model['config'];hidden=config['hidden_size']
    if model['architecture']!='LSTM' or config['input_size']!=1 or config['num_layers']!=1:
        raise ValueError('Only single-layer mono LSTM is implemented')
    if config.get('in_channels',1)!=1 or config.get('out_channels',1)!=1:
        raise ValueError('Only one input and output supported')
    if not isinstance(hidden,int) or not 1<=hidden<=32:
        raise ValueError('Hidden size must be 1..32')
    if len(model['weights'])!=4*hidden*(hidden+1)+7*hidden+1 or not all(math.isfinite(v) for v in model['weights']):
        raise ValueError('Invalid weights')
    if not isinstance(model.get('sample_rate'),(int,float)) or not 8000<=model['sample_rate']<=192000:
        raise ValueError('Known model sample rate required')
    return hidden


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,default=Path('fw/dsp/_build'))
    args=parser.parse_args()
    revision=subprocess.check_output(['git','-C',str(args.reference),'rev-parse','HEAD'],text=True).strip()
    if revision!=REFERENCE:raise ValueError('Reference revision differs from the pinned validation source')
    path=args.reference/'example_models'/'lstm.nam';raw=path.read_bytes();model=json.loads(raw)
    hidden=validate_model(model)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    weights=[struct.unpack('<f',struct.pack('<f',v))[0] for v in model['weights']]
    text=('/* Generated from NeuralAmpModelerCore example_models/lstm.nam, MIT.\n'
          ' * See NAM-LICENSE.txt and fixture.json; never edit generated weights. */\n'
          '#ifndef TONEX_NAM_FIXTURE_H\n#define TONEX_NAM_FIXTURE_H\n#include "nam_lstm.h"\n'
          f'#define NAM_FIXTURE_SHA256 "{hashlib.sha256(raw).hexdigest()}"\n'
          f'#define NAM_FIXTURE_REVISION "{revision}"\n'
          'static const float nam_fixture_weights[] = {\n')
    text+='\n'.join('  '+', '.join(float(v).hex()+'f' for v in weights[i:i+4])+',' for i in range(0,len(weights),4))
    text+=f'\n}};\nstatic const nam_lstm_model nam_fixture_model = {{{hidden}, {len(weights)}, nam_fixture_weights, {int(model["sample_rate"])}}};\n#endif\n'
    (args.output_dir/'nam_fixture.h').write_text(text)
    shutil.copyfile(args.reference/'LICENSE',args.output_dir/'NAM-LICENSE.txt')
    manifest={'reference_revision':revision,'source':'example_models/lstm.nam',
              'model_sha256':hashlib.sha256(raw).hexdigest(),'architecture':'LSTM',
              'hidden':hidden,'layers':1,'weights':len(weights),'sample_rate':model['sample_rate'],
              'scope':'compatibility/performance fixture; live audio not connected'}
    (args.output_dir/'fixture.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__':main()
