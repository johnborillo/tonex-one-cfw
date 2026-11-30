#!/usr/bin/env python3
"""Bit-banged clock (50/100/200/400 kHz, 1.5 s) on each of IK's 12 QTIMER pads while a -12 dBFS
tone plays; measures the analog output on Line In during the clock (charge-pump hypothesis)."""
import os, subprocess, sys, time, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback as lb, gpio_sweep as gs

PADS = [(58, "AD_B1_00"), (59, "AD_B1_01"), (60, "AD_B1_02"), (61, "AD_B1_03"), (77, "B0_03"), (78, "B0_04"),
        (79, "B0_05"), (99, "B1_09"), (83, "B0_09"), (84, "B0_10"), (85, "B0_11"), (101, "B1_11")]
FREQ = {1: "50k", 2: "100k", 3: "200k", 4: "400k"}
TMP = "/tmp/claude-0/bb_sweep.wav"

def level_during(fw, idx, f):
    rec = subprocess.Popen(["arecord", "-q", "-D", "hw:0,0", "-f", "S32_LE", "-r", "44100", "-c", "2", "-d", "2", TMP])
    time.sleep(0.25)
    fw.s.write(b"!B%03d%d" % (idx, f))
    rec.wait(); time.sleep(0.2); fw.drain()
    w = wave.open(TMP); a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i4").reshape(-1, 2).astype(float) / 2**31
    seg = a[int(0.6 * 44100):int(1.6 * 44100), 0]; seg = seg - seg.mean()       # window inside the 1.5 s clock
    win = np.blackman(len(seg)); X = np.abs(np.fft.rfft(seg * win)) / (win.sum() / 2); fr = np.fft.rfftfreq(len(seg), 1 / 44100)
    tone = np.sqrt((X[(fr > 1363) & (fr < 1393)] ** 2).sum())
    return 20 * np.log10(max(tone, 1e-12))

def main():
    fw = lb.Fw()
    fw.cmd("G094H"); time.sleep(0.2); fw.cmd("L1"); fw.cmd("P0")
    for _ in range(6): fw.cmd("K")
    fw.cmd("k"); fw.cmd("k")
    if "tone=1" not in fw.status(): fw.cmd("t")
    time.sleep(0.4); base = gs.measure(); gs.show("baseline", base); ref = base[0][0]
    for idx, name in PADS:
        cells = []
        for f in (1, 2, 3, 4):
            lv = level_during(fw, idx, f)
            cells.append("%s %6.1f%s" % (FREQ[f], lv, " <<<" if lv - ref > 6 else ""))
        print("  %-9s %s" % (name, " | ".join(cells)), flush=True)
    fw.cmd("t")

if __name__ == "__main__":
    main()
