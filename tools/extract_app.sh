#!/usr/bin/env bash
# Unpack a TONEX app installer/bundle and list likely ToneX One firmware files.
# Usage: tools/extract_app.sh <installer-or-folder> <out_dir>
set -euo pipefail
src=$1; out=$2; mkdir -p "$out"
unpack() {  # unpack one archive-ish file into a sibling dir, best effort
  local f=$1 d="$1.x"
  [ -e "$d" ] && return 0
  mkdir -p "$d"
  case "${f,,}" in
    *.exe) innoextract -s -d "$d" "$f" 2>/dev/null || 7z x -y -o"$d" "$f" >/dev/null 2>&1 || true ;;
    *.msi) msiextract -C "$d" "$f" >/dev/null 2>&1 || 7z x -y -o"$d" "$f" >/dev/null 2>&1 || true ;;
    *.dmg|*.pkg|*.zip|*.7z|*.xar|*.cab|payload|*.cpio|*.gz|*.xz) 7z x -y -o"$d" "$f" >/dev/null 2>&1 || true ;;
    *) rmdir "$d"; return 0 ;;
  esac
  rmdir "$d" 2>/dev/null || true
}
if [ -d "$src" ]; then cp -a "$src" "$out/"; else cp "$src" "$out/"; fi
for pass in 1 2 3 4; do  # nested containers (dmg -> pkg -> Payload -> cpio)
  while IFS= read -r -d '' f; do unpack "$f"; done < <(find "$out" -type f -print0)
done
echo "== candidate firmware files =="
find "$out" -type f \( -iname '*firm*' -o -iname '*fw*' -o -iname '*.dfu' -o -iname '*.bin' -o -iname '*.hex' \
  -o -iname '*.ldr' -o -iname '*.img' -o -iname '*one*' -o -iname '*update*' \) -size +16k -printf '%s\t%p\n' | sort -rn | head -40
echo "== largest non-code blobs =="
find "$out" -type f -size +100k ! -iname '*.dll' ! -iname '*.dylib' ! -iname '*.png' ! -iname '*.wav' -printf '%s\t%p\n' | sort -rn | head -25
