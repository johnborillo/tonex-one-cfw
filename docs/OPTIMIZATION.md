# Optimisation pass (2026-12-01, pedal unplugged)

Goal (user): optimise before adding effects, so new features are planned against the
optimised budget. Nothing here changes the sound: every change is **bit-identical**.

## Where the time goes (before)
One 32-frame block at 48 kHz = **400,000 cycles**. Measured on the pedal 2026-11-30: one A2-Lite
amp ≈ 144k (36%), the stereo pair ≈ 305–309k (77%), both including the audio interrupts.
On QEMU's Cortex-M7 the kernel executed **121,089 instructions per block** (fits ~0.9 IPC):

| Loop | Instructions/block | Share |
|---|---|---|
| Conv tap pairs (assembly) | 40.2k | 33% |
| First conv pass + bias/mixin seeding (compiler C, scalar loads) | 27.8k | 23% |
| Activation + 1×1 (assembly) | 22.1k | 18% |
| Ring-buffer copies (word-by-word loops) | ~13k | ~11% |
| Head (compiler C) | 5.5k | 4.5% |
| Odd tap, setup | ~3k | ~3% |

## What changed: kernel options (`fw/dsp/nam_a2.h`, `nam_a2_opts`)
| Bit | Name | What | Instructions (alone) |
|---|---|---|---|
| 0x01 | SEED | first tap pair + bias/mixin seeding in M7 assembly (31 FP registers) | −6.0% |
| 0x02 | FUSE | activation/1×1 writes the next layer's ring directly; copies only at wrap/mirror edges | −8.1% |
| 0x04 | HEAD | head conv in assembly, 2 frames × 2 taps per iteration | −2.8% |
| 0x08 | ODD | leftover 15th tap in assembly | −0.5% |
| 0x10 | CONV2F | tap pairs over 2 frames per iteration: **6 FMA chains instead of 3** (latency) | −4.1% |
| 0x20 | COPY | remaining copies: VLDM/VSTM of 3 floats instead of word loops | −7.5% |
| 0x40 | POST2F | activation over 2 frames per iteration (6 chains, 31 registers) | −2.2% |
| 0x80 | SEED2F | separate 2-frame seeding, then all pairs 2-frame (with CONV2F) | — |
| **0xFF** | all | | **89,407 = −26%** |

Exactness: each option keeps every accumulator's operations and order; FUSE leaves the ring
contents identical by construction. Verified on QEMU's Cortex-M7 (`mps2-an500`):
- both of your captures (A 3 MV30, J 5 ES412) × 14 masks: identical output hashes;
- block sizes varied 1–32 (tails of the 2-frame loops) give the same output as 32-frame blocks;
- QEMU output = an x86 FMA build of the same kernel, bit for bit (harness sanity);
- unit test `tools/tests/test_qemu_a2.py` (self-contained random weights, 12 masks).
The lab repeats the CRC check on the real chip.

The firmware default is still **0** (the original path) until the pedal timing picks a mask.
CONV2F / POST2F / SEED2F target FMA latency stalls (the 2026-11-30 notes: conv ran at ~2× its
FMA-bound ideal). Only the pedal can say whether they help; a C version of the 2-frame idea was
slower on 2026-11-30, so it is measured, not assumed.

## Expected (to be measured)
If cycles keep tracking instructions: mono ≈ 110k (≈28%), stereo ≈ 235k (≈59%), i.e. about
**70k cycles (~18% of the block) freed in stereo**, before any latency gains. That is the room
the stereo reverb is planned against.

## Kernel lab (`deskkit/kernel_lab.py`, unattended ~4 min, RAM only)
Measures the installed firmware first (true baseline), then loads `passthrough-dev.elf` and per
mask: live stereo and mono block cost with real interrupts (`!sOxx`, `!sVST`), an offline bench
in the three code/state placements with interrupts off and output CRCs (`!sQxx`), and CPU
pipeline probes (`!sVPR`: FMA latency/throughput, VLDM/VSTM cost, load-use, VMAXNM/VADD
latency, SAI register read cost). Then: set `NAM_A2_OPTS_DEFAULT` to the winner, rebuild,
listen once, install.

## Other findings
- **Audio interrupt:** ~2–3k cycles per call, 8 calls per block (≈4–6% of the block). Most likely
  dominated by the 32 SAI register accesses per call over the peripheral bus (the lab measures
  the read cost and the average ISR time). The real fix is **eDMA** (one interrupt per block);
  needs hands-on hardware iteration, so it is a follow-up, not blind work.
- **16-bit fixed-point SIMD** (2 MACs per instruction) could roughly halve the conv cost but
  changes the numerics; only worth it if the float path is not enough. Not started.
- **Code layout:** `dsp_transport.h` split into `pedal_bank.h`, `pedal_controls_io.h`,
  `pedal_settings_fw.h`, `kernel_lab.h`, `pedal_leds.h` (1,401 → 911 lines); the firmware image
  is byte-identical before and after (`242ee056…`).
- DTCM: 101.5 KB of the 116 KB loadable limit (the kernel grew 2.4 → 6.8 KB; the bench buffer
  sits in ITCM).

## Round 2 (same day): items 2-4, measured on QEMU's Cortex-M7
- **64-frame blocks: rejected.** The kernel now supports other block sizes (bit-identical), but
  64 frames saves only 3.2% of kernel instructions (173k per 64 frames vs 2 x 89k), ~1.4% of the
  stereo budget, for +1.33 ms latency (the transport holds two blocks) and a memory reshuffle.
- **Post-amp chain (DC blocker + EQ, both channels): done.** One -O3 function
  (`dsp_post_amp`) with the filter helpers forced inline: 2,784 -> 1,823 instructions per block
  with EQ on in stereo (-35%, ~0.25% of the budget), output bit-identical.
- **Audio interrupt code: no gain, reverted.** A batched loop with registers for the shared
  meters was proven equal to the original (800k random batches, 7 planted bugs all caught) but
  ran 1,115 vs 1,118 instructions per call; caching the peak arrays too was worse (1,400). The
  ~1,300 instructions per call cannot explain the measured 2-3k cycles: the rest is stall time on
  its 32 SAI register accesses, so **eDMA** is the only real fix. The lab measures it
  (`isr_avg`, probe `sai_read32`).
- NAM conformance tests added: [NAM_CONFORMANCE.md](NAM_CONFORMANCE.md).

## Tools
- `tools/qemu_a2/run.py --nam X.nam --opts 0 255 --varied [--plugin icount.so]`: bit-exactness
  and instructions per block on QEMU's Cortex-M7. Plugin: `tools/qemu_a2/icount_plugin/`.
