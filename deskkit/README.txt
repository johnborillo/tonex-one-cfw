ToneX One desk kit (Windows/macOS/Linux; RAM-only, power cycle = stock)

Normal audio development (no internal probes required):
  Install a matching newly built passthrough.elf and desk_load.py, then:
    python desk_load.py
  This resets the codec, verifies the board's clean profile, and enables stereo
  passthrough at the conservative -12 dB sample gain. --muted leaves it silent.
  --elf PATH selects a named test image. The default diagnostic timeout is 20 min.

Runtime A2-Lite captures (named passthrough-a2runtime.elf; no rebuild per capture):
    python desk_load.py --elf passthrough-a2runtime.elf --muted
    python capture_upload.py add left.nam --slot 0
    python capture_upload.py add right.nam --slot 1
    python capture_upload.py list
    python capture_upload.py switch --slot 0
    python capture_upload.py pair
    python capture_upload.py edit --slot 1 --name "Right capture" --balance-db 3
    python capture_upload.py remove --slot 1
  switch/pair are muted measure mode unless --listen is explicitly supplied.
  Attended listening: switch --slot 0 --listen, or pair --listen (fixed -18 dB).
  Slots are RAM-only and clear on reset/reload. Optional balance absent = native;
  no loudness compensation. Only exact 48 kHz A2-Lite shapes are supported.
  Needs capture_upload.py, capture_protocol.py and a2_model.py beside desk_load.py.
  The uploader verifies runtime capability before binary transfer. Runtime mono
  uses ITCM code and stereo uses DTCM automatically; output levels are unchanged.
  Details and remaining listening acceptance: docs/A2_RUNTIME_UPLOAD.md in repo.

Explicit controls through the portable console (not a CON-named Windows file):
    python desk_console.py --gain-db -6 --unmute
    python desk_console.py --volume-db -12
    python desk_console.py --mute
    python desk_console.py --timeout-minutes 90
    python desk_console.py Q --seconds 2
  Sample gain is -48..+12 dB in 6 dB steps. DAC attenuation is -60..0 dB in
  0.5 dB steps; the two extra DAC outputs remain muted. Use a conservative level
  when checking headphones. A/R reapplies the default profile and mutes samples.

Unattended checks:
    python verify_startup.py --elf passthrough.elf --output-dir NEW-DIR
    python verify_controls.py --output-dir NEW-DIR
    python watch_audio.py --seconds 1800 --output-dir NEW-DIR
  Use a different empty/new directory for each run. These checks cannot confirm
  analog sound quality, comfortable volume, or physical power cycling.

Legacy pin-ID/bench setup (not needed for normal audio/NAM work below):

One-time setup (Terminal):
  python3 -m pip install --user spsdk pyserial
  For pin-ID also: install PulseView for macOS from https://sigrok.org/wiki/Downloads
  (drag to /Applications; the script uses the sigrok-cli inside it), or: brew install sigrok-cli

A) Passthrough test firmware (multimeter tests):
  python3 desk_load.py

B) Pin-ID of a test point (which chip pin drives it):
  - Analyzer USB -> this Mac. GND clip -> gold mounting ring / jack metal. CH0 jumper = probe.
  - ONLY probe points <= 3.3 V (e.g. TP23). NEVER TP24 (+7.4 V) or TP22 (-6.5 V) with the analyzer.
  - Pedal plugged in (stock), then:  python3 desk_load.py pinid
  - When told, hold the probe on the test point for ~20 s. It prints RESULT: <pad name>.
  - The pedal returns to stock by itself after ~2 min (or unplug/replug).
