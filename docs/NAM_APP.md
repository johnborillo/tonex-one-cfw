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
| Levels | **Input** = model drive (−24…+24 dB, **0.5 dB steps**; firmware `!sDxx`, exact float32 table); **Output** −40…+6 dB (sample gain −18/−12 dB + paired DAC attenuation, 0.5 dB steps) |
| Meters | IN, OUT L, OUT R peak meters (~20 Hz) with peak hold and clip LEDs; footer: rate, CPU %, late blocks, FIFO errors, time until the diagnostic timeout returns to ToneX (120 min) |
| Calibrate (optional) | "Play your loudest for 5 s" → measures the input peak, suggests the AK4619 analog gain (3 dB steps, target ≈ −6 dBFS), applies **for this session only** (muted during the change, readback-verified). Never a startup default; refuses if the loudest peak is below −45 dBFS |

Not in v1: EQ/tone stack, noise gate, IR loading, finer input trim, knobs/footswitch,
persistence across power cycles.

## Verification (2026-11-30)

- 69 host tests incl. `tools/tests/test_nam_app.py` (simulated pedal: uploads with CRC,
  modes, bypass, mute, levels, calibration muting/readback/no persistence, HTTP routes,
  cross-origin POST refusal).
- Silent hardware smoke on home-pc (separate instance/library/port, output muted):
  Start NAM → 48 kHz deferred bypass with meters; add capture → Load A → model running;
  bypass on/off; levels; calibrate measure; +6 dB apply and back to 0 dB; final 0 late,
  0 guard, 0 FIFO errors, CPU 36.5%. Status lines verified complete with meters on
  (13/13 DSP/[a/AUDIO lines, 124 MTR lines in 6 s).
- Not yet: the user's own use of the UI (attended).

## Update: fine input drive (2026-11-30)

Firmware `!sDxx` sets the model input trim in 0.5 dB steps (−24…+24 dB; `xx` = hex of
half-dB + 48). Legacy `!sT±n` still works but is now an exact 6.0 dB (×1.995) step
rather than ×2. `tools/check_live_nam.py --input-trim-db` replays it on the host.
Image: `deskkit/passthrough-nam.manifest.json`. On-pedal replay of a fractional
master trim (+3.5 dB) passed (see per-amp section below).

Design answer recorded for the next step: calibration = global analog input gain (one
physical input, affects both amps). Matching amps = per-amp **output** level; per-amp
**input** (drive) is also useful in stereo. Both should be optional per-capture
settings (absent = 0 dB/native) with the global Input/Output as masters.

## Per-amp drive and level (2026-11-30)

Each slot card has **Drive** (that amp's input) and **Level** (that amp's output),
−24…+24 dB in 0.5 dB steps. Values are **saved with the capture** in the PC library as
optional fields (`input_db`, `output_db`; absent = 0 dB native) and re-applied whenever
that capture is loaded (including Start NAM). **Native levels** clears them. The master
Input/Output stay on top; calibration stays global (one physical input).

Firmware: `!sExx`/`!sFxx` = slot A/B input, `!sGxx`/`!sHxx` = slot A/B output (hex of
half-dB + 48, same exact table as `!sDxx`). Model input = guitar × master trim × amp
trim (float32, in that order); in stereo each amp gets its own scaled block. Amp level
applies to that amp's side (stereo) or both ears (mono) **only while a model plays** —
bypass stays at the master level. `!A`/`!R` reset all to 0 dB. Status: `A2 ... amp_in=a/b
amp_out=c/d` (half-dB units).

Silent pedal verification (`captures/dsp/2026-11-30/a2amp-1-20261130/`, Matchless pair):
mono A with master +3.5 / amp −3.5 drive / −3.0 level replay within 9.5e-8; stereo
left (−3.5/−3.0) 9.1e-8; stereo right (+2.5/−6.0) 1.4e-7; bypass exactly dry × master
(amp level not applied); negative control (right replayed without its settings) fails
as expected. `tools/check_live_nam.py --slot-input-db/--slot-output-db`.
Not yet: the user's own use (attended).
