/* Host replica of the pedal's kernel-lab bench (fw/passthrough/kernel_lab.h, !sQxx): same LCG
 * input, reset + prewarm, 64 blocks of 32 frames, CRC-32 over the output float bits.
 *   lab_crc_host <weights.f32>     prints "crc=xxxxxxxx wcrc=xxxxxxxx"
 * The pedal's crc must equal this: then the chip computes exactly what the host kernel does,
 * which tools/nam_conformance.py compares with official NAM. */
#include <stdio.h>
#include <stdint.h>
#include "nam_a2.h"
static float w[NAM_A2_WEIGHTS], in[64 * NAM_A2_BLOCK], out[NAM_A2_BLOCK];
static nam_a2_state st;
static uint32_t crc_bytes(uint32_t c, const uint8_t *b, unsigned n) {
  for (unsigned i = 0; i < n; i++) { c ^= b[i]; for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
  return c;
}
int main(int argc, char **argv) {
  if (argc != 2) return 2;
  FILE *f = fopen(argv[1], "rb");
  if (!f || fread(w, 4, NAM_A2_WEIGHTS, f) != NAM_A2_WEIGHTS) return 3;
  fclose(f);
  uint32_t lcg = 12345u;
  for (unsigned i = 0; i < 64u * NAM_A2_BLOCK; i++) { lcg = lcg * 1664525u + 1013904223u; in[i] = (float)(int32_t)lcg * (0.3f / 2147483648.0f); }
  nam_a2_model m = {w, 48000u};
  nam_a2_reset(&st); nam_a2_prewarm(&m, &st);
  uint32_t c = 0xFFFFFFFFu;
  for (unsigned b = 0; b < 64; b++) { nam_a2_block(&m, &st, in + b * NAM_A2_BLOCK, out, NAM_A2_BLOCK); c = crc_bytes(c, (const uint8_t *)out, sizeof out); }
  printf("crc=%08lx wcrc=%08lx\n", (unsigned long)(c ^ 0xFFFFFFFFu), (unsigned long)(crc_bytes(0xFFFFFFFFu, (const uint8_t *)w, sizeof w) ^ 0xFFFFFFFFu));
  return 0;
}
