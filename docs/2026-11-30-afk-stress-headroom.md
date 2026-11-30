# AFK runtime-slot stress and stereo headroom — 2026-11-30

Follow-up to [runtime capture loading](A2_RUNTIME_UPLOAD.md), authorized while the
user is AFK. All device work is RAM-only and muted. No input codec gain, physical
controls, flash or EEPROM changes are part of this work. Listening remains an
attended follow-up.

## Extended upload test

`deskkit/stress_capture_upload.py` loads the saved runtime image muted, then runs
600 seconds of model processing: 420 seconds of repeated transactions followed
by 180 seconds without upload operations. It checks audio frames/firmware uptime,
I2C/FIFO errors, late/skipped/unpublished blocks, guard, clips/nonfinite, DAC mute
and observed stack margin throughout. Transaction cases include replacement,
optional metadata edits, active removal/re-addition, bad CRC, NaN weights,
partial-frame timeout and invalid metadata. It preserves pre-reset stress
counters before preparing fresh deterministic replay captures. Normal recovery
firmware is restored muted even on failure.

Baseline ELF: `1d8493c594499c80f8b2d7b3dec1889d18940244403ec3ca04562fe0ddc8b152`.
**Passed:** 600.406 seconds, 53 replacements (including setup/final replay),
42 optional metadata edits, seven active removals/re-additions, and 42 rejected
transactions (11 bad CRC, 11 NaN, 10 short, 10 invalid metadata). At the stress
endpoint 903,025/903,025 blocks had processed, with zero late/skipped/unpublished,
guard, clip/nonfinite and I2C/FIFO errors. 1,206 DSP records and 1,208 audio records
were audited; frames/uptime advanced and output remained muted. Maximum observed
block cost 312,473/400,000 cycles (78.118%); stack high-water 3,024/4,096 bytes.
Four before/after replay captures pass, maximum absolute error 1.53e-7.
Raw logs are on both machines under ignored
`backups/runtime-stress-1-20261130/`.

## Kernel candidates

Both changes are limited to the 3-channel M7 assembly branch. Preprocessed host
C is unchanged (whitespace-normalized SHA256
`d6f4c9edfa0224c494f3c6ba9eb4be67cc686e83676712a1dae804b1bb87d0b4`).
The host kernel remains the independent numerical comparison for these device
changes. Each candidate passes the relocatable hot-code build check before use.

1. `seed`: group loads/stores in the first two convolution taps and remaining
   odd K=15 tap. Bias/mixin and per-channel FMA order are retained. Reuse the
   first tap's input registers for the second tap instead of issuing scalar
   loads and manually updating each pointer. Disassembly of the old seed loop
   showed compiler register reuse rather than the initially suspected spilling;
   grouped loads/stores and pointer updates are the actual proposed savings.
2. `copy`: the seed changes plus removal of the 13-float per-layer coefficient
   copy used by activation/residual processing. The validated weight stream
   already holds the nine matrix and three bias values contiguously; load those
   12 directly and supply the slope as a separate float register operand.

Candidate SHA256s and complete source/header/build archives:

- seed `38cb200de2b15c2d8a5ba1fb84b95a459ce43d4f50d3c9c31abeed70902b715b`,
  `backups/a2-seed-candidate-2026-11-30/`.
- copy `46f78a6ff586300d52985df3e9d7492fbfb8f40b6324a115eeadab0c7cd30c35`,
  `backups/a2-copy-candidate-2026-11-30/`.

3. `post`: coefficient-copy removal alone, preserving the original convolution
   loops. SHA256 `1b85b8e019702864037b7f2e29521af6724f4bfbe71d38bb96f5fa18ca9ab8a2`,
   archive `backups/a2-post-candidate-2026-11-30/`.

All three passed the full muted runtime suite and seven numerical captures each
(max absolute error 3.39e-7, including optional balance), but their performance
results differ. Initial observed stereo maxima with 20-second dwell:

| Image | Maximum block cycles | Fraction of 400,000-cycle deadline |
|---|---:|---:|
| Baseline, ten-minute stress | 312,473 | 78.118% |
| Seed/odd-tap assembly | 315,673 | 78.918% |
| Seed plus coefficient-copy removal | 311,724 | 77.931% |
| Coefficient-copy removal only | 307,050 | 76.763% |

Windows/workloads differ, so this table is not a controlled speedup measurement.
The seed change is not retained. A controlled baseline/candidate/baseline comparison with equal 30-second phases
also passed, including the listening DC blockers while test-source/DAC-mute
rules kept the headphones silent. Each image was checked with ITCM and DTCM code:

| Image / code | Sampled median cycles | Maximum cycles | Maximum deadline fraction |
|---|---:|---:|---:|
| Baseline A1, ITCM | 304,512 | 312,456 | 78.114% |
| Baseline A1, DTCM | 297,546 | 307,079 | 76.770% |
| Coefficient copy removed, ITCM | 301,176 | 309,432 | 77.358% |
| Coefficient copy removed, DTCM | 295,695.5 | 305,302 | 76.326% |
| Baseline A2, ITCM | 304,520 | 312,456 | 78.114% |
| Baseline A2, DTCM | 297,818.5 | 307,079 | 76.770% |

