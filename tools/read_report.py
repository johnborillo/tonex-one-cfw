#!/usr/bin/env python3
"""Read one complete '=== ... === done ===' report from our RAM firmware over CDC."""
import glob, sys, time, serial
start = sys.argv[1].encode() if len(sys.argv) > 1 else b"=== "
buf = b""; t0 = time.time()
while time.time() - t0 < 420:
    for p in glob.glob("/dev/ttyACM*"):
        try:
            s = serial.Serial(p, 115200, timeout=1); s.dtr = True
            t1 = time.time()
            while time.time() - t1 < 5:
                buf += s.read(4096)
            s.close()
        except Exception:
            pass
    i = buf.find(start)
    j = buf.find(b"=== done ===", i) if i >= 0 else -1
    if i >= 0 and j > 0:
        print(buf[i:j + 12].decode(errors="replace")); sys.exit(0)
    time.sleep(1)
open("/tmp/claude-0/report_raw.bin", "wb").write(buf)
i = buf.find(start)
print("NO COMPLETE REPORT (%d bytes); first copy:" % len(buf))
print(buf[i:i + 6000].decode(errors="replace") if i >= 0 else buf[:3000].decode(errors="replace")); sys.exit(1)
