/* Stereo algorithmic reverb (2026-12-01): pure C, host-testable, no allocation.
 * Our own implementation of textbook structures (Schroeder all-pass diffusion + an 8-line feedback
 * delay network with a Hadamard matrix, as in Jot/Stautner-Puckette); no third-party code.
 *
 *   in (L, R) -> mono sum -> pre-delay -> 4 series all-passes -> FDN (8 lines, damping, RT60
 *   gains, fast Walsh-Hadamard mix) -> L / R taps with orthogonal sign patterns (decorrelated)
 *   out = dry (untouched) + wet * (L, R taps)
 *
 * Stereo by design: even a mono amp gets a wide tail. wet = 0 -> rv_process returns without
 * touching the buffers (the dry path stays bit-identical: NAM conformance CHECK 1).
 * Tests: tools/tests/test_reverb.py (float64 reference, RT60, stereo decorrelation, stability,
 * bypass) and QEMU Cortex-M7 bit-exactness / cost (tools/qemu_a2/fx_cost.py).
 */
#ifndef TONEX_REVERB_H
#define TONEX_REVERB_H
#include "fx_math.h"
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")   /* no implicit FMA fusion: same bits on x86, M7, any -O */
#endif
#define RV_LINES 8
#define RV_AP 4
#ifndef RV_MOD_MAX
#define RV_MOD_MAX 48u                  /* wider range selected for the attended RAM audition */
#endif
#if RV_MOD_MAX < 1 || RV_MOD_MAX > 64
#error "hall modulation headroom must be 1..64 samples"
#endif
#ifndef RV_MOD_LINES
#define RV_MOD_LINES 2                  /* CPU fallback: modulate lines 1 and 5 each sample */
#endif
#if RV_MOD_LINES != 2 && RV_MOD_LINES != 4
#error "hall modulation uses two or four lines"
#endif
#define RV_MOD_PAD (RV_MOD_MAX + 2u)     /* moving tap headroom and interpolation guard */
#define RV_PRE_MAX 1920u                 /* 40 ms at 48 kHz */
/* Line / all-pass lengths at 48 kHz (mutually prime, ~21-61 ms / 3-8 ms). */
static const uint16_t rv_line_len[RV_LINES] = {1031, 1327, 1523, 1801, 2053, 2311, 2633, 2909};
static const uint16_t rv_ap_len[RV_AP] = {142, 107, 379, 277};
static const float rv_ap_g[RV_AP] = {0.75f, 0.75f, 0.625f, 0.625f};
#define RV_LINE_TOTAL (1031u + 1327u + 1523u + 1801u + 2053u + 2311u + 2633u + 2909u)   /* 15588 */
#define RV_AP_TOTAL (142u + 107u + 379u + 277u)
/* output sign patterns (rows of an 8x8 Hadamard matrix not used as each other's negation) */
static const int8_t rv_sign_l[RV_LINES] = {1, -1, 1, -1, 1, -1, 1, -1};
static const int8_t rv_sign_r[RV_LINES] = {1, 1, -1, -1, 1, 1, -1, -1};

typedef struct {
  float depth, low_a, low_b[RV_LINES]; /* modulation samples; shelf pole and DC corrections */
  uint32_t step[4];              /* exact wrapping LFO phase steps */
  bool low_active;
  float wet;                    /* linear wet gain; 0 = off */
  float g[RV_LINES];            /* per-line feedback gain from RT60 */
  float damp;                   /* one-pole lowpass pole in the loop (0 = no damping) */
  uint32_t pre;                 /* pre-delay in samples (0..RV_PRE_MAX-1) */
} rv_params;

typedef struct {
  float line[RV_LINE_TOTAL + 4u * RV_MOD_PAD];
  float ap[RV_AP_TOTAL];
  float pre[RV_PRE_MAX];
  float lp[RV_LINES], low[RV_LINES];
  uint32_t phase[4];
  uint16_t lw[RV_LINES], apw[RV_AP];
  uint16_t prew;
} rv_state;                     /* ~74 KB: the firmware places it in ITCM */

static inline void rv_reset(rv_state *s) {
  memset(s, 0, sizeof *s);
  s->phase[1] = 0x40000000u; s->phase[2] = 0x80000000u; s->phase[3] = 0xc0000000u;
}

/* decay_s: RT60 in seconds (0.2..10); damp_hz: loop lowpass corner (1-20 kHz, >= fs/2.2 = off);
 * wet_db: wet level (<= -60 = off); predelay_ms 0..39. */
