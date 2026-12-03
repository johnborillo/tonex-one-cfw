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
- Powers up into your amps, cab IRs and settings with no computer attached.

**Effects** (our own, all optional and off by default)
- Noise gate and compressor before the amp.
- **10-band EQ** with low cut and high cut, placed before or after the amps.
- **Cab IRs**: one per amp, the full 1024 taps, with no added latency. Load a mono or stereo
  WAV at any sample rate; a stereo IR makes a single amp stereo.
- After the amp, stereo reverb: a modulated **hall** with separate low decay.
- See [docs/EFFECTS.md](docs/EFFECTS.md).

**On the pedal**
- Knobs: volume, drive, bass and treble. Per-amp edit layers with knob pickup.
- Footswitch: A / B / stereo.
- ALT + tap: bypass.
- ALT + footswitch held 2 s: save settings.
- ALT held 3 s: freeze the knobs.
- Footswitch held 5 s: ToneX.
- Cheatsheet: [docs/GESTURES.md](docs/GESTURES.md).

**Desktop apps** (both share one library of captures and IRs)
- **ToneX NAM** (`app/`, native Windows app): the signal chain as a pedalboard, an EQ with a live
  before/after spectrum streamed from the pedal, cab IR pickers with their frequency response,
  drag-and-drop library, and the pedal's own knobs live. No prebuilt download yet: build it from
  `app/` ([app/README.md](app/README.md)).
- **Python editor** (`deskkit/nam_app.py`, a small local web app, any OS): the same live editing,
  plus **Start NAM** for test runs from RAM. See [docs/EDITOR.md](docs/EDITOR.md) and
  [docs/NAM_APP.md](docs/NAM_APP.md).
- Both: live edits of every parameter, instant **Save settings** (no reflashing), and **Save amps
  to pedal**, which stores captures, cab IRs and settings in flash (about 3 minutes).

![The native app's Rig page: the signal chain from input through gate, compressor, amps A and B with
their cabs, EQ and reverb to the output, with amp A and B's settings below](docs/app/rig.png)

| EQ with the pedal's live spectrum | Library of captures and cab IRs | Pedal page |
|---|---|---|
| ![EQ page](docs/app/eq.png) | ![Library page](docs/app/library.png) | ![Pedal page](docs/app/pedal.png) |

*Screenshots use the app's built-in demo pedal (`app/ui/js/mock.js`), so the names and numbers are
examples.*

Not supported:
- Other NAM architectures: standard WaveNet and A2-Full are too heavy for the pedal's 600 MHz Cortex-M7.
- Delay (not yet).
- IK's own effects.

## Hardware and firmware
- ToneX One only (NXP i.MX RT1062, 16 MB QSPI flash, AKM AK4619 codec).
- Developed against IK app firmware `TODO: version` (`ik202-fw-application_encrypted.bin`).
  An IK firmware update rewrites the boot header. The pedal then boots ToneX only until you
  reinstall; nothing breaks.
- A computer with USB (Windows, macOS or Linux) and Python 3.10+ (`pip install spsdk pyserial`).
  The native app is Windows 10/11 only; the Python tools and editor run anywhere.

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
4. **Add captures and cab IRs:** load them in either app and press **Save amps to pedal**.

## Undo
- **ToneX for one session:** "Switch to ToneX" in the native app (Pedal page), "Back to ToneX"
  in the Python editor, or hold the footswitch 5 s.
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
- Desktop app: Rust + Tauri, cross-compiled for Windows from Linux; see [app/README.md](app/README.md).
  Its tests: `cargo test -p tonex-core` (in `app/`) and `tools/tests/test_app_conformance.py`.

## How it was done

The ToneX One was never meant to run anyone else's code. IK's application is encrypted and
there is no debug header. Getting NAM onto it took four stages:
1. what the chip allows;
2. what the board is;
3. what the firmware must do to make sound;
4. the software built on top.

The raw log, with every dead end, is [FINDINGS.md](FINDINGS.md).

### 1. Without opening it: can the chip run our code?
- **What we had:** IK's desktop app, its firmware file, and a USB capture of a real firmware
  update.
- **The chip:** these showed an **NXP i.MX RT1062** (600 MHz Cortex-M7).
- **A way in:** the app's own update path reboots the pedal into the chip's **ROM USB loader**,
  which accepts commands from a computer.
- **Fuses, read-only:** from that loader we read the security fuses. **No secure-boot key is
  burned and HAB is open**, so the chip will run unsigned code. IK's encryption (BEE) only hides
  their application. It doesn't stop ours from running.
- **Full backup first:** the loader plus NXP's flashloader made a complete, read-only **16 MB
  flash backup**, before anything else. Configuring the flash needed IK's exact FlexSPI
  configuration block (it sits in plain text at the start of their image); generic settings
  crash the read.
- **The codec:** a public teardown video identified it as an **AKM AK4619** (4-in / 4-out,
  I2C control, I2S/TDM audio).

### 2. Opening the pedal: photos, labeled pads, no debug port
- **Two boards:**
  - **board A** (processor, SDRAM, 16 MB QSPI flash, a 24 MHz crystal, and the AK4619 on its
    underside, right behind the processor);
  - **board B** (jacks, op-amps, a small switching regulator for the analog rails), joined to A
    by a pin header.
- **Labeled pads:** IK silkscreened bare test pads for exactly the signals we needed: `SDA`,
  `SCL`, `MCLK`, `BCLK`, `SYNC`, `RX`, `TX`.
- **No debug header:** no SWD/JTAG header or footprint, so everything had to be done over USB
  from RAM.
- **Photos:** high-resolution photos and annotated crops are in [docs/board/](docs/board/).

| Codec-side signal pads (board A) | I2C pads |
|---|---|
| ![audio pads](docs/board/A_top_audio_pads.jpg) | ![I2C pads](docs/board/A_top_i2c_pads.jpg) |

### 3. Logic analyzer + "pin-ID" firmware: finding every wire
- **The analyzer:** an inexpensive 8-channel, 24 MHz logic analyzer (fx2-class, used with
  sigrok/PulseView) on the labeled pads.
- **The problem:** we didn't know which processor pin drove which pad.
- **Pin-ID firmware** (`fw/pinid`): a tiny RAM firmware that makes **every safe GPIO transmit
  its own pad name** as slow serial data. Touch a probe to any pad or via, decode the capture,
  and the pad names itself.
- **The decisive trick:** IK's pin configuration **survives the jump into the ROM loader**.
  - A RAM image that copies all pin-mux registers before touching anything (`fw/iomuxdump`)
    captured **IK's real pin map**: codec I2C on LPI2C2 (`SD_B1_10/11`, codec at `0x10`),
    SAI1 audio pins, flash on FlexSPI's secondary pins (not the usual ones; that assumption had
    hidden the codec bus), knobs/LEDs on timer pins.
  - The analyzer then cross-checked the map.
