#!/usr/bin/env python3
"""Build a RAM-only audio image with reproducible source/configuration metadata.
Example: python3 tools/build_audio.py --output /tmp/passthrough-controls.elf
NAM benchmark additionally requires tools/prepare_nam_fixture.py and --nam-bench.
--dsp builds the experimental mono block transport (default mode stays dry).
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--nam-bench',action='store_true')
    parser.add_argument('--dsp',action='store_true',help='include the opt-in mono DSP block transport')
    parser.add_argument('--dsp-nam',action='store_true',help='--dsp plus the LSTM fixture processor (measured only, never to the DAC)')
    args=parser.parse_args()
    if args.output.suffix!='.elf':parser.error('output must have an .elf extension')
    example=ROOT/'fw/tinyusb/examples/device/passthrough'
    family=ROOT/'fw/tinyusb/hw/bsp/imxrt/family.c'
    if not family.exists() or 'PROBE_SKIP_MPU' not in family.read_text():
        raise SystemExit('Fetch TinyUSB/NXP dependencies and apply fw/patches/tinyusb-local.patch first')
    template=ROOT/'fw/tinyusb/examples/device/cdc_msc'
    support=('Makefile','CMakeLists.txt','src/msc_disk.c','src/tusb_config.h','src/usb_descriptors.c')
    if not example.exists():
        for name in support:
            destination=example/name;destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(template/name,destination)
    sources=[ROOT/'fw/passthrough'/name for name in ('main.c','board_audio.h','eeprom_readonly.h')]
    if args.nam_bench:
        sources += [ROOT/'fw/dsp'/name for name in ('nam_lstm.h','nam_bench.h')]
        sources += [ROOT/'fw/dsp/_build/nam_fixture.h']
    if args.dsp_nam:args.dsp=True
    if args.dsp_nam and args.nam_bench:parser.error('--dsp-nam and --nam-bench are separate images')
    if args.dsp:
        sources += [ROOT/'fw/dsp/dsp_block.h',ROOT/'fw/passthrough/dsp_transport.h']
    if args.dsp_nam:
        sources += [ROOT/'fw/dsp/nam_lstm.h',ROOT/'fw/dsp/nam_synth.h',ROOT/'fw/dsp/_build/nam_fixture.h']
    for source in sources:
        if not source.is_file():raise SystemExit('Missing source/fixture: '+str(source))
        shutil.copyfile(source,example/'src'/source.name)
    # Copying main every time also forces recompilation after header/flag changes.
    # This TinyUSB make setup did not rebuild main on a header-only change.
    flags='-DPROBE_SKIP_MPU'+(' -DTONEX_NAM_BENCH' if args.nam_bench else '')+(' -DTONEX_DSP' if args.dsp else '')+(' -DTONEX_DSP_NAM' if args.dsp_nam else '')
    command=['make','-j4','BOARD=mimxrt1060_evk','LD_FILE=../tonex_dtcm.ld','CFLAGS_CLI='+flags]
    result=subprocess.run(command,cwd=example,capture_output=True,text=True)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.with_suffix('.build.log').write_text(result.stdout+result.stderr)
    if result.returncode:
        print(result.stdout+result.stderr);raise SystemExit(result.returncode)
    elf=(example/'_build/mimxrt1060_evk/passthrough.elf').read_bytes()
    sys.path.insert(0,str(ROOT/'deskkit'))
    from desk_load import extract_elf
    entry,image,memory_size=extract_elf(elf)
    args.output.write_bytes(elf)
    sources.append(ROOT/'fw/tonex_dtcm.ld')
    sources.append(family)
    sources += [example/name for name in support]
    # dtcm_image_sha256 is what the pedal actually loads; debug line info can change
    # the ELF hash (e.g. after adding #ifdef lines) without changing the loaded bytes.
    manifest={'elf_sha256':hashlib.sha256(elf).hexdigest(),'dtcm_image_sha256':hashlib.sha256(image).hexdigest(),'entry':hex(entry),
              'dtcm_file_bytes':len(image),'dtcm_memory_bytes':memory_size,
              'compile_flags':flags,'ram_only':True,
              'tinyusb_revision':subprocess.check_output(['git','-C',str(ROOT/'fw/tinyusb'),'rev-parse','HEAD'],text=True).strip(),
              'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}}
    args.output.with_suffix('.manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__':main()
