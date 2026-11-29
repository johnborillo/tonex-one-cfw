#!/usr/bin/env python3
"""Talk to the passthrough RAM firmware over CDC (USB cafe:4007).
Usage: audio_console.py [SECONDS] [CMDS]
  CMDS is a string of single-char commands sent one at a time, ~1.2 s apart, e.g. "a" or "ab".
  Prints the firmware's twice-a-second status lines (format, frame count, per-slot peaks)."""
import glob, os, sys, time, serial

def find_tty(vid="cafe"):
    for tty in sorted(glob.glob("/sys/class/tty/ttyACM*")):
        d = os.path.realpath(os.path.join(tty, "device"))
        for _ in range(4):
            d = os.path.dirname(d)
            try:
                if open(os.path.join(d, "idVendor")).read().strip() == vid:
                    return "/dev/" + os.path.basename(tty)
            except OSError:
                pass
    return None

secs = float(sys.argv[1]) if len(sys.argv) > 1 else 5
raw = sys.argv[2] if len(sys.argv) > 2 else ""
cmds = raw.split(",") if "," in raw else list(raw)   # "ab" = two cmds; "H1,R" = tokens
t0 = time.time(); tty = None
while not tty and time.time() - t0 < 30:
    tty = find_tty(); time.sleep(0.5)
if not tty:
    sys.exit("passthrough firmware (cafe:4007) not found")
s = serial.Serial(tty, 115200, timeout=0.2); s.dtr = True
t0 = time.time(); nxt = t0 + 1.0; buf = b""
while time.time() - t0 < secs:
    if cmds and time.time() >= nxt:
        s.write(b"!" + cmds[0].encode()); print(">> sent %r" % cmds[0], flush=True)
        cmds = cmds[1:]; nxt = time.time() + 0.6
    buf += s.read(4096)
    while b"\n" in buf:
        line, buf = buf.split(b"\n", 1)
        print(line.decode(errors="replace").rstrip(), flush=True)
s.close()
