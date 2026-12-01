/* Pedal controls: pure logic, host-testable (tools/tests/test_pedal_controls.py).
 * Hardware (found 2026-11-30): control supply = AD_B0_05 high (as IK's bootloader does);
 * knobs are pots on ADC1: big ch4 (AD_B0_15), left ch10 (AD_B1_05), middle ch9 (AD_B1_04),
 * right ch3 (AD_B0_14); ALT = SD_B1_04 low; footswitch = AD_B0_04 high and B1_08 low.
 * Mapping (user, 2026-11-30): big = output volume, left = drive, middle = bass,
 * right = treble; tap = cycle A -> B -> stereo, ALT+tap = bypass, hold 5 s = ToneX,
 * ALT held 3 s = freeze / unfreeze the knobs, ALT + footswitch held 2 s = save settings.
 */
#ifndef TONEX_PEDAL_CONTROLS_H
#define TONEX_PEDAL_CONTROLS_H
#include <math.h>
#include <stdbool.h>
#include <stdint.h>

#define PC_ADC_FULL 4095.0f
#define PC_KNOB_HYST 12u            /* ADC counts (~0.3 %) before a knob change is accepted */
#define PC_MUTE_DB (-120.0f)
#define PC_DEBOUNCE_MS 20u
#define PC_HOLD_MS 5000u
#define PC_SAVE_HOLD_MS 2000u        /* ALT + footswitch held: save settings (user, 2026-12-01) */
#define PC_BASS_HZ 120.0f
#define PC_TREBLE_HZ 3200.0f
#define PC_EQ_RANGE_HD 24            /* +-12 dB in half-dB */
#define PC_DRIVE_RANGE_HD 24         /* +-12 dB in half-dB */

/* Big knob: full left = mute, 60 % of travel = native (0 dB), full right = +6 dB. */
static inline float pc_volume_db(uint32_t raw) {
  float p = (float)raw / PC_ADC_FULL;
  if (p < 0.01f) return PC_MUTE_DB;
  if (p <= 0.6f) return -40.0f + 40.0f * (p / 0.6f);
  if (p > 1.0f) p = 1.0f;
  return 6.0f * (p - 0.6f) / 0.4f;
}
static inline float pc_db_to_gain(float db) { return db <= PC_MUTE_DB ? 0.0f : powf(10.0f, db / 20.0f); }

/* Centre-detented style knob: noon (+-4 %) = 0, ends = +-range half-dB. */
static inline int pc_center_hd(uint32_t raw, int range_hd) {
  float p = (float)raw / PC_ADC_FULL - 0.5f;
  if (p > -0.04f && p < 0.04f) return 0;
  float x = (p > 0 ? p - 0.04f : p + 0.04f) / 0.46f;
  int hd = (int)lroundf(x * (float)range_hd);
  return hd > range_hd ? range_hd : hd < -range_hd ? -range_hd : hd;
}

/* Knob smoothing: accept a new reading only beyond the hysteresis (stable values, no flicker). */
static inline bool pc_knob_accept(uint32_t *held, uint32_t raw) {
  uint32_t d = raw > *held ? raw - *held : *held - raw;
  if (d <= PC_KNOB_HYST && !(raw == 0u && *held != 0u) && !(raw >= 4090u && *held < 4090u)) return false;
  *held = raw;
  return true;
}

/* Footswitch: debounce, tap on release, ALT held at any time during the press = ALT tap,
 * hold >= 5 s fires once (and suppresses the tap). With ALT held too, 2 s fires PC_EV_ALT_HOLD
 * (save) once and suppresses both the tap (bypass) and the 5 s ToneX hold. */
