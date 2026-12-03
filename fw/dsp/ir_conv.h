/* Cab IR convolution (2026-12-02, docs/EFFECTS.md): uniformly partitioned overlap-save FFT
 * convolution with partition = block = 32 frames (real FFT size 64), so no added latency.
 * Up to 1024 taps (32 partitions, 21.3 ms at 48 kHz). Our own radix-2 FFT (no CMSIS-DSP, no GPL):
 * a 32-point complex FFT packs the 64 real samples (even + i odd) and a split step gives the 33
 * bins 0..32. Plain float operations in a fixed order with fp-contract off: x86 and the Cortex-M7
 * give the same bits (tools/qemu_a2/fx_cost.py). Twiddles: float32 of cos/sin (generated once in
 * double precision, listed below; no libm at run time).
 *
 * Per channel: the filter (IR spectra, 32 x 33 complex, 8.4 KB) and the state (spectra of the last
 * 32 input blocks + the previous block, 8.6 KB). Spectra are built in thread mode (irc_set). Per
 * block: one forward FFT, a multiply-accumulate over the IR's partitions, one inverse FFT.
 * Reference: a direct FIR (tools/tests/test_ir_conv.py, float64) agrees to better than -100 dB. */
#ifndef TONEX_IR_CONV_H
#define TONEX_IR_CONV_H
#include <stdint.h>
#include <string.h>
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif

#define IRC_N 32u                       /* partition = block frames */
#define IRC_BINS 33u                    /* real FFT 64: bins 0..32 */
#define IRC_PARTS 32u
#define IRC_TAPS (IRC_N * IRC_PARTS)    /* 1024 */

/* Layout: per bin, the partitions side by side as (re, im) pairs, so one bin's multiply-accumulate
 * over all partitions is a contiguous complex dot product (accumulators stay in registers). The
 * input history is a ring in the same layout, newest at `pos`, older at pos+1, pos+2, ... (mod 32). */
typedef struct { float h[IRC_BINS][IRC_PARTS][2]; uint32_t parts; } irc_filter;
typedef struct { float x[IRC_BINS][IRC_PARTS][2]; float prev[IRC_N]; uint32_t pos; } irc_state;

/* e^(-2 pi i k / 32), k = 0..15, and e^(-2 pi i k / 64), k = 0..32, as (re, im) pairs */
static const float irc_w32[32] = {
  1.000000000e+00f, 0.0f, 9.807852507e-01f, -1.950903237e-01f, 9.238795042e-01f, -3.826834261e-01f,
  8.314695954e-01f, -5.555702448e-01f, 7.071067691e-01f, -7.071067691e-01f, 5.555702448e-01f, -8.314695954e-01f,
  3.826834261e-01f, -9.238795042e-01f, 1.950903237e-01f, -9.807852507e-01f, 0.0f, -1.000000000e+00f,
  -1.950903237e-01f, -9.807852507e-01f, -3.826834261e-01f, -9.238795042e-01f, -5.555702448e-01f, -8.314695954e-01f,
  -7.071067691e-01f, -7.071067691e-01f, -8.314695954e-01f, -5.555702448e-01f, -9.238795042e-01f, -3.826834261e-01f,
  -9.807852507e-01f, -1.950903237e-01f
};
static const float irc_w64[66] = {
  1.000000000e+00f, 0.0f, 9.951847196e-01f, -9.801714122e-02f, 9.807852507e-01f, -1.950903237e-01f,
  9.569403529e-01f, -2.902846634e-01f, 9.238795042e-01f, -3.826834261e-01f, 8.819212914e-01f, -4.713967443e-01f,
  8.314695954e-01f, -5.555702448e-01f, 7.730104327e-01f, -6.343932748e-01f, 7.071067691e-01f, -7.071067691e-01f,
  6.343932748e-01f, -7.730104327e-01f, 5.555702448e-01f, -8.314695954e-01f, 4.713967443e-01f, -8.819212914e-01f,
  3.826834261e-01f, -9.238795042e-01f, 2.902846634e-01f, -9.569403529e-01f, 1.950903237e-01f, -9.807852507e-01f,
  9.801714122e-02f, -9.951847196e-01f, 0.0f, -1.000000000e+00f, -9.801714122e-02f, -9.951847196e-01f,
  -1.950903237e-01f, -9.807852507e-01f, -2.902846634e-01f, -9.569403529e-01f, -3.826834261e-01f, -9.238795042e-01f,
  -4.713967443e-01f, -8.819212914e-01f, -5.555702448e-01f, -8.314695954e-01f, -6.343932748e-01f, -7.730104327e-01f,
  -7.071067691e-01f, -7.071067691e-01f, -7.730104327e-01f, -6.343932748e-01f, -8.314695954e-01f, -5.555702448e-01f,
  -8.819212914e-01f, -4.713967443e-01f, -9.238795042e-01f, -3.826834261e-01f, -9.569403529e-01f, -2.902846634e-01f,
  -9.807852507e-01f, -1.950903237e-01f, -9.951847196e-01f, -9.801714122e-02f, -1.000000000e+00f, 0.0f
};
static const uint8_t irc_rev32[32] = {0, 16, 8, 24, 4, 20, 12, 28, 2, 18, 10, 26, 6, 22, 14, 30,
                                      1, 17, 9, 25, 5, 21, 13, 29, 3, 19, 11, 27, 7, 23, 15, 31};

