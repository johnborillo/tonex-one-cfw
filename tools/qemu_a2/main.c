/* QEMU Cortex-M7 harness for fw/dsp/nam_a2.h, compiled exactly like the firmware kernel
 * (-Os + the kernel's O3 pragma, FPv5, hand-written M7 loops). Reads weights.bin (A2-Lite
 * float32) and input.bin (float32 samples) from the host directory, runs the upstream
 * prewarm then 32-frame blocks, writes out.bin (float32 bits). The first semihosting
 * argument after the program name is the kernel option mask (nam_a2_opts). */
#include <stdint.h>
#include <string.h>
int sh_open(const char *path, int mode); int sh_write(int fd, const void *p, uint32_t n);
int sh_read(int fd, void *p, uint32_t n); void sh_close(int fd); void sh_puts(const char *s);
#define NAM_A2_HOT_SECTION ".a2hot"
#define NAM_A2_HAVE_VMAXNM 1
#define NAM_A2_ASM_M7 1
#include "nam_a2.h"

static float weights[NAM_A2_WEIGHTS];
#define MAXN (48000u * 2u)
static float input[MAXN], output[MAXN];
static nam_a2_state st;

static int semi(int op, void *arg) {
  register int r0 __asm("r0") = op; register void *r1 __asm("r1") = arg;
  __asm volatile("bkpt 0xab" : "+r"(r0) : "r"(r1) : "memory");
  return r0;
}
static uint32_t read_file(const char *name, void *dst, uint32_t max) {
  int fd = sh_open(name, 1);                         /* "rb" */
  if (fd < 0) { sh_puts("cannot open "); sh_puts(name); sh_puts("\n"); return 0; }
  uint32_t left = (uint32_t)sh_read(fd, dst, max);   /* returns bytes NOT read */
  sh_close(fd);
  return max - left;
}
static void put_u(const char *k, uint32_t v) {
  char b[16]; int i = 15; b[i] = 0;
  do { b[--i] = (char)('0' + v % 10u); v /= 10u; } while (v);
  sh_puts(k); sh_puts(b + i); sh_puts("\n");
}
int main(void) {
  char cmd[128] = {0}; uint32_t ca[2] = {(uint32_t)cmd, sizeof cmd};
  uint32_t opts = 0, varied = 0;
  if (semi(0x15, ca) == 0) {                         /* SYS_GET_CMDLINE: "prog opts [varied]" */
    const char *p = strchr(cmd, ' ');
    if (p) for (p++; *p >= '0' && *p <= '9'; p++) opts = opts * 10u + (uint32_t)(*p - '0');
    if (p && *p == ' ' && p[1] == 'v') varied = 1;   /* block sizes 1..32 instead of 32 */
  }
#ifdef NAM_A2_HAS_OPTS
  nam_a2_opts = opts;
#endif
  if (read_file("weights.bin", weights, sizeof weights) != sizeof weights) return 2;
  uint32_t n = read_file("input.bin", input, sizeof input) / 4u;
  n -= n % NAM_A2_BLOCK;
  nam_a2_model m = {weights, 48000u};
  nam_a2_reset(&st);
  float zero[NAM_A2_BLOCK] = {0}, junk[NAM_A2_BLOCK];
  uint32_t calls = 0;
  for (uint32_t left = NAM_A2_PREWARM; left;) {      /* upstream prewarm, through the hot entry */
    uint32_t k = left < NAM_A2_BLOCK ? left : NAM_A2_BLOCK;
    nam_a2_block_hot(&m, &st, zero, junk, k); left -= k; calls++;
  }
  for (uint32_t f = 0, k = 7; f < n; f += k, calls++) {
    k = varied ? (k * 13u + 5u) % NAM_A2_BLOCK + 1u : NAM_A2_BLOCK;   /* 1..32, all sizes occur */
    if (k > n - f) k = n - f;
    nam_a2_block_hot(&m, &st, input + f, output + f, k);
  }
  int fd = sh_open("out.bin", 5);                    /* "wb" */
  sh_write(fd, output, n * 4u); sh_close(fd);
  put_u("opts=", opts); put_u("frames=", n); put_u("calls=", calls);
  return 0;
}
