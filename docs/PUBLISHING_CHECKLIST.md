# Before making the repo public (checklist, 2026-12-01)

Prepared while the pedal was unplugged. Nothing has been pushed or published.

## Done
- `tools/pc.sh`: desk PC address, user name and key name moved to environment variables /
  the git-ignored `tools/pc.env` (holds your current values, so the bridge works unchanged).
- Tracked files scrubbed of the SSH key name, the Windows user name (`C:\Users\<user>\` in old
  console logs) and the Tailscale address. `git grep` finds none of them now.
- `LICENSE` (MIT, "the tonex-one-cfw contributors"; third-party notices referenced).
- Public README draft: `docs/PUBLIC_README_DRAFT.md` (swap in as README.md at publish time).

## Still to decide / do
1. **Git history still contains the old values** (the address and key name are in `tools/pc.sh`
   and `FINDINGS.md` in earlier commits). Recommended: publish a **fresh repository with one
   initial commit** of the cleaned tree. Rewriting this repo's history (git filter-repo) also
   works but changes every commit hash. Your name appears as the commit author (with the
   GitHub no-reply e-mail). Keep or change that as you prefer.
2. **Full-flash restore tool.** Backup (`deskkit/flash_readonly.py`) and boot-header restore
   (`flash_install.py --restore-stock`) are verified on the pedal; a full 16 MB write-back is
   not (`tools/restore_flash.sh` is marked superseded, never run). Public users will expect one.
3. **Model weights in the repo:** `analysis/nam/2026-11-30-a2/a2lite-model.json` and
   `a2full-model.json` contain the weights exported from `A2.nam`. Confirm where that file
   came from (NAM's example/default A2 model → MIT, fine; someone's capture → ask or remove).
4. **IK-derived data:** `analysis/ik_dcd_writes.txt` (register values from IK's plaintext boot
   DCD) and the IK file names/sizes in FINDINGS. These are interoperability facts, not code, but
   it's your call; the firmware needs the DCD values (clocks/SDRAM) only as documentation.
5. **Per-unit data:** the 25 EEPROM bytes at I2C 0x53 quoted in FINDINGS / memory (IK
   calibration/ID for *your* unit) and any EEPROM capture under `captures/`. Consider removing
   or truncating them in the public tree.
6. **Session hand-off docs** (`docs/2026-11-30-*handoff*.md`, afk-progress) are internal notes
   mentioning "home-pc" and the bridge. Harmless, but could move to an `docs/archive/` folder.
7. IK firmware version you developed against: fill in the TODO in the README draft.
8. Effects: if code is ever ported from other projects, check licences (GPL code would make
   the whole firmware GPL; MIT/BSD/ISC are fine). See NEXT_STEPS.md "Effects".
