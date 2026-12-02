# ToneX One NAM firmware

Custom firmware that turns an **IK Multimedia ToneX One** into a
[Neural Amp Modeler](https://github.com/sdatkinson/neural-amp-modeler) (NAM) pedal. The stock
ToneX firmware stays on the pedal and is one gesture away.

**Not affiliated with, endorsed by, or supported by IK Multimedia.** ToneX and ToneX One are
trademarks of IK Multimedia. This repository contains no IK firmware, keys or app files.

**At your own risk.** Installing writes to your pedal's flash and can void your warranty. The
design goal is that nothing here can brick the pedal (see Recovery), but there is no guarantee.

## What it does

**NAM on the pedal**
- Runs NAM **A2-Lite** captures at 48 kHz:
  - one amp (mono), or
  - two amps: A, B, or stereo with A left and B right.
- Matches desktop NAM (A2-Lite) to −126…−132 dB, i.e. numerically the same sound.
  See [docs/NAM_CONFORMANCE.md](docs/NAM_CONFORMANCE.md).
- Powers up into your amps and settings with no computer attached.

**Effects** (our own, all optional and off by default)
- Noise gate and compressor before the amp.
- After the amp, stereo reverb: a modulated **hall** with separate low decay, or a **spring**.
- See [docs/EFFECTS.md](docs/EFFECTS.md).

**On the pedal**
- Knobs: volume, drive, bass and treble. Per-amp edit layers with knob pickup.
- Footswitch: A / B / stereo.
- ALT + tap: bypass.
- ALT + footswitch held 2 s: save settings.
- ALT held 3 s: freeze the knobs.
- Footswitch held 5 s: ToneX.
- Cheatsheet: [docs/GESTURES.md](docs/GESTURES.md).

**Desktop editor** (`deskkit/nam_app.py`, a small local web app)
- Live edits of every parameter.
- Instant saves to the pedal, with no reflashing.
- Capture library and **Save amps to pedal**.
- See [docs/EDITOR.md](docs/EDITOR.md).

Not supported:
- Other NAM architectures: standard WaveNet and A2-Full are too heavy for the pedal's 600 MHz Cortex-M7.
- IR loading.
- IK's own effects.

## Hardware and firmware
- ToneX One only (NXP i.MX RT1062, 16 MB QSPI flash, AKM AK4619 codec).
- Developed against IK app firmware `TODO: version` (`ik202-fw-application_encrypted.bin`).
  An IK firmware update rewrites the boot header. The pedal then boots ToneX only until you
  reinstall; nothing breaks.
- A computer with USB (Windows, macOS or Linux) and Python 3.10+ (`pip install spsdk pyserial`).

## Install (summary)
Full procedure and the safety gates behind it: [docs/FLASH_INSTALL_PLAN.md](docs/FLASH_INSTALL_PLAN.md).

1. **Back up your pedal's whole flash first**, with the read-only tool:
   `python deskkit/flash_readonly.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --out dump.bin`.
   Keep that 16 MB file.
2. **Try it from RAM first:** `python deskkit/desk_load.py --elf passthrough-a2runtime.elf`.
   It runs NAM without touching flash; unplugging returns to stock.
3. **Install:** `deskkit/flash_install.py` writes only the boot selector sector, the NAM image
   slot and the capture bank. These ranges are whitelisted, read back and compared. IK's code
   and data areas are never written.
4. **Add captures:** load them in the app and press **Save amps to pedal**.

## Undo
- **ToneX for one session:** "Back to ToneX" in the app, or hold the footswitch 5 s.
- **ToneX as the default again:** `flash_install.py --boot-sector boot-sector-nam-tonex-default.bin`.
- **Stock boot header:** `flash_install.py --restore-stock`. The installer never writes IK's
  code or data, so this returns the pedal to stock behaviour. The unused NAM slots and bank
  stay in otherwise-free flash.
- TODO: a verified full-flash restore from the backup. The old `tools/restore_flash.sh` is
  superseded and has never been run.

## Recovery
- Hold the footswitch while plugging in USB. The chip's ROM loader starts (USB `1fc9:0135`)
  whatever is in flash, so the install and restore tools can always reach the flash.
- Secure boot is off on this pedal (checked read-only through the ROM), which is what makes
  all of this possible.
- The firmware never programs fuses.

## Building
- Toolchain: arm-none-eabi-gcc and TinyUSB (fetched, plus `fw/patches/tinyusb-local.patch`).
  See [fw/BUILD.md](fw/BUILD.md).
- Build: `python3 tools/build_audio.py --dsp-a2 --output X.elf`.
- Builds are reproducible: the same sources give the same image hash.
- Host tests: `python3 -m unittest discover -s tools/tests -p 'test_*.py'`.

## How it was done
- [FINDINGS.md](FINDINGS.md) is the full reverse-engineering log:
  - finding the codec bus from the stock pin configuration;
  - the analog rail enable;
  - the audio format;
  - the flash layout;
  - the boot selector.
- [docs/OPTIMIZATION.md](docs/OPTIMIZATION.md) covers the NAM kernel work on the Cortex-M7.
- [docs/RESEARCH_INDEX.md](docs/RESEARCH_INDEX.md) is the research index.

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md): the safety rules for flash-writing code, the determinism
rules for audio, and how to report hardware testing. CI builds the firmware and runs the host tests on every PR.

## License
MIT ([LICENSE](LICENSE)). NAM reference code attribution: [fw/dsp/NOTICE.md](fw/dsp/NOTICE.md).
