# A2-Lite listening check (user-attended)

**Done 2026-11-30:** dry 48 kHz clean; A2-Lite "less of a DI and more of an actual
amp sound on the edge of breakup" — see the progress log's last section.

First time NAM output reaches the headphones. Image `passthrough-a2lite3.elf`
(SHA256 `444685ef…`, on home-pc in `%USERPROFILE%\tonex`; source/ELF archived in
ignored `backups/dsp-a2-3-2026-11-30/`). RAM only: unplug/replug returns to stock.
The model is upstream NAM's demo `example_models/A2.nam` (A2-Lite submodel), not
a chosen guitar capture.

What is already machine-verified (silently, `captures/dsp/2026-11-30/a2listen-1-20261130/`):
A2-Lite with upstream prewarm matches upstream NAM within ~1e-5 of peak, costs
55.3% of the 48 kHz block, and model output reaches the DAC **only** in listen mode
(`!sA2L`) with guitar input, sample output on, at 48 kHz. A DC blocker (5 Hz)
removes the model's idle offset. If a block is ever late, the guard falls back to
the dry signal at the same level.

## Steps (from the server)

Start with headphones **off your ears** and the headphone volume low.

1. Load, muted:

   ```bash
   bash tools/pc.sh load --elf passthrough-a2lite3.elf --muted
   ```

2. Dry guitar at 48 kHz, 6 dB quieter than usual, 60-minute timeout:

   ```bash
   bash tools/pc.sh con '~48' l-18 z060 O1
   ```

   Headphones on. Check: clean dry guitar in both ears at 48 kHz (first 48 kHz
   listen), no hiss/buzz beyond the 44.1 kHz baseline.

3. Switch to A2-Lite (status shows `nam_model=a2listen ... dac=1`):

   ```bash
   bash tools/pc.sh con sA2L r0 m1
   ```

4. Compare: `con m0` = dry, `con m1` = A2. Each switch has a ~75 ms prewarm and a
   1.3 ms gap, so a small click is possible.

5. Adjust:
   - Overall level: `con l-24` (quieter), `con l-12` (louder; normal passthrough level).
   - Drive into the model: `con sT+1` (+6 dB), `sT+2` (+12), `sT+3` (+18), `sT+0` (back).
     NAM models expect a calibrated input level; ours is not calibrated, so the
     model may sound cleaner than intended until the input is driven harder.

6. Stop: `con O0` (mute), `con A` (safe 44.1 kHz dry profile, muted), or unplug.

## Please report

- Dry at 48 kHz: clean in both ears? Any new noise?
- A2: does it sound like an amp (distortion/compression/tone change) vs dry?
- Clicks/pops when switching, dropouts, crackle, or level jumps?
- Which `sT` setting sounded most natural; was `l-18` comfortable?

Status for diagnosis: `bash tools/pc.sh con --seconds 2` prints `DSP ...` lines
(`late`, `guard`, `proc_max`, `dac`, `a2_trim`).

## Using your own A2 capture (worked on 2026-11-30)

Any NAM file whose WaveNet matches the A2 shape works (TONE3000 "A2" files are a
container with A2-Lite + A2-Full; the Lite submodel runs). The exporter rejects
anything else.

```bash
python3 tools/prepare_a2_model.py <model.nam> --channels 3 --output-dir fw/dsp/_build/a2-<name>
python3 tools/build_audio.py --dsp-a2 fw/dsp/_build/a2-<name>/nam_a2_model.h --output backups/<dir>/passthrough-a2<name>.elf
bash tools/pc.sh put backups/<dir>/passthrough-a2<name>.elf
bash tools/pc.sh load --elf passthrough-a2<name>.elf --muted
bash tools/pc.sh con '~48' l-18 z060 sA2L r0 m1 O1
```

Before loading, check it against upstream on the server (needs the upstream
reference build, see the progress log):
`tools/check_a2_reference.py --prewarm`. Output level: one fixed −18 dB for every
capture, no per-model loudness compensation.

## Two models in stereo (worked on 2026-11-30)

```bash
python3 tools/prepare_a2_model.py <left.nam> <right.nam> --channels 3 --output-dir fw/dsp/_build/a2-pair
python3 tools/build_audio.py --dsp-a2 fw/dsp/_build/a2-pair/nam_a2_model.h --output backups/<dir>/passthrough-a2dual.elf
bash tools/pc.sh put backups/<dir>/passthrough-a2dual.elf
bash tools/pc.sh load --elf passthrough-a2dual.elf --muted
bash tools/pc.sh con '~48' l-18 z060 sA2S r0 m1 O1
```

`con sA2L m1` = left model in both ears, `con sA2S m1` = stereo pair. Cost ≈ 77% of
the 48 kHz block (single model ≈ 36%).
