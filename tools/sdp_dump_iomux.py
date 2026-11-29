#!/usr/bin/env python3
"""READ-ONLY: dump IOMUXC pad mux/config + GPIO direction/data registers over SDP
READ_REGISTER while the pedal sits in NXP ROM mode (1fc9:0135). If the stock firmware
entered the ROM without a full reset, this is the stock firmware's live pin setup.
No writes of any kind."""
import struct, sys, usb.core

VID, PID = 0x1fc9, 0x0135

def open_dev():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        sys.exit("NXP ROM 1fc9:0135 not found (enter SDP first)")
    for cfg in dev:
        for intf in cfg:
            try:
                if dev.is_kernel_driver_active(intf.bInterfaceNumber):
                    dev.detach_kernel_driver(intf.bInterfaceNumber)
            except Exception:
                pass
    dev.set_configuration()
    return dev

def rd32(dev, addr):
    cmd = struct.pack(">H", 0x0101) + struct.pack(">I", addr) + bytes([0x20]) + \
          struct.pack(">I", 4) + struct.pack(">I", 0) + b"\x00"
    dev.ctrl_transfer(0x21, 0x09, 0x0201, 0, bytes([1]) + cmd)
    val = None
    for _ in range(4):
        try:
            r = bytes(dev.read(0x81, 1024, timeout=1000))
        except usb.core.USBError:
            break
        if r and r[0] == 4 and len(r) >= 5:
            val = struct.unpack("<I", r[1:5])[0]
            break
    return val

def pad_name(idx):
    for lim, pf, base in ((42, "EMC_", 0), (58, "AD_B0_", 42), (74, "AD_B1_", 58), (90, "B0_", 74),
                          (106, "B1_", 90), (112, "SD_B0_", 106), (124, "SD_B1_", 112)):
        if idx < lim:
            return "%s%02d" % (pf, idx - base)
    return "idx%d" % idx

def main():
    dev = open_dev()
    rows = []
    first = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    for idx in range(first, 124):
        mux = rd32(dev, 0x401F8014 + 4 * idx)
        print("%-9s mux=%s" % (pad_name(idx), "%08x" % mux if mux is not None else "????????"), flush=True)
        rows.append((idx, mux, None))
    gp = {}
    for name, base in (("GPIO1", 0x401B8000), ("GPIO2", 0x401BC000), ("GPIO3", 0x401C0000), ("GPIO4", 0x401C4000)):
        gp[name] = (rd32(dev, base + 0x0), rd32(dev, base + 0x4), rd32(dev, base + 0x8))  # DR, GDIR, PSR
    out = []
    from collections import Counter
    c = Counter(m for _, m, _ in rows if m is not None)
    out.append("mux value histogram: " + ", ".join("ALT%d(SION=%d) x%d" % (m & 7, (m >> 4) & 1, n) for m, n in c.most_common()))
    for idx, mux, pad in rows:
        out.append("%-9s mux=%s pad=%s" % (pad_name(idx), "%08x" % mux if mux is not None else "????????",
                                            "%08x" % pad if pad is not None else "????????"))
    for k, (dr, gd, psr) in gp.items():
        out.append("%s DR=%08x GDIR=%08x PSR=%08x" % (k, dr or 0, gd or 0, psr or 0))
    print("\n".join(out))

if __name__ == "__main__":
    main()
