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
#pragma GCC optimize("O3", "no-tree-loop-distribute-patterns")  /* no hidden memcpy/memset calls */
#endif
#define NAM_A2_LAYERS 23
#define NAM_A2_HEAD_K 16
#ifndef NAM_A2_BLOCK
#define NAM_A2_BLOCK 32u                 /* frames per block (the firmware transport block) */
#endif
#ifndef NAM_A2_CYCLES
#define NAM_A2_CYCLES() 0u               /* firmware may define a cycle counter for profiling */
#endif
#define NAM_A2_SLOPE 0.01f
/* Every helper is forced inline: the firmware copies the kernel's machine code to ITCM as one
 * self-contained function (tools/build_audio.py rejects calls leaving it). */
#define NAM_A2_INL static inline __attribute__((always_inline))

/* Optimisation options (2026-12-01). Every option gives bit-identical output (checked on
 * QEMU's Cortex-M7 against option 0 by tools/qemu_a2/run.py); 0 = the 2026-11-30 kernel.
 * The firmware picks a default after timing them on the pedal (kernel lab, !sKL...). */
enum {
  NAM_A2_OPT_SEED = 1u,    /* first conv pass (bias + mixin seeding) in M7 assembly */
  NAM_A2_OPT_FUSE = 2u,    /* activation/1x1 writes the next layer's ring directly (no copy) */
  NAM_A2_OPT_HEAD = 4u,    /* head conv in M7 assembly, 2 frames x 2 taps per iteration */
  NAM_A2_OPT_ODD = 8u,     /* the single leftover tap of K=15 layers in M7 assembly */
  NAM_A2_OPT_CONV2F = 16u, /* conv tap pairs over 2 frames per iteration (6 FMA chains) */
  NAM_A2_OPT_COPY = 32u,   /* ring copies 3 floats per VLDM/VSTM instead of 1 word */
  NAM_A2_OPT_POST2F = 64u, /* activation/1x1 over 2 frames per iteration (6 chains) */
  NAM_A2_OPT_SEED2F = 128u,/* separate 2-frame seeding pass, then all tap pairs 2-frame (needs CONV2F) */
  NAM_A2_OPT_ALL = 255u
};
#ifndef NAM_A2_OPTS_DEFAULT
#define NAM_A2_OPTS_DEFAULT 0u
#endif
#define NAM_A2_HAS_OPTS 1
static volatile uint32_t nam_a2_opts = NAM_A2_OPTS_DEFAULT;

static const uint8_t nam_a2_kernel[NAM_A2_LAYERS] = {6,6,6,6,6,6,6,6,6,6,6,6,6,6,15,15,6,6,6,6,6,6,6};
static const uint16_t nam_a2_dilation[NAM_A2_LAYERS] = {1,3,7,17,41,101,239,1,3,7,17,41,101,239,1,13,1,3,7,17,41,101,239};
/* sum of (K-1)*D over all layers = 6331 */
#define NAM_A2_LOOKBACK_TOTAL 6331u
/* Each layer ring: lookback + BLOCK live columns, plus a BLOCK-column mirror of its first
 * columns so every tap reads one contiguous run (upstream a2_fast uses the same idea). */
#define NAM_A2_RING_COLS (NAM_A2_LOOKBACK_TOTAL + 2u * NAM_A2_LAYERS * NAM_A2_BLOCK)
#define NAM_A2_HEAD_COLS (NAM_A2_HEAD_K - 1u + NAM_A2_BLOCK)   /* live columns; + BLOCK mirror */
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
  float head_ring[(NAM_A2_HEAD_COLS + NAM_A2_BLOCK) * NAM_A2_C];
  uint16_t wp[NAM_A2_LAYERS];                   /* next write column within each ring */
  uint16_t head_wp;
  /* per-block working buffers (kept here, not on the stack: 3 KB at C=8) */
  float layer_in[NAM_A2_BLOCK][NAM_A2_C], head_sum[NAM_A2_BLOCK][NAM_A2_C], z[NAM_A2_BLOCK][NAM_A2_C];
  uint32_t prof[4];                             /* last block: conv taps, activation+1x1, ring writes, head */
} nam_a2_state;

static inline void nam_a2_reset(nam_a2_state *s) {
  memset(s, 0, sizeof *s);                      /* zero histories, like upstream without prewarm */
}

NAM_A2_INL void nam_a2_copy(float *restrict dst, const float *restrict src, unsigned count) {
  for (unsigned q = 0; q < count; q++) dst[q] = src[q];   /* newlib-nano memcpy is byte-oriented */
}

/* Copy `cols` columns (C floats each). With NAM_A2_OPT_COPY on the M7: one VLDM + VSTM per
 * 3-float column instead of a word loop (same bits, it is a copy). */
NAM_A2_INL void nam_a2_copy_cols(float *restrict dst, const float *restrict src, unsigned cols, uint32_t opts) {
#if NAM_A2_C == 3 && defined(NAM_A2_ASM_M7)
  if ((opts & NAM_A2_OPT_COPY) && cols) {
    __asm volatile(
      "1:\n"
      "vldmia %[s]!, {s0-s2}\n"
      "vstmia %[d]!, {s0-s2}\n"
      "subs %[n], %[n], #1\n"
      "bne 1b\n"
      : [d] "+r"(dst), [s] "+r"(src), [n] "+r"(cols) : : "s0", "s1", "s2", "cc", "memory");
    return;
  }
#endif
  (void)opts;
  nam_a2_copy(dst, src, cols * NAM_A2_C);
}

