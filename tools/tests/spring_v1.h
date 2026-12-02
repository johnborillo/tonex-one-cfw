/* Frozen original spring for baseline auditions and regression checks. */
/* Spring reverb (2026-12-01): our own implementation of the published idea (Valimaki, Parker & Abel,
 * "Parametric spring reverberation effect", JAES 2010): a spring disperses sound, so high and low
 * frequencies arrive at different times -> the characteristic "boing"/drip chirps. Modelled as a
 * cascade of stretched first-order allpass filters H(z) = (a + z^-K) / (1 + a z^-K) inside a feedback
 * loop with a transit delay, a tone lowpass and the decay gain. Two springs of different lengths give
 * the left and right channels (stereo even from one amp); a gentle highpass on the output (springs
 * have little deep bass). Dry untouched, wet added; wet = 0 -> nothing runs (bit-identical dry path).
 * Determinism (same bits on x86 / Cortex-M7, any -O): no libm (fx_math.h), implicit FMA fusion off.
 * Tests: tools/tests/test_spring.py (float64 reference, RT60, dispersion, stereo, stability, bypass),
 * QEMU: tools/qemu_a2/fx_cost.py spring.
 */
#ifndef TONEX_SPRING_V1_H
#define TONEX_SPRING_V1_H
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "fx_math.h"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif

#define SP_STAGES 16                     /* allpass stages per spring (16 at a = -0.72: same 8 ms chirp as 24 at -0.62, 1/3 less CPU) */
#define SP_K 3                           /* stretch: each stage delays by z^-K */
#define SP_A (-0.72f)                    /* allpass coefficient (dispersion strength) */
static const uint16_t sp_len[2] = {1597, 1871};   /* transit delays ~33 / 39 ms at 48 kHz (prime) */
#define SP_LEN_MAX 1871u

typedef struct {
  float wet;                             /* linear wet gain; 0 = off */
  float g[2];                            /* loop gain per spring (decay) */
  float lp;                              /* tone: one-pole lowpass pole in the loop */
} sp_params;
typedef struct {
  float h[2][SP_K][SP_STAGES][2];        /* allpass histories: [spring][position][stage]{x, y}, walked in order */
  float line[2][SP_LEN_MAX];
  float lps[2], hp_x[2], hp_y[2];
  uint16_t w[2];
  uint8_t k;                             /* shared position in the K-long histories */
} sp_state;

static inline void sp_reset(sp_state *s) { memset(s, 0, sizeof *s); }

/* decay_s 0.2..10 (RT60), tone_hz 1-20 kHz (>= fs/2.2: no lowpass), wet_db (<= -60 = off) */
static inline void sp_set(sp_params *p, float decay_s, float tone_hz, float wet_db, float fs) {
  if (decay_s < 0.2f) decay_s = 0.2f; else if (decay_s > 10.0f) decay_s = 10.0f;
  for (unsigned c = 0; c < 2; c++) {
    float loop = (float)sp_len[c] + (float)(SP_STAGES * SP_K);   /* ~ samples per round trip */
    p->g[c] = fx_expf(-6.90775528f * loop / (decay_s * fs));
  }
  p->lp = tone_hz >= fs / 2.2f ? 0.0f : fx_expf(-6.28318531f * tone_hz / fs);
  p->wet = wet_db <= -60.0f ? 0.0f : fx_db_to_lin(wet_db);
}

/* In place: l[k] += wet * springL, r[k] += wet * springR. */
static inline void sp_process(const sp_params *p, sp_state *s, float *l, float *r, unsigned n) {
  if (!(p->wet > 0.0f)) return;                          /* off (no float ==: firmware -Wfloat-equal) */
  const float lp = p->lp, unlp = 1.0f - p->lp, hp = 0.995f;   /* output highpass ~38 Hz */
  unsigned k = s->k;
  for (unsigned f = 0; f < n; f++) {
    const float x = 0.5f * (l[f] + r[f]);
    float out[2];
    for (unsigned c = 0; c < 2; c++) {
      unsigned w = s->w[c];
      float fb = s->line[c][w];                          /* transit delay output */
      float t = lp * s->lps[c];                          /* tone: lps = unlp * fb + lp * lps */
      s->lps[c] = unlp * fb + t;
      float v = x + p->g[c] * s->lps[c];                 /* input + decaying feedback */
      float *hp_ = &s->h[c][k][0][0];
      for (unsigned i = 0; i < SP_STAGES; i++, hp_ += 2) {   /* dispersion: y = xK + a (v - yK) */
        float d = v - hp_[1];
        float y = hp_[0] + SP_A * d;
        hp_[0] = v; hp_[1] = y;
        v = y;
      }
      s->line[c][w] = v;
      s->w[c] = (uint16_t)(w + 1u == sp_len[c] ? 0u : w + 1u);
      float hy = hp * s->hp_y[c];                        /* output DC/low cut: y = hp*y1 + x - x1 */
      float h = (fb - s->hp_x[c]) + hy;
      s->hp_x[c] = fb; s->hp_y[c] = h;
      out[c] = h;
    }
    k = k + 1u == SP_K ? 0u : k + 1u;
    l[f] += p->wet * out[0];
    r[f] += p->wet * out[1];
  }
  s->k = (uint8_t)k;
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
