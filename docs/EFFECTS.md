# Effects: stereo reverb, noise gate, compressor (2026-12-01), EQ and cab IRs (2026-12-02)

## Pedal output level (2026-12-04)

Owner request after a user ran the pedal in a Pod Go effects loop: about 18 dB quieter with the
loop on. The cause is the fixed native output gain (sample gain −18 dB, chosen for headphone
listening on 2026-11-30); the big knob only adds up to +6 dB on top of it.

- **Parameter 0x03 `out_level`**: 0.1 dB, 0..180 (0..+18 dB), default 0. Saved with the pedal's
  settings; records from before it restore 0 (native). Not touched by "Reset all effects".
- **In the audio path** (`dsp_transport.h`): one more factor on the output gain, after the big
  knob's, `dsp_gain_t[v + 240]` (the same 0.1 dB table as the per-amp levels). At 0 the factor is
  exactly 1.0, so the default path is bit-identical to before.
- **App:** a Pedal output card in the Output editor (knob plus Native / Line level buttons); the
  Output block shows the value next to Stereo/Mono when it is above 0. Greyed out on firmware
  without the parameter.
- **Memory:** the loaded DTCM image had 88 bytes left below the loader IVT; this change needed 96.
  The two PendSV input scratch buffers (`g_a2_in_l/r`, 256 bytes, written in full before each use)
  moved to the NOLOAD upper DTCM with `g_a2_state`: 248 bytes free now.
- **Pedal RAM test** (stereo pair, saved bank, 48 kHz): +18 dB raised the output peaks by
  +19.3 / +17.7 dB (L / R, medians of 8 idle-noise readings each; the expected 18.0 within the
  noise-peak scatter), no clips, `proc_max` unchanged (~252.6k cycles), late 0, guard 0; values
  181 and -1 refused. The RAM save/restore round trip was not run on the pedal (host tests
  cover the record code, including an older record restoring 0).
- **Installed** in slot A (owner's go-ahead): ELF `871b9739…`, image `289b4585…` (102,388 bytes);
  dry run then install passed, only the 25 slot A sectors changed, boots NAM from flash with
  both saved amps and settings (`03=0` reported).


The owner chose to remove the spring to free ITCM for cab IRs
([plan](2026-12-02-plan-eq-cab-ir.md)). Gone: `fw/dsp/spring.h`, `spring_check.h`, the
`!sVSP` lab check, the host/QEMU spring tests, `render_fx.py --spring`, and the app's
Hall / Spring selector. `.itcm_bss` drops from 232,964 to **217,388 bytes** (15,576 bytes
freed, ~43.5 KB of ITCM now free); `.text` (DTCM) shrinks by 2,136 bytes.

Parameter **0x35 `rev_type` stays reserved** with range 0..0. A saved record with
`rev_type = 1` restores 0 (the hall) and the rest of the record loads as before
(`test_spring_save_loads_as_hall`). The firmware no longer reports or saves 0x35, and a
live `!#350001` is refused. The sections below still mention the spring as history.

## EQ spectrum analyzer (2026-12-03)

`fw/dsp/spectrum.h` + `dsp_spx_*` in `dsp_transport.h`: two taps at the EQ's position (pre: the
guitar after gate/compressor; post: the left/mono output after amp + IR), one just before the EQ
and one just after it, written into two 8192-sample rings in NonCacheable OCRAM from the DSP
interrupt (a store per sample; only while the app asks for frames). The analysis runs in the main
loop on request: Hann window, 1024-point radix-2 FFT at full rate above 1.5 kHz and on a 23-tap
FIR copy decimated by 4 below it, then 120 bins at 20·2^(i/12) Hz (the max of the FFT bins inside each
1/24-octave edge, else the nearest bin).

- `!sSP1`: send one frame (and start the taps); `!sSP0`: stop. Replies
  `SPA seq=N pos=P eq=E <240 hex>` + `SPB seq=N <240 hex>` (byte = 2·(dBFS + 120)), or
  `SPX none pos=P` when the taps have not filled yet. The app asks for ~10 frames/s only while the
  EQ editor is open; nothing runs otherwise.
