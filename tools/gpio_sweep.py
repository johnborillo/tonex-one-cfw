#!/usr/bin/env python3
"""With the passthrough firmware playing a -12 dBFS 1378 Hz tone on both channels, drive each of
IK's GPIO-mode candidate pads high, then low (weak drive), and measure the pedal's analog
output through the server's Line In each time. Looks for the pad that powers/unmutes the
analog output stage (big level jump + distortion drop)."""
import os, subprocess, sys, time, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback as lb

NAMES = ["AD_B0_03", "AD_B0_04", "AD_B0_05", "AD_B0_09", "B1_03", "B1_08", "SD_B1_04", "SD_B1_05"]
F0 = 1378.125
TMP = "/tmp/claude-0/gpio_sweep.wav"

def measure(secs=1):
    subprocess.run(["arecord", "-q", "-D", "hw:0,0", "-f", "S32_LE", "-r", "44100", "-c", "2", "-d", str(secs), TMP], check=True)
    w = wave.open(TMP, "rb")
    a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i4").reshape(-1, 2).astype(np.float64) / 2**31
    out = []
    for ch in (0, 1):
        x = a[:, ch] - a[:, ch].mean(); n = len(x); win = np.blackman(n)
        X = np.abs(np.fft.rfft(x * win)) / (win.sum() / 2); f = np.fft.rfftfreq(n, 1 / 44100)
        band = lambda fc: np.sqrt((X[(f > fc - 15) & (f < fc + 15)] ** 2).sum())
        fund = band(F0); tot = np.sqrt((X[(f > 20) & (f < 20000)] ** 2).sum())
        thdn = 20 * np.log10(np.sqrt(max(tot ** 2 - fund ** 2, 1e-30)) / max(fund, 1e-12))
        out.append((20 * np.log10(max(fund, 1e-12)), thdn))
    return out

def show(label, m):
    print("  %-16s L %6.1f dBFS (THD+N %+5.1f dB)   R %6.1f dBFS (THD+N %+5.1f dB)" % (label, m[0][0], m[0][1], m[1][0], m[1][1]), flush=True)

def main():
    hold = sys.argv[1:]                          # e.g. L1  -> keep candidate 1 driven low throughout
    fw = lb.Fw()
    st = fw.status()
    if "out=ON" in st: fw.cmd("o")
    fw.cmd("P0")
    for _ in range(6): fw.cmd("K")
    fw.cmd("k"); fw.cmd("k")                     # tone level -12 dBFS
    if "tone=1" not in fw.status(): fw.cmd("t")
    for h in hold: fw.cmd(h); time.sleep(0.3)
    held = {int(h[1:]) for h in hold}
    time.sleep(0.5)
    show("baseline" + (" +" + ",".join(hold) if hold else ""), measure())
    for k, name in enumerate(NAMES, start=1):
        if k in held: continue
        for st in ("H", "L"):
            fw.cmd("%s%d" % (st, k)); time.sleep(0.4)
            show("%s %s" % (name, "HIGH" if st == "H" else "LOW"), measure())
        fw.cmd("Z%d" % k); time.sleep(0.2)
    show("all released", measure())
    fw.cmd("t")

if __name__ == "__main__":
    main()
