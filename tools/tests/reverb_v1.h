/* Frozen pre-modulation hall for bit-exact regression tests. */
/* Stereo algorithmic reverb (2026-12-01): pure C, host-testable, no allocation.
 * Our own implementation of textbook structures (Schroeder all-pass diffusion + an 8-line feedback
 * delay network with a Hadamard matrix, as in Jot/Stautner-Puckette); no third-party code.
 *
 *   in (L, R) -> mono sum -> pre-delay -> 4 series all-passes -> FDN (8 lines, damping, RT60
 *   gains, fast Walsh-Hadamard mix) -> L / R taps with orthogonal sign patterns (decorrelated)
 *   out = dry (untouched) + wet * (L, R taps)
 *
 * Stereo by design: even a mono amp gets a wide tail. wet = 0 -> rv1_process returns without
 * touching the buffers (the dry path stays bit-identical: NAM conformance CHECK 1).
 * Tests: tools/tests/test_reverb.py (float64 reference, RT60, stereo decorrelation, stability,
 * bypass) and QEMU Cortex-M7 bit-exactness / cost (tools/qemu_a2/fx_cost.py).
 */
#ifndef TONEX_REVERB_V1_H
#define TONEX_REVERB_V1_H
#include <math.h>
#include "fx_math.h"
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")   /* no implicit FMA fusion: same bits on x86, M7, any -O */
#endif
#define RV1_LINES 8
#define RV1_AP 4
#define RV1_PRE_MAX 1920u                 /* 40 ms at 48 kHz */
/* Line / all-pass lengths at 48 kHz (mutually prime, ~21-61 ms / 3-8 ms). */
static const uint16_t rv1_line_len[RV1_LINES] = {1031, 1327, 1523, 1801, 2053, 2311, 2633, 2909};
static const uint16_t rv1_ap_len[RV1_AP] = {142, 107, 379, 277};
static const float rv1_ap_g[RV1_AP] = {0.75f, 0.75f, 0.625f, 0.625f};
#define RV1_LINE_TOTAL (1031u + 1327u + 1523u + 1801u + 2053u + 2311u + 2633u + 2909u)   /* 15588 */
#define RV1_AP_TOTAL (142u + 107u + 379u + 277u)
/* output sign patterns (rows of an 8x8 Hadamard matrix not used as each other's negation) */
static const int8_t rv1_sign_l[RV1_LINES] = {1, -1, 1, -1, 1, -1, 1, -1};
static const int8_t rv1_sign_r[RV1_LINES] = {1, 1, -1, -1, 1, 1, -1, -1};

typedef struct {
  float wet;                    /* linear wet gain; 0 = off */
  float g[RV1_LINES];            /* per-line feedback gain from RT60 */
  float damp;                   /* one-pole lowpass pole in the loop (0 = no damping) */
  uint32_t pre;                 /* pre-delay in samples (0..RV1_PRE_MAX-1) */
} rv1_params;

typedef struct {
  float line[RV1_LINE_TOTAL];
  float ap[RV1_AP_TOTAL];
  float pre[RV1_PRE_MAX];
  float lp[RV1_LINES];
  uint16_t lw[RV1_LINES], apw[RV1_AP];
  uint16_t prew;
} rv1_state;                     /* ~74 KB: the firmware places it in ITCM */

static inline void rv1_reset(rv1_state *s) { memset(s, 0, sizeof *s); }

/* decay_s: RT60 in seconds (0.2..10); damp_hz: loop lowpass corner (1-20 kHz, >= fs/2.2 = off);
 * wet_db: wet level (<= -60 = off); predelay_ms 0..39. */
static inline void rv1_set(rv1_params *p, float decay_s, float damp_hz, float wet_db, float predelay_ms, float fs) {
  if (decay_s < 0.2f) decay_s = 0.2f; else if (decay_s > 10.0f) decay_s = 10.0f;
  for (unsigned i = 0; i < RV1_LINES; i++)
    p->g[i] = fx_expf(-6.90775528f * (float)rv1_line_len[i] / (decay_s * fs));   /* -60 dB after decay_s */
  p->damp = damp_hz >= fs / 2.2f ? 0.0f : fx_expf(-6.28318531f * damp_hz / fs);
  p->wet = wet_db <= -60.0f ? 0.0f : fx_db_to_lin(wet_db);
  float pre = predelay_ms * fs / 1000.0f;
  p->pre = pre <= 0.0f ? 0u : pre >= (float)(RV1_PRE_MAX - 1u) ? RV1_PRE_MAX - 1u : (uint32_t)pre;
}

/* In-place stereo: l[k] += wet * L, r[k] += wet * R.
 * Exactness rule (as in nam_a2.h): no expression has two products added together, so every
 * fused multiply-add has one possible form and x86 / Cortex-M7 / any -O level give the same bits. */
