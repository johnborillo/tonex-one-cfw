/* Bare-metal start + ARM semihosting for the QEMU kernel harness. */
#include <stdint.h>
#include <string.h>
extern uint32_t __data_start[], __data_end[], __data_load[], __bss_start[], __bss_end[], __stack_top[];
int main(void);
static int semi(int op, void *arg) {
  register int r0 __asm("r0") = op; register void *r1 __asm("r1") = arg;
  __asm volatile("bkpt 0xab" : "+r"(r0) : "r"(r1) : "memory");
  return r0;
}
__attribute__((noreturn)) void sh_exit(int code) { uint32_t a[2] = {0x20026u, (uint32_t)code}; semi(0x20, a); for (;;) {} }
int sh_open(const char *path, int mode) { uint32_t a[3] = {(uint32_t)path, (uint32_t)mode, (uint32_t)strlen(path)}; return semi(0x01, a); }
int sh_write(int fd, const void *p, uint32_t n) { uint32_t a[3] = {(uint32_t)fd, (uint32_t)p, n}; return semi(0x05, a); }
int sh_read(int fd, void *p, uint32_t n) { uint32_t a[3] = {(uint32_t)fd, (uint32_t)p, n}; return semi(0x06, a); }
void sh_close(int fd) { uint32_t a[1] = {(uint32_t)fd}; semi(0x02, a); }
void sh_puts(const char *s) { semi(0x04, (void *)s); }   /* SYS_WRITE0 */
__attribute__((noreturn)) void Reset_Handler(void) {
  *(volatile uint32_t *)0xE000ED88u |= 0xFu << 20;           /* CPACR: CP10/CP11 full access */
  __asm volatile("dsb\n isb");
  for (uint32_t *s = __data_load, *d = __data_start; d < __data_end;) *d++ = *s++;
  for (uint32_t *d = __bss_start; d < __bss_end;) *d++ = 0;
  sh_exit(main());
}
static void fault(void) { sh_puts("FAULT\n"); sh_exit(99); }
__attribute__((section(".vectors"), used)) const void *vectors[16] = {
  __stack_top, Reset_Handler, fault, fault, fault, fault, fault, 0, 0, 0, 0, fault, fault, 0, fault, fault };
