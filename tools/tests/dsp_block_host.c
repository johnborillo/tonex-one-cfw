/* Host harness for fw/dsp/dsp_block.h. Prints one line per check for the Python test.
 * Usage: dsp_block_host ring <delay_frames> <frames>   simulated processing delay
 *        dsp_block_host words                           conversion vectors on stdin
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "dsp_block.h"

static uint32_t lcg(uint32_t *s) { *s = 1664525u * *s + 1013904223u; return *s; }

static int ring(unsigned delay, unsigned frames) {
  static dsp_ring r; dsp_ring_reset(&r);
  dsp_processor p = {DSP_PROC_BYPASS, 1.0f};
  uint32_t seed = 1, pending = DSP_NO_BLOCK; unsigned due = 0;
  float *x = calloc(frames, sizeof *x);
  for (unsigned n = 0; n < frames; n++) {
    if (pending != DSP_NO_BLOCK && n >= due) { dsp_ring_process(&r, &p, pending); pending = DSP_NO_BLOCK; }
    x[n] = dsp_word_to_float((int32_t)(lcg(&seed) & 0xFFFFFF00u));
    bool done; float y = dsp_ring_frame(&r, x[n], &done);
    float want = n >= DSP_LATENCY_FRAMES ? x[n - DSP_LATENCY_FRAMES] : 0.0f;
    printf("Y %u %d %d\n", n, y == want, y == 0.0f);
    if (done) {
      if (delay == 0) dsp_ring_process(&r, &p, r.completed);
      else { pending = r.completed; due = n + delay; }
    }
  }
  printf("LATE %u\n", r.late);
  free(x);
  return 0;
}

static int words(void) {
  static dsp_ring r; dsp_ring_reset(&r);
  long word; int shift, gain_steps;
  while (scanf("%ld %d %d", &word, &shift, &gain_steps) == 3) {
    dsp_processor p = {gain_steps ? DSP_PROC_GAIN : DSP_PROC_BYPASS, dsp_shift_gain(-gain_steps)};
    float in = dsp_word_to_float((int32_t)word), out;
    dsp_process(&p, &in, &out, 1);
    printf("%ld\n", (long)dsp_float_to_word(out * dsp_shift_gain(shift), &r));
  }
  printf("CLIPS %u NONFINITE %u\n", r.clips, r.nonfinite);
  float inf = __builtin_inff();
  int32_t z = dsp_float_to_word(inf, &r), n = dsp_float_to_word(inf - inf, &r);
  printf("NF %d %d %u\n", z, n, r.nonfinite);
  return 0;
}

int main(int argc, char **argv) {
  if (argc == 4 && !strcmp(argv[1], "ring")) return ring((unsigned)atoi(argv[2]), (unsigned)atoi(argv[3]));
  if (argc == 2 && !strcmp(argv[1], "words")) return words();
  return 2;
}
