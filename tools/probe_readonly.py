#!/usr/bin/env python3
"""Read-only ToneX One probe: sends HELLO and REQUEST_STATE only."""
import os, sys, termios, time, select

DEV = "/dev/ttyACM0"

def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return (~crc) & 0xFFFF

def stuff(bs):
    out = bytearray()
    for b in bs:
        if b in (0x7E, 0x7D):
            out += bytes([0x7D, b ^ 0x20])
        else:
            out.append(b)
    return out

def frame(payload):
    c = crc16(payload)
    return bytes([0x7E]) + stuff(payload + bytes([c & 0xFF, c >> 8])) + bytes([0x7E])

def unframe(raw):
    frames, cur, esc, inside = [], bytearray(), False, False
    for b in raw:
        if b == 0x7E:
            if inside and cur:
                frames.append(bytes(cur))
                cur = bytearray()
            inside = True
            continue
        if not inside:
            continue
        if esc:
            cur.append(b ^ 0x20); esc = False
        elif b == 0x7D:
            esc = True
        else:
            cur.append(b)
    return frames

HELLO = bytes([0xb9,0x03,0x00,0x82,0x04,0x00,0x80,0x0b,0x01,0xb9,0x02,0x02,0x0b])
REQ_STATE = bytes([0xb9,0x03,0x00,0x82,0x06,0x00,0x80,0x0b,0x03,0xb9,0x02,0x81,0x06,0x03,0x0b])

def main():
    fd = os.open(DEV, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0; attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] = 0
    attrs[4] = attrs[5] = termios.B115200
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    termios.tcflush(fd, termios.TCIOFLUSH)

    def xfer(name, payload, wait=1.5):
        f = frame(payload)
        print(f"--> {name}: {f.hex(' ')}")
        os.write(fd, f)
        buf = bytearray(); end = time.time() + wait
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                try: buf += os.read(fd, 65536)
                except BlockingIOError: pass
                end = max(end, time.time() + 0.3)
        print(f"<-- {len(buf)} raw bytes")
        for i, fr in enumerate(unframe(buf)):
            body, crc = fr[:-2], fr[-2] | fr[-1] << 8
            ok = crc16(body) == crc
            print(f"  frame {i}: {len(body)} bytes, crc {'OK' if ok else 'BAD'}")
            open(f"{name}_{i}.bin", "wb").write(body)
            print("   " + body[:256].hex(' ') + (" ..." if len(body) > 256 else ""))

    xfer("hello", HELLO)
    xfer("state", REQ_STATE, wait=2.5)
    os.close(fd)

main()
