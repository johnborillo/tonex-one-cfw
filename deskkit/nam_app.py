#!/usr/bin/env python3
"""ToneX One NAM desktop app: local helper + browser UI (http://127.0.0.1:8765).

DEPRECATED (2026-12-03): use the native ToneX NAM app (app/, see app/README.md). This one is kept
for developer tools: cpu_soak.py drives it with --lab, and Start NAM does RAM test loads.

Run from the desk kit folder (next to desk_load.py, capture_upload.py, ...):
    python nam_app.py                 # opens the UI in your browser
    python nam_app.py --no-browser    # helper only

What it does (RAM firmware; unplug/replug always returns to stock ToneX):
- Start NAM: loads the runtime A2 firmware muted, switches to 48 kHz, re-uploads the
  captures last assigned to slots A/B from the PC library, enables UI meters.
- Captures library on this PC: add (validated A2-Lite .nam), rename, delete; load any
  capture into pedal slot A or B. Optional per-capture settings stay optional.
- Play: mode A / B / A+B stereo, bypass, mute, input (model drive, 0.5 dB), output level,
  input/output meters, optional Calibrate (session only, never a startup default).
Only binds to 127.0.0.1. One worker thread owns the serial port.
"""
import argparse
import concurrent.futures
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import threading
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
DEFAULT_ELF = 'passthrough-nam.elf'
FULL_SCALE = 8388608.0
OUTPUT_MIN_DB, OUTPUT_MAX_DB = -40.0, 6.0
TRIM_MIN_DB, TRIM_MAX_DB = -24.0, 24.0  # model input trim (drive), 0.5 dB steps
CAL_TARGET_DBFS = -6.0                # calibrate: loudest playing should peak near this
CAL_QUIETEST_DBFS = -45.0             # quieter "loudest" playing is not a calibration signal
MAX_UPLOAD_BYTES = 4 * 1024 * 1024


# ----------------------------------------------------------------------------- pure helpers

def dbfs(peak):
    return -120.0 if peak <= 0 else max(-120.0, 20.0 * math.log10(peak / FULL_SCALE))


def output_tokens(db):
    """Output level -> sample gain (-18 or -12 dB) + paired DAC attenuation (0.5 dB steps)."""
    if not OUTPUT_MIN_DB <= db <= OUTPUT_MAX_DB:
        raise ValueError(f'output must be {OUTPUT_MIN_DB:g}..{OUTPUT_MAX_DB:+g} dB')
    db = round(db * 2) / 2
    sample, dac = (-18, db) if db <= 0 else (-12, db - 6)
    return [f'l{sample:+03d}', f'v{0x18 + int(round(-2 * dac)):02x}']


def trim_token(db):
    """Model input trim: !sDxx, xx = hex(half-dB + 48), -24..+24 dB in 0.5 dB steps."""
    half = round(float(db) * 2)
    if not TRIM_MIN_DB <= half / 2 <= TRIM_MAX_DB or abs(half / 2 - float(db)) > 1e-9:
        raise ValueError('input must be -24..+24 dB in 0.5 dB steps')
    return f'sD{half + 48:02x}'


def amp_tokens(slot, input_db=0.0, output_db=0.0):
    """Per-amp (slot) input drive and output level: !sE/F (A/B input), !sG/H (A/B output)."""
    if slot not in (0, 1):
        raise ValueError('slot must be A or B')
    tokens = []
    for letter, db in (('EF'[slot], input_db), ('GH'[slot], output_db)):
        half = round(float(db) * 2)
        if not TRIM_MIN_DB <= half / 2 <= TRIM_MAX_DB or abs(half / 2 - float(db)) > 1e-9:
            raise ValueError('per-amp input/output must be -24..+24 dB in 0.5 dB steps')
        tokens.append(f's{letter}{half + 48:02x}')
    return tokens


def gain_from_register(value):
    return ((value >> 4) & 15) * 3 - 6        # AK4619 MGN1L: 0010 = 0 dB, 3 dB steps


def recommend_gain(peak_dbfs, current_gain_db):
    """Largest datasheet step (3 dB, -6..+27) keeping the measured loudest peak <= target."""
    if peak_dbfs <= CAL_QUIETEST_DBFS:
        raise ValueError(f'loudest peak was only {peak_dbfs:.1f} dBFS - play your loudest chords '
                         'during the measurement (or check the cable)')
    headroom = CAL_TARGET_DBFS - peak_dbfs
    target = current_gain_db + math.floor(headroom / 3) * 3
    return max(-6, min(27, target))


def mode_tokens(mode):
    """A2 listen modes: the DAC only hears a model with ADC input, output on and 48 kHz."""
    if mode in ('a', 'b'):
        return ['sU%dS' % (0 if mode == 'a' else 1), 'sA2L', 'r0', 'm1']
    if mode == 'stereo':
        return ['sA2S', 'r0', 'm1']
    raise ValueError('mode must be a, b or stereo')


def parse_fields(line):
    return dict(re.findall(r'(\w+)=(\S+)', line))


