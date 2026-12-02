# Publishing checklist (updated 2026-12-01)

This repository is the public copy of a private working repo. Its history was rewritten with
`git filter-repo` so that no commit contains:
- the desk PC's user, VPN address or SSH key name;
- Windows user-folder paths;
- this unit's 25 EEPROM bytes.

Left out (all commits):
- `analysis/ik_dcd_writes.txt` (IK boot DCD values);
- the exported `A2.nam` model weights (`analysis/nam/2026-11-30-a2/*-model.json`);
- internal session hand-off notes and AFK progress logs.

Links to those now read "private working notes, not published".

## Before flipping to public
1. Fill in the IK firmware version you developed against (README `TODO: version`).
2. Full-flash restore tool: backup (`deskkit/flash_readonly.py`) and boot-header restore
   (`flash_install.py --restore-stock`) are verified on the pedal. A full 16 MB write-back is
   not (`tools/restore_flash.sh` is superseded and has never been run). Public users will expect one.
3. Skim FINDINGS.md: it is the raw research log (honest, long). IK file names and sizes appear
   there as interoperability facts.
4. If effect code is ever ported from other projects, check licences: GPL code would make the
   whole firmware GPL; MIT/BSD/ISC are fine. All current effects are our own.
