#!/usr/bin/env bash
# Capture the stock firmware's I2C traffic to the AK4619 codec during boot.
# Wiring (logic analyzer -> ToneX PCB A test pads):
#   CH0 -> SCL    CH1 -> SDA    GND -> GND (USB-C shell / mounting ring)
# Usage: tools/la_i2c_boot.sh [seconds]   then power the pedal when told.
# Read-only: the analyzer only listens; nothing is driven onto the board.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/captures"; mkdir -p "$OUT"
SECS="${1:-10}"
STAMP="$(date +%Y%m%d-%H%M%S)"
SR="$OUT/i2c_boot_$STAMP.sr"

sigrok-cli --scan | grep -q fx2lafw || { echo "Logic analyzer not found (plug it into the server)"; exit 1; }

echo ">> Armed: waiting for the first SCL edge, then recording ${SECS}s."
echo ">> NOW plug the pedal's USB into the server (or power-cycle it)."
sigrok-cli -d fx2lafw --config samplerate=4m \
  --channels D0=SCL,D1=SDA --triggers SCL=f --wait-trigger \
  --time "${SECS}s" -o "$SR"

echo ">> Saved $SR — decoding"
sigrok-cli -i "$SR" -P i2c:scl=SCL:sda=SDA -A i2c > "${SR%.sr}.i2c.txt"
python3 -I "$ROOT/tools/i2c_summary.py" "${SR%.sr}.i2c.txt" | tee "${SR%.sr}.summary.txt"
