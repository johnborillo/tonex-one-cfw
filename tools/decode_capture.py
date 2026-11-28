#!/usr/bin/env python3
"""Split a USB capture (Wireshark/USBPcap .pcapng from Windows, or usbmon from Linux)
into per-device/per-endpoint byte streams, and decode ToneX HDLC frames.

Usage: decode_capture.py <capture.pcapng> <out_dir>

Writes:
  out_dir/dev<addr>_ep<0xNN>.bin   raw concatenated payload per endpoint (bulk/interrupt/control data)
  out_dir/dev<addr>_ep<0xNN>.log   one line per transfer: frame#, time, length, first bytes
  out_dir/frames_<addr>_<ep>/NNNN.bin  deframed HDLC messages (CDC control traffic)
  out_dir/summary.txt
"""
import os, subprocess, sys
from collections import defaultdict

FIELDS = ["frame.number", "frame.time_relative", "usb.device_address", "usb.endpoint_address",
          "usb.transfer_type", "usb.capdata", "usb.data_fragment", "usbcom.data.out_payload",
          "usbcom.data.in_payload", "data.data"]

def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return (~crc) & 0xFFFF

def deframe(raw):
    frames, cur, esc, inside = [], bytearray(), False, False
    for b in raw:
        if b == 0x7E:
            if inside and cur:
                frames.append(bytes(cur)); cur = bytearray()
            inside = True; continue
        if not inside: continue
        if esc: cur.append(b ^ 0x20); esc = False
        elif b == 0x7D: esc = True
        else: cur.append(b)
    return frames

def main(cap, out):
    os.makedirs(out, exist_ok=True)
    cmd = ["tshark", "-r", cap, "-T", "fields", "-E", "separator=\t", "-E", "occurrence=f"]
    for f in FIELDS: cmd += ["-e", f]
    rows = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.splitlines()
    streams, logs = defaultdict(bytearray), defaultdict(list)
    for line in rows:
        p = (line.split("\t") + [""] * len(FIELDS))[:len(FIELDS)]
        num, t, dev, ep, ttype, capdata, frag, cout, cin, dd = p
        data = (capdata or frag or cout or cin or dd).replace(":", "")
        if not data or not ep: continue
        b = bytes.fromhex(data)
        key = (dev, int(ep, 0))
        streams[key] += b
        logs[key].append(f"{num}\t{t}\t{len(b)}\t{b[:32].hex(' ')}")
    summ = []
    for (dev, ep), data in sorted(streams.items()):
        name = f"dev{dev}_ep0x{ep:02x}"
        open(os.path.join(out, name + ".bin"), "wb").write(data)
        open(os.path.join(out, name + ".log"), "w").write("\n".join(logs[(dev, ep)]) + "\n")
        fr = deframe(data) if data.count(0x7E) >= 2 else []
        good = 0
        if fr:
            d = os.path.join(out, f"frames_{dev}_0x{ep:02x}"); os.makedirs(d, exist_ok=True)
            for i, f in enumerate(fr):
                ok = len(f) > 2 and crc16(f[:-2]) == (f[-2] | f[-1] << 8)
                good += ok
                open(os.path.join(d, f"{i:05d}{'' if ok else '_badcrc'}.bin"), "wb").write(f[:-2] if ok else f)
        summ.append(f"{name}: {len(data)} bytes in {len(logs[(dev, ep)])} transfers, "
                    f"{len(fr)} HDLC frames ({good} CRC ok)")
    open(os.path.join(out, "summary.txt"), "w").write("\n".join(summ) + "\n")
    print("\n".join(summ))

if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