/* 32-point complex FFT in place on interleaved (re, im) data that is already in bit-reversed
 * order; inv = conjugate twiddles, no 1/N. Stages 1-2 need no multiplies (twiddles 1 and -i). */
static inline __attribute__((always_inline)) void irc_fft32_br(float *z, const int inv) {
  for (unsigned i = 0; i < 64u; i += 4u) {
    const float ar = z[i], ai = z[i + 1u], br = z[i + 2u], bi = z[i + 3u];
    z[i] = ar + br; z[i + 1u] = ai + bi; z[i + 2u] = ar - br; z[i + 3u] = ai - bi;
  }
  for (unsigned i = 0; i < 64u; i += 8u) {
    float ar = z[i], ai = z[i + 1u], br = z[i + 4u], bi = z[i + 5u];
    z[i] = ar + br; z[i + 1u] = ai + bi; z[i + 4u] = ar - br; z[i + 5u] = ai - bi;
    ar = z[i + 2u]; ai = z[i + 3u]; br = z[i + 6u]; bi = z[i + 7u];
    const float tr = inv ? -bi : bi, ti = inv ? br : -br;                  /* b * (-i), or b * i */
    z[i + 2u] = ar + tr; z[i + 3u] = ai + ti; z[i + 6u] = ar - tr; z[i + 7u] = ai - ti;
  }
  for (unsigned half = 4u, step = 8u; half < 32u; half <<= 1, step >>= 1)
    for (unsigned g = 0; g < 32u; g += 2u * half) {
      float *a = z + 2u * g, *b = a + 2u * half;
      const float *w = irc_w32;
      for (unsigned k = 0; k < half; k++, a += 2, b += 2, w += step) {
        const float wr = w[0], wi = inv ? -w[1] : w[1], ar = a[0], ai = a[1], br = b[0], bi = b[1];
        const float tr = br * wr - bi * wi, ti = br * wi + bi * wr;
        b[0] = ar - tr; b[1] = ai - ti; a[0] = ar + tr; a[1] = ai + ti;
      }
    }
}
/* real FFT of 64 samples -> bins 0..32 (unscaled) */
static inline void irc_rfft64(const float x[64], float Xr[IRC_BINS], float Xi[IRC_BINS]) {
  float z[64];
  for (unsigned n = 0; n < 32u; n++) { const unsigned r = 2u * irc_rev32[n]; z[r] = x[2u * n]; z[r + 1u] = x[2u * n + 1u]; }
  irc_fft32_br(z, 0);
  /* E = (Z[k] + conj Z[32-k]) / 2 (even samples), O = (Z[k] - conj Z[32-k]) / 2i (odd samples):
   * X[k] = E + W^k O and X[32-k] = conj(E - W^k O), one pass for both (k = 0..16) */
  for (unsigned k = 0; k <= 16u; k++) {
    const unsigned a = 2u * k, b = 2u * ((32u - k) & 31u);
    const float er = 0.5f * (z[a] + z[b]), ei = 0.5f * (z[a + 1u] - z[b + 1u]);
    const float orr = 0.5f * (z[a + 1u] + z[b + 1u]), oi = 0.5f * (z[b] - z[a]);
    const float wr = irc_w64[2u * k], wi = irc_w64[2u * k + 1u];
    const float tr = wr * orr - wi * oi, ti = wr * oi + wi * orr;
    Xr[k] = er + tr; Xi[k] = ei + ti;
    Xr[32u - k] = er - tr; Xi[32u - k] = ti - ei;
  }
}
/* inverse of irc_rfft64, times 32: x = 32 * IFFT64(X) */
static inline void irc_irfft64(const float Xr[IRC_BINS], const float Xi[IRC_BINS], float x[64]) {
  /* E = (X[k] + conj X[32-k]) / 2, O = (X[k] - conj X[32-k]) / 2 * W^-k: Z[k] = E + i O and
   * Z[32-k] = conj(E) + i conj(O), one pass for both; written in bit-reversed order */
  for (unsigned k = 0; k <= 16u; k++) {
    const float cr = Xr[32u - k], ci = -Xi[32u - k];                           /* conj(X[32-k]) */
    const float er = 0.5f * (Xr[k] + cr), ei = 0.5f * (Xi[k] + ci);
    const float dr = 0.5f * (Xr[k] - cr), di = 0.5f * (Xi[k] - ci);
    const float wr = irc_w64[2u * k], wi = -irc_w64[2u * k + 1u];              /* W^-k */
    const float orr = dr * wr - di * wi, oi = dr * wi + di * wr;
    const unsigned r = 2u * irc_rev32[k];
    x[r] = er - oi; x[r + 1u] = ei + orr;
    if (k && k < 16u) { const unsigned q = 2u * irc_rev32[32u - k]; x[q] = er + oi; x[q + 1u] = orr - ei; }
  }
  irc_fft32_br(x, 1);                                                          /* (re, im) = (even, odd) samples */
}