def apply_line(state, line):
    """Update the shared UI state from one pedal status line. Returns True if meters changed."""
    if line.startswith('MTR '):
        f = parse_fields(line)
        m = state['meters']
        for key in ('in', 'l', 'r'):
            m[key] = dbfs(int(f.get(key, '0'), 16))
            m[key + '_hold'] = max(m.get(key + '_hold', -120.0), m[key])
        m['clip_in'] = m['in'] > -0.5
        m['clips'] = int(f.get('clips', '0'))
        if f.get('gr', '').lstrip('-').isdigit():
            m['gr'] = int(f['gr']) / 10                                # compressor gain reduction, dB (<= 0)
        if f.get('gate', '').lstrip('-').isdigit():
            m['gate'] = int(f['gate'])                                 # 1 open, 0 closed, -1 off
        if f.get('chg', '').isdigit() and int(f['chg']) <= 0xFFFFFFFF:
            m['chg'] = int(f['chg'])
        state['calibration']['peak'] = max(state['calibration'].get('peak', -120.0), m['in'])
        return True
    if line.startswith('DSP '):
        f = parse_fields(line)
        d = state['dsp']
        for key in ('rate', 'late', 'proc_max', 'deadline_cycles', 'guard', 'dac'):
            if key in f and f[key].lstrip('-').isdigit():
                d[key] = int(f[key])
        d['mode'] = f.get('mode', d.get('mode'))
        d['proc'] = f.get('proc', d.get('proc'))
        d['nam_model'] = f.get('nam_model', d.get('nam_model'))
        if d.get('deadline_cycles'):
            d['cpu'] = round(100.0 * d.get('proc_max', 0) / d['deadline_cycles'], 1)
    elif line.startswith('A2 '):
        f = parse_fields(line)
        state['dsp']['stereo'] = f.get('a2_stereo') == '1'
        state['dsp']['bal'] = f.get('bal')
        state['dsp']['trim'] = f.get('a2_trim')
        for key in ('amp_in', 'amp_out'):
            fine = f.get(key + '_t', '').split('/')                    # 0.1 dB (newer firmware)
            parts = f.get(key, '').split('/')
            if len(fine) == 2 and all(p.lstrip('-').isdigit() for p in fine):
                state['dsp'][key] = [int(p) / 10 for p in fine]
            elif len(parts) == 2 and all(p.lstrip('-').isdigit() for p in parts):
                state['dsp'][key] = [int(p) / 2 for p in parts]       # half-dB -> dB
    elif line.startswith('IRSLOT {'):
        try:
            slot = json.loads(line[7:])
            state['irs']['ab'.index(slot['slot'])] = slot
        except (ValueError, KeyError, TypeError):
            pass
    elif line.startswith('A2SLOT '):
        try:
            slot = json.loads(line[7:])
            state['slots'][int(slot['slot'])] = slot
        except (ValueError, KeyError, TypeError):
            pass
    elif line.startswith('[a '):
        state['audio']['out'] = 'ON' if 'out=ON' in line else 'muted'
        state['ui']['muted'] = state['audio']['out'] != 'ON'
        errs = re.search(r'err rx=(\d+) tx=(\d+)', line)
        if errs:
            state['audio']['fifo_errors'] = int(errs.group(1)) + int(errs.group(2))
    elif line.startswith('AUDIO '):
        f = parse_fields(line)
        a = state['audio']
        for key in ('ready', 'i2cerr', 'uptime_ms', 'timeout_ms'):
            if key in f and f[key].isdigit():
                a[key] = int(f[key])
        a['firmware'] = f.get('fw', a.get('firmware'))
    elif line.startswith('PRM'):
        import pedal_settings
        try:
            regs = pedal_settings.parse_prm(line)
        except ValueError:
            regs = {}
        state['params'] = {pedal_settings.PARAMS[k][0]: pedal_settings.from_value(k, v)
                           for k, v in regs.items() if k in pedal_settings.PARAMS}
        # the pedal is the truth: mode and bypass as it reports them (footswitch, knobs, editor)
        if 0x01 in regs:
            state['ui']['mode'] = {1: 'a', 2: 'b', 3: 'stereo'}.get(regs[0x01], state['ui']['mode'])
        if 0x02 in regs:
            state['ui']['bypass'] = regs[0x02] == 1
    elif line.startswith('CTL '):
        # the pedal's own knobs (normal layer = master controls); read-only in the app
        f = parse_fields(line)
        def num(key):
            m = re.match(r'-?\d+', f.get(key, ''))
            return int(m.group()) if m else None
        vol, drive, bass, treble = num('vol'), num('drive'), num('bass'), num('treble')
        if None not in (vol, drive, bass, treble):
            state['master'] = {'on': f.get('on') == '1', 'layer': num('layer') or 0, 'frozen': f.get('frozen') == '1',
                               'volume_db': None if vol <= -1200 else vol / 10,    # None = knob at mute
                               'drive_db': drive / 2, 'bass_db': bass / 2, 'treble_db': treble / 2}
    elif line.startswith('PS '):
        state['pedal_save'] = parse_fields(line)
    elif line.startswith('SEL '):
        state['dsp']['pedal_mode'] = parse_fields(line).get('pedal') == '1'
    elif line.startswith('CODEC '):
        parts = line.split()
        if len(parts) == 22:
            state['audio']['input_gain_db'] = gain_from_register(int(parts[5], 16))
    return False


def new_state():
    return {'device': 'searching', 'message': '', 'busy': None, 'meters': {}, 'dsp': {}, 'audio': {},
            'slots': {}, 'ui': {'mode': None, 'bypass': False, 'muted': True, 'output_db': 0.0,
                                'trim_db': 0.0},
            'calibration': {}, 'library': [], 'assigned': {}, 'error': None,
            'params': {}, 'pedal_save': {}, 'captures_changed': False, 'master': {}, 'irs': {}}


AMP_KEYS = ('input_db', 'output_db', 'bass_db', 'treble_db')     # optional per-capture amp settings

# ----------------------------------------------------------------------------- PC library

