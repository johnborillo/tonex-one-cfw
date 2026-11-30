# Attended input headroom and gain comparison — 2026-11-30

The user loaded a new stereo pair using the runtime uploader and reported:
“they sound great, no clicks or gaps or crackling or lost audio.” This confirms
their attended upload/stereo listening workflow; active removal and physical
reconnect/re-upload were not explicitly observed in this session.

RAM firmware remains `f24b4cf46fa779b9957ece0cac36336dad114216e8d14df25877edeb66531d69`.
Both live slots were preserved throughout calibration:

| Slot | Capture | Source SHA256 | Weight CRC32 |
|---|---|---|---|
| 0 / left | TF DC30 CH1 12AX7 2 - Top Boost | `1784081843d9223ffa52d0301c92850b7f52ef61bb16a7d53ddf08aadd144f67` | `2efbfb66` |
| 1 / right | 94 Match C30 J 5 ES412 | `ab55301598b3edce00f8e0f6cd9e747085e4fd7e703b07f4cfffd7819342d27d` | `36605b21` |

## Measurement and user result

Guitar volume/tone fully up, usual pickup unchanged. Strongest normal chords
were requested in each playing window. Guitar/pickup identity and a calibrated
electrical reference were not recorded. Processing: 48 kHz, model trim 0 dB,
native stereo balance, fixed −18 dB output; no loudness compensation.

| Analog gain, ADC1 left | Observation | Maximum input peak |
|---|---|---|
| 0 dB | Quiet strings, 18 half-second windows | −72.10 dBFS |
| 0 dB | Strong chords, 50 windows | −19.37 dBFS |
| +6 dB | Strong chords, 50 windows | −10.60 dBFS |
| +6 dB | Quiet strings, 22 windows | −68.66 dBFS |
| +6 dB | Dry strong chords/quiet notes, 30 windows | −12.20 dBFS |

These are maxima of 24-bit ADC slot-1 samples, `20 log10(peak / 8388608)`.
Quiet measurements include guitar hum, touch/position and any residual string
motion; they are not RMS noise, SNR or THD measurements. Different performances
also mean the peak difference is not a measurement of the exact gain step.
Median quiet-window peaks were −76.23 dBFS at 0 dB and −82.23 dBFS at +6 dB;
do not interpret that variation as a noise improvement.

At +6 dB the user selected **“Better response, no troublesome extra noise”**.
Dry at the same gain: **“Yes, clean in both ears”**. The measured model-playing
maximum leaves about 10.6 dB below ADC full scale; no need to raise gain further
for this trial. During the +6 dB stereo playing window there were no FIFO/I2C,
late/skipped/unpublished, guard, clip or non-finite errors; maximum observed DSP
block was 308,352/400,000 cycles (77.088%, cumulative since earlier selections).
After returning from dry to stereo, readback confirmed ADC gain +6 dB, both
original captures, native balance, trim 0, −18 dB output, DAC on, and zero errors
in the newly reset DSP counters. Timeout extended to 60 minutes from firmware
boot. Output was left on for the attended session.

**This establishes a preferred headroom/response setting for this guitar, not
absolute capture calibration in dBu.** A known reference voltage and capture
input-level reference are needed for that. Default firmware startup remains
the verified 0 dB setting; other guitars/pickups need their own headroom check.

## Bounded desktop control

`deskkit/input_gain.py` is installed on home-pc. It accepts only AK4619-listed
−6..+27 dB steps of 3 dB, reads the current codec map, checks the established
input/TDM profile, waits for output-mute acknowledgement, changes **ADC1 left
only**, checks the full register map, and leaves output muted unless `--listen`
is explicit. The right input nibble and all other registers remain unchanged.
Failed readback requests restoration of the old gain and leaves output muted;
that emergency rollback is not itself verified. No firmware reload is needed,
which preserved the user's uploaded slots. No new firmware console token was
added; the bounded desktop helper uses the existing codec-write command.

AKM's [AK4619 datasheet](https://www.mouser.com/datasheet/2/1431/ak4619vn_en_datasheet-3010069.pdf),
section 9.5/Table 9 and register 04: high nibble selects ADC1-left gain;
code 2 is 0 dB and code 4 is +6 dB. Thus register 04 changed `22 → 42`;
register 05 stayed `22`. Gain updates immediately. The helper mutes during
the change and waits 250 ms before verification/listening.

After setting up `$py` as in the runtime instructions, on home-pc:

```powershell
& $py input_gain.py --gain-db 6 --listen
# Restore the original input gain:
& $py input_gain.py --gain-db 0 --listen
```

**Reapply after `capture_upload.py switch` or `pair`:** those commands reinitialize
the codec, restoring 0 dB input gain. Power cycle, firmware reload and the safe
profile also restore the default. Ordinary `add` and metadata edits do not run
that reinitialization. The gain choice is currently a trial setting, not saved.

61 host tests pass, including gain-table validation, preserving the other input
channel, rejecting malformed readbacks, never unmuting on failed readback and
never writing gain before mute acknowledgement. Actual +6 dB command/readback
and dry/model listening passed on the pedal. Firmware code/image unchanged;
flash and EEPROM untouched.

Public measurements: `captures/dsp/2026-11-30/input-calibration/summary.json`.
Raw status windows: ignored `backups/input-calibration-20261130/`.
Next: controls mapping, longer playing/noise/latency checks, and any remaining
attended runtime remove/reconnect acceptance. Absolute calibration remains open.
