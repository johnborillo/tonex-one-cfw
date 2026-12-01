# Next steps (written 2026-11-30)

State today: the pedal powers up as NAM from flash with your saved stereo amps. The knobs,
footswitch, LEDs and ALT layers work without a PC, and "Back to ToneX" works (app, or footswitch
held 5 s). Recovery is always available: hold the footswitch while plugging in. Details are in
[FLASH_INSTALL_PLAN.md](FLASH_INSTALL_PLAN.md), [CAPTURE_BANK.md](CAPTURE_BANK.md) and
`captures/controls/2026-11-30/`.

## 1. Freeze mode (knob lock), like the ToneX One's safe mode
User spec:
- **Hold ALT for a few seconds** (ToneX One's manual says 3 s for safe mode; start with 3 s).
  The LEDs flash quickly to confirm the pedal is **frozen**.
- While frozen, **knob movements are ignored**. Turning any knob makes the LEDs flash, as a
  signal that the pedal is in freeze mode.
- **Hold ALT again for the same time** to unfreeze. The LEDs flash a few times to confirm.

Notes for the implementation:
- The ALT state machine already treats a press longer than 1.5 s as "not a tap", so a 3 s hold
  event fits cleanly. A short ALT tap (layer change) and ALT + footswitch (bypass) stay as they are.
- On unfreeze, re-arm **pickup** on all knobs so nothing jumps to where the knobs were bumped.
- Footswitch while frozen: proposed to keep working (freeze locks the knobs only, as on the ToneX One).
- Open question: should freeze survive a power cycle? Proposed default: no (every power-up
  starts unfrozen, with the knobs live).
- Host tests for the hold timing and flash patterns, a RAM test on the pedal, then a slot A install.

## 2. Save straight from the pedal
Goal: store per-amp tweaks made on the pedal (ALT layers: level, drive, bass, treble) and the
current mode, so they come back after a power cycle without the PC.
- **Gesture + feedback:** for example, hold ALT + footswitch for 3 s, and the LEDs flash green
  to confirm. To be agreed.
- **Safe writes:** the NAM firmware writes only the capture bank area (0x180000–0x18FFFF),
  through the ROM's NOR flash driver.
  - Two bank copies with a sequence number. Write the new one, verify it, and only then mark
    it current, so a power cut mid-save keeps the previous bank.
  - Never touches the boot sector, the firmware slots, or anything of IK's.
- **Bank format v2:** add per-amp bass/treble (and later freeze or other settings). The
  firmware must still read v1 banks.
- **Audio during the save:** the firmware runs from internal RAM, so audio should keep
  running. Expect at most a short glitch. Measure it.
- This is the first time NAM itself writes flash: host tests, a RAM-only dry run (simulated
  flash), then a supervised test on the pedal.

## 3. App catches up with the pedal
- "Save amps to pedal" also stores per-amp bass/treble, and can read back what was tweaked on the pedal.
- The app talks to the NAM that's already running from flash, instead of reloading a RAM copy on "Start NAM".
- A firmware update button (slot A image through the verified installer).
- Optional **+6 dB louder** toggle (native level stays the default).
- Note: app sessions still use the 120-minute diagnostic timeout (that resets the pedal, which
  then boots NAM from flash).

## 4. Start-up glitch root cause
Right after the amps first start, the audio output (SAI) FIFO sometimes reports one error and
the DSP guard trips. The re-arm covers it (a short clean blip at power-up). Find the cause
(USB activity at start-up is the main suspect) so the start is clean.

## 5. More captures in flash
The bank area fits about 8 A2-Lite captures (64 KB). Ideas: footswitch or ALT browsing through
presets (the ToneX One uses footswitch + ALT for browsing), with LED colours per preset.

## 6. Smaller ideas
- Noise gate (cheap on the CPU; useful for high-gain captures). Reverb is unlikely: stereo
  A2 already uses about 77% of the processing time.
- Setup mode (ToneX One style: hold ALT about 6 s) for things like footswitch behaviour
  (cycle A/B/stereo vs on/off) and LED brightness.
- Tuner (the ToneX One holds the footswitch for it; ours is taken by "ToneX after 5 s", so
  it would need another gesture).
- Long soak test: a long playing session and many power cycles.

## 7. Before making the repo public (when you decide)
- Move the PC address, username and key name out of `tools/pc.sh` (into environment variables).
- Add a LICENSE (MIT fits TinyUSB/NAM).
- Write a public README: what it is, supported hardware/IK firmware, install and how to undo
  it, the recovery steps, "at your own risk", and "not affiliated with IK Multimedia".
- Commit authors are already set to your GitHub no-reply address.
