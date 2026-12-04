#!/usr/bin/env python3
"""ToneX NAM installer: one guided program for installing, updating and undoing NAM on a ToneX One.

For users it ships as ToneX-NAM-Installer.exe (Python, spsdk and our firmware inside; built by
tools/make_installer.py). Double-click it and answer the questions. It does every step the README's
manual procedure does, with the same tools and the same safety checks:

  1. finds IK's TONEX app on this PC and takes the two files it needs from it (the flashloader and
     IK's firmware file, whose first 512 bytes are the flash settings): nothing of IK's is shipped;
  2. backs up the whole pedal flash, read-only, the first time, and keeps the original boot sector;
  3. checks that this pedal is one the installer knows (else it stops before writing anything);
  4. makes the NAM boot sector from that original sector and our boot selector, on this PC;
  5. optionally runs NAM from memory first (nothing written);
  6. a dry run (every check, no writes), then the install: flash_install.py, unchanged.

Everything goes into the kit folder (%USERPROFILE%\\tonex, or TONEX_KIT): backups, logs, and the
files the ToneX NAM app's "Save amps" uses. Developers run it from the repo:
    python deskkit/tonex_nam_installer.py --firmware DIR      (DIR from tools/make_installer.py)
"""
import argparse
import contextlib
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
FROZEN = getattr(sys, 'frozen', False)
FLASHLOADER, IK_IMAGE = 'imxrt106x-flashloader.bin', 'ik202-fw-application_encrypted.bin'
ORIGINAL = 'boot-sector-original.bin'
NAM_DEFAULT, TONEX_DEFAULT = 'boot-sector-nam-nam-default.bin', 'boot-sector-nam-tonex-default.bin'
APP_EXE = 'tonex-nam-app.exe'
# apps that talk to the pedal over USB; any of them open can make the backup or install fail
PEDAL_APPS = [(APP_EXE, 'the ToneX NAM app'), ('TONEX.exe', "IK's TONEX app"),
              ('TONEX Editor.exe', "IK's TONEX Editor")]
CHECK_ONLY = False          # --dry-run: every step up to and including flash_install's dry run; no writes


class Stop(Exception):
    """A clean stop with a message for the user (nothing half-done)."""


# ---------- where things are

def kit_dir():
    return Path(os.environ.get('TONEX_KIT') or Path.home() / 'tonex')


def firmware_dir(arg=None):
    if arg:
        return Path(arg)
    if FROZEN:
        return Path(sys._MEIPASS) / 'firmware'              # noqa: SLF001 (PyInstaller bundle)
    return HERE / 'firmware'


def ik_candidates():
    """Folders where IK's TONEX app keeps its firmware files (Windows install; TONEX_IK_DIR overrides)."""
    c = []
    if os.environ.get('TONEX_IK_DIR'):
        c.append(Path(os.environ['TONEX_IK_DIR']))
    for var in ('ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432'):
        if os.environ.get(var):
            c.append(Path(os.environ[var]) / 'IK Multimedia' / 'TONEX' / 'Firmware')
    c.append(Path('/Applications/TONEX.app/Contents/Resources/Firmware'))
    return c


def find_ik(folders=None):
    """-> folder holding both IK files, or None."""
    for d in folders if folders is not None else ik_candidates():
        if (d / FLASHLOADER).is_file() and (d / IK_IMAGE).is_file():
            return d
    return None


def fcfb_from_ik_image(data):
    """IK's firmware file starts with the plain-text FlexSPI config block the pedal's flash uses."""
    if len(data) < 512 or data[:4] != b'FCFB':
        raise Stop("IK's firmware file doesn't start with the flash settings block (FCFB): unexpected TONEX version.")
    return data[:512]


def load_firmware(d):
    """Our bundled files, checked against their manifest."""
    m = json.loads((d / 'manifest.json').read_text())
    for key in ('nam_image', 'nam_elf', 'selector'):
        f = d / m[key]['file']
        if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != m[key]['sha256']:
            raise Stop(f'the bundled file {m[key]["file"]} is missing or damaged: download the installer again.')
    return m


