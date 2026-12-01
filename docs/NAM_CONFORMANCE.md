# Does the pedal sound like NAM? (conformance tests, 2026-12-01)

Claude cannot listen, so "sounds the same" is checked by comparing numbers: the same input
samples go through the pedal's code and through the official NeuralAmpModelerCore (the code NAM
players use), and the outputs are compared sample by sample. That is stricter than an ear test.
Listening renders are produced as well, for your own A/B.

## The three levels
| Level | What runs | Tool | Pass rule |
|---|---|---|---|
| 1. Host | pedal kernel (x86 build) vs official NAM, same capture | `tools/nam_conformance.py` | CHECK 1: difference <= -100 dB re signal |
| 2. Cortex-M7 | pedal kernel compiled exactly like the firmware, every option mask, on QEMU's Cortex-M7 | `tools/qemu_a2/run.py`, `tools/tests/test_qemu_a2.py` | bit-identical to the x86 build and to every other mask |
| 3. The pedal | the real chip, every mask, fixed input through slot A's capture | `deskkit/kernel_lab.py` then `tools/check_lab_crc.py` | output CRC = host replica's CRC (bit-identical) |

Chain: pedal chip == host kernel (level 3) and host kernel == official NAM Lite within float
rounding (level 1) => the pedal computes NAM Lite. Levels 1 and 2 run in the unit tests
(`test_nam_conformance.py` on NAM's own example A2 model, `test_qemu_a2.py`).

## CHECK 2: Lite vs what your computer plays
For an A2 capture NAM players run the **Full** size by default (8 channels; the pedal runs Lite,
3 channels: Full needs ~7x the arithmetic and cannot fit). CHECK 2 measures that gap with NAM's
own metric (ESR) plus level and 1/3-octave tone differences, and flags any change against a
saved baseline (it must not move: the models are fixed).

Baseline `captures/conformance/2026-12-01-baseline/` (your two Matchless captures):
| Capture | Signal | Pedal vs NAM Lite | Lite vs Full ESR | Notable tone difference (Lite - Full) |
|---|---|---|---|---|
| A 3 MV30 | DI guitar | -131.5 dB | 0.009 | 2-6 kHz -6..-15 dB |
| A 3 MV30 | DI +6 dB (0 dBFS peak) | -131.4 dB | 0.079 | |
| J 5 ES412 | DI guitar | -127.0 dB | 0.010 | 2.5-6 kHz -3..-9 dB, < 80 Hz -3..-8 dB |
| J 5 ES412 | DI +6 dB | -126.1 dB | 0.035 | |
So the pedal is an exact NAM **Lite**; Lite itself is darker in the upper mids than Full on
these captures. If your NAM player offers a model-size control, its smallest size should sound
like the pedal; the renders in `.../wav/` (git-ignored) let you A/B input / pedal / lite / full.

## Workflow for every optimisation or feature
1. `python3 tools/nam_conformance.py --nam A.nam --nam B.nam --output-dir conf-N --baseline captures/conformance/2026-12-01-baseline/report.json`
   (first time: add `--setup`; fetches NAM core at the pinned revision into git-ignored `tools/_deps`).
2. `python3 -m unittest discover -s tools/tests` (includes QEMU bit-exactness and level 1).
3. On the pedal: `kernel_lab.py`, then `check_lab_crc.py --summary .../summary.json --nam ...`.
For new effects (reverb etc.): with the effect off the chain must still pass CHECK 1 exactly;
with it on, its output is compared against a float reference implementation of the effect the
same way (to be added with the effect).

## Limits
- Analog in/out (codec, op-amps) is not covered; the earlier line-in measurements
  (`tools/linein.py`) are the tool for that, at the desk.
- Input level: NAM players may apply input calibration (dBu); the pedal feeds the model at its
  verified 0 dB input gain. CHECK 1/2 compare the models at identical digital input.
