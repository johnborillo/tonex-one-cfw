// ToneX One "pin-ID" RAM firmware.
// Every non-memory GPIO pad (AD_B0, AD_B1, B0, B1, SD_B0 = 70 pads) repeatedly transmits
// its own pad name as 9600-8N1 UART text, all at once. Probe any test pad with a logic
// analyzer, UART-decode it, and you read which RT1061 pad it is.
// Safety: pads are OPEN-DRAIN (can only pull low; "1" = released) with a weak 22k pull-up
// and the weakest drive strength, so nothing can be back-driven high. Flash (SD_B1) and
// SDRAM (EMC) pads are never touched. No USB. After ~60 s it resets the chip -> stock boot.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "bsp/board_api.h"
#include "fsl_device_registers.h"

#define MUX(idx) (*(volatile uint32_t *)(0x401F8014u + 4u * (idx)))
#define PAD(idx) (*(volatile uint32_t *)(0x401F8204u + 4u * (idx)))
// HYS=0 PUS=22k-up(3) PUE=1 PKE=1 ODE=1 SPEED=0 DSE=R0(1) SRE=slow
#define PAD_OD_PU 0xF808u
#define BAUD 9600u
#define NCH 10                       // "XXXXXXXX\r\n"
#ifndef PID_REPS
#define PID_REPS 10400                  // x 12.5 ms ~= 130 s
#endif

typedef struct { GPIO_Type *g; uint8_t bit; uint8_t idx; char name[NCH + 1]; } pin_t;
static pin_t pins[96];
static int npins;

static void add_bank(const char *pfx, int first_idx, GPIO_Type *g, int first_bit, int n) {
  for (int i = 0; i < n; i++) {
    pin_t *p = &pins[npins++];
    p->g = g; p->bit = (uint8_t)(first_bit + i); p->idx = (uint8_t)(first_idx + i);
    char t[16]; int tl = snprintf(t, sizeof t, "%s%02d", pfx, i);
    if (tl > 8) tl = 8;
    memset(p->name, ' ', 8); memcpy(p->name, t, (size_t)tl);
    p->name[8] = '\r'; p->name[9] = '\n'; p->name[10] = 0;
  }
}

// Free-running 24-bit SysTick (core clock) extended to 32 bits. Never stalls: if SysTick
// somehow doesn't count, a bounded spin keeps the loop (and the final reset) moving.
#ifndef PID_BEACON
#define PID_BEACON 0
#endif
#define PB(n) do { if ((n) == PID_BEACON) { __asm volatile("dsb"); \
  SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2); for (;;) {} } } while (0)

static uint32_t g_now, g_last;
static inline uint32_t now(void) {
  uint32_t v = SysTick->VAL;
  g_now += (g_last - v) & 0xFFFFFFu; g_last = v;
  return g_now;
}
static inline void wait_until(uint32_t t) {
  for (uint32_t guard = 0; (int32_t)(now() - t) < 0; guard++)
    if (guard > 2000000u) { g_now = t; break; }
}

int main(void) {
  board_init();   // clocks (600 MHz); built with -DPROBE_SKIP_MPU
  PB(1);

  CCM->CCGR1 |= (3u << 26);   // GPIO1
  CCM->CCGR0 |= (3u << 30);   // GPIO2
  CCM->CCGR2 |= (3u << 26);   // GPIO3

  add_bank("AD_B0_", 42, GPIO1, 0, 16);
  add_bank("AD_B1_", 58, GPIO1, 16, 16);
  add_bank("B0_",    74, GPIO2, 0, 16);
  add_bank("B1_",    90, GPIO2, 16, 16);
  add_bank("SD_B0_", 106, GPIO3, 12, 6);
  // NOTE: adding SD_B1_xx / EMC_41 made the pedal lose power (2026-11-29) - keep them out
  uint32_t m1 = 0, m2 = 0, m3 = 0;
  for (int i = 0; i < npins; i++) {
    pin_t *p = &pins[i];
    p->g->DR |= (1u << p->bit);          // released (idle high) before switching to output
    PAD(p->idx) = PAD_OD_PU;
    MUX(p->idx) = 5u;                     // ALT5 = GPIO
    p->g->GDIR |= (1u << p->bit);
    if (p->g == GPIO1) m1 |= 1u << p->bit; else if (p->g == GPIO2) m2 |= 1u << p->bit; else m3 |= 1u << p->bit;
  }

  PB(2);
  SysTick->CTRL = 0; SysTick->LOAD = 0xFFFFFFu; SysTick->VAL = 0;
  SysTick->CTRL = SysTick_CTRL_CLKSOURCE_Msk | SysTick_CTRL_ENABLE_Msk;   // core clock, no IRQ
  g_last = SysTick->VAL; g_now = 0;
  uint32_t clk = SystemCoreClock ? SystemCoreClock : 600000000u;
  const uint32_t bt = clk / BAUD;
  uint32_t t = now() + bt * 20;

  for (int rep = 0; rep < PID_REPS; rep++) {
    if (rep == 1) PB(3);          // 12 chars @9600 = 12.5 ms -> ~60 s
    for (int c = 0; c < NCH + 2; c++) {           // +2 idle chars between names for resync
      for (int b = 0; b < 10; b++) {              // start, 8 data LSB-first, stop
        uint32_t v1 = 0, v2 = 0, v3 = 0;
        for (int i = 0; i < npins; i++) {
          int bit;
          if (c >= NCH || b == 9) bit = 1;
          else if (b == 0) bit = 0;
          else bit = (pins[i].name[c] >> (b - 1)) & 1;
          if (bit) { if (pins[i].g == GPIO1) v1 |= 1u << pins[i].bit;
                     else if (pins[i].g == GPIO2) v2 |= 1u << pins[i].bit;
                     else v3 |= 1u << pins[i].bit; }
        }
        wait_until(t); t += bt;
        GPIO1->DR = (GPIO1->DR & ~m1) | v1;
        GPIO2->DR = (GPIO2->DR & ~m2) | v2;
        GPIO3->DR = (GPIO3->DR & ~m3) | v3;
      }
    }
  }
  __asm volatile("dsb");
  SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2);     // SYSRESETREQ -> back to stock
  while (1) {}
}
