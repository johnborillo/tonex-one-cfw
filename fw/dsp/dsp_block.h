/* Fixed-size mono block processing core for the experimental DSP transport.
 *
 * Pure C with no hardware access, so the host tests compile exactly this file.
 * Data flow (one mono stream, copied to the established output slots by the caller):
 *   input slot 1 word -> float -> ring block -> processor -> output gain -> word
 *
 * Ring timing: while block b is being filled, the processor may work on block
 * b-1 and the transport plays block b-2. Output latency is therefore exactly
 * DSP_LATENCY_FRAMES (two blocks) in both inline and deferred scheduling. An
 * output block that is not published before playback starts is played as zeros
 * for the whole block and counted as late; partial blocks are never played.
 */
#ifndef TONEX_DSP_BLOCK_H
#define TONEX_DSP_BLOCK_H
#include <stdbool.h>
#include <stdint.h>

#define DSP_BLOCK_FRAMES 32u
#define DSP_RING_BLOCKS 3u
#define DSP_LATENCY_FRAMES (2u * DSP_BLOCK_FRAMES)
#define DSP_WORD_LIMIT 0x7FFFFF00L        /* same symmetric clamp as the dry path */
#define DSP_NO_BLOCK 0xFFFFFFFFu

enum { DSP_PROC_BYPASS = 0, DSP_PROC_GAIN = 1 };

typedef struct {
  int kind;    /* DSP_PROC_BYPASS or DSP_PROC_GAIN */
  float gain;  /* linear gain for DSP_PROC_GAIN */
} dsp_processor;

typedef struct {
  float in[DSP_RING_BLOCKS][DSP_BLOCK_FRAMES];
  float out[DSP_RING_BLOCKS][DSP_BLOCK_FRAMES];
  float out2[DSP_RING_BLOCKS][DSP_BLOCK_FRAMES]; /* optional second output (stereo), same timing */
  float y2;                                      /* second output for the frame just returned */
  volatile uint32_t out_seq[DSP_RING_BLOCKS]; /* block whose output is published in out[k] */
  volatile uint32_t block;      /* block currently being filled */
  volatile uint32_t completed;  /* last completely filled block, DSP_NO_BLOCK before the first */
  uint32_t pos;                 /* frame within the current block */
  bool play_ok;                 /* latched at the first frame of each played block */
  uint32_t late;                /* played blocks that had no published output */
  uint32_t clips, nonfinite;    /* output-conversion counters */
} dsp_ring;

static inline void dsp_ring_reset(dsp_ring *r) {
  for (unsigned b = 0; b < DSP_RING_BLOCKS; b++) {
    r->out_seq[b] = DSP_NO_BLOCK;
    for (unsigned k = 0; k < DSP_BLOCK_FRAMES; k++) { r->in[b][k] = 0.0f; r->out[b][k] = 0.0f; r->out2[b][k] = 0.0f; }
  }
  r->block = 0; r->completed = DSP_NO_BLOCK; r->pos = 0; r->play_ok = false;
  r->late = 0; r->clips = 0; r->nonfinite = 0; r->y2 = 0.0f;
}

/* 32-bit slot word carrying a 24-bit MSB-justified sample -> [-1, 1). Exact. */
static inline float dsp_word_to_float(int32_t word) {
  return (float)(word >> 8) * (1.0f / 8388608.0f);
}

/* float -> 32-bit slot word at full 32-bit scale, rounding toward minus infinity
 * like the dry path's arithmetic shift. With power-of-two gains this reproduces
 * the dry path's integer result exactly (bit-identical words). */
static inline int32_t dsp_float_to_word(float y, dsp_ring *r) {
  if (!__builtin_isfinite(y)) { r->nonfinite++; return 0; }
  float v = y * 2147483648.0f;
  if (v > (float)DSP_WORD_LIMIT) { r->clips++; return (int32_t)DSP_WORD_LIMIT; }
  if (v < -(float)DSP_WORD_LIMIT) { r->clips++; return -(int32_t)DSP_WORD_LIMIT; }
  int32_t w = (int32_t)v;                  /* truncates toward zero */
  if ((float)w > v) w--;                   /* -> floor for negative fractions */
  return w;
}

