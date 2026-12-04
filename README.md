# ToneX One NAM firmware

Custom firmware that turns an **IK Multimedia ToneX One** into a
[Neural Amp Modeler](https://github.com/sdatkinson/neural-amp-modeler) (NAM) pedal: your own NAM
captures, two amps at once, cab IRs, EQ and reverb, all edited live from a desktop app. The stock
ToneX firmware stays on the pedal and is one footswitch hold away.

**Not affiliated with, endorsed by, or supported by IK Multimedia.** ToneX and ToneX One are
trademarks of IK Multimedia. This repository contains no IK firmware, keys or app files.

**At your own risk.** Installing writes to your pedal's flash and can void your warranty. The
design goal is that nothing here can brick the pedal (see [Recovery](#recovery)), but there is
no guarantee.

![The ToneX NAM app: the signal chain from input through gate, compressor, amps A and B with their
cabs, EQ and reverb to the output, with both amps' settings below](docs/app/rig.png)

## What you get

- **Your NAM captures on the pedal.** NAM A2-Lite captures at 48 kHz: one amp, or two (A, B, or
  stereo with A left and B right). It sounds the same as NAM on your computer: the output matches
  desktop NAM to −126…−132 dB ([details](docs/NAM_CONFORMANCE.md)).
- **Effects**, all optional and off until you switch them on:
  - noise gate and compressor in front of the amps;
  - **10-band EQ** with low cut and high cut, before or after the amps;
  - **cab IRs**: one per amp, the full 1024 taps, no added latency. Use mono or stereo WAV files
    at 44.1, 48, 88.2 or 96 kHz; a stereo IR makes a single amp stereo;
  - stereo **hall reverb** with modulation and a separate low decay.

  Details: [docs/EFFECTS.md](docs/EFFECTS.md).
- **The ToneX NAM app** (Windows): the signal chain as a pedalboard, an EQ that shows the pedal's
  sound live, a drag-and-drop library for captures and IRs, and one-click saving to the pedal.
- **No computer needed to play.** The pedal powers up with your amps, cab IRs and settings, and
  its knobs, footswitch and ALT button do the rest.
- **ToneX is still there.** Hold the footswitch 5 s for ToneX until the next power-up, or undo the
  install completely.

Not supported: other NAM architectures (standard WaveNet and A2-Full are too heavy for the pedal's
600 MHz processor), delay (not yet), and IK's own effects.

## Getting started

> **Before you start:** there are no ready-made downloads yet, so for now you build the firmware
> and the app from this repository. The installer also only accepts a pedal whose boot header
> matches the ToneX firmware this was developed on (which ToneX version that is still needs
> documenting); on any other pedal it stops before writing anything.

### What you need

- A ToneX One, a USB cable, and a Windows 10/11 PC. The app is Windows-only; the command-line
  tools below also run on macOS and Linux.
- [Python](https://www.python.org/downloads/) 3.12 (installed for your user, so the app finds it),
  then `pip install spsdk pyserial`.
- IK's **TONEX** app installed: two files come from it, and this repository can't include them.
- For building: the ARM GCC toolchain and TinyUSB for the firmware ([fw/BUILD.md](fw/BUILD.md)),
  and Rust with Tauri for the app ([app/README.md](app/README.md)).

### 1. Build the firmware and the app

From the repository folder:

```bash
python3 tools/build_audio.py --dsp-a2 --output nam.elf
python3 tools/make_nam_image.py nam.elf nam-a.bin
python3 tools/build_selector.py
```

That gives the NAM firmware (`nam.elf`, and `nam-a.bin` for flash) and the boot sectors in
`fw/boot_selector/_build/`. Then build the app's installer as described in
[app/README.md](app/README.md#building).

### 2. Set up the kit folder

Make a folder `%USERPROFILE%\tonex` on the PC. The app looks for it there, and the commands
below run inside it. Copy in:

- everything in this repository's `deskkit/` folder;
- `nam.elf`, `nam-a.bin` and the `boot-sector-nam-*.bin` files from step 1;
- from the `Firmware` folder of IK's TONEX app: `imxrt106x-flashloader.bin` and
  `ik202-fw-application_encrypted.bin`.

Then make `fcfb.bin`, the flash settings the installer needs (the first 512 bytes of IK's firmware
file):

```bash
python -c "open('fcfb.bin','wb').write(open('ik202-fw-application_encrypted.bin','rb').read(512))"
```

Finally, run the app installer from step 1.

### 3. Back up your pedal

With the pedal plugged in as usual, in the kit folder:

```bash
python flash_readonly.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --out dump.bin
```

This only reads. Keep `dump.bin` (16 MB) somewhere safe: it's a complete copy of your pedal's
flash. Then copy the original boot sector out of it; the installer uses it to check your pedal and
to undo the install:

```bash
python -c "f=open('dump.bin','rb'); f.seek(0x1000); open('boot-sector-original.bin','wb').write(f.read(0x1000))"
```

Unplug the pedal and plug it back in.

### 4. Try it first, without installing

This runs NAM from the pedal's memory; nothing is written, and unplugging brings ToneX back.
Close the app if it's open, then:

```bash
python desk_load.py --elf nam.elf
```

Open the **ToneX NAM** app. On the **Library** page, drop in a `.nam` capture and load it into
amp A, then play. If you hear nothing, check that **Mute** at the top isn't on.

### 5. Install

Close the app, keep the pedal plugged in, and do a dry run first. It makes a full backup and runs
every check, but writes nothing:

```bash
python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --stock-sector boot-sector-original.bin --image-a nam-a.bin --boot-sector boot-sector-nam-nam-default.bin --dry-run --out-dir install-dry
```

If its last line says `dry run: stop before any write` (no error above it), unplug and replug the
pedal, then run the same command without `--dry-run` and with a new folder, e.g.
`--out-dir install-1`. It ends with `INSTALL STEP PASSED`. The installer writes only the boot
selector sector and the NAM slot, reads everything back, and never touches IK's code or data; if
any check fails, it stops and says so. The pedal then starts in NAM at every power-up.

The full procedure and its safety checks: [docs/FLASH_INSTALL_PLAN.md](docs/FLASH_INSTALL_PLAN.md).

### 6. Add your amps and cab IRs

1. Open the app. **Library**: drop in `.nam` captures and `.wav` cab IRs, and load them into A and B.
2. **Rig**: set up the amps, cabs, EQ and effects; everything you change plays right away.
3. **Save to pedal → Save amps, cab IRs and settings** stores it all in the pedal's flash (about
   3 minutes; keep the pedal plugged in). The pedal now starts with them, no computer needed.

Later changes to settings save instantly with **Save to pedal → Save settings**, or on the pedal
with ALT + footswitch held 2 s. Only new captures or IRs need the 3-minute save.

## Using the pedal

| Do this | What happens |
|---|---|
| Tap the footswitch | Next mode: A → B → stereo (A left, B right) |
| Turn the knobs | Volume, drive, bass and treble for whatever is playing |
| Tap ALT | Knobs edit one amp's own settings (tap again to go back) |
| ALT + tap | Bypass on / off |
| ALT + footswitch, held 2 s | Save settings (3 green flashes) |
| Hold ALT 3 s | Freeze the knobs (again to unfreeze) |
| Hold the footswitch 5 s | ToneX until the next power-up |

The full cheatsheet, with the LED colours: [docs/GESTURES.md](docs/GESTURES.md). The app shows it
too, on its **Pedal** page.

## The app

| EQ with the pedal's live sound | Library of captures and cab IRs | Pedal page |
|---|---|---|
| ![EQ page](docs/app/eq.png) | ![Library page](docs/app/library.png) | ![Pedal page](docs/app/pedal.png) |

- **Rig**: the signal chain. Click a block to edit it, use its light to switch it on or off, and
  drag the EQ before or after the amps.
- **EQ**: grey is the sound going into the EQ, blue what comes out, white the EQ curve. Drag the
  dots, or draw across the bands.
- **Library**: your captures and cab IRs, kept on the PC.
- **Pedal**: the pedal's knobs live, saving, system info, and switching to ToneX.

More in [app/README.md](app/README.md). *(Screenshots use the app's built-in demo pedal, so the
names and numbers are examples.)*

## Back to ToneX

- **For one session:** hold the footswitch 5 s, or use **Switch to ToneX** on the app's Pedal page.
  The next power-up starts NAM again.
- **ToneX by default, NAM still installed:** in the kit folder,

  ```bash
  python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --stock-sector boot-sector-original.bin --boot-sector boot-sector-nam-tonex-default.bin --known-sector boot-sector-nam-nam-default.bin --out-dir tonex-default-1
  ```

- **Completely stock boot:** the same with `--restore-stock` instead of `--boot-sector …`, e.g.
  `--restore-stock --known-sector boot-sector-nam-nam-default.bin --known-sector boot-sector-nam-tonex-default.bin --out-dir restore-1`.
  The installer never writes IK's code or data, so this returns the pedal to stock behaviour; the
  unused NAM slot stays in otherwise-free flash.
- Not done yet: a tested full-flash restore from your backup (`dump.bin`).

## Recovery

- **Hold the footswitch while plugging in USB.** The chip's built-in loader starts (USB
  `1fc9:0135`) whatever is in flash, so the install and undo tools can always reach the flash.
- Secure boot is off on this pedal (checked read-only through the ROM), which is what makes all of
  this possible. The firmware never programs fuses.

## Hardware

- ToneX One only: NXP i.MX RT1062 (600 MHz Cortex-M7), 16 MB QSPI flash, AKM AK4619 codec.
- An IK firmware update rewrites the boot header. The pedal then boots ToneX only until you
  install again; nothing breaks.

## For developers

- **Firmware:** arm-none-eabi-gcc and TinyUSB (fetched, plus `fw/patches/tinyusb-local.patch`);
  see [fw/BUILD.md](fw/BUILD.md). Builds are reproducible: the same sources give the same image
  hash.
- **App:** Rust + Tauri, cross-compiled for Windows from Linux; see [app/README.md](app/README.md).
- **Tests:** `python3 -m unittest discover -s tools/tests -p 'test_*.py'` (host, QEMU bit-exactness
  and app conformance) and `cargo test -p tonex-core` in `app/`. CI runs both on every PR.
- **Desk kit** (`deskkit/`): command-line tools for loading, installing, soaking and checking.
  `nam_app.py`, the earlier Python editor, is **deprecated**: use the app. It stays for
  `cpu_soak.py` and RAM test loads.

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
- **A desktop app:** first a small Python web app, now a native Windows app (Rust/Tauri) with
  live editing, instant saves, a library of captures and IRs, and the EQ's live spectrum.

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