enum { PC_EV_NONE = 0, PC_EV_TAP, PC_EV_ALT_TAP, PC_EV_HOLD, PC_EV_ALT_HOLD };
typedef struct { bool stable, raw, alt_seen, hold_fired; uint32_t since, press_at; } pc_footswitch;
static inline void pc_fs_init(pc_footswitch *f, bool pressed, uint32_t now) {
  f->stable = f->raw = pressed; f->alt_seen = false; f->hold_fired = pressed; f->since = f->press_at = now;
}
static inline int pc_fs_step(pc_footswitch *f, bool pressed, bool alt, uint32_t now) {
  if (pressed != f->raw) { f->raw = pressed; f->since = now; return PC_EV_NONE; }
  if ((uint32_t)(now - f->since) < PC_DEBOUNCE_MS) return PC_EV_NONE;
  if (pressed != f->stable) {
    f->stable = pressed;
    if (pressed) { f->press_at = now; f->alt_seen = alt; f->hold_fired = false; return PC_EV_NONE; }
    if (f->hold_fired) return PC_EV_NONE;
    if (f->alt_seen && (uint32_t)(now - f->press_at) >= PC_SAVE_HOLD_MS) return PC_EV_NONE;   /* long ALT press, no save: nothing */
    return f->alt_seen ? PC_EV_ALT_TAP : PC_EV_TAP;
  }
  if (f->stable) {
    if (alt) f->alt_seen = true;
    if (!f->hold_fired && alt && (uint32_t)(now - f->press_at) >= PC_SAVE_HOLD_MS) { f->hold_fired = true; return PC_EV_ALT_HOLD; }
    if (!f->hold_fired && !f->alt_seen && (uint32_t)(now - f->press_at) >= PC_HOLD_MS) { f->hold_fired = true; return PC_EV_HOLD; }
  }
  return PC_EV_NONE;
}

/* Mode cycle A(1) -> B(2) -> stereo(3) -> A, skipping modes whose captures are not loaded. */
static inline unsigned pc_next_mode(unsigned cur, bool a_ok, bool b_ok) {
  unsigned m = cur >= 1u && cur <= 3u ? cur : 3u;
  for (unsigned i = 0; i < 3u; i++) {
    m = m == 3u ? 1u : m + 1u;
    if ((m == 1u && a_ok) || (m == 2u && b_ok) || (m == 3u && a_ok && b_ok)) return m;
  }
  return cur;
}

/* RBJ shelving biquads (S = 1), transposed direct form II. */
typedef struct { float b0, b1, b2, a1, a2; } pc_biquad;
typedef struct { float z1, z2; } pc_bq_state;
static inline void pc_shelf(pc_biquad *q, bool high, float f0, float gain_db, float fs) {
  float A = powf(10.0f, gain_db / 40.0f), w0 = 6.28318530718f * f0 / fs;
  float cs = cosf(w0), sn = sinf(w0), alpha = sn * 0.70710678f, sa = 2.0f * sqrtf(A) * alpha;
  float b0, b1, b2, a0, a1, a2;
  if (!high) {
    b0 = A * ((A + 1) - (A - 1) * cs + sa); b1 = 2 * A * ((A - 1) - (A + 1) * cs); b2 = A * ((A + 1) - (A - 1) * cs - sa);
    a0 = (A + 1) + (A - 1) * cs + sa;       a1 = -2 * ((A - 1) + (A + 1) * cs);    a2 = (A + 1) + (A - 1) * cs - sa;
  } else {
    b0 = A * ((A + 1) + (A - 1) * cs + sa); b1 = -2 * A * ((A - 1) + (A + 1) * cs); b2 = A * ((A + 1) + (A - 1) * cs - sa);
    a0 = (A + 1) - (A - 1) * cs + sa;       a1 = 2 * ((A - 1) - (A + 1) * cs);      a2 = (A + 1) - (A - 1) * cs - sa;
  }
  q->b0 = b0 / a0; q->b1 = b1 / a0; q->b2 = b2 / a0; q->a1 = a1 / a0; q->a2 = a2 / a0;
}
/* always_inline: the firmware runs these inside one -O3 post-amp function (dsp_post_amp). */
static inline __attribute__((always_inline)) float pc_bq_run(const pc_biquad *q, pc_bq_state *s, float x) {
  float y = q->b0 * x + s->z1;
  s->z1 = q->b1 * x - q->a1 * y + s->z2;
  s->z2 = q->b2 * x - q->a2 * y;
  return y;
}
/* Bass then treble on one block, in place. */
typedef struct { pc_biquad bass, treble; } pc_eq;
static inline __attribute__((always_inline)) void pc_eq_block(const pc_eq *e, pc_bq_state st[2], float *x, unsigned n) {
  for (unsigned k = 0; k < n; k++) x[k] = pc_bq_run(&e->treble, &st[1], pc_bq_run(&e->bass, &st[0], x[k]));
}

