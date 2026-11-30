#!/usr/bin/env bash
# !!! SUPERSEDED / UNVERIFIED (2026-11-30). Do not rely on this in an emergency.
# Until 2026-11-30 it configured the flashloader from IK's on-flash FCFB, which defines only a
# READ sequence: erase/program would have stalled (proven in flash gate G2). It now configures
# the flashloader the way IK's own updater does (option words 0xC1000207 0x40010000), but this
# script has still never been run, does not verify, erases all 16 MB first, and expects the pedal
# on this server. The verified restore path is the Windows desk-kit tool built in gate G3
# (docs/FLASH_INSTALL_PLAN.md).
# Restore the ToneX One's QSPI flash from a full backup image.
# THIS ERASES AND REWRITES THE FLASH. It is the recovery path if a custom
# firmware experiment leaves the pedal unbootable. Safe to run on a bricked unit:
# the NXP boot ROM (SDP) always answers even when flash is bad.
#
# Usage:  tools/restore_flash.sh backups/tonex-one_flash_stock.bin --yes-write-flash
#
# Requires: .venv with spsdk (sdphost/blhost), tools/enter_sdp.py, and IK's FCFB
# inside incoming/tonex-app/Firmware/ik202-fw-application_encrypted.bin.
set -euo pipefail
cd "$(dirname "$0")/.."
IMG=${1:-}; CONFIRM=${2:-}
FL=incoming/tonex-app/Firmware/imxrt106x-flashloader.bin
SRC=incoming/tonex-app/Firmware/ik202-fw-application_encrypted.bin
[ -f "$IMG" ] || { echo "image not found: $IMG"; exit 1; }
[ "$CONFIRM" = "--yes-write-flash" ] || { echo "refusing: pass --yes-write-flash to confirm an ERASE+WRITE"; exit 1; }
SZ=$(stat -c%s "$IMG"); echo "restoring $IMG ($SZ bytes)"
. .venv/bin/activate
TMP=$(mktemp -d); printf '\x07\x02\x00\xc1\x00\x00\x01\x40' > "$TMP/ikopt.bin"   # 0xC1000207, 0x40010000 (LE)

# 1) into SDP ROM (if currently normal)
lsusb | grep -qi '1963:00d1' && python3 -I tools/enter_sdp.py
for i in $(seq 1 20); do lsusb|grep -qi '1fc9:0135'&&break; sleep 0.5; done
lsusb|grep -qi '1fc9:0135' || { echo "no SDP ROM; hold recovery / check cable"; exit 1; }
# 2) load flashloader
sdphost -u 0x1fc9,0x0135 -- write-file 0x20000000 "$FL"
sdphost -u 0x1fc9,0x0135 -- jump-address 0x20000400
for i in $(seq 1 20); do lsusb|grep -qi '15a2:0073'&&break; sleep 0.5; done
B="blhost -u 0x15a2,0x0073 --"
# 3) configure external 16MB QSPI NOR exactly as IK's updater does (option words; RAM only)
$B write-memory 0x20202000 "$TMP/ikopt.bin"
$B configure-memory 9 0x20202000
# 4) erase + write + reset
$B flash-erase-region 0x60000000 "$SZ" 9
$B write-memory 0x60000000 "$IMG" 9
$B reset
rm -rf "$TMP"
echo "done. pedal should reboot to normal (1963:00d1)."
