# Installing by hand

What [the installer](../README.md#getting-started) does, as commands. Use this on macOS or Linux,
or to see each step. Everything here runs from the command line; the safety checks are the same
ones the installer runs (it calls these same tools).

## What you need

- A ToneX One and its USB cable.
- [Python](https://www.python.org/downloads/) 3.12, then `pip install spsdk pyserial`.
- IK's **TONEX** app installed: two files come from it, and this repository can't include them.
- To build the firmware: the ARM GCC toolchain and TinyUSB ([fw/BUILD.md](../fw/BUILD.md)).

## 1. Build the firmware

From the repository folder:

```bash
python3 tools/build_audio.py --dsp-a2 --output nam.elf
python3 tools/make_nam_image.py nam.elf nam-a.bin
```

That gives the NAM firmware (`nam.elf` for RAM, `nam-a.bin` for flash).

## 2. Set up the kit folder

Make a folder `%USERPROFILE%\tonex` (on macOS/Linux, `~/tonex`). The ToneX NAM app looks for it
there, and the commands below run inside it. Copy in:

- everything in this repository's `deskkit/` folder;
- `nam.elf` and `nam-a.bin` from step 1;
- from the `Firmware` folder of IK's TONEX app: `imxrt106x-flashloader.bin` and
  `ik202-fw-application_encrypted.bin`.

Then make `fcfb.bin`, the flash settings the tools need (the first 512 bytes of IK's firmware
file):

```bash
python -c "open('fcfb.bin','wb').write(open('ik202-fw-application_encrypted.bin','rb').read(512))"
```

## 3. Back up your pedal

With the pedal plugged in as usual, in the kit folder:

```bash
python flash_readonly.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --out dump.bin
```

This only reads. Keep `dump.bin` (16 MB) somewhere safe: it's a complete copy of your pedal's
flash. Then copy the original boot sector out of it. The next step builds from it, and the
install tool uses it to check your pedal and to undo the install:

```bash
python -c "f=open('dump.bin','rb'); f.seek(0x1000); open('boot-sector-original.bin','wb').write(f.read(0x1000))"
```

## 4. Make the boot sectors

The NAM boot sectors keep your pedal's own boot header and add the boot selector. From the
repository folder:

```bash
python3 tools/build_selector.py --stock <kit folder>/boot-sector-original.bin
```

It refuses a sector that isn't the known ToneX one. Copy `boot-sector-nam-nam-default.bin` and
`boot-sector-nam-tonex-default.bin` from `fw/boot_selector/_build/` into the kit folder.

## 5. Try it first, without installing

This runs NAM from the pedal's memory; nothing is written, and unplugging brings ToneX back.
Close the app if it's open, then in the kit folder:

```bash
python desk_load.py --elf nam.elf
```

Open the **ToneX NAM** app. On the **Library** page, drop in a `.nam` capture and load it into
amp A, then play. If you hear nothing, check that **Mute** at the top isn't on.

## 6. Install

Close the app, keep the pedal plugged in, and do a dry run first. It makes a full backup and runs
every check, but writes nothing:

```bash
python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --stock-sector boot-sector-original.bin --image-a nam-a.bin --boot-sector boot-sector-nam-nam-default.bin --known-sector boot-sector-nam-tonex-default.bin --dry-run --out-dir install-dry
```

If its last line says `dry run: stop before any write` (no error above it), run the same command
without `--dry-run` and with a new folder, e.g. `--out-dir install-1`. It ends with
`INSTALL STEP PASSED`. The tool writes only the boot selector sector and the NAM slot, reads
everything back, and never touches IK's code or data; if any check fails, it stops and says so.
The pedal then starts in NAM at every power-up.

The full procedure and its safety checks: [FLASH_INSTALL_PLAN.md](FLASH_INSTALL_PLAN.md).

## Back to ToneX

- **ToneX by default, NAM still installed:** in the kit folder,

  ```bash
  python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --stock-sector boot-sector-original.bin --boot-sector boot-sector-nam-tonex-default.bin --known-sector boot-sector-nam-nam-default.bin --expect-tonex --out-dir tonex-default-1
  ```

- **Completely stock boot:** the same with `--restore-stock` instead of `--boot-sector …`:

  ```bash
  python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin --stock-sector boot-sector-original.bin --restore-stock --known-sector boot-sector-nam-nam-default.bin --known-sector boot-sector-nam-tonex-default.bin --expect-tonex --out-dir restore-1
  ```

Dry-run each first by adding `--dry-run` (and a different `--out-dir`).