/* ---- ALT layers (user, 2026-11-30): ALT press cycles normal -> amp A -> amp B (stereo) or
 * normal <-> the active amp (mono). Normal: big = volume, small = drive/bass/treble for both
 * amps. Amp layer: big = that amp's level, small = its drive/bass/treble. */
enum { PC_LAYER_NORMAL = 0, PC_LAYER_A = 1, PC_LAYER_B = 2 };
static inline unsigned pc_next_layer(unsigned layer, unsigned mode) {   /* mode 1 A, 2 B, 3 stereo */
  if (mode == 3u) return layer >= 2u ? 0u : layer + 1u;
  if (mode == 1u) return layer ? 0u : 1u;
  if (mode == 2u) return layer ? 0u : 2u;
  return 0u;
}

/* Pickup: after a layer change a knob only takes over once it reaches/crosses the stored
 * value, so switching layers never makes a parameter jump. */
typedef struct { bool live; int8_t side; } pc_pickup;
static inline void pc_pickup_arm(pc_pickup *p) { p->live = false; p->side = 0; }
static inline bool pc_pickup_step(pc_pickup *p, float knob_value, float current, float eps) {
  if (p->live) return true;
  int s = knob_value > current + eps ? 1 : knob_value < current - eps ? -1 : 0;
  if (s == 0 || (p->side && s != p->side)) { p->live = true; return true; }
  p->side = (int8_t)s;
  return false;
}

/* ALT button: a tap = press + release without the footswitch being pressed meanwhile and
 * shorter than 1.5 s (ALT is also the bypass modifier for the footswitch). */
/* A hold of PC_FREEZE_HOLD_MS (ALT alone, footswitch never pressed) fires PC_ALT_HOLD once,
 * while still held: it toggles freeze mode. */
#define PC_ALT_TAP_MS 1500u
#define PC_FREEZE_HOLD_MS 3000u
enum { PC_ALT_NONE = 0, PC_ALT_TAP, PC_ALT_HOLD };
typedef struct { bool stable, raw, used, hold_fired; uint32_t since, press_at; } pc_altbtn;
static inline void pc_alt_init(pc_altbtn *a, bool pressed, uint32_t now) {
  a->stable = a->raw = pressed; a->used = a->hold_fired = pressed; a->since = a->press_at = now;
}
static inline int pc_alt_event(pc_altbtn *a, bool pressed, bool footswitch, uint32_t now) {
  if (pressed != a->raw) { a->raw = pressed; a->since = now; return PC_ALT_NONE; }
  if ((uint32_t)(now - a->since) < PC_DEBOUNCE_MS) return PC_ALT_NONE;
  if (pressed != a->stable) {
    a->stable = pressed;
    if (pressed) { a->press_at = now; a->used = footswitch; a->hold_fired = false; return PC_ALT_NONE; }
    return !a->used && !a->hold_fired && (uint32_t)(now - a->press_at) < PC_ALT_TAP_MS ? PC_ALT_TAP : PC_ALT_NONE;
  }
  if (a->stable) {
    if (footswitch) a->used = true;
    if (!a->used && !a->hold_fired && (uint32_t)(now - a->press_at) >= PC_FREEZE_HOLD_MS) {
      a->hold_fired = true;
      return PC_ALT_HOLD;
    }
  }
  return PC_ALT_NONE;
}
static inline bool pc_alt_step(pc_altbtn *a, bool pressed, bool footswitch, uint32_t now) {
  return pc_alt_event(a, pressed, footswitch, now) == PC_ALT_TAP;
}

/* ---- Freeze mode (user spec, 2026-11-30; like the ToneX One's safe mode): knobs ignored.
 * A frozen knob counts as "moved" (LED warning) once it is PC_FREEZE_NUDGE counts away from
 * where the warning last fired, so ADC noise never flashes the LEDs. Not kept over power cycles. */
