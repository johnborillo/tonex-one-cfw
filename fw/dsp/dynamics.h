/* Noise gate and compressor for the guitar input, before the amp (2026-12-01). Pure C, our own
 * implementation of textbook designs. Off = untouched (bit-identical dry path).
 * Determinism: all math via fx_math.h (no libm), and no expression adds two products, so x86,
 * the Cortex-M7 and every -O level give the same bits (tools/qemu_a2/fx_cost.py).
 * Tests: tools/tests/test_dynamics.py. */
#ifndef TONEX_DYNAMICS_H
#define TONEX_DYNAMICS_H
#include <math.h>
#include "fx_math.h"
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")   /* no implicit FMA fusion: same bits on x86, M7, any -O */
#endif
/* ---- Noise gate ---- */
typedef struct {
  bool on;
  float open_lin, close_lin;    /* thresholds on the peak envelope (close = open - hysteresis) */
  float floor;                  /* gain when closed (range), linear */
  float env_att, env_rel;       /* envelope follower coefficients */
  float g_open, g_close;        /* gain smoothing: fast open (1 ms), close = release */
  uint32_t hold;                /* samples the gate stays open after the level drops */
} dyn_gate_params;
typedef struct { float env, gain; uint32_t held; bool open; } dyn_gate_state;
static inline void dyn_gate_reset(dyn_gate_state *s) { s->env = 0.0f; s->gain = 1.0f; s->held = 0; s->open = true; }
/* threshold_db: opens above this (dBFS peak); hysteresis_db: closes this much lower; hold_ms;
 * release_ms: fade-out time; range_db: attenuation when closed (e.g. -40); <= -120 = gate off. */
static inline void dyn_gate_set(dyn_gate_params *p, float threshold_db, float hysteresis_db, float hold_ms,
                                float release_ms, float range_db, float fs) {
  p->on = threshold_db > -120.0f;
  p->open_lin = fx_db_to_lin(threshold_db);
  p->close_lin = fx_db_to_lin(threshold_db - hysteresis_db);
  p->floor = range_db <= -120.0f ? 0.0f : fx_db_to_lin(range_db);
  p->env_att = fx_coef(0.1f, fs); p->env_rel = fx_coef(10.0f, fs);
  p->g_open = fx_coef(1.0f, fs); p->g_close = fx_coef(release_ms, fs);
  p->hold = (uint32_t)(hold_ms * fs / 1000.0f);
}
static inline void dyn_gate_process(const dyn_gate_params *p, dyn_gate_state *s, const float *in, float *out, unsigned n) {
  if (!p->on) { if (out != in) memcpy(out, in, n * sizeof *in); return; }
  float env = s->env, gain = s->gain; uint32_t held = s->held; bool open = s->open;
  for (unsigned k = 0; k < n; k++) {
    float x = in[k], ax = fabsf(x);
    env += (ax > env ? p->env_att : p->env_rel) * (ax - env);
    if (env >= p->open_lin) { open = true; held = p->hold; }
    else if (env < p->close_lin) { if (held) held--; else open = false; }
    else if (open) held = p->hold;                     /* in the hysteresis band: stay as is */
    float target = open ? 1.0f : p->floor;
    gain += (target > gain ? p->g_open : p->g_close) * (target - gain);
    out[k] = x * gain;
  }
  s->env = env; s->gain = gain; s->held = held; s->open = open;
}

/* ---- Compressor (feed-forward, soft knee, smoothing on the gain reduction) ---- */
typedef struct {
  bool on;
  float thr, slope, knee, makeup;   /* dB; slope = 1/ratio - 1 (<= 0) */
  float att, rel;                   /* gain-reduction smoothing coefficients */
} dyn_comp_params;
typedef struct { float gr; } dyn_comp_state;      /* smoothed gain reduction, dB (<= 0) */
static inline void dyn_comp_reset(dyn_comp_state *s) { s->gr = 0.0f; }
/* ratio <= 1 = compressor off. */
static inline void dyn_comp_set(dyn_comp_params *p, float threshold_db, float ratio, float knee_db, float attack_ms,
                                float release_ms, float makeup_db, float fs) {
  p->on = ratio > 1.0f;
  p->thr = threshold_db; p->slope = 1.0f / (ratio > 1.0f ? ratio : 1.0f) - 1.0f;
  p->knee = knee_db < 0.0f ? 0.0f : knee_db; p->makeup = makeup_db;
  p->att = fx_coef(attack_ms, fs); p->rel = fx_coef(release_ms, fs);
}
/* static curve: gain reduction (dB, <= 0) for an input level in dB */
static inline float dyn_comp_curve(const dyn_comp_params *p, float level_db) {
  float over = level_db - p->thr, h = 0.5f * p->knee;
  if (over <= -h) return 0.0f;
  if (over < h) { float u = over + h; return p->slope * (u * u) / (2.0f * p->knee); }
  return p->slope * over;
}
static inline void dyn_comp_process(const dyn_comp_params *p, dyn_comp_state *s, float *x, unsigned n) {
  if (!p->on) return;
  float gr = s->gr;
  for (unsigned k = 0; k < n; k++) {
    float ax = fabsf(x[k]);
    float level = ax > 1e-6f ? FX_LOG2_TO_DB * fx_log2(ax) : -120.0f;
    float target = dyn_comp_curve(p, level);
    gr += (target < gr ? p->att : p->rel) * (target - gr);
    float g = fx_exp2(FX_DB_TO_LOG2 * (gr + p->makeup));
    x[k] *= g;
  }
  s->gr = gr;
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