static inline void rv_set(rv_params *p, float decay_s, float damp_hz, float wet_db, float predelay_ms, float fs) {
  memset(p, 0, sizeof *p);
  if (decay_s < 0.2f) decay_s = 0.2f; else if (decay_s > 10.0f) decay_s = 10.0f;
  for (unsigned i = 0; i < RV_LINES; i++)
    p->g[i] = fx_expf(-6.90775528f * (float)rv_line_len[i] / (decay_s * fs));   /* -60 dB after decay_s */
  p->damp = damp_hz >= fs / 2.2f ? 0.0f : fx_expf(-6.28318531f * damp_hz / fs);
  p->wet = wet_db <= -60.0f ? 0.0f : fx_db_to_lin(wet_db);
  float pre = predelay_ms * fs / 1000.0f;
  p->pre = pre <= 0.0f ? 0u : pre >= (float)(RV_PRE_MAX - 1u) ? RV_PRE_MAX - 1u : (uint32_t)pre;
}

/* Hall extensions; rv_set alone selects the bit-exact original hall (mod=0, low=1).
 * Shelf: g + (g_low-g)*(1-a)/(1-a*z^-1), cascaded with the original tone pole.
 * The per-line DC gain is exp(-ln(1000)*delay/(decay*low)); high gain is the old g.
 * Coefficients are computed in thread mode, never in the audio loop. */
static inline void rv_set_hall(rv_params *p, float decay_s, float damp_hz, float wet_db,
                               float predelay_ms, float fs, float mod, float rate, float low) {
  rv_set(p, decay_s, damp_hz, wet_db, predelay_ms, fs);
  if (mod < 0.0f) mod = 0.0f; else if (mod > 100.0f) mod = 100.0f;
  if (rate < 0.1f) rate = 0.1f; else if (rate > 3.0f) rate = 3.0f;
  if (low < 0.5f) low = 0.5f; else if (low > 2.0f) low = 2.0f;
  if (decay_s < 0.2f) decay_s = 0.2f; else if (decay_s > 10.0f) decay_s = 10.0f;
  p->depth = mod * ((float)RV_MOD_MAX / 100.0f) * (fs / 48000.0f);
  if (p->depth > (float)RV_MOD_MAX) p->depth = (float)RV_MOD_MAX;
  static const float hz[4] = {0.35f, 0.47f, 0.61f, 0.83f};
  for (unsigned i = 0; i < 4; i++) p->step[i] = (uint32_t)(hz[i] * rate * (4294967296.0f / fs));
  p->low_active = low < 1.0f || low > 1.0f;
  p->low_a = fx_expf(-6.28318531f * 250.0f / fs);
  for (unsigned i = 0; i < RV_LINES; i++) {
    float gl = fx_expf(-6.90775528f * (float)rv_line_len[i] / (decay_s * low * fs));
    p->low_b[i] = gl - p->g[i];
  }
}

/* Smooth parabolic sine approximation: signed 4*x*(1-x) on each half-cycle.
 * uint32 wrap and the 24-bit integer-to-float conversion are exact on x86 and M7.
 * Value and first derivative match at the joins; staggered phases avoid lockstep wobble. */
static inline float rv_lfo(uint32_t phase) {
  float x = (float)((phase & 0x7fffffffu) >> 7) * 0x1p-24f;
  float y = (4.0f * x) * (1.0f - x);
  return phase & 0x80000000u ? -y : y;
}
static inline float rv_tap(const float *line, unsigned w, unsigned len, float offset) {
  float pos = (float)RV_MOD_MAX + offset;
  unsigned tap = (unsigned)pos;
  float f = pos - (float)tap;
  unsigned i = w + 2u + tap;
  if (i >= len) i -= len;
  unsigned j = i + 1u == len ? 0u : i + 1u;
  /* Linear interpolation: bounded convex combination (no extra allpass state or overshoot). */
  return line[i] + f * (line[j] - line[i]);
}

/* In-place stereo: l[k] += wet * L, r[k] += wet * R.
 * Exactness rule (as in nam_a2.h): no expression has two products added together, so every
 * fused multiply-add has one possible form and x86 / Cortex-M7 / any -O level give the same bits. */
