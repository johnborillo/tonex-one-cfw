/* QEMU Cortex-M7 harness for the effects (fw/dsp/reverb.h, fw/dsp/dynamics.h): reads input.bin
 * (stereo interleaved float32), runs the effect in 32-frame blocks, writes out.bin. The effect is
 * compiled like the firmware (-Os, or -O3 with -DFX_O3) inside fx_block() (counted). */
#include <stdint.h>
#include <string.h>
int sh_open(const char *path, int mode); int sh_write(int fd, const void *p, uint32_t n);
int sh_read(int fd, void *p, uint32_t n); void sh_close(int fd); void sh_puts(const char *s);
#include "fx_select.h"
#define MAXF 48000u
static float in[2 * MAXF], L[MAXF], R[MAXF];
#ifdef FX_O3
__attribute__((optimize("O3")))
#endif
__attribute__((noinline, used, section(".a2hot"))) void fx_block(float *l, float *r, unsigned n) { (void)r; FX_PROCESS(l, r, n); }
int main(void) {
  int fd = sh_open("input.bin", 1);
  uint32_t got = sizeof in - (uint32_t)sh_read(fd, in, sizeof in); sh_close(fd);
  unsigned n = got / 8u; n -= n % 32u;
  for (unsigned k = 0; k < n; k++) { L[k] = in[2 * k]; R[k] = in[2 * k + 1]; }
  FX_INIT();
  unsigned calls = 0;
  for (unsigned k = 0; k < n; k += 32, calls++) fx_block(L + k, R + k, 32);
  for (unsigned k = 0; k < n; k++) { in[2 * k] = L[k]; in[2 * k + 1] = R[k]; }
  fd = sh_open("out.bin", 5); sh_write(fd, in, n * 8u); sh_close(fd);
  char b[32] = "calls="; unsigned v = calls, i = 6; char t[12]; int j = 0;
  do { t[j++] = (char)('0' + v % 10u); v /= 10u; } while (v);
  while (j) b[i++] = t[--j];
  b[i++] = '\n'; b[i] = 0; sh_puts(b);
  return 0;
}
