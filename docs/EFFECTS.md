# Effects prototypes: stereo reverb, noise gate, compressor (2026-12-01)

Our own implementations of textbook designs (no third-party code). Built and verified on the host
and on QEMU's Cortex-M7. **In the firmware since 2026-12-01 (later the same day), off by default**
(`fw/passthrough/pedal_fx.h`, parameters 0x20-0x34, editor panel); not yet heard or timed on the
pedal (kernel_lab.py measures them with all effects on).

| Effect | File | Design | Cost (stereo 32-frame block, QEMU M7) |
|---|---|---|---|
| Stereo reverb | `fw/dsp/reverb.h` | pre-delay (0-40 ms) -> 4 Schroeder all-passes -> 8-line FDN (21-61 ms, mutually prime), per-line damping + RT60 gains, fast Walsh-Hadamard; L/R from orthogonal sign rows (wide even from one amp); dry untouched, wet added | 9.1k instructions (~2.3%); state 74 KB (ITCM) |
| Noise gate | `fw/dsp/dynamics.h` | peak follower, open/close thresholds with hysteresis, hold, 1 ms open / set release, floor (range) | 1.0k (~0.25%) |
| Compressor | `fw/dsp/dynamics.h` | feed-forward, soft knee, attack/release smoothing on gain reduction, makeup | 2.7k (~0.7%) |
| Spring reverb | `fw/dsp/spring.h` | two springs (L/R, 33 / 39 ms transit), each 16 stretched first-order allpasses (K = 3, a = -0.72: the dispersion "chirp", 8 ms low-vs-high arrival spread) in a feedback loop with tone lowpass and decay gain, output highpass; after Valimaki, Parker & Abel (JAES 2010), our own code | 13.9k (~3.5%); state ~16 KB (ITCM) |
All three together ~3.2% of the block. Placement: gate and compressor on the guitar input before
the amp; reverb after the amp(s), stereo by default.

## Verified
- Off = untouched, bit-identical (the NAM Lite conformance check stays exact).
- Reverb vs an independent float64 reference: -128.5 dB; RT60 0.814 / 2.004 / 5.008 s for
  0.8 / 2 / 5 s settings; L/R tail correlation -0.04; stable at 10 s decay with loud input.
- Gate: transparent while open (bit-identical), -40 dB range after hold + release, no chatter in
  the hysteresis band. Compressor: static curve = formula within 0.01 dB, transparent below the
  knee, attack time constant ~10 ms as set; own log2/exp2 (1.4e-6 / 1.1e-7).
- Same bits on x86 and the Cortex-M7 at -Os and -O3 (`tools/qemu_a2/fx_cost.py`,
  `tools/tests/test_qemu_fx.py`). Two determinism rules found on the way: no libm in effects
  (glibc and newlib round expf/powf differently: `fw/dsp/fx_math.h`), and implicit FMA fusion off
  in effect code (GCC fuses across statements after inlining, differently per -O level).

## Listening renders
`tools/render_fx.py --nam X.nam --reverb DECAY:WET_DB[:DAMP_HZ[:PREDELAY_MS]] [--gate=-60]
[--comp=-30:3] --normalize=-3 --out clip.wav`: NAM's DI -> effects -> your capture through the
pedal's kernel -> stereo WAV. 2026-12-01 renders (git-ignored): `captures/conformance/2026-12-01-baseline/wav/fx*`.

## In the firmware
- Gate + compressor on a copy of the input block before the amp; reverb after DC blocker + EQ.
  Off = no code runs (same pointers, same path).
- Mono amp + reverb: the block processor writes the second channel; the SAI interrupt uses it
  only after 3 consecutive blocks have it (and back the same way): never a stale block.
- Parameters double-buffered like the EQ; the reverb state (74 KB) in ITCM; saved with the
  settings (on/off included). Editor: Effects panel. Pedal checks: verify_pedal_settings.py
  (switching, no SAI errors), kernel_lab.py (CPU with effects on). Next: your listening.

## Spring reverb (2026-12-01, later)
Reverb type selector (parameter 0x35: 0 hall, 1 spring; mix / decay / tone shared, no pre-delay).
Verified: float64 reference -123.6 dB, RT60 1.008 / 2.487 / 5.021 s for 1 / 2.5 / 5 s, dispersion
(group delay 57 ms at 100-200 Hz vs 48 ms at 3-12 kHz), L/R decorrelated, stable at 10 s, bit-identical
x86 / Cortex-M7. 16 stages at a = -0.72 give the same 8 ms chirp as 24 at -0.62 for a third less CPU.
On the pedal (RAM test): stereo + gate + compressor + spring 68.5% avg / 69.4% max, 0 late, 0 SAI errors.
