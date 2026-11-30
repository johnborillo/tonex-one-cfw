# ToneX One custom firmware — build notes

## Current reference — 2026-11-30

Clean rail/audio runtime settings and the verified EEPROM capture are documented
in [the current handoff](../docs/2026-11-30-rail-audio-handoff.md). The milestone
notes below are historical; several of their initial unknowns are resolved.

The tracked passthrough sources live in `fw/passthrough/`; TinyUSB's ignored
example tree is a build copy. Prefer the project build helper, which copies all
headers, forces recompilation and records source/ELF hashes and RAM bounds:

```bash
python3 tools/build_audio.py --output /tmp/passthrough-controls.elf
```

For A2-Lite with two empty USB-loadable RAM slots (no model header needed):

```bash
python3 tools/build_audio.py --dsp-a2 --output /tmp/passthrough-a2runtime.elf
```

`--dsp-a2 path/to/nam_a2_model.h` retains compiled-in models. Runtime slot loading,
CLI examples, memory/protocol details and measured acceptance are documented in
[A2_RUNTIME_UPLOAD.md](../docs/A2_RUNTIME_UPLOAD.md).

Equivalent manual source synchronization:

```bash
cp fw/passthrough/main.c fw/passthrough/board_audio.h fw/passthrough/eeprom_readonly.h \
  fw/tinyusb/examples/device/passthrough/src/
cd fw/tinyusb/examples/device/passthrough
make -j4 BOARD=mimxrt1060_evk LD_FILE=../tonex_dtcm.ld CFLAGS_CLI=-DPROBE_SKIP_MPU
```

`LD_FILE` is relative to TinyUSB's root; passing an absolute path causes its make
rules to prepend that root again. The ELF is
`_build/mimxrt1060_evk/passthrough.elf`. Firmware initializes/verifies the clean
board profile and starts with samples muted. The updated desk loader verifies
codec/GPIO/status and uses `!O1` to enable output; manual GPIO/timing commands are
no longer needed. See the [AFK implementation log](../docs/2026-11-30-afk-progress.md)
for which build hashes passed machine tests versus user listening/power cycling.

The RAM linker now enforces a minimum 4 KiB stack despite the EVK make default
of 2 KiB. The optional benchmark's compiler-generated main frame used about
1.9 KiB before nested calls, so the smaller reservation was insufficient margin.

For the isolated NAM benchmark (generated samples never reach the DAC):

```bash
python3 tools/prepare_nam_fixture.py --reference /path/to/pinned/NeuralAmpModelerCore
python3 tools/build_audio.py --nam-bench --output /tmp/passthrough-nam-bench.elf
```

The exporter pins reference revision `d3189ed482ded880c128bf312941266c4fa5ceec`;
see `fw/dsp/NOTICE.md`. To reproduce the host numerical oracle, initialize the
upstream Eigen/AudioDSPTools submodules, configure a Release CMake build with
`NAM_ENABLE_A2_FAST=OFF`, build its `render` target, then run:

```bash
python3 tools/check_nam_reference.py --reference /path/to/reference \
  --reference-build /path/to/reference-build
```

The host fixture is a tiny one-layer mono LSTM at 48 kHz. This is not a live NAM
audio implementation or evidence that all NAM architectures fit the pedal.

For the EEPROM backup, use the extended image with `!h` support. On the host
physically connected to the CFW CDC port:

```bash
python tools/eeprom_dump.py --output-dir backups/eeprom-53-NEW-CAPTURE
```

Use a new/empty output directory. This command takes two complete, checked
64 KiB address-window reads at 0x53 and saves a manifest. It is not a physical
capacity detector and does not program EEPROM. It mutes sample output; restore
the clean configuration afterward. The completed 2026-11-30 capture is in ignored
`backups/eeprom-53-2026-11-30/` on the server and in the home-pc desk directory.

Validation for the capture parser:

```bash
python3 -B -m unittest discover -s tools/tests -p test_eeprom_dump.py -v
```

## Safe method: run from RAM, never touch flash
The probe does NOT get flashed. Like the NXP flashloader, it is loaded into RAM over
SDP and jumped to; the stock firmware in flash is untouched, so a power cycle always
restores the pedal. RAM execution avoids flash programming; bad runtime setup can
still hang or reset the device and require a power cycle. We only consider flashing much later, once code
is proven from RAM — and even then with a built-in "re-enter SDP" escape.

## Environment (installed)
- arm-none-eabi-gcc 14.2 (Debian gcc-arm-none-eabi), make, cmake, ninja.
- spsdk in ../.venv (sdphost + blhost).
- TinyUSB at fw/tinyusb (shallow) + NXP deps fetched via `tools/get_deps.py imxrt`
  (hw/mcu/nxp/mcuxsdk-core, mcux-devices-rt).

## Builds that work
- XIP flash image:  `cd fw/tinyusb/examples/device/cdc_msc && make BOARD=mimxrt1060_evk`
- RAM image:        add `LD_FILE=.../MIMXRT1062xxxxx_ram.ld`
  Both compile clean for the MIMXRT1062 (Cortex-M7).

