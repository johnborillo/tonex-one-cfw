#!/usr/bin/env python3
"""Flip the ToneX One into NXP ROM serial-download (SDP) mode by replaying the
EXACT 'reboot to bootloader' frame the TONEX app sends (captured at t=44.16s).
This is reversible: a power cycle (unplug/replug) restores normal boot.
Writes nothing to flash."""
import glob, os, termios, time

def find_tonex_tty():
    """The pedal's CDC port (USB VID 1963); its ttyACM number varies between plugs."""
    for tty in sorted(glob.glob("/sys/class/tty/ttyACM*")):
        d = os.path.realpath(os.path.join(tty, "device"))
        for _ in range(4):
            d = os.path.dirname(d)
            try:
                if open(os.path.join(d, "idVendor")).read().strip() == "1963":
                    return "/dev/" + os.path.basename(tty)
            except OSError:
                pass
    return "/dev/ttyACM0"

DEV = find_tonex_tty()
# Framed, CRC-correct bytes copied verbatim from the update capture:
FRAME = bytes.fromhex("7e b9 03 01 82 03 00 80 0b 01 b9 01 01 5e 38 7e".replace(" ", ""))
fd = os.open(DEV, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
a = termios.tcgetattr(fd)
a[0] = 0; a[1] = 0; a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL; a[3] = 0
a[4] = a[5] = termios.B115200
termios.tcsetattr(fd, termios.TCSANOW, a); termios.tcflush(fd, termios.TCIOFLUSH)
print("sending reboot-to-bootloader:", FRAME.hex(" "))
os.write(fd, FRAME); time.sleep(0.3)
os.close(fd)
print("sent. pedal should drop off USB and reappear as NXP ROM 1fc9:0135 within ~1s.")