- **Codec reached:** with that, our firmware talked to the codec over I2C and set up the same
  audio format as stock: TDM, 4 × 32-bit slots, the processor as clock master.
- **Lesson learned the hard way:** stiff solid-core wire tore two pads off. Use thin wire with
  strain relief, or probe touches. The plated via barrels still work as probe points.

### 4. Multimeter and continuity: the missing analog rail
- **The symptom:** our firmware's audio came out **quiet and distorted** even though the digital
  path was correct.
- **The cause, by multimeter:** board B's test points showed it.
  - Under stock firmware the op-amp rails sit at **+7.4 V / −6.5 V**.
  - Under ours they were **off**.
  - Stock switches them on at boot.
- **What didn't find it:**
  - **Drive tests:** driving every safely drivable processor pin, every timer pin with strong
    square waves, and the SNVS pins did nothing.
  - **Pin-ID on two supply test points:** both turned out to be analog nodes, not processor pins.
  - **Analyzer capture of stock's power-on I2C traffic** (through the via barrels, as 2-second
    capture loops): it showed only the codec and a small configuration EEPROM, no power chip.
- **What found it:** a **continuity trace** along the rail's enable chain. The meter followed it
  from a small switching transistor, through a second transistor, to the regulator's input.
  Pin-ID on **that first transistor's gate** decoded a processor pin (`GPIO_AD_B0_00`). Driving
  it high brought both rails up to stock values.
- **Clean audio:** two codec settings followed:
  - transmit data one bit-clock earlier (`TX FSE=0`);
  - muting two unused DAC channels.

  The result was clean guitar in both ears.

### 5. What that unlocked: the software
Once the hardware was fully understood, everything else was software, done from RAM first and
verified on the pedal before anything touched flash:
- **A deterministic audio pipeline:**
  - SAI ↔ eDMA rings ↔ 32-frame DSP blocks.
  - The audio interrupt is above USB.
  - Stalls are tolerated up to 160 µs.
- **NAM A2-Lite on the Cortex-M7:** a hand-optimised kernel (ITCM/DTCM placement,
  assembly inner loops). It matches the official NeuralAmpModelerCore to −126…−132 dB.
  [docs/NAM_CONFORMANCE.md](docs/NAM_CONFORMANCE.md), [docs/OPTIMIZATION.md](docs/OPTIMIZATION.md).
- **Captures uploaded over USB** with CRC-checked staging, and a **capture bank** in free flash.
  The pedal powers up into your amps.
- **A boot selector** in its own flash sector that chooses NAM or stock ToneX. IK's code and
  data are never written. See [docs/FLASH_INSTALL_PLAN.md](docs/FLASH_INSTALL_PLAN.md).
- **The pedal's controls**, from the pin map: knob ADCs, LEDs, footswitch and ALT.
  There's also a **settings log** in flash that survives power cuts at any byte.
- **Our own effects** (gate, compressor, 10-band EQ, cab IR convolution, modulated hall),
  bit-exact between host and pedal.
- **An EQ spectrum analyzer:** on request, the pedal sends the app the spectrum just before and
  just after the EQ.
- **Two desktop editors:** a native Windows app (Rust/Tauri) and the Python web app, both with
  live editing, instant saves and a library of captures and IRs.

Throughout, the pedal stayed on a desk PC and was driven remotely from a build server, with the
logic analyzer next to it. Every flash write was preceded by a backup and followed by a full
read-back.

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md): the safety rules for flash-writing code, the determinism
rules for audio, and how to report hardware testing. CI builds the firmware and runs the host tests on every PR.

## Credit
Forks, ports and derived firmware are welcome. If you build on this work, please:
- keep the [LICENSE](LICENSE) file and its copyright line (the MIT license requires this in
  copies and substantial portions);
- say so in your README or release notes, with a link back, for example:
  > Based on [tonex-one-cfw](https://github.com/johnborillo/tonex-one-cfw) by johnborillo.
- for papers, videos or write-ups, use **Cite this repository** on the GitHub page
  ([CITATION.cff](CITATION.cff)).

The hardware findings in [FINDINGS.md](FINDINGS.md) took a teardown, a logic analyzer and a lot
of probing. If they save you that work, a mention is appreciated.

## License
MIT ([LICENSE](LICENSE)). NAM reference code attribution: [fw/dsp/NOTICE.md](fw/dsp/NOTICE.md).
