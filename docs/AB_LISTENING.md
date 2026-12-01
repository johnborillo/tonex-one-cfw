# Pedal vs desktop NAM: A/B listening kit (2026-12-01)

The conformance tests ([NAM_CONFORMANCE.md](NAM_CONFORMANCE.md)) prove the pedal *computes* NAM
Lite. This kit checks what comes out of the **jack**, analog stages included, against desktop NAM
Lite for the same DI at the same input level, and gives you a blind pair to listen to.

## At the desk (your PC + audio interface)
1. Once: `pip install sounddevice numpy pyserial`; copy `deskkit/ab_record.py` and `di.wav`
   (NAM's example DI, MIT, from `tools/_deps/nam-core/example_audio/input.wav`) to the desk kit.
2. Cables: interface **out → pedal guitar in**, pedal **out (left) → interface in**.
3. Pedal: NAM running with the capture to test in **mode A**, output on, EQ at noon and effects
   off (the report warns otherwise). Close the NAM app (the script needs the USB port).
4. `python ab_record.py --list`, then
   `python ab_record.py --output-dir ab-1 --play-device N --rec-device M`.
   If it warns about clipping, repeat with `--level-db -6` (pedal input) or lower the interface
   input gain (recording).
5. Optional, once per interface: interface out → interface in (no pedal),
   `python ab_record.py --output-dir loop-1 --loopback ...`.

## On the server
`python3 tools/ab_compare.py --record ab-1 --nam CAPTURE.nam [--loopback loop-1] --output-dir abc-1`
reports latency, the difference to desktop NAM (ESR and dB re signal) and the tone difference per
1/3 octave (minus the interface's own tone with `--loopback`), and writes `desktop_nam.wav`,
`pedal.wav` and a blind `X.wav` / `Y.wav` (answer in `report.json`, look after listening).

## Reading it
- The model itself is proven equal to NAM Lite; differences here come from the analog path
  (interface output, pedal input/output stages, cables) and from the input level match.
- Tested on simulated recordings (`tools/tests/test_ab_compare.py` and an end-to-end run with
  official NAM as the "pedal": latency and level recovered exactly, -71 dB at the added noise floor).
