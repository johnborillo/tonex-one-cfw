#!/usr/bin/env python3
"""Diagnostic: print every change of the pedal's control state (footswitch, ALT, mode, layer,
bypass, frozen) for 25 s while you tap. The NAM firmware must already be running (no reload).
    python tap_probe.py"""
import re, time
import serial
import desk_load

port = desk_load.port_for(0xCAFE)
if not port:
    raise SystemExit('NAM firmware not found on USB')
s = serial.Serial(port, 115200, timeout=0.02); s.dtr = True
print('Tap the footswitch 3 times, then ALT 3 times (short presses). 25 s...')
last, end, buf = None, time.monotonic() + 25, b''
while time.monotonic() < end:
    s.write(b'!sCTS')
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.05:
        buf += s.read(4096)
    for m in re.finditer(rb'CTL [^\r\n]*', buf):
        f = dict(re.findall(r'(\w+)=(\S+)', m.group(0).decode()))
        cur = tuple(f.get(k) for k in ('fs', 'alt', 'mode', 'layer', 'bypass', 'frozen'))
        if cur != last:
            print(f'{time.monotonic() - (end - 25):6.2f}s  fs={cur[0]} alt={cur[1]} mode={cur[2]} layer={cur[3]} bypass={cur[4]} frozen={cur[5]}', flush=True)
            last = cur
    buf = buf[-300:]
print('done')
