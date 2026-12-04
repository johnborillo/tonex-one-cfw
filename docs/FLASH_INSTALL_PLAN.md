**Update (2026-12-04): slot A = `289b4585…`** (ELF `871b9739…`, branch `output-level`): saved pedal output
level, parameter 0x03 (0..+18 dB on top of the native −18 dB; [EFFECTS.md](EFFECTS.md)). RAM test first, then
through the installer exe's `flash-install` in the kit `C:\ToneX-NAM`: dry run passed, install passed (image A
102,388 bytes, readback ok, selector accepts, boot sector already NAM, changed only `0x60fc0000`-`0x60fd8000`).
Boots NAM from flash with both saved amps and settings.
**Update (2026-12-03, later): guided installer** (`deskkit/tonex_nam_installer.py`, packed as
`ToneX-NAM-Installer.exe` by `tools/make_installer.py`). Same tools underneath (`flash_readonly.dump`, then
`flash_install` dry run, then the real run), with every safety check unchanged. It takes the flashloader
and `fcfb.bin` from the user's TONEX app, backs up the pedal, accepts only the known stock sector
(`ea2f5463`), and builds the NAM boot sectors on the user's PC from that sector (`sel_image.nam_sector`;
reproduces the two live sectors byte for byte), so the download holds none of IK's bytes. Menu: install or
update, ToneX default, restore stock, backup only. Tested: unit tests with fakes, the exe built on the desk
PC (spsdk 3.14.1, PyInstaller 6.22.3), its `-m spsdk.apps.*` stand-in, finding IK's files, `fcfb.bin`
identical to the hand-made one, and a clean stop when the app is open. On the pedal (exe, `--dry-run`): an
empty kit made a 16 MB read-only backup in 83 s, saw NAM already installed and stopped asking for the original
sector; with the original sector in the kit it built both boot sectors (`aba93066…`, `122e46d9…`, equal to the
live ones) and the dry run passed (80 s, pedal back in NAM by itself). That run found two packaging bugs, now
fixed: libusbsio's DLL wasn't bundled (`--collect-all libusbsio`), and spsdk's stderr notes reached the screen.
Real install through the exe (owner's go-ahead, same firmware as installed, slot A): 224 s including the
dry run; image A written (102296 bytes, readback ok, selector accepts), boot sector already NAM (not
rewritten), after-dump real changes none (IK 0x140000 unstable as always), `INSTALL STEP PASSED`. The pedal
booted NAM from flash with both saved amps (A "TF DC30 CH2 EF86 1 - Top Boost", B "61 Pro Amp H30 OD"),
stereo and A's +3.0 dB output intact.
First install from stock through the exe (owner's go-ahead, same evening): option 3 restored the stock
boot header (243 s, boot sector readback ok, no real changes, stock ToneX enumerated). Then option 1 from
an **empty kit**, saying yes to "Try it first": backup, classified stock, original sector kept, sectors
built (`aba93066…`/`122e46d9…`), RAM try, dry run, install, all passed (341 s). On the first attempt the
pedal then started ToneX once: leaving the RAM try went through `desk_load.leave_cfw`, whose `!sBTT`
("ToneX next") nothing clears on a stock pedal (no selector yet), so the flag (SNVS `0x5e1c0120`) outlived
the install and the new selector honoured it. The flash was right (option 4's read-only backup + reset then
booted NAM, `SEL st=5e1c0000 pedal=1`). Fix: the installer ends the try with a plain reset (`!q`); rerun
from stock showed `0x5e1c0020` before the install and the pedal came straight back in NAM with both saved
amps. Recording the how-to video then cycled stock → NAM three more times through the exe (option 3 off camera,
option 1 from an empty kit with "Try it first"): every restore and install passed, and the pedal ended in NAM with
both saved amps each time. The real write takes 2-3 minutes (whole-flash reads before and after); the installer
said "about a minute" and now says "2-3 minutes".
The last two paths (owner's go-ahead, 2026-12-04, kit `C:\ToneX-NAM`): **Save amps through the exe**, clicked
in the current app build (portable, `TONEX_KIT` pointing at the kit, which has the exe and no Python files): the
app ran `ToneX-NAM-Installer.exe flash-install ...`, which ran its own `-m spsdk.apps.sdphost`; capture bank
written (57600 bytes, readback ok), no flash changes (same amps as stored), `INSTALL STEP PASSED`, "Saved", pedal
back in NAM (172 s). It also showed `desk_load.sdphost()` preferring an `sdphost` on PATH (the desk PC's Python);
the frozen exe now always runs its own. **Option 2** (ToneX default): dry run, then the boot sector only
(`0x60001000`, readback ok, the one changed sector), stock ToneX enumerated, `passed` (151 s). **Option 1** then
put NAM back as the default (no try): again only `0x60001000` changed, and the whole flash hash equals the one
before option 2 (`0786a702…`); NAM from flash with both saved amps. The installed app on the desk PC (0.1.0 of
2026-12-03 18:34) predates the exe support and still uses Python; a release must ship the current app build.
**Update (2026-12-03): slot A = `b4753daf…`** (ELF `bdf1e27d…`, branch `eq-cab-ir`, uncommitted): 10-band EQ
(pre/post), cab IRs (two 1024-tap slots), EQ spectrum analyzer (`!sSP1`). Before install: RAM test + 25 min soak with
the analyzer streaming (90% level and the edit run passed, worst real block 85.85%, `deskkit/soak-runs/spx-1`).
Install passed (dry run, then readback ok, selector accepts, real changes none; IK 0x140000 unstable as always);
boots NAM from flash (`SEL pedal=1`), bank amps A/B and saved settings restored, analyzer answers from flash.
(Then, a `--dry-run` left the pedal in the flashloader (15a2:0073); it now resets the pedal itself.)
Pedal tests on this install (`captures/flash/2026-12-03/freeze-save-watch.log`, read-only `deskkit/pedal_watch.py`):
freeze (ALT 3 s) ignored knob moves, ALT taps did nothing, the footswitch still changed mode; unfreeze put all
knobs in pickup (`live=0000`). ALT + footswitch 2 s saved to flash (flash record seq 2 → 3); after a USB replug
(`uptime_ms=71`) amp A treble +12 dB came back, unfrozen, not bypassed, master knobs at their physical positions.
**Update (2026-12-01, late night): slot A = `fdb43950…`** (commit `95f88d4`): hall modulation + low
decay, reworked spring, MTR `chg=` change counter for the app. Install passed (readback ok, no real
changes); boots NAM from flash, saved settings v3 restored (new 0x36-0x38 at defaults), tx=0, guard=0.
**Update (2026-12-01, night): slot A = `8987a43e…`**: audio by eDMA (4x the stall margin) and the USB
interrupt below audio: the start-up blip is gone (3 of 3 clean power-ups by ear; counters tx=0,
guard=0, rearms=0; worst audio interrupt 4.3k cycles, was 35.7k). Before that, `4a394ba0…` (USB
priority only, partial). Earlier:
**Update (2026-12-01, evening): slot A = `de825ffd…`**: 0.1 dB per-amp values, spring reverb, compressor
meter, bypass parameter, settings v3 (the v2 save was converted on boot). Earlier today:
**Update (2026-12-01, later): slot A = `f535de28…`**: real-flash saves armed at every flash boot; the save
gesture verified across a power cycle. Before that:
**New firmware (2026-12-01): INSTALLED** (`nam-a-dev.bin`, sha `9d1683ef…`): freeze mode, save gesture,
parameter registry, effects (off by default), kernel options 7f (stereo ~60-63% vs ~76%). First real
settings save from the running firmware passed and survived a power cycle. Backup before install:
`89a7f69c…`. Evidence: `captures/flash/2026-12-01/install-and-first-save.json`.

# Permanent install plan: NAM pedal with ToneX fallback — no brick

**LEDs + ALT layers (2026-11-30): INSTALLED** (`nam-a-alt.bin`, sha `06b686f6…`): knob LEDs show
the mode (A green / B red / stereo blue / dark = bypass); ALT cycles normal → amp A → amp B with
per-amp level/drive/bass/treble and pickup; footswitch hold = ToneX after 5 s (white ALT
warning from 1 s). LED map: `captures/controls/2026-11-30/leds-map.json`. User power-cycle: all good.

**Pedal controls (2026-11-30): INSTALLED.** Slot A = controls firmware (`nam-a-ctl.bin`, sha
`16e9d100…`). Big knob = volume, left = drive, middle = bass, right = treble; footswitch tap =
cycle A/B/stereo, ALT+tap = bypass, hold 2 s = ToneX for the session. User power-cycle test:
all good. Mapping/evidence: `captures/controls/2026-11-30/controls-map.json`.

**Captures in flash (2026-11-30): INSTALLED — the pedal powers up into the user's stereo amps.** Bank at
0x180000 (outside BEE, verified), firmware loads it in pedal mode, app "Save amps to pedal".
See [CAPTURE_BANK.md](CAPTURE_BANK.md). Next flash write (needs approval): slot A ←
`nam-a-bank.bin` + the bank, one installer run.

**G6 — PASSED 2026-11-30: the pedal now powers up as NAM.** Boot sector = NAM-default selector
(`aba93066…`), slot A = pedal-mode image with watchdog (`d47f7d1c…`). Verified: reset and real
power cycles → NAM pedal mode with sound (user: clean guitar); watchdog reset proven
(`SRSR 0x12`); app "Back to ToneX" (`!sBTT`) → ToneX; app "Start NAM" from the flash NAM →
RAM image; hold-and-plug → ROM loader. Evidence `captures/flash/2026-11-30/g6-tests.json`,
`g6-slotA-20261130/`, `g6-install-20261130/`.
How to switch: ToneX for one session = app "Back to ToneX" (next power-up is NAM again).
ToneX as default again = `flash_install.py --boot-sector boot-sector-nam-tonex-default.bin`;
stock boot header = `--restore-stock`; anything stuck = hold footswitch while plugging in.
IK firmware updates rewrite the boot header → ToneX-only until NAM is re-installed (no brick).
Next: captures stored in flash (boot straight into your amps), footswitch "hold → ToneX",
app buttons for boot default / restore.

**G5 — PASSED 2026-11-30 (ToneX default).** Install wrote slot A + the ToneX-default selector
sector exactly; the installer's stop was IK's crash-log sector `0x140000`, which already read
unstably before any G5 write (half-programmed cells from an interrupted IK write; diagnosis in
the G5 handoff). Boot tests on the real flash boot: plug-in → ToneX; IK's loader request →
ROM loader (selector writes nothing); `!sBTN` → **NAM from flash** (state `5e1c0060`, audio
running, slot read fine through XIP so BEE does not cover it); `!sBTT` → ToneX; hold-and-plug →
ROM loader; plug-in → ToneX. Evidence `captures/flash/2026-11-30/g5-boot-tests/result.json`.
`flash_install.py` now tolerates a mismatch only in IK-written sectors (0x140000–0x14FFFF,
0x151000–0x15FFFF, presets) and only if three re-reads disagree; anything else still stops it.
Not yet: listening test of NAM booted from flash; G6 (NAM default) needs a watchdog first.
The older status notes below are kept as history.

**G6 prep (2026-11-30):** NAM DSP builds now (a) enter **pedal mode** when the selector started
them from flash (state reason 6/7, consumed at start): 48 kHz, deferred path in bypass, fixed
−18 dB native output, output ON, no diagnostic timeout; (b) run an **8 s WDOG1 watchdog** fed
by the main loop (`!sBTH` hangs on purpose to test it); (c) `!sROM` goes through a reset with
IK's loader request (the ROM loader must never run with the watchdog armed). PC side:
`desk_load.leave_cfw()` leaves our firmware with `!sBTT` (ToneX next) and falls back to `!q`;
used by `desk_load.load`, `flash_readonly.enter_sdp` and the app's "Back to ToneX".

**Latest valid cold test:** fresh RAM flashloader with exact G4 IK option words
passed known FCFB, installed boot-sector and full padded-slot-A checks, but all
five journal reads differed. Cold start does not resolve the journal readback
issue. Script stopped before full dumps; no additional flash writes/reset.
G5 remains stopped, with hardware-recovery-latched RAM flashloader running.
Current evidence: `captures/flash/2026-11-30/g5-cold-ikfresh/summary.json`.

**Latest diagnostic caveat:** the first cold stock-FCFB reader returned constant
0xDD data, including the known header; its matching dumps are invalid and must
never be used for restoration. G5 remains stopped. Fresh G4-path reader with
mandatory known-header checks is staged; user has been asked to cold-reconnect
into hardware recovery again. Details in the current G5 handoff.

**Read-only follow-up:** user-approved repeat journal reads returned seven
different hashes without erase/program/configuration/reset commands. Current
flash readback is unstable; the original mismatch cannot yet establish what
changed in storage. G5 remains stopped, with no boot tests or further writes.
See the latest G5 handoff update (private working notes, not published) and
`captures/flash/2026-11-30/g5-journal-recheck/summary.json`.

**Current G5 state (Codex, later 2026-11-30): STOPPED, not passed.** User approved
G5; slot A and the ToneX-default boot sector were written/read back correctly,
but full-flash verification found an unexpected 24-byte difference in IK journal
sector `0x140000`. Installer stopped without reset; no further device work or
flash writes followed. Pedal remains in the RAM flashloader. See
G5 stop report (private working notes, not published) and
`captures/flash/2026-11-30/g5-stopped/result.json`. Wait for user direction;
do not proceed with boot tests/G6 or silently waive this difference. The status
and gate descriptions below retain the original pre-install context.

Status: **G0–G4 passed (2026-11-30); flash still byte-identical to stock. Next: G5 (needs the
user's go-ahead).** Written 2026-11-30 after
read-only investigation. Every step that writes flash is behind a gate that needs the
user's explicit go-ahead, and each gate first proves the way back.

Goal (user): the pedal boots into NAM without a PC, can still run ToneX when wanted,
and every change is reversible. "All this work can't result in a brick."

## 1. Verified facts (read-only, 2026-11-27 and 2026-11-30)

| Fact | Evidence |
|---|---|
| Chip RT1062, secure boot (HAB) **open**, no SRK fuses | SDP fuse read 2026-11-27; `SRC_SBMR2=0x19` today |
| Boot mode = **boot from fuses** (`BMOD=00`, `BT_FUSE_SEL=1`); boot device FlexSPI NOR with **encrypted XIP (BEE) enabled** (`BOOT_CFG0=0x702`) | ROM READ_REGISTER today (`deskkit/flash_readonly.py`) |
| No redundant/secondary boot configured (fuse `0x6E0 = 0`) | same |
| The ROM USB loader (SDP) works and is not fused off | used routinely |
| NXP: in every boot mode, a **failed flash boot falls back to the serial downloader** (built into the ROM, only an eFuse can disable it) | [NXP community, RT1060](https://community.nxp.com/t5/i-MX-RT-Crossover-MCUs/i-MX-RT1060-Serial-Internal-Boot-Mode-with-LPUART1-Connected-to/m-p/1919038) — documentation, **not yet observed on this unit** |
| RT1062 ROM API has `runBootloader` (enter SDP from software) and a NOR flash driver | NXP SDK `drivers/romapi/fsl_romapi.h` (`FSL_ROM_HAS_RUNBOOTLOADER_API 1`, tree at `0x0020001C`) |
| Flash: 16 MB, **4 KB erase sectors**, 256 B pages | IK FCFB in the backup |
| Layout: `0x0000` FCFB + **this unit's BEE key blob @0x400** · `0x1000` IVT + boot data + **1 KB DCD** (clocks, pin mux, SDRAM init) · `0x2000` IK bootloader (plaintext XIP, entry `0x600023D9`) · `0x10000–0x6FFFF` encrypted app · `0x130000–0x15FFFF` IK settings journal · `0x200000–0xFBFFFF` presets/models | backup analysis |
| **Free and untouched by ToneX** across 3 days of use: `0x160000–0x1FFFFF` (640 KB) and `0xFC0000–0xFFFFFF` (256 KB) | two full dumps diffed: only 8 sectors changed (journal + preset data), these ranges all-0xFF in both |
| **Hardware recovery exists: hold the footswitch while plugging in → ROM USB loader.** The footswitch is on `GPIO_AD_B0_04` = **BOOT_MODE0**; at power-on it latches BOOT_MODE=01 (serial downloader) regardless of flash contents. Software resets keep returning to the loader until power-off. The flashloader (IK option words) reads flash normally from this state | verified 2026-11-30: `SRC_SBMR2=0x01000019`, `1fc9:0135`, boot area read back identical (`captures/flash/2026-11-30/g4/hw-recovery.json`) |
| BEE: plaintext 0x0000–0x27FF (FCFB, IVT/DCD, IK bootloader start), ciphertext from **0x2800**; region 1 unused (0x800 blank). IK's plaintext bootloader at 0x2000 runs with BEE active, so the single region cannot cover the boot-header sector | 1 KB entropy map of the backup |
| IK bootloader (0x600023D9) first reads **SNVS LPGPR1** (0x400D4094): `0xDEADBEE5` → clear it, ROM `runBootloader` (this is IK's "reboot to USB loader"); sets GPR17=0xFFFFAAAA + GPR16 bit 2 itself | disassembly of 0x2000–0x27FF |
| Two independent full backups of this unit | `backups/tonex-one_flash_stock.bin` (2026-11-27, sha256 in `.sha256`), `backups/flash-readonly-20261130.bin` (sha256 `46159a48…`), also on home-pc |

**Lesson recorded:** reading fuse-shadow registers from our own RAM firmware stalled the
bus and hung the pedal (power cycle fixed it). Fuses/boot registers are read only
through the ROM loader.

## 2. What can and cannot brick this pedal

| Thing | Reversible? | Rule |
|---|---|---|
| **Fuses (OCOTP)** | **No — permanent** | Never program. No fuse commands exist in our tools; `flash_readonly.py` refuses them. |
| EEPROM `0x53` (IK calibration/ID) | Rewritable, but unique data | Never write (two verified copies exist). |
| Flash sector 0 (`0x0000–0x0FFF`: FCFB + key blob) | Rewritable from backup | Never write. If damaged, ToneX can't decrypt its app until restored. |
| Boot-header sector (`0x1000–0x1FFF`) | Rewritable | The **only** boot-path sector we change. Its original is kept byte-exact. |
| IK bootloader / app / journal / presets | Rewritable from backup | Never write. |
| Free ranges above | Rewritable | NAM firmware and (later) captures live here. |

A true brick needs a blown fuse (or hardware damage). **Update 2026-11-30:** the footswitch is
the BOOT_MODE0 pin, so even "valid boot header + code that hangs" is recoverable: hold the
footswitch while plugging in → ROM USB loader → rewrite the boot sector (verified tool, G3).
The design still keeps that case impossible as a second line of defence.

## 3. Proposed design: "boot switch" sector + tiny boot selector

Nothing of IK's is erased. Exactly one 4 KB sector decides what boots.

```
Flash (unchanged unless marked)
0x0000 FCFB + BEE key blob ............ IK, never touched
0x1000 boot-header sector ............ STOCK: IK IVT + DCD     |  NAM: our IVT + IK's DCD (byte-identical) + selector
0x2000 IK bootloader / encrypted app .. IK, never touched
0x130000 IK settings journal ......... IK, never touched
0x160000-0x17FFFF ..................... guard (left empty: next to IK's journal)
0x180000-0x1FFFFF ..................... NAM captures (later; 512 KB = 64 A2-Lite slots)
0x200000-0xFBFFFF IK presets/models ... IK, never touched
0xFC0000-0xFDFFFF NAM firmware image A  (128 KB: header + DTCM image + CRC32)
0xFE0000-0xFFFFFF NAM firmware image B  (128 KB: previous good / next update)
```

**Boot selector** (in the NAM boot-header sector, plaintext XIP, < 2 KB, no USB, no audio):

**As built (G4, `fw/boot_selector/`, 924 bytes, position-independent):** no gestures (the
footswitch at power-on is already the hardware recovery). State word in **SNVS LPGPR3**
(0x400D409C; `[31:16]=0x5E1C | flags | last decision | failed-start counter`; LPCR.GPR_Z_DIS
set before writing, as IK does; cleared by power-off — verified). Order:
1. IK's own loader request (LPGPR1 = 0xDEADBEE5) → ToneX path (IK's bootloader serves it).
2. Config block (sector 0xF00, CRC) invalid → ToneX (IK vectors 0x60002000).
3. "ToneX next" flag → ToneX (clears both one-shot flags and the counter).
4. Default ToneX and no "NAM next" flag → ToneX; **SNVS not written at all** on this path.
5. Counter ≥ 2 → ToneX (counter reset). NAM firmware clears it after 3 s of uptime.
6. Image A valid (magic, header CRC, load address, length, SP/PC sanity, payload CRC) → set
   IK's FlexRAM map, copy to DTCM, re-check CRC in DTCM, jump; else B; else ToneX.
7. Any CPU fault in the selector → record it, ToneX.
ToneX path = MSP/PC from IK's vector table, VTOR = 0x60002000; nothing else touched (CCGR5
only written if the SNVS clocks were off; IK's DCD turns all clocks on).
Firmware commands (DSP builds): `!sBTS` state, `!sBTT` ToneX next + reset, `!sBTN` NAM next +
reset, `!sBTC` clear counter, `!sBTI` IK loader request + reset.
Watchdog for NAM hangs: not yet (G6 prep); until then a hung NAM image needs a power cycle
(state clears) and, if NAM is default, the hardware recovery + stock sector.

Switching:
- **Per power-on:** hold the ToneX gesture → ToneX for that session.
- **Permanently back to ToneX:** the app writes the original 4 KB boot-header sector
  (through the ROM loader). Result: byte-identical stock flash in the boot path.
- **Full stock restore** (belt and braces): rewrite all 16 MB from this unit's backup,
  with verification (new Windows tool; the old server script does not verify).

Why not other approaches: replacing IK's image loses ToneX; fuse-based secondary boot
needs fuses; modifying IK's bootloader is riskier than one header sector and IK code
we didn't write.

## 4. Gates (each needs the user's go-ahead; stop on any surprise)

| Gate | What | Writes flash? | Proves |
|---|---|---|---|
| **G0** | Backups: Nov-27 + today's full dumps, hashed, on server + PC; give the user a copy too | No | done (both verified) |
| **G1** | From our **RAM** firmware: call `ROM runBootloader` → pedal must appear as the USB loader; map the footswitch/buttons (read GPIO while the user presses) and pick the recovery/ToneX gestures; confirm SD_B1_04 (IK bootloader reads it) | No | software recovery path works; gesture inputs readable |
| **G2** | Write/verify tooling on a harmless place: write a test pattern into `0xFC0000`, read back, erase back to 0xFF, then full dump must hash-match the pre-test dump; ToneX boots normally | Free range only | our erase/program/verify path and the Windows tooling |
| **G3** | Rewrite the **identical** original boot-header sector (no functional change), verify byte-for-byte, power-cycle → ToneX | Boot sector, **same bytes** | the exact restore operation, with zero behaviour change |
| **G4** | Selector tested **from RAM** (loaded by SDP): every branch (gestures, CRC good/bad, attempt counter) with a NAM image read from flash; plus host unit tests of its decision logic | No | selector logic before it is ever on the boot path |
| **G5** | Write NAM image A to `0xFC0000` (verify), then the NAM boot-header sector with selector **defaulting to ToneX** (NAM only on request). Power-cycle tests: ToneX through the selector, NAM on request, recovery gesture → USB loader | Free range + boot sector | IK boots through our selector; NAM boots from flash; recovery from a real flash boot |
| **G6** | Flip the selector default to NAM. Soak: many power cycles, long playing session; ToneX gesture and permanent switch-back both exercised | Boot sector | the end state |
| Later | Captures stored in `0x180000+` (ROM NOR driver from the NAM firmware), image B updates, on-pedal NAM↔ToneX switch | Free ranges | usability |

Each write step: pedal on stable USB power from the PC, verify after write, full-flash
diff against the expected image (only intended sectors may change), keep the previous
state's bytes to roll back.

## 4a. Gate results

**G1 — passed 2026-11-30 (no flash written).** Image `passthrough-nam-g1.elf`
(`f39e1a7e…`, manifest in `captures/flash/2026-11-30/`) adds `!sROM`: mute, stop SAI and
USB, reset the USB controller, mask/clear all IRQs, VTOR = ROM `0x00200000`, then
`runBootloader(&0xEB100000)` via the ROM API tree at `0x0020001C` (NXP SDK layout).
- The NXP ROM USB loader (`1fc9:0135`) appeared **1.4 s** later, `error-status` = HAB
  success, and firmware was then **loaded from that loader** successfully.
- Footswitch = **two GPIO lines**: `AD_B0_04` (GPIO1.4, 0 at rest → 1 pressed; IK pad config
  `0x20B0`, no pull) and `B1_08` (GPIO2.24, 1 at rest → 0 pressed; IK pad config `0xD0B0`).
  Both are IK GPIO-mode pads. Held ≈ 2.8 s in the capture; returned cleanly.
- Alt button, big knob, three small knobs: **no change on GPIO1–5** (likely analog/ADC or
  non-GPIO peripherals) — not needed for boot gestures; part of the later controls work.
  `SD_B1_04` (read by IK's bootloader) did not change for any control.
- Raw logs: `captures/flash/2026-11-30/g1-buttons-*.log` (GPIO2 bit 1 = MCLK pad noise).

**G2 — passed 2026-11-30 (third attempt; writes only in 0xFC0000–0xFCFFFF).**
`deskkit/flash_g2_test.py` (whitelist guard: erase/write only inside the test range,
sector-aligned; fuses/erase-all refused — verified against 9 forbidden cases):
before-dump `46159a48…` (identical to the morning dump), test range blank → erase → blank →
64 KB pattern → read back identical → erase → blank → after-dump **byte-identical to before**
(0 differing sectors) → reset → stock ToneX. Report: `captures/flash/2026-11-30/g2-passed.json`.

What the two failed attempts found (each hung the flashloader; pedal recovered by power
cycle; boot sectors re-verified identical to the backup each time):
1. IK's on-flash FCFB defines **only LUT sequence 0 (quad read)**. Configuring the
   flashloader from it makes **erase hang** — so the old `tools/restore_flash.sh` could never
   have worked (now defused and marked superseded).
2. Adding standard W25Q128 status/WREN/erase/program sequences made erase work but
   **page program still stalled** (approach withdrawn).
3. The USB capture of IK's real update (`incoming/captures/tonex-one-fwupdate.pcapng`)
   shows IK configures the flashloader with **option words `0xC1000207`, `0x40010000`** at RAM
   `0x20202000` + `configure-memory 9`. With that, erase/program/verify all work.

IK's update sequence (from the capture) also tells us:
- It erases/writes only `0x000000–0x13FFFF` and the 4-byte tag sector `0x150000`
  (`0x600DC0DE` = IK's "app valid" tag; never touch). **Our NAM ranges `0x160000+` and
  `0xFC0000+` are outside what an IK update writes.**
- It writes **sector 0 last**, so an interrupted update leaves an invalid boot header and
  the ROM falls back to the USB loader — IK's own anti-brick design relies on that ROM
  fallback (still not observed by us).

**G3 — passed 2026-11-30 (boot path, identical bytes).** `deskkit/flash_g3_boot_sector.py`
(guard: erase/write only `0x60001000` + `0x1000`; IVT layout check; refuses unless the live
sector equals the image; never resets on a mismatch). The original sector (sha256
`ea2f5463…`, identical in both backups) was erased and rewritten, read back identical on
attempt 1, the full after-dump was **byte-identical to before**, and the reset booted stock
ToneX. Report: `captures/flash/2026-11-30/g3-passed.json`. This tool is now the verified
"restore the stock boot header" operation.
- Exposure window was **~1–2 s** (erase and write ran as separate blhost processes), not the
  ~50 ms first estimated. **For G5/G6 run erase+write in one in-process session** (spsdk API)
  to keep the blank-header window to milliseconds.
- Layout check initially rejected IK's genuine header (expected IVT version 0x40; RT1060 uses
  0x41) — fixed to the documented format and re-tested against four corruptions.

**G4 — passed 2026-11-30 (no flash written).**
- Hardware recovery found and verified (see facts table): footswitch held at plug-in → ROM
  loader; flashloader works from there; resets stay in the loader until power-off.
- `tools/build_selector.py`: host unit tests (572 checks), no RAM variables/undefined symbols,
  **flash link (0x60001500) and RAM link differ only in the 15 vector words** → the RAM-tested
  bytes are the flash bytes; sector = IK's header + DCD byte-identical except the IVT entry
  word (0x60002000 → 0x60001500), selector at 0x500, config at 0xF00.
  Sectors: `boot-sector-nam-tonex-default.bin` (G5), `boot-sector-nam-nam-default.bin` (G6).
- `deskkit/selector_ram_test.py` ran the selector from RAM in the hardware-latched loader
  (cold chip: no IK DCD, default FlexRAM) — **16/16 scenarios passed**
  (`captures/flash/2026-11-30/g4/`): ToneX default writes nothing; NAM A; counter 1→2→failsafe;
  A corrupt → B; none → ToneX; bad config → IK's real address; fault handler → ToneX;
  NAM image confirms start (counter 0); ToneX-next; NAM-next on a ToneX-default config;
  IK loader request honoured with state untouched; power-off clears everything.
  The NAM image (A2 runtime build) started from this cold state and enumerated in 0.5 s.
- Found on the way: SNVS LPGPR4-7 (0x400D4110+) don't hold data on this chip, and LP GPRs read
  0 until LPCR.GPR_Z_DIS is set (power-glitch flag after power-on) — fixed, as IK does.
- `deskkit/flash_install.py`: one in-process McuBoot session (erase+write+verify of the boot
  sector in ms), whitelist = boot sector + the two NAM slots, IK-header/DCD/config checks,
  refuses a NAM-default sector without a valid image, stock sector written back and
  verified if the new one can't be verified, full before/after dumps, SNVS LPGPR3 must be
  0 or ours (else IK might use it). Guard tests: `tools/tests/test_flash_install.py`.
  **Not yet run against the pedal** (first use is G5).

## 5. Residual risks (honest)

| Risk | Likelihood | Consequence | Recovery |
|---|---|---|---|
| Power loss during the ~50 ms boot-sector erase/program (G3/G5/G6/switch) | very low (PC-powered, user told not to unplug) | invalid boot header | ROM falls back to USB loader (NXP-documented) → rewrite the sector. **The fallback itself has not been observed on this unit.** Testing it would mean deliberately invalidating the header — not recommended; the documented ROM behaviour plus short exposure is the accepted risk. |
| Selector bug that hangs on the real flash boot | low after G4 | stuck boot | **hold footswitch at plug-in → ROM loader → stock sector** (hardware path, verified) |
| NAM slot range inside the BEE region | unknown until G5 | NAM image fails CRC via XIP → selector boots ToneX (reason 4) | not a safety issue; then read the slot with BEE bypassed or move the slots |
| IK's app uses SNVS LPGPR3 | unknown (app encrypted) | flags misread | `flash_install.py` stops if LPGPR3 holds a foreign value; check also after a long ToneX session |
| IK writes into our NAM range in future | low: unused in 2 dumps, and IK's updater only writes ≤0x13FFFF + 0x150000 | NAM image CRC fails | selector boots ToneX; re-install NAM. **An IK firmware update rewrites the boot header** → it would replace our NAM boot sector with stock (= ToneX-only, not a brick); re-install NAM after. |
| BEE decryption covers our NAM range | unknown (region table is encrypted) | NAM image reads as garbage via XIP | CRC fails → ToneX; then read via FlexSPI IP commands or move range |
| ToneX doesn't start via the selector | low | ToneX unavailable | permanent switch-back (stock boot sector) — G3 proves that write |

## 6. Not doing

- No fuse programming, ever. No EEPROM writes. No changes to sector 0 or IK's code/data.
- No deliberate "brick test" of the ROM fallback.
- No flash writes without a passed previous gate and the user's go-ahead.

## 7. Next action proposed (G5, needs the user's go-ahead)

1. `python3 tools/build_selector.py` and `python3 tools/build_audio.py --dsp-a2 --output X.elf`,
   `python3 tools/make_nam_image.py X.elf nam-a.bin`; copy to the PC's `tonex/` with
   `deskkit/flash_install.py`, `sel_image.py`, the sectors, `fcfb.bin`, `boot-sector-original.bin`.
2. Pedal plugged normally (stock). `flash_install.py --dry-run ...` first (dump + all checks).
3. `flash_install.py --image-a nam-a.bin --boot-sector boot-sector-nam-tonex-default.bin
   --expect-tonex --out-dir g5-...` → ToneX must enumerate **through the selector**.
4. Power-cycle → ToneX. Load the RAM NAM firmware as usual, `!sBTN` → NAM boots from flash
   (check `!sBTS` = 0x5E1C0060 after 3 s; listen); `!sBTT`/power-cycle → ToneX.
5. Hold-and-plug → ROM loader still appears (recovery from a real flash boot with our sector).
6. Rollback any time: `flash_install.py --restore-stock --expect-tonex` (or the G3 tool).

## 7a. Earlier proposal (kept for history)

G4 (no flash writes): implement the boot selector and test every branch from RAM (gestures,
image CRC good/bad, attempt counter, ROM-loader recovery) plus host unit tests of its logic;
move flash erase+write into one in-process session for G5/G6.