`sampled median` uses the latest-block values in 59–60 periodic reports per
phase, not every block; `maximum` is the firmware maximum covering all blocks,
including subsequent capture I/O. These are observations, not worst-case proofs.
All 12 listening-processor captures pass host replay with prewarm/DC blockers.
There were no late blocks, guards or audible DAC output in the comparison.

The smaller coefficient-copy change is retained; the seed/odd-tap assembly
experiment is removed from the working source. Code placement is selected per
mode for runtime weights: ITCM for mono (the device suites measured ~144k mono
cycles there versus ~150k for fixed DTCM), DTCM for stereo. Compiled-in models
retain their previous ITCM default. Diagnostic `!sXIT` / `!sXDT` can override the
choice until the next model selection; `!m`/`!r` preserve that override.

The observed maximum improves by about 1.79 percentage points of the deadline
(2.29% fewer cycles) versus the baseline ITCM comparison. Stereo remains above
the 70% design target. Slot weights and model states were not relocated, so the
cause of the placement difference is not established by these measurements.
The automatic-placement image passed its own runtime suite, explicit mono/
stereo code-location readback, seven replay captures and a 60-second stereo dwell.
Maximum observed stereo block was 305,196/400,000 cycles (76.299%); no late,
skipped, unpublished, guard, clip/nonfinite or FIFO errors were reported. Stack
high-water in that suite was 2,728/4,096 bytes. That 60-second run is separate
from the earlier image's ten-minute stress test.

## Current runtime build and desktop tools

Promoted named runtime ELF:
`f24b4cf46fa779b9957ece0cac36336dad114216e8d14df25877edeb66531d69`.
Loaded DTCM SHA256:
`32c7196d393c213e255786fdd50df1c595e2e890672a86f2774fd3c4d24a5b14`.
Loaded bytes 60,620; loaded memory 74,064. NOLOAD region sizes are unchanged.
A repeat build reproduced the entire ELF byte-for-byte. The default non-DSP
image's loaded bytes remain identical to the user-verified recovery image.
A2-Full synthetic still compiles (not loaded; still infeasible in real time).

The new image is `passthrough-a2runtime.elf` in the server desk kit and on home-pc;
load it with the existing documented command. The previous named desktop runtime
image/manifest were retained as `passthrough-a2runtime.before-headroom-20261130.*`.
Full source/image/manifest archive: `backups/a2-runtime-headroom-2026-11-30/`.
Normal `passthrough.elf` remains the dry recovery image, restored muted after
checks. Stock flash/EEPROM and the codec input gain are unchanged.

The uploader now requires valid `A2SLOT` reports before sending any binary
header. This closes a compatibility gap: the older diagnostic image assigns
`U/u` to obsolete rail experiments. A unit test proves that only the harmless
slot-list query is sent to an unsupported image; a desktop check against the
actual recovery firmware rejected upload with its USB port unchanged.
56 host unit tests pass, plus the separate native sanitizer run below. Final
CLI add/edit/pair/switch/remove/list checks passed on the installed image with
the capability check enabled; recovery was restored muted afterward.

The attended runtime add/switch/remove check (including clicks/gaps), extended
playing/noise/latency checks and input calibration still need the user's return.
No new probing is required by this software work. Further stereo headroom work
could target the FIFO ISR/transport, but no DMA/ISR replacement was made here.

Public machine reports: `captures/dsp/2026-11-30/afk-stress-headroom/`.
Numerical reports: `analysis/nam/2026-11-30-afk-headroom/`. Raw logs/captures remain under ignored `backups/` on both machines. Intermediate
source/image archives are on the server, with candidate RAM images also in the
desktop kit. Failed performance experiments are not selected in the working code.

## Native receiver stress

`tools/tests/a2_upload_fuzz.c` runs 5,000 deterministic randomized transactions
against the actual store/receiver. It asserts that rejected/partial uploads
leave both live slots' bytes and metadata unchanged, wrong-slot commits cannot
consume staging, and live/staging buffers remain distinct over repeated swaps.
Run under AddressSanitizer and UndefinedBehaviorSanitizer:

```sh
cc -std=c11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined \
  -fno-omit-frame-pointer -I fw/dsp tools/tests/a2_upload_fuzz.c -o /tmp/a2-upload-fuzz
ASAN_OPTIONS=detect_leaks=0 /tmp/a2-upload-fuzz
```

LeakSanitizer cannot operate under this container's ptrace environment; leak
checking is disabled. The harness uses fixed buffers and no heap allocation.
Address/undefined-behavior checking remains enabled. All 5,000 transactions
passed: 1,389 committed and 3,611 rejected, with live data unchanged after each
rejection and no reported address/undefined-behavior violation.
