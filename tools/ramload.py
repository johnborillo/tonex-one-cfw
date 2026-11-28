#!/usr/bin/env python3
"""Load a DTCM-linked ELF into the ToneX One's RAM over SDP and jump to it.
Non-destructive: nothing is written to flash. Extracts the PT_LOAD segment at
0x20000000, builds an IVT at free DTCM 0x2001D000, and jumps. Requires the pedal
reachable (normal 1963:00d1 -> auto-flipped to SDP, or already in SDP 1fc9:0135).

Usage: ramload.py <elf> [--no-enter]
"""
import struct, sys, os, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SDP = os.path.join(ROOT, ".venv/bin/sdphost")

def sh(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout

def have(idp):
    return idp in sh("lsusb")

def main():
    elf = sys.argv[1]
    enter = "--no-enter" not in sys.argv
    tmp = "/tmp/claude-0"; os.makedirs(tmp, exist_ok=True)
    data = open(elf, "rb").read()
    e_entry = struct.unpack("<I", data[0x18:0x1c])[0]
    phoff = struct.unpack("<I", data[0x1c:0x20])[0]
    phes = struct.unpack("<H", data[0x2a:0x2c])[0]
    phn = struct.unpack("<H", data[0x2c:0x2e])[0]
    seg = None
    for i in range(phn):
        ph = data[phoff + i*phes: phoff + (i+1)*phes]
        t, off, va, pa, fsz, msz = struct.unpack("<IIIIII", ph[:24])
        if t == 1 and va == 0x20000000:
            seg = (off, fsz, msz)
    if not seg:
        sys.exit("no DTCM (0x20000000) LOAD segment in ELF")
    off, fsz, msz = seg
    blob = os.path.join(tmp, "ramload_fw.bin")
    open(blob, "wb").write(data[off:off+fsz])
    ivt = struct.pack("<8I", 0x412000d1, e_entry, 0, 0, 0x2001D020, 0x2001D000, 0, 0)
    ivt += struct.pack("<3I", 0x20000000, (msz + 0xf) & ~0xf, 0)
    ivtf = os.path.join(tmp, "ramload_ivt.bin")
    open(ivtf, "wb").write(ivt)

    if enter and have("1963:00d1"):
        subprocess.run([sys.executable, "-I", os.path.join(HERE, "enter_sdp.py")],
                       capture_output=True)
    for _ in range(20):
        if have("1fc9:0135"):
            break
        time.sleep(0.5)
    if not have("1fc9:0135"):
        sys.exit("SDP ROM (1fc9:0135) not present")
    u = ["-u", "0x1fc9,0x0135", "--"]
    print("entry=0x%08x filesz=0x%x memsz=0x%x" % (e_entry, fsz, msz))
    print(sh(SDP, *u, "write-file", "0x20000000", blob).strip().splitlines()[-1])
    print(sh(SDP, *u, "write-file", "0x2001D000", ivtf).strip().splitlines()[-1])
    print(sh(SDP, *u, "jump-address", "0x2001D000").strip().splitlines()[-1])

if __name__ == "__main__":
    main()
