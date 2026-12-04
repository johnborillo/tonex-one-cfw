# Desktop editor: live edits, instant saves (2026-12-01)

> **Deprecated (2026-12-03):** the Python editor described here is replaced by the native
> **ToneX NAM** app ([app/README.md](../app/README.md)). It still works and shares the same library;
> it stays for developer tools (`cpu_soak.py`) and RAM test loads (*Start NAM*).

Goal (user): edit the pedal like TONEX Editor: tweak, switch, enable/disable live, and save
without flashing firmware or waiting minutes.

## How it works
| Action | Before | Now |
|---|---|---|
| Tweak (levels, drive, bass, treble, mode) | live, RAM | live, RAM; **every parameter readable** (`!sPRM`); knob tweaks on the pedal show up in the app within ~1 s |
| Save tweaks | installer: pedal leaves NAM, ~3 min, no sound | **Save settings**: the running firmware appends one 256-byte record (v4) to its own settings log, no reboot (RAM stand-in until the supervised flash test) |
| Change captures | installer, ~3 min | same (captures go in the bank); now also writes the settings (incl. per-amp bass/treble) as the bank's first record |
| Firmware update | installer | unchanged (the only time firmware is written) |

The app connects to the NAM that boots from the pedal's flash (no RAM reload needed). The banner
says so; **Start NAM** still loads a RAM copy for testing.

## Firmware interface
- Parameter registry `fw/dsp/pedal_params.h` (Python twin `deskkit/pedal_settings.py`, tested
  equal): `01` mode, `10-13` amp A level/drive/bass/treble, `18-1B` amp B; half-dB int8. IDs are
  stable forever; `20-3F` reserved for gate/compressor/reverb.
- `!#IIVV` set (applied at once; the reply is the full `PRM` line), `!sPRM` read all.
- Saved settings (`fw/dsp/pedal_settings.h`, v4 since 2026-12-02): (id, value) pairs, power-cut-safe append log in
  flash 0x18E000-0x18FFFF, tied to the bank by its header CRC, applied at power-up. Unknown ids
  are ignored (newer saves on older firmware). Instant save refused after a capture upload in the
  same session (the settings belong to the stored captures; use Save amps).
- `!sPSW` save to the RAM stand-in (default), `!sPSA` arm + `!sPSF` save to real flash.

