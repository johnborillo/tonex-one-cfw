/* QEMU Cortex-M7 replica of the pedal kernel-lab bench (fw/passthrough/kernel_lab.h, !sQxx), masks 00 and 7f:
 * the pedal output CRC must equal this (the chip computes exactly what QEMU computes; x86 can differ by
 * rounding because it fuses a few multiply-adds differently). Used by tools/check_lab_crc.py. */
#include <stdint.h>
#include <string.h>
int sh_open(const char *path, int mode); int sh_read(int fd, void *p, uint32_t n); void sh_close(int fd); void sh_puts(const char *s);
#define NAM_A2_HOT_SECTION ".a2hot"
#define NAM_A2_HAVE_VMAXNM 1
#define NAM_A2_ASM_M7 1
#include "nam_a2.h"
static float w[NAM_A2_WEIGHTS], in[64 * NAM_A2_BLOCK], out[NAM_A2_BLOCK];
static nam_a2_state st;
static uint32_t crc_bytes(uint32_t c, const uint8_t *b, unsigned n) {
  for (unsigned i = 0; i < n; i++) { c ^= b[i]; for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
  return c;
}
int main(void) {
  int fd = sh_open("weights.bin", 1); sh_read(fd, w, sizeof w); sh_close(fd);
  for (unsigned mask = 0; mask < 2; mask++) {
    nam_a2_opts = mask ? 0x7Fu : 0u;
    uint32_t lcg = 12345u;
    for (unsigned i = 0; i < 64u * NAM_A2_BLOCK; i++) { lcg = lcg * 1664525u + 1013904223u; in[i] = (float)(int32_t)lcg * (0.3f / 2147483648.0f); }
    nam_a2_model m = {w, 48000u};
    nam_a2_reset(&st);
    for (unsigned left = NAM_A2_PREWARM; left;) { unsigned k = left < 32 ? left : 32; float z[32] = {0}, j[32]; nam_a2_block_hot(&m, &st, z, j, k); left -= k; }
    uint32_t c = 0xFFFFFFFFu;
    for (unsigned b = 0; b < 64; b++) { nam_a2_block_hot(&m, &st, in + b * NAM_A2_BLOCK, out, NAM_A2_BLOCK); c = crc_bytes(c, (const uint8_t *)out, sizeof out); }
    c ^= 0xFFFFFFFFu;
    char s[24] = "crc=xxxxxxxx\n"; for (int i = 0; i < 8; i++) s[4 + i] = "0123456789abcdef"[(c >> (28 - 4 * i)) & 15u];
    sh_puts(s);
  }
  return 0;
}
