/* Spectrum analyser for the editor's EQ view (2026-12-03). Not in the audio path: the block
 * processor only copies two taps (before and after the EQ) into rings (spx_feed), and the
 * analysis runs in thread mode when the editor asks for a frame (!sSP1), so audio is untouched
 * and the PendSV cost is one 32-sample copy per tap while the view is open (none otherwise).
 *
 * One frame = 120 bins at 1/12 octave, 20 Hz * 2^(i/12) (20 Hz .. 19 kHz), per tap, in dBFS
 * (0 dB = a full-scale sine), 0.5 dB steps: byte = 2 * (dB + 120), clamped to 0..255.
 *   below 1.5 kHz: the newest 4096 + 22 samples, low-passed (23-tap Hamming FIR, 6 kHz, -49 dB
 *                  from 10.5 kHz: aliases reaching the bins used stay below that) and decimated
 *                  by 4, then a 1024-point FFT: 11.7 Hz resolution;
 *   from 1.5 kHz:  the newest 1024 samples, 1024-point FFT: 46.9 Hz resolution.
 * Hann window, mean removed. Both taps go through one complex FFT (a + i b) and are separated
 * afterwards. A bin covering several FFT bins shows the largest (a sine reads its level
 * whatever the bin width); a bin narrower than the FFT spacing shows the nearest FFT bin.
 * Plain float math (fx_math.h, no libm, fp-contract off): the same bytes on x86 and the M7. */
#ifndef TONEX_SPECTRUM_H
#define TONEX_SPECTRUM_H
#include <stdint.h>
#include <string.h>
#include "fx_math.h"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif

#define SPX_N 1024u                   /* FFT size */
#define SPX_LOG2N 10u
#define SPX_DEC 4u                    /* low band decimation */
#define SPX_TAPS 23u                  /* decimation FIR */
#define SPX_RING 8192u                /* samples per tap ring (power of two) */
#define SPX_SPAN (SPX_N * SPX_DEC + SPX_TAPS - 1u)   /* samples one frame reads: 4118 */
#define SPX_BINS 120u
#define SPX_SPLIT_HZ 1500.0f
#define SPX_FS 48000.0f

typedef struct { float re[SPX_N], im[SPX_N]; } spx_work;   /* 8 KB */

static const float spx_fir[SPX_TAPS] = {
  1.632084518e-03f, 3.130283023e-03f, 3.815580404e-03f, 0.0f, -1.118560792e-02f, -2.510021839e-02f,
  -2.717466862e-02f, 0.0f, 6.292770685e-02f, 1.470954124e-01f, 2.202301073e-01f, 2.492586407e-01f,
  2.202301073e-01f, 1.470954124e-01f, 6.292770685e-02f, 0.0f, -2.717466862e-02f, -2.510021839e-02f,
  -1.118560792e-02f, 0.0f, 3.815580404e-03f, 3.130283023e-03f, 1.632084518e-03f};

/* cos and sin of 2 pi k / n for 0 <= k <= n/2 */
static inline void spx_cs(unsigned k, unsigned n, float *c, float *s) {
  fx_sincos(2.0f * FX_PI * (float)k / (float)n, s, c);
}

