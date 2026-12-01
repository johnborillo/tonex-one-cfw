/* Pedal controls: pure logic, host-testable (tools/tests/test_pedal_controls.py).
 * Hardware (found 2026-11-30): control supply = AD_B0_05 high (as IK's bootloader does);
 * knobs are pots on ADC1: big ch4 (AD_B0_15), left ch10 (AD_B1_05), middle ch9 (AD_B1_04),
 * right ch3 (AD_B0_14); ALT = SD_B1_04 low; footswitch = AD_B0_04 high and B1_08 low.
 * Mapping (user, 2026-11-30): big = output volume, left = drive, middle = bass,
 * right = treble; tap = cycle A -> B -> stereo, ALT+tap = bypass, hold 2 s = ToneX.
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
#define PC_HOLD_MS 2000u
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
 * hold >= 2 s fires once (and suppresses the tap). */
enum { PC_EV_NONE = 0, PC_EV_TAP, PC_EV_ALT_TAP, PC_EV_HOLD };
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
    return f->alt_seen ? PC_EV_ALT_TAP : PC_EV_TAP;
  }
  if (f->stable) {
    if (alt) f->alt_seen = true;
    if (!f->hold_fired && (uint32_t)(now - f->press_at) >= PC_HOLD_MS) { f->hold_fired = true; return PC_EV_HOLD; }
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
static inline float pc_bq_run(const pc_biquad *q, pc_bq_state *s, float x) {
  float y = q->b0 * x + s->z1;
  s->z1 = q->b1 * x - q->a1 * y + s->z2;
  s->z2 = q->b2 * x - q->a2 * y;
  return y;
}
/* Bass then treble on one block, in place. */
typedef struct { pc_biquad bass, treble; } pc_eq;
static inline void pc_eq_block(const pc_eq *e, pc_bq_state st[2], float *x, unsigned n) {
  for (unsigned k = 0; k < n; k++) x[k] = pc_bq_run(&e->treble, &st[1], pc_bq_run(&e->bass, &st[0], x[k]));
}
#endif
