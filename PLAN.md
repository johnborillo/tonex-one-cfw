# ToneX One CFW implementation plan

> **Current entry point (2026-11-30): [Codex handoff and next-steps spec](docs/2026-11-30-codex-handoff.md).**

Created 2026-11-30, after the user closed the case and confirmed clean stereo
passthrough. Shared plan for Codex and Claude. This file defines upcoming work;
unchecked tasks are not claims of completed implementation.

**Objective:** repeatable, usable custom audio firmware, followed by one verified
NAM model running in real time. Keep stock firmware recoverable throughout.

## Starting point

- [x] Unsigned custom code boots from RAM; stock flash remains intact.
- [x] Analog rail enable identified and measured: GPIO_AD_B0_00 HIGH.
- [x] Clean guitar confirmed in both Sony XM4 headphone channels.
- [x] Correct runtime combination identified: TXFSE=0, input slot 1, DAC 0F/11 muted.
- [x] EEPROM address window backed up twice, validated, copied to server/home-pc.
- [x] [Detailed handoff](docs/2026-11-30-rail-audio-handoff.md) records evidence,
  commands, checksums, old conclusions that were disproved, and open questions.

At plan creation the working settings required manual console commands.
Implementation has since started: see the [AFK progress log](docs/2026-11-30-afk-progress.md).
Five automatic stock-to-RAM loads and bounded-control/digital-capture checks
passed. Two subsequent physical power cycles/fresh loads also passed, and the
user confirmed "clean in both ears" after each; detailed playing/level checks
remain open. See the [Claude handoff](docs/2026-11-30-claude-handoff.md).
Subsequent work delivered live 48 kHz A2-Lite mono and stereo models, heard by
the user; runtime USB slots now add/edit/select/remove captures without rebuilding.
AFK upload stress and numerical replay pass. Stereo processing was reduced from
about 78.1% to 76.3% of its deadline, still above the 70% target. Runtime workflow
listening and broader playing/latency checks remain open. See the
[latest handoff](docs/2026-11-30-codex-handoff.md) and
[stress/headroom report](docs/2026-11-30-afk-stress-headroom.md).
Development uses USB and normal audio connections; no new internal probing is
required by these software stages.

## 1. Make the working audio configuration repeatable

Deliver one RAM image and one load command that reproduce the clean configuration
without a sequence of manual GPIO, codec, or timing commands.

- [x] Archive the user-confirmed diagnostic ELF and its hash before changing the
  audio initialization. Preserve the pre-existing working-tree changes.
- [x] Centralize board-specific audio settings: rail GPIO, codec PDN, output mute,
  TDM format, input selection, and DAC volume/mutes. Use the values in the handoff.
- [x] Initialize the rail and codec deliberately, configure TXFSE=0, and write the
  complete known codec state including 0F/11=FF. Do not rely on stock firmware
  having left the codec configured after a warm transition.
- [x] Start with muted/zero output; establish clocks and allow the codec to settle
  before releasing audio at a conservative level. Keep a deliberate mute command.
- [x] Ensure codec rewrite and SAI reinitialization preserve/reapply the clean
  configuration rather than silently restoring the old all-four-DAC setup.
- [x] Make the desk loader apply an explicit desired state. Avoid blind toggle
  sequences for X/o/t and the unreliable Windows CON-named helper.
- [x] Keep reset-to-stock available and retain the diagnostic timeout during
  initial startup tests. Do not program flash or EEPROM.

**Completion check:** at least five stock → RAM loads, including at least two
complete power cycles back through stock, yield clean guitar in both ears using
the documented load command alone. No manual rail/timing/routing corrections,
unexpected loud startup, or unexplained FIFO errors. Record image hash, state
readbacks, and the user's listening result. Return to stock still works.

**Current evidence:** implementation, five software-reset loads and two user
physical power cycles/fresh loads passed. The user confirmed "clean in both ears"
after each physical round, with no manual rail/timing/routing corrections.
Startup-pop, quiet/strong playing and volume-comfort observations were not
separately reported; retain those checks rather than assuming them from stereo
acceptance.

