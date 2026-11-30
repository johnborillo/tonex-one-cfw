# ToneX One — reverse-engineering findings

## Current status — 2026-11-30 (read this first)

**The rail issue has a confirmed software solution, and the user has confirmed
clean CFW guitar audio in both ears through Sony XM4 headphones.**

- `GPIO_AD_B0_00` / GPIO1 bit 0 / console `!G042H` enables the analog rails:
  LWW gate 3.52 V, TP24 +7.40 V, TP22 −6.53 V.
- Clean transmit setting is **TX FSE=0**, with RX FSE=0, BCP=1, 4×32-bit framing.
- With input slot 1 copied to all slots, **mute codec DAC1R/DAC2R**:
  `0F=FF`, `11=FF`; leave `0E=18`, `10=18`. All-four-output operation caused
  silence; muting these two DAC channels restored clean audio in both ears.
  Cancellation is the leading explanation, not yet a traced circuit topology.
- **AFK implementation update:** the clean profile is now applied/verified at
  startup; five stock-to-RAM reloads passed machine checks. Physical power-cycle
  and new-build listening acceptance remain pending. Stock flash is unchanged.
  The diagnostic timeout defaults to 20 minutes and can be set explicitly.
  See [implementation progress](docs/2026-11-30-afk-progress.md).
- EEPROM `0x53` has now been backed up twice: identical CRC-checked 64 KiB
  address-window reads, repeating every 16 KiB. Only the 25-byte boot record is
  non-FF in that repeating region. It is not the rail fix or a model/preset dump.

**Superseded:** the older claims below that all GPIOs were ruled out, that the
rail could not be enabled in software, or that a hardware jumper/NAM pivot was
necessary. The old TX FSE=1 recommendation also failed the powered-rail listening
test. Historical notes are retained to explain what was actually tried.

See [the detailed handoff](docs/2026-11-30-rail-audio-handoff.md) for measurements,
component orientation, exact reproduction steps, research sources, limitations,
and the EEPROM backup outcome. Do not resume the old rail hunt from its conclusions.

---

Date: 2026-11-27. Based on: the device on the server, the TONEX app files in
`incoming/tonex-app/`, and a USB capture of a live firmware update
(`incoming/captures/tonex-one-fwupdate.pcapng`).

## Initial assessment — 2026-11-27 (superseded by subsequent live tests)
- **Processor: NXP i.MX RT106x** (ARM Cortex-M7, ~600 MHz), running execute-in-place
  from an external QSPI NOR flash chip. Confirmed three ways (below).
- **The application firmware is encrypted** (AES, ~8.0 bits/byte entropy) and the pedal
  uses the **NXP secure-boot ROM** path for updates. This is the single biggest obstacle
  to custom firmware, and it's a harder wall than the Line 6 units had.
- **Everything at the preset/parameter level is fully open** and safe to work with now.
- Running something like NAM is *computationally* plausible on this chip, but getting
  our own code to boot is the hard part and may not be possible without a hardware
  attack or a key leak.

## How we know the chip
1. **Flashloaders shipped in the app:** `imxrt106x-flashloader.bin` (117 KB) and
   `imxrt1011-flashloader.bin`. These are NXP's standard RAM flashloaders for the
   i.MX RT106x and RT1011 families.
2. **The update capture shows the chip's ROM in download mode:** during the update the
   pedal disappears and re-enumerates as USB **`15A2:0073`** — the NXP/Freescale i.MX
   Serial Download Protocol (SDP) HID device.
3. **The host then uploads the flashloader to it:** the `imxrt106x-flashloader.bin` bytes
   appear verbatim in that SDP transfer. So the One specifically uses the **RT106x**
   flashloader. (Exact part is probably RT1062; I can't pin the suffix without reading
   the chip markings or fuses.)

## The firmware files (what each one is)
In `incoming/tonex-app/Firmware/`. IK ships images for several products; `ik202` is the
ToneX One.

| File | Meaning |
|---|---|
| `ik202-fw-application_encrypted.bin` (831 KB) | **ToneX One app, on-device image.** Plaintext NXP boot header (`FCFB` FlexSPI config at 0x000, IVT at 0x1000), then the code body from ~0x10000 is AES-encrypted. |
| `ik202-fw-application_encrypted_update.bin` (766 KB) | **ToneX One app, update-transport blob.** Fully encrypted end-to-end, with an embedded SHA-1 (`be0b…9fae`) for integrity. |
| `ik129-…`, `ik199-…`, `ik222-…` | Other IK products (e.g. ToneX Pedal) — same scheme, different sizes. |
| `imxrt106x-flashloader.bin`, `imxrt1011-flashloader.bin` | NXP RAM flashloaders used to reach the QSPI flash. Not IK code. |
| `normal_tag.bin` = `60 0D C0 DE`, `bridge_tag.bin` = `BA DC 0D E5` | Magic "mode tags". The app writes the **bridge** tag to a persistent register, then resets, which makes the ROM come up in SDP (download) mode without you holding a button. The **normal** tag means boot the app. |
| `ik202_401c0000.bin` etc. (4 bytes each) | Register address/value pairs the updater pokes (reset/GPIO/pin config) around the flash sequence. |
| `OSUpdate/` (OSTree deltas) | For a **different, Linux-based** IK product — not the One. The One is bare-metal MCU firmware, no filesystem. |

## The update mechanism (from your capture)
1. Pedal is normal: USB `1963:00D1`, our HDLC control protocol on the CDC serial port
   (the same hello/state exchange the server probe uses — 65 valid frames seen).
