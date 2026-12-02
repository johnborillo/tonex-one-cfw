# Contributing

Thanks for helping. This firmware runs on people's pedals and writes to their flash, so the bar is
"provably safe and tested", not "works on my desk". Please read this before opening a PR.

## Ground rules
- **License.** Contributions are accepted under this repo's MIT license (GitHub's terms:
  inbound = outbound). Only submit code you wrote or may relicense under MIT.
  - **No GPL code.** It would turn the whole firmware into GPL.
  - MIT, BSD or ISC code is fine if its notice comes with it (see `fw/dsp/NOTICE.md`).
- **Never include IK material or per-unit data:**
  - IK firmware, decrypted or encrypted images, keys, app files or flash dumps.
  - Your unit's EEPROM bytes, serial numbers or fuse values.
  - Captures you don't have the right to share.

  Interoperability facts (register addresses, protocol behaviour) are fine.
- **The firmware never programs fuses** (OCOTP) and never writes IK's code or data areas.
  PRs that change this will not be merged.

## Before you open a PR
1. **Host tests pass:** `python3 -m unittest discover -s tools/tests -p 'test_*.py'`.
   QEMU tests run when `qemu-system-arm` and `arm-none-eabi-gcc` are installed. CI runs them.
2. **The firmware builds without new warnings:**
   - Set up TinyUSB as in [fw/BUILD.md](fw/BUILD.md), or follow `.github/workflows/ci.yml`.
   - Then run `python3 tools/build_audio.py --dsp-a2 --output X.elf`.
3. **Say how you tested it on hardware:**
   - **Not tested on a pedal:** fine for host-only changes; say so.
   - **RAM only** (`deskkit/desk_load.py`): nothing written to flash. The minimum for firmware changes.
   - **Installed** (`deskkit/flash_install.py`): include the slot A image hash and what you checked
     after a power cycle.

## Rules for audio and DSP code
- **NAM must stay NAM.** With every effect off, the output must remain bit-identical: the
  conformance check in [docs/NAM_CONFORMANCE.md](docs/NAM_CONFORMANCE.md) must pass.
- **Effects are deterministic** (same bits on x86 and the Cortex-M7, any `-O`). See [docs/EFFECTS.md](docs/EFFECTS.md):
  - No libm: use `fw/dsp/fx_math.h`.
  - `#pragma GCC optimize("fp-contract=off")` in effect headers.
  - No float `==` (the firmware builds with `-Wfloat-equal`).
  - An effect that is off runs no code.
- **CPU budget.** A 32-frame block at 48 kHz has 400,000 cycles. Stereo amps plus all effects
  must stay at or below **70%** max. Report `deskkit/kernel_lab.py` numbers for DSP changes.
- **Parameter IDs** (`fw/dsp/pedal_params.h`, Python twin `deskkit/pedal_settings.py`) are stable
  forever:
  - Add new IDs; never renumber or reuse one.
  - Old saved settings must keep loading.

## Extra care: anything that writes flash
Changes to `deskkit/flash_install.py`, the boot selector (`fw/boot_selector`), the settings log
(`fw/passthrough/pedal_settings_fw.h`) or the capture bank are the only way to really hurt
someone's pedal. These PRs need:
- tests for every refusal path;
- a dry run (`--dry-run`) report;
- a hardware report showing the read-back and the before/after flash comparison.

Keep the existing safety gates: whitelisted ranges, a backup first, read-back verification,
and recovery through the ROM loader (hold the footswitch at plug-in).

## Style
- Plain C in `fw/` (no allocation in the audio path) and Python 3.10+ standard library in
  `deskkit/` and `tools/` (numpy only in analysis/test code).
- Keep functions small and comments factual (what and why, with measured numbers).
- One topic per PR. Update the matching doc in `docs/` when behaviour changes.

## Reporting bugs
Use the issue template. The most useful details are:
- the `!sBTS` and `Q` status lines (from `tools/pc.sh con sBTS Q`, or `deskkit/desk_console.py sBTS Q`);
- the slot A image hash;
- your OS;
- what you did just before.