class Library:
    """Captures saved on this PC. index.json keeps names and the last A/B assignment."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / 'index.json'
        self.lock = threading.Lock()
        try:
            self.index = json.loads(self.index_path.read_text())
        except (OSError, ValueError):
            self.index = {'captures': [], 'assigned': {}}
        self.index.setdefault('captures', [])
        self.index.setdefault('assigned', {})
        self.index.setdefault('mode', None)
        self.index.setdefault('irs', [])
        self.index.setdefault('ir_assigned', {})

    def save(self):
        tmp = self.index_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.index, indent=2))
        os.replace(tmp, self.index_path)

    def list(self):
        return [dict(c) for c in self.index['captures']]

    def get(self, capture_id):
        for c in self.index['captures']:
            if c['id'] == capture_id:
                return c
        raise ValueError('capture not in library')

    def add(self, raw, filename):
        from capture_protocol import convert_model    # same validation as the uploader
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError('file too large for a NAM capture')
        stem = Path(filename or 'capture.nam').stem
        _, _, info = convert_model(raw, stem)
        sha = hashlib.sha256(raw).hexdigest()
        with self.lock:
            for c in self.index['captures']:
                if c['sha256'] == sha:
                    return c                          # already in the library
            capture_id = sha[:12]
            safe = re.sub(r'[^A-Za-z0-9._ -]', '_', stem)[:60] or 'capture'
            path = self.root / f'{capture_id}-{safe}.nam'
            path.write_bytes(raw)
            try:
                loudness = (json.loads(raw).get('metadata') or {}).get('loudness')
            except ValueError:
                loudness = None
            entry = {'id': capture_id, 'name': info['name'], 'file': path.name, 'sha256': sha,
                     'loudness': loudness, 'added': time.strftime('%Y-%m-%d %H:%M')}
            self.index['captures'].append(entry)
            self.save()
            return entry

    def rename(self, capture_id, name):
        name = (name or '').strip()
        if not name or len(name) > 32 or any(ord(ch) < 32 or ord(ch) > 126 for ch in name):
            raise ValueError('name must be 1..32 printable ASCII characters')
        with self.lock:
            self.get(capture_id)['name'] = name
            self.save()

    def remove(self, capture_id):
        with self.lock:
            entry = self.get(capture_id)
            self.index['captures'].remove(entry)
            for slot, assigned in list(self.index['assigned'].items()):
                if assigned == capture_id:
                    del self.index['assigned'][slot]
            self.save()
            try:
                (self.root / entry['file']).unlink()
            except OSError:
                pass

    def raw(self, capture_id):
        return (self.root / self.get(capture_id)['file']).read_bytes()

    def assign(self, slot, capture_id):
        with self.lock:
            if capture_id is None:
                self.index['assigned'].pop(str(slot), None)
            else:
                self.index['assigned'][str(slot)] = capture_id
            self.save()

    def assigned(self):
        return {int(k): v for k, v in self.index['assigned'].items()}

    def set_amp(self, capture_id, input_db=None, output_db=None, native=False, bass_db=None, treble_db=None):
        """Optional per-capture amp settings (absent = 0 dB native); native clears all of them."""
        with self.lock:
            entry = self.get(capture_id)
            if native:
                for k in AMP_KEYS:
                    entry.pop(k, None)
            for k, v in (('input_db', input_db), ('output_db', output_db), ('bass_db', bass_db), ('treble_db', treble_db)):
                if v is not None:
                    entry[k] = float(v)
            self.save()
            return entry

    # --- cab IRs: stored prepared (48 kHz, trimmed, <= 1024 taps, normalised) as NIR1 payloads
    def list_irs(self):
        return [dict(c) for c in self.index['irs']]

    def get_ir(self, ir_id):
        for c in self.index['irs']:
            if c['id'] == ir_id:
                return c
        raise ValueError('IR not in library')

    def add_ir(self, raw, filename):
        import ir_files
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError('file too large for an IR')
        stem = Path(filename or 'ir.wav').stem
        name = ''.join(ch if 32 <= ord(ch) <= 126 else '_' for ch in stem)[:32] or 'IR'
        chans = ir_files.from_wav(raw)                    # ValueError for anything that is not a usable WAV
        sha = hashlib.sha256(raw).hexdigest()
        with self.lock:
            for c in self.index['irs']:
                if c['sha256'] == sha:
                    return c
            ir_id = 'ir' + sha[:10]
            payload = ir_files.encode(name, chans)
            path = self.root / f'{ir_id}.nir'
            path.write_bytes(payload)
            entry = {'id': ir_id, 'name': name, 'file': path.name, 'sha256': sha, 'channels': len(chans),
                     'taps': len(chans[0]), 'added': time.strftime('%Y-%m-%d %H:%M')}
            self.index['irs'].append(entry)
            self.save()
            return entry

    def ir_payload(self, ir_id):
        """The upload payload, with the library's current name."""
        import ir_files
        entry = self.get_ir(ir_id)
        d = ir_files.decode((self.root / entry['file']).read_bytes())
        return ir_files.encode(entry['name'], d['data'])

    def rename_ir(self, ir_id, name):
        name = (name or '').strip()
        if not name or len(name) > 32 or any(ord(ch) < 32 or ord(ch) > 126 for ch in name):
            raise ValueError('name must be 1..32 printable ASCII characters')
        with self.lock:
            self.get_ir(ir_id)['name'] = name
            self.save()

    def remove_ir(self, ir_id):
        with self.lock:
            entry = self.get_ir(ir_id)
            self.index['irs'].remove(entry)
            for slot, assigned in list(self.index['ir_assigned'].items()):
                if assigned == ir_id:
                    del self.index['ir_assigned'][slot]
            self.save()
            try:
                (self.root / entry['file']).unlink()
            except OSError:
                pass

    def assign_ir(self, slot, ir_id):
        with self.lock:
            if ir_id is None:
                self.index['ir_assigned'].pop(str(slot), None)
            else:
                self.index['ir_assigned'][str(slot)] = ir_id
            self.save()

    def assigned_irs(self):
        return {int(k): v for k, v in self.index['ir_assigned'].items()}

    def set_mode(self, mode):
        with self.lock:
            self.index['mode'] = mode
            self.save()

    def mode(self):
        return self.index.get('mode')


# ----------------------------------------------------------------------------- pedal worker

