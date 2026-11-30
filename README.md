# tonex-one-cfw

Reverse-engineering and custom-firmware research for the **IK Multimedia ToneX One**
guitar amp modeler, toward running open models (e.g. Neural Amp Modeler) on it.

Personal interoperability / modification research. Contains **no** IK proprietary
binaries — those are git-ignored and must come from your own TONEX install.

## Status (see [FINDINGS.md](FINDINGS.md) for the full log)
**2026-11-30: clean guitar passthrough confirmed in both headphone channels under
RAM-loaded custom firmware.** The missing analog rails are enabled by a GPIO;
corrected transmit timing and DAC routing remove the fuzz/cancellation.
Automatic initialization now applies these settings and verifies codec readback
before the loader enables audio. Five stock-to-RAM reloads passed machine
verification; two subsequent physical power cycles/fresh loads also passed,
with the user confirming clean sound in both ears after each. See
[Claude continuation handoff](docs/2026-11-30-claude-handoff.md) and
[AFK implementation progress](docs/2026-11-30-afk-progress.md).
See the [current handoff](docs/2026-11-30-rail-audio-handoff.md) before using the
older chronological notes, several of which contain superseded conclusions.
Live 48 kHz A2-Lite mono and stereo models were subsequently verified and heard
by the user (see the later sections of the progress log). Runtime USB capture
slots now add/replace/edit/select/remove compatible models without rebuilding;
machine upload/replay checks pass, with attended runtime-workflow listening still
open. See [runtime capture loading](docs/A2_RUNTIME_UPLOAD.md) and the
[current Codex handoff](docs/2026-11-30-codex-handoff.md). Subsequent
[AFK stress/headroom work](docs/2026-11-30-afk-stress-headroom.md) passed a ten-minute
upload stress test and reduced measured stereo block cost from ~78.1% to ~76.3%;
attended runtime listening and the 70% headroom target remain open.
The staged [implementation plan](PLAN.md) starts with automatic audio startup,
then gain/stability, a measured DSP path, and one verified real-time NAM model.

| Item | Result |
|---|---|
| Processor | NXP i.MX RT106x (Cortex-M7; firmware targets the RT1062 SDK) |
| Secure boot | **OFF** (HAB open) — runs unsigned code, confirmed on silicon |
| Flash | 16 MB QSPI NOR — backed up + restore script ready |
| Audio codec | AKM **AK4619VN** (I²C ctrl ~0x10, I²S/TDM slave) |
| Clocks/SDRAM | reusable from IK's plaintext DCD |
| Dev loop | load to RAM over SDP — flash untouched, non-destructive |
| Analog rails | GPIO_AD_B0_00 HIGH: measured TP24 +7.40 V, TP22 −6.53 V |
| Clean audio | TDM 4×32, RX FSE=0, TX FSE=0; DAC regs 0F/11=FF, 0E/10=18 |

## Layout
```
tools/           our scripts (all read-only unless named otherwise)
  probe_readonly.py   HELLO + REQUEST_STATE over /dev/ttyACM0 (writes nothing)
  decode_capture.py   split a USB capture, decode ToneX HDLC frames
  enter_sdp.py        flip pedal into NXP ROM (SDP) mode (reversible)
  sdp_read.py         read OCOTP security fuses via SDP (read-only)
  restore_flash.sh    ERASE+WRITE flash from a backup (gated; recovery only)
  extract_app.sh      unpack a TONEX installer/app, list firmware candidates
fw/
  BUILD.md            firmware build notes + the RAM-execution method
  tonex_ocram.ld      single-region OCRAM linker for RAM-loaded probe
  patches/            our local changes to third-party trees (tinyusb)
analysis/             decoded captures + IK DCD register dump (ik_dcd_writes.txt)
captures/             baseline device replies + full USB descriptor (lsusb_v.txt)
FINDINGS.md           chronological research log — the main document
docs/2026-11-30-rail-audio-handoff.md  current evidence, working recipe, caveats
tools/eeprom_dump.py  verify and back up the read-only !h EEPROM capture twice
```

## Not in git (obtain locally)
- `incoming/tonex-app/` — copy the TONEX desktop app + its `Firmware/` folder from your
  own install (Win: `C:\Program Files\IK Multimedia\TONEX*`; mac: `/Applications/TONEX*`).
- `incoming/captures/*.pcapng` — your own USB capture of a firmware update (Wireshark + USBPcap).
- `backups/` — your pedal's 16 MB flash dump (make it before flashing anything; see FINDINGS.md).
- `fw/tinyusb/` — `git clone --depth 1 https://github.com/hathach/tinyusb && (cd tinyusb && python3 tools/get_deps.py imxrt)`, then `git -C fw/tinyusb apply ../patches/tinyusb-local.patch`.

## Tooling setup
```bash
python3 -m venv .venv && . .venv/bin/activate && pip install spsdk pyusb
sudo apt install gcc-arm-none-eabi binwalk tshark 7zip innoextract msitools
```

## Safety
- The NXP boot ROM answers even on a bricked unit, so a bad flash is recoverable via
  `tools/restore_flash.sh`. **Back up the stock flash before writing anything.**
- The probe runs from RAM (loaded over SDP); a power cycle always restores stock firmware.