/* Output gain as the dry path's shift: shift>0 attenuates 6 dB/step, <0 boosts. */
static inline float dsp_shift_gain(int shift) {
  float g = 1.0f;
  for (int k = 0; k < shift; k++) g *= 0.5f;
  for (int k = 0; k > shift; k--) g *= 2.0f;
  return g;
}

static inline void dsp_process(const dsp_processor *p, const float *in, float *out, unsigned n) {
  if (p->kind == DSP_PROC_GAIN) { for (unsigned k = 0; k < n; k++) out[k] = in[k] * p->gain; }
  else { for (unsigned k = 0; k < n; k++) out[k] = in[k]; }
}

/* One-pole DC blocker, y[n] = x[n] - x[n-1] + r*y[n-1] (r = 1 - 2*pi*fc/fs).
 * Primed on its first sample so a steady model offset starts at 0 instead of
 * stepping onto the output. Used only when a model is allowed to reach the DAC. */
#define DSP_DC_R_48K 0.99934550f                 /* fc = 5 Hz at 48 kHz */
typedef struct { float x1, y1; bool primed; } dsp_dc_blocker;
static inline __attribute__((always_inline)) void dsp_dc_block(dsp_dc_blocker *d, float *buf, unsigned n, float r) {
  if (!d->primed && n) { d->x1 = buf[0]; d->y1 = 0.0f; d->primed = true; }
  for (unsigned k = 0; k < n; k++) {
    float y = buf[k] - d->x1 + r * d->y1;
    d->x1 = buf[k]; d->y1 = y; buf[k] = y;
  }
}

/* Transport side, once per audio frame. Stores x, returns the delayed mono output
 * (before output gain). Sets *done to true when this frame completed a block;
 * the completed block number is then in r->completed. */
static inline float dsp_ring_frame(dsp_ring *r, float x, bool *done) {
  uint32_t b = r->block, pos = r->pos;
  r->in[b % DSP_RING_BLOCKS][pos] = x;
  uint32_t pidx = (b + 1u) % DSP_RING_BLOCKS;          /* == (b - 2) mod 3 */
  if (pos == 0) {
    r->play_ok = b >= 2u && r->out_seq[pidx] == b - 2u;
    if (b >= 2u && !r->play_ok) r->late++;
  }
  float y = r->play_ok ? r->out[pidx][pos] : 0.0f;
  r->y2 = r->play_ok ? r->out2[pidx][pos] : 0.0f;
  *done = false;
  if (++pos >= DSP_BLOCK_FRAMES) {
    r->pos = 0; r->completed = b; r->block = b + 1u; *done = true;
  } else {
    r->pos = pos;
  }
  return y;
}

/* Processor side, split so any processor (e.g. a model kernel) can fill the block:
 * dsp_ring_begin() withdraws block b's output slot and returns its ring index;
 * the processor reads r->in[idx] and writes r->out[idx]; dsp_ring_publish()
 * publishes it only if still on time. Never publishes a block whose playback
 * started or whose input may have been reused. */
static inline unsigned dsp_ring_begin(dsp_ring *r, uint32_t b) {
  unsigned idx = b % DSP_RING_BLOCKS;
  r->out_seq[idx] = DSP_NO_BLOCK;
  return idx;
}

static inline bool dsp_ring_publish(dsp_ring *r, uint32_t b) {
  if (r->block != b + 1u) return false;   /* input reused or playback latched: too late */
#if defined(__arm__)
  __asm volatile("dmb" ::: "memory");
#else
  __atomic_thread_fence(__ATOMIC_RELEASE);
#endif
  r->out_seq[b % DSP_RING_BLOCKS] = b;
  return true;
}

/* Built-in processors (bypass/gain). Returns true when published. */
static inline bool dsp_ring_process(dsp_ring *r, const dsp_processor *p, uint32_t b) {
  unsigned idx = dsp_ring_begin(r, b);
  dsp_process(p, r->in[idx], r->out[idx], DSP_BLOCK_FRAMES);
  return dsp_ring_publish(r, b);
}
#endif
