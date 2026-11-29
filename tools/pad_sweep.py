#!/usr/bin/env python3
"""Drive every safe GPIO pad high then low (weak drive), one at a time, with AD_B0_03 held low and a
-12 dBFS tone playing, measuring the analog output on the server's Line In. Finds the pad(s) that
power the analog output stage. Excludes flash (AD_B1_08-15), SAI/MCLK, codec I2C, JTAG/SWO, UART."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopback as lb, gpio_sweep as gs

def name(idx):
    for lim, pf, base in ((42, "EMC_", 0), (58, "AD_B0_", 42), (74, "AD_B1_", 58), (90, "B0_", 74),
                          (106, "B1_", 90), (112, "SD_B0_", 106), (124, "SD_B1_", 112)):
        if idx < lim:
            return "%s%02d" % (pf, idx - base)

PADS = [41] + [42, 43, 44, 46, 47, 56, 57] + list(range(58, 66)) + [74] + list(range(76, 87)) + \
       list(range(92, 106)) + list(range(106, 112)) + list(range(112, 122))

def main():
    fw = lb.Fw()
    fw.cmd("L1"); fw.cmd("P0")
    for _ in range(6): fw.cmd("K")
    fw.cmd("k"); fw.cmd("k")
    if "tone=1" not in fw.status(): fw.cmd("t")
    time.sleep(0.5)
    base = gs.measure(); gs.show("baseline (AD_B0_03 low)", base)
    ref = max(base[0][0], base[1][0])
    for idx in PADS:
        res = {}
        for st in ("H", "L"):
            fw.cmd("G%03d%s" % (idx, st)); time.sleep(0.3)
            res[st] = gs.measure()
        fw.cmd("G%03dZ" % idx); time.sleep(0.15)
        lvl = {k: max(v[0][0], v[1][0]) for k, v in res.items()}
        flag = "  <<<" if max(abs(lvl["H"] - ref), abs(lvl["L"] - ref)) > 6 else ""
        print("  %-9s HIGH L %6.1f R %6.1f | LOW L %6.1f R %6.1f dBFS%s" % (
            name(idx), res["H"][0][0], res["H"][1][0], res["L"][0][0], res["L"][1][0], flag), flush=True)
    fw.cmd("t")

if __name__ == "__main__":
    main()