class Pedal:
    """Owns the CFW serial port. Jobs run one at a time on the worker thread."""

    def __init__(self, library, elf, real_flash=None, lab=False, lab_spectrum=False):
        self.library = library
        self.elf = elf
        # --lab-spectrum (cpu_soak.py): keep the EQ analyzer running as the editor does (!sSP1
        # ~10x/s, the next one when a frame arrives), counting frames; firmware without it ignores !sSP
        self.lab_spectrum = lab_spectrum
        self.spx = {'asked': 0, 'frames': 0, 'none': 0}
        self.spx_t = 0.0
        self.spx_outstanding = False
        self.lab = lab                         # --lab: /api/lab/console for test scripts (cpu_soak.py)
        self.real_flash = real_flash           # None = flash when the NAM runs from flash; False = test memory
        self.last_prm = 0.0
        self.state = new_state()
        self.state_lock = threading.Lock()
        self.prm_asked = False
        self.jobs = queue.Queue()
        self.live_jobs = queue.Queue()
        self.refresh_requested = False
        self.serial = None
        self.pending = b''
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    # --- public API (any thread)
    def start(self):
        self.thread.start()

    def snapshot(self):
        with self.state_lock:
            s = json.loads(json.dumps(self.state))
        s['library'] = self.library.list()
        s['assigned'] = {str(k): v for k, v in self.library.assigned().items()}
        s['ir_library'] = self.library.list_irs()
        s['ir_assigned'] = {str(k): v for k, v in self.library.assigned_irs().items()}
        s['runtime'] = bool(s['slots'])          # runtime-slot firmware answers A2SLOT
        if self.lab_spectrum:
            s['lab_spectrum'] = dict(self.spx)
        return s

    def submit(self, name, fn, *args, live=False):
        future = concurrent.futures.Future()
        with self.state_lock:
            if live and self.state.get('live_blocked'):
                future.set_exception(ValueError('Busy uploading or reconnecting; try again when it finishes'))
                return future
            (self.live_jobs if live else self.jobs).put((name, fn, args, future))
        return future

    # --- worker internals
    def _set(self, **values):
        with self.state_lock:
            self.state.update(values)

    def _ui(self, **values):
        with self.state_lock:
            self.state['ui'].update(values)

    def _line(self, line):
        with self.state_lock:
            old = self.state['meters'].get('chg')
            apply_line(self.state, line)
            if line.startswith('MTR ') and self.state['meters'].get('chg') != old:
                self.refresh_requested = True

    def _send(self, *tokens):
        if not self.serial:
            raise ValueError('NAM firmware is not running; press Start NAM')
        self.serial.write(''.join('!' + t for t in tokens).encode('ascii'))

    def _wait(self, predicate, seconds=6):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            line = self._readline()
            if line is not None and predicate(line):
                return line
        raise TimeoutError('pedal did not confirm the change')

    def _readline(self):
        if b'\n' not in self.pending:
            # pyserial's inherited readline reads one byte at a time on Windows. Drain
            # available bytes in one operation and retain any complete following lines.
            self.pending += self.serial.read(min(4096, max(1, self.serial.in_waiting)))
        if b'\n' not in self.pending:
            return None
        raw, self.pending = self.pending.split(b'\n', 1)
        line = raw.decode('ascii', errors='replace').strip()
        if line:
            if self.lab_spectrum and line.startswith(('SPA ', 'SPX none')):
                self.spx['frames' if line[2] == 'A' else 'none'] += 1
                self.spx_outstanding = False
            self._line(line)
        return line or None

    def _close(self):
        if self.serial:
            try:
                self.serial.close()
            except OSError:
                pass
        self.serial = None
        self.pending = b''
        self.refresh_requested = False
        with self.state_lock:
            self.state['meters'].pop('chg', None)

    def _open(self):
        import serial
        import desk_load
        port = desk_load.port_for(0xcafe)
        if not port:
            return False
        self.serial = serial.Serial(port, 115200, timeout=0.01, write_timeout=5)
        self.serial.dtr = True
        self.prm_asked = False
        return True

    def _detect(self):
        import desk_load
        if self.serial:
            return
        try:
            if desk_load.port_for(0xcafe) and self._open():
                self._send('sULS', 'sMT1', 'Q', 'sPRM', 'sBTS', 'sCTS')
                self._set(device='nam', message='NAM firmware connected')
            elif desk_load.port_for(0x1963):
                self._set(device='tonex', message='Stock ToneX firmware running')
            else:
                self._set(device='absent', message='Pedal not found on USB')
        except Exception as error:               # keep the UI alive whatever happens
            self._close()
            self._set(device='absent', message=f'USB: {error}')

    def _refresh_state(self):
        # Called only at a console boundary on the serial worker, never inside an upload.
        if self.serial and (self.refresh_requested or (self.state.get('params')
                and 'chg' not in self.state['meters'] and time.monotonic() - self.last_prm > 1.0)):
            self.refresh_requested = False
            self.last_prm = time.monotonic()
            self._send('sPRM', 'sCTS')
        if self.serial and self.lab_spectrum:
            since = time.monotonic() - self.spx_t
            if (not self.spx_outstanding and since > 0.09) or since > 1.5:
                self.spx_t = time.monotonic()
                self.spx_outstanding = True
                self.spx['asked'] += 1
                self._send('sSP1')

    def _run(self):
        last_detect = 0.0
        while not self.stop.is_set():
            if self.refresh_requested:
                try:
                    self._refresh_state()
                except Exception:
                    self._close()
                    self._set(device='absent', message='Pedal disconnected')
            try:
                try:
                    name, fn, args, future = self.live_jobs.get_nowait()
                except queue.Empty:
                    name, fn, args, future = self.jobs.get(timeout=0.005)
            except queue.Empty:
                if self.serial:
                    try:
                        for _ in range(40):
                            self._readline()
                            self._refresh_state()
                            if b'\n' not in self.pending and not self.serial.in_waiting:
                                break
                    except Exception:
                        self._close()
                        self._set(device='absent', message='Pedal disconnected')
                elif time.monotonic() - last_detect > 1.0:
                    last_detect = time.monotonic()
                    self._detect()
                continue
            exclusive = fn.__name__ in {'job_load_slot', 'job_rename', 'job_remove_slot',
                                        'job_start_nam', 'job_back_to_tonex', 'job_save_to_pedal'}
            self._set(busy=name, error=None, live_blocked=exclusive)
            if exclusive:
                # The worker is the sole serial owner. Reject queued live edits before a
                # binary frame starts; tokens can never enter a !U/!u payload.
                while True:
                    try:
                        _, _, _, waiting = self.live_jobs.get_nowait()
                    except queue.Empty:
                        break
                    waiting.set_exception(ValueError('Busy uploading or reconnecting; try again when it finishes'))
            try:
                future.set_result(fn(*args))
            except Exception as error:
                self._set(error=str(error))
                future.set_exception(error)
            finally:
                self._set(busy=None, live_blocked=False)

    # --- jobs (worker thread only)
    def job_start_nam(self):
        import desk_load
        elf = Path(self.elf)
        if not elf.exists():
            raise ValueError(f'firmware {elf.name} not found next to nam_app.py')
        self._close()
        self._set(device='loading', message='Loading NAM firmware (output muted)...')
        desk_load.load(str(elf))                   # stock -> ROM loader -> RAM image, never flash
        deadline = time.monotonic() + 25
        while not self._open():
            if time.monotonic() > deadline:
                raise TimeoutError('NAM firmware did not appear on USB')
            time.sleep(0.5)
        time.sleep(1.0)
        self._send('O0', '~48')                    # 48 kHz once: codec re-init happens only here
        self._wait(lambda l: l.startswith('DSP rate=48000 '), 8)
        self._wait(lambda l: l.startswith('AUDIO ') and 'ready=1' in l and 'i2cerr=0' in l, 4)
        # DSP bypass (same path as the models) so meters/calibration work before any capture.
        self._send('l-18', 'z120', 'sMT1', 's+00', 'r0', 'm1', 'Q')
        self._wait(lambda l: l.startswith('DSP ') and 'mode=deferred' in l and 'proc=bypass' in l, 6)
        self._ui(mode=None, bypass=False, muted=True, output_db=0.0, trim_db=0.0)
        with self.state_lock:
            self.state['calibration'] = {}
            self.state['params'] = {}                # new image: its own registry (asked before the restore)
        self._set(device='nam', message='NAM firmware running (muted)')
        restored = []
        for slot, capture_id in sorted(self.library.assigned().items()):
            try:
                self.job_load_slot(slot, capture_id, select=False)
                restored.append(slot)
            except Exception as error:
                self._set(message=f'Could not restore slot {"AB"[slot]}: {error}')
        if restored:
            last = self.library.mode()
            usable = {'a': [0], 'b': [1], 'stereo': [0, 1]}
            if last in usable and all(s in restored for s in usable[last]):
                self.job_mode(last)
            else:
                self.job_mode('ab'[restored[0]])
        restored_irs = []
        if self.library.assigned_irs():
            self._send('sULS')
            try:
                self._wait(lambda l: l.startswith('IRSLOT {'), 3)
            except TimeoutError:
                pass                                 # firmware without cab IRs: job_ir_load says so
            for slot, ir_id in sorted(self.library.assigned_irs().items()):
                try:
                    self.job_ir_load(slot, ir_id)
                    restored_irs.append(slot)
                except Exception as error:
                    self._set(message=f'Could not restore IR {"AB"[slot]}: {error}')
        self._send('O0')
        return {'restored': restored, 'restored_irs': restored_irs}

    def job_back_to_tonex(self):
        import desk_load
        self._close()
        desk_load.leave_cfw()          # 'ToneX next' + reset (works with the NAM boot sector too)
        self._set(device='tonex', message='Returned to stock ToneX firmware')

    def bank_image(self):
        """The 64 KB image Save amps writes: the A/B captures (capture_bank.py), the cab IRs at
        +0x8000 (ir_files.py) and the editor's values as the first settings record at +0xE000."""
        import capture_bank
        import ir_files
        bank = capture_bank.from_library(self.library)
        irs = {slot: self.library.ir_payload(ir_id) for slot, ir_id in self.library.assigned_irs().items()}
        bank = ir_files.with_irs(bank, irs)           # cab IRs at +0x8000, keyed to this bank
        summary = capture_bank.parse(bank)
        if self.state.get('params'):                 # the editor's values ride along as the first record
            import pedal_settings as ps
            regs = {}
            for name, value in self.state['params'].items():
                try:
                    pid, v = ps.to_value(name, value)
                    regs[pid] = v
                except (KeyError, ValueError):
                    pass
            bank = ps.with_bank(bank, ps.Settings(params=regs))
        return bank, summary

    def job_save_to_pedal(self):
        """Write the assigned A/B captures, their per-amp settings, the cab IRs and the mode to the pedal's
        capture bank (flash 0x180000) so it powers up with them. Uses the verified installer:
        whitelisted range only, read back, full before/after comparison. Output level and input
        trim are saved native (0 dB): calibration stays a per-session choice."""
        import subprocess
        root = Path(__file__).resolve().parent
        needed = ['flash_install.py', 'imxrt106x-flashloader.bin', 'fcfb.bin', 'boot-sector-original.bin']
        missing = [n for n in needed if not (root / n).exists()]
        if missing:
            raise ValueError('missing next to nam_app.py: ' + ', '.join(missing))
        bank, summary = self.bank_image()
        if not summary['entries']:
            raise ValueError('load a capture into A or B first')
        stamp, n = time.strftime('%Y%m%d-%H%M%S'), 0
        while (root / 'pedal-saves' / f'{stamp}-{n}').exists():
            n += 1
        out_dir = root / 'pedal-saves' / f'{stamp}-{n}'
        out_dir.mkdir(parents=True)
        (out_dir / 'bank.bin').write_bytes(bank)
        cmd = [sys.executable, str(root / 'flash_install.py'), '--flashloader', str(root / needed[1]),
               '--fcfb', str(root / needed[2]), '--stock-sector', str(root / needed[3]),
               '--capture-bank', str(out_dir / 'bank.bin'), '--out-dir', str(out_dir / 'install')]
        for known in sorted(root.glob('boot-sector-nam-*.bin')):
            cmd += ['--known-sector', str(known)]
        self._close()
        self._set(device='loading', message='Saving amps to the pedal (about 3 minutes, do not unplug)...')
        result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=900)
        (out_dir / 'log.txt').write_text(result.stdout + result.stderr)
        if 'INSTALL STEP PASSED' not in result.stdout:
            raise RuntimeError(f'saving to the pedal failed (boot path untouched); see {out_dir / "log.txt"}')
        self._set(message='Amps saved: the pedal now powers up with them', captures_changed=False)
        return {'saved': summary}

    def _client(self):
        from capture_upload import CaptureClient
        return CaptureClient(self.serial, log=self._line)

    def job_load_slot(self, slot, capture_id, select=True):
        from capture_protocol import convert_model
        if slot not in (0, 1):
            raise ValueError('slot must be A or B')
        entry = self.library.get(capture_id)
        amp = self._amp_tokens(slot, entry.get('input_db', 0.0), entry.get('output_db', 0.0))   # check before uploading
        blob, metadata, _ = convert_model(self.library.raw(capture_id), entry['name'], entry['name'])
        self._client().add(slot, blob, metadata)
        self.library.assign(slot, capture_id)
        self._send(*amp)
        if self._params_ok():
            self._send(*self._eq_tokens(slot, entry.get('bass_db', 0.0), entry.get('treble_db', 0.0)))
        self._client().slots()
        self._set(captures_changed=True)
        if select and self.state['ui']['mode'] is None:
            self.job_mode('ab'[slot])
        return {'slot': slot}

    def job_remove_slot(self, slot):
        if slot not in (0, 1):
            raise ValueError('slot must be A or B')
        self._client().action(slot, 'X')
        self._send(*amp_tokens(slot, 0.0, 0.0))
        self.library.assign(slot, None)
        self._client().slots()
        if self.state['ui']['mode'] in ('ab'[slot], 'stereo'):
            self._ui(mode=None)

    def job_rename(self, capture_id, name):
        from capture_protocol import encode_metadata
        self.library.rename(capture_id, name)
        if not self.serial:
            return
        client = self._client()
        for slot, assigned in self.library.assigned().items():
            if assigned == capture_id:
                old = client.slots()[slot]
                if old['valid']:
                    client.frame(slot, encode_metadata(
                        name=name, sha256=old['sha256'] if old['flags'] & 2 else None,
                        loudness=old['loudness_milli'] / 1000 if old['flags'] & 4 else None,
                        balance_db=old['balance_db'] if old['flags'] & 8 else None), 'u')
                    client.action(slot, 'E')
        client.slots()

    def _irs_ok(self):
        """The firmware has cab IRs (answers !sULS with IRSLOT lines)."""
        if not self.serial:
            raise ValueError('NAM firmware is not running; press Start NAM')
        if not self.state.get('irs'):
            raise ValueError('this firmware has no cab IRs; update the pedal firmware')

    def job_ir_load(self, slot, ir_id):
        """Upload a library IR into pedal IR slot A/B and make it live (it plays when IRs are on)."""
        import ir_files
        import zlib
        if slot not in (0, 1):
            raise ValueError('IR slot must be A or B')
        payload = self.library.ir_payload(ir_id)
        self._irs_ok()
        side = 'ab'[slot]

        def reply():
            return self._wait(lambda l: l.startswith(f'IRUPLOAD slot={side} '))
        self.serial.write(ir_files.frame_header(slot, payload))
        line = reply()
        if ' ready ' not in line:
            raise ValueError('IR upload refused: ' + line)
        for offset in range(0, len(payload), 256):
            self.serial.write(payload[offset:offset + 256])
        line = reply()
        if ' ok ' not in line or not line.endswith(f'crc={zlib.crc32(payload):08x}'):
            raise ValueError('IR upload failed: ' + line)
        self._send(f'sU{side}A')
        line = self._wait(lambda l: l.startswith(f'IRSLOT slot={side} action=A '))
        if not line.endswith(' ok'):
            raise ValueError('IR not taken: ' + line)
        self.library.assign_ir(slot, ir_id)
        self._send('sULS')
        self._set(captures_changed=True)
        return {'slot': slot}

    def job_ir_remove(self, slot):
        if slot not in (0, 1):
            raise ValueError('IR slot must be A or B')
        self._irs_ok()
        side = 'ab'[slot]
        self._send(f'sU{side}X')
        line = self._wait(lambda l: l.startswith(f'IRSLOT slot={side} action=X '))
        if not line.endswith(' ok'):
            raise ValueError('IR not removed: ' + line)
        self.library.assign_ir(slot, None)
        self._send('sULS')
        self._set(captures_changed=True)

    def job_ir_rename(self, ir_id, name):
        self.library.rename_ir(ir_id, name)
        if self.serial and self.state.get('irs'):
            for slot, assigned in self.library.assigned_irs().items():
                if assigned == ir_id:
                    self.job_ir_load(slot, ir_id)        # the name travels in the payload

    def _params_ok(self):
        """The firmware has the parameter registry (answers !sPRM)."""
        return bool(self.state.get('params'))

    def _wait_params(self, expected, seconds=4):
        """Wait for the PRM reply that shows every expected {id: value} (each change answers with PRM)."""
        import pedal_settings as ps
        return self._wait(lambda l: l.startswith('PRM') and all(ps.parse_prm(l).get(k) == v for k, v in expected.items()), seconds)

    def _ensure_params(self, seconds=1.5):
        """Ask for the registry once if it has not arrived yet (right after a RAM load or connect),
        so drive/level go in 0.1 dB steps instead of falling back to the half-dB commands."""
        if self._params_ok() or not self.serial or self.prm_asked:
            return
        self.prm_asked = True                        # once per connection: no wait per load on old firmware
        self._send('sPRM')
        try:
            self._wait(lambda l: l.startswith('PRM'), seconds)
        except TimeoutError:
            pass                                     # older firmware without the registry

    def _amp_tokens(self, slot, input_db, output_db):
        """Drive / level: registry (0.1 dB) when the firmware has it, else the half-dB commands."""
        self._ensure_params()
        if not self._params_ok():
            return amp_tokens(slot, input_db, output_db)
        import pedal_settings as ps
        side = 'ab'[slot]
        return [ps.set_token(*ps.to_value(f'{side}_drive', input_db)), ps.set_token(*ps.to_value(f'{side}_level', output_db))]

    def _eq_tokens(self, slot, bass_db, treble_db):
        import pedal_settings as ps
        side = 'ab'[slot]
        return [ps.set_token(*ps.to_value(f'{side}_bass', bass_db)), ps.set_token(*ps.to_value(f'{side}_treble', treble_db))]

    def job_amp(self, slot, input_db=None, output_db=None, native=False, bass_db=None, treble_db=None):
        """Per-amp controls for the capture in `slot`; saved with that capture (optional)."""
        capture_id = self.library.assigned().get(slot)
        if capture_id is None:
            raise ValueError('load a capture into slot ' + 'AB'[slot] + ' first')
        self._amp_tokens(slot, input_db or 0.0, output_db or 0.0)  # validate before saving (0.1 dB with the registry)
        if bass_db is not None or treble_db is not None:
            if not self._params_ok():
                raise ValueError('this firmware has no per-amp bass/treble; update the pedal firmware')
            self._eq_tokens(slot, bass_db or 0.0, treble_db or 0.0)
        entry = self.library.set_amp(capture_id, input_db, output_db, native, bass_db, treble_db)
        self._send(*self._amp_tokens(slot, entry.get('input_db', 0.0), entry.get('output_db', 0.0)))
        if self._params_ok():
            import pedal_settings as ps
            side = 'ab'[slot]
            want = dict([ps.to_value(f'{side}_bass', entry.get('bass_db', 0.0)), ps.to_value(f'{side}_treble', entry.get('treble_db', 0.0)),
                         ps.to_value(f'{side}_drive', entry.get('input_db', 0.0)), ps.to_value(f'{side}_level', entry.get('output_db', 0.0))])
            self._send(*self._eq_tokens(slot, entry.get('bass_db', 0.0), entry.get('treble_db', 0.0)))
            self._wait_params(want)
        return {'slot': slot, **{k: entry.get(k, 0.0) for k in AMP_KEYS}}

    def job_param(self, name, value):
        """Set one pedal parameter live (registry name, UI units); returns all parameters."""
        import pedal_settings as ps
        if not self._params_ok():
            raise ValueError('this firmware has no parameter registry; update the pedal firmware')
        pid, v = ps.to_value(name, value)
        self._send(ps.set_token(pid, v))
        try:
            self._wait_params({pid: v})
        except TimeoutError:
            raise ValueError(f'the pedal did not accept {name} = {value} (for the mode: both amps must be loaded)')
        return self.state['params']

    def job_fx_reset(self):
        """Every effect parameter (gate, compressor, reverb, EQ, cab IR) back to its default; effects off."""
        import pedal_settings as ps
        if not self._params_ok():
            raise ValueError('this firmware has no effects')
        want = {pid: d[3] for pid, d in ps.PARAMS.items()
                if 0x20 <= pid <= 0x5B and d[0] in self.state['params']}
        self._send(*[ps.set_token(pid, v) for pid, v in sorted(want.items())])
        self._wait_params(want)
        return self.state['params']

    def job_lab_console(self, tokens, seconds):
        """--lab only: send allowlisted console tokens (LAB_TOKENS: status, the load injector, kernel
        stats, effect/EQ parameters, bank read) and return the lines seen for `seconds` (max 10).
        Nothing that writes flash, uploads or resets can pass. The app keeps polling as usual."""
        if not self.lab:
            raise ValueError('the lab console needs nam_app.py --lab')
        tokens = [str(t) for t in tokens]
        bad = [t for t in tokens if not LAB_TOKENS.fullmatch(t)]
        if bad or not tokens:
            raise ValueError('lab console refuses: ' + ' '.join(bad or ['(no tokens)']))
        self._send(*tokens)
        lines, end = [], time.monotonic() + max(0.0, min(10.0, float(seconds)))
        while time.monotonic() < end:
            line = self._readline()
            if line:
                lines.append(line)
        return {'lines': lines}

    def job_save_settings(self):
        """Instant save: the running firmware writes its own settings log (no installer, no reboot).
        Only for the captures stored in the pedal; new captures need Save amps (bank + settings)."""
        if not self._params_ok():
            raise ValueError('this firmware cannot save settings itself; use Save amps to pedal')
        if self.state.get('captures_changed'):
            raise ValueError('captures were loaded this session: use Save amps to pedal (writes captures and settings)')
        flash = self.real_flash if self.real_flash is not None else bool(self.state['dsp'].get('pedal_mode'))
        tokens = ['sPSA', 'sPSF'] if flash else ['sPSW']
        self._send(*tokens)
        line = self._wait(lambda l: l.startswith('PS op=' + tokens[-1][-1]), 10)
        f = parse_fields(line)
        if f.get('save') != '0':
            hint = ' (start the pedal normally, from its own flash, so its captures are known)' if f.get('save') == '1' else ''
            raise RuntimeError(f'the pedal could not save its settings (code {f.get("save")}){hint}')
        where = 'flash' if flash else 'test memory (RAM test firmware)'
        self._set(message=f'Settings saved on the pedal ({where}), #{f.get("seq")}')
        return f

    def job_mode(self, mode):
        if 'mode' in self.state.get('params', {}):                 # the pedal's own control (LEDs, footswitch agree)
            self.job_param('mode', mode)
            self.library.set_mode(mode)
            return
        slots = self._client().slots()
        needed = [0, 1] if mode == 'stereo' else [0 if mode == 'a' else 1]
        if any(not slots[s]['valid'] for s in needed):
            raise ValueError('load a capture into ' + ' and '.join('AB'[s] for s in needed) + ' first')
        tokens = mode_tokens(mode)
        if mode in ('a', 'b'):
            self._client().action(needed[0], 'S')
            tokens = tokens[1:]
        self._send(*tokens)
        self._wait(lambda l: l.startswith('DSP ') and 'proc=nam' in l, 6)
        self._ui(mode=mode, bypass=False)
        self.library.set_mode(mode)

    def job_bypass(self, on):
        if 'bypass' in self.state.get('params', {}):
            self.job_param('bypass', 1 if on else 0)
            return
        if on:
            self._send('s+00')                     # dry through the same DSP path and latency
            self._wait(lambda l: l.startswith('DSP ') and 'proc=bypass' in l, 4)
        elif self.state['ui']['mode']:
            mode = self.state['ui']['mode']
            self._send(*(['sA2S'] if mode == 'stereo' else ['sA2L']))
            self._wait(lambda l: l.startswith('DSP ') and 'proc=nam' in l, 6)
        self._ui(bypass=on)

    def job_mute(self, muted):
        self._send('O0' if muted else 'O1')
        self._wait(lambda l: l.startswith('[a ') and ('out=muted' if muted else 'out=ON') in l, 4)
        self._ui(muted=muted)

    def job_output(self, db):
        self._send(*output_tokens(db))
        self._ui(output_db=round(db * 2) / 2)

    def job_trim(self, db):
        self._send(trim_token(db))
        self._ui(trim_db=round(float(db) * 2) / 2)

    def job_calibrate_measure(self, seconds):
        seconds = max(2.0, min(10.0, float(seconds)))
        self._send('sMT1', 'Q')
        self._wait(lambda l: l.startswith('CODEC '), 3)
        with self.state_lock:
            self.state['calibration'] = {'peak': -120.0, 'measuring': True}
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._readline()
        with self.state_lock:
            cal = self.state['calibration']
            cal['measuring'] = False
            current = self.state['audio'].get('input_gain_db', 0)
            cal['current_gain_db'] = current
            cal['recommended_gain_db'] = recommend_gain(cal['peak'], current)
            return dict(cal)

    def job_calibrate_apply(self, gain_db):
        import input_gain
        listen = not self.state['ui']['muted']
        registers = input_gain.set_gain(self.serial, int(gain_db), listen=listen)
        with self.state_lock:
            self.state['audio']['input_gain_db'] = gain_from_register(registers[4])
            self.state['calibration']['applied_gain_db'] = int(gain_db)
        return {'input_gain_db': int(gain_db), 'session_only': True}


