/* Allocation-free NAM "A2" WaveNet kernel (single layer array, 23 layers).
 * Layer order/equations follow NeuralAmpModelerCore NAM/wavenet/a2_fast.cpp and
 * the generic WaveNet (MIT; see NOTICE.md). Only the exact A2 shape is supported
 * (validated by tools/prepare_a2_model.py); this is not a general WaveNet loader.
 *
 * Per block of n <= NAM_A2_BLOCK frames:
 *   layer_in = rechannel * x
 *   for each layer: z = conv_dilated(layer_in history) + conv_b + mixin * x
 *                   a = LeakyReLU(z, 0.01); head_sum += a
 *                   layer_in += l1x1 * a + l1x1_b
 *   y = (head_conv16(head_sum history) + head_b) * head_scale
 *
 * Weight layout (exporter output, same count as upstream):
 *   rechannel[C]; per layer: conv[K][C_out][C_in], conv_b[C], mixin[C],
 *   l1x1[C_out][C_in], l1x1_b[C]; head[16][C], head_b, head_scale.
 * History rings hold exactly lookback + NAM_A2_BLOCK columns per layer; tap reads
 * are split at the wrap point (no per-sample modulo, no mirror copies).
 */
#ifndef TONEX_NAM_A2_H
#define TONEX_NAM_A2_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifndef NAM_A2_C
#define NAM_A2_C 3                      /* 3 = A2-Lite, 8 = A2-Full */
#endif
/* The firmware is built for size (-Os), which leaves these small fixed-size loops
 * rolled (a compare/branch per multiply-add). Optimize the kernel for speed. */
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("O3")
#endif
#define NAM_A2_LAYERS 23
#define NAM_A2_HEAD_K 16
#define NAM_A2_BLOCK 32u
#define NAM_A2_SLOPE 0.01f

static const uint8_t nam_a2_kernel[NAM_A2_LAYERS] = {6,6,6,6,6,6,6,6,6,6,6,6,6,6,15,15,6,6,6,6,6,6,6};
static const uint16_t nam_a2_dilation[NAM_A2_LAYERS] = {1,3,7,17,41,101,239,1,3,7,17,41,101,239,1,13,1,3,7,17,41,101,239};
/* sum of (K-1)*D over all layers = 6331 */
#define NAM_A2_LOOKBACK_TOTAL 6331u
#define NAM_A2_RING_COLS (NAM_A2_LOOKBACK_TOTAL + NAM_A2_LAYERS * NAM_A2_BLOCK)
#define NAM_A2_HEAD_COLS (NAM_A2_HEAD_K - 1u + NAM_A2_BLOCK)
#define NAM_A2_WEIGHTS (NAM_A2_C + 156u * NAM_A2_C * NAM_A2_C + NAM_A2_LAYERS * (3u * NAM_A2_C + NAM_A2_C * NAM_A2_C) \
                        + NAM_A2_HEAD_K * NAM_A2_C + 2u)
/* Samples of zero input after which a reset model reaches its silence steady state. */
#define NAM_A2_PREWARM (1u + NAM_A2_LOOKBACK_TOTAL + NAM_A2_HEAD_K - 1u)

typedef struct {
  const float *weights;   /* NAM_A2_WEIGHTS floats, exporter layout */
  unsigned sample_rate;
} nam_a2_model;

typedef struct {
  float ring[NAM_A2_RING_COLS * NAM_A2_C];      /* all layer histories, column = C floats */
  float head_ring[NAM_A2_HEAD_COLS * NAM_A2_C];
  uint16_t wp[NAM_A2_LAYERS];                   /* next write column within each ring */
  uint16_t head_wp;
  /* per-block working buffers (kept here, not on the stack: 3 KB at C=8) */
  float layer_in[NAM_A2_BLOCK][NAM_A2_C], head_sum[NAM_A2_BLOCK][NAM_A2_C], z[NAM_A2_BLOCK][NAM_A2_C];
} nam_a2_state;

static inline void nam_a2_reset(nam_a2_state *s) {
  memset(s, 0, sizeof *s);                      /* zero histories, like upstream without prewarm */
}

static inline void nam_a2_copy(float *restrict dst, const float *restrict src, unsigned count) {
  for (unsigned q = 0; q < count; q++) dst[q] = src[q];   /* newlib-nano memcpy is byte-oriented */
}

/* Write n columns (C floats each) into a ring of `cols` columns at *wp, wrapping. */
static inline void nam_a2_ring_write(float *ring, unsigned cols, uint16_t *wp, const float *src, unsigned n) {
  unsigned p = *wp, first = cols - p < n ? cols - p : n;
  nam_a2_copy(ring + (size_t)p * NAM_A2_C, src, first * NAM_A2_C);
  if (first < n) nam_a2_copy(ring, src + (size_t)first * NAM_A2_C, (n - first) * NAM_A2_C);
  p += n; if (p >= cols) p -= cols;
  *wp = (uint16_t)p;
}

/* z[f][i] += sum_j w[i][j] * src_f[j] for len consecutive frames. The tap's weights
 * are copied to locals so they stay in registers across the frame loop (C=3). */