# ---------- the pedal's original boot sector

def classify_sector(sector, fcfb_ok):
    """What the backup says about this pedal: 'stock', 'nam' (our sector) or 'unknown'."""
    import flash_install
    import sel_image
    if not fcfb_ok:
        return 'unknown'
    if hashlib.sha256(sector).hexdigest()[:8] == flash_install.STOCK_SECTOR_SHA:
        return 'stock'
    if sel_image.parse_cfg(sector) is not None:
        return 'nam'
    return 'unknown'


def make_sectors(kit, stock, code):
    import sel_image
    for name, mode in ((NAM_DEFAULT, 1), (TONEX_DEFAULT, 0)):
        (kit / name).write_bytes(sel_image.nam_sector(stock, code, mode))


# ---------- console helpers

def say(text=''):
    print(text, flush=True)


def ask(question, default=False):
    hint = 'Y/n' if default else 'y/N'
    while True:
        try:
            r = input(f'{question} [{hint}] ').strip().lower()
        except EOFError:
            return default
        if not r:
            return default
        if r in ('y', 'yes'):
            return True
        if r in ('n', 'no'):
            return False


def pause(text='Press Enter to continue.'):
    """Wait for Enter. Returns False when there is no keyboard to wait for (input ended)."""
    try:
        input(text)
        return True
    except EOFError:
        return False


def open_apps():
    """Apps that can hold the pedal's USB connection and are open now: [(exe, how to call it)]."""
    if os.name != 'nt':
        return []
    r = subprocess.run(['tasklist', '/FO', 'CSV', '/NH'], capture_output=True, text=True)
    running = {line.split('","')[0].strip('"').lower() for line in r.stdout.splitlines() if line.startswith('"')}
    return [(exe, name) for exe, name in PEDAL_APPS if exe.lower() in running]


def wait_app_closed():
    while True:
        apps = open_apps()
        if not apps:
            return
        names = ' and '.join(name for _, name in apps)
        say(f'{names} {"is" if len(apps) == 1 else "are"} open. Close {"it" if len(apps) == 1 else "them"} '
            f'(they use the pedal\'s USB connection), then press Enter.')
        if not pause(''):
            raise Stop(f'{names} {"is" if len(apps) == 1 else "are"} still open. Nothing was written.')


def pedal_state():
    import desk_load
    if desk_load.port_for(0xcafe):
        return 'nam'
    if desk_load.port_for(0x1963):
        return 'tonex'
    if desk_load.sdp_present():
        return 'loader'
    try:
        from spsdk.mboot.interfaces.usb import MbootUSBInterface
        if MbootUSBInterface.scan(device_id='0x15a2:0x0073'):
            return 'flashloader'
    except Exception:  # noqa: BLE001
        pass
    return None


def wait_pedal(quiet_s=20):
    """Wait for the pedal on USB; only ask the user after `quiet_s` (it restarts after each step)."""
    t0 = time.time()
    while True:
        st = pedal_state()
        if st == 'flashloader':                      # left over from an interrupted run: plain reset
            subprocess.run([sys.executable, '-m', 'spsdk.apps.blhost', '-u', '0x15a2,0x0073', '--', 'reset'],
                           capture_output=True, timeout=20)
            time.sleep(4)
            continue
        if st:
            return st
        if time.time() - t0 < quiet_s:
            time.sleep(1)
            continue
        say('No ToneX One found. Plug it into this PC with its USB cable (not the hold-the-footswitch way).')
        if not pause('Press Enter when it is plugged in.'):
            raise Stop('No ToneX One found. Nothing was written.')
        t0 = time.time()