# ----------------------------------------------------------------------------- help (pedal cheatsheet)

def _inline(text):
    """Escaped text with **bold** and `code`."""
    import html
    out = html.escape(text, quote=False)
    out = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', out)
    return re.sub(r'`([^`]+)`', r'<code>\1</code>', out)


def markdown_html(md):
    """The small Markdown subset GESTURES.md uses: headings, rules, tables, lists, paragraphs."""
    out, para, lines, i = [], [], md.splitlines(), 0
    def flush():
        if para:
            out.append('<p>' + _inline(' '.join(para)) + '</p>'); para.clear()
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            flush(); i += 1; continue
        m = re.match(r'^(#{1,3}) (.*)', line)
        if m:
            flush(); n = len(m.group(1)) + 1
            out.append(f'<h{n}>{_inline(m.group(2))}</h{n}>'); i += 1; continue
        if line.strip() == '---':
            flush(); out.append('<hr>'); i += 1; continue
        if line.startswith('|'):
            flush(); rows = []
            while i < len(lines) and lines[i].startswith('|'):
                cells = [c.strip() for c in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-{3,}:?', c) for c in cells):
                    rows.append(cells)
                i += 1
            head, body = rows[0], rows[1:]
            out.append('<table><thead><tr>' + ''.join(f'<th>{_inline(c)}</th>' for c in head) + '</tr></thead><tbody>' +
                       ''.join('<tr>' + ''.join(f'<td>{_inline(c)}</td>' for c in r) + '</tr>' for r in body) + '</tbody></table>')
            continue
        m = re.match(r'^(- |\d+\. )(.*)', line)
        if m:
            flush(); tag = 'ol' if m.group(1)[0].isdigit() else 'ul'; items = []
            marker = r'^\d+\. ' if tag == 'ol' else r'^- '                  # a change of list type starts a new list
            while i < len(lines) and re.match(marker, lines[i]):
                items.append(re.sub(r'^(- |\d+\. )', '', lines[i].rstrip())); i += 1
                while i < len(lines) and lines[i].startswith('  ') and lines[i].strip():   # wrapped item
                    items[-1] += ' ' + lines[i].strip(); i += 1
            out.append(f'<{tag}>' + ''.join(f'<li>{_inline(t)}</li>' for t in items) + f'</{tag}>')
            continue
        para.append(line.strip()); i += 1
    flush()
    return '\n'.join(out)


def help_html():
    """The pedal cheatsheet: GESTURES.md next to this app (desk kit) or in the repository's docs."""
    for path in (HERE / 'GESTURES.md', HERE.parent / 'docs' / 'GESTURES.md'):
        if path.exists():
            return markdown_html(path.read_text(encoding='utf-8'))
    return '<p>GESTURES.md was not found next to nam_app.py.</p>'


# ----------------------------------------------------------------------------- HTTP

def make_handler(pedal, page):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, code, value):
            body = json.dumps(value).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ('/', '/index.html'):
                body = page.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == '/api/help':
                self._json(200, {'html': help_html()})
            elif self.path == '/api/state':
                self._json(200, pedal.snapshot())
            elif self.path == '/api/events':
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(b'data: ' + json.dumps(pedal.snapshot()).encode() + b'\n\n')
                        self.wfile.flush()
                        time.sleep(0.05)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
            else:
                self._json(404, {'error': 'not found'})

        def do_POST(self):
            if self.headers.get('Origin') not in (None, f'http://{self.headers.get("Host")}'):
                return self._json(403, {'error': 'cross-origin request refused'})
            length = int(self.headers.get('Content-Length') or 0)
            if length > MAX_UPLOAD_BYTES:
                return self._json(413, {'error': 'request too large'})
            body = self.rfile.read(length)
            try:
                if self.path == '/api/library/add':
                    name = self.headers.get('X-Filename', 'capture.nam')
                    return self._json(200, pedal.library.add(body, name))
                if self.path == '/api/ir/add':
                    return self._json(200, pedal.library.add_ir(body, self.headers.get('X-Filename', 'ir.wav')))
                args = json.loads(body or b'{}')
                routes = {
                    '/api/start': ('Starting NAM', pedal.job_start_nam, (), 90),
                    '/api/tonex': ('Back to ToneX', pedal.job_back_to_tonex, (), 30),
                    '/api/pedal/save': ('Saving amps to the pedal', pedal.job_save_to_pedal, (), 900),
                    '/api/slot/load': ('Uploading capture', pedal.job_load_slot,
                                       (int(args.get('slot', -1)), str(args.get('id'))), 30),
                    '/api/slot/remove': ('Removing capture', pedal.job_remove_slot, (int(args.get('slot', -1)),), 10),
                    '/api/library/rename': ('Renaming', pedal.job_rename, (str(args.get('id')), str(args.get('name', ''))), 20),
                    '/api/ir/load': ('Uploading IR', pedal.job_ir_load, (int(args.get('slot', -1)), str(args.get('id'))), 20),
                    '/api/ir/remove': ('Removing IR', pedal.job_ir_remove, (int(args.get('slot', -1)),), 10),
                    '/api/ir/rename': ('Renaming IR', pedal.job_ir_rename, (str(args.get('id')), str(args.get('name', ''))), 20),
                    '/api/mode': ('Switching', pedal.job_mode, (str(args.get('mode')),), 15),
                    '/api/bypass': ('Bypass', pedal.job_bypass, (bool(args.get('on')),), 10),
                    '/api/mute': ('Mute', pedal.job_mute, (bool(args.get('muted', True)),), 10),
                    '/api/output': ('Output', pedal.job_output, (float(args.get('db', 0)),), 5),
                    '/api/trim': ('Input', pedal.job_trim, (float(args.get('db', 0)),), 5),
                    '/api/amp': ('Amp level', pedal.job_amp,
                                 (int(args.get('slot', -1)),
                                  None if args.get('input_db') is None else float(args['input_db']),
                                  None if args.get('output_db') is None else float(args['output_db']),
                                  bool(args.get('native')),
                                  None if args.get('bass_db') is None else float(args['bass_db']),
                                  None if args.get('treble_db') is None else float(args['treble_db'])), 5),
                    '/api/param': ('Setting', pedal.job_param, (str(args.get('name')), args.get('value')), 5),
                    '/api/fx/reset': ('Resetting effects', pedal.job_fx_reset, (), 8),
                    '/api/pedal/save_settings': ('Saving settings on the pedal', pedal.job_save_settings, (), 20),
                    '/api/calibrate/measure': ('Calibrating', pedal.job_calibrate_measure, (args.get('seconds', 5),), 20),
                    '/api/calibrate/apply': ('Applying input gain', pedal.job_calibrate_apply, (int(args.get('gain_db', 0)),), 15),
                }
                if pedal.lab:
                    routes['/api/lab/console'] = ('Lab console', pedal.job_lab_console,
                                                  (list(args.get('tokens', [])), float(args.get('seconds', 0.5))), 20)
                if self.path == '/api/library/remove':
                    pedal.library.remove(str(args.get('id')))
                    return self._json(200, {'ok': True})
                if self.path == '/api/ir/delete':
                    pedal.library.remove_ir(str(args.get('id')))
                    return self._json(200, {'ok': True})
                if self.path not in routes:
                    return self._json(404, {'error': 'not found'})
                label, fn, fn_args, timeout = routes[self.path]
                result = pedal.submit(label, fn, *fn_args, live=self.path in {
                    '/api/param', '/api/amp', '/api/mode', '/api/bypass', '/api/mute', '/api/output', '/api/trim'
                }).result(timeout=timeout)
                return self._json(200, {'ok': True, 'result': result})
            except concurrent.futures.TimeoutError:
                return self._json(504, {'error': 'pedal did not answer in time'})
            except Exception as error:
                return self._json(400, {'error': str(error)})
    return Handler


