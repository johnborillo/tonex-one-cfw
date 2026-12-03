/* EQ module (2026-12-02, docs/EFFECTS.md): low cut + 10 bands + high cut, one channel per state.
 *   low cut  (high-pass) 20-300 Hz, 12 dB/oct (RBJ, Q 0.7071 = Butterworth), own on/off
 *   bands    ISO octaves 31.25 Hz .. 8 kHz: RBJ peaking, Q 1.414 (about one octave), +-12 dB in 0.1 dB;
 *            16 kHz: RBJ high shelf (S = 1) with its half-gain point at 11.3 kHz (between the 8k and
 *            16k bands): a peak at 16 kHz is squeezed against Nyquist by the bilinear transform
 *   high cut (low-pass)  2-20 kHz, 12 dB/oct, own on/off
 * Stages that are off or at 0 dB are skipped (no CPU); all off -> the block is untouched, bit for bit.
 * A stage that is switched in starts from a clean state. Coefficients are computed in thread mode
 * (geq_set) with plain float math (fx_math.h, no libm), so x86 and the Cortex-M7 give the same bits
 * (tools/qemu_a2/fx_cost.py); transposed direct form II, as pc_bq_run. */
#ifndef TONEX_GEQ_H
#define TONEX_GEQ_H
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "fx_math.h"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif

#define GEQ_BANDS 10u
#define GEQ_STAGES 12u                /* 0 low cut, 1..10 bands, 11 high cut */
#define GEQ_Q 1.414f
#define GEQ_SHELF_HZ 11313.7f         /* sqrt(8000 * 16000) */
static const float geq_band_hz[GEQ_BANDS] = {31.25f, 62.5f, 125.0f, 250.0f, 500.0f, 1000.0f, 2000.0f, 4000.0f, 8000.0f, 16000.0f};

typedef struct { float b0, b1, b2, a1, a2; } geq_bq;
typedef struct { geq_bq q[GEQ_STAGES]; uint32_t mask; } geq_params;     /* mask bit i: stage i runs */
typedef struct { float z1[GEQ_STAGES], z2[GEQ_STAGES]; uint32_t mask; } geq_state;

static inline void geq_norm(geq_bq *q, float b0, float b1, float b2, float a0, float a1, float a2) {
  q->b0 = b0 / a0; q->b1 = b1 / a0; q->b2 = b2 / a0; q->a1 = a1 / a0; q->a2 = a2 / a0;
}
static inline float geq_w0(float hz, float fs) { return 2.0f * FX_PI * hz / fs; }
/* 12 dB/oct high-pass (high = false) or low-pass (high = true is the high cut) */
static inline void geq_cut(geq_bq *q, bool lowpass, float hz, float fs) {
  float s, c; fx_sincos(geq_w0(hz, fs), &s, &c);
  float alpha = s * 0.70710678f;                     /* sin(w0) / (2 Q), Q = 1/sqrt(2) */
  if (lowpass) geq_norm(q, 0.5f * (1.0f - c), 1.0f - c, 0.5f * (1.0f - c), 1.0f + alpha, -2.0f * c, 1.0f - alpha);
  else geq_norm(q, 0.5f * (1.0f + c), -(1.0f + c), 0.5f * (1.0f + c), 1.0f + alpha, -2.0f * c, 1.0f - alpha);
}
static inline void geq_peak(geq_bq *q, float hz, float db, float fs) {
  float A = fx_exp2(db * (FX_DB_TO_LOG2 * 0.5f));      /* 10^(dB/40) */
  float s, c; fx_sincos(geq_w0(hz, fs), &s, &c);
  float alpha = s / (2.0f * GEQ_Q);
  geq_norm(q, 1.0f + alpha * A, -2.0f * c, 1.0f - alpha * A, 1.0f + alpha / A, -2.0f * c, 1.0f - alpha / A);
}
static inline void geq_high_shelf(geq_bq *q, float hz, float db, float fs) {
  float A = fx_exp2(db * (FX_DB_TO_LOG2 * 0.5f)), sqA = fx_exp2(db * (FX_DB_TO_LOG2 * 0.25f));   /* 10^(dB/40), 10^(dB/80) */
  float s, c; fx_sincos(geq_w0(hz, fs), &s, &c);
  float sa = 2.0f * sqA * s * 0.70710678f;           /* 2 sqrt(A) alpha, S = 1 */
  geq_norm(q, A * ((A + 1.0f) + (A - 1.0f) * c + sa), -2.0f * A * ((A - 1.0f) + (A + 1.0f) * c), A * ((A + 1.0f) + (A - 1.0f) * c - sa),
           (A + 1.0f) - (A - 1.0f) * c + sa, 2.0f * ((A - 1.0f) - (A + 1.0f) * c), (A + 1.0f) - (A - 1.0f) * c - sa);
}

/* gain_tenths: 10 band gains in 0.1 dB (clamped to +-12 dB); lowcut_hz 20-300; highcut_hz 2000-20000 */
static inline void geq_set(geq_params *p, const int16_t gain_tenths[GEQ_BANDS], bool lowcut_on, float lowcut_hz,
                           bool highcut_on, float highcut_hz, float fs) {
  uint32_t mask = 0;
  memset(p->q, 0, sizeof p->q);
  if (lowcut_on) { geq_cut(&p->q[0], false, lowcut_hz, fs); mask |= 1u; }
  for (unsigned b = 0; b < GEQ_BANDS; b++) {
    int g = gain_tenths[b];
    if (g > 120) g = 120;
    if (g < -120) g = -120;
    if (!g) continue;
    if (b == GEQ_BANDS - 1u) geq_high_shelf(&p->q[1 + b], GEQ_SHELF_HZ, 0.1f * (float)g, fs);
    else geq_peak(&p->q[1 + b], geq_band_hz[b], 0.1f * (float)g, fs);
    mask |= 1u << (1u + b);
  }
  if (highcut_on) { geq_cut(&p->q[GEQ_STAGES - 1u], true, highcut_hz, fs); mask |= 1u << (GEQ_STAGES - 1u); }
  p->mask = mask;
}
static inline void geq_reset(geq_state *s) { memset(s, 0, sizeof *s); }

/* one channel, in place; stage by stage over the block (state in registers) */
static inline void geq_process(const geq_params *p, geq_state *s, float *x, unsigned n) {
  uint32_t mask = p->mask, fresh = mask & ~s->mask;
  for (unsigned i = 0; i < GEQ_STAGES; i++) if (fresh & (1u << i)) s->z1[i] = s->z2[i] = 0.0f;
  s->mask = mask;
  for (unsigned i = 0; i < GEQ_STAGES; i++) {
    if (!(mask & (1u << i))) continue;
    const geq_bq q = p->q[i];
    float z1 = s->z1[i], z2 = s->z2[i];
    for (unsigned k = 0; k < n; k++) {
      float y = q.b0 * x[k] + z1;
      z1 = q.b1 * x[k] - q.a1 * y + z2;
      z2 = q.b2 * x[k] - q.a2 * y;
      x[k] = y;
    }
    s->z1[i] = z1; s->z2[i] = z2;
  }
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
