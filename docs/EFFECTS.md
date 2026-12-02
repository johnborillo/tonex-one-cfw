# Effects prototypes: stereo reverb, noise gate, compressor (2026-12-01)

## Current RAM trial: stronger hall and less metallic spring (2026-12-01)

The user requested a stronger hall modulation range and a less metallic spring, approved
trying both on the pedal, and confirmed **"Both are better"** after the RAM trial. This is the
current tested implementation; the earlier hall trial below is historical. **No flash write,
commit or push has been made.** Unplug/replug restores the previously installed firmware.

- Hall modulation now reaches **±48 samples** at 48 kHz (four times the first implementation).
  The four-line version reached **70.06% maximum CPU**, above the 70% limit. Following the
  handoff's first fallback, production uses **two moving lines (1 and 5)**, retaining the full
  depth and per-sample deterministic LFO. The initial wider listening clips use four moving
  lines; `hall-ram-two-lines.wav` renders the exact two-line audition settings.
  Mod 0 / low 1× remains bit-exact against the frozen original hall.
- Spring now couples the tanks through an orthogonal feedback matrix, uses 12 staggered
  allpass coefficients and different stretches (3 and 2 samples), and rotates output taps
  by 30° for stereo separation. Tone filters the first wet reflection as well as repeats.
  The old spring is preserved in `tools/tests/spring_v1.h` for regression comparisons.
  Spring ignores the hall modulation and low-decay controls.
- Host and QEMU M7 match byte for byte at `-Os` and `-O3`. The physical chip also matches
  the host over 24,000 stereo diagnostic frames: hall **`64bb0357`**, spring **`24ad455c`**.
  **168 host tests pass**, including neutral hall equality, independent float64 references,
  decay, stereo width, first-reflection tone filtering, block boundaries and 30-second
  maximum-setting stability. The four-line alternative's diagnostic remains tested too.
- Two-line hall costs **15,036 / 14,474 instructions per 32-frame stereo block** at
  `-Os` / `-O3`; spring costs **9,322 / 8,966**. Spring's inner loop explicitly uses `-O3`
  with contraction off. Compiler-only changes to the hall did not improve physical CPU
  enough; the tested hall keeps its normal firmware optimization.
- Hall state: **74,560 bytes**. Tested firmware `.itcm_bss`: **232,964 bytes**; lower DTCM
  sections plus the 4 KiB heap and 4 KiB stack reserve: **116,308 bytes**.

Physical stereo amps + gate + compressor, production kernel mask **0x7f**, physical controls
active, 8 seconds per case:

| Setting | Average CPU | Maximum CPU |
|---|---:|---:|
| Hall: Mod 0, low 1× | 66.41% | 67.27% |
| Hall: Mod 100, rate 3×, low 1× | 67.29% | 68.12% |
| Hall: Mod 100, rate 3×, low 2×, maximum decay/tone/wet | 67.92% | **68.76%** |
| Spring: 2.5 s, Tone 4 kHz | 66.26% | 67.05% |
| Spring: maximum decay/tone/wet | 66.26% | **67.08%** |

All cases had zero late blocks, guard failures, RX errors and TX errors. Evidence:
`captures/dsp/2026-12-01/reverb-retune/{four-line,two-line}.json`.

The listening session started with Hall **Mod 60%, rate 1.5×, low decay 1×**, decay 2.5 s,
Tone 6 kHz, wet −8 dB and pre-delay 15 ms; spring was auditioned at Tone 4 kHz.
Registry defaults remain the previously selected **30%, 1×, 1×**. No settings were saved.
Native capture output gain is unchanged. Clips and reproducible commands are recorded in
`captures/conformance/2026-12-01-reverb-retune/audition.json`, with one common playback gain.

Tested RAM ELF: `/tmp/reverb-retune-two.elf`, SHA256
`e7746fc54211aca20ff25aeed6ea5fef3fb064483f34dd13dce885547438a98f`.
Prepared slot A image (local only, **not installed**): `/tmp/nam-a-reverb-retune.bin`,
99,964 bytes, SHA256 `fdb43950805a308421eb8354e89ab881fa0d9adfb000a6e8b507582cb8a09588`.
The desk kit's default `passthrough-nam.elf` has not been replaced: connect the app to the
running RAM session; **Start NAM** would reload the older kit image.

## Earlier hall upgrade: host and physical pedal verified (2026-12-01)

Historical first trial (superseded by the retune above), not installed or committed. The user chose **Mod 30%, rate 1.0×, low decay
1.0×** after the comparison renders, then confirmed: **"Hall sounds good; knobs and sliders
respond promptly"** on the physical pedal with the updated Python app. The spring is unchanged.

- Four alternating lines (1, 3, 5, 7) have independent uint32 phase accumulators at
  0.35 / 0.47 / 0.61 / 0.83 Hz, times the rate setting, with quadrature starting phases.
  A smooth signed parabolic sine approximation runs every sample; no libm or random source.
  Depth is ±12 samples at 48 kHz at 100% (±0.25 ms).