/* Thread mode: IR spectra from `taps` samples (<= 1024; the rest is zero). Scaled by 1/32 so the
 * block's inverse FFT needs no scaling (exact: a power of two). */
static inline void irc_set(irc_filter *f, const float *h, unsigned taps) {
  if (taps > IRC_TAPS) taps = IRC_TAPS;
  memset(f, 0, sizeof *f);
  f->parts = (taps + IRC_N - 1u) / IRC_N;
  for (unsigned p = 0; p < f->parts; p++) {
    float x[64] = {0}, re[IRC_BINS], im[IRC_BINS];
    for (unsigned n = 0; n < IRC_N && p * IRC_N + n < taps; n++) x[n] = h[p * IRC_N + n] * 0.03125f;
    irc_rfft64(x, re, im);
    for (unsigned k = 0; k < IRC_BINS; k++) { f->h[k][p][0] = re[k]; f->h[k][p][1] = im[k]; }
  }
}
/* Complex multiply-accumulate of n (re, im) pairs into four partial sums keyed to the ring slot
 * (slot & 3), so the chains overlap on the M7 and the lanes stay the same across the ring's wrap.
 * `lane` = the first slot & 3. The per-lane order is fixed: it is the reference order. */
typedef struct { float r0, r1, r2, r3, i0, i1, i2, i3; } irc_acc;
#define IRC_STEP(R, I) do { R = R + x[0] * h[0]; R = R - x[1] * h[1]; I = I + x[0] * h[1]; I = I + x[1] * h[0]; \
                            x += 2; h += 2; } while (0)
static inline __attribute__((always_inline)) void irc_seg(irc_acc *a, const float *x, const float *h, unsigned n, unsigned lane) {
  float r0 = a->r0, r1 = a->r1, r2 = a->r2, r3 = a->r3, i0 = a->i0, i1 = a->i1, i2 = a->i2, i3 = a->i3;
  if (lane == 1u && n) { IRC_STEP(r1, i1); n--; lane = 2u; }
  if (lane == 2u && n) { IRC_STEP(r2, i2); n--; lane = 3u; }
  if (lane == 3u && n) { IRC_STEP(r3, i3); n--; }
  for (; n >= 4u; n -= 4u) { IRC_STEP(r0, i0); IRC_STEP(r1, i1); IRC_STEP(r2, i2); IRC_STEP(r3, i3); }
  if (n) { IRC_STEP(r0, i0); n--; }
  if (n) { IRC_STEP(r1, i1); n--; }
  if (n) { IRC_STEP(r2, i2); }
  a->r0 = r0; a->r1 = r1; a->r2 = r2; a->r3 = r3; a->i0 = i0; a->i1 = i1; a->i2 = i2; a->i3 = i3;
}
static inline void irc_reset(irc_state *s) { memset(s, 0, sizeof *s); }

/* One 32-frame block: out = dry * in + wet * (in convolved with the IR). in and out may alias. */
static inline void irc_process(const irc_filter *f, irc_state *s, const float *in, float *out, float wet, float dry) {
  float x[64], yr[IRC_BINS], yi[IRC_BINS];
  memcpy(x, s->prev, sizeof s->prev);
  memcpy(x + IRC_N, in, IRC_N * sizeof *in);
  memcpy(s->prev, in, sizeof s->prev);
  const unsigned pos = (s->pos - 1u) & (IRC_PARTS - 1u);       /* newest first: older at pos+1, ... */
  s->pos = pos;
  irc_rfft64(x, yr, yi);
  const unsigned parts = f->parts, run = parts < IRC_PARTS - pos ? parts : IRC_PARTS - pos;
  for (unsigned k = 0; k < IRC_BINS; k++) {
    s->x[k][pos][0] = yr[k]; s->x[k][pos][1] = yi[k];
    irc_acc a = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f};
    irc_seg(&a, s->x[k][pos], f->h[k][0], run, pos & 3u);             /* partitions 0 .. run-1 */
    irc_seg(&a, s->x[k][0], f->h[k][run], parts - run, 0u);           /* the rest, after the wrap */
    yr[k] = (a.r0 + a.r1) + (a.r2 + a.r3);
    yi[k] = (a.i0 + a.i1) + (a.i2 + a.i3);
  }
  irc_irfft64(yr, yi, x);
  for (unsigned n = 0; n < IRC_N; n++) out[n] = dry * s->prev[n] + wet * x[IRC_N + n];   /* prev = this block's input */
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