static inline void nam_a2_tap(float (*restrict z)[NAM_A2_C], const float *restrict w,
                              const float *restrict src, unsigned len) {
  float wl[NAM_A2_C * NAM_A2_C];
  for (unsigned q = 0; q < NAM_A2_C * NAM_A2_C; q++) wl[q] = w[q];
  for (unsigned f = 0; f < len; f++, src += NAM_A2_C) {
    float x[NAM_A2_C];
    for (unsigned j = 0; j < NAM_A2_C; j++) x[j] = src[j];
    for (unsigned i = 0; i < NAM_A2_C; i++) {
      float acc = z[f][i];
      for (unsigned j = 0; j < NAM_A2_C; j++) acc += wl[i * NAM_A2_C + j] * x[j];
      z[f][i] = acc;
    }
  }
}

static inline void nam_a2_block(const nam_a2_model *m, nam_a2_state *s, const float *x, float *y, unsigned n) {
  float (*layer_in)[NAM_A2_C] = s->layer_in, (*head_sum)[NAM_A2_C] = s->head_sum, (*z)[NAM_A2_C] = s->z;
  const float *w = m->weights;
  const float *rech = w; w += NAM_A2_C;
  for (unsigned f = 0; f < n; f++)
    for (unsigned c = 0; c < NAM_A2_C; c++) { layer_in[f][c] = rech[c] * x[f]; head_sum[f][c] = 0.0f; }
  float *ring = s->ring;
  for (unsigned l = 0; l < NAM_A2_LAYERS; l++) {
    const unsigned K = nam_a2_kernel[l], D = nam_a2_dilation[l];
    const unsigned cols = (K - 1u) * D + NAM_A2_BLOCK;
    const float *conv = w; w += K * NAM_A2_C * NAM_A2_C;
    const float *conv_b = w; w += NAM_A2_C;
    const float *mixin = w; w += NAM_A2_C;
    const float *l1 = w; w += NAM_A2_C * NAM_A2_C;
    const float *l1_b = w; w += NAM_A2_C;
    unsigned base = s->wp[l];                   /* column of this block's first frame */
    nam_a2_ring_write(ring, cols, &s->wp[l], &layer_in[0][0], n);
    for (unsigned f = 0; f < n; f++)
      for (unsigned i = 0; i < NAM_A2_C; i++) z[f][i] = conv_b[i] + mixin[i] * x[f];
    for (unsigned k = 0; k < K; k++) {
      unsigned back = (K - 1u - k) * D;         /* tap k reads the sample `back` frames earlier */
      unsigned start = base >= back ? base - back : base + cols - back;
      unsigned first = cols - start < n ? cols - start : n;
      const float *wk = conv + (size_t)k * NAM_A2_C * NAM_A2_C;
      nam_a2_tap(z, wk, ring + (size_t)start * NAM_A2_C, first);
      if (first < n) nam_a2_tap(z + first, wk, ring, n - first);
    }
    for (unsigned f = 0; f < n; f++) {
      float a[NAM_A2_C];
      for (unsigned i = 0; i < NAM_A2_C; i++) {
        float v = z[f][i];
        a[i] = v >= 0.0f ? v : v * NAM_A2_SLOPE;
        head_sum[f][i] += a[i];
      }
      for (unsigned i = 0; i < NAM_A2_C; i++) {
        float acc = l1_b[i];
        for (unsigned j = 0; j < NAM_A2_C; j++) acc += l1[i * NAM_A2_C + j] * a[j];
        layer_in[f][i] += acc;
      }
    }
    ring += (size_t)cols * NAM_A2_C;
  }
  const float *hw = w; w += NAM_A2_HEAD_K * NAM_A2_C;
  const float head_b = w[0], head_scale = w[1];
  unsigned base = s->head_wp;
  nam_a2_ring_write(s->head_ring, NAM_A2_HEAD_COLS, &s->head_wp, &head_sum[0][0], n);
  for (unsigned f = 0; f < n; f++) {
    float acc = head_b;
    for (unsigned k = 0; k < NAM_A2_HEAD_K; k++) {
      unsigned back = NAM_A2_HEAD_K - 1u - k, col = base + f;
      col = col >= back ? col - back : col + NAM_A2_HEAD_COLS - back;
      if (col >= NAM_A2_HEAD_COLS) col -= NAM_A2_HEAD_COLS;
      const float *src = s->head_ring + (size_t)col * NAM_A2_C;
      for (unsigned j = 0; j < NAM_A2_C; j++) acc += hw[k * NAM_A2_C + j] * src[j];
    }
    y[f] = acc * head_scale;
  }
}

/* Upstream DSP::prewarm(): run NAM_A2_PREWARM samples of silence after a reset so the
 * histories reach the model's silence steady state (no startup transient). The
 * kernel's per-frame arithmetic does not depend on block boundaries. */
static inline void nam_a2_prewarm(const nam_a2_model *m, nam_a2_state *s) {
  float zero[NAM_A2_BLOCK] = {0}, out[NAM_A2_BLOCK];
  for (unsigned left = NAM_A2_PREWARM; left;) {
    unsigned n = left < NAM_A2_BLOCK ? left : NAM_A2_BLOCK;
    nam_a2_block(m, s, zero, out, n);
    left -= n;
  }
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