/* in-place radix-2 complex FFT (forward, unscaled), split re/im arrays of SPX_N */
static inline void spx_fft(float *re, float *im) {
  for (unsigned i = 1, j = 0; i < SPX_N; i++) {           /* bit reversal */
    unsigned bit = SPX_N >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j |= bit;
    if (i < j) { float t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
  }
  for (unsigned half = 1; half < SPX_N; half <<= 1) {
    for (unsigned k = 0; k < half; k++) {
      float wr, wi; spx_cs(k, 2u * half, &wr, &wi); wi = -wi;   /* e^(-i 2 pi k / (2 half)) */
      for (unsigned g = k; g < SPX_N; g += 2u * half) {
        const unsigned h = g + half;
        const float tr = re[h] * wr - im[h] * wi, ti = re[h] * wi + im[h] * wr;
        re[h] = re[g] - tr; im[h] = im[g] - ti;
        re[g] = re[g] + tr; im[g] = im[g] + ti;
      }
    }
  }
}

/* Hann window and mean removal on both halves (a in re, b in im) */
static inline void spx_window(spx_work *w) {
  float ma = 0.0f, mb = 0.0f;
  for (unsigned n = 0; n < SPX_N; n++) { ma += w->re[n]; mb += w->im[n]; }
  ma *= 1.0f / (float)SPX_N; mb *= 1.0f / (float)SPX_N;
  for (unsigned n = 0; n <= SPX_N / 2u; n++) {
    float c, s; spx_cs(n, SPX_N, &c, &s);
    const float h = 0.5f - 0.5f * c;
    w->re[n] = (w->re[n] - ma) * h; w->im[n] = (w->im[n] - mb) * h;
    if (n && n < SPX_N / 2u) {
      const unsigned m = SPX_N - n;
      w->re[m] = (w->re[m] - ma) * h; w->im[m] = (w->im[m] - mb) * h;
    }
  }
}

/* after spx_fft of (a + i b): power of a and b at bin k (0 < k < N/2), scaled so that a sine of
 * amplitude A has A^2 at its peak bin (Hann coherent gain 1/2: |X| = A N / 4) */
static inline void spx_power(const spx_work *w, unsigned k, float *pa, float *pb) {
  const unsigned m = SPX_N - k;
  const float ar = w->re[k] + w->re[m], ai = w->im[k] - w->im[m];   /* 2 A_k */
  const float br = w->im[k] + w->im[m], bi = w->re[m] - w->re[k];   /* 2 B_k */
  const float s = 4.0f / ((float)SPX_N * (float)SPX_N);             /* (4/N)^2 / 4 */
  *pa = (ar * ar + ai * ai) * s; *pb = (br * br + bi * bi) * s;
}

static inline uint8_t spx_byte(float p) {
  if (!(p > 1e-12f)) return 0;                                 /* -120 dB and below, or NaN */
  const float db = 3.01029996f * fx_log2(p);                   /* 10 log10 */
  float q = 2.0f * (db + 120.0f) + 0.5f;
  if (q < 0.0f) q = 0.0f;
  if (q > 255.0f) q = 255.0f;
  return (uint8_t)q;
}

/* fill bins [i0, i1) from the power spectrum in w, FFT bin width df Hz */
static inline void spx_bins(const spx_work *w, float df, unsigned i0, unsigned i1, uint8_t *a, uint8_t *b) {
  for (unsigned i = i0; i < i1; i++) {
    const float f = 20.0f * fx_exp2((float)i * (1.0f / 12.0f));
    const float lo = f * 0.97153194f, hi = f * 1.02930224f;   /* 2^(-1/24), 2^(1/24) */
    unsigned k0 = (unsigned)(lo / df) + 1u, k1 = (unsigned)(hi / df);
    if (k1 > SPX_N / 2u - 1u) k1 = SPX_N / 2u - 1u;
    if (k0 > k1) {                                             /* no FFT bin inside: the nearest one */
      k0 = (unsigned)(f / df + 0.5f);
      if (k0 < 1u) k0 = 1u;
      k1 = k0;
    }
    float pa = 0.0f, pb = 0.0f;                                /* the largest FFT bin inside */
    for (unsigned k = k0; k <= k1; k++) {
      float qa, qb; spx_power(w, k, &qa, &qb);
      if (qa > pa) pa = qa;
      if (qb > pb) pb = qb;
    }
    a[i] = spx_byte(pa); b[i] = spx_byte(pb);
  }
}

/* One frame from two rings of SPX_RING samples; `end` = ring position one past the newest
 * sample (any uint32, wraps). The caller makes sure SPX_SPAN samples have been written. */
static inline void spx_analyse(const float *ra, const float *rb, uint32_t end, spx_work *w,
                               uint8_t a[SPX_BINS], uint8_t b[SPX_BINS]) {
  const uint32_t mask = SPX_RING - 1u;
  unsigned split = 0;
  while (split < SPX_BINS && 20.0f * fx_exp2((float)split * (1.0f / 12.0f)) < SPX_SPLIT_HZ) split++;
  /* low band: FIR + decimate by 4 */
  uint32_t p = end - SPX_SPAN;
  for (unsigned n = 0; n < SPX_N; n++, p += SPX_DEC) {
    float sa = 0.0f, sb = 0.0f;
    for (unsigned t = 0; t < SPX_TAPS; t++) {
      const uint32_t q = (p + t) & mask;
      sa += spx_fir[t] * ra[q]; sb += spx_fir[t] * rb[q];
    }
    w->re[n] = sa; w->im[n] = sb;
  }
  spx_window(w); spx_fft(w->re, w->im);
  spx_bins(w, SPX_FS / (float)SPX_DEC / (float)SPX_N, 0, split, a, b);
  /* high band: the newest SPX_N samples at full rate */
  p = end - SPX_N;
  for (unsigned n = 0; n < SPX_N; n++, p++) { w->re[n] = ra[p & mask]; w->im[n] = rb[p & mask]; }
  spx_window(w); spx_fft(w->re, w->im);
  spx_bins(w, SPX_FS / (float)SPX_N, split, SPX_BINS, a, b);
}

#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