/* After n columns were written contiguously at column `base` of a mirrored ring (possibly
 * running into the mirror area past `cols`), restore the ring invariants: wrapped columns
 * go to the ring start, and columns written in [0, BLOCK) are copied to the mirror. The
 * final contents equal nam_a2_ring_write's exactly. */
NAM_A2_INL void nam_a2_ring_fix(float *ring, unsigned cols, unsigned base, unsigned n, uint32_t opts) {
  unsigned e = base + n;
  if (e > cols) nam_a2_copy_cols(ring, ring + (size_t)cols * NAM_A2_C, e - cols, opts);
  if (base < NAM_A2_BLOCK) {
    unsigned hi = e < NAM_A2_BLOCK ? e : NAM_A2_BLOCK;
    nam_a2_copy_cols(ring + (size_t)(cols + base) * NAM_A2_C, ring + (size_t)base * NAM_A2_C, hi - base, opts);
  }
}

/* Write n columns (C floats each) into a ring of `cols` columns at *wp, wrapping.
 * With mirror != 0 the ring has BLOCK extra columns after `cols` that must equal
 * columns [0, BLOCK); refreshed whenever a write touched them. */
NAM_A2_INL void nam_a2_ring_write(float *ring, unsigned cols, uint16_t *wp, const float *src, unsigned n,
                                     int mirror, uint32_t opts) {
  unsigned p = *wp, first = cols - p < n ? cols - p : n;
  nam_a2_copy_cols(ring + (size_t)p * NAM_A2_C, src, first, opts);
  if (first < n) nam_a2_copy_cols(ring, src + (size_t)first * NAM_A2_C, n - first, opts);
  if (mirror) {          /* keep mirror == columns [0, BLOCK): copy only columns written there */
    float *m = ring + (size_t)cols * NAM_A2_C;
    if (p < NAM_A2_BLOCK) {
      unsigned e = p + first < NAM_A2_BLOCK ? p + first : NAM_A2_BLOCK;
      nam_a2_copy_cols(m + (size_t)p * NAM_A2_C, src, e - p, opts);
    }
    if (first < n) nam_a2_copy_cols(m, src + (size_t)first * NAM_A2_C, n - first, opts);
  }
  p += n; if (p >= cols) p -= cols;
  *wp = (uint16_t)p;
}

/* LeakyReLU(0.01) as max(v, 0.01 v): identical for slope < 1, and on FPv5 (M7) a single
 * VMAXNM instead of a compare + FPSCR transfer (vmrs) + predicated multiply. */
NAM_A2_INL float nam_a2_leaky(float v) {
#if defined(NAM_A2_HAVE_VMAXNM)          /* firmware: Cortex-M7 FPv5 (GCC only advertises it on v8) */
  float r, k = v * NAM_A2_SLOPE;
  __asm("vmaxnm.f32 %0, %1, %2" : "=t"(r) : "t"(v), "t"(k));
  return r;
#else
  return v >= 0.0f ? v : v * NAM_A2_SLOPE;
#endif
}

/* z[f][i] += sum_j w[i][j] * src_f[j] for len consecutive frames. The tap's weights
 * are copied to locals so they stay in registers across the frame loop (C=3). */