@contextlib.contextmanager
def logged(path):
    """Tool output (JSON steps, spsdk chatter) goes to a log file, not the user's screen."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f, contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
        yield


def run_tool(fn, argv, log):
    """flash_install / flash_readonly main(argv); SystemExit with a message becomes Stop."""
    try:
        with logged(log):
            fn(argv)
    except SystemExit as e:
        if e.code not in (None, 0):
            raise Stop(str(e.code) if not isinstance(e.code, int) else f'stopped (code {e.code}); details in {log}')


def stamp():
    return datetime.datetime.now().strftime('%Y%m%d-%H%M%S')


# ---------- the steps

def prepare(kit, fw_dir, need_backup_ok=True):
    """IK files, firmware, original sector, our sectors. Returns the manifest."""
    kit.mkdir(parents=True, exist_ok=True)
    m = load_firmware(fw_dir)
    say('1. Looking for the TONEX app ...')
    ik = find_ik()
    while ik is None:
        say("   Not found. Install IK's TONEX app, or type the path of its Firmware folder")
        say(r'   (usually C:\Program Files\IK Multimedia\TONEX\Firmware) and press Enter:')
        try:
            entered = input('   > ').strip().strip('"')
        except EOFError:
            raise Stop("IK's TONEX app is needed for two of its files.") from None
        ik = find_ik([Path(entered)]) if entered else None
    shutil.copyfile(ik / FLASHLOADER, kit / FLASHLOADER)
    fcfb = fcfb_from_ik_image((ik / IK_IMAGE).read_bytes())
    (kit / 'fcfb.bin').write_bytes(fcfb)
    say(f'   found: {ik}')

    original = kit / ORIGINAL
    if not original.exists():
        say('2. Backing up your pedal (read-only; takes a few minutes, keep it plugged in) ...')
        wait_app_closed()
        wait_pedal()
        import flash_readonly
        out = kit / 'backups' / f'pedal-flash-{stamp()}.bin'
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            with logged(kit / 'logs' / f'backup-{stamp()}.log'):
                flash_readonly.dump(kit / FLASHLOADER, kit / 'fcfb.bin', out, registers=False)
        except SystemExit as e:
            raise Stop(f'backup failed: {e.code}') from None
        data = out.read_bytes()
        sector = data[0x1000:0x2000]
        kind = classify_sector(sector, data[:512] == fcfb)
        say(f'   saved: {out}')
        if kind == 'stock':
            original.write_bytes(sector)
        elif kind == 'nam':
            raise Stop('NAM is already installed on this pedal, but its original boot sector isn\'t in '
                       f'{kit}. Copy {ORIGINAL} from the folder you installed with into {kit}, then run '
                       'this again.')
        else:
            raise Stop('This pedal\'s ToneX firmware isn\'t one this installer knows, so it stops here. '
                       'Nothing was written. (Your backup is kept.)')
    else:
        say(f'2. Backup: already made (original boot sector kept in {kit}).')
    import flash_install
    stock = original.read_bytes()
    if hashlib.sha256(stock).hexdigest()[:8] != flash_install.STOCK_SECTOR_SHA:
        raise Stop(f'{original} is not the original boot sector this installer expects.')
    make_sectors(kit, stock, (fw_dir / m['selector']['file']).read_bytes())
    for key in ('nam_image', 'nam_elf'):
        shutil.copyfile(fw_dir / m[key]['file'], kit / m[key]['file'])
    if FROZEN:                                  # the app's "Save amps" runs this exe (no Python needed)
        target = kit / 'ToneX-NAM-Installer.exe'
        if Path(sys.executable).resolve() != target.resolve():
            shutil.copyfile(sys.executable, target)
    say('3. Your pedal is compatible.')
    return m


def end_try():
    """Stop NAM running from RAM with a plain reset (`!q`), before the install's checks take over.
    Not desk_load.leave_cfw: its "ToneX next" request (`!sBTT`) is meant for a pedal with our boot
    selector installed. On a stock pedal nothing clears that one-shot flag, so it would outlive the
    install and make the first boot after it ToneX. A plain reset boots whatever is in flash: ToneX
    on a stock pedal, NAM where the selector is installed; either is a normal start for the install."""
    import desk_load
    import serial
    port = desk_load.port_for(0xcafe)
    if not port:
        return
    with serial.Serial(port, 115200, timeout=0.2) as s:
        s.dtr = True
        s.write(b'!O0!q')                       # output off, then reset
    t0 = time.time()
    while time.time() - t0 < 5 and desk_load.port_for(0xcafe):
        time.sleep(0.25)
    time.sleep(1)
    wait_pedal()


def install_args(kit, m, extra):
    return ['--flashloader', str(kit / FLASHLOADER), '--fcfb', str(kit / 'fcfb.bin'),
            '--stock-sector', str(kit / ORIGINAL),
            '--known-sector', str(kit / NAM_DEFAULT), '--known-sector', str(kit / TONEX_DEFAULT)] + extra


def flash_steps(kit, label, extra, expect):
    """Dry run, then the real thing; `expect`: 'nam' or 'tonex' after the reset."""
    import desk_load
    import flash_install
    wait_app_closed()
    wait_pedal()
    t = stamp()
    log = kit / 'logs' / f'{label}-{t}.log'
    say('   checking everything first (dry run, nothing written) ...')
    run_tool(flash_install.main, extra + ['--dry-run', '--out-dir', str(kit / 'installs' / f'{t}-{label}-check')], log)
    if CHECK_ONLY:
        say(f'   dry run passed; stopping here (--dry-run). Log: {log}')
        raise Stop('dry run only: nothing was written.')
    time.sleep(2)
    wait_pedal()
    say('   writing and checking (2-3 minutes). Do not unplug the pedal ...')
    run_tool(flash_install.main, extra + ['--out-dir', str(kit / 'installs' / f'{t}-{label}')], log)
    vid = 0xcafe if expect == 'nam' else 0x1963
    t0 = time.time()
    while time.time() - t0 < 40 and not desk_load.port_for(vid):
        time.sleep(0.5)
    if not desk_load.port_for(vid):
        if expect == 'nam' and desk_load.port_for(0x1963):
            raise Stop('the install passed, but your pedal started ToneX this one time. Unplug it and plug '
                       f'it back in: it starts in NAM from now on. Details: {log}')
        raise Stop(f'the install passed, but the pedal did not come back as {expect.upper()} yet. Unplug it '
                   f'and plug it back in. Details: {log}')
    return log


def do_install(kit, fw_dir):
    m = prepare(kit, fw_dir)
    say()
    say(f'NAM firmware {m["version"]} is ready to install.')
    if ask('4. Try it first? NAM runs from the pedal\'s memory; nothing is written and unplugging '
           'brings ToneX back.', default=False):
        import desk_load
        wait_app_closed()
        wait_pedal()
        with logged(kit / 'logs' / f'try-{stamp()}.log'):
            desk_load.load(str(kit / m['nam_elf']['file']))
        say('   NAM is running. Open the ToneX NAM app (install it first if you haven\'t), load a capture')
        say('   into amp A on the Library page and play (turn off Mute at the top if it is on).')
        say('   Close the app when you are done.')
        pause('   Press Enter here when you are done trying.')
        wait_app_closed()
        end_try()
    say()
    if not ask('5. Install NAM on the pedal now? This writes to its flash (IK\'s own areas are never '
               'touched).', default=False):
        raise Stop('Not installed. Nothing was written.')
    flash_steps(kit, 'install', install_args(kit, m, ['--image-a', str(kit / m['nam_image']['file']),
                                                      '--boot-sector', str(kit / NAM_DEFAULT)]), 'nam')
    say()
    say('Done! Your pedal now starts in NAM every time it powers up.')
    say('Next: open the ToneX NAM app (install it if you haven\'t yet) to add your amps and cab IRs,')
    say('then Save to pedal.')
    say('Hold the footswitch 5 s any time for ToneX (until the next power-up).')


def do_tonex_default(kit, fw_dir):
    m = prepare(kit, fw_dir)
    if not ask('Make ToneX start by default? NAM stays installed (this installer can switch it back).'):
        raise Stop('Nothing changed.')
    flash_steps(kit, 'tonex-default', install_args(kit, m, ['--boot-sector', str(kit / TONEX_DEFAULT),
                                                            '--expect-tonex']), 'tonex')
    say('Done: the pedal starts ToneX by default. Run this again and choose 1 to make NAM the default.')


def do_restore(kit, fw_dir):
    m = prepare(kit, fw_dir)
    if not ask('Restore the original ToneX boot header? The pedal behaves like stock again.'):
        raise Stop('Nothing changed.')
    flash_steps(kit, 'restore', install_args(kit, m, ['--restore-stock', '--expect-tonex']), 'tonex')
    say('Done: your pedal has its original ToneX boot header back.')


def do_backup(kit, fw_dir):
    load_firmware(fw_dir)
    ik = find_ik()
    if ik is None:
        raise Stop("IK's TONEX app was not found (its flashloader is needed to read the flash).")
    shutil.copyfile(ik / FLASHLOADER, kit / FLASHLOADER)
    (kit / 'fcfb.bin').write_bytes(fcfb_from_ik_image((ik / IK_IMAGE).read_bytes()))
    wait_app_closed()
    wait_pedal()
    import flash_readonly
    out = kit / 'backups' / f'pedal-flash-{stamp()}.bin'
    out.parent.mkdir(parents=True, exist_ok=True)
    say('Reading the whole flash (a few minutes) ...')
    with logged(kit / 'logs' / f'backup-{stamp()}.log'):
        flash_readonly.dump(kit / FLASHLOADER, kit / 'fcfb.bin', out, registers=False)
    say(f'Saved: {out}')


MENU = [('1', 'Install or update NAM on my pedal', do_install),
        ('2', 'Make ToneX the default (NAM stays installed)', do_tonex_default),
        ('3', 'Restore the original ToneX boot header (uninstall)', do_restore),
        ('4', 'Back up my pedal only', do_backup)]


def interactive(kit, fw_dir):
    say('ToneX NAM installer')
    say('===================')
    say(f'Files and backups go to {kit}')
    say()
    for key, text, _ in MENU:
        say(f'  {key}) {text}')
    say('  q) Quit')
    while True:
        try:
            choice = input('Choose: ').strip().lower()
        except EOFError:
            return 0
        if choice in ('q', ''):
            return 0
        for key, _, fn in MENU:
            if choice == key:
                say()
                try:
                    fn(kit, fw_dir)
                    return 0
                except Stop as e:
                    say()
                    say(f'Stopped: {e}')
                    return 1
                except KeyboardInterrupt:
                    say('\nStopped. If a write was running, keep the pedal plugged in and run this again.')
                    return 1
                except Exception as e:  # noqa: BLE001
                    say()
                    say(f'Something went wrong: {e}')
                    say(f'Logs are in {kit / "logs"}. If the pedal does not start: hold the footswitch '
                        'while plugging it in, then run this installer again.')
                    return 1


def dispatch(argv):
    """The exe stands in for `python`: `-m spsdk.apps.sdphost ...` (our tools spawn sys.executable -m),
    and `flash-install ...` for the ToneX NAM app's Save amps."""
    if len(argv) >= 2 and argv[0] == '-m':
        import runpy
        sys.argv = [argv[1]] + argv[2:]
        runpy.run_module(argv[1], run_name='__main__', alter_sys=True)
        return 0
    if argv and argv[0] == 'flash-install':
        import flash_install
        flash_install.main(argv[1:])
        return 0
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if FROZEN:      # spsdk's tools stop on a non-UTF-8 pipe (the exe ignores PYTHONIOENCODING)
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except (AttributeError, ValueError):
                pass
    r = dispatch(argv)
    if r is not None:
        return r
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--firmware', help='folder with manifest.json and our firmware (developers)')
    ap.add_argument('--kit', help='kit folder (default %%USERPROFILE%%\\tonex or TONEX_KIT)')
    ap.add_argument('--dry-run', action='store_true', help='stop after the dry run: nothing is ever written')
    a = ap.parse_args(argv)
    global CHECK_ONLY
    CHECK_ONLY = a.dry_run
    if a.kit:
        os.environ['TONEX_KIT'] = a.kit
    if os.name == 'nt':
        try:                                    # the window says what it is (not the exe's path)
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW('ToneX NAM installer')
        except (AttributeError, OSError):
            pass
    code = interactive(kit_dir(), firmware_dir(a.firmware))
    if FROZEN:
        pause('Press Enter to close this window.')
    return code


if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
    sys.exit(main())
