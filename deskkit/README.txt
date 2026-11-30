ToneX One desk kit  (nothing is ever written to flash; unplug/replug = back to stock)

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
