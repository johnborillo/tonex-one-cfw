/* Deterministic math for the effects (2026-12-01): no libm in any effect, because x86 glibc and
 * the pedal's newlib may round expf/powf/logf differently, and the effects must give the same bits
 * everywhere (tools/qemu_a2/fx_cost.py). Plain float operations only. */
#ifndef TONEX_FX_MATH_H
#define TONEX_FX_MATH_H
#include <stdint.h>
#include <string.h>
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")   /* no implicit FMA fusion: same bits on x86, M7, any -O */
#endif
/* Coefficients: least-squares polynomial fits on 4000 Chebyshev nodes over [0, 1] with the value
 * at 0 pinned (numpy.polyfit; float32 Horner evaluation checked against float64 math):
 * log2(1+t) degree 7, max error 1.4e-6 (0.00001 dB); 2^f degree 6, relative error 1.1e-7. */

/* log2(x) for x > 0: exponent bits + polynomial on the mantissa in [1, 2). */
static inline float fx_log2(float x) {
  uint32_t b; memcpy(&b, &x, 4);
  float e = (float)((int32_t)((b >> 23) & 0xFFu) - 127);
  b = (b & 0x007FFFFFu) | 0x3F800000u;
  float m; memcpy(&m, &b, 4);
  float t = m - 1.0f;
  float p = 2.0490341385e-02f;
  p = p * t + -9.6066234131e-02f;
  p = p * t + 2.1558851362e-01f;
  p = p * t + -3.3924776178e-01f;
  p = p * t + 4.7770592749e-01f;
  p = p * t + -7.2116273378e-01f;
  p = p * t + 1.4426932570e+00f;
  p = p * t;                                            /* log2(1 + t), exactly 0 at t = 0 */
  return p + e;
}
/* 2^x for |x| < 126; exactly 1 at x = 0. */
static inline float fx_exp2(float x) {
  if (x < -126.0f) return 0.0f;
  float fl = (float)(int32_t)x; if (fl > x) fl -= 1.0f;   /* floor without libm */
  float f = x - fl;                                     /* f in [0, 1) */
  float p = 2.0829192846e-04f;
  p = p * f + 1.2689352130e-03f;
  p = p * f + 9.6524406564e-03f;
  p = p * f + 5.5495936144e-02f;
  p = p * f + 2.4022721506e-01f;
  p = p * f + 6.9314717065e-01f;
  p = p * f + 1.0f;
  uint32_t b; memcpy(&b, &p, 4);
  b += (uint32_t)((int32_t)fl) << 23;
  memcpy(&p, &b, 4);
  return p;
}
#define FX_DB_TO_LOG2 0.166096405f                     /* log2(10) / 20 */
#define FX_LOG2_TO_DB 6.02059991f                      /* 20 / log2(10) */

#define FX_LOG2E 1.44269504f
static inline float fx_db_to_lin(float db) { return fx_exp2(FX_DB_TO_LOG2 * db); }
static inline float fx_expf(float x) { return fx_exp2(FX_LOG2E * x); }   /* e^x */
/* one-pole smoothing coefficient for a time constant in ms */
static inline float fx_coef(float ms, float fs) { return ms <= 0.0f ? 1.0f : 1.0f - fx_expf(-1000.0f / (ms * fs)); }
/* sin and cos of w in [0, pi] (filter design, 2026-12-02): Taylor series around 0 (w <= pi/2) or
 * around pi (w > pi/2: sin(w) = sin(pi - w), cos(w) = -cos(pi - w)); |x| <= pi/2 after that, where
 * the series below are good to 6e-8 (sin, to x^11) and 7e-9 (cos, to x^12). */
#define FX_PI 3.14159265358979f
static inline void fx_sincos(float w, float *s, float *c) {
  float sign = 1.0f;
  if (w > 0.5f * FX_PI) { w = FX_PI - w; sign = -1.0f; }
  float x2 = w * w;
  float ps = -2.5052108385e-08f;                        /* -1/11! */
  ps = ps * x2 + 2.7557319224e-06f;
  ps = ps * x2 + -1.9841269841e-04f;
  ps = ps * x2 + 8.3333333333e-03f;
  ps = ps * x2 + -1.6666666667e-01f;
  ps = ps * x2 + 1.0f;
  float pc = 2.0876756988e-09f;                         /* 1/12! */
  pc = pc * x2 + -2.7557319224e-07f;
  pc = pc * x2 + 2.4801587302e-05f;
  pc = pc * x2 + -1.3888888889e-03f;
  pc = pc * x2 + 4.1666666667e-02f;
  pc = pc * x2 + -0.5f;
  pc = pc * x2 + 1.0f;
  *s = ps * w;
  *c = sign * pc;
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
