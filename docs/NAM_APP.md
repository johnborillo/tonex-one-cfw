# ToneX One NAM desktop app

Local app for the user's PC: a Python helper (`deskkit/nam_app.py`) drives the pedal
and serves a browser UI (`deskkit/nam_app.html`) at `http://127.0.0.1:8765` (bound to
localhost only). Double-click **`NAM App.bat`** in the desk kit (`%USERPROFILE%\tonex`).
Everything is RAM firmware: unplugging the pedal always returns to stock ToneX.

Firmware: runtime A2 image `passthrough-nam.elf` (built with
`python3 tools/build_audio.py --dsp-a2 --output .../passthrough-nam.elf`; SHA256 in
`deskkit/passthrough-nam.manifest.json`). It adds optional 20 Hz UI meters (`!sMT1`)
and never truncates status lines (bounded wait for CDC FIFO room).

## Features (v1)

| Area | What it does |
|---|---|
| Device | Status (NAM / stock ToneX / not connected); **Start NAM** (loads firmware muted, 48 kHz, DSP bypass, meters on, re-uploads the last A/B captures and mode); **Back to ToneX** (`!q`) |
| Library (PC) | **Add capture…** (validated A2-Lite `.nam`, de-duplicated by SHA256, saved in `%USERPROFILE%\tonex\nam_library`), **Rename**, **Delete**, **Load A / Load B** |
| Playing | Mode **A / B / Stereo (A left, B right)**, **Bypass** (same DSP path and latency, model off), **Mute** |
| Levels | **Input** = model drive (−12…+18 dB, 6 dB steps); **Output** −40…+6 dB (sample gain −18/−12 dB + paired DAC attenuation, 0.5 dB steps) |
| Meters | IN, OUT L, OUT R peak meters (~20 Hz) with peak hold and clip LEDs; footer: rate, CPU %, late blocks, FIFO errors, time until the diagnostic timeout returns to ToneX (120 min) |
| Calibrate (optional) | "Play your loudest for 5 s" → measures the input peak, suggests the AK4619 analog gain (3 dB steps, target ≈ −6 dBFS), applies **for this session only** (muted during the change, readback-verified). Never a startup default; refuses if the loudest peak is below −45 dBFS |

Not in v1: EQ/tone stack, noise gate, IR loading, finer input trim, knobs/footswitch,
persistence across power cycles.

## Verification (2026-11-30)

- 70 host tests incl. `tools/tests/test_nam_app.py` (simulated pedal: uploads with CRC,
  modes, bypass, mute, levels, calibration muting/readback/no persistence, HTTP routes,
  cross-origin POST refusal).
- Silent hardware smoke on home-pc (separate instance/library/port, output muted):
  Start NAM → 48 kHz deferred bypass with meters; add capture → Load A → model running;
  bypass on/off; levels; calibrate measure; +6 dB apply and back to 0 dB; final 0 late,
  0 guard, 0 FIFO errors, CPU 36.5%. Status lines verified complete with meters on
  (13/13 DSP/[a/AUDIO lines, 124 MTR lines in 6 s).
- Not yet: the user's own use of the UI (attended).