## Real flash: supervised session 2026-12-01: PASSED
Backup (`89a7f69c…`), slot A install of the new firmware (readback ok, only slot A changed), `!sNOR`
(init=1, 256 B pages, 4 KB sectors, no write), first real save `!sPSA !sPSF`: `save=0 seq=1`,
**1.37 ms, no audio dropout**; after a power cycle every parameter was restored (user: "reverb is
on"). Evidence: `captures/flash/2026-12-01/install-and-first-save.json`. Then made the default
(slot A `f535de28…`): a flash boot arms real-flash saves; the ALT + footswitch gesture saved
mode B (user: 3 green flashes) and the pedal booted back into B after a power cycle (`seq=2`).
The app saves to flash when the NAM runs from flash (`--test-memory-saves` forces RAM).

## Real flash: the plan that was followed
The ROM FlexSPI NOR driver code is in `fw/passthrough/pedal_settings_fw.h`, **disarmed at every
start**, hard-limited to 0x18E000-0x18FFFF. Assumptions to confirm (ROM API tree at 0x0020001C,
FlexSPI instance 0, IK's option words, 256 B pages / 4 KB sectors, flash offsets):
1. Pedal booted normally (NAM from flash, your amps). RAM-load the dev image as usual, `!sCBL`.
2. `!sNOR` - driver init only, no write: expect `init=1 page=256 sector=4096 readback=same`.
   If it hangs: unplug/replug (nothing was written); report and stop.
3. Record a flash backup first (`deskkit/flash_readonly.py`).
4. `!sPSA` then `!sPSF`: expect `save=0 ... flash=0/1 took_us=...`; watch the audio meters
   (expected: no dropout for a 256-byte program; measure).
5. Unplug/replug: the pedal must boot with the saved values (`!sPRM`), and `flash_install.py
   --dry-run` must show changes only inside 0x18E000-0x18FFFF.
6. Then: `nam_app.py --real-flash-saves` for the editor; later make it the default.

## Tests
`tools/tests/test_pedal_settings.py` (registry twin, v2 records, power cut at every byte-step),
`tools/tests/test_nam_app.py` (editor against a simulated pedal: live bass/treble, knob
read-back, quick save RAM vs flash, refusal after capture upload, older firmware),
`deskkit/verify_pedal_settings.py` (on the pedal, RAM only: registry, saves, wrap, restore).

## Update 2026-12-01 (later): editor follows the pedal, 0.1 dB, effects tools
- The app shows the pedal's real mode, bypass and mute (from `PRM` / the audio status), and its
  mode / bypass buttons go through the registry (`0x01`, new `0x02` bypass) so the LEDs, footswitch
  and app agree. Bypass is never saved (every power-up starts active).
- Per-amp level / drive / bass / treble in **0.1 dB** steps: registry values are int16 (`!#IIVVVV`),
  settings records v3 (id, int16); v2 records (the 2026-12-01 saves) are still read and converted
  (checked on the pedal: save #2 restored as mode B, A bass +3.0 dB, A drive +5.5 dB). Exact 0.1 dB gain
  table equal bit for bit to the old half-dB table at every half-dB point. Knobs keep 0.5 dB detents.
  The bank keeps half-dB entries; the exact values ride in the settings record.
- Reset effects button; compressor panel with the transfer curve, a live
  level dot and a gain-reduction meter (firmware meter line `gr=` 0.1 dB, `gate=` open/closed).
- Levels panel: **Master** shows the pedal's normal-layer knobs live (volume, drive, bass, treble; the
  firmware's `CTL` line via `!sCTS`, polled with `!sPRM`), read-only because they follow the knobs'
  physical position. It replaces the old "Input" slider, which was the same master drive.

## Update 2026-12-01: hall modulation and prompt state updates (RAM-tested)

Hall adds `0x36 rev_mod` (percent, default 30), `0x37 rev_mod_rate` (tenths ×, default 10),
and `0x38 rev_low` (tenths × low decay, default 10). The app shows these only for Hall and
supported firmware. Missing parameters in older saves restore the registry defaults; unknown
IDs stay ignored. Reset effects also remains compatible with firmware lacking these controls.

The `MTR chg=` counter triggers immediate `sPRM` + `sCTS` reads instead of the 1 s poll;
old firmware still polls. Sliders debounce at 40 ms. Long binary uploads explicitly reject live
edits while owning the console, preserving frame CRCs. The user approved the RAM session's
sound and responsiveness. Details and measurements: [EFFECTS.md](EFFECTS.md), [NAM_APP.md](NAM_APP.md).

## Update 2026-12-02: EQ panel, settings v4, `--lab` console
- **EQ panel** (Effects): on/off, **Pre / Post**, 10 vertical band sliders (31 Hz-16 kHz, ±12 dB in
  0.1 dB, double-click = 0 dB), low cut (20-300 Hz) and high cut (2-20 kHz), each with its own
  on/off, and a response curve drawn from the same RBJ formulas as `fw/dsp/geq.h`. Live like the
  other effects (`/api/param`, registry 0x40-0x45 and 0x48-0x51, read back through `!sPRM`).
  Hidden on firmware without the EQ. **Reset effects** now resets the EQ too (position: post).
- Settings records **v4**: a v3 record holds at most 36 values and the EQ brings the
  total to 40, so records are now 256 bytes (one NOR page, 16 per sector, up to 78 values). v2 and v3
  records are still read: the first save after the update appends a v4 page after the newest v3 one.
  Old (v3) firmware ignores v4 records (after a downgrade it starts from the defaults). Wear: one
  sector erase per 32 saves (was 64). Host tests: v3 log then v4, a v3 in a sector's last slot, a
  misaligned v4, the whole registry in one record, power cuts at every byte-step.
- **`nam_app.py --lab`** (off by default; used by `deskkit/cpu_soak.py`): `POST /api/lab/console`
  sends allowlisted console tokens while the app keeps the COM port and polls as usual: status
  (`Q`, `sVST`, `sBTS`, `sPRM`, `sCTS`), the load injector `iNNN`, kernel options, parameter
  tokens `#IIVVVV`, bank read (`sNOR`, `sCBL`) and stereo start. Anything that writes flash,
  uploads or resets is refused before a byte is sent (`test_cpu_soak.py`).
- Not yet seen in a browser on the desk PC (desk PC offline): the page passes the app tests
  and a JS parse only.

## Update 2026-12-02 (later): cab IRs
- **Cab IR card** (Effects): on/off, Mix (% wet), IR A / IR B level (-24..+12 dB, double-click =
  0 dB), what each pedal slot holds (name, mono/stereo, length, playing) with **Clear**, and an IR
  library on this PC: **Add IR…** (.wav), Load A / Load B, Rename, Delete. Registry 0x58-0x5B,
  live through `/api/param` like the other effects. Hidden on firmware without IRs.
- The library stores each IR already prepared (`<id>.nir`, the exact upload payload; the name is
  re-applied on upload, so a rename re-uploads an IR that is loaded). **Start NAM** restores the
  assigned IRs after the captures. **Save amps to pedal** writes them with the captures (the IR
  block at bank +0x8000, CAPTURE_BANK.md). **Reset effects** also resets the IR settings; the IRs
  stay loaded.
- Firmware: `!Ua` / `!Ub` uploads, `!sUaA` / `!sUbA` commit, `!sUaX` / `!sUbX` clear, `IRSLOT`
  lines in `!sULS`, `!sVIR` lab check (EFFECTS.md). The app refuses IR jobs on firmware without
  IRs before sending anything (`test_nam_app.py`).
- Not yet seen in a browser on the desk PC: app tests and a JS parse only.