- Cost: ~0.88 M instructions per frame in the main loop (QEMU, `fx_cost.py spectrum`), none in the
  DSP interrupt besides the two stores.
- **DTCM:** the image is now 0x1CFA8 of the 0x1D000 cap (88 bytes left); the console line buffers
  moved to NonCacheable to make room. The next DTCM user must move something else out first.
- Tests: `tools/tests/test_spectrum.py` (silence, sine level and placement, taps apart, EQ shape,
  ring wrap, DC), `test_qemu_fx.py` (bit-identical on the M7). **Pedal:** RAM test, then a 25 min soak
  with the analyzer streaming passed (90 % level, worst real block 85.85 %, every frame answered);
  installed in slot A 2026-12-03 (`b4753daf…`), analyzer answers from flash.

## EQ module (2026-12-02)

`fw/dsp/geq.h`, one module: **low cut** (high-pass, 20-300 Hz), **10 bands** (ISO octaves 31 Hz to
16 kHz, ±12 dB in 0.1 dB) and **high cut** (low-pass, 2-20 kHz), each cut 12 dB/oct with its own
on/off. RBJ biquads in transposed direct form II: Butterworth cuts (Q 0.7071), peaking bands with
Q 1.414 (about one octave). The 16 kHz band is a high shelf with its half-gain point at 11.3 kHz,
because a 16 kHz peak at 48 kHz is squeezed against Nyquist by the bilinear transform: +12 dB on
the slider gives +10.9 dB at 16 kHz, +11.9 dB at 20 kHz and +2.0 dB at 8 kHz. Coefficients are
computed in thread mode with plain float math (`fx_sincos` added to `fx_math.h`; no libm) and
double-buffered like the other effects.

- **Position** (0x41): **pre** = mono, on the guitar input after gate/compressor, before both amps;
  **post** (default) = per output channel after the amp(s) and their bass/treble, before the reverb
  (one amp: one channel; the cab IR goes in front of it). Switching position or turning
  the EQ on starts its filters from a clean state.
- **Off = no code**, the block is untouched bit for bit; stages that are off or at 0 dB are skipped.
  A stage switched in mid-stream starts clean.
- Parameters: 0x40 on, 0x41 position, 0x42/0x43 low cut on/Hz, 0x44/0x45 high cut on/x100 Hz,
  0x48-0x51 bands (0.1 dB). Saved with the other settings (settings records v4, EDITOR.md).

| Check | Result |
|---|---|
| Response vs float64 reference (40 random settings + extremes, 20 Hz-20 kHz) | within 0.1 dB (where above -40 dB) |
| Band centres 62 Hz-8 kHz at ±0.1/±6/±12 dB | within 0.05 dB (31 Hz: 0.1 dB) |
| Cut corners at 20/80/300 Hz and 2/8/20 kHz | -3.01 dB ±0.1 |
| Measured sine, 1 kHz band +6 dB | 6.00 ±0.05 dB |
| Stability, all bands ±12 dB + both cuts at the ends | finite, rings down below 1e-6 within 2 s |
| QEMU Cortex-M7, firmware flags -Os / -O3 | bit-identical to x86 |
| Cost on QEMU, every stage on, two channels (post, stereo) | ~10,000 instructions/block (~2.5%) |
| `!sVEQ` diagnostic CRC (host, any -O / FMA) | `c3676c76` (pedal: pending) |

Pedal checks still to run (desk PC offline 2026-12-02): `kernel_lab.py --effects-only` (adds the
`hall_max_eq_post` / `hall_max_eq_pre` cases and requires the EQ CRC) and
`verify_pedal_settings.py` (EQ live edits, pre/post on your amps, save/restore through a v4
record; RAM only).

## Cab IRs (2026-12-02)

`fw/dsp/ir_conv.h`: uniformly partitioned FFT convolution, **no added latency**. Up to **1024 taps**
(21.3 ms at 48 kHz) = 32 partitions of 32 samples; each block does one 64-point real FFT (our own
radix-2 code, interleaved twiddles, symmetric split; no CMSIS-DSP, no GPL), the spectral
multiply-accumulate over the partitions, one inverse FFT and an overlap-add. Output =
`dry × in + wet × IR(in)`. The IR spectra are built in thread mode (`irc_set`, scaled by 1/32 so the
inverse FFT needs no extra pass).

