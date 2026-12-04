#!/usr/bin/env python3
"""Build the ToneX NAM installer: our firmware + boot selector code, then (on Windows) one .exe.

  python3 tools/make_installer.py stage [--elf X.elf]     (Linux or Windows, needs arm-none-eabi-gcc)
      builds the NAM firmware (unless --elf), its flash image and the boot selector code, and writes
      dist/installer/firmware/ with manifest.json (file names, SHA-256, version). No IK bytes: the
      installer makes the boot sectors on the user's PC from their own backup.
  python tools/make_installer.py exe [--firmware DIR]     (Windows, `pip install pyinstaller spsdk pyserial`)
      packs deskkit/tonex_nam_installer.py + the desk kit modules + spsdk + the staged firmware into
      dist/installer/ToneX-NAM-Installer.exe.
"""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'dist' / 'installer'
DESKKIT = ROOT / 'deskkit'
# modules the installer imports (directly or through flash_install / flash_readonly / desk_load)
MODULES = ['tonex_nam_installer', 'flash_install', 'flash_readonly', 'flash_g3_boot_sector', 'desk_load',
           'sel_image', 'capture_bank', 'capture_protocol', 'a2_model', 'pedal_settings', 'ir_files']


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def run(cmd, **kw):
    print('+', ' '.join(map(str, cmd)), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, cwd=ROOT, **kw)


def stage(a):
    fw = OUT / 'firmware'
    if fw.exists():
        shutil.rmtree(fw)
    fw.mkdir(parents=True)
    tmp = OUT / 'build'
    tmp.mkdir(parents=True, exist_ok=True)
    elf = Path(a.elf) if a.elf else tmp / 'nam.elf'
    if not a.elf:
        run([sys.executable, 'tools/build_audio.py', '--dsp-a2', '--output', elf])
    tag = sha(elf)[:8]
    version = a.version or f'{datetime.date.today():%Y.%m.%d}-{tag}'
    names = {'nam_elf': f'nam-{tag}.elf', 'nam_image': f'nam-{tag}.bin', 'selector': 'selector-flash.bin'}
    shutil.copyfile(elf, fw / names['nam_elf'])
    run([sys.executable, 'tools/make_nam_image.py', fw / names['nam_elf'], fw / names['nam_image']])
    run([sys.executable, 'tools/build_selector.py'] + (['--stock', a.stock] if a.stock else []))
    shutil.copyfile(ROOT / 'fw/boot_selector/_build/selector-flash.bin', fw / names['selector'])
    manifest = {'version': version, 'built': datetime.datetime.now().isoformat(timespec='seconds')}
    manifest.update({k: {'file': n, 'sha256': sha(fw / n)} for k, n in names.items()})
    (fw / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps(manifest, indent=2))


def exe(a):
    fw = Path(a.firmware) if a.firmware else OUT / 'firmware'
    if not (fw / 'manifest.json').exists():
        raise SystemExit(f'no staged firmware in {fw}: run `make_installer.py stage` first')
    sep = ';' if sys.platform == 'win32' else ':'
    cmd = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--console',
           '--name', 'ToneX-NAM-Installer', '--distpath', OUT, '--workpath', OUT / 'pyi-build',
           '--specpath', OUT, '--paths', DESKKIT, '--add-data', f'{fw}{sep}firmware',
           '--collect-all', 'spsdk',
           '--collect-all', 'libusbsio',    # sdphost/blhost's USB library: its DLLs live in libusbsio/bin/
           '--hidden-import', 'serial.tools.list_ports']
    for m in MODULES:
        cmd += ['--hidden-import', m]
    run(cmd + [DESKKIT / 'tonex_nam_installer.py'])
    print('built', OUT / ('ToneX-NAM-Installer' + ('.exe' if sys.platform == 'win32' else '')))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('stage')
    s.add_argument('--elf', help='use this NAM firmware ELF instead of building one')
    s.add_argument('--version', help='version label (default: date + ELF hash)')
    s.add_argument('--stock', help='(developers) also build the full boot sectors from this backup')
    e = sub.add_parser('exe')
    e.add_argument('--firmware', help='staged firmware folder (default dist/installer/firmware)')
    a = ap.parse_args()
    stage(a) if a.cmd == 'stage' else exe(a)


if __name__ == '__main__':
    main()