#define RV_WRAP(w, len) ((w) + 1u == (len) ? 0u : (w) + 1u)
static inline void rv_process(const rv_params *p, rv_state *s, float *l, float *r, unsigned n) {
  if (!(p->wet > 0.0f)) return;                  /* off (no float ==: firmware -Wfloat-equal) */
  float *const ap0 = s->ap, *const ap1 = ap0 + 142, *const ap2 = ap1 + 107, *const ap3 = ap2 + 379;
  float *const L0 = s->line, *const L1 = L0 + 1031, *const L2 = L1 + 1327 + RV_MOD_PAD, *const L3 = L2 + 1523,
        *const L4 = L3 + 1801 + RV_MOD_PAD, *const L5 = L4 + 2053, *const L6 = L5 + 2311 + RV_MOD_PAD, *const L7 = L6 + 2633;
  unsigned w0 = s->lw[0], w1 = s->lw[1], w2 = s->lw[2], w3 = s->lw[3], w4 = s->lw[4], w5 = s->lw[5], w6 = s->lw[6], w7 = s->lw[7];
  unsigned a0 = s->apw[0], a1 = s->apw[1], a2 = s->apw[2], a3 = s->apw[3], pw = s->prew;
  float q0 = s->lp[0], q1 = s->lp[1], q2 = s->lp[2], q3 = s->lp[3], q4 = s->lp[4], q5 = s->lp[5], q6 = s->lp[6], q7 = s->lp[7];
  const float damp = p->damp, undamp = 1.0f - p->damp, wet = p->wet * 0.35355339f;   /* 1/sqrt(8) taps */
  const float g0 = p->g[0], g1 = p->g[1], g2 = p->g[2], g3 = p->g[3], g4 = p->g[4], g5 = p->g[5], g6 = p->g[6], g7 = p->g[7];
  const unsigned pre = p->pre;
  uint32_t ph0 = s->phase[0], ph1 = s->phase[1], ph2 = s->phase[2], ph3 = s->phase[3];
  for (unsigned k = 0; k < n; k++) {
    const float x = 0.5f * (l[k] + r[k]);
    float d = pre ? s->pre[pw >= pre ? pw - pre : pw + RV_PRE_MAX - pre] : x;   /* pre-delay (no division) */
    s->pre[pw] = x; pw = RV_WRAP(pw, RV_PRE_MAX);
    float v, y;                                                               /* all-passes */
#define RV_AP_STEP(buf, w, len, g) v = buf[w]; y = v - (g) * d; buf[w] = d + (g) * y; w = RV_WRAP(w, len); d = y;
    RV_AP_STEP(ap0, a0, 142u, 0.75f) RV_AP_STEP(ap1, a1, 107u, 0.75f) RV_AP_STEP(ap2, a2, 379u, 0.625f) RV_AP_STEP(ap3, a3, 277u, 0.625f)
#undef RV_AP_STEP
    const float o0 = L0[w0], o2 = L2[w2], o4 = L4[w4], o6 = L6[w6];
    float o1, o3, o5, o7;
    if (p->depth > 0.0f) {
      o1 = rv_tap(L1, w1, 1327u + RV_MOD_PAD, p->depth * rv_lfo(ph0));
      o5 = rv_tap(L5, w5, 2311u + RV_MOD_PAD, p->depth * rv_lfo(ph2));
#if RV_MOD_LINES == 4
      o3 = rv_tap(L3, w3, 1801u + RV_MOD_PAD, p->depth * rv_lfo(ph1));
      o7 = rv_tap(L7, w7, 2909u + RV_MOD_PAD, p->depth * rv_lfo(ph3));
      ph1 += p->step[1]; ph3 += p->step[3];
#else
      o3 = L3[w3 + RV_MOD_PAD < 1801u + RV_MOD_PAD ? w3 + RV_MOD_PAD : w3 - 1801u];
      o7 = L7[w7 + RV_MOD_PAD < 2909u + RV_MOD_PAD ? w7 + RV_MOD_PAD : w7 - 2909u];
#endif
      ph0 += p->step[0]; ph2 += p->step[2];
    } else {
      /* Integer tap, no interpolation arithmetic: preserve every original output bit. */
      o1 = L1[w1 + RV_MOD_PAD < 1327u + RV_MOD_PAD ? w1 + RV_MOD_PAD : w1 - 1327u];
      o3 = L3[w3 + RV_MOD_PAD < 1801u + RV_MOD_PAD ? w3 + RV_MOD_PAD : w3 - 1801u];
      o5 = L5[w5 + RV_MOD_PAD < 2311u + RV_MOD_PAD ? w5 + RV_MOD_PAD : w5 - 2311u];
      o7 = L7[w7 + RV_MOD_PAD < 2909u + RV_MOD_PAD ? w7 + RV_MOD_PAD : w7 - 2909u];
    }
    const float outl = ((o0 - o1) + (o2 - o3)) + ((o4 - o5) + (o6 - o7));     /* sign rows of rv_sign_l / _r */
    const float outr = ((o0 + o1) - (o2 + o3)) + ((o4 + o5) - (o6 + o7));
    float t;                                                                  /* damping: q = undamp o + damp q */
#define RV_DAMP(q, o) t = damp * q; q = undamp * (o) + t;
    RV_DAMP(q0, o0) RV_DAMP(q1, o1) RV_DAMP(q2, o2) RV_DAMP(q3, o3) RV_DAMP(q4, o4) RV_DAMP(q5, o5) RV_DAMP(q6, o6) RV_DAMP(q7, o7)
#undef RV_DAMP
    float v0 = g0 * q0, v1 = g1 * q1, v2 = g2 * q2, v3 = g3 * q3, v4 = g4 * q4, v5 = g5 * q5, v6 = g6 * q6, v7 = g7 * q7;
    if (p->low_active) {
      const float a = p->low_a, b = 1.0f - a;
#define RV_LOW(i, q, v) s->low[i] = b * (q) + a * s->low[i]; v += p->low_b[i] * s->low[i];
      RV_LOW(0, q0, v0) RV_LOW(1, q1, v1) RV_LOW(2, q2, v2) RV_LOW(3, q3, v3)
      RV_LOW(4, q4, v4) RV_LOW(5, q5, v5) RV_LOW(6, q6, v6) RV_LOW(7, q7, v7)
#undef RV_LOW
    }
    float b0 = v0 + v1, b1 = v0 - v1, b2 = v2 + v3, b3 = v2 - v3, b4 = v4 + v5, b5 = v4 - v5, b6 = v6 + v7, b7 = v6 - v7;   /* Walsh-Hadamard */
    float c0 = b0 + b2, c2 = b0 - b2, c1 = b1 + b3, c3 = b1 - b3, c4 = b4 + b6, c6 = b4 - b6, c5 = b5 + b7, c7 = b5 - b7;
    const float h0 = c0 + c4, h4 = c0 - c4, h1 = c1 + c5, h5 = c1 - c5, h2 = c2 + c6, h6 = c2 - c6, h3 = c3 + c7, h7 = c3 - c7;
    const float in = 0.5f * d, nin = -in;                                     /* inject diffused input */
    L0[w0] = 0.35355339f * h0 + in;  L1[w1] = 0.35355339f * h1 + nin; L2[w2] = 0.35355339f * h2 + in;  L3[w3] = 0.35355339f * h3 + nin;
    L4[w4] = 0.35355339f * h4 + in;  L5[w5] = 0.35355339f * h5 + nin; L6[w6] = 0.35355339f * h6 + in;  L7[w7] = 0.35355339f * h7 + nin;
    w0 = RV_WRAP(w0, 1031u); w1 = RV_WRAP(w1, 1327u + RV_MOD_PAD); w2 = RV_WRAP(w2, 1523u); w3 = RV_WRAP(w3, 1801u + RV_MOD_PAD);
    w4 = RV_WRAP(w4, 2053u); w5 = RV_WRAP(w5, 2311u + RV_MOD_PAD); w6 = RV_WRAP(w6, 2633u); w7 = RV_WRAP(w7, 2909u + RV_MOD_PAD);
    l[k] += wet * outl;
    r[k] += wet * outr;
  }
  s->phase[0] = ph0; s->phase[1] = ph1; s->phase[2] = ph2; s->phase[3] = ph3;
  s->lw[0] = (uint16_t)w0; s->lw[1] = (uint16_t)w1; s->lw[2] = (uint16_t)w2; s->lw[3] = (uint16_t)w3;
  s->lw[4] = (uint16_t)w4; s->lw[5] = (uint16_t)w5; s->lw[6] = (uint16_t)w6; s->lw[7] = (uint16_t)w7;
  s->apw[0] = (uint16_t)a0; s->apw[1] = (uint16_t)a1; s->apw[2] = (uint16_t)a2; s->apw[3] = (uint16_t)a3;
  s->prew = (uint16_t)pw;
  s->lp[0] = q0; s->lp[1] = q1; s->lp[2] = q2; s->lp[3] = q3; s->lp[4] = q4; s->lp[5] = q5; s->lp[6] = q6; s->lp[7] = q7;
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
