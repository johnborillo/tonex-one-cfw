# ToneX One NAM: pedal cheatsheet

Everything on this page is on your pedal (firmware installed 2026-12-03).
The effects (gate, compressor, EQ, cab IRs, reverb) are set from the desktop app; the pedal's own controls are below.

---

## The big picture

The pedal has **two amps**, A and B, and **three modes**:

| Mode | What you hear | Knob LEDs |
|---|---|---|
| **A** | amp A in both ears | green |
| **B** | amp B in both ears | red |
| **Stereo** | amp A left, amp B right | blue |

The four knobs work on one of **two layers**:

- **Normal layer** (ALT LED off): **master** controls for whatever is playing.
- **Amp layer** (knob LEDs blinking in the amp's colour): **one amp's own** settings.

Tap **ALT** to move between layers. Details below.

---

## Footswitch

| Do this | What happens | You see |
|---|---|---|
| **Tap** | Next mode: A → B → Stereo → A (skips a mode whose capture isn't loaded). Also leaves bypass and returns to the normal layer. | knob LEDs change colour |
| **ALT + tap** (hold ALT, tap the footswitch, under 2 s) | **Bypass** on / off: clean guitar, same level and latency | all LEDs dark while bypassed |
| **ALT + footswitch, both held 2 s** | **Save settings** (see "What gets saved") | 3 **green** flashes = saved, 3 **red** = failed |
| **Hold 5 s** (footswitch alone) | Switch to **ToneX** until the next power-up (then it's NAM again) | ALT LED blinks white from 1 s as a warning |
| **Hold while plugging in USB** | **Recovery**: the chip's built-in loader starts, whatever is in flash | no lights |

- Holding ALT + footswitch but letting go before 2 s (or releasing ALT early) does **nothing**: no bypass, no save.
- The 5 s ToneX hold never happens while ALT is pressed.

---

## ALT button

| Do this | What happens | You see |
|---|---|---|
| **Tap** (under 1.5 s) | Next layer. **Stereo:** normal → amp A → amp B → normal. **Mode A or B:** normal ↔ the playing amp. | in an amp layer the knob LEDs **blink** in that amp's colour and the ALT LED lights in it |
| **Hold 3 s** | **Freeze** the knobs (lock them). Hold 3 s again to **unfreeze**. Freezing returns to the normal layer. | freeze: fast white flash. Unfreeze: 3 slower flashes in the mode colour |

ALT taps do nothing while **bypassed** or **frozen**. The footswitch keeps working while frozen.

---

## Knobs

### Normal layer (ALT LED off): master controls

| Knob | Controls | Range |
|---|---|---|
| **Big** | **Volume** | far left = mute · 60 % of travel = native level (0 dB) · far right = +6 dB |
| **Left** | **Drive** into the amp(s) | ±12 dB, noon = 0 |
| **Middle** | **Bass** (shelf at 120 Hz) | ±12 dB, noon = 0 |
| **Right** | **Treble** (shelf at 3.2 kHz) | ±12 dB, noon = 0 |

These follow where the knobs physically sit, also at power-up. They are **not saved**: they're
your quick "for this song" tweaks.

The big knob works on top of the **Pedal output** setting (the app's Output block, saved with the
pedal): 0 dB is the native capture level, for headphones and an amp's input; up to +18 dB is line
level, for an effects loop or a line input. The knob's "native level" point moves with it.

### Amp layer (knob LEDs blinking): that amp's own settings

| Knob | Controls | Range |
|---|---|---|
| **Big** | **That amp's level** | ±12 dB, noon = 0 |
| **Left** | **That amp's drive** | ±12 dB, noon = 0 |
| **Middle** | **That amp's bass** | ±12 dB, noon = 0 |
| **Right** | **That amp's treble** | ±12 dB, noon = 0 |

These belong to the amp: they **stay with it** when you change modes and are **saved** with
ALT + footswitch (or Save settings in the app). In the app they go to ±24 dB (level/drive) and
move in 0.1 dB steps; the knobs move in 0.5 dB steps.

### How the two layers combine
They **add up**: total bass = master bass + the amp's bass (same for treble, limited to ±18 dB in
total), and total drive = master drive + the amp's drive. A good routine:
1. Dial in each amp in its amp layer, then **save** (ALT + footswitch, 2 s).
2. Use the normal layer for quick changes while playing; turn the knob back to undo.

### Knob behaviour
- **Pickup:** after you change layer (or unfreeze), a knob only takes over once it reaches the
  current value, so nothing jumps. Sweep it past that point and it follows from there.
- The middle-position knobs have a small **dead zone at noon** (exactly 0 dB).
- **Frozen:** knobs are ignored; turning one gives a short white flash as a reminder.

---

## What gets saved (ALT + footswitch 2 s, or Save settings in the app)

**Saved:** the mode (A / B / Stereo) · each amp's level, drive, bass, treble · the effects
(gate, compressor, EQ, cab IR on/off/mix/levels, reverb: on/off and their settings).

**Not saved:** the normal-layer knobs (they're wherever the knobs are) · bypass (every power-up
starts active) · freeze (every power-up starts unfrozen).

Saving takes about 1 ms and never interrupts the sound. Captures and cab IR files are stored with
**Save amps to pedal** in the app (about 3 minutes).

---

## Power-up

The pedal starts in your **saved** mode, amp settings and effects; normal layer, not frozen, not
bypassed; the volume fades in briefly.

---

## LED guide

| You see | Means |
|---|---|
| Knob LEDs **green / red / blue** | mode A / B / Stereo |
| Knob LEDs **blinking** green or red, ALT LED in that colour | amp A / amp B layer |
| All **dark** | bypass |
| ALT LED **blinking white** | footswitch held: ToneX at 5 s |
| All flash **white fast** | frozen |
| **3 slower flashes** in the mode colour | unfrozen |
| **Short white flash** | a knob was turned while frozen |
| **3 green flashes** | settings saved |
| **3 red flashes** | save failed |

---

## Not on the pedal (app only)
Loading and removing captures and cab IRs, the gate / compressor / EQ / reverb (hall), input
calibration, and **Save amps to pedal**.
