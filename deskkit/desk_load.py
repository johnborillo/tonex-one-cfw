#!/usr/bin/env python3
"""ToneX One desk kit (Windows/macOS/Linux): load and verify clean audio in RAM.
Non-destructive: nothing is written to flash; unplug/replug the pedal to return to stock.
Needs:  python3 -m pip install --user spsdk pyserial
Usage:  python3 desk_load.py            load the passthrough test firmware (pedal on USB, running stock)
        python3 desk_load.py pinid      load pin-ID firmware and decode which chip pin a probed pad is
                                        (logic analyzer CH0 on the pad, GND to ground; needs sigrok-cli:
                                         PulseView.app from sigrok.org, or: brew install sigrok-cli)"""
import argparse, hashlib, os, re, shutil, struct, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
ELF = os.path.join(HERE, "passthrough.elf")
PINID_ELF = os.path.join(HERE, "pinid.elf")
ENTER_SDP = bytes.fromhex("7eb90301820300800b01b901015e387e")     # IK's reboot-to-bootloader frame
EXPECTED_CODEC = bytes.fromhex("37 fd 1c 00 22 22 30 30 30 30 22 00 00 00 18 ff 18 ff 04 05 0a")
FIRMWARE_ID = "clean-start-1"

def port_for(vid):
    from serial.tools import list_ports
    for p in list_ports.comports():
        if p.vid == vid:
            return p.device
    return None

def sdphost():
    """The installer exe carries its own spsdk (it runs `-m`); never a different one found on PATH."""
    exe = None if getattr(sys, "frozen", False) else shutil.which("sdphost")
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
    r = subprocess.run(sdphost() + ["-u", "0x1fc9,0x0135", "--", "error-status"], capture_output=True, text=True, timeout=10)
    return r.returncode == 0

def leave_cfw():
    """Our firmware (cafe:4007) -> stock ToneX. With the NAM boot sector installed a plain
    reset boots NAM again, so ask for 'ToneX next' (!sBTT, DSP images); '!q' is the fallback
    for images without it (they only ever run from RAM)."""
    import serial
    p = port_for(0xcafe)
    if not p:
        return
    with serial.Serial(p, 115200, timeout=0.2) as s:
        s.dtr = True
        s.write(b"!O0!sBTT")
    t0 = time.time()
    while time.time() - t0 < 3 and port_for(0xcafe):
        time.sleep(0.25)
    p = port_for(0xcafe)
    if p:
        with serial.Serial(p, 115200, timeout=0.2) as s:
            s.dtr = True
            s.write(b"!q")
    wait(lambda: port_for(0x1963) is not None, 20, "stock ToneX after leaving the CFW")

def extract_elf(data):
    if len(data) < 52 or data[:6] != b'\x7fELF\x01\x01':
        raise ValueError("Expected a little-endian 32-bit ELF")
    if struct.unpack_from('<H',data,18)[0] != 40:
        raise ValueError("Expected an ARM ELF for the Cortex-M pedal")
    entry = struct.unpack("<I", data[0x18:0x1c])[0]
    phoff, phes, phn = struct.unpack("<I", data[0x1c:0x20])[0], struct.unpack("<H", data[0x2a:0x2c])[0], struct.unpack("<H", data[0x2c:0x2e])[0]
    if phes < 32 or phoff + phes * phn > len(data):
        raise ValueError("Invalid ELF program headers")
    seg = None
    for i in range(phn):
        t, off, va, pa, fsz, msz = struct.unpack("<IIIIII", data[phoff + i*phes: phoff + i*phes + 24])
        if t == 1 and va == 0x20000000:
            if seg is not None:
                raise ValueError("Multiple DTCM load segments")
            seg = (off, fsz, msz)
    if seg is None:
        raise ValueError("No DTCM load segment")
    off, fsz, msz = seg
    if not (0 < fsz <= msz <= 0x1d000) or off + fsz > len(data):
        raise ValueError("Invalid DTCM segment or overlap with loader IVT")
    if not entry & 1 or not (0x20000000 <= (entry & ~1) < 0x20000000 + fsz):
        raise ValueError("Entry point is outside the loaded DTCM image")
    return entry, data[off:off + fsz], msz

def load(elf):
    import serial
    data = open(elf, "rb").read()
    entry, image, msz = extract_elf(data)  # validate before touching the pedal
    print("ELF SHA256", hashlib.sha256(data).hexdigest(), flush=True)
    leave_cfw()

    if not sdp_present():
        p = port_for(0x1963)
        if not p:
            sys.exit("ToneX One (stock) not found on USB - plug it in and wait a few seconds")
        print("switching pedal to loader mode via", p)
        with serial.Serial(p, 115200, timeout=1) as s:
            s.write(ENTER_SDP); time.sleep(0.3)
        wait(sdp_present, 15, "NXP loader (1fc9:0135)")
    print("loading firmware into RAM ...", flush=True)
    u = sdphost() + ["-u", "0x1fc9,0x0135", "--"]
    with tempfile.TemporaryDirectory(prefix="tonex-ram-") as tmp:
        blob, ivtf = os.path.join(tmp, "fw.bin"), os.path.join(tmp, "ivt.bin")
        with open(blob, "wb") as output:
            output.write(image)
        ivt = struct.pack("<8I", 0x412000d1, entry, 0, 0, 0x2001D020, 0x2001D000, 0, 0) + struct.pack("<3I", 0x20000000, (msz + 0xf) & ~0xf, 0)
        with open(ivtf, "wb") as output:
            output.write(ivt)
        for cmd in (["write-file", "0x20000000", blob], ["write-file", "0x2001D000", ivtf], ["jump-address", "0x2001D000"]):
            r = subprocess.run(u + cmd, capture_output=True, text=True, timeout=30)
            if r.returncode:
                raise RuntimeError("SDP failed: " + r.stdout + r.stderr)
            print("  ", (r.stdout.strip().splitlines() or [r.stderr.strip()])[-1], flush=True)