2. App writes the **bridge tag** and resets the pedal.
3. Pedal re-enumerates as **`15A2:0073`** (NXP SDP ROM).
4. Host uploads `imxrt106x-flashloader.bin` into the chip's RAM and runs it.
5. Flashloader programs the encrypted app image into the external QSPI flash.
6. Pedal resets back to `1963:00D1` and the app verifies/returns to normal.

This is textbook NXP MCUBoot/MfgTool. It means the delivery path is well documented by
NXP — but it also means secure boot is in the picture.

## Why custom firmware is hard here
- **The code is encrypted at rest.** The app body is AES-encrypted for execute-in-place
  (i.MX RT BEE/OTFAD). The decryption key lives in the chip's one-time fuses, not in any
  file. We cannot decrypt `ik202-fw-application_encrypted.bin` from the files alone.
- **Secure boot (HAB) is almost certainly enforced.** The image carries an NXP IVT/boot
  header; if the manufacturing fuses are blown (the normal case for a shipped product),
  the ROM will only run images signed by IK's key. Our own unsigned image would be
  rejected at boot.
- **Contrast with Line 6:** the HX Stomp / POD Go NAM hacks worked because those images
  could be patched and re-flashed without defeating signing/encryption. The ToneX One
  raises that bar considerably.

None of this is *proven* unbeatable yet — but it's the honest state: the easy path
(patch the firmware file and reflash) is blocked by encryption + signing.

## What is fully open and safe right now
No decryption needed, no risk to the pedal:
- Read and set presets, slots, parameters, master volume, tempo over the serial port.
- Read full device state; save/restore it.
- Use it as a 44.1 kHz stereo audio interface.
- Build a controller/editor (MIDI, footswitch, web UI) — this is exactly what the
  open-source `Builty/TonexOneController` and `vit3k/tonex_controller` projects do.

## Realistic paths toward custom code / NAM, ranked
1. **Controller/editor route (works today, zero risk).** Everything the pedal exposes
   over USB. Doesn't add NAM, but it's real and useful.
2. **Read the chip's fuses / config to learn whether secure boot is actually enforced.**
   If HAB is *not* locked (sometimes true on cost-reduced products), unsigned images may
   boot — which would change everything. Requires putting the pedal in SDP mode (we know
   how) and reading fuses with NXP tooling. Low risk if read-only; medium if we write.
3. **Hardware attacks** (dump the QSPI flash chip directly, probe for keys, voltage/
   glitch the ROM). This is the serious RE route. High effort, needs opening the case and
   bench gear; risk to the device.
4. **Decrypt the update blob.** The TONEX desktop app (`TXMMEngine2`, the NXP MfgTool
   layer) must hold or derive the transport key. Static RE of the app could reveal how
   `*_encrypted_update.bin` is wrapped — but XIP keys are still fuse-bound, so this may
   only get us the transport layer, not executable plaintext.

## Suggested next step
Decide how far you want to go:
- **Stay safe & useful:** build the controller/editor on open protocol. I can start now.
- **Investigate the wall:** put the pedal in SDP mode and *read* (not write) its fuse/
  security config to find out if secure boot is truly enforced. This is the pivotal
  unknown; the answer decides whether custom firmware is feasible at all.
- **Go deep:** static RE of the TONEX app's firmware-update engine with REA to map the
  encryption/signing, as groundwork for the above.

---

# CONFIRMED (live fuse read, 2026-11-27)

Put the pedal into NXP ROM mode (`1fc9:0135`) with the app's own reversible command
and read the OCOTP fuse shadow registers (read-only, via SDP READ_REGISTER). Then a
power cycle restored normal boot; the pedal verified healthy afterward.

- **SRK_HASH fuses (all 8 words) = 0x00000000** → no Super Root Key burned. HAB has no
  key to verify against, so secure boot **cannot** be enforced.
- **SEC_CONFIG bit = 0** → chip is HAB **open**.
- SDP status word `0x56787856` therefore = HAB open (resolves the capture ambiguity).
- Chip UNIQUE_ID = `<per-unit ID, not published>`; ROM reports "SE Blank RT Family".