# --lab console allowlist: read-only status/stats, the synthetic load (!iNNN), kernel mask, mode
# set-up as kernel_lab.py does it, the flash bank READ (sNOR/sCBL: ROM driver init + read, no write)
# and registry parameters (#IIVVVV). Never sPSA/sPSF (flash saves), U/u (uploads), q/sBT*/sROM (resets).
LAB_TOKENS = re.compile(r'Q|i\d{3}|sVST|sBTS|sPRM|sCTS|sO[0-9a-f]{2}|sA2S|sNOR|sCBL|r0|m1|O0|l-18|z120|s\+00|#[0-9a-f]{6}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--elf', default=str(HERE / DEFAULT_ELF))
    parser.add_argument('--library', default=str(Path(os.environ.get('USERPROFILE', HERE)) / 'tonex' / 'nam_library'
                                                 if os.environ.get('USERPROFILE') else HERE / 'nam_library'))
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--test-memory-saves', action='store_true',
                        help='Save settings goes to RAM test memory even when the NAM runs from flash')
    parser.add_argument('--lab', action='store_true',
                        help='enable /api/lab/console (allowlisted console tokens) for deskkit/cpu_soak.py')
    parser.add_argument('--lab-spectrum', action='store_true',
                        help='with --lab: keep the EQ analyzer streaming the whole time (cpu_soak.py --spectrum)')
    args = parser.parse_args()
    pedal = Pedal(Library(args.library), args.elf, False if args.test_memory_saves else None, lab=args.lab,
                  lab_spectrum=args.lab and args.lab_spectrum)
    pedal.start()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(pedal, HERE / 'nam_app.html'))
    server.daemon_threads = True            # open event streams do not block Ctrl+C
    url = f'http://127.0.0.1:{args.port}/'
    print(f'ToneX One NAM app: {url}  (library: {args.library}; Ctrl+C to quit)', flush=True)
    print('Note: this Python editor is deprecated; use the ToneX NAM app (see app/README.md).', flush=True)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