NAM_A2_INL void nam_a2_tap(float (*restrict z)[NAM_A2_C], const float *restrict w,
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

#if NAM_A2_C == 3 && defined(NAM_A2_ASM_M7)
/* Cortex-M7 inner loops (firmware only). Measured: GCC's code runs at ~0.9 instructions
 * per cycle here, so cycles track instruction count; multi-register loads/stores cut it.
 * Every VFMA has the same operands and per-accumulator order as the C code above it
 * (which GCC also contracts to VFMA), so results are bit-identical to the C build. */

/* z[f] += Wa * pa[f] + Wb * pb[f] for n >= 1 frames; w = 18 consecutive weights (Wa, Wb). */
NAM_A2_INL void nam_a2_pair_m7(float *z, const float *w, const float *pa, const float *pb, unsigned n) {
  __asm volatile(
    "vldmia %[w], {s0-s17}\n"
    "1:\n"
    "vldmia %[pa]!, {s21-s23}\n"
    "vldmia %[pb]!, {s24-s26}\n"
    "vldmia %[z], {s18-s20}\n"
    "vfma.f32 s18, s0, s21\n"
    "vfma.f32 s19, s3, s21\n"
    "vfma.f32 s20, s6, s21\n"
    "vfma.f32 s18, s1, s22\n"
    "vfma.f32 s19, s4, s22\n"
    "vfma.f32 s20, s7, s22\n"
    "vfma.f32 s18, s2, s23\n"
    "vfma.f32 s19, s5, s23\n"
    "vfma.f32 s20, s8, s23\n"
    "vfma.f32 s18, s9, s24\n"
    "vfma.f32 s19, s12, s24\n"
    "vfma.f32 s20, s15, s24\n"
    "vfma.f32 s18, s10, s25\n"
    "vfma.f32 s19, s13, s25\n"
    "vfma.f32 s20, s16, s25\n"
    "vfma.f32 s18, s11, s26\n"
    "vfma.f32 s19, s14, s26\n"
    "vfma.f32 s20, s17, s26\n"
    "vstmia %[z]!, {s18-s20}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [pa] "+r"(pa), [pb] "+r"(pb), [n] "+r"(n)
    : [w] "r"(w)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18", "s19", "s20", "s21", "s22", "s23", "s24", "s25", "s26", "cc", "memory");
}

/* Per frame: a = max(v, 0.01 v); head += a; layer_in += lb + L a  (L row-major), n >= 1.
 * k points directly at the contiguous {L[0..8], lb[0..2]} weight stream. */
NAM_A2_INL void nam_a2_post_m7(const float *z, float *head, const float *li, float *lo, const float *k, unsigned n) {
  __asm volatile(
    "vldmia %[k], {s0-s11}\n"
    "vmov.f32 s12, %[slope]\n"
    "1:\n"
    "vldmia %[z]!, {s13-s15}\n"
    "vmul.f32 s16, s13, s12\n"
    "vmul.f32 s17, s14, s12\n"
    "vmul.f32 s18, s15, s12\n"
    "vmaxnm.f32 s13, s13, s16\n"
    "vmaxnm.f32 s14, s14, s17\n"
    "vmaxnm.f32 s15, s15, s18\n"
    "vldmia %[h], {s19-s21}\n"
    "vadd.f32 s19, s19, s13\n"
    "vadd.f32 s20, s20, s14\n"
    "vadd.f32 s21, s21, s15\n"
    "vstmia %[h]!, {s19-s21}\n"
    "vmov.f32 s22, s9\n"
    "vmov.f32 s23, s10\n"
    "vmov.f32 s24, s11\n"
    "vfma.f32 s22, s0, s13\n"
    "vfma.f32 s23, s3, s13\n"
    "vfma.f32 s24, s6, s13\n"
    "vfma.f32 s22, s1, s14\n"
    "vfma.f32 s23, s4, s14\n"
    "vfma.f32 s24, s7, s14\n"
    "vfma.f32 s22, s2, s15\n"
    "vfma.f32 s23, s5, s15\n"
    "vfma.f32 s24, s8, s15\n"
    "vldmia %[li]!, {s25-s27}\n"
    "vadd.f32 s25, s25, s22\n"
    "vadd.f32 s26, s26, s23\n"
    "vadd.f32 s27, s27, s24\n"
    "vstmia %[lo]!, {s25-s27}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [h] "+r"(head), [li] "+r"(li), [lo] "+r"(lo), [n] "+r"(n)
    : [k] "r"(k), [slope] "t"(NAM_A2_SLOPE)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18", "s19", "s20", "s21", "s22", "s23", "s24", "s25", "s26", "s27", "cc", "memory");
}

/* First tap pair of a layer, seeding each accumulator with bias + mixin * x (one VFMA on top
 * of the bias, as GCC contracts `c + m * x`), then the 18 tap products in the C order.
 * cm = {conv_b[0..2], mixin[0..2]} (contiguous in the weight stream). 31 FP registers. */
NAM_A2_INL void nam_a2_seed_pair_m7(float *z, const float *w, const float *pa, const float *pb,
                                       const float *cm, const float *x, unsigned n) {
  __asm volatile(
    "vldmia %[w], {s0-s17}\n"
    "vldmia %[cm], {s18-s23}\n"
    "1:\n"
    "vldmia %[x]!, {s30}\n"
    "vmov.f32 s24, s18\n"
    "vmov.f32 s25, s19\n"
    "vmov.f32 s26, s20\n"
    "vldmia %[pa]!, {s27-s29}\n"
    "vfma.f32 s24, s21, s30\n"
    "vfma.f32 s25, s22, s30\n"
    "vfma.f32 s26, s23, s30\n"
    "vfma.f32 s24, s0, s27\n"
    "vfma.f32 s25, s3, s27\n"
    "vfma.f32 s26, s6, s27\n"
    "vfma.f32 s24, s1, s28\n"
    "vfma.f32 s25, s4, s28\n"
    "vfma.f32 s26, s7, s28\n"
    "vfma.f32 s24, s2, s29\n"
    "vfma.f32 s25, s5, s29\n"
    "vfma.f32 s26, s8, s29\n"
    "vldmia %[pb]!, {s27-s29}\n"
    "vfma.f32 s24, s9, s27\n"
    "vfma.f32 s25, s12, s27\n"
    "vfma.f32 s26, s15, s27\n"
    "vfma.f32 s24, s10, s28\n"
    "vfma.f32 s25, s13, s28\n"
    "vfma.f32 s26, s16, s28\n"
    "vfma.f32 s24, s11, s29\n"
    "vfma.f32 s25, s14, s29\n"
    "vfma.f32 s26, s17, s29\n"
    "vstmia %[z]!, {s24-s26}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [pa] "+r"(pa), [pb] "+r"(pb), [x] "+r"(x), [n] "+r"(n)
    : [w] "r"(w), [cm] "r"(cm)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18", "s19", "s20", "s21", "s22", "s23", "s24", "s25", "s26", "s27", "s28", "s29", "s30", "cc", "memory");
}

/* Tap pair over TWO frames per iteration (n2 = frame pairs >= 1): six independent FMA chains
 * instead of three, to hide VFMA latency. Per accumulator the same products in the same order
 * as nam_a2_pair_m7 (bit-identical). 30 FP registers. */
NAM_A2_INL void nam_a2_pair2f_m7(float *z, const float *w, const float *pa, const float *pb, unsigned n2) {
  __asm volatile(
    "vldmia %[w], {s0-s17}\n"
    "1:\n"
    "vldmia %[pa]!, {s24-s29}\n"
    "vldmia %[z], {s18-s23}\n"
    "vfma.f32 s18, s0, s24\n"
    "vfma.f32 s21, s0, s27\n"
    "vfma.f32 s19, s3, s24\n"
    "vfma.f32 s22, s3, s27\n"
    "vfma.f32 s20, s6, s24\n"
    "vfma.f32 s23, s6, s27\n"
    "vfma.f32 s18, s1, s25\n"
    "vfma.f32 s21, s1, s28\n"
    "vfma.f32 s19, s4, s25\n"
    "vfma.f32 s22, s4, s28\n"
    "vfma.f32 s20, s7, s25\n"
    "vfma.f32 s23, s7, s28\n"
    "vfma.f32 s18, s2, s26\n"
    "vfma.f32 s21, s2, s29\n"
    "vfma.f32 s19, s5, s26\n"
    "vfma.f32 s22, s5, s29\n"
    "vfma.f32 s20, s8, s26\n"
    "vfma.f32 s23, s8, s29\n"
    "vldmia %[pb]!, {s24-s29}\n"
    "vfma.f32 s18, s9, s24\n"
    "vfma.f32 s21, s9, s27\n"
    "vfma.f32 s19, s12, s24\n"
    "vfma.f32 s22, s12, s27\n"
    "vfma.f32 s20, s15, s24\n"
    "vfma.f32 s23, s15, s27\n"
    "vfma.f32 s18, s10, s25\n"
    "vfma.f32 s21, s10, s28\n"
    "vfma.f32 s19, s13, s25\n"
    "vfma.f32 s22, s13, s28\n"
    "vfma.f32 s20, s16, s25\n"
    "vfma.f32 s23, s16, s28\n"
    "vfma.f32 s18, s11, s26\n"
    "vfma.f32 s21, s11, s29\n"
    "vfma.f32 s19, s14, s26\n"
    "vfma.f32 s22, s14, s29\n"
    "vfma.f32 s20, s17, s26\n"
    "vfma.f32 s23, s17, s29\n"
    "vstmia %[z]!, {s18-s23}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [pa] "+r"(pa), [pb] "+r"(pb), [n] "+r"(n2)
    : [w] "r"(w)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18", "s19", "s20", "s21", "s22", "s23", "s24", "s25", "s26", "s27", "s28", "s29", "cc", "memory");
}

/* One tap (the odd 15th of K=15 layers): z[f] += W * pa[f], n >= 1. */
NAM_A2_INL void nam_a2_tap_m7(float *z, const float *w, const float *pa, unsigned n) {
  __asm volatile(
    "vldmia %[w], {s0-s8}\n"
    "1:\n"
    "vldmia %[pa]!, {s21-s23}\n"
    "vldmia %[z], {s18-s20}\n"
    "vfma.f32 s18, s0, s21\n"
    "vfma.f32 s19, s3, s21\n"
    "vfma.f32 s20, s6, s21\n"
    "vfma.f32 s18, s1, s22\n"
    "vfma.f32 s19, s4, s22\n"
    "vfma.f32 s20, s7, s22\n"
    "vfma.f32 s18, s2, s23\n"
    "vfma.f32 s19, s5, s23\n"
    "vfma.f32 s20, s8, s23\n"
    "vstmia %[z]!, {s18-s20}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [pa] "+r"(pa), [n] "+r"(n)
    : [w] "r"(w)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s18", "s19", "s20", "s21", "s22", "s23", "cc", "memory");
}

/* Head: two taps (6 weights at w) over two frames per iteration (n2 = frame pairs >= 1):
 * acc[f] += w0..2 . a[f] then w3..5 . b[f], the C order per frame. */
NAM_A2_INL void nam_a2_head2_m7(float *acc, const float *w, const float *a, const float *b, unsigned n2) {
  __asm volatile(
    "vldmia %[w], {s0-s5}\n"
    "1:\n"
    "vldmia %[a]!, {s8-s13}\n"
    "vldmia %[acc], {s6-s7}\n"
    "vldmia %[b]!, {s14-s19}\n"
    "vfma.f32 s6, s0, s8\n"
    "vfma.f32 s7, s0, s11\n"
    "vfma.f32 s6, s1, s9\n"
    "vfma.f32 s7, s1, s12\n"
    "vfma.f32 s6, s2, s10\n"
    "vfma.f32 s7, s2, s13\n"
    "vfma.f32 s6, s3, s14\n"
    "vfma.f32 s7, s3, s17\n"
    "vfma.f32 s6, s4, s15\n"
    "vfma.f32 s7, s4, s18\n"
    "vfma.f32 s6, s5, s16\n"
    "vfma.f32 s7, s5, s19\n"
    "vstmia %[acc]!, {s6-s7}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [acc] "+r"(acc), [a] "+r"(a), [b] "+r"(b), [n] "+r"(n2)
    : [w] "r"(w)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18", "s19", "cc", "memory");
}

/* Activation/1x1 over two frames per iteration (n2 = frame pairs >= 1). Same operations per
 * frame as nam_a2_post_m7 (bit-identical), six independent chains, 31 FP registers. */
NAM_A2_INL void nam_a2_post2f_m7(const float *z, float *head, const float *li, float *lo, const float *k, unsigned n2) {
  __asm volatile(
    "vldmia %[k], {s0-s11}\n"
    "vmov.f32 s12, %[slope]\n"
    "1:\n"
    "vldmia %[z]!, {s13-s18}\n"
    "vmul.f32 s19, s13, s12\n"
    "vmul.f32 s22, s16, s12\n"
    "vmul.f32 s20, s14, s12\n"
    "vmul.f32 s23, s17, s12\n"
    "vmul.f32 s21, s15, s12\n"
    "vmul.f32 s24, s18, s12\n"
    "vmaxnm.f32 s13, s13, s19\n"
    "vmaxnm.f32 s16, s16, s22\n"
    "vmaxnm.f32 s14, s14, s20\n"
    "vmaxnm.f32 s17, s17, s23\n"
    "vmaxnm.f32 s15, s15, s21\n"
    "vmaxnm.f32 s18, s18, s24\n"
    "vldmia %[h], {s19-s24}\n"
    "vmov.f32 s25, s9\n"
    "vmov.f32 s28, s9\n"
    "vmov.f32 s26, s10\n"
    "vmov.f32 s29, s10\n"
    "vmov.f32 s27, s11\n"
    "vmov.f32 s30, s11\n"
    "vadd.f32 s19, s19, s13\n"
    "vadd.f32 s22, s22, s16\n"
    "vadd.f32 s20, s20, s14\n"
    "vadd.f32 s23, s23, s17\n"
    "vadd.f32 s21, s21, s15\n"
    "vadd.f32 s24, s24, s18\n"
    "vfma.f32 s25, s0, s13\n"
    "vfma.f32 s28, s0, s16\n"
    "vfma.f32 s26, s3, s13\n"
    "vfma.f32 s29, s3, s16\n"
    "vfma.f32 s27, s6, s13\n"
    "vfma.f32 s30, s6, s16\n"
    "vstmia %[h]!, {s19-s24}\n"
    "vfma.f32 s25, s1, s14\n"
    "vfma.f32 s28, s1, s17\n"
    "vfma.f32 s26, s4, s14\n"
    "vfma.f32 s29, s4, s17\n"
    "vfma.f32 s27, s7, s14\n"
    "vfma.f32 s30, s7, s17\n"
    "vldmia %[li]!, {s19-s24}\n"
    "vfma.f32 s25, s2, s15\n"
    "vfma.f32 s28, s2, s18\n"
    "vfma.f32 s26, s5, s15\n"
    "vfma.f32 s29, s5, s18\n"
    "vfma.f32 s27, s8, s15\n"
    "vfma.f32 s30, s8, s18\n"
    "vadd.f32 s19, s19, s25\n"
    "vadd.f32 s22, s22, s28\n"
    "vadd.f32 s20, s20, s26\n"
    "vadd.f32 s23, s23, s29\n"
    "vadd.f32 s21, s21, s27\n"
    "vadd.f32 s24, s24, s30\n"
    "vstmia %[lo]!, {s19-s24}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [h] "+r"(head), [li] "+r"(li), [lo] "+r"(lo), [n] "+r"(n2)
    : [k] "r"(k), [slope] "t"(NAM_A2_SLOPE)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "s14", "s15", "s16", "s17", "s18", "s19", "s20", "s21", "s22", "s23", "s24", "s25", "s26", "s27", "s28", "s29", "s30", "cc", "memory");
}

/* z[f] = conv_b + mixin * x[f] for two frames per iteration (n2 pairs >= 1); cm = {b[3], m[3]}. */
NAM_A2_INL void nam_a2_seed2f_m7(float *z, const float *cm, const float *x, unsigned n2) {
  __asm volatile(
    "vldmia %[cm], {s0-s5}\n"
    "1:\n"
    "vldmia %[x]!, {s6-s7}\n"
    "vmov.f32 s8, s0\n"
    "vmov.f32 s11, s0\n"
    "vmov.f32 s9, s1\n"
    "vmov.f32 s12, s1\n"
    "vmov.f32 s10, s2\n"
    "vmov.f32 s13, s2\n"
    "vfma.f32 s8, s3, s6\n"
    "vfma.f32 s11, s3, s7\n"
    "vfma.f32 s9, s4, s6\n"
    "vfma.f32 s12, s4, s7\n"
    "vfma.f32 s10, s5, s6\n"
    "vfma.f32 s13, s5, s7\n"
    "vstmia %[z]!, {s8-s13}\n"
    "subs %[n], %[n], #1\n"
    "bne 1b\n"
    : [z] "+r"(z), [x] "+r"(x), [n] "+r"(n2)
    : [cm] "r"(cm)
    : "s0", "s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11", "s12", "s13", "cc", "memory");
}
#endif

#if NAM_A2_C == 3
/* Dilated conv for one layer, 3 channels: taps in pairs so 18 weights stay in registers
 * and the accumulators are loaded/stored once per two taps; the first pass seeds them
 * with bias + mixin * x (no separate init loop). Per accumulator the additions happen in
 * exactly the same order as the one-tap-at-a-time loop (same result). src[k] points at
 * tap k's first column (contiguous thanks to the ring mirror). */
NAM_A2_INL void nam_a2_conv3(float (*restrict z)[3], const float *restrict conv, unsigned K,
                                const float *const *src, const float *restrict bias,
                                const float *restrict mixin, const float *restrict x, unsigned n, uint32_t opts) {
  (void)opts;
  unsigned k = 0;
  for (; k + 2 <= K; k += 2) {
    const float *restrict wa = conv + (size_t)k * 9, *restrict wb = wa + 9;
    const float a0 = wa[0], a1 = wa[1], a2 = wa[2], a3 = wa[3], a4 = wa[4], a5 = wa[5], a6 = wa[6], a7 = wa[7], a8 = wa[8];
    const float b0 = wb[0], b1 = wb[1], b2 = wb[2], b3 = wb[3], b4 = wb[4], b5 = wb[5], b6 = wb[6], b7 = wb[7], b8 = wb[8];
    const float *restrict pa = src[k], *restrict pb = src[k + 1];
    const int seed = k == 0;
#if defined(NAM_A2_ASM_M7)
    if (seed && (opts & NAM_A2_OPT_SEED2F) && (opts & NAM_A2_OPT_CONV2F) && n >= 2 && !(n & 1u) && mixin == bias + 3) {
      nam_a2_seed2f_m7(&z[0][0], bias, x, n / 2u);
      nam_a2_pair2f_m7(&z[0][0], wa, pa, pb, n / 2u);
      continue;
    }
    if (seed && (opts & NAM_A2_OPT_SEED) && n && mixin == bias + 3) {
      nam_a2_seed_pair_m7(&z[0][0], wa, pa, pb, bias, x, n); continue;
    }
    if (!seed) {
      if ((opts & NAM_A2_OPT_CONV2F) && n >= 2) {
        nam_a2_pair2f_m7(&z[0][0], wa, pa, pb, n / 2u);
        if (n & 1u) nam_a2_pair_m7(&z[n - 1u][0], wa, pa + 3u * (n - 1u), pb + 3u * (n - 1u), 1u);
      } else nam_a2_pair_m7(&z[0][0], wa, pa, pb, n);
      continue;
    }
#endif
    const float c0 = bias[0], c1 = bias[1], c2 = bias[2], m0 = mixin[0], m1 = mixin[1], m2 = mixin[2];
    for (unsigned f = 0; f < n; f++, pa += 3, pb += 3) {
      float z0, z1, z2;
      if (seed) { const float xf = x[f]; z0 = c0 + m0 * xf; z1 = c1 + m1 * xf; z2 = c2 + m2 * xf; }
      else { z0 = z[f][0]; z1 = z[f][1]; z2 = z[f][2]; }
      const float p0 = pa[0], p1 = pa[1], p2 = pa[2], q0 = pb[0], q1 = pb[1], q2 = pb[2];
      z0 += a0 * p0; z1 += a3 * p0; z2 += a6 * p0;
      z0 += a1 * p1; z1 += a4 * p1; z2 += a7 * p1;
      z0 += a2 * p2; z1 += a5 * p2; z2 += a8 * p2;
      z0 += b0 * q0; z1 += b3 * q0; z2 += b6 * q0;
      z0 += b1 * q1; z1 += b4 * q1; z2 += b7 * q1;
      z0 += b2 * q2; z1 += b5 * q2; z2 += b8 * q2;
      z[f][0] = z0; z[f][1] = z1; z[f][2] = z2;
    }
  }
  if (k < K) {                                   /* odd K (15): one remaining tap */
    const float *restrict wa = conv + (size_t)k * 9;
    const float a0 = wa[0], a1 = wa[1], a2 = wa[2], a3 = wa[3], a4 = wa[4], a5 = wa[5], a6 = wa[6], a7 = wa[7], a8 = wa[8];
    const float *restrict pa = src[k];
#if defined(NAM_A2_ASM_M7)
    if ((opts & NAM_A2_OPT_ODD) && n) { nam_a2_tap_m7(&z[0][0], wa, pa, n); return; }
#endif
    for (unsigned f = 0; f < n; f++, pa += 3) {
      float z0 = z[f][0], z1 = z[f][1], z2 = z[f][2];
      const float p0 = pa[0], p1 = pa[1], p2 = pa[2];
      z0 += a0 * p0; z1 += a3 * p0; z2 += a6 * p0;
      z0 += a1 * p1; z1 += a4 * p1; z2 += a7 * p1;
      z0 += a2 * p2; z1 += a5 * p2; z2 += a8 * p2;
      z[f][0] = z0; z[f][1] = z1; z[f][2] = z2;
    }
  }
}
#endif

/* Activation, head accumulation and 1x1 residual for one layer (weights hoisted). */
/* li_in/li_out: this layer's input columns and where the next layer's input goes (the same
 * array without NAM_A2_OPT_FUSE, the next layer's ring with it). */
NAM_A2_INL void nam_a2_post(float (*restrict z)[NAM_A2_C], float (*restrict head_sum)[NAM_A2_C],
                               const float (*li_in)[NAM_A2_C], float (*li_out)[NAM_A2_C], const float *restrict l1,
                               const float *restrict l1_b, unsigned n, uint32_t opts) {
  (void)opts;
#if NAM_A2_C == 3 && defined(NAM_A2_ASM_M7)
  {
    /* l1_b follows the nine l1 weights; avoid rebuilding that array on the stack. */
    unsigned d = 0;
    if ((opts & NAM_A2_OPT_POST2F) && n >= 2) {
      d = n & ~1u;
      nam_a2_post2f_m7(&z[0][0], &head_sum[0][0], &li_in[0][0], &li_out[0][0], l1, d / 2u);
    }
    if (n > d) nam_a2_post_m7(&z[d][0], &head_sum[d][0], &li_in[d][0], &li_out[d][0], l1, n - d);
    return;
  }
#endif
  float lw[NAM_A2_C * NAM_A2_C], lb[NAM_A2_C];
  for (unsigned q = 0; q < NAM_A2_C * NAM_A2_C; q++) lw[q] = l1[q];
  for (unsigned q = 0; q < NAM_A2_C; q++) lb[q] = l1_b[q];
  for (unsigned f = 0; f < n; f++) {
    float a[NAM_A2_C];
    for (unsigned i = 0; i < NAM_A2_C; i++) { a[i] = nam_a2_leaky(z[f][i]); head_sum[f][i] += a[i]; }
    for (unsigned i = 0; i < NAM_A2_C; i++) {
      float acc = lb[i];
      for (unsigned j = 0; j < NAM_A2_C; j++) acc += lw[i * NAM_A2_C + j] * a[j];
      li_out[f][i] = li_in[f][i] + acc;
    }
  }
}

/* always_inline: the firmware copies nam_a2_block_hot's machine code to ITCM, so the whole
 * kernel must live inside it (an out-of-line copy reached by a relative branch breaks when
 * moved; tools/build_audio.py now rejects any branch/literal leaving the .a2hot section). */
static inline __attribute__((always_inline))
void nam_a2_block(const nam_a2_model *m, nam_a2_state *s, const float *x, float *y, unsigned n) {
  const uint32_t opts = nam_a2_opts;
  const int fuse = (opts & NAM_A2_OPT_FUSE) != 0;
  float (*layer_in)[NAM_A2_C] = s->layer_in, (*head_sum)[NAM_A2_C] = s->head_sum, (*z)[NAM_A2_C] = s->z;
  const float *w = m->weights;
  const float *rech = w; w += NAM_A2_C;
  float *ring = s->ring;
  uint32_t t_conv = 0, t_post = 0, t_ring = 0, t0;
  if (fuse) {
    /* Layer 0's input goes straight into its ring (same products as layer_in = rech * x). */
    const unsigned cols0 = (nam_a2_kernel[0] - 1u) * nam_a2_dilation[0] + NAM_A2_BLOCK, b0 = s->wp[0];
    float (*dst)[NAM_A2_C] = (float (*)[NAM_A2_C])(ring + (size_t)b0 * NAM_A2_C);
    for (unsigned f = 0; f < n; f++)
      for (unsigned c = 0; c < NAM_A2_C; c++) { dst[f][c] = rech[c] * x[f]; head_sum[f][c] = 0.0f; }
    nam_a2_ring_fix(ring, cols0, b0, n, opts);
  } else {
    for (unsigned f = 0; f < n; f++)
      for (unsigned c = 0; c < NAM_A2_C; c++) { layer_in[f][c] = rech[c] * x[f]; head_sum[f][c] = 0.0f; }
  }
  for (unsigned l = 0; l < NAM_A2_LAYERS; l++) {
    const unsigned K = nam_a2_kernel[l], D = nam_a2_dilation[l];
    const unsigned cols = (K - 1u) * D + NAM_A2_BLOCK;
    const float *conv = w; w += K * NAM_A2_C * NAM_A2_C;
    const float *conv_b = w; w += NAM_A2_C;
    const float *mixin = w; w += NAM_A2_C;
    const float *l1 = w; w += NAM_A2_C * NAM_A2_C;
    const float *l1_b = w; w += NAM_A2_C;
    unsigned base = s->wp[l];                   /* column of this block's first frame */
    t0 = NAM_A2_CYCLES();
    if (fuse) { unsigned p = base + n; s->wp[l] = (uint16_t)(p >= cols ? p - cols : p); }   /* written already */
    else nam_a2_ring_write(ring, cols, &s->wp[l], &layer_in[0][0], n, 1, opts);
    t_ring += NAM_A2_CYCLES() - t0; t0 = NAM_A2_CYCLES();
    const float *src[15];                       /* first column of each tap (max K = 15) */
    for (unsigned k = 0; k < K; k++) {
      unsigned back = (K - 1u - k) * D;         /* tap k reads the sample `back` frames earlier */
      unsigned start = base >= back ? base - back : base + cols - back;
      src[k] = ring + (size_t)start * NAM_A2_C; /* start + n <= cols + BLOCK: inside the mirror */
    }
#if NAM_A2_C == 3
    nam_a2_conv3(z, conv, K, src, conv_b, mixin, x, n, opts);
#else
    for (unsigned f = 0; f < n; f++)
      for (unsigned i = 0; i < NAM_A2_C; i++) z[f][i] = conv_b[i] + mixin[i] * x[f];
    for (unsigned k = 0; k < K; k++) nam_a2_tap(z, conv + (size_t)k * NAM_A2_C * NAM_A2_C, src[k], n);
#endif
    t_conv += NAM_A2_CYCLES() - t0; t0 = NAM_A2_CYCLES();
    float *next = ring + (size_t)(cols + NAM_A2_BLOCK) * NAM_A2_C;
    if (fuse) {
      /* input = this ring's current columns (contiguous via the mirror); output = the next
       * layer's ring at its write column (or scratch after the last layer) */
      const float (*li_in)[NAM_A2_C] = (const float (*)[NAM_A2_C])(ring + (size_t)base * NAM_A2_C);   /* = src[K - 1] */
      if (l + 1u < NAM_A2_LAYERS) {
        const unsigned ncols = (nam_a2_kernel[l + 1u] - 1u) * nam_a2_dilation[l + 1u] + NAM_A2_BLOCK, nb = s->wp[l + 1u];
        nam_a2_post(z, head_sum, li_in, (float (*)[NAM_A2_C])(next + (size_t)nb * NAM_A2_C), l1, l1_b, n, opts);
        t_post += NAM_A2_CYCLES() - t0; t0 = NAM_A2_CYCLES();
        nam_a2_ring_fix(next, ncols, nb, n, opts);
        t_ring += NAM_A2_CYCLES() - t0;
      } else {
        nam_a2_post(z, head_sum, li_in, layer_in, l1, l1_b, n, opts);
        t_post += NAM_A2_CYCLES() - t0;
      }
    } else {
      nam_a2_post(z, head_sum, (const float (*)[NAM_A2_C])layer_in, layer_in, l1, l1_b, n, opts);
      t_post += NAM_A2_CYCLES() - t0;
    }
    ring = next;
  }
  t0 = NAM_A2_CYCLES();
  const float *hw = w; w += NAM_A2_HEAD_K * NAM_A2_C;
  const float head_b = w[0], head_scale = w[1];
  unsigned base = s->head_wp;
  nam_a2_ring_write(s->head_ring, NAM_A2_HEAD_COLS, &s->head_wp, &head_sum[0][0], n, 1, opts);
  /* Tap-major with the tap's weights in registers; per frame the additions keep the
   * original order (head_b, then tap 0..15, channel 0..C-1), so results are identical. */
  float *restrict hacc = &s->z[0][0];           /* z is free after the last layer */
  for (unsigned f = 0; f < n; f++) hacc[f] = head_b;
  const float *hsrc[NAM_A2_HEAD_K];
  for (unsigned k = 0; k < NAM_A2_HEAD_K; k++) {
    unsigned back = NAM_A2_HEAD_K - 1u - k;
    unsigned start = base >= back ? base - back : base + NAM_A2_HEAD_COLS - back;
    hsrc[k] = s->head_ring + (size_t)start * NAM_A2_C;   /* contiguous via mirror */
  }
  unsigned done = 0;
#if NAM_A2_C == 3 && defined(NAM_A2_ASM_M7)
  if ((opts & NAM_A2_OPT_HEAD) && n >= 2) {
    done = n & ~1u;                              /* frame pairs; an odd last frame below */
    for (unsigned k = 0; k < NAM_A2_HEAD_K; k += 2) nam_a2_head2_m7(hacc, hw + k * NAM_A2_C, hsrc[k], hsrc[k + 1], done / 2u);
  }
#endif
  for (unsigned k = 0; k < NAM_A2_HEAD_K; k++) {
    const float *restrict src = hsrc[k] + (size_t)done * NAM_A2_C;
    float hk[NAM_A2_C];
    for (unsigned j = 0; j < NAM_A2_C; j++) hk[j] = hw[k * NAM_A2_C + j];
    for (unsigned f = done; f < n; f++, src += NAM_A2_C) {
      float acc = hacc[f];
      for (unsigned j = 0; j < NAM_A2_C; j++) acc += hk[j] * src[j];
      hacc[f] = acc;
    }
  }
  for (unsigned f = 0; f < n; f++) y[f] = hacc[f] * head_scale;
  s->prof[0] = t_conv; s->prof[1] = t_post; s->prof[2] = t_ring; s->prof[3] = NAM_A2_CYCLES() - t0;
}

/* Relocatable copy target (firmware -DNAM_A2_HOT_SECTION=".a2hot"): one self-contained
 * function, no calls out, so its machine code can be copied to ITCM and run there. */
#ifdef NAM_A2_HOT_SECTION
__attribute__((noinline, used, section(NAM_A2_HOT_SECTION)))
void nam_a2_block_hot(const nam_a2_model *m, nam_a2_state *s, const float *x, float *y, unsigned n) {
  nam_a2_block(m, s, x, y, n);
}
#endif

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
