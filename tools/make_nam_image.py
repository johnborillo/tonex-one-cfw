#!/usr/bin/env python3
"""Pack a RAM firmware ELF (DTCM image) into a NAM flash slot image for the boot selector.

Header (32 bytes, little-endian): magic "NAMI", version 1, load address 0x20000000,
payload length, payload CRC-32, flags 0, build id (sha256[:4] of the payload), header CRC-32.
The payload is the exact DTCM image desk_load.py would write over USB.

  python tools/make_nam_image.py deskkit/passthrough-a2runtime.elf out.bin [--corrupt]
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deskkit'))
from desk_load import extract_elf   # noqa: E402
import sel_image                     # noqa: E402

SLOT_LEN, LOAD_ADDR = 0x20000, 0x20000000


def pack(elf_bytes):
    entry, image, _ = extract_elf(elf_bytes)
    if struct.unpack('<2I', image[:8])[1] != entry:
        raise SystemExit('vector table reset != ELF entry')
    img = sel_image.pack(image, SLOT_LEN, LOAD_ADDR)
    if not sel_image.image_valid(img, dict(load_addr=LOAD_ADDR, slot_len=SLOT_LEN)):
        raise SystemExit('packed image fails the selector checks')
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('elf', type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--corrupt', action='store_true', help='flip one payload byte (selector test)')
    a = ap.parse_args()
    img = bytearray(pack(a.elf.read_bytes()))
    if a.corrupt:
        img[32 + len(img) // 2] ^= 0x01
    a.out.write_bytes(img)
    print(f'{a.out}: {len(img)} bytes, sha256 {hashlib.sha256(img).hexdigest()}')


if __name__ == '__main__':
    main()
