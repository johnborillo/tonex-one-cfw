#!/usr/bin/env python3
"""Objective output->input loopback measurement for the passthrough RAM firmware.
Requires a cable from the pedal OUTPUT to its INPUT (headphones removed).
Plays the firmware test tone on the LEFT output only (slot 1), captures 4096 input samples
per step, and reports returned level, THD+N and the strongest harmonics.

Usage: loopback.py [levels...]   e.g. loopback.py -30 -24 -18 -12 -6
Tone levels are dBFS in 6 dB steps between -36 and 0 (the firmware's k/K steps)."""
import glob, os, sys, time
import numpy as np
import serial

FS = 44100.0

def find_tty():
    for tty in sorted(glob.glob("/sys/class/tty/ttyACM*")):
        d = os.path.realpath(os.path.join(tty, "device"))
        for _ in range(4):
            d = os.path.dirname(d)
            try:
                if open(os.path.join(d, "idVendor")).read().strip() == "cafe":
                    return "/dev/" + os.path.basename(tty)
            except OSError:
                pass
    sys.exit("passthrough firmware (cafe:4007) not found")

class Fw:
    def __init__(self):
        self.s = serial.Serial(find_tty(), 115200, timeout=0.2); self.s.dtr = True
        self.buf = b""
    def cmd(self, c):
        self.s.write(b"!" + c.encode()); time.sleep(0.15); self.drain()
    def drain(self):
        self.buf += self.s.read(65536)
    def status(self):
        self.buf = b""; t0 = time.time()
        while time.time() - t0 < 2:
            self.drain()
            lines = [l for l in self.buf.split(b"\n") if l.startswith(b"[")]
            if lines:
                return lines[-1].decode(errors="replace")
        return ""
    def capture(self):
        self.buf = b""; self.cmd("C"); t0 = time.time(); rows = {}
        while time.time() - t0 < 20 and len(rows) < 4096:
            self.drain()
            *done, self.buf = self.buf.split(b"\n")
            for l in done:
                p = l.split()
                if len(p) == 4 and p[0] == b"CAP":
                    rows[int(p[1])] = (int(p[2], 16), int(p[3], 16))
        idx = sorted(rows)
        to_s = lambda u: (u - (1 << 32) if u & 0x80000000 else u) >> 8
        x = np.array([to_s(rows[i][0]) for i in idx], dtype=np.float64)
        y = np.array([to_s(rows[i][1]) for i in idx], dtype=np.float64)
        return x / 8388608.0, y / 8388608.0

def analyse(x, f0):
    x = x - x.mean()
    n = len(x); w = np.blackman(n)
    X = np.abs(np.fft.rfft(x * w)) / (w.sum() / 2)
    f = np.fft.rfftfreq(n, 1 / FS)
    def band(fc, bw=40):
        m = (f > fc - bw) & (f < fc + bw)
        return np.sqrt((X[m] ** 2).sum()) if m.any() else 0.0
    fund = band(f0)
    harm = [band(k * f0) for k in range(2, 8) if k * f0 < FS / 2 - 100]
    tot = np.sqrt((X[(f > 20) & (f < 20000)] ** 2).sum())
    resid = np.sqrt(max(tot ** 2 - fund ** 2, 1e-30))
    db = lambda v: 20 * np.log10(max(v, 1e-12))
    return db(fund), db(resid) - db(fund), [round(db(h) - db(fund), 1) for h in harm[:4]], db(np.abs(x).max())

def main():
    levels = [int(a) for a in sys.argv[1:]] or [-30, -24, -18, -12]
    fw = Fw()
    st = fw.status()
    if "tone=1" in st: fw.cmd("t")
    if "out=ON" in st: fw.cmd("o")                     # guitar path off
    fw.cmd("P1")                                        # pattern 1 = slot 1 (left) only (one write: "!P1")
    for _ in range(6): fw.cmd("K")                      # tone to 0 dBFS (clamped at max)
    cur = 0; on = False
    print("tone 1378 Hz on LEFT only. level(dBFS) -> returned fundamental, THD+N, H2..H5, input peak")
    for lv in sorted(levels):
        while cur > lv: fw.cmd("k"); cur -= 6
        while cur < lv: fw.cmd("K"); cur += 6
        if not on: fw.cmd("t"); on = True               # tone on only once at the first (quietest) level
        time.sleep(0.6)
        x, y = fw.capture()
        fund, thdn, h, pk = analyse(x, 1378.125)
        print("  out %+4d dBFS -> in fund %6.1f dBFS  THD+N %6.1f dB  H2..H5 %s  in peak %5.1f dBFS  (%d samples)"
              % (lv, fund, thdn, h, pk, len(x)))
    fw.cmd("t")
    print("tone off")

if __name__ == "__main__":
    main()
