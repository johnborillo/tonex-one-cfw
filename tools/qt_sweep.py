#!/usr/bin/env python3
"""(1) Check B1_04 = codec PDN (drive low, release, read codec regs, rewrite IK config).
(2) With AD_B0_03 low and a -12 dBFS tone, drive a square wave (50k..2M) on each of IK's 12 QTIMER
pads in turn and measure the analog output on Line In (charge-pump clock hypothesis)."""
import os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback as lb, gpio_sweep as gs

PADS = "a AD_B1_00,b AD_B1_01,c AD_B1_02,d AD_B1_03,e B0_03,f B0_04,g B0_05,h B1_09,i B0_09,j B0_10,k B0_11,l B1_11".split(",")
FREQ = {1: "50k", 2: "100k", 3: "250k", 4: "500k", 5: "1M", 6: "2M"}

def regs(fw):
    fw.buf = b""; fw.cmd("Q"); time.sleep(0.5); fw.drain()
    m = re.search(rb"CODEC[ 0-9a-f]+", fw.buf)
    return m.group(0).decode() if m else "?"

def main():
    fw = lb.Fw()
    fw.cmd("L1"); fw.cmd("P0")
    for _ in range(6): fw.cmd("K")
    fw.cmd("k"); fw.cmd("k")
    if "tone=1" not in fw.status(): fw.cmd("t")
    time.sleep(0.5)
    print("codec:", regs(fw)); base = gs.measure(); gs.show("baseline", base)
    print("-- B1_04 test --")
    fw.cmd("G094L"); time.sleep(0.3); fw.cmd("G094Z"); time.sleep(0.3)
    print("after B1_04 low+release:", regs(fw)); gs.show("  output", gs.measure())
    fw.cmd("R"); time.sleep(0.8)
    print("after rewrite:          ", regs(fw)); gs.show("  output", gs.measure())
    print("-- QTIMER clocks (AD_B0_03 low, tone -12 dBFS) --")
    ref = max(base[0][0], base[1][0])
    for p in PADS:
        k, name = p.split()
        cells = []
        for fi in range(1, 7):
            fw.cmd("T%s%d" % (k, fi)); time.sleep(0.25)
            m = gs.measure()
            lv = max(m[0][0], m[1][0])
            cells.append("%s %5.1f%s" % (FREQ[fi], lv, "*" if abs(lv - ref) > 6 else ""))
        fw.cmd("T%s0" % k); time.sleep(0.1)
        print("  %-9s %s" % (name, " | ".join(cells)), flush=True)
    gs.show("end", gs.measure())
    fw.cmd("t")

if __name__ == "__main__":
    main()
