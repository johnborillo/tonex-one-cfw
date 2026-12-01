/* Host (x86) run of the pedal kernel (fw/dsp/nam_a2.h) with runtime weights, as uploaded to the
 * pedal: nam_kernel_host <weights.f32> <in.f32> <out.f32> [block]   (upstream prewarm first).
 * On x86 the C paths run (the M7 assembly options are proven equal on QEMU: tools/qemu_a2). */
#include <stdio.h>
#include <stdlib.h>
#include "nam_a2.h"
static float w[NAM_A2_WEIGHTS];
static nam_a2_state st;
int main(int argc, char **argv) {
  if (argc < 4) return 2;
  unsigned blk = argc > 4 ? (unsigned)atoi(argv[4]) : NAM_A2_BLOCK;
  if (!blk || blk > NAM_A2_BLOCK) return 2;
  FILE *f = fopen(argv[1], "rb");
  if (!f || fread(w, 4, NAM_A2_WEIGHTS, f) != NAM_A2_WEIGHTS) return 3;
  fclose(f);
  FILE *in = fopen(argv[2], "rb"), *out = fopen(argv[3], "wb");
  if (!in || !out) return 4;
  nam_a2_model m = {w, 48000u};
  nam_a2_reset(&st); nam_a2_prewarm(&m, &st);
  float x[NAM_A2_BLOCK], y[NAM_A2_BLOCK]; size_t n;
  while ((n = fread(x, 4, blk, in)) > 0) { nam_a2_block(&m, &st, x, y, (unsigned)n); fwrite(y, 4, n, out); }
  fclose(in); fclose(out);
  return 0;
}