#define RV1_WRAP(w, len) ((w) + 1u == (len) ? 0u : (w) + 1u)
static inline void rv1_process(const rv1_params *p, rv1_state *s, float *l, float *r, unsigned n) {
  if (!(p->wet > 0.0f)) return;                  /* off (no float ==: firmware -Wfloat-equal) */
  float *const ap0 = s->ap, *const ap1 = ap0 + 142, *const ap2 = ap1 + 107, *const ap3 = ap2 + 379;
  float *const L0 = s->line, *const L1 = L0 + 1031, *const L2 = L1 + 1327, *const L3 = L2 + 1523,
        *const L4 = L3 + 1801, *const L5 = L4 + 2053, *const L6 = L5 + 2311, *const L7 = L6 + 2633;
  unsigned w0 = s->lw[0], w1 = s->lw[1], w2 = s->lw[2], w3 = s->lw[3], w4 = s->lw[4], w5 = s->lw[5], w6 = s->lw[6], w7 = s->lw[7];
  unsigned a0 = s->apw[0], a1 = s->apw[1], a2 = s->apw[2], a3 = s->apw[3], pw = s->prew;
  float q0 = s->lp[0], q1 = s->lp[1], q2 = s->lp[2], q3 = s->lp[3], q4 = s->lp[4], q5 = s->lp[5], q6 = s->lp[6], q7 = s->lp[7];
  const float damp = p->damp, undamp = 1.0f - p->damp, wet = p->wet * 0.35355339f;   /* 1/sqrt(8) taps */
  const float g0 = p->g[0], g1 = p->g[1], g2 = p->g[2], g3 = p->g[3], g4 = p->g[4], g5 = p->g[5], g6 = p->g[6], g7 = p->g[7];
  const unsigned pre = p->pre;
  for (unsigned k = 0; k < n; k++) {
    const float x = 0.5f * (l[k] + r[k]);
    float d = pre ? s->pre[pw >= pre ? pw - pre : pw + RV1_PRE_MAX - pre] : x;   /* pre-delay (no division) */
    s->pre[pw] = x; pw = RV1_WRAP(pw, RV1_PRE_MAX);
    float v, y;                                                               /* all-passes */
#define RV1_AP_STEP(buf, w, len, g) v = buf[w]; y = v - (g) * d; buf[w] = d + (g) * y; w = RV1_WRAP(w, len); d = y;
    RV1_AP_STEP(ap0, a0, 142u, 0.75f) RV1_AP_STEP(ap1, a1, 107u, 0.75f) RV1_AP_STEP(ap2, a2, 379u, 0.625f) RV1_AP_STEP(ap3, a3, 277u, 0.625f)
#undef RV1_AP_STEP
    const float o0 = L0[w0], o1 = L1[w1], o2 = L2[w2], o3 = L3[w3], o4 = L4[w4], o5 = L5[w5], o6 = L6[w6], o7 = L7[w7];
    const float outl = ((o0 - o1) + (o2 - o3)) + ((o4 - o5) + (o6 - o7));     /* sign rows of rv1_sign_l / _r */
    const float outr = ((o0 + o1) - (o2 + o3)) + ((o4 + o5) - (o6 + o7));
    float t;                                                                  /* damping: q = undamp o + damp q */
#define RV1_DAMP(q, o) t = damp * q; q = undamp * (o) + t;
    RV1_DAMP(q0, o0) RV1_DAMP(q1, o1) RV1_DAMP(q2, o2) RV1_DAMP(q3, o3) RV1_DAMP(q4, o4) RV1_DAMP(q5, o5) RV1_DAMP(q6, o6) RV1_DAMP(q7, o7)
#undef RV1_DAMP
    float v0 = g0 * q0, v1 = g1 * q1, v2 = g2 * q2, v3 = g3 * q3, v4 = g4 * q4, v5 = g5 * q5, v6 = g6 * q6, v7 = g7 * q7;
    float b0 = v0 + v1, b1 = v0 - v1, b2 = v2 + v3, b3 = v2 - v3, b4 = v4 + v5, b5 = v4 - v5, b6 = v6 + v7, b7 = v6 - v7;   /* Walsh-Hadamard */
    float c0 = b0 + b2, c2 = b0 - b2, c1 = b1 + b3, c3 = b1 - b3, c4 = b4 + b6, c6 = b4 - b6, c5 = b5 + b7, c7 = b5 - b7;
    const float h0 = c0 + c4, h4 = c0 - c4, h1 = c1 + c5, h5 = c1 - c5, h2 = c2 + c6, h6 = c2 - c6, h3 = c3 + c7, h7 = c3 - c7;
    const float in = 0.5f * d, nin = -in;                                     /* inject diffused input */
    L0[w0] = 0.35355339f * h0 + in;  L1[w1] = 0.35355339f * h1 + nin; L2[w2] = 0.35355339f * h2 + in;  L3[w3] = 0.35355339f * h3 + nin;
    L4[w4] = 0.35355339f * h4 + in;  L5[w5] = 0.35355339f * h5 + nin; L6[w6] = 0.35355339f * h6 + in;  L7[w7] = 0.35355339f * h7 + nin;
    w0 = RV1_WRAP(w0, 1031u); w1 = RV1_WRAP(w1, 1327u); w2 = RV1_WRAP(w2, 1523u); w3 = RV1_WRAP(w3, 1801u);
    w4 = RV1_WRAP(w4, 2053u); w5 = RV1_WRAP(w5, 2311u); w6 = RV1_WRAP(w6, 2633u); w7 = RV1_WRAP(w7, 2909u);
    l[k] += wet * outl;
    r[k] += wet * outr;
  }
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
