#!/usr/bin/env bash
# Drive the ToneX One attached to a Windows desk PC over SSH (e.g. Tailscale).
# The pedal + analyzer plug into the PC; this server runs the tools remotely. Text only crosses
# the link, so the logic analyzer stays fast (it runs locally on the PC).
#
#   tools/pc.sh con <tokens...>   send firmware console tokens (each gets the '!' prefix), print reply
#                                 e.g. tools/pc.sh con E3        (all timer pins, 250 kHz)
#                                      tools/pc.sh con M400ac044  (peek a 32-bit word)
#                                      tools/pc.sh con --seconds 3  (dwell and dump status)
#                                      tools/pc.sh con --gain-db -6 --unmute
#   tools/pc.sh load [pinid]      load passthrough (default) or pinid firmware into pedal RAM
#   tools/pc.sh put <file>        copy a file into the PC's tonex/ dir (e.g. a rebuilt .elf)
#   tools/pc.sh ps                show pedal/analyzer USB state
#   tools/pc.sh sh '<pwsh>'       run an arbitrary PowerShell command on the PC
#
# Connection details come from the environment, or from tools/pc.env (git-ignored):
#   TONEX_PC_HOST  user@address of the desk PC (e.g. its Tailscale address)
#   TONEX_PC_KEY   SSH private key trusted by that PC
#   TONEX_PC_PY    Python on the PC (default: per-user Python 3.12 install)
set -euo pipefail
ENV_FILE="$(dirname "$0")/pc.env"
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
: "${TONEX_PC_HOST:?set TONEX_PC_HOST (user@address) or create tools/pc.env}"
: "${TONEX_PC_KEY:?set TONEX_PC_KEY (SSH key path) or create tools/pc.env}"
SSHK="$TONEX_PC_KEY"
HOST="$TONEX_PC_HOST"
PY="${TONEX_PC_PY:-\$env:LOCALAPPDATA\\Programs\\Python\\Python312\\python.exe}"
O=(-i "$SSHK" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -o BatchMode=yes)
cmd="${1:-}"; shift || true
case "$cmd" in
  con)  exec ssh "${O[@]}" "$HOST" "cd \$env:USERPROFILE\\tonex; & \"$PY\" desk_console.py $*" ;;
  load) exec ssh "${O[@]}" "$HOST" "cd \$env:USERPROFILE\\tonex; & \"$PY\" desk_load.py $*" ;;
  put)  exec scp "${O[@]}" "$@" "$HOST:tonex/" ;;
  ps)   exec ssh "${O[@]}" "$HOST" 'Get-PnpDevice -PresentOnly | ? { $_.InstanceId -match "VID_1963|VID_CAFE|VID_1FC9|VID_0925" } | Select Status,FriendlyName,InstanceId | Format-Table -Auto' ;;
  sh)   exec ssh "${O[@]}" "$HOST" "$*" ;;
  *)    echo "usage: tools/pc.sh {con <tokens>|load [pinid]|put <file>|ps|sh '<pwsh>'}"; exit 2 ;;
esac