**Verdict: secure boot is OFF. The ToneX One will boot unsigned firmware.** The only
protection is BEE flash *encryption* (confidentiality of IK's code), which does not stop
us running our own plaintext code.

## Chip & memory
- **NXP i.MX RT1062** (RT1060 family): Arm Cortex-M7 up to 600 MHz, single-precision FPU.
- ~1 MB on-chip SRAM + external SDRAM (configured by the plaintext DCD in IK's image) +
  external QSPI NOR flash (plaintext FlexSPI config block in IK's image — reusable).

## NAM feasibility (first-order)
> **Measured 2026-11-30 (see docs/2026-11-30-afk-progress.md, "NAM A2"):** A2-Lite runs on
> the pedal at 36% of the 48 kHz block budget (first 54.8%) with exact host-replay agreement;
> two A2-Lites run in stereo at ≈77%, user-confirmed.
> A2-Full measured 348% of budget (1.39M cycles per 32 frames); infeasible at 48 kHz on
> this CPU without a ~4x speedup. The estimates below predate those measurements.
- **NAM A2 Lite (WaveNet, ~3 ch): very likely real-time-feasible.** Same tier the Line 6
  HX Stomp runs on its SHARC. Weights are tens of KB (fit in SRAM easily). A dedicated
  600 MHz M7 should handle it at 44.1 kHz with headroom.
- **NAM A2 Full (~8 ch): plausible but must be benchmarked.** ~3x heavier than Lite. The
  encouraging sign is that IK's own neural models already run in real time on this exact
  chip — so meaningful neural headroom exists — but a 600 MHz scalar-float M7 has lower
  sustained MAC throughput than a SHARC, so this needs measuring, not promising.
- Note: the One runs audio at 44.1 kHz; NAM models assume 48 kHz → needs resampling or
  running NAM at 44.1 kHz (minor).

## Roadmap toward custom firmware
1. **Back up stock flash first (insurance).** Load the NXP flashloader (same as the app)
   and `blhost read-memory` the entire QSPI flash to a file, so stock can always be
   restored. Do this before writing anything.
2. **Identify the audio codec (ADC/DAC).** We cannot read it from IK's encrypted code.
   Either (a) board photos (open the case), or (b) flash a tiny custom firmware that
   scans the I2C bus and reports the codec ID over USB.
3. **Minimal boot test.** Reuse IK's plaintext FlexSPI+DCD config; flash a "hello over
   USB" image via the SDP→flashloader path; confirm boot and recovery.
4. **Bring up audio I/O** (SAI/I2S + codec driver), then **port NAM**, benchmark A2 Lite,
   then A2 Full.

Scope note: the cryptographic wall is gone, but this is now a substantial embedded
bring-up project (codec, audio path, DSP, I/O), not a quick patch.

---

# STOCK FLASH BACKED UP (2026-11-27)

Dumped the entire 16 MB QSPI NOR via the SDP -> flashloader -> blhost path, read-only.

- File: `backups/tonex-one_flash_stock.bin` (16,777,216 bytes), SHA-256 in
  `backups/tonex-one_flash_stock.sha256`.
- Flash: **16 MB QSPI NOR, quad (0xEB) read @133 MHz**. configure-memory only works
  with IK's exact FCFB (generic option words crash it — wrong dummy cycles). The FCFB is
  the plaintext first 512 bytes of `ik202-fw-application_encrypted.bin`.
- Layout: 0x000000 FlexSPI config + IVT (plaintext); ~0x000-0x070000 BEE-encrypted app
  (~448 KB); the rest is preset / amp-model data up to ~0x0FC0000.
- The on-device image differs from the bundled file (newer firmware + device-specific
  BEE keyblob at 0x400), so this backup is this unit's real state.
- **Restore path (insurance):** `tools/restore_flash.sh backups/tonex-one_flash_stock.bin
  --yes-write-flash` — enters SDP, loads the flashloader, configures from the FCFB, then
  erase + write + reset. The NXP ROM answers even on a bricked unit, so recovery is robust.

Mode-switch recap (all reversible, confirmed working):
- Normal `1963:00d1` --(serial reboot cmd)--> ROM `1fc9:0135` --(load flashloader)-->
  `15a2:0073` --(blhost reset)--> back to normal. No power cycle needed.

---

# AUDIO CODEC IDENTIFIED: AKM AK4619 (2026-11-27)

From a teardown video (youtube 9-KTkGI2w54). Full part almost certainly **AK4619VN**.
This was the last research unknown; the rest is now engineering.

## AK4619VN facts (from AKM datasheet)
- 4-ch ADC + 4-ch DAC, up to 192 kHz, 32-bit. (Pedal uses 44.1 kHz.)
- **Control bus: I2C (<=400 kHz) or SPI.** One CAD pin sets the address LSB; fixed field
  0b0010000 -> 7-bit I2C address **0x10 (CAD=0) or 0x11 (CAD=1)**.
- **Audio interface: I2S / TDM, slave only.** So the RT1062 SAI is master and generates
  MCLK, BICK (bit clk), LRCK (frame clk); the codec follows.
- Needs MCLK+BICK+LRCK synchronous; eval examples use 24.576 MHz MCLK (48k family). At
  44.1 kHz the pedal's MCLK is a 44.1k multiple (e.g. 256fs = 11.2896 MHz / 512fs).
- PDN pin resets/powers it; registers init on PDN L->H. Register map 0x00..0x14
  (0x00 power mgmt, 0x01 audio format); 0x15..0x7F writes prohibited.

## Full signal path (now fully known)
guitar in -> AK4619 ADC -> I2S/TDM -> RT1062 SAI RX -> NAM inference (Cortex-M7)
         -> RT1062 SAI TX -> I2S -> AK4619 DAC -> output.
Codec control: RT1062 LPI2C -> AK4619 @0x10. Clocks: RT1062 SAI -> codec.

## What remains = pure engineering (no more unknown blockers)
1. Firmware bring-up: load to DTCM over SDP + enable OCRAM in startup (fixes milestone-1).
2. Confirm board clock/crystal (24 MHz) so USB + audio PLLs lock.
3. Discover exact pin routing: which LPI2C + pins to the AK4619 (scan for 0x10), which SAI
   + pins for MCLK/BICK/LRCK/SDATA, and the PDN / footswitch / LED / relay GPIOs.
   (IK's plaintext DCD may reveal some IOMUXC setup — worth checking.)
4. Write AK4619 I2C init + SAI I2S driver; pass audio through.
5. Port NAM; benchmark A2 Lite then A2 Full against the 44.1 kHz deadline.

## Feasibility: no remaining research blockers
RT1062 (600 MHz M7), secure boot OFF, 16 MB flash backed up + restorable, codec known and
I2C/I2S-standard. Custom NAM firmware is now a well-scoped embedded project.

---

# REFERENCE: Builty/TonexOneController (control-layer reuse)

An external ESP32-S3 USB-host controller for the ToneX One (Apache-2.0, (C) Greg Smith).
NOT about the pedal's internals (no i.MX RT / AK4619 / SAI / pins / schematic) — no help
for codec/audio bring-up. BUT a strong reference for OUR firmware's USB control layer later:
- `source/main/tonex_params.h/.c`: full 118-parameter model (NG, COMP, EQ, amp/VIR, reverb,
  modulation, delay + globals: BPM, INPUT_TRIM, CABSIM_BYPASS, TEMPO_SOURCE, TUNING_REFERENCE,
  BYPASS, MASTER_VOLUME, DIRECT_MONITOR) with names, min/max, type (SWITCH/RANGE/SELECT).
  Enum order == order the pedal sends them.
- `source/main/usb_tonex_one.c`: control framing + messages (0x7E HDLC, types 0x0306 state,
  0x0304 preset summary ~2KB, 0x0303 full ~30KB, 0x02 hello, 0x0309 param-changed). STATE blob
  offsets (input trim @15, stomp @19, cab bypass @20; from end: BPM@-4, slots A/B/C, bypass).
  Single-param set: header {b9 03 81 09 03 82 0A 00 80 0B 03} + {B9 04 <idx16> 88 <f32 LE>}.
- `MidiCommands.md`: MIDI CC -> action map (preset select 0-19, master/global volume, etc.).
Cross-references our own reverse-engineering (vit3k/tonex_controller is the protocol source).

---

# BOARD PHOTOS (2026-11-28): codec confirmed + signal labels found

User photographed the opened pedal. Key reads:
- Processor silk: **MIMXRT1061DVL6B** (RT1061, 600 MHz). SDRAM: Winbond **W9812G6KH-6**
  (128 Mbit) on EMC. Flash: Winbond **25Q128** (16 MB) on FlexSPI (SD_B1). Crystal: **24.000 MHz**
  (validates our clock config). A 2-row header links the MCU board to the analog/jacks board.
- Codec: **AKM 4619VN 303A** = AK4619VN, on the OPPOSITE side of the same MCU board, directly
  over/near the RT1061 (short through-board traces/vias).
- **IK labeled the inter-chip test points on the silkscreen**: `SDA`, `SCL` (=> codec is I2C
  controlled, NOT SPI), and `MCLK`, `BCLK`, `SYNC`, `RX`, `TX` (=> standard I2S/SAI:
  MCLK, bit clock, LRCK/frame = SYNC, RX = ADC->MCU, TX = MCU->DAC). Exactly our assumed path.

## Net effect on the I2C hunt
Confirmed I2C. EMC=SDRAM and SD_B1=flash are ruled out, so the codec's I2C is on one of ~5
candidate buses (AD_B0/AD_B1/B0): LPI2C1 AD_B1_00/01, LPI2C1 AD_B0_00/01, LPI2C2 B0_04/05,
LPI2C3 AD_B1_07/06, LPI2C4 AD_B0_12/13. Earlier scan read these "clean/empty" => codec likely
held in RESET (PDN low; our fw doesn't drive it). Remaining unknowns: which of the 5 buses, and
the PDN GPIO. Next: re-scan with explicit LPI2C clock-root setup (don't rely on board_init), and
attempt to wake PDN; or trace SDA/SCL/PDN from a sharp AK4619 macro.

---

# Test-pad survey from high-res photos (2026-11-28)

Source: 8 Fuji X-T3 photos (6240x4160) in `incoming/PCB Photos/` (git-ignored). Annotated
crops in `docs/board/`.

**SWD/JTAG: no dedicated debug port.** No labeled SWDIO/SWCLK pads, no 2x5/2x3 header, no
Tag-Connect footprint anywhere on PCB A or B. (The 2x8 through-holes on PCB A's top side are
the back of the through-hole USB-C receptacle, not a header.) There ARE ~8 unlabeled round
test pads on PCB A's bottom side near the RT1061/SDRAM/USB-C (`docs/board/A_bottom_unlabeled_pads.jpg`)
— factory test points, likely mostly power rails / boot or reset lines. SWD on RT106x defaults to
GPIO_AD_B0_06 (SWDIO) / AD_B0_07 (SWCLK); whether either is broken out to one of these pads is
unknown and can be checked with the logic analyzer + a pin-toggle firmware. Also still to check:
the JTAG_SMODE / SJC_DISABLE fuse bits in CFG5 (0x401F4460, already read by `tools/sdp_read.py`
but not decoded). => SWD is "maybe, unproven", not a plan to bet on.

**Logic analyzer: YES, the board is made for it.** PCB A's codec side has labeled, bare gold
~1 mm round test pads for every signal we need (`docs/board/A_top_audio_pads.jpg`,
`A_top_i2c_pads.jpg`):
- `SCL`, `SDA` — side by side next to "QR CODE AREA".
- `BCLK`, `SYNC`, `TX` (silk box beside the encoder), `RX`, `MCLK` (next to the AK4619).
  Six pads around the encoder/codec for five labels; exact pad<->label pairing to be confirmed
  by the pin-ID firmware (one pad may be an extra/unlabeled line, possibly PDN).
That is 7 signals + GND = an 8-channel LA exactly.

Practical notes:
- Pads are flat: grabber hooks won't grip them. Solder short 30 AWG wires (pads are large and
  easy) or use spring/needle probes. GND: USB-C shell or a mounting-hole ring.
- Codec side of PCB A faces outward when A and B are mated, so the pedal can run assembled
  (keeps PCB B's power/analog path intact) with wires routed out.
- A 24 MHz FX2-class LA: I2C and SYNC trivially; BCLK (~2.8–3.1 MHz) fine at 24 MS/s with few
  channels enabled; MCLK (~11–12 MHz) is at/above Nyquist — expect "it's toggling", infer its
  rate from BCLK/SYNC ratio instead.

Plan with LA: (1) capture stock boot on SCL/SDA → AK4619 address + full register init; (2)
capture BCLK/SYNC/TX/RX → sample rate, TDM/I2S format; (3) run a pin-ID firmware that makes
every safe GPIO emit its own pad name as slow open-drain UART → probe each pad, decode, done:
that maps I2C bus, SAI pins and (if exposed) SWD pads in one pass.

---

# MILESTONE 2 DONE: AK4619 codec reached over I2C (2026-11-29)

**How it was found.** A logic analyzer + "pin-ID" RAM firmware (every GPIO UART-broadcasts its
own pad name; probe a test pad, decode, read the pin) mapped the audio pads. Then the decisive
trick: **the stock firmware's IOMUXC setup survives the jump into the ROM loader** (IK's
reboot-to-bootloader does not reset IOMUXC; GPIO DR/GDIR do get reset). A RAM image that copies
all pad mux/config registers *before* board_init (`fw/iomuxdump`) captures IK's real pin map.
Raw snapshot: `captures/iomux_snapshot.txt`.

**IK's pin map (from the snapshot, cross-checked with the analyzer):**
| Function | Pad | Mux |
|---|---|---|
| Codec I2C SCL / SDA | **SD_B1_11 / SD_B1_10** | LPI2C2 (ALT3, SION) |
| Codec MCLK (generated) | B0_01 | QTIMER1_TIMER1 — also fed back to... |
| SAI1 MCLK input | B0_13 | SAI1_MCLK |
| SAI1 RX_SYNC / RX_BCLK | B0_14 / B0_15 | SAI1 (RX clocks are the master clocks) |
| SAI1 RX_DATA00 / TX_DATA00 | B1_00 / B1_01 | SAI1 |
| QSPI flash | **AD_B1_08..15** | FlexSPI A secondary pins (NOT SD_B1!) |
| SDRAM | EMC_xx | SEMC |
| Debug UART | AD_B0_12 / AD_B0_13 | LPUART1 TX/RX |
| JTAG/SWD + SWO | AD_B0_06/07/08/11, AD_B0_10 | JTAG (still enabled), ARM_TRACE_SWO |
| Knobs/LEDs (likely) | AD_B1_00-03, B0_03-05, B0_09-11, B1_09, B1_11 | QTIMER2/3/4 |
| GPIO (PDN / buttons?) | AD_B0_03/04/05/09, B1_03, B1_08, SD_B1_04/05 | GPIO |

**Codec answers:** LPI2C2 on SD_B1_11/10, address **0x10**, register file 00-14:
`37 fd 1c 00 22 22 30 30 30 30 22 00 00 00 18 18 18 18 04 05 0a` (structured: ADC vols 0x30,
DAC vols 0x18 — real, still holding IK's config). PDN pin not yet confirmed (answered with
AD_B0_03 driven high, but likely awake regardless).

**Why it took so long (lessons):**
- Assumed the flash was on SD_B1 (usual layout) and excluded SD_B1 from scans. Wrong: IK uses
  FlexSPI's secondary pins on AD_B1. The very first LPI2C scan *did* show acks on LPI2C2
  SD_B1_11/10 and they were dismissed as flash noise.
- `lpi2c_ack()` gives a misleading every-other-address ACK pattern on this bus; trust register
  reads, not ACK scans.
- The bit-bang scanner's first "found" was a false positive: B0_13 carries MCLK (fed back to
  SAI1_MCLK), and sampling a clock looks like ACKs. Verify with structured register reads.
- The SDP ROM refuses/crashes on READ_REGISTER of IOMUXC (fuses were fine).
- SCL/SDA test pads tore off: stiff 24 AWG solid Cat5 wire levers pads off. Use probe touches
  or 30 AWG wire-wrap with strain relief.

---

# Milestone 3 (audio) status — 2026-11-29

> Historical, with underpowered analog rails. TX FSE=1 and the output-routing
> conclusions here must not override the clean, powered-rail test on 2026-11-30.

**Working:** our RAM firmware runs IK's audio interface: audio PLL 722.5344 MHz → SAI1 root
11.2896 MHz → MCLK out on B0_13 (GPR1 SAI1_MCLK_DIR=1), SAI1 RX master + TX sync, TDM128
(4×32-bit slots, sync 1 slot wide), 44.1 kHz. Codec (AK4619 @0x10 on LPI2C2) keeps IK's config.
- RX: FSE=0 (codec SDTO MSB at sync). Guitar = slots 1 and 2 (identical); slots 3/4 = steady ~-19 dBFS.
- TX: needs FSE=1 (codec SDIN wants MSB one bit after sync); without it samples >-6 dBFS wrap.
- TX FIFO must be pre-filled (24 words) + FCONT, else a startup underrun rotates slots per load.
- Output slots: slot1 → jack L, slot3 → jack R, slots 2/4 not on the jack.
  **Re-confirmed by ear 2026-11-30 with the powered analog stage** (A2-Lite playing,
  clean TXFSE=0 profile, DAC1R/DAC2R muted): pattern P1 (slot 1 only) → "left only",
  P3 (slot 3 only) → "right only". The TRS output is true stereo; we send mono to both.
- Input path verified clean (captured strum: smooth waveform, idle noise -102 dBFS RMS).

**Not working yet: the analog output stage is unpowered/starved.** Measured objectively with
pedal OUTPUT → server rear Line In (tools/linein.py, tools/gpio_sweep.py, tools/pad_sweep.py):
- Output is ~-55 dBFS and *flat* regardless of digital level (0…-36 dBFS) and of DAC volume
  0x00…0x30 → clipping at a tiny swing; THD+N ≈ -5 dB. With DAC vol ≥0x60 it goes silent, so the
  DAC path itself is alive; the op-amp stage after it is starved. (Ear tests were misleading:
  what was "heard" was this clipped residue + digital crosstalk.)
- **AD_B0_03 LOW** (active-low, externally pulled up) → +26 dB L / +16 dB R and much less distortion:
  an output enable/unmute. Still ~40 dB short.
- **B1_04 LOW** kills audio persistently (USB stays up) → very likely codec **PDN** (pulled up).
- **SD_B1_08 HIGH reset the whole pedal** (power/reset related) — avoid; possibly the analog
  supply/boost enable with an inrush brown-out, or a reset/watchdog line.
- No other safe GPIO pad (AD_B0/AD_B1_00-07/B0/B1/SD_B0/SD_B1_00-07, EMC_41) raised the level.
- PCB B: OPA1678 ×2, NE5532 ×2, switching regulator "HY3rT" (SOT-23-6) + inductor (likely the op-amp
  rail boost), DC jack. Remaining suspects for the missing rail: a QTIMER output clocking a charge
  pump (IK drives QTIMER2/3/4 on 12 pins), SD_B1_08/09, GPIO5/SNVS pins.

**Remote follow-up (same day):**
- **B1_04 = codec PDN, held only by the pad keeper** (no external pull): driving it low and releasing
  leaves the codec powered down (I2C dead). Must be driven HIGH (then rewrite codec config).
  The first pad sweep was invalid after B1_04; redone with B1_04 high: B1_05..B1_15, SD_B0_00..05,
  SD_B1_00..07, SD_B1_09 — no effect at either level.
- QTIMER square waves 50k/100k/250k/500k/1M/2M on all 12 of IK's QTIMER pads (counters verified
  running; pad output not directly verified): no effect on the output.
- Method note: SION does NOT make GPIO PSR read a pad in a non-GPIO mux mode (it enables the selected
  ALT function's input path). The earlier "MCLK/QTIMER self-check read 0 toggles" proved nothing.
- Remaining candidates: SD_B1_08 (resets the pedal when driven), combinations/sequences, GPIO5/SNVS
  pads, or a signal needing a specific waveform. Next step is observational (analyzer on stock).

**Next:** map the A↔B 2×10 header with pin-ID (probe-touch each header pin) and, on stock firmware,
record each header pin with the logic analyzer → identifies the analog-board enables/clocks.

**Multimeter + more tests (2026-11-29 evening):**
- PCB B underside has labeled test points TP1..TP24. Stock-firmware DC readings (vs ground):
  TP1/2/4/5 ≈1.42 V, TP6 2.69 V, TP7/12/13/18 1.62 V (≈VCOM), TP20/21/23 ≈3.25 V,
  **TP22 −6.54 V, TP24 +7.40 V** (op-amp ±7 V rails), others ≈0.
- Under our firmware: **TP24 1.93 V, TP22 +0.47 V, TP6 0.49 V → the ±7 V analog rails are OFF.**
  This is the root cause of the quiet/distorted output.
- **SD_B1_08 LOW → full power-on reset** (SRC_SRSR IPP_RESET_B set after a cleared register),
  ~0.5 s after the edge, with output thumps → most likely a **power-hold line (keep HIGH)**, not the
  rail enable. PWM soft-start did not change it. SD_B1_08 HIGH: no effect.
- Still unknown: the ±7 V enable. Untested: SNVS pads (WAKEUP / PMIC_ON_REQ / PMIC_STBY_REQ,
  GPIO5), combinations/sequences.

---

# Rail hunt update + remote desk bridge (2026-11-29)

> Historical negatives below did not rule out a GPIO rail enable. Direct pin-ID
> on the LWW gate subsequently identified AD_B0_00 and enabled both rails.

**TP23 pin-ID (logic analyzer):** probed TP23 while the pin-ID firmware broadcast each pad name.
MCLK pad decoded cleanly as **B0_01** (control, proves the rig), **TP23 stayed a steady HIGH** =>
TP23 is NOT one of the 70 CPU pads pin-ID covers (AD_B0/AD_B1/B0/B1/SD_B0). It is a supply/enable
node driven by another chip, not a processor GPIO.

**Rail voltages by state (multimeter):**
| State | TP23 | TP24 (+7V) |
|---|---|---|
| ROM loader (no app) | 1.73 | 1.5 |
| our RAM firmware    | 2.14 | 1.93 |
| stock               | 3.24 | 7.40 |
Rail is OFF before any app runs => **stock actively switches it ON**; our firmware does not. Our
firmware nudges TP23 up a little (1.73->2.14) just by bringing up clocks/codec.

**IK bootloader (plaintext, 0x60000000-0x60004000) disassembled:** only pin work is drive AD_B0_05
HIGH and read SD_B1_04 (a button). The main app (0x60004000+) is BEE-encrypted, unreadable.

**All-timer-pins test (NEW, strong drive, measured on TP23 directly):** drove ALL 12 of IK's QTIMER
pads at a strong 250 kHz square wave simultaneously (fw cmd `!E3`). **TP23 did not move (2.14).**
Earlier timer sweeps only watched Line In audio; this watched TP23 and is a clean negative =>
the rail driver is not a charge-pump clock on any IK timer pad. (fw also gained `!j`/`!J` for
single-pin strong square / variable-duty PWM, and `!M<8hex>` read-only register peek.)

**Rail enable now ruled out:** all 8 GPIO-mode pads, all 12 timer pads (clock + strong), SNVS pads,
SD_B1_08 (power-hold). TP23 is not a CPU pad. Leaning toward: the converter's enable/feed is gated
by a chip (load switch / the SOT23-6 "HY3rT" converter's own EN), not a direct CPU GPIO toggle.

**Remote desk bridge (home-pc, Windows, over Tailscale):** pedal now plugs into home-pc at the
user's desk; this server drives it over Tailscale SSH. Set up: SSH key ~/.ssh/<ssh-key> trusted
on home-pc (user john), Python 3.12 + pyserial + spsdk installed, desk kit + con.py in
%USERPROFILE%\tonex. SDP works over HID on Windows with no Zadig. Helper: `tools/pc.sh`
(con/load/put/ps/sh). Only text crosses the link, so the analyzer (once PulseView is installed on
home-pc) runs locally and stays fast. Pedal console = COMx (cafe:4007); stock = COM3 (1963:00d1).

**Excluded-pad test (2026-11-29, via bridge + meter):** drove the pads the earlier Line-In sweep
skipped because they had dedicated functions but are idle under our RAM firmware -- flash
AD_B1_08-15, JTAG/SWO AD_B0_06/07/08/10/11, UART AD_B0_12/13 -- all HIGH at once. TP23 unchanged
(2.15), TP6 unchanged (0.49). => Combined with the broad pad_sweep, EVERY safely-drivable CPU pad
is now ruled out as the rail enable. The only untested pads are the audio-critical ones (MCLK/SAI
B0_01/13/14/15, B1_00/01, codec I2C SD_B1_10/11) and the power-hold pins. The rail is not switched
by a plain GPIO. Leads: TP6 is high in stock (2.69) / low in ours (0.49) -- but may be cause OR a
downstream effect of +7V; pin-ID on TP6 (needs analyzer) would disambiguate and, if it's CPU-driven,
name the pin. TP23 is a gated 3.3V (load switch output, likely on PCB A) feeding the HY3rT boost VIN.

**TP6 pin-ID (2026-11-29, via home-pc analyzer):** MCLK-pad control decoded B0_01 cleanly (89x at
250 kHz) => rig/analyzer/decoder all good. TP6 capture showed a signal but NO decodable pad name at
any baud (9600/19200/38400/4800/115200); TP6 sat mostly below the LA threshold (~0.5 V) with noise.
=> TP6 is NOT a processor pin; it's an analog node (a downstream EFFECT of the +7V rail, not its
cause). Both TP23 and TP6 are confirmed non-CPU. The rail enable is not reachable as a CPU signal at
any test point we have. Next ideas: capture stock's I2C init at boot (SCL/SDA labeled on PCB A) for a
power/enable command we don't send; and read the codec's full register map (0x15+) for a control bit
stock sets that we don't replicate (codec keeps IK config until our rewrite).

**Full codec register map (2026-11-29, fw cmd !I, codec holding stock config):** 0x00-0x14 =
`37 fd 1c 00 22 22 30 30 30 30 22 00 00 00 18 18 18 18 04 05 0a`, 0x15-0x3F = all 0x00. No register
or GPO beyond 0x14; our firmware already replicates 0x00-0x14 exactly. => The codec is NOT the hidden
rail enable.

RAIL HUNT SUMMARY (all ruled out): every drivable CPU GPIO, all 12 QTIMER pads (clock+strong),
SNVS pads, SD_B1_08 power-hold, TP23 & TP6 (both analog nodes, not CPU pins), and the codec register
set. The +7V/-6.5V rail enable is not reachable as a CPU signal and not an I2C/codec command we can
see from our side. Best remaining lead: capture stock's I2C bus (SCL/SDA, labeled on PCB A) DURING
power-on to catch any write to a hidden power/load-switch chip (our live I2C scan found only the
codec@0x10, but a boot capture is more thorough). Pragmatic alternative: the analog rail is only
needed for loud/clean ANALOG output; the digital NAM path (ADC->SAI->DSP->SAI->DAC) can be developed
and validated via digital capture / Line In without it, and the rail solved later (possibly a hardware
EN jumper once the HY3rT converter is identified).

**I2C boot-capture attempt BLOCKED (2026-11-29, home-pc analyzer):** the SCL/SDA test pads on PCB A
tore off earlier; user scraped copper + exposed the vias. Verification (drive I2C from our firmware,
20 codec reads, capture D0=SCL/D1=SDA): both lines read static (high when probes float, low when
pressed into the holes = hitting a ground plane), ZERO I2C edges, while the codec reads still
succeeded. => The test-point taps are electrically dead; the codec bus itself is fine. Without a good
I2C tap, the stock-boot I2C capture can't be done from these pads. Not pursuing finer taps (codec
pins / pull-ups) on the damaged board; live bus scan already found only codec@0x10, so payoff was low.

RAIL HUNT PAUSED. Everything reachable from the processor/firmware side is exhausted (all GPIOs,
timers, SNVS, power-hold, codec regs; TP23 & TP6 are analog nodes). The +7/-6.5V enable is a
hardware-level signal we can't reach non-destructively. Recommended: treat the analog rail as a
bench/hardware task (e.g. ID the HY3rT converter and jumper its EN) and PIVOT firmware work to the
NAM/DSP port, which runs on the working digital path (ADC->SAI->DSP->SAI->DAC) and is validated via
digital capture / Line In without the analog rail at full strength.

# I2C BOOT CAPTURE SUCCEEDED (2026-11-30, home-pc analyzer)

> The captured transactions remain useful evidence. The subsequent inference
> that the rail could not be enabled in firmware was disproved by the LWW-gate
> pin-ID and `!G042H` measurement. EEPROM contents are not required to enable it.

Captured stock's power-on I2C by probing the SCL/SDA vias (pads torn off; probed the plated via
barrels, taped in place, power-cycled at the PC end). The fx2lafw clone won't stream long or
continuous (caps ~2 s, --continuous exits instantly), so the working method is a LOOP of back-to-back
`--samples 2000000 -O binary -o cN.bin` captures (each a reliable 2 s) covering ~30 s; power-cycle
once during it; scan all for activity. Decode raw binary on the server:
`sigrok-cli -I binary:numchannels=2:samplerate=1000000 -i cN.bin -P i2c:scl=D0:sda=D1 -A i2c`.

RESULT - stock boot I2C has exactly TWO devices:
- **0x10 = AK4619 codec**: register writes match our config exactly (00=37,01=FD,02=1C,0A=22,14=0A,...).
- **0x53 = an EEPROM (NEW, never seen before)**: stock writes 2-byte address `00 00`, reads a 25-byte
  block `<25 per-unit bytes, not published>`. 24C-series style
  (16-bit addressing). Holds IK device config/calibration/ID. Our earlier bus scan missed it.

=> The +-7V rail is NOT enabled via I2C (no power-management chip on the bus; the EEPROM read is
read-only data; codec config matches ours). Combined with all prior negatives, the rail enable is
DEFINITIVELY a hardware-level signal, not anything reproducible in firmware. Rail hunt concluded on
the software side. Follow-ups: (1) dump the full 0x53 EEPROM via our firmware's working LPI2C2 (it may
hold presets/cal useful later); (2) pivot firmware to the NAM/DSP port; (3) rail = bench hardware task.

**TP23 pin-ID RE-CONFIRMED (2026-11-30, good taped contact):** re-ran with the reliable setup +
proper control. MCLK control decoded B0_01 ~160x in all 4 captures (contact/analyzer/decode all good);
TP23 stayed static-high, no pad name. => TP23 is definitively NOT a processor pin (earlier result was
correct, not a contact artifact). Rail enable conclusively a hardware signal; software avenues fully
exhausted.

---

# Rail and clean stereo audio resolved at runtime — 2026-11-30

Direct continuity established LWW drain → S5B gate and S5B drain → G6B VIN.
Pin-ID on the **LWW gate**, rather than on a supply test point, decoded
`AD_B0_00` 101 times in a 2-second capture. Driving this pad HIGH restored the
stock-like positive and negative rails. No jumper was fitted.

The initial audible CFW signal still sounded fuzzy. Digital zeros were silent;
a −36 dBFS internal tone was clean. With only the left output active, changing
TX FSE from 1 to 0 produced clean guitar. Enabling all four slots then made the
sound disappear; keeping TX FSE=0 and muting DAC regs 0F/11 restored clean guitar
in both ears. The user explicitly confirmed this through wired Sony XM4s.

Complete working state and remaining integration work:
[2026-11-30 rail/audio handoff](docs/2026-11-30-rail-audio-handoff.md).

After the user requested documentation and an EEPROM backup, the only functional
source addition was the read-only `!h` dump command and its host capture tool.
The audio startup defaults were not silently changed. Two identical, CRC-checked
64 KiB EEPROM address-window reads were saved under ignored
`backups/eeprom-53-2026-11-30/`, with copies on home-pc. SHA256:
`e201006bd38b081bd3d9958433d496947b983f976c077bbb2eaef71500121849`.
The window repeats every 16 KiB; only the 25-byte record at 0000–0018 is non-FF
per region. Physical model/capacity remain unconfirmed. After the dump, the
clean settings were restored and the user again confirmed clean audio in both
ears. See the handoff for backup filenames, first-16-KiB export and validation.


# Automatic startup, controls and isolated NAM feasibility — 2026-11-30

The known clean configuration now initializes automatically with a full codec
PDN reset, register readback and fail-muted loader verification. The final
normal RAM image passed five repeated stock-to-RAM loads. Bounded sample gain,
paired DAC volume and explicit mute controls passed 20 hardware checks; four
4,096-sample captures matched expected integer gain/mute outputs. The earlier
controls image passed a 30-minute idle continuity run with no reported FIFO/I2C
errors or resets. Subsequently, two physical power cycles/fresh loads of the
final normal build passed verification; the user confirmed "clean in both ears"
after each. Detailed playing/level and startup-pop observations were not
separately reported. See the
[Claude continuation handoff](docs/2026-11-30-claude-handoff.md).

A small upstream NAM LSTM fixture matched the host reference and the Cortex-M7
kernel outputs. Its maximum observed isolated 32-sample inference cost was
89,224 cycles at 600 MHz, or 22.306% of its 48 kHz model deadline. This is not
live NAM: audio remains 44.1 kHz, and block scheduling/sample rate still need
implementation and validation. A 4 KiB minimum stack replaces the EVK's 2 KiB
request; the benchmark observed 2,484 bytes used. Stock flash/EEPROM remain
unchanged. Exact image hashes, source archives, limitations and next steps:
[AFK implementation progress](docs/2026-11-30-afk-progress.md).
