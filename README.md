# tonex-one-cfw

Reverse-engineering and custom-firmware research for the **IK Multimedia ToneX One**
guitar amp modeler, toward running open models (e.g. Neural Amp Modeler) on it.

Personal interoperability / modification research. Contains **no** IK proprietary
binaries — those are git-ignored and must come from your own TONEX install.

## Status (see [FINDINGS.md](FINDINGS.md) for the full log)
All research blockers are resolved; what remains is firmware engineering.

| Item | Result |
|---|---|
| Processor | NXP i.MX RT1062 (Cortex-M7 @ 600 MHz) |
| Secure boot | **OFF** (HAB open) — runs unsigned code, confirmed on silicon |
| Flash | 16 MB QSPI NOR — backed up + restore script ready |
| Audio codec | AKM **AK4619VN** (I²C ctrl ~0x10, I²S/TDM slave) |
| Clocks/SDRAM | reusable from IK's plaintext DCD |
| Dev loop | load to RAM over SDP — flash untouched, non-destructive |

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
