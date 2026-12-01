# Captures in flash: the pedal powers up with your amps

Status 2026-11-30: **installed.** Slot A = bank-capable firmware (`nam-a-bank.bin`, sha
`26cf5892…`), bank = the user's stereo pair (`9c769811…`), one installer run, no unexpected
flash changes (`captures/flash/2026-11-30/bank-install-20261130/`). After the install reset
the pedal booted straight into both amps (bank=0, stereo, 48 kHz, no late blocks).

**Found on the first power cycle:** the amps played for about a second, then the pedal fell
back to the clean signal: the DSP safety guard tripped once (one SAI transmit-FIFO error) right
after the amps started, and nothing re-armed it. The same first-start trip reproduced from RAM
(`guard=1` right after `!sCBR`), while a manual `!sA2S` in a running session does not trip.
The trigger is not pinned down (USB activity at start-up is the main suspect).
**Fix (installed in slot A 2026-11-30, `nam-a-rearm.bin` sha `2353c8f8…`; power cycle by the user: amps came in and stayed on):** the firmware re-arms the bank's amps 0.5 s
after a guard trip, and gives up (stays clean until the next boot) only after 5 trips within
60 s. RAM test with forced overloads (`!i500`): each trip recovered; limit behaves as designed.

## What it is
A 64 KB capture bank at flash **0x180000–0x18FFFF** (free in every dump, outside IK's update
ranges and outside BEE: after a flash boot, XIP reads of 0x160000–0x1FFFFF return raw `FF`
while IK's app range reads decrypted). It holds the captures assigned to A/B in the app, their
optional per-amp drive/level, the mode (A / B / stereo), output level and input trim (the app
saves the last two as native 0 dB: calibration stays per session).

Format: `fw/dsp/a2_bank.h` (C, used by the firmware) and `deskkit/capture_bank.py` (Python
builder/checker), 64-byte CRC header + one 7568-byte CRC entry per slot. Each entry holds
exactly the bytes the app uploads over USB. Bank for two captures = 15,200 bytes.

## How it loads
NAM firmware in **pedal mode** (started from flash by the selector) validates the whole bank
first, then stages/commits each entry through the same path as a USB upload, applies per-amp
settings and selects the mode. Missing/erased/corrupt bank → nothing changes (clean signal,
as before). Console: `!sCBL` load the flash bank, `!sCBR` load a test bank from RAM
`0x20260000`; `!sBTS` shows `bank=<result>` (0 ok, 1 empty, 2 header, 3 entry, 4 mode).

## Writing it
- App: **Save amps to pedal** (confirmation dialog; ~3 min; keeps a log in `pedal-saves/`).
- CLI: `python capture_bank.py --out bank.bin` then
  `python flash_install.py --flashloader imxrt106x-flashloader.bin --fcfb fcfb.bin
  --stock-sector boot-sector-original.bin --capture-bank bank.bin
  --known-sector boot-sector-nam-nam-default.bin --known-sector boot-sector-nam-tonex-default.bin
  --out-dir save-...`
The installer whitelist gained exactly `0x180000 + 0x10000`; everything else unchanged
(boot path untouched by a bank write; read back + full before/after comparison).

**One-time prerequisite:** slot A must hold the bank-capable firmware (`nam-a-bank.bin`,
sha `26cf5892…`, built from the RAM-tested ELF `0dbce9df…`). The image installed by G6 does
not load banks. First install = one run with `--image-a nam-a-bank.bin --capture-bank bank.bin`.

## Tested (no flash writes)
- Host: Python builder ↔ C parser round trip, staging/commit, every CRC/NaN/mode/duplicate/range
  corruption, builder refusals, library → bank equals the app's upload bytes, app job command
  line (never passes image/boot-sector options). 82 host tests pass.
- Pedal, RAM firmware, output muted: a bank built from the user's real library (A "61 Pro Amp
  H30 CLN" with +3 dB amp output, B "94 Match C30 A 3 MV30", stereo) placed in RAM and loaded
  with `!sCBR`: both slots valid with the right names/CRCs, stereo active, amp_out 6/0 half-dB.
  A bank with one flipped weight byte: `result=entry`, slots untouched.
- Not tested yet: loading from flash at power-up (needs the write) and listening.

## Follow-ups
- Root cause of the start-up trip (SAI TX FIFO error right after the amps start; also seen
  once right after a re-arm). Covered by the re-arm; a clean start would avoid the short blip.
- Optional +6 dB "louder" output toggle (user idea): keep native as the default.
- Firmware updates from the app (slot A image) instead of the CLI installer.
