# Plan: EQ (with high/low cut), cab IRs, spring removal (2026-12-02)

Handoff for a fresh session. Read this, then [CONTRIBUTING.md](../CONTRIBUTING.md) (the rules
are binding), [docs/EFFECTS.md](EFFECTS.md) (how the current effects were built and verified)
and [docs/EDITOR.md](EDITOR.md) (the desktop app).

## What users asked for, and what we build
| Request | Decision |
|---|---|
| 10-band EQ, pre or post amp | **Build** (phase 2). One EQ module: high-cut + low-cut + 10 bands, on/off, position pre/post. |
| High-pass / low-pass | **Build**, as part of that EQ module (same biquad engine, one UI section). |
| Cab IRs / stereo IRs | **Build** (phase 3): short cab IRs (up to ~21 ms = 1024 taps). The biggest gap: many Tone3000 captures are amp-only. |
| Convolution reverb (long IRs) | **Not now.** Seconds-long IRs need hundreds of KB of fast RAM per channel; the hall covers reverb. |
| Spring reverb | **Remove** (owner's call). Frees ~16 KB ITCM for the IR. |

## Facts the plan rests on (measured 2026-12-01/02)
- **CPU.** 400,000 cycles per 32-frame block. Worst case today, two amps stereo + gate + comp +
  hall at extreme settings: **68.8–69.1% max** (`deskkit/kernel_lab.py`, EFFECTS.md tables).
  CONTRIBUTING.md caps stereo amps + all effects at **70% max**. So there is ~1% headroom in
  the two-amp worst case. One amp (mono) runs at ~36%, so it has lots of room.
  Hall itself ~2–3%; hall modulation adds ~1–1.5% at its most expensive and costs nothing at Mod 0.
- **Memory** (latest `--dsp-a2` build, `arm-none-eabi-size -A`):
  | Region | Size | Used | Free |
  |---|---:|---:|---:|
  | ITCM (`.itcm_bss`, reverb state, A2 weights) | 255.75 KB | 227.5 KB | **~28.9 KB** (+~16 KB after spring removal) |
  | DTCM low (code, data, bss, heap, stack) | 128 KB | ~113 KB | ~14.9 KB |
  | DTCM high (`.dtcm_hi`) | 128 KB | 125.5 KB | ~2.5 KB |
  | OCRAM (`.ncache`, non-cached, USB DMA) | 256 KB | 3 KB | ~253 KB, **too slow for the audio inner loop** |
  ITCM/DTCM-high exist only with IK's FlexRAM map: code must keep the existing runtime check
  (`g_a2_ok`, as the reverb does) and refuse to enable if it is not there.
- **Signal chain today** (`fw/passthrough/pedal_fx.h`, `dsp_transport.h`):
  guitar in → gate → compressor (`dsp_fx_input`) → amp(s) → DC blocker + per-amp bass/treble
  (`dsp_post_amp`, `pc_eq_block` in `fw/dsp/pedal_controls.h`) → reverb (`dsp_fx_output`) → out.
  One amp: the reverb makes the output stereo (`g_fx_wide` switch-over).
- **Existing building blocks:** biquads `pc_bq_state` / `pc_eq_block` in `fw/dsp/pedal_controls.h`;
  deterministic math `fw/dsp/fx_math.h`; double-buffered parameters flipped with one index
  (`dsp_fx_update`); host tests `tools/tests/*_host.c` + Python reference + QEMU M7 bit-exact
  check (copy the reverb's: `reverb_host.c`, `reverb_ref.py`, `test_*`).
- **Parameter registry** `fw/dsp/pedal_params.h` (Python twin `deskkit/pedal_settings.py`).
  Used IDs: 0x01–0x02, 0x10–0x13, 0x18–0x1B, 0x20–0x22, 0x28–0x2B, 0x30–0x38. IDs are forever.
- **Capture bank** (`fw/dsp/a2_bank.h`, `deskkit/capture_bank.py`, docs/CAPTURE_BANK.md):
  64 KB flash region 0x180000–0x18FFFF; v1 holds two 7,568-byte capture entries (~15 KB used).

## Decided (owner, 2026-12-02): raise the 70% limit if the pedal proves it
Two-amp stereo + IRs + EQ will land around 73–76% in the worst case. The owner agreed to raise
the CPU cap **as long as the soak test passes**. How phase 1 sets the new cap:
- Soak at 75, 80 and 85% synthetic load (worst real settings plus padding), **30 minutes each**,
  with the desktop app open and polling, plus a run with edits and saves during the soak.
- Pass = **zero** late blocks, DSP guard trips, SAI RX/TX errors and watchdog resets, and a
  clean power-up afterwards.
- New cap = the highest passing level **minus 5%** of margin (e.g. 85% passes → cap 80%).
  If only 75% passes, the cap stays 70% and the fallbacks apply: shorter IRs (512 taps) in
  two-amp mode first, then IRs in one-amp mode only.
- Update CONTRIBUTING.md (the cap and a link to the evidence) in the same PR, and tell the
  owner the numbers before phase 3 starts.

## Phases (one PR each; RAM test on the pedal before any install)

### Phase 1: remove spring, measure the real CPU ceiling
- Remove `fw/dsp/spring.h`, `spring_check.h`, `tools/tests/spring_*`, the spring path in
  `pedal_fx.h`, the app's reverb-type control, EFFECTS.md spring rows.
- **Keep ID 0x35 `rev_type` reserved.** Saved settings with `rev_type = 1` must still load and
  play the hall (clamp, don't reject the whole settings record). Add a test for that.
- Ceiling test (criteria in "Decided" above): add a synthetic load to `kernel_lab` (or reuse the overload injector) to run at
  75 / 80 / 85% for 30 minutes each with the app open and polling. Record late blocks, guard
  trips, RX/TX errors. Set the new cap, update CONTRIBUTING.md, report the numbers.

### Phase 2: EQ module (high-cut, low-cut, 10 bands, pre/post)
- New `fw/dsp/geq.h`, deterministic, `fp-contract=off`, no libm; coefficients in thread mode.
- Bands: ISO octaves 31, 62, 125, 250, 500, 1k, 2k, 4k, 8k, 16k Hz; peaking biquads, Q ≈ 1.4;
  gain ±12 dB in 0.1 dB. **Bands at 0 dB are skipped** (no CPU). 16 kHz band is near Nyquist
  at 48 kHz: use a high-shelf for it, or check the bilinear warp.
- Low cut (high-pass) 20–300 Hz, high cut (low-pass) 2–20 kHz, 12 dB/oct, each with its own on/off.
- Position: **pre** = mono, on the guitar input after gate/comp (`dsp_fx_input`), feeding both
  amps; **post** = per output channel, after the cab IR, before the reverb.
- Parameters (proposed): 0x40 eq_on, 0x41 eq_position (0 pre, 1 post), 0x42 lowcut_on,
  0x43 lowcut_hz, 0x44 highcut_on, 0x45 highcut_hz (×100 Hz), 0x48–0x51 band gains (0.1 dB).
- Off → no code runs and output stays bit-identical (NAM conformance must still pass).
- Tests: host vs float64 reference (frequency response at band centres within 0.1 dB),
  x86 vs QEMU bit-exact, stability at ±12 dB on all bands. CPU with all bands ≠ 0, post, stereo.
- App: an "EQ" section (on, pre/post, two cut filters, 10 vertical sliders); live like the
  other effects; read back through `!sPRM`.
- Estimate: ~1% pre (mono), ~2% post (stereo), all bands active.

### Phase 3: cab IRs
- **Engine:** uniformly partitioned FFT convolution with partition = block = 32 frames
  (FFT size 64, real), so **no added latency**. For 1024 taps: 32 partitions, ~5–6k cycles per
  channel per block (~1.5%) versus ~33k for a direct FIR. Write our own deterministic radix-2
  real FFT in `fw/dsp/` (no CMSIS-DSP, no GPL). Start with a direct FIR as the bit-exact
  reference in host tests.
- **Length:** up to 1024 taps (21.3 ms) at 48 kHz. Memory per channel ≈ IR spectra
  32 × 33 complex + input history 32 × 33 complex ≈ 17 KB → **~34 KB for two channels in ITCM**
  (fits after spring removal; re-measure, and fall back to 512 taps if it does not).
- **Routing:**
  - two amps stereo: IR A on the left (amp A), IR B on the right (amp B);
  - one amp: a mono IR on both sides, or a **stereo IR file** (L/R) which makes the output stereo
    (reuse the `g_fx_wide` switch-over);
  - placement: after the per-amp tone, before the post EQ and the reverb.
- **Parameters:** 0x58 ir_on, 0x59 ir_mix (dry/wet, for blending with amp-only), 0x5A ir_a_level,
  0x5B ir_b_level (0.1 dB). The IR data itself is not a parameter.
- **Upload (RAM):** a new USB upload path like `a2_upload.h` (staging, CRC, commit), IR data as
  float32 taps at 48 kHz. Fuzz test it like `a2_upload_fuzz.c`.
- **App:** load a WAV (16/24/32-bit, mono or stereo, 44.1/48/88.2/96 kHz); resample to 48 kHz,
  trim leading silence, truncate to 1024 taps with a short fade-out, normalise to a fixed
  energy (no loudness compensation per IR beyond that; see the NAM native-level rule:
  one fixed output level). Show the name and length. Assign to A / B.
- **Flash (pedal powers up with its IRs):** capture bank **v2** in the same 64 KB region:
  v1 entries unchanged plus optional IR entries (2 × 4 KB + CRC). Same installer, same
  whitelisted range, so `flash_install.py`'s whitelist does not change. **v1 banks must keep
  loading.** This touches the bank format, so it needs the "extra care" items in
  CONTRIBUTING.md (refusal-path tests, dry run, read-back and before/after flash report).
- Tests: partitioned vs direct FIR (float64 reference) < −100 dB error; x86 vs QEMU bit-exact;
  impulse in → IR out; upload refusal paths; bank v1/v2 parse tests in C and Python.

### Phase 4 (optional, later)
Longer IRs in one-amp mode (2048–4096 taps, more partitions; check ITCM). Convolution reverb
stays out unless a cheap non-uniform partitioning fits the memory.

## Setup for the session
- Work in a checkout of the public repo, branch from `main`.
- TinyUSB is not fetched there yet: follow the `firmware` job in `.github/workflows/ci.yml`
  (TinyUSB rev `40b179720fc349e534452040b242c9c575a9a038`, apply `fw/patches/tinyusb-local.patch`,
  `get_deps imxrt`), then `python3 tools/build_audio.py --dsp-a2 --output X.elf`.
- `tools/pc.env` (desk bridge config) is already in place there, git-ignored.

## Working rules (from the project, keep them)
- Public repo `johnborillo/tonex-one-cfw` (`main`, protected: PR + `host-tests` + `firmware`
  checks). Branch, PR, owner merges. Commit only when the owner asks.
- Hardware is reached through the desk PC bridge `tools/pc.sh` (`put`, `load`, `con`, `sh`),
  configured from `tools/pc.env` (local only, never commit it). RAM loads are safe: unplugging
  returns to the installed firmware.
- **Any flash write needs the owner's explicit go-ahead**, each time. Installs go through
  `deskkit/flash_install.py` only; close the desktop app first (it holds the COM port) and use
  a fresh `--out-dir` per run. Recovery: hold the footswitch while plugging in.
- Never program fuses, never peek OCOTP, never write IK's areas.
- Nothing per-unit (EEPROM bytes, chip ID, serials) and no personal paths/addresses in commits.
- Report CPU with `deskkit/kernel_lab.py` numbers in each PR; run the NAM conformance check
  with every effect off.
- Usage is limited: one phase per session is fine. End each phase with the docs updated
  (EFFECTS.md, EDITOR.md, NEXT_STEPS.md) and the numbers.
