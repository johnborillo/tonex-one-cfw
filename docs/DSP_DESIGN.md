# Live DSP transport design notes

Prepared 2026-11-30 from the working source and AFK tests. This is a design for
the next implementation, not a claim that DMA/live NAM is working.

## Preserve the verified board configuration

The board profile in `fw/passthrough/board_audio.h` owns the rail GPIO, codec
PDN/output mute, full register map, input slot 1, and the two extra DAC mutes.
DSP transport changes must retain those settings. Keep the present FIFO image
as a named recovery/comparison build, with its source snapshot and ELF hash.

One mono model output feeds both established headphone outputs; do not run an
identical mono model twice. Sample input trim, model processing, and headphone
output volume are separate operations. The current bypass bit shift is an
output level, not a calibrated NAM input level.

## Existing FIFO timing imposes a separate constraint

`SAI1_IRQHandler` reads 16 words at a time. At four 32-bit slots per frame, that
is **four audio frames**, about **90.7 µs at 44.1 kHz**. The TX FIFO is prefilled
with 24 words (six frames, about 136.1 µs); the 32-word FIFO holds at most eight
frames (about 181.4 µs).

A model meeting a 32-frame processing deadline (725.6 µs at 44.1 kHz, 666.7 µs
at 48 kHz) therefore does **not** automatically fit a burst of processing inside
the existing FIFO ISR. Measure actual service/headroom. A tiny per-sample kernel
may fit the current transport; larger block processing needs a matching buffer
schedule. Do not infer transport suitability from average CPU percentage alone.

The isolated NAM benchmark leaves the audio ISR running but sends zeros to the
DAC. It measures inference with interrupt interference, not a live processing
pipeline, end-to-end latency, or the cost of future resampling/control features.

## Measured result (2026-11-30)

Implemented without DMA as an opt-in image: the FIFO ISR stays the transport
(~2–2.7k cycles) and fills a 3-block ring; processing runs in PendSV at a lower
priority, with 64 frames of added latency. Measured: deferred processing passed a
synthetic load of 430k/435k cycles per 32-frame block; inline processing in the
FIFO ISR failed (TX underrun) at 70k cycles. The EDMA design below is therefore not
required for the currently measured budget; keep it as an option if larger blocks,
lower latency or CPU for USB/control demand it. Details and reports:
[progress log](2026-11-30-afk-progress.md#measured-mono-dsp-block-transport-claude-2026-11-30).

## Candidate block transport (DMA alternative, not implemented)

If measurements require it, implement SAI RX/TX using EDMA with ping-pong blocks,
initially 32 frames; compare 64 only if the measured margin justifies the extra
latency. The NXP SDK's SAI/EDMA driver source in the existing TinyUSB dependencies
is the primary implementation reference. Validate DMA request routing/channel
ownership against that SDK before configuring it.

- Keep the SAI master/slave arrangement, FSE/BCP, slot widths and output routing
  unchanged while replacing only the transport.
- Place DMA buffers/descriptors in suitable OCRAM, outside DTCM. The linker
  already separates noncacheable OCRAM for USB; explicitly initialize any new
  NOLOAD audio buffers/descriptors and verify they do not overlap USB storage.
- Keep caches off for the initial comparison. Changing transport and MPU/cache
  behavior simultaneously would add a second unresolved cause of regressions.
- A 32-frame, four-slot block is 512 bytes. RX and TX ping-pong sample buffers
  total 2,048 bytes before descriptors, software state, and any extra queues.
- Preload TX with zero blocks. Pair RX completion with a known future TX block;
  document the exact block latency and ownership before enabling nonzero output.
- Use a fixed-size mono processor interface. Convert only input slot 1 to float,
  process once, apply output gain, clip/convert, and write the established output
  slots while retaining the board's DAC mutes.
- No allocation, model parsing, filesystem calls, serial printing, or codec I2C
  transactions inside the processing callback. USB commands run separately.
- Track maximum callback cycles, missed blocks, FIFO/DMA errors, clipping and
  nonfinite output. Use a defined zero/mute fallback if a deadline is missed;
  avoid blocking I2C recovery from the audio ISR.
- Observe stack/memory use under nested audio/USB activity. The benchmark exposed
  that the EVK's 2 KiB stack reservation was inadequate margin; the project RAM
  linker now reserves at least 4 KiB. Add margin based on measurements.

The baseline CPU is reported as 600 MHz by the running firmware. At 48 kHz, a
32-frame block has 400,000 core cycles, before reserving headroom for transport,
control, resampling and other work. Recheck that clock/report for every build.

## Verification order

1. Compile the experimental transport separately from the saved FIFO image.
2. Start with zeros, then integer/float bypass and a known gain. Check input/output
   channel ordering, sample counts, padding/sign handling, and deterministic
   captures before inserting a model.
3. Stress USB status/control while checking continuity; diagnostic commands must
   not stall block delivery or silently clear the verified DAC mutes.
4. Compare captured blocks to known input vectors with a declared rounding
   tolerance. Record the actual extra buffering latency, maximum processing
   cycles and error counts.
5. Ask the user to compare dry guitar and headphone channels before adding NAM.
   This needs normal playing, not internal probes.
6. Select the model rate explicitly. For the current 48 kHz LSTM fixture, first
   validate a separate 48 kHz clock/codec profile or a properly budgeted
   resampling path; retain the 44.1 kHz recovery image. Clock support is not the
   same as a measured, clean 48 kHz implementation.
7. Insert the numerically verified model with explicit reset/prewarm, conservative
   output gain and dry bypass. Compare the device with the same host reference,
   then do listening, latency and extended playing tests.

Keep each result tied to an ELF hash, source/build manifest, model hash and
sample rate. The tiny upstream LSTM fixture is a useful compatibility/performance
test; its success does not predict arbitrary WaveNet/A2 model capacity.
