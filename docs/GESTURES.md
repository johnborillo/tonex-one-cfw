# ToneX One NAM: pedal cheatsheet

**Installed** = on your pedal now. Everything below is installed as of 2026-12-01 (the save gesture
still saves to test memory until real-flash saving is made the default; the app/console save to
flash after `!sPSA`).

## Footswitch
| Gesture | Does | LEDs | Status |
|---|---|---|---|
| Tap | Next mode: A → B → stereo → A (skips modes whose captures are missing) | knobs show the mode colour | Installed |
| ALT + tap (ALT held while tapping, under 2 s) | Bypass on / off (clean signal, same level and latency) | all dark while bypassed | Installed |
| Hold 5 s (alone) | ToneX for this session (the next power-up is NAM again) | ALT LED blinks white from 1 s as a warning | Installed |
| **ALT + footswitch held 2 s** | **Save settings** (mode, per-amp level/drive/bass/treble) | 3 green flashes = saved, 3 red = failed | Installed (test memory until flash saving is made the default) |
| Hold while plugging in USB | Recovery: the chip's ROM loader starts, whatever is in flash | none | Hardware, always |

A long ALT + footswitch press that is let go before 2 s, or where ALT is released early, does nothing.

## ALT button
| Gesture | Does | LEDs | Status |
|---|---|---|---|
| Tap (under 1.5 s) | Edit layer: normal → amp A → amp B → normal (stereo), or normal ↔ the playing amp (A or B mode) | in an amp layer, the knob LEDs blink in that amp's colour and the ALT LED shows it | Installed |
| **Hold 3 s** | **Freeze / unfreeze the knobs** | freeze: fast white flash; unfreeze: 3 flashes in the mode colour; a knob turned while frozen: short white flash | Installed |

While frozen: knobs are ignored, ALT taps are ignored (nothing to edit), the footswitch works as
usual. Every power-up starts unfrozen.

## Knobs
| Knob | Normal layer | Amp layer (A or B) |
|---|---|---|
| Big | Volume: far left = mute, 60 % of travel = native level (0 dB), far right = +6 dB | That amp's level, ±12 dB (noon = 0) |
| Left | Drive (into both amps), ±12 dB (noon = 0) | That amp's drive, ±12 dB |
| Middle | Bass, ±12 dB shelf at 120 Hz | That amp's bass, ±12 dB |
| Right | Treble, ±12 dB shelf at 3.2 kHz | That amp's treble, ±12 dB |

- The middle-position knobs have a small dead zone at noon (exactly 0 dB).
- **Pickup:** after changing layer (or unfreezing), a knob only takes over once it reaches or
  crosses the stored value, so nothing jumps.
- Normal-layer bass/treble add to each amp's own bass/treble.
- At power-up the knobs set the normal layer (where they are is what you get); amp-layer values
  come from the saved settings.

## LED colours
| Colour | Meaning |
|---|---|
| Green | amp A (mode A, or the amp A layer) |
| Red | amp B |
| Blue | stereo (A left, B right) |
| Dark | bypass |
| White blinking on ALT | footswitch held: ToneX coming at 5 s |

## From the desktop editor (`nam_app.py`)
Everything above can also be set live from the app, plus loading/removing captures. **Save
settings** = the same save as ALT + footswitch; **Save amps to pedal** = new captures (about 3 minutes).
