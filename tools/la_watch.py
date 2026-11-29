#!/usr/bin/env python3
"""Watch all 8 logic-analyzer channels in short chunks and report any channel that
moves (edges or held low). For checking wiring: touch a lead to GND and see which
channel reacts. Usage: la_watch.py [total_seconds]"""
import subprocess, sys, time

total = float(sys.argv[1]) if len(sys.argv) > 1 else 180
end = time.time() + total
chs = ["D%d" % i for i in range(8)]
print("watching D0..D7 for %ds" % total, flush=True)
while time.time() < end:
    out = subprocess.run(["sigrok-cli", "-d", "fx2lafw", "--config", "samplerate=200k",
                          "--channels", ",".join(chs), "--time", "2s", "-O", "bits:width=0"],
                         capture_output=True, text=True).stdout
    st = {}
    for line in out.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1); k = k.strip(); v = v.replace(" ", "").strip()
        if k not in chs or not v or set(v) - set("01"):
            continue
        s = st.setdefault(k, [0, 0, None])          # lows, edges, prev
        s[0] += v.count("0")
        p = s[2]
        for c in v:
            if p is not None and c != p:
                s[1] += 1
            p = c
        s[2] = p
    moved = {k: s for k, s in st.items() if s[0] or s[1]}
    stamp = time.strftime("%H:%M:%S")
    if not st:
        print(stamp, "NO DATA (analyzer not found / capture failed)", flush=True); time.sleep(2)
    elif moved:
        print(stamp, "  ".join("%s: low=%d edges=%d" % (k, s[0], s[1]) for k, s in sorted(moved.items())), flush=True)
    else:
        print(stamp, "all high, no edges", flush=True)