def read_for(s, seconds):
    result = bytearray()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result.extend(s.read(4096))
    return result.decode("ascii", errors="replace")

def verify_audio_report(report, enabled):
    status = re.findall(r"^\[a [^\r\n]+", report, re.M)
    audio = re.findall(r"^AUDIO [^\r\n]+", report, re.M)
    codecs = re.findall(r"^CODEC ((?:[0-9a-fA-F]{2} ?){21})", report, re.M)
    if not status or not audio or not codecs:
        raise ValueError("Missing audio state, firmware metadata, or codec readback")
    state, meta = status[-1], audio[-1]
    for token in ("4x32 sync=1slot FSE=0", "bcp=1", "txfse=0", "err rx=0 tx=0",
                  "out=" + ("ON" if enabled else "muted"), "route=1", "gain=-12dB",
                  "pat=1111", "tone=0"):
        if token not in state:
            raise ValueError("Unexpected audio state: " + state)
    if not re.search(r"fw=" + re.escape(FIRMWARE_ID) + r"\b ready=1 i2cerr=0\b", meta):
        raise ValueError("Audio initialization did not verify: " + meta)
    if bytes.fromhex(codecs[-1]) != EXPECTED_CODEC:
        raise ValueError("Codec differs from the clean board profile")
    memory = {int(a,16): int(v,16) for a,v in re.findall(r"MEM ([0-9a-fA-F]{8})=([0-9a-fA-F]{8})",report)}
    if memory.get(0x401b8000, 0) & 9 != 1 or memory.get(0x401b8004, 0) & 9 != 9:
        raise ValueError("Rail/output-enable GPIO readback differs from the clean profile")
    return state, meta

def verify_audio(s, enabled):
    s.write(b"!Q!M401b8000!M401b8004")
    report = read_for(s, 1.3)
    state, meta = verify_audio_report(report, enabled)
    print(report.strip(), flush=True)
    return state, meta

def sigrok():
    for c in (shutil.which("sigrok-cli"), "/Applications/PulseView.app/Contents/MacOS/sigrok-cli"):
        if c and os.path.exists(c):
            return c
    sys.exit("sigrok-cli not found: install PulseView.app (sigrok.org) or 'brew install sigrok-cli'")

def pinid():
    sc = sigrok()
    r = subprocess.run([sc, "--scan"], capture_output=True, text=True)
    if "fx2lafw" not in r.stdout:
        sys.exit("logic analyzer not found by sigrok-cli (plug it into this computer):\n" + r.stdout + r.stderr)
    load(PINID_ELF)
    print("\npin-ID firmware is running (~2 min, then the pedal returns to stock by itself).")
    print(">>> HOLD the CH0 probe on the test point NOW and keep it there. Capture starts in 3 s, lasts 15 s.")
    time.sleep(3)
    sr = os.path.join(HERE, "pinid_capture.sr")
    subprocess.run([sc, "-d", "fx2lafw", "--config", "samplerate=1m", "--channels", "D0", "--time", "15s", "-o", sr], check=True)
    print("capture done - you can let go.")
    r = subprocess.run([sc, "-i", sr, "-P", "uart:rx=D0:baudrate=9600", "-A", "uart=rx-data"], capture_output=True, text=True)
    txt = "".join(chr(int(t.split()[-1], 16)) for t in r.stdout.splitlines() if t.split() and len(t.split()[-1]) == 2)
    from collections import Counter
    names = Counter(l.strip() for l in txt.split("\n") if l.strip())
    if not names:
        print("RESULT: no pad name decoded - this point is not driven by a chip pin (or no contact).")
    else:
        for n, c in names.most_common(5):
            print("RESULT: %-10s seen %d times" % (n, c))
    print("(raw capture saved to", sr + ")")

def main():
    import serial
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("audio", "pinid"), default="audio")
    parser.add_argument("--elf", default=ELF)
    parser.add_argument("--muted", action="store_true", help="verify startup but leave sample output muted")
    args = parser.parse_args()
    if args.mode == "pinid":
        return pinid()
    load(args.elf)
    wait(lambda: port_for(0xCAFE) is not None, 20, "test firmware (USB cafe:4007)")
    time.sleep(1.5)
    with serial.Serial(port_for(0xCAFE), 115200, timeout=0.3) as s:
        s.dtr = True
        read_for(s, 0.6)
        try:
            verify_audio(s, False) # do not unmute an old, incomplete, or failed image
            if not args.muted:
                s.write(b"!O1")
                verify_audio(s, True)
        except Exception:
            s.write(b"!O0")
            raise
    print("Clean audio verified; " + ("output remains muted." if args.muted else "stereo passthrough enabled."))
    print("To return to stock: unplug and replug the pedal.")

if __name__ == "__main__":
    main()
