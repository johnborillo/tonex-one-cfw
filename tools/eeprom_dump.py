#!/usr/bin/env python3
"""Read the 0x53 EEPROM address window twice using the RAM probe's !h command.

No device-memory writes: the firmware sends only a 16-bit read pointer and a
repeated START/read. The physical EEPROM capacity/model is not assumed. This
backs up the 64 KiB window accessible at this one observed I2C address only.
Requires pyserial and the diagnostic firmware with eeprom_readonly.h support.
The command mutes sample output; restore the documented audio state afterward.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import zlib

WINDOW = 65536
CHUNK = 64
# Each pedal's EEPROM boot record is unit-specific. Pass the bytes you captured independently
# (e.g. from a logic-analyzer capture of stock boot) with --expect-prefix to cross-check the dump.


def read_image(lines, progress=None):
    """Reject partial, misordered, duplicated, damaged, or unexpected dumps."""
    image = bytearray()
    begun = False
    for raw in lines:
        line = raw.decode("ascii", errors="strict").strip()
        if line.startswith("EEPROM_ERROR"):
            raise ValueError(line)
        if line.startswith("EEPROM_BEGIN"):
            if begun or line != "EEPROM_BEGIN 53 0000 10000 0040":
                raise ValueError("Unexpected or repeated EEPROM header")
            begun = True
        elif line.startswith("EEPROM_END"):
            if not begun or len(image) != WINDOW:
                raise ValueError(f"Incomplete image: {len(image)}/{WINDOW} bytes")
            parts = line.split()
            if len(parts) != 3 or int(parts[1], 16) != WINDOW:
                raise ValueError("Unexpected EEPROM trailer")
            if zlib.crc32(image) != int(parts[2], 16):
                raise ValueError("EEPROM CRC32 mismatch")
            return bytes(image)
        elif line.startswith("EEPROM "):
            if not begun:
                raise ValueError("EEPROM row before header")
            match = re.fullmatch(r"EEPROM ([0-9a-fA-F]{4}) ([0-9a-fA-F]{128})", line)
            if not match or int(match[1], 16) != len(image) or len(image) >= WINDOW:
                raise ValueError(f"Invalid or out-of-order row at {len(image):04x}")
            image.extend(bytes.fromhex(match[2]))
            if progress and len(image) % 8192 == 0:
                progress(len(image))
    raise ValueError(f"Missing EEPROM_END: {len(image)}/{WINDOW} bytes")


def serial_lines(port, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        line = port.readline()
        if line:
            yield line


def repeated_periods(image):
    # An observed repetition is evidence of address aliasing, not chip ID proof.
    return [size for size in (4096, 8192, 16384, 32768)
            if image == image[:size] * (len(image) // size)]


def main():
    import serial
    from serial.tools import list_ports

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="CFW CDC port; otherwise detect VID cafe/PID 4007")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expect-prefix", type=bytes.fromhex, default=b"",
                        help="hex bytes the dump must start with (your own unit's boot record)")
    parser.add_argument("--timeout", type=float, default=180,
                        help="maximum seconds for each complete pass")
    args = parser.parse_args()
    device = args.port or next((p.device for p in list_ports.comports()
                               if p.vid == 0xcafe and p.pid == 0x4007), None)
    if not device:
        parser.error("RAM diagnostic firmware not found")
    if args.output_dir.exists() and any(args.output_dir.iterdir()):
        parser.error("Choose a new or empty output directory; backups are never overwritten")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    images = []
    with serial.Serial(device, 115200, timeout=0.2) as port:
        port.dtr = True
        # Consume status before the first command. The diagnostic itself mutes.
        for _ in serial_lines(port, 0.8):
            pass
        for number in (1, 2):
            port.write(b"!h")
            image = read_image(
                serial_lines(port, args.timeout),
                lambda count: print(f"Pass {number}: {count}/{WINDOW} bytes", flush=True),
            )
            if not image.startswith(args.expect_prefix):
                raise ValueError("Read does not match the --expect-prefix bytes")
            target = args.output_dir / f"eeprom-53-window-pass{number}.bin"
            with target.open("xb") as output:
                output.write(image)
            images.append(image)
            print(f"Pass {number} SHA256 {hashlib.sha256(image).hexdigest()}", flush=True)
    if images[0] != images[1]:
        raise ValueError("The two complete reads differ; backups retained but NOT verified")
    image = images[0]
    manifest = {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "i2c_address_7bit": "0x53",
        "word_address_bits": 16,
        "address_range": "0x0000-0xffff",
        "bytes_per_pass": len(image),
        "passes": 2,
        "identical": True,
        "sha256": hashlib.sha256(image).hexdigest(),
        "crc32": f"{zlib.crc32(image):08x}",
        "stock_boot_prefix_matches": True,
        "observed_repeat_periods_bytes": repeated_periods(image),
        "physical_model_and_capacity": "unconfirmed",
        "scope": "64 KiB address window at 0x53; no unobserved I2C banks read",
        "device_memory_writes": False,
        "files": [f"eeprom-53-window-pass{n}.bin" for n in (1, 2)],
    }
    with (args.output_dir / "manifest.json").open("x") as output:
        json.dump(manifest, output, indent=2)
        output.write("\n")
    print(json.dumps(manifest, indent=2), flush=True)


if __name__ == "__main__":
    main()
