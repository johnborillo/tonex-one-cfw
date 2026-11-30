#!/usr/bin/env python3
"""ToneX One desk kit (macOS/Linux): load the test firmware into the pedal's RAM and set the test state.
Non-destructive: nothing is written to flash; unplug/replug the pedal to return to stock.
Needs:  python3 -m pip install --user spsdk pyserial
Usage:  python3 desk_load.py            (pedal on USB, running stock)"""
import os, shutil, struct, subprocess, sys, tempfile, time
import serial
from serial.tools import list_ports

HERE = os.path.dirname(os.path.abspath(__file__))
ELF = os.path.join(HERE, "passthrough.elf")
ENTER_SDP = bytes.fromhex("7eb90301820300800b01b901015e387e")     # IK's reboot-to-bootloader frame

def port_for(vid):
    for p in list_ports.comports():
        if p.vid == vid:
            return p.device
    return None

def sdphost():
    exe = shutil.which("sdphost")
    if exe:
        return [exe]
    return [sys.executable, "-m", "spsdk.apps.sdphost"]

def wait(cond, secs, what):
    t0 = time.time()
    while time.time() - t0 < secs:
        if cond():
            return True
        time.sleep(0.5)
    sys.exit("timed out waiting for " + what)

def sdp_present():
    r = subprocess.run(sdphost() + ["-u", "0x1fc9,0x0135", "--", "error-status"], capture_output=True, text=True)
    return r.returncode == 0

def main():
    data = open(ELF, "rb").read()
    entry = struct.unpack("<I", data[0x18:0x1c])[0]
    phoff, phes, phn = struct.unpack("<I", data[0x1c:0x20])[0], struct.unpack("<H", data[0x2a:0x2c])[0], struct.unpack("<H", data[0x2c:0x2e])[0]
    seg = None
    for i in range(phn):
        t, off, va, pa, fsz, msz = struct.unpack("<IIIIII", data[phoff + i*phes: phoff + i*phes + 24])
        if t == 1 and va == 0x20000000:
            seg = (off, fsz, msz)
    off, fsz, msz = seg
    tmp = tempfile.mkdtemp()
    blob, ivtf = os.path.join(tmp, "fw.bin"), os.path.join(tmp, "ivt.bin")
    open(blob, "wb").write(data[off:off + fsz])
    ivt = struct.pack("<8I", 0x412000d1, entry, 0, 0, 0x2001D020, 0x2001D000, 0, 0) + struct.pack("<3I", 0x20000000, (msz + 0xf) & ~0xf, 0)
    open(ivtf, "wb").write(ivt)

    if not sdp_present():
        p = port_for(0x1963)
        if not p:
            sys.exit("ToneX One (stock) not found on USB - plug it in and wait a few seconds")
        print("switching pedal to loader mode via", p)
        with serial.Serial(p, 115200, timeout=1) as s:
            s.write(ENTER_SDP); time.sleep(0.3)
        wait(sdp_present, 15, "NXP loader (1fc9:0135)")
    print("loading firmware into RAM ...")
    u = sdphost() + ["-u", "0x1fc9,0x0135", "--"]
    for cmd in (["write-file", "0x20000000", blob], ["write-file", "0x2001D000", ivtf], ["jump-address", "0x2001D000"]):
        r = subprocess.run(u + cmd, capture_output=True, text=True)
        print("  ", (r.stdout.strip().splitlines() or [r.stderr.strip()])[-1])
    wait(lambda: port_for(0xCAFE) is not None, 20, "test firmware (USB cafe:4007)")
    time.sleep(1.5)
    with serial.Serial(port_for(0xCAFE), 115200, timeout=0.3) as s:
        s.dtr = True
        for c in ("G094H", "L1", "P0"):              # codec PDN high, output enable low, both channels
            s.write(b"!" + c.encode()); time.sleep(0.25)
    print("test firmware running (same state as the server tests). Measure now.")
    print("To return to stock: unplug and replug the pedal.")

if __name__ == "__main__":
    main()