- **Routing** (`fw/passthrough/pedal_fx.h`): after the amp(s) and their bass/treble, before the
  post EQ and the reverb. Two amps: IR A on the left (amp A), IR B on the right (amp B; the right
  channel of a stereo IR). One amp: that amp's IR; a **stereo IR** makes the output stereo (the
  same `g_fx_wide` switch-over as the reverb). An amp without an IR passes through unchanged.
- **Changes are glitch-free in the safe direction:** when the amps, the mode or an IR change,
  `dsp_ir_tick` (main loop) rebuilds the spectra while PendSV plays only the dry share (silence
  at 100% wet) for those few blocks, then starts the convolution from a clean state.
- **Parameters:** 0x58 on, 0x59 mix (% wet, default 100), 0x5A / 0x5B IR A / B level (0.1 dB,
  -24..+12 dB). Saved with the other settings. Off = no code.
- **Memory:** filters + states for two channels in ITCM, 34,064 bytes (`.itcm_bss` now 251,452 of 261,888
  bytes, ~10 KB free). Time-domain IRs and the upload staging in OCRAM (thread mode only).
- **Files** (`deskkit/ir_files.py`): WAV PCM 16/24/32-bit, float32, extensible; mono or stereo; 44.1,
  48, 88.2 or 96 kHz (Kaiser-windowed resampler to 48 kHz). Leading silence trimmed (2 samples before the first
  sample above -60 dB of the peak), cut to 1024 taps with a 64-sample fade-out, normalised to unit
  energy (stereo: by the mean of both): one fixed level for every IR, no loudness matching beyond
  that (the NAM native-level rule). Payload `NIR1`: 40-byte header (channels, taps, name) +
  float32 taps (finite, |x| ≤ 8).
- **Upload** (`fw/dsp/ir_store.h`): `!Ua` / `!Ub` + length + CRC-32 + payload (the byte after `U`
  is a letter, so amp uploads with their digit are unaffected); reply `IRUPLOAD slot=a ready|ok|…`.
  `!sUaA` / `!sUbA` commit, `!sUaX` / `!sUbX` clear; `!sULS` adds `IRSLOT {json}` lines. Every
  refusal path tested, plus an ASan/UBSan fuzz run of the byte parser.
- **Flash:** an IR block at bank offset +0x8000 (CAPTURE_BANK.md); the bank format itself is
  unchanged, so v1 banks and older firmware keep working.

| Check | Result |
|---|---|
| Partitioned vs direct FIR, float64 reference, 1024 taps | -133 dB error |
| Impulse in | the IR out, from the first sample (no latency) |
| QEMU Cortex-M7 vs x86 | bit-identical (`test_qemu_fx.py`, effect `ir`) |
| Cost on QEMU, two channels at 1024 taps | **36,363 instructions/block (~9.1%)**; one partition ~16.2k |
| `!sVIR` diagnostic CRC (host) | `e70fa0fc` (pedal: pending) |

**CPU, the open question.** The plan estimated ~1.5% per channel; the real engine costs about
4.5% per channel at 1024 taps (the per-block FFT pair and the 32-partition multiply-accumulate
dominate; it went from 53k to 36.4k instructions while optimising). Two amps + every effect at its
worst + both IRs is therefore about **69% + 2.5% (EQ) + 9% (IRs) ≈ 80%** on instruction counts, so
the soak decides: a cap of 80% (85% passing) covers it. **Owner's decision (2026-12-02): keep the
cost as it is and keep the full 1024 taps; no shorter IRs** (this replaces the plan's 512-tap
fallback). One amp has lots of room.

Pedal checks still to run (desk PC offline): `kernel_lab.py --effects-only` (adds
`hall_max_eq_post_ir_stereo` and `hall_max_eq_post_ir_mono_amp_stereo_ir` with two 1024-tap IRs at
80% wet, and requires the IR CRC), the CPU soak (now with both IRs), listening, and a bank with IRs
loaded from RAM (`!sCBR`) before any flash write.

## RAM trial: stronger hall and less metallic spring (2026-12-01)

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
