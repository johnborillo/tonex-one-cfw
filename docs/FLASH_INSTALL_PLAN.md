# Permanent install plan: NAM pedal with ToneX fallback — no brick

Status: **plan for review; nothing has been written to flash.** Written 2026-11-30 after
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

A true brick needs one of: a blown fuse, or **valid boot header + code that hangs before
it can offer recovery** (the ROM only falls back when the header itself is invalid; there
is no accessible boot-mode pin or debug port on this unit). The design below is built
around keeping that second case impossible.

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

1. First instructions: if the **recovery gesture** is held (button to be identified, see
   gate G1) → `ROM runBootloader` → USB loader (SDP). Nothing else runs first.
2. If the "ToneX next" request is set (SNVS general-purpose register, survives a warm
   reset, cleared by power-off) or the **ToneX gesture** is held → jump to IK's
   bootloader exactly as the ROM would (same entry, stack, VTOR). The ROM has already
   run IK's DCD and set up BEE, so ToneX starts as usual.
3. Otherwise validate NAM image A then B (magic, length ≤ DTCM budget, CRC32). Valid →
   copy to DTCM, jump. **No valid image → boot ToneX** (never hang).
4. Boot-attempt counter (SNVS GPR): if NAM fails to report "started" twice, the
   selector boots ToneX. The NAM firmware enables a watchdog, so a hang in NAM resets
   into the selector, which then falls back.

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

**Gestures for the selector (footswitch only; pressed = AD_B0_04 high AND B1_08 low):**
hold at power-on → ToneX this session; still held after ~5 s → ROM USB loader (recovery).
The selector sets the two pads' mux/config itself (ALT5, IK's values) and enables the GPIO
clock gates before reading.

## 5. Residual risks (honest)

| Risk | Likelihood | Consequence | Recovery |
|---|---|---|---|
| Power loss during the ~50 ms boot-sector erase/program (G3/G5/G6/switch) | very low (PC-powered, user told not to unplug) | invalid boot header | ROM falls back to USB loader (NXP-documented) → rewrite the sector. **The fallback itself has not been observed on this unit.** Testing it would mean deliberately invalidating the header — not recommended; the documented ROM behaviour plus short exposure is the accepted risk. |
| Selector bug that hangs **before** the recovery check | low after G4 | stuck boot, no ROM fallback | none without hardware → mitigated by: recovery check first, tiny selector, full RAM testing (G4), ToneX-default first (G5) |
| IK writes into our NAM range in future | low: unused in 2 dumps, and IK's updater only writes ≤0x13FFFF + 0x150000 | NAM image CRC fails | selector boots ToneX; re-install NAM. **An IK firmware update rewrites the boot header** → it would replace our NAM boot sector with stock (= ToneX-only, not a brick); re-install NAM after. |
| BEE decryption covers our NAM range | unknown (region table is encrypted) | NAM image reads as garbage via XIP | CRC fails → ToneX; then read via FlexSPI IP commands or move range |
| ToneX doesn't start via the selector | low | ToneX unavailable | permanent switch-back (stock boot sector) — G3 proves that write |

## 6. Not doing

- No fuse programming, ever. No EEPROM writes. No changes to sector 0 or IK's code/data.
- No deliberate "brick test" of the ROM fallback.
- No flash writes without a passed previous gate and the user's go-ahead.

## 7. Next action proposed

G4 (no flash writes): implement the boot selector and test every branch from RAM (gestures,
image CRC good/bad, attempt counter, ROM-loader recovery) plus host unit tests of its logic;
move flash erase+write into one in-process session for G5/G6.
