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


def check_relocatable(elf):
    """The A2 kernel in .a2hot is copied to ITCM at runtime: every branch and PC-relative
    literal inside [__a2hot_start, __a2hot_end) must stay inside it."""
    import re
    nm=subprocess.check_output(['arm-none-eabi-nm',str(elf)],text=True)
    start=int(re.search(r'([0-9a-f]+) . __a2hot_start',nm).group(1),16)
    end=int(re.search(r'([0-9a-f]+) . __a2hot_end',nm).group(1),16)
    if end-start<256:raise SystemExit(f'.a2hot is only {end-start} bytes: kernel not inlined into the relocatable entry')
    asm=subprocess.check_output(['arm-none-eabi-objdump','-d','--no-show-raw-insn',
                                 f'--start-address={start:#x}',f'--stop-address={end:#x}',str(elf)],text=True)
    bad=[]
    for line in asm.splitlines():
        m=re.match(r'\s*([0-9a-f]+):\s+(\S+)\s+(.*)',line)
        if not m:continue
        op,operands=m.group(2),m.group(3)
        if op in('blx','bx') or (op.startswith(('b','cb')) and not op.startswith(('bic','bfi','bfc'))):
            target=re.match(r'([0-9a-f]+)\s',operands+' ')
            if target and not start<=int(target.group(1),16)<end:bad.append(line.strip())
            if op in('blx',) and not target:bad.append(line.strip())
        literal=re.search(r'\[pc.*@ \(?([0-9a-f]+)',operands)
        if literal and not start<=int(literal.group(1),16)<end:bad.append(line.strip())
    if bad:raise SystemExit('A2 kernel is not relocatable to ITCM:\n  '+'\n  '.join(bad[:10]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--nam-bench',action='store_true')
    parser.add_argument('--dsp',action='store_true',help='include the opt-in mono DSP block transport')
    parser.add_argument('--dsp-nam',action='store_true',help='--dsp plus the LSTM fixture processor (measured only, never to the DAC)')
    parser.add_argument('--dsp-a2',type=Path,nargs='?',const=Path('runtime'),metavar='MODEL_H',help='A2-Lite with empty USB-loadable slots; optionally use a compiled nam_a2_model.h')
    parser.add_argument('--dsp-a2-full-synth',action='store_true',help='--dsp plus synthetic-weight A2-Full (8 ch) cost benchmark')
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
    sources=[ROOT/'fw/passthrough'/name for name in ('main.c','board_audio.h','eeprom_readonly.h','msc_disk.c')]
    if args.nam_bench:
        sources += [ROOT/'fw/dsp'/name for name in ('nam_lstm.h','nam_bench.h')]
        sources += [ROOT/'fw/dsp/_build/nam_fixture.h']
    if args.dsp_nam or args.dsp_a2 or args.dsp_a2_full_synth:args.dsp=True
    if sum(map(bool,(args.dsp_nam,args.dsp_a2,args.dsp_a2_full_synth,args.nam_bench)))>1:
        parser.error('--nam-bench, --dsp-nam, --dsp-a2 and --dsp-a2-full-synth are separate images')
    if args.dsp_nam and args.nam_bench:parser.error('--dsp-nam and --nam-bench are separate images')
    if args.dsp:
        sources += [ROOT/'fw/dsp/dsp_block.h',ROOT/'fw/passthrough/dsp_transport.h']+[ROOT/'fw/passthrough'/n for n in ('pedal_fx.h','pedal_bank.h','pedal_controls_io.h','pedal_settings_fw.h','kernel_lab.h','pedal_leds.h')]
    if args.dsp_nam:
        sources += [ROOT/'fw/dsp/nam_lstm.h',ROOT/'fw/dsp/nam_synth.h',ROOT/'fw/dsp/_build/nam_fixture.h']
    runtime_a2 = args.dsp_a2 == Path('runtime')
    if runtime_a2:
        sources += [ROOT/'fw/dsp/nam_a2.h',ROOT/'fw/dsp/a2_upload.h',ROOT/'fw/dsp/a2_bank.h',ROOT/'fw/dsp/pedal_controls.h',ROOT/'fw/dsp/pedal_settings.h',ROOT/'fw/dsp/pedal_params.h',ROOT/'fw/dsp/dynamics.h',ROOT/'fw/dsp/geq.h',ROOT/'fw/dsp/geq_check.h',ROOT/'fw/dsp/ir_conv.h',ROOT/'fw/dsp/ir_store.h',ROOT/'fw/dsp/ir_check.h',ROOT/'fw/dsp/reverb.h',ROOT/'fw/dsp/reverb_check.h',ROOT/'fw/dsp/fx_math.h',ROOT/'fw/dsp/spectrum.h',ROOT/'fw/passthrough/a2_runtime.h']
    elif args.dsp_a2:
        if args.dsp_a2.name!='nam_a2_model.h':parser.error('--dsp-a2 expects a nam_a2_model.h')
        sources += [ROOT/'fw/dsp/nam_a2.h',args.dsp_a2.resolve()]
    if args.dsp_a2_full_synth:
        sources += [ROOT/'fw/dsp/nam_a2.h',ROOT/'fw/dsp/nam_a2_synth.h']
    for source in sources:
        if not source.is_file():raise SystemExit('Missing source/fixture: '+str(source))
        shutil.copyfile(source,example/'src'/source.name)
    # Copying main every time also forces recompilation after header/flag changes.
    # This TinyUSB make setup did not rebuild main on a header-only change.
    # Strip the checkout location from __FILE__ (NXP driver asserts): same sources -> same image
    # from any folder or machine (CI included).
    flags=f'-ffile-prefix-map={ROOT}/= -DPROBE_SKIP_MPU'+(' -DTONEX_NAM_BENCH' if args.nam_bench else '')+(' -DTONEX_DSP' if args.dsp else '')+(' -DTONEX_DSP_NAM' if args.dsp_nam else '')\
         +(' -DTONEX_DSP_A2' if args.dsp_a2 or args.dsp_a2_full_synth else '')\
         +(' -DTONEX_A2_RUNTIME -I'+str(ROOT/'fw/tinyusb/hw/mcu/nxp/mcux-devices-rt/RT1060/MIMXRT1062/drivers/romapi') if runtime_a2 else '')\
         +(' -DTONEX_A2_SYNTH -DNAM_A2_C=8' if args.dsp_a2_full_synth else '')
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
    if args.dsp_a2 or args.dsp_a2_full_synth:
        check_relocatable(example/'_build/mimxrt1060_evk/passthrough.elf')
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