## 2. Make passthrough comfortable and establish an audio baseline

- [x] Add explicit mute/unmute, bounded gain/volume controls, and clear status.
  Fix the uppercase-G console collision if retaining that console interface.
- [x] Keep ADC/input gain, processing gain, and headphone output level separate.
  The current −12 dB bypass setting is not a NAM input-calibration specification.
- [x] Continue using input slot 1; do not switch to slots 3/4 for more volume.
  Those higher-level inputs clipped on strong strums during diagnosis.
- [ ] Check quiet notes, normal playing, strong chords, guitar volume zero, both
  ears, mute/unmute, and recovery after USB reconnection/power cycling.
- [x] Save a baseline digital capture and error/status log with the firmware hash.
  Add an external audio recording/latency measurement if an appropriate normal
  audio connection is available; no internal probing is required to do so.
- [x] Make the 20-minute diagnostic timeout configurable for an extended run;
  keep reset-to-stock and a defined failure/mute behavior. Record the test build's
  timeout rather than mistaking its scheduled reset for an audio failure.

**Completion check:** a comfortable, repeatable level with clear headroom and no
new clipping, persistent fuzz, channel loss, or unexplained dropouts during a
30–60 minute playing/idle test. Log audio quality checks actually performed;
subjective listening and zero FIFO errors do not establish measured THD/noise.

## 3. Add a measured DSP processing path while preserving clean bypass

- [x] Keep the working passthrough as the comparison/recovery path.
- [x] Introduce a fixed-size block interface: input slot 1 → mono float samples
  → processor → output gain → the two established headphone outputs. First
  processors are bypass and a known simple gain, not a neural network.
- [x] Keep interrupts short. Avoid allocation, model parsing, filesystem work,
  or serial printing inside audio processing. Buffer host commands/status.
- [x] Start by measuring a small block size (for example 32 frames), then compare
  64 if needed. Add DMA only where the measured processing schedule requires it;
  do not replace the working transport and neural processing simultaneously.
- [x] Add cycle/deadline, FIFO, clipping/non-finite-sample, and memory-usage
  instrumentation (stack high-water 2,472/4,096 bytes with NAM deferred). Check the actual CPU clock before translating cycles to time.
- [ ] If introducing DMA/caches, keep DMA buffers in suitable OCRAM and explicitly
  handle cache coherency. The existing working build uses D-cache off and skips
  the EVK MPU configuration; do not enable it blindly for performance.

**Completion check:** deterministic test vectors reproduce bypass/gain within a
declared rounding tolerance, live guitar stays clean, and maximum observed block
processing time is below its deadline with useful spare time. Record worst-case
observations and memory usage, not just an average CPU percentage.

