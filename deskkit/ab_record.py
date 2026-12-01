#!/usr/bin/env python3
"""A/B recording: the pedal's real (analog) output for the same DI as desktop NAM.

Cables: audio interface OUT -> pedal guitar IN; pedal OUT (left) -> interface IN.
The pedal runs NAM as usual (from flash, or the app), output on, a known capture in mode A.
    python ab_record.py --output-dir ab-1                     (lists devices first: --list)
    python ab_record.py --output-dir ab-1 --play-device 3 --rec-device 5
Optional, once per interface (no pedal, interface OUT -> interface IN):
    python ab_record.py --output-dir loop-1 --loopback ...
Plays tools' DI (di.wav next to this script, or --di), records the input meanwhile, and reads the
pedal's input meter over USB to learn the DI's digital level at the pedal (the amp model is
nonlinear, so the desktop render must use the same level). Writes recorded.wav + meta.json; then
on the server: python3 tools/ab_compare.py --record ab-1 --nam CAPTURE.nam
Needs: pip install sounddevice numpy pyserial
"""
import argparse
import json
from pathlib import Path
import re
import threading
import time
import wave

RATE = 48000


def read_wav(path):
    import numpy as np
    with wave.open(str(path)) as w:
        n, ch, width, rate = w.getnframes(), w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(n)
    if rate != RATE:
        raise SystemExit(f'{path}: {rate} Hz; 48 kHz expected')
    if width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        x = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        x = np.where(x >= 1 << 23, x - (1 << 24), x) / 8388608.0
    elif width == 2:
        x = np.frombuffer(raw, dtype='<i2') / 32768.0
    else:
        raise SystemExit('16- or 24-bit WAV expected')
    return x.reshape(-1, ch)[:, 0].astype(np.float32)


def write_wav_f32(path, x):
    import numpy as np
    x = np.asarray(x, dtype='<f4')
    ch = 1 if x.ndim == 1 else x.shape[1]
    data = x.tobytes()
    import struct
    fmt = struct.pack('<HHIIHH', 3, ch, RATE, RATE * 4 * ch, 4 * ch, 32)
    Path(path).write_bytes(b'RIFF' + struct.pack('<I', 4 + 8 + len(fmt) + 8 + len(data)) + b'WAVE' + b'fmt ' +
                           struct.pack('<I', len(fmt)) + fmt + b'data' + struct.pack('<I', len(data)) + data)


class PedalMeter:
    """Reads MTR lines (input peak since the last line) while the DI plays."""

    def __init__(self):
        import serial
        import desk_load
        port = desk_load.port_for(0xCAFE)
        if not port:
            raise SystemExit('NAM firmware not found on USB (start the pedal / the app first, then close the app)')
        self.s = serial.Serial(port, 115200, timeout=0.05)
        self.s.dtr = True
        self.peak, self.lines, self.stop = 0, [], threading.Event()

    def command(self, *tokens, wait=0.6):
        self.s.reset_input_buffer()
        self.s.write(''.join('!' + t for t in tokens).encode())
        end, buf = time.monotonic() + wait, b''
        while time.monotonic() < end:
            buf += self.s.read(4096)
        return buf.decode('ascii', 'replace')

    def run(self):
        buf = b''
        while not self.stop.is_set():
            buf += self.s.read(4096)
            *done, buf = buf.split(b'\n')
            for line in done:
                m = re.match(rb'MTR in=([0-9a-fA-F]+)', line.strip())
                if m:
                    self.peak = max(self.peak, int(m.group(1), 16))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--output-dir', type=Path, required=False)
    ap.add_argument('--di', type=Path, default=Path(__file__).with_name('di.wav'))
    ap.add_argument('--play-device'); ap.add_argument('--rec-device')
    ap.add_argument('--level-db', type=float, default=0.0, help='DI playback gain (start at 0, lower if the pedal input clips)')
    ap.add_argument('--loopback', action='store_true', help='interface out -> in, no pedal (measures the interface)')
    ap.add_argument('--list', action='store_true', help='list audio devices and exit')
    a = ap.parse_args()
    import numpy as np
    import sounddevice as sd
    if a.list or not a.output_dir:
        print(sd.query_devices()); return
    a.output_dir.mkdir(parents=True, exist_ok=False)
    di = read_wav(a.di) * 10 ** (a.level_db / 20)
    play = np.concatenate([np.zeros(RATE // 2, np.float32), di, np.zeros(RATE, np.float32)])
    meta = {'rate': RATE, 'di': a.di.name, 'level_db': a.level_db, 'loopback': a.loopback,
            'play_device': a.play_device, 'rec_device': a.rec_device, 'di_peak_dbfs': float(20 * np.log10(np.max(np.abs(di)) + 1e-12))}
    meter = None
    if not a.loopback:
        meter = PedalMeter()
        state = meter.command('sMT1', 'sPRM', 'Q', wait=1.0)
        prm = re.findall(r'^PRM[^\r\n]*', state, re.M)
        meta['pedal_params'] = prm[-1] if prm else None
        meta['pedal_status'] = [l for l in state.splitlines() if l.startswith(('DSP ', 'A2 ', '[a '))]
        if 'out=ON' not in state:
            print('warning: the pedal output seems muted (out=ON not seen)')
        t = threading.Thread(target=meter.run, daemon=True); t.start()
    sd.default.samplerate = RATE
    rec = sd.playrec(play.reshape(-1, 1), channels=2, dtype='float32',
                     device=(int(a.rec_device) if a.rec_device else None, int(a.play_device) if a.play_device else None))
    sd.wait()
    if meter:
        meter.stop.set(); time.sleep(0.2)
        meta['pedal_input_peak_dbfs'] = float(20 * np.log10(meter.peak / 8388608.0 + 1e-12))
        meta['note'] = 'pedal input peak = 24-bit ADC peak during the DI: the desktop render is scaled to it'
        meter.command('sMT0', wait=0.2)
    write_wav_f32(a.output_dir / 'recorded.wav', rec)
    write_wav_f32(a.output_dir / 'played.wav', play)
    meta['recorded_peak_dbfs'] = float(20 * np.log10(np.max(np.abs(rec)) + 1e-12))
    (a.output_dir / 'meta.json').write_text(json.dumps(meta, indent=2) + '\n')
    print(json.dumps({k: meta[k] for k in meta if 'peak' in k}, indent=1))
    if meta['recorded_peak_dbfs'] > -1.0:
        print('warning: the recording is close to clipping; lower the interface input gain')
    if meter and meta['pedal_input_peak_dbfs'] > -1.0:
        print('warning: the pedal input clipped; repeat with a lower --level-db')
    print('saved', a.output_dir, '- copy it to the server and run tools/ab_compare.py')


if __name__ == '__main__':
    main()
