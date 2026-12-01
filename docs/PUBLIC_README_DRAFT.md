# ToneX One NAM firmware (draft public README)

> Draft written 2026-12-01 for review. When you decide to publish, this replaces README.md
> (the current README is the research log's front page). See PUBLISHING_CHECKLIST.md first.

Custom firmware that turns an **IK Multimedia ToneX One** into a
[Neural Amp Modeler](https://github.com/sdatkinson/neural-amp-modeler) (NAM) pedal, while
keeping the stock ToneX firmware on the pedal and one gesture away.

**Not affiliated with, endorsed by, or supported by IK Multimedia.** ToneX and ToneX One are
trademarks of IK Multimedia. This repository contains no IK firmware, keys or app files.

**At your own risk.** This writes to your pedal's flash and can void your warranty. The design
goal is that nothing here can brick the pedal (see Recovery), but no guarantee is given.

## What it does
- Runs NAM **A2-Lite** captures at 48 kHz: one amp (mono), or two amps (stereo / A-B).
- The pedal powers up into your amps with no computer attached.
- Pedal controls: big knob = volume, small knobs = drive / bass / treble; footswitch tap =
  cycle A / B / stereo; ALT + tap = bypass; ALT tap = per-amp edit layers (level, drive, bass,
  treble) with knob pickup; ALT held 3 s = freeze the knobs; footswitch held 5 s = ToneX.
- A small local web app (`deskkit/nam_app.py`) to add, rename, remove and assign captures,
  set levels and save them to the pedal.
- Stock ToneX stays installed: "Back to ToneX" in the app or the 5 s hold starts it for a session.

Not supported: other NAM architectures (standard WaveNet and A2-Full are too heavy for the
pedal's 600 MHz Cortex-M7), IR loading, IK's own effects.

## Hardware and firmware
- ToneX One only (NXP i.MX RT1062, 16 MB QSPI flash, AKM AK4619 codec).
- Developed against IK app firmware `TODO: version` (`ik202-fw-application_encrypted.bin`).
  An IK firmware update rewrites the boot header: the pedal then boots ToneX only until
  you reinstall (nothing breaks).
- A computer with USB (Windows, macOS or Linux) and Python 3.10+ (`pip install spsdk pyserial`).

## Install (summary)
Full procedure and the safety gates behind it: [FLASH_INSTALL_PLAN.md](FLASH_INSTALL_PLAN.md).
1. **Back up your pedal's whole flash first**: `python deskkit/flash_readonly.py --flashloader
   imxrt106x-flashloader.bin --fcfb fcfb.bin --out dump.bin` (read-only). Keep that 16 MB file.
2. Try it from RAM first: `python deskkit/desk_load.py --elf passthrough-a2runtime.elf`
   runs NAM without touching flash; unplugging returns to stock.
3. Install: `deskkit/flash_install.py` writes only the boot selector sector, the NAM image slot
   and the capture bank (whitelisted ranges, read back and compared). IK's code and data
   areas are never written.
4. Load captures in the app and press **Save amps to pedal**.

## Undo
- ToneX for one session: app "Back to ToneX", or hold the footswitch 5 s.
- ToneX as the default again: `flash_install.py --boot-sector boot-sector-nam-tonex-default.bin`.
- Stock boot header: `flash_install.py --restore-stock`. Because the installer never writes
  IK's code or data, this returns the pedal to stock behaviour (the unused NAM slots and
  bank stay in otherwise-free flash).
- TODO before publishing: a verified full-flash restore from the backup (the old
  `tools/restore_flash.sh` is marked superseded and has never been run).

## Recovery
Hold the footswitch while plugging in USB: the chip's ROM loader starts (USB `1fc9:0135`)
whatever is in flash, so the install and restore tools can always reach the flash. Secure boot is off on this
pedal (checked read-only via the ROM), which is what makes all of this possible; the firmware
never programs fuses.

## Building
See [fw/BUILD.md](../fw/BUILD.md): arm-none-eabi-gcc, TinyUSB (fetched, plus
`fw/patches/tinyusb-local.patch`), then `python3 tools/build_audio.py --dsp-a2 --output X.elf`.
Builds are reproducible (same sources → same image hash). Host tests:
`python3 -m unittest discover -s tools/tests`.

## How it was done
[FINDINGS.md](../FINDINGS.md) is the full reverse-engineering log: finding the codec bus from
the stock pin configuration, the analog rail enable, audio format, the flash layout, the boot
selector, and the NAM kernel optimisation for the Cortex-M7.

## License
MIT ([LICENSE](../LICENSE)). NAM reference code attribution: [fw/dsp/NOTICE.md](../fw/dsp/NOTICE.md).