Design/preparation is documented in [DSP_DESIGN.md](docs/DSP_DESIGN.md).
**Implemented and machine-verified (opt-in `--dsp` image):** 32-frame mono block
ring, 64-frame added latency, deferred (PendSV) and inline scheduling. Test-vector
and idle-ADC captures are bit-exact at the 64-frame lag; a 120 s ADC run had zero
late/skipped/FIFO errors; deferred processing absorbed a synthetic load of 98.8% of
the block deadline, inline only ~65k cycles (~15%). DMA is not needed for the
measured budget. Still open for the completion check: **live guitar listening through
the DSP path** (user) and stack high-water in DSP mode. See the
[progress log](docs/2026-11-30-afk-progress.md#measured-mono-dsp-block-transport-claude-2026-11-30).

At 44.1 kHz, 32 frames give about 0.726 ms per block, 64 about 1.451 ms. These
are processing intervals, not total input-to-headphone latency. A design target
is to keep the entire audio workload below about 70% of its deadline, leaving
room for USB/control work; this is a target, not a current benchmark result.

## 4. Prove one NAM model's correctness and cost

This is the feasibility decision. Do not promise support for all .nam files or
pick a model based only on an architecture label such as “Lite.”

- [ ] Select one small, licensed/user-owned mono model and record its exact file
  hash, architecture/configuration, required sample rate, and metadata. Choose
  an amp-plus-cab capture initially if suitable so headphones do not also require
  a separate cabinet convolution stage for the first useful demo.
- [ ] Pin an upstream NAM reference revision. Run the chosen model on the host
  with deterministic silence, impulse, and recorded guitar inputs; save expected
  outputs and reset/prewarm behavior for comparison with the embedded version.
- [~] *Capacity measured (2026-11-30): with the current kernel at 48 kHz a
  single-layer LSTM fits up to hidden 8 at ≤70% (69.6%) and hidden 10 at 89.8%;
  hidden ≥12 misses deadlines. Cost is dominated by expf/tanhf, the first
  optimization target. WaveNet/A2 not measured.*
- [x] *NAM A2 (2026-11-30): A2-Lite kernel implemented, matches upstream (≤7.8e-6
  of peak), runs at ~55% of the 48 kHz block with prewarm; **first user listening:
  "an actual amp sound on the edge of breakup"**, ~3 min with zero late blocks or
  errors. A2-Full measured 348% (infeasible).*
- [ ] Choose the device implementation based on that one architecture, memory,
  dependencies and measured cost. Export fixed weights/configuration on the host
  initially; a general-purpose on-device JSON/file loader is unnecessary here.
- [~] Resolve sample rate explicitly. *(48 kHz profile implemented and verified
  digitally — measured 48,000.0 Hz, codec map unchanged per datasheet, bit-exact
  bypass, fixture agrees at 1.19e-7 — analog/listening check at 48 kHz still open.)* Keep the proven 44.1 kHz baseline. If the
  chosen model expects 48 kHz, first validate either a separate clean 48 kHz audio
  configuration or budget/test a proper resampling path. Do not silently run a
  fixed-rate model at 44.1 kHz or call conversion a negligible cost.
- [x] Benchmark inference on the pedal with fixed inputs before connecting it to
  live output. *(Fixture: also inside the live deferred transport, 21.7% of the
  48 kHz block, exact replay agreement; a selected guitar model still needs this.)* Include state/history buffers, stack use, reset/prewarm, and
  numerical agreement with the host reference. Never allocate in the callback.
- [ ] Start with available internal memory; validate external SDRAM only if the
  selected model requires it. Use measured code/data placement and CPU features
  for optimization, and recheck correctness after every optimization.

**Completion check:** the embedded output agrees with the host reference within
a recorded tolerance, fits available memory, and meets the chosen block deadline
with spare capacity for the audio transport, gain and any resampling. Report
actual model/block/rate/build results. If too slow, reduce the model/optimize and
measure again before committing to a live NAM signal path.

**AFK preparation completed:** the upstream mono LSTM hidden-size-3/70-weight
fixture has pinned revision/hash, an allocation-free exported C kernel, host
reference agreement and a numerical/performance benchmark on the pedal. Maximum
observed inference cost was 22.306% of its 48 kHz block deadline. This is a small
compatibility fixture, not a selected guitar amp/cab model or a live audio path.
The combined tasks above remain open where model selection, recorded-guitar
comparison, live sample rate and full scheduling are still unresolved. See
[measured results](docs/2026-11-30-afk-progress.md).

References checked while creating this plan:

- [Upstream NeuralAmpModelerCore](https://github.com/sdatkinson/NeuralAmpModelerCore/)
  supplies the reference DSP implementation and benchmark tooling; it is not
  assumed to fit the current bare-metal build unchanged.
- [Upstream DSP sample-rate API](https://neuralampmodelercore.readthedocs.io/en/latest/api/dsp.html)
  distinguishes a model's expected sample rate and support for arbitrary rates.
  Read metadata/capabilities for the selected model instead of assuming all
  models have identical requirements.
- [Official plugin sample-rate handling](https://github.com/sdatkinson/NeuralAmpModelerPlugin/blob/main/NeuralAmpModeler/NeuralAmpModeler.h)
  provides context for unknown-rate legacy models and resampling. Pin the
  implementation revision when using it as a reference.

## 5. Connect live NAM and validate the first playable build

- [ ] Add explicit dry/NAM bypass, separate input trim and output volume, and a
  controlled transition/reset when engaging the model.
- [ ] Run **one mono inference stream** and copy it to the established headphone
  outputs. Two ears do not require running the same mono model twice.
- [ ] Use the proven DAC mute/routing configuration in every processing mode.
- [ ] Define fallback behavior for missed deadlines, invalid model output or a
  failed load. Keep audio transport/control responsive and the known dry path
  available; avoid unexpected full-scale samples.
- [ ] Compare a recorded input through the device and host reference. Then check
  playing feel, gain staging, quiet notes/chords, both ears, bypass, reconnects,
  and an extended session while logging peak CPU/memory/error measurements.

**Completion check:** the selected model is playable in real time, sounds
consistent with the host reference, meets the agreed latency/headroom targets,
and survives the same startup/long-session checks as passthrough. Document the
supported model architecture/rate rather than claiming general NAM compatibility.

## 6. Expand usability after the first stable NAM build

- [x] Implement A2-Lite runtime transfer/selection over USB with shape/rate/size,
  CRC and finite-float validation, two RAM slots and staged pointer swaps.
  Add/edit/select/remove machine tests and host replay pass; attended runtime
  workflow listening remains open. Parsing/loading stays outside audio processing.
  See [runtime capture loading](docs/A2_RUNTIME_UPLOAD.md).
  *Design note (user, 2026-11-30): adding/editing/removing captures should be
  user-friendly; per-capture/pair settings such as stereo balance are **optional**
  fields (absent = native capture level). Balance already exists as an optional
  exporter default (`--balance-db`) and a runtime control (`!sB…`).*
- [ ] Integrate physical knobs/buttons from existing board evidence/software
  observation where possible; retain host control until mappings are reliable.
- [ ] Add cabinet IR support if required by amp-only models, accounting for its
  own processing, memory and latency cost. Add further effects/features one at
  a time against the saved baseline.
- [ ] Evaluate additional model architectures/sizes through the same reference
  and performance checks. Maintain a tested compatibility list.
- [ ] Consider persistent boot/model storage only after RAM builds are dependable.
  *Plan written 2026-11-30: [FLASH_INSTALL_PLAN.md](docs/FLASH_INSTALL_PLAN.md) (boot-switch
  sector + tiny selector, ToneX kept intact, gated steps G0–G6; nothing written yet).*
  Flash deployment is a separate task with a reviewed memory layout, verified
  stock backups and recovery procedure. The 0x53 identity/config record is not
  scratch space or a model store.

**Completion check:** each added feature has repeatable loading/control behavior
and preserves the established audio/performance results. Persistent installation
is not required to finish stages 1–5.

## How to keep Codex and Claude coordinated

- Work one milestone at a time. Update its tasks and completion evidence here;
  update the handoff for new board facts or a changed working configuration.
- Before editing, inspect the working tree and preserve the other agent's work.
  Keep a named working ELF/hash so a regression has an immediate comparison.
- Record each test's image hash, configuration, host location, observations,
  failure and recovery. Separate measurement from inference.
- Keep per-device dumps under ignored `backups/`; keep reproducible source,
  scripts and non-private conclusions in the shared repository.
- Stock flash and the EEPROM remain unchanged during the next implementation
  stages. Future bench measurements are driven by a concrete unresolved symptom,
  not by a need to finish mapping every component before software can progress.

**Stereo dual A2-Lite works (2026-11-30):** two models, one per ear, ≈77% of the
48 kHz block, user-confirmed stereo. Single A2-Lite now ≈36%.

**Latest attended result:** user runtime stereo upload/listening passed without
clicks/gaps/crackle/lost audio. Input headroom comparison preferred ADC1-left
+6 dB: strongest tested peak −10.6 dBFS, dry clean both ears, stereo restored.
See [input measurements and desktop gain command](docs/2026-11-30-input-calibration.md).
The default remains 0 dB; switch/pair reinitialization resets the trial gain.
Absolute dBu calibration is not established. Next: physical controls mapping,
extended NAM playing/noise/latency checks, and explicit active-removal/reconnect
listening. Flash deployment remains a separate, explicitly approved task.