## Key chip facts for our image
- i.MX RT1062. USB OTG controllers are bus masters that CANNOT reach ITCM/DTCM — USB DMA
  buffers must live in OCRAM (0x20200000+). TinyUSB's NXP port already sections them there.
- SDP JUMP_ADDRESS needs an IVT (tag 0xD1) at the jump target. The flashloader model:
  loaded at 0x20000000 with its IVT at 0x20000400, jumped to 0x20000400.
- Flash boot (later, not now): reuse IK's plaintext FCFB (first 512 B of
  ik202-fw-application_encrypted.bin); generic FlexSPI options crash on this flash.

## Next steps (milestone 1: boot + USB-CDC from RAM)
1. Custom single-region linker: vectors+text+data+USB buffers contiguous in OCRAM
   (0x20200000), so the image is one flat blob loadable with `sdphost write-file`.
   Leave D-cache off (ROM default) so OCRAM USB DMA stays coherent.
2. Hand-build an IVT (entry = OCRAM vector base, self = ivt addr, dcd/csf = 0) and append
   it; `sdphost write-file 0x20200000 fw.bin` then `jump-address <ivt>`.
3. Expect a USB CDC device to enumerate on the host. Echo test = boot/clock/USB all good.
4. Then milestone 2: add LPI2C bus scan (brute-force LPI2C1..4 + candidate pads) and
   report found I2C addresses + codec ID registers over the CDC port. Codec I2C routing is
   unknown, so the scan sweeps instances/pins.

## Clocks
ROM leaves the RT1062 in a basic clock state. We reuse the EVK clock_config (24 MHz xtal,
standard for RT1060 USB) to bring up USB PLL (480 MHz) + peripheral clocks.

## Milestone-1 attempt #1 (result)
Built a single-region OCRAM image, loaded via SDP, built an IVT, jumped. Outcome:
- SDP write to **DTCM 0x20000000 = success**, but to **OCRAM 0x20200000 = FAIL (0x89232389)**.
  The raw boot ROM exposes TCM but not OCRAM; the flashloader enables OCRAM itself.
- Our code therefore didn't run (no image at 0x20200000); the pedal hard-faulted and the
  ROM cleanly rebooted stock firmware. **Pedal verified healthy — RAM approach is safe.**

### Fix for attempt #2
Link code+data+stack to DTCM (0x20000000, SDP-writable); put only USB NonCacheable DMA
buffers in OCRAM (0x20200000); add FlexRAM/clock enable for OCRAM early in startup (as the
flashloader does). Then the SDP-loaded DTCM blob runs and USB buffers live in enabled OCRAM.

### Remaining unknowns after that (each a blind flash-test cycle)
- Whether the EVK 24 MHz clock config matches the ToneX board (for USB PLL).
- Which LPI2C instance + pins the codec is on (brute-force sweep), and whether the codec is
  even on I2C (some audio codecs are pin-strapped with no control bus).

## Milestone-2 attempt (result): CUSTOM CODE RUNS
Split linker (code/data/stack in DTCM 0x20000000, USB DMA buffers in OCRAM 0x20200000
via NonCacheable NOLOAD) = fw/tonex_dtcm.ld. Verified: _dcd_data @0x20200000, loadable
blob DTCM-only (~40 KB). Loaded via SDP (write DTCM blob + IVT @0x2001D000), jumped.
- Both SDP writes succeeded; after jump the **SDP ROM stopped responding** (error-status
  times out) => control transferred, **our code executes on the RT1062**.
- But no USB enumerated; code hangs during init (board_init clocks / MPU / USB bring-up).
  The pedal hangs (stale ROM USB entry lingers) and needs a power cycle to recover.

### Debug plan: software-reset beacon (autonomous, no per-iteration power cycle)
A SYSRESETREQ (SCB->AIRCR) resets the chip -> ROM boots stock from flash -> device returns
as 1963:00d1 on its own. So place a reset after init step N: device->stock means step N was
reached; device stays hung means it hangs in step N. Bisect board_init -> clocks -> tud_init
-> enumeration. First suspects: 24 MHz xtal assumption, OCRAM runtime access, USB1 vs USB2.

## MILESTONE 1 REACHED: custom firmware runs + USB enumerates
Bisected board_init with the reset-beacon: clock config (BEACON 13) PASSES; the hang was
**BOARD_ConfigMPU()** (EVK MPU map faults our DTCM-resident code). Fix: build with
`-DPROBE_SKIP_MPU` (we run D-cache off, so no MPU needed). Result:

  make BOARD=mimxrt1060_evk LD_FILE=../tonex_dtcm.ld CFLAGS_CLI=-DPROBE_SKIP_MPU
  python3 tools/ramload.py <elf>
  -> enumerates as cafe:4007 (CDC + MSC), MSC disk visible on host.

Confirms: boot from RAM, EVK 24 MHz clock config works on this board, USB1/OTG1 is the
wired port, OCRAM USB DMA buffers coherent with D-cache off. Flash untouched; power cycle
(or an in-fw SYSRESETREQ) returns to stock.

Working recipe = D-cache OFF + skip MPU + DTCM/OCRAM split linker + SDP RAM-load.
Next: milestone 2 — LPI2C scan for the AK4619 (print results over the CDC port).
