# ToneX One NAM desktop app

> **Deprecated (2026-12-03):** the Python editor described here is replaced by the native
> **ToneX NAM** app ([app/README.md](../app/README.md)). It still works and shares the same library;
> it stays for developer tools (`cpu_soak.py`) and RAM test loads (*Start NAM*).

Local app for the user's PC: a Python helper (`deskkit/nam_app.py`) drives the pedal
and serves a browser UI (`deskkit/nam_app.html`) at `http://127.0.0.1:8765` (bound to
localhost only). Double-click **`NAM App.bat`** in the desk kit (`%USERPROFILE%\tonex`).
The app connects to installed NAM firmware or a RAM test session. Unplugging after a RAM test
returns to the installed firmware.

## Native app (Tauri, 2026-12-03)

`app/` is a native Windows editor with the same pedal protocol and file formats (Rust, checked
byte for byte against the desk kit by `tools/tests/test_app_conformance.py`); see
[app/README.md](../app/README.md). The Python app stays as it is; both use the same library.

- **Rig page:** the signal chain as a pedalboard (Input → Gate → Comp → [EQ] → Amp A/B → Cab A/B →
  [EQ] → Reverb → Output). Lanes A and B show which amp is playing in each mode; each effect's
  light switches it; the EQ block is dragged before or after the amps (0x41).
- **EQ analyzer:** the firmware streams two 120-bin spectra (1/12 octave, 20 Hz-19 kHz) taken
  just before and just after the EQ, wherever it sits (`!sSP1`, see EFFECTS.md). The app draws
  the input in grey, the output in blue and the EQ curve (same biquads as `geq.h`) on top, with
  draggable band dots, painting across bands, LC/HC handles and faders.
- **Compressor / gate:** live transfer curve with your playing as a dot, gain reduction, gate
  open/closed against its threshold. **Cab IRs:** picker and frequency response for each cab.
- **Library:** drag and drop `.nam` / `.wav` anywhere. **Pedal page:** the pedal's knobs live
  (layer, freeze), the two saves, system info, the GESTURES cheatsheet.
- Not ported: *Start NAM* (RAM test loads stay with `desk_load.py`).

## Live state and hall controls (2026-12-01)

The latest combined RAM trial includes the wider two-line hall and retuned spring; the
user confirmed **"Both are better"**. The complete host suite now passes **168 tests**.
See [EFFECTS.md](EFFECTS.md) for current CPU measurements and image hashes. The audition
used Mod 60% / rate 1.5× / low 1× without saving; registry defaults remain 30% / 1× / 1×.
The Phase 1 app measurements below were taken during the preceding hall trial and still
apply to the unchanged app implementation.

The updated Python app and combined hall firmware passed host and RAM tests. The user
confirmed that the hall sounds good and knobs/sliders respond promptly. Not installed yet;
the native Tauri Mac/Windows port is still pending.

- The firmware publishes a wrapping `chg=<uint32>` counter in its existing 20 Hz `MTR` lines.
  Registry writes, knob pickup changes, mode/bypass/layer/freeze changes and master volume
  ramp changes advance it. The worker requests `sPRM` and `sCTS` immediately on a new counter.
  Stable counters produce no periodic registry reads. Older firmware keeps the 1 s fallback.
- Serial input is buffered in chunks (including multiple complete and partial lines), avoiding
  Python's byte-at-a-time Windows `readline` overhead. SSE snapshots run at 20 Hz, slider
  debounce is 40 ms, and live edits have a priority queue. Short jobs do not disable live controls.
- Binary upload/reconnect jobs exclusively own the serial worker. Live edits during these jobs
  are disabled in the UI or immediately rejected with “Busy uploading or reconnecting”. They
  never wait behind a multi-minute upload or interleave with `!U` / `!u` frame bytes. The
  single worker remains the only serial owner; pending change reads wait for a console boundary.
- Hall-only sliders: Mod 0–100%, Rate 0.1–3×, Low decay 0.5–2×. The user selected defaults
  30%, 1×, 1×. Older firmware hides unsupported controls; Reset effects resets only supported IDs.
- Physical Windows test: 20 freeze/unfreeze changes (no explicit state read per change) reached
  the backend in **54.7 ms average, 94 ms maximum**, compared with 78.1 / 187 ms before buffered
  reads. Browser delivery adds up to the 50 ms SSE interval; this is a backend measurement,
  not a measured end-to-end UI latency. Evidence: `captures/dsp/2026-12-01/hall-live/live-state.json`.
- **149 host tests passed in the initial combined trial**, including changed-counter refresh and wrap, no idle polling with
  new firmware, older-firmware polling, priority jobs, partial/multiple serial lines, upload CRC
  safety and immediate rejection, effect resets, and localhost HTTP routes.

During the current RAM test, open `NAM App.bat` and connect to the running pedal. “Start NAM”
still loads the kit's existing `passthrough-nam.elf`; it has not been replaced with the new image.
Commit and slot A install require separate explicit user requests. Firmware installs remain in
the Python CLI. Next: Tauri stage 1 (live controls), then byte-exact capture upload, then calibration.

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
