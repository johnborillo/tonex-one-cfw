#!/usr/bin/env python3
"""Read-only i.MX SDP client: read OCOTP fuse shadow registers from the ToneX One
while it is in NXP ROM download mode (1fc9:0135). Uses SDP READ_REGISTER only.
No writes, no fuse programming, no flash access."""
import sys, struct, usb.core, usb.util

VID, PID = 0x1fc9, 0x0135
READ_REGISTER = 0x0101

# i.MX RT1060 OCOTP shadow-register map (base 0x401F4000)
REGS = [
    ("LOCK  ", 0x401F4400), ("CFG0/UID_L", 0x401F4410), ("CFG1/UID_H", 0x401F4420),
    ("CFG2  ", 0x401F4430), ("CFG3  ", 0x401F4440), ("CFG4  ", 0x401F4450),
    ("CFG5/SEC_CONFIG", 0x401F4460), ("CFG6  ", 0x401F4470),
    ("SRK0  ", 0x401F4580), ("SRK1  ", 0x401F4590), ("SRK2  ", 0x401F45A0),
    ("SRK3  ", 0x401F45B0), ("SRK4  ", 0x401F45C0), ("SRK5  ", 0x401F45D0),
    ("SRK6  ", 0x401F45E0), ("SRK7  ", 0x401F45F0),
]

def sdp_cmd(cmd, addr, fmt, count, data=0):
    return struct.pack(">HIBIBB", cmd, addr, fmt, count, 0, 0)[:16] if False else \
           struct.pack(">H", cmd) + struct.pack(">I", addr) + bytes([fmt]) + \
           struct.pack(">I", count) + struct.pack(">I", data) + b"\x00"

def main():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        sys.exit("ERROR: NXP ROM 1fc9:0135 not found. Is the pedal in SDP mode?")
    # detach kernel hid driver if present
    for cfg in dev:
        for intf in cfg:
            n = intf.bInterfaceNumber
            try:
                if dev.is_kernel_driver_active(n):
                    dev.detach_kernel_driver(n)
            except Exception:
                pass
    dev.set_configuration()
    hab_word = None
    results = {}
    for name, addr in REGS:
        cmd = sdp_cmd(READ_REGISTER, addr, 0x20, 4)
        report = bytes([1]) + cmd            # HID report ID 1 + 16-byte SDP command
        # SET_REPORT (class, interface): bmRequestType=0x21, bRequest=0x09, wValue=0x0201
        dev.ctrl_transfer(0x21, 0x09, 0x0201, 0, report)
        # responses arrive on interrupt IN 0x81: report 3 (HAB status), report 4 (data)
        hab, val = None, None
        for _ in range(4):
            try:
                r = bytes(dev.read(0x81, 1024, timeout=1000))
            except usb.core.USBError:
                break
            if not r:
                continue
            if r[0] == 3 and len(r) >= 5:
                hab = struct.unpack(">I", r[1:5])[0]
            elif r[0] == 4 and len(r) >= 5:
                val = struct.unpack("<I", r[1:5])[0]
            if hab is not None and val is not None:
                break
        if hab_word is None and hab is not None:
            hab_word = hab
        results[name] = val
        print(f"  {name:16s} @0x{addr:08x} = " + ("0x%08x" % val if val is not None else "??"))

    print("\n--- interpretation ---")
    print(f"SDP HAB status word (raw): 0x{hab_word:08x}" if hab_word else "no HAB word")
    srk = [results.get(f"SRK{i}  ") for i in range(8)]
    srk_all_zero = all((v == 0 or v is None) for v in srk)
    uid = (results.get("CFG0/UID_L"), results.get("CFG1/UID_H"))
    print(f"Chip UNIQUE_ID: {uid[0]:#010x}{uid[1]:08x}" if all(u is not None for u in uid) else "UID: n/a")
    cfg5 = results.get("CFG5/SEC_CONFIG")
    if cfg5 is not None:
        print(f"CFG5 (holds SEC_CONFIG): 0x{cfg5:08x}  bit1(SEC_CONFIG closed?)={ (cfg5>>1)&1 }")
    print(f"SRK_HASH fuses all zero: {srk_all_zero}")
    print()
    if srk_all_zero:
        print(">>> No Super Root Key is burned. HAB secure boot CANNOT be enforced.")
        print(">>> SECURE BOOT IS OFF (chip is HAB-open). Unsigned firmware will boot.")
    else:
        print(">>> SRK fuses ARE programmed. Secure boot may be enforced; check SEC_CONFIG bit.")

if __name__ == "__main__":
    main()