- Linear fractional interpolation uses two adjacent samples. It is inexpensive and bounded;
  the small high-frequency loss is a deliberate tradeoff against an extra allpass interpolator.
  Each moving line has 14 extra samples. The unmodulated lines keep their original delays.
- Each line's low shelf is `g + (g_low-g)*(1-a)/(1-a*z^-1)`, with
  `a = exp(-2*pi*250/fs)` and `g_low = exp(-ln(1000)*line_length/(fs*decay*low_mult))`.
  Coefficients use deterministic `fx_math.h` in thread mode. The existing tone lowpass remains
  in series: its original behavior is preserved so neutral settings reproduce the old hall.
  DC decay is set per line; the transition around 250 Hz means octave-band measurements
  approach, rather than exactly equal, the DC target.
- New stable IDs: `36 rev_mod` 0–100, default 30; `37 rev_mod_rate` 1–30 tenths,
  default 10; `38 rev_low` 5–20 tenths, default 10. Missing or invalid known parameters
  restore registry defaults, including older v3 records without these IDs. Unknown IDs remain
  ignored. App controls are Hall-only; Reset effects also works with older firmware.

Verification:

- Mod 0 / low 1.0× is **bit-exact** against the frozen original implementation
  (`tools/tests/reverb_v1.h`) at short/default/maximum decay, dark/bright tone, and 0/10/39 ms
  pre-delay. The float64 reference test still passes below −100 dB. Wet off freezes state and
  leaves both buffers untouched. Arbitrary block lengths match the 32-frame processing path.
- Mod 50 / low 1.5× is bit-exact x86 vs QEMU M7 at both actual `-Os` and `-O3` compilation.
  The cost harness now applies `-O3` to the effect itself as well as its wrapper.
  The physical RT1062's `!sVRV` diagnostic matches the host CRC **`d751f7ff`** over 24,000
  stereo frames (fixed input, 2.5 s decay, 6 kHz tone, −8 dB wet, 15 ms pre-delay).
- Stable for 30 s with loud input for the first 10 s, 10 s decay, 100% modulation, 3× rate,
  2× low decay: finite, bounded, decaying tail. For decay = 2 s, modulation = 50%, tone damping
  disabled, measured T20-extrapolated RT60s are:

  | Low multiplier | 63–125 Hz | 800–1600 Hz |
  |---|---:|---:|
  | 0.5× | 1.144 s | 1.751 s |
  | 1.0× | 2.029 s | 1.876 s |
  | 1.5× | 2.842 s | 1.930 s |
  | 2.0× | 3.521 s | 1.943 s |

  All are within 15% of the low-band and mid-band targets. The same neutral hall retains
  the original unmodulated RT60 checks.
- State: **73,984 bytes**, +272 bytes. The RAM-tested image uses 232,580 bytes of `.itcm_bss`;
  lower DTCM sections plus the 4 KiB heap and 4 KiB stack reserve total 115,008 bytes.
- QEMU: enhanced hall **17,183 instructions/block at -Os**, **16,717 at -O3**; neutral
  10,751 at -Os. This exceeds the approximate 13k instruction target, but the physical CPU
  limit passes, so four lines and per-sample LFO updates are retained without fallback.
- Physical stereo amps + gate + compressor, production kernel mask **0x7f**, 8 s per case:

  | Hall setting | Average CPU | Maximum CPU |
  |---|---:|---:|
  | Mod 0, low 1× | 65.74% | 66.65% |
  | Mod 100, rate 3×, low 1× | 67.58% | 68.46% |
  | Mod 100, rate 3×, low 2× | 68.21% | **69.13%** |

  Zero late blocks, guard failures, RX errors, and TX errors in every case. An earlier run
  reached 69.31% maximum. Reproduce with `deskkit/kernel_lab.py --effects-only --seconds 8`;
  this explicitly uses and restores the production 0x7f mask. `--no-load` reuses an already
  RAM-loaded lab image. Evidence: `captures/dsp/2026-12-01/hall-live/summary.json`.

Listening renders (same DI and Matchless capture, normalized only for listening to −3 dBFS):
`captures/conformance/2026-12-01-hall-upgrade/wav/hall-{original,mod30,mod60,mod30-low15}.wav`.
`tools/render_fx.py` now accepts `--reverb-mod`, `--reverb-rate`, and `--reverb-low`.
Native capture output gain is unchanged.

Tested RAM ELF SHA256: `9ec8a0fed34aeb327a47608978d6d85f4ae7710983fe5b9171e24b6af29e81e1`.
Prepared slot A image SHA256: `157ca53128160b0c619d86c37a2ccf41900e2aba0aed9ec6b40d4fb643f1f5c4`
(`nam-a-hall-live.bin`, copied to the desk kit; **not installed**).

The sections below describe the original effect implementations and their earlier verification.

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