#define PC_FREEZE_NUDGE 60u          /* ~1.5 % of travel */
static inline bool pc_freeze_moved(uint32_t *ref, uint32_t raw) {
  uint32_t d = raw > *ref ? raw - *ref : *ref - raw;
  if (d < PC_FREEZE_NUDGE) return false;
  *ref = raw;
  return true;
}

/* LEDs: 0 left knob, 1 middle knob, 2 right knob, 3 ALT. */
typedef struct { uint8_t r, g, b; } pc_rgb;
static inline pc_rgb pc_mode_colour(unsigned mode) {
  pc_rgb c = {0, 0, 0};
  if (mode == 1u) c.g = 255;                         /* amp A: green */
  else if (mode == 2u) c.r = 255;                    /* amp B: red */
  else if (mode == 3u) c.b = 255;                    /* stereo: blue */
  return c;
}
static inline void pc_led_frame(pc_rgb out[4], unsigned mode, bool bypass, unsigned layer,
                                uint32_t hold_ms, uint32_t now) {
  pc_rgb off = {0, 0, 0}, knobs = bypass ? off : pc_mode_colour(mode), alt = off;
  if (layer == PC_LAYER_A || layer == PC_LAYER_B) {
    pc_rgb amp = pc_mode_colour(layer);              /* A green, B red */
    alt = amp;
    knobs = ((now / 250u) & 1u) ? off : amp;         /* blink 2 Hz in the amp's colour */
  }
  if (hold_ms >= 1000u) {                            /* footswitch held: ToneX at 5 s */
    pc_rgb white = {255, 255, 255};
    alt = ((now / 62u) & 1u) ? off : white;
  }
  out[0] = out[1] = out[2] = knobs;
  out[3] = alt;
}

/* LED flash overlays, drawn on top of pc_led_frame (also when bypassed, so they are always seen):
 *  FREEZE   all four white, fast (50 ms on/off) for 600 ms         -> "frozen"
 *  UNFREEZE all four in the mode colour, 3 slow flashes (150 ms)   -> "knobs live again"
 *  NUDGE    all four white, fast for 300 ms                         -> "a knob moved while frozen"
 *  SAVED    all four green, 3 flashes (100 ms)                       -> "settings saved"
 *  SAVE_FAIL all four red, 3 flashes (100 ms)                        -> "could not save" */
enum { PC_FLASH_NONE = 0, PC_FLASH_FREEZE, PC_FLASH_UNFREEZE, PC_FLASH_NUDGE, PC_FLASH_SAVED, PC_FLASH_SAVE_FAIL };
typedef struct { uint8_t kind; uint32_t start; } pc_flash;
static inline void pc_flash_start(pc_flash *f, unsigned kind, uint32_t now) { f->kind = (uint8_t)kind; f->start = now; }
static inline void pc_flash_apply(pc_flash *f, pc_rgb out[4], unsigned mode, uint32_t now) {
  if (f->kind == PC_FLASH_NONE) return;
  uint32_t t = now - f->start, len = f->kind == PC_FLASH_FREEZE ? 600u : f->kind == PC_FLASH_UNFREEZE ? 900u :
                                  f->kind >= PC_FLASH_SAVED ? 600u : 300u;
  if (t >= len) { f->kind = PC_FLASH_NONE; return; }
  pc_rgb off = {0, 0, 0}, on = {255, 255, 255};
  uint32_t half = 50u;
  if (f->kind == PC_FLASH_UNFREEZE) { half = 150u; on = pc_mode_colour(mode); if (!on.r && !on.g && !on.b) on.r = on.g = on.b = 255; }
  else if (f->kind == PC_FLASH_SAVED) { half = 100u; on.r = on.b = 0; }               /* green */
  else if (f->kind == PC_FLASH_SAVE_FAIL) { half = 100u; on.g = on.b = 0; }           /* red */
  pc_rgb c = ((t / half) & 1u) ? off : on;
  out[0] = out[1] = out[2] = out[3] = c;
}
#endif
