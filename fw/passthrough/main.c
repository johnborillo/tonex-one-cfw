/*
 * The MIT License (MIT)
 *
 * Copyright (c) 2019 Ha Thach (tinyusb.org)
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in
 * all copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
 * THE SOFTWARE.
 *
 */

#include "bsp/board_api.h"
#include "tusb.h"

//--------------------------------------------------------------------+
// MACRO CONSTANT TYPEDEF PROTYPES
//--------------------------------------------------------------------+

/* Blink pattern
 * - 250 ms  : device not mounted
 * - 1000 ms : device mounted
 * - 2500 ms : device is suspended
 */
enum {
  BLINK_NOT_MOUNTED = 250,
  BLINK_MOUNTED     = 1000,
  BLINK_SUSPENDED   = 2500,
};

static uint32_t blink_interval_ms = BLINK_NOT_MOUNTED;
static bool     blink_enable      = true;

void led_blinking_task(void);
void cdc_task(void);

/*------------- MAIN -------------*/
// ToneX RAM-probe debug beacon: SYSRESETREQ (full chip reset -> ROM boots stock
// firmware -> device returns as 1963:00d1). Reaching a beacon => that stage completed.
#ifdef BEACON
#define _AIRCR (*(volatile uint32_t *)0xE000ED0C)
#define BEACON_HIT(n) do { if ((n) == BEACON) { __asm volatile("dsb"); \
  _AIRCR = (0x5FAUL << 16) | (1UL << 2); __asm volatile("dsb"); for (;;) {} } } while (0)
#else
#define BEACON_HIT(n)
#endif

// ================= ToneX LPI2C scanner (milestone 2) =================
#include <stdarg.h>
#include <stdio.h>
#include "fsl_iomuxc.h"
static char g_report[4096];
static int g_rlen;
__attribute__((format(printf, 1, 2), unused)) static void rp(const char *fmt, ...) {
  va_list ap; va_start(ap, fmt);
  int n = vsnprintf(g_report + g_rlen, sizeof(g_report) - g_rlen, fmt, ap);
  if (n > 0) g_rlen += n;
  va_end(ap);
}

#define I2C_PADCFG 0xF8B0u  // open-drain + 22k pull-up + fast
static void lpi2c_cfg(LPI2C_Type *L) {
  L->MCR = LPI2C_MCR_RST_MASK; L->MCR = 0;
  L->MCFGR1 = LPI2C_MCFGR1_PRESCALE(6);  // /64 -> SCL ~tens of kHz regardless of source
  L->MCCR0 = LPI2C_MCCR0_CLKLO(20) | LPI2C_MCCR0_CLKHI(10) |
             LPI2C_MCCR0_SETHOLD(10) | LPI2C_MCCR0_DATAVD(5);
  L->MFCR = 0;
  L->MCR = LPI2C_MCR_MEN_MASK;
}
// returns true if a slave ACKs at 7-bit address a
__attribute__((unused)) static bool lpi2c_ack(LPI2C_Type *L, uint8_t a) {
  L->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK;  // flush FIFOs
  L->MSR = 0x00007F00u;                               // clear w1c flags
  L->MTDR = LPI2C_MTDR_CMD(4) | LPI2C_MTDR_DATA((uint32_t)(a << 1));  // START + addr(W)
  L->MTDR = LPI2C_MTDR_CMD(2);                         // STOP
  uint32_t to = 0, s;
  do { s = L->MSR; }
  while (!(s & (LPI2C_MSR_NDF_MASK | LPI2C_MSR_SDF_MASK | LPI2C_MSR_ALF_MASK)) && ++to < 400000u);
  bool ack = (s & LPI2C_MSR_SDF_MASK) && !(s & LPI2C_MSR_NDF_MASK);
  if (s & LPI2C_MSR_NDF_MASK) L->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK;
  L->MSR = 0x00007F00u;
  return ack;
}
// read one 8-bit register `reg` from 7-bit addr; returns byte 0..255 or -1 on NACK/timeout
static int lpi2c_rdreg(LPI2C_Type *L, uint8_t addr, uint8_t reg) {
  L->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK;
  L->MSR = 0x00007F00u;
  L->MTDR = LPI2C_MTDR_CMD(4) | LPI2C_MTDR_DATA((uint32_t)(addr << 1));        // START + addr(W)
  L->MTDR = LPI2C_MTDR_CMD(0) | LPI2C_MTDR_DATA(reg);                          // TX reg index
  L->MTDR = LPI2C_MTDR_CMD(4) | LPI2C_MTDR_DATA((uint32_t)((addr << 1) | 1u)); // repeated START + addr(R)
  L->MTDR = LPI2C_MTDR_CMD(1) | LPI2C_MTDR_DATA(0);                            // RX 1 byte
  // The TX FIFO holds 4 commands: a 5th write while it is full is lost, and before 2026-12-03 the
  // STOP was, so every read ran to its loop timeout (~17 ms idle, 2-3 s per !Q at 85-90% DSP load).
  for (uint32_t to = 0; (L->MFSR & LPI2C_MFSR_TXCOUNT_MASK) >= 4u && !(L->MSR & LPI2C_MSR_NDF_MASK)
       && ++to < 400000u;) {}
  L->MTDR = LPI2C_MTDR_CMD(2);                                                 // STOP
  uint32_t to = 0; int val = -1;
  for (;;) {
    uint32_t s = L->MSR;
    if (s & LPI2C_MSR_NDF_MASK) { val = -1; break; }
    if (s & LPI2C_MSR_RDF_MASK) { val = (int)(L->MRDR & 0xFFu); }
    if (s & LPI2C_MSR_SDF_MASK) break;
    if (++to > 400000u) break;
  }
  if (val < 0) L->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK;
  L->MSR = 0x00007F00u;
  return val;
}
#ifdef TONEX_DSP   /* WDOG1 service sequence (dsp_wdog_feed, defined later in dsp_transport.h) */
#define CDC_WAIT_FEED() do { *(volatile uint16_t *)0x400B8002u = 0x5555u; *(volatile uint16_t *)0x400B8002u = 0xAAAAu; } while (0)
#endif
#include "eeprom_readonly.h"
// ================= Milestone 3: SAI1 <-> AK4619 audio passthrough =================
// IK's design (from snapshots): SAI1 is clock master. Audio PLL -> SAI1 clock root ->
// MCLK OUT on B0_13 (GPR1 SAI1_MCLK_DIR=1), RX_BCLK B0_15, RX_SYNC B0_14 (outputs),
// RX_DATA00 B1_00 <- codec SDTO, TX_DATA00 B1_01 -> codec SDIN; TX synchronous to RX.
// Codec (LPI2C2 SD_B1_11/10 @0x10): TDM128 MSB-justified, 32-bit slots,
// MCLK = 256fs. fs = 44.1 kHz -> MCLK 11.2896 MHz.
// SAFETY: output starts MUTED; 'o' enables passthrough at -12 dB. CDC commands:
//   a/b/c/d/e/f = frame variants (see fmt[]), p = flip BCLK polarity, o = output on/off,
//   1..8 = route input slot N to every output slot, 0 = straight slot-to-slot,
//   g/] = louder, [ = quieter; l+06/l-12 = explicit gain, O0/O1 = output off/on,
//   v18..v90 = paired DAC volume (0..-60 dB), z001..z999 = timeout minutes,
//   A/R = reapply verified board profile (muted), q = quit (reset to stock)
#include "fsl_device_registers.h"
#include "fsl_clock.h"
#include "board_audio.h"

#define AK_ADDR 0x10
typedef struct { char id; uint8_t slots, sywd, fse; const char *desc; } fmt_t;
static const fmt_t fmt[] = {
  {'a', 4, 32, 0, "4x32 sync=1slot FSE=0"},
  {'b', 4,  1, 0, "4x32 sync=1bit  FSE=0"},
  {'c', 4,  1, 1, "4x32 sync=1bit  FSE=1"},
  {'d', 8, 32, 0, "8x32 sync=1slot FSE=0"},
  {'e', 8,  1, 1, "8x32 sync=1bit  FSE=1"},
  {'f', 2, 32, 0, "2x32 sync=1slot FSE=0 (I2S-like)"},
};
static volatile const fmt_t *g_fmt = &fmt[0];
static volatile int g_txfse = 0, g_bcp = 1, g_out = 0, g_route = 0, g_shift = AUDIO_DEFAULT_SHIFT, g_tone = 0;
static bool g_audio_ready;
static uint32_t g_codec_errors;
static uint32_t g_timeout_ms = 20u * 60u * 1000u;
static uint8_t g_output_volume = 0x18;
static volatile uint32_t g_clips;
static const int16_t sine32[32] = {0,1598,3135,4551,5793,6811,7568,8035,8192,8035,7568,6811,5793,4551,3135,1598,
                                   0,-1598,-3135,-4551,-5793,-6811,-7568,-8035,-8192,-8035,-7568,-6811,-5793,-4551,-3135,-1598};
static volatile uint32_t g_ph;
// GPIO pads IK configured in GPIO mode (from the stock IOMUX snapshot): output-mute / PDN suspects
static const struct { const char *n; GPIO_Type *g; uint8_t bit; uint16_t idx; } CP[] = {
  {"AD_B0_03", GPIO1, 3, 45}, {"AD_B0_04", GPIO1, 4, 46}, {"AD_B0_05", GPIO1, 5, 47},
  {"AD_B0_09", GPIO1, 9, 51}, {"B1_03", GPIO2, 19, 93}, {"B1_08", GPIO2, 24, 98},
  {"SD_B1_04", GPIO3, 4, 116}, {"SD_B1_05", GPIO3, 5, 117} };
#define NCP (sizeof CP / sizeof CP[0])
static char cp_state[NCP];   // 'z' released, 'H' driven high, 'L' driven low
static void pad_drive(int idx, char st) {       // any pad by IOMUX index -> GPIO, weak drive
  GPIO_Type *G; int bit;
  if (idx < 32) { G = GPIO4; bit = idx; } else if (idx < 42) { G = GPIO3; bit = 18 + idx - 32; }
  else if (idx < 74) { G = GPIO1; bit = idx - 42; } else if (idx < 106) { G = GPIO2; bit = idx - 74; }
  else if (idx < 112) { G = GPIO3; bit = 12 + idx - 106; } else if (idx < 124) { G = GPIO3; bit = idx - 112; }
  else return;
  uint32_t m = 1u << bit;
  *(volatile uint32_t *)(0x401F8204u + 4u * idx) = 0x1088u;
  if (st == 'H') { G->DR |= m; G->GDIR |= m; } else if (st == 'L') { G->DR &= ~m; G->GDIR |= m; } else G->GDIR &= ~m;
  *(volatile uint32_t *)(0x401F8014u + 4u * idx) = 5u; // establish output latch before exposing GPIO
}
// IK's QTIMER pads: drive a 50% square wave on one of them (charge-pump-clock hypothesis)
static const struct { TMR_Type *t; uint8_t ch; uint8_t gate; uint32_t mux, pad; } QP[12] = {
  {TMR3, 0, 15, 0x401F80FCu, 0x401F82ECu}, {TMR3, 1, 15, 0x401F8100u, 0x401F82F0u},   // a AD_B1_00, b AD_B1_01
  {TMR3, 2, 15, 0x401F8104u, 0x401F82F4u}, {TMR3, 3, 15, 0x401F8108u, 0x401F82F8u},   // c AD_B1_02, d AD_B1_03
  {TMR2, 0, 14, 0x401F8148u, 0x401F8338u}, {TMR2, 1, 14, 0x401F814Cu, 0x401F833Cu},   // e B0_03,    f B0_04
  {TMR2, 2, 14, 0x401F8150u, 0x401F8340u}, {TMR2, 3, 14, 0x401F81A0u, 0x401F8390u},   // g B0_05,    h B1_09
  {TMR4, 0,  8, 0x401F8160u, 0x401F8350u}, {TMR4, 1,  8, 0x401F8164u, 0x401F8354u},   // i B0_09,    j B0_10
  {TMR4, 2,  8, 0x401F8168u, 0x401F8358u}, {TMR4, 3,  8, 0x401F81A8u, 0x401F8398u} }; // k B0_11,    l B1_11
static const struct { GPIO_Type *g; uint8_t bit; } QG[12] = {
  {GPIO1,16},{GPIO1,17},{GPIO1,18},{GPIO1,19},{GPIO2,3},{GPIO2,4},{GPIO2,5},{GPIO2,25},{GPIO2,9},{GPIO2,10},{GPIO2,11},{GPIO2,27} };
static const uint16_t qcmp[7] = {0, 1499, 749, 299, 149, 74, 36};   // off, 50k,100k,250k,500k,1M,2M (IPG 150 MHz)
static void qt_clock_d(unsigned k, unsigned fi, int strong) {
  if (k >= 12 || fi >= 7) return;
  TMR_Type *T = QP[k].t; unsigned c = QP[k].ch;
  CCM->CCGR6 |= (3u << (2 * QP[k].gate));
  T->CHANNEL[c].CTRL = 0; T->CHANNEL[c].SCTRL = 0;
  if (fi == 0) { *(volatile uint32_t *)QP[k].mux = 5u; return; }        // back to GPIO (input)
  T->CHANNEL[c].SCTRL = TMR_SCTRL_OEN_MASK;
  T->CHANNEL[c].LOAD = 0; T->CHANNEL[c].CNTR = 0;
  T->CHANNEL[c].COMP1 = qcmp[fi]; T->CHANNEL[c].CMPLD1 = qcmp[fi];
  T->CHANNEL[0].ENBL |= (uint16_t)(1u << c);
  T->CHANNEL[c].CTRL = TMR_CTRL_CM(1) | TMR_CTRL_PCS(8) | TMR_CTRL_LENGTH_MASK | TMR_CTRL_OUTMODE(3);
  *(volatile uint32_t *)QP[k].pad = strong ? 0x10B0u : 0x1088u;         // strong: charge pumps need current
  *(volatile uint32_t *)QP[k].mux = 1u;                                 // ALT1 = QTIMER
}
static void qt_clock(unsigned k, unsigned fi) { qt_clock_d(k, fi, 0); }
// Variable-duty hardware PWM on timer pin k (strong drive). hi/lo = IP-clock (150 MHz) counts of the
// high and low phases; toggles OFLAG using alternating compare registers (OUTMODE 4). hi=lo=0 -> off.
static void qt_pwm(unsigned k, uint16_t hi, uint16_t lo) {
  if (k >= 12) return;
  TMR_Type *T = QP[k].t; unsigned c = QP[k].ch;
  CCM->CCGR6 |= (3u << (2 * QP[k].gate));
  T->CHANNEL[c].CTRL = 0; T->CHANNEL[c].SCTRL = 0;
  if (hi == 0 && lo == 0) { *(volatile uint32_t *)QP[k].mux = 5u; return; }
  T->CHANNEL[c].LOAD = 0; T->CHANNEL[c].CNTR = 0;
  T->CHANNEL[c].COMP1 = hi; T->CHANNEL[c].CMPLD1 = hi;
  T->CHANNEL[c].COMP2 = lo; T->CHANNEL[c].CMPLD2 = lo;
  T->CHANNEL[c].CSCTRL = TMR_CSCTRL_CL1(1) | TMR_CSCTRL_CL2(1);         // reload each compare from its CMPLD
  T->CHANNEL[c].SCTRL = TMR_SCTRL_OEN_MASK;
  T->CHANNEL[0].ENBL |= (uint16_t)(1u << c);
  T->CHANNEL[c].CTRL = TMR_CTRL_CM(1) | TMR_CTRL_PCS(8) | TMR_CTRL_LENGTH_MASK | TMR_CTRL_OUTMODE(4);
  *(volatile uint32_t *)QP[k].pad = 0x10B0u;
  *(volatile uint32_t *)QP[k].mux = 1u;
}
// HISTORICAL, DISPROVED rail hypothesis: SD_B1_08 LOW resets the pedal.
// Retained diagnostic only; actual rail enable is AD_B0_00 HIGH (board_audio.h).
static void rails_softstart(uint32_t ramp_ms) {
  volatile uint32_t *mux = (volatile uint32_t *)(0x401F8014u + 4u * 120u), *pad = (volatile uint32_t *)(0x401F8204u + 4u * 120u);
  const uint32_t m = 1u << 8;
  GPIO3->DR |= m; *pad = 0x10B0u; *mux = 5u; GPIO3->GDIR |= m;      // start: driven HIGH (rails off)
  const uint32_t period_us = 50, steps = ramp_ms * 1000u / period_us;
  const uint32_t cyc_us = SystemCoreClock / 1000000u;
  for (uint32_t k = 0; k < steps; k++) {
    uint32_t on_us = 1 + (period_us - 1) * k / steps;                // low (=on) time grows 1 -> 50 us
    GPIO3->DR &= ~m; for (volatile uint32_t d = 0; d < on_us * cyc_us / 4; d++) {}
    if (on_us < period_us) { GPIO3->DR |= m; for (volatile uint32_t d = 0; d < (period_us - on_us) * cyc_us / 4; d++) {} }
  }
  GPIO3->DR &= ~m;                                                    // fully on
}
// Bit-banged square wave on a pad (GPIO), blocking, for `ms` milliseconds at roughly `khz` kHz.
static void bitbang_clock(int idx, uint32_t khz, uint32_t ms) {
  GPIO_Type *G; int bit;
  if (idx < 32) { G = GPIO4; bit = idx; } else if (idx < 42) { G = GPIO3; bit = 18 + idx - 32; }
  else if (idx < 74) { G = GPIO1; bit = idx - 42; } else if (idx < 106) { G = GPIO2; bit = idx - 74; }
  else if (idx < 112) { G = GPIO3; bit = 12 + idx - 106; } else { G = GPIO3; bit = idx - 112; }
  uint32_t m = 1u << bit;
  *(volatile uint32_t *)(0x401F8204u + 4u * (unsigned)idx) = 0x10B0u;   // normal drive (charge pumps need current)
  *(volatile uint32_t *)(0x401F8014u + 4u * (unsigned)idx) = 5u; G->GDIR |= m;
  uint32_t half = SystemCoreClock / (2000u * khz);                       // core cycles per half period
  uint32_t n = khz * ms;                                                  // full periods
  SysTick->CTRL = 0; SysTick->LOAD = 0xFFFFFFu; SysTick->VAL = 0; SysTick->CTRL = 5u;
  uint32_t last = SysTick->VAL, acc = 0;
  for (uint32_t i = 0; i < 2 * n; i++) {
    G->DR ^= m;
    uint32_t target = acc + half;
    while (1) { uint32_t v = SysTick->VAL; acc += (last - v) & 0xFFFFFFu; last = v; if ((int32_t)(acc - target) >= 0) break; }
  }
  G->GDIR &= ~m;
  SysTick_Config(SystemCoreClock / 1000);                                 // restore the 1 ms tick
}
static void cp_set(unsigned k, char st) {
  GPIO_Type *G = CP[k].g; uint32_t m = 1u << CP[k].bit;
  *(volatile uint32_t *)(0x401F8204u + 4u * CP[k].idx) = 0x1088u;   // weakest drive: safe if contended
  if (st == 'H') { G->DR |= m; G->GDIR |= m; } else if (st == 'L') { G->DR &= ~m; G->GDIR |= m; } else G->GDIR &= ~m;
  *(volatile uint32_t *)(0x401F8014u + 4u * CP[k].idx) = 5u;
  cp_state[k] = st;
}
static volatile uint32_t g_slot, g_frames, g_rxerr, g_txerr, g_peak[8], g_lowor[8], g_opeak[8];
static volatile int g_mix = 0, g_tlvl = 0, g_tf = 0, g_pat = 0;
#define CAPN 4096
#ifdef TONEX_DSP_A2
__attribute__((section(".dtcm_hi")))   // A2 builds: frees 32 KB of loaded DTCM (FlexRAM-checked use)
#endif
static int32_t g_cap[CAPN][2];               // [n][0] = input slot1, [n][1] = output slot1 (32-bit words)
static volatile int g_capstate = 0, g_capn = 0;   // 0 idle, 1 armed (waits for a strum), 2 capturing, 3 done
static const int8_t opat[][4] = {{1,1,1,1}, {1,0,0,0}, {0,1,0,0}, {0,0,1,0}, {0,0,0,1}, {1,1,-1,-1}, {1,-1,0,0}, {0,0,1,-1}, {1,0,-1,0}, {0,1,0,-1}};
#define NPAT (sizeof opat / sizeof opat[0])
static const uint32_t tinc[] = {65536, 32768, 16384, 8192, 4096};   /* 1378, 689, 345, 172, 86 Hz */

/* Audio by eDMA (2026-12-01). Two DMA channels move every SAI word between the FIFOs and two
 * 64-word rings in DTCM; the RX channel interrupts at each half (32 words = 8 frames of 4 slots),
 * and the audio code processes that half into the same half of the TX ring. TX plays it one ring
 * later, so the interrupt has ~27 words (~140 us at 48 kHz) to fill it, instead of the 8 words
 * (42 us) the FIFO-only path had: short interrupt-off windows (USB, flash, thread code) no longer
 * underrun the output. Cost: +~30 words (~0.16 ms) latency. A missed half counts as a TX error
 * (and trips the DSP guard), exactly like a FIFO underrun did. FIFO errors are still checked. */
#define AUD_RING 64u
#define AUD_DMA_RX 0u                          /* channel 0: its interrupt is DMA0_DMA16_IRQn */
#define AUD_DMA_TX 1u
#define AUDIO_IRQn DMA0_DMA16_IRQn
static volatile int32_t g_rx_ring[AUD_RING] __attribute__((aligned(32)));
static volatile int32_t g_tx_ring[AUD_RING] __attribute__((aligned(32)));
static unsigned g_aud_half;                    /* the half the next interrupt should find complete */
static void aud_dma_stop(void) {
  CLOCK_EnableClock(kCLOCK_Dma);               /* first call is at boot: never touch a clock-gated eDMA */
  NVIC_DisableIRQ(AUDIO_IRQn);
  DMA0->CERQ = AUD_DMA_RX; DMA0->CERQ = AUD_DMA_TX;
  for (int t = 0; t < 10000 && ((DMA0->TCD[AUD_DMA_RX].CSR | DMA0->TCD[AUD_DMA_TX].CSR) & DMA_CSR_ACTIVE_MASK); t++) {}
  DMA0->CINT = AUD_DMA_RX;
  NVIC_ClearPendingIRQ(AUDIO_IRQn);
}
static void aud_dma_tcd(unsigned ch, uint32_t saddr, int16_t soff, int32_t slast, uint32_t daddr, int16_t doff,
                        int32_t dlast, uint16_t csr) {
  DMA0->TCD[ch].CSR = 0;
  DMA0->TCD[ch].SADDR = saddr; DMA0->TCD[ch].SOFF = (uint16_t)soff;
  DMA0->TCD[ch].ATTR = DMA_ATTR_SSIZE(2) | DMA_ATTR_DSIZE(2);     /* 32-bit words */
  DMA0->TCD[ch].NBYTES_MLNO = 4u;                                 /* one word per SAI request */
  DMA0->TCD[ch].SLAST = slast;
  DMA0->TCD[ch].DADDR = daddr; DMA0->TCD[ch].DOFF = (uint16_t)doff;
  DMA0->TCD[ch].CITER_ELINKNO = AUD_RING; DMA0->TCD[ch].BITER_ELINKNO = AUD_RING;
  DMA0->TCD[ch].DLAST_SGA = dlast;
  DMA0->TCD[ch].CSR = csr;
}
/* SAI stopped (RE/TE off): rings cleared, both channels armed from index 0 */
static void aud_dma_arm(void) {
  CLOCK_EnableClock(kCLOCK_Dma);
  DMA0->CERR = DMA_CERR_CAEI_MASK;             /* no stale error flags */
  for (unsigned i = 0; i < AUD_RING; i++) { g_rx_ring[i] = 0; g_tx_ring[i] = 0; }
  DMAMUX->CHCFG[AUD_DMA_RX] = 0; DMAMUX->CHCFG[AUD_DMA_TX] = 0;
  aud_dma_tcd(AUD_DMA_RX, (uint32_t)&SAI1->RDR[0], 0, 0, (uint32_t)g_rx_ring, 4, -(int32_t)(4u * AUD_RING),
              DMA_CSR_INTHALF_MASK | DMA_CSR_INTMAJOR_MASK);
  aud_dma_tcd(AUD_DMA_TX, (uint32_t)g_tx_ring, 4, -(int32_t)(4u * AUD_RING), (uint32_t)&SAI1->TDR[0], 0, 0, 0);
  DMAMUX->CHCFG[AUD_DMA_RX] = DMAMUX_CHCFG_SOURCE(19) | DMAMUX_CHCFG_ENBL_MASK;   /* SAI1 RX */
  DMAMUX->CHCFG[AUD_DMA_TX] = DMAMUX_CHCFG_SOURCE(20) | DMAMUX_CHCFG_ENBL_MASK;   /* SAI1 TX */
  g_aud_half = 0;
  DMA0->CINT = AUD_DMA_RX; NVIC_ClearPendingIRQ(AUDIO_IRQn);
  DMA0->SERQ = AUD_DMA_RX; DMA0->SERQ = AUD_DMA_TX;
}

#ifdef TONEX_DSP
#include "dsp_transport.h"
#endif

static void audio_plain(const volatile int32_t *rx, volatile int32_t *tx, unsigned words) {
  I2S_Type *S = SAI1;
  uint32_t ns = g_fmt->slots;
  for (unsigned c = 0; c + 16u <= words; c += 16u) {
    int32_t in[16];
    for (int i = 0; i < 16; i++) in[i] = rx[c + (unsigned)i];
    for (int i = 0; i < 16; i++) {
      uint32_t sl = g_slot;
      int32_t v = in[i] >> 8;                                // 24-bit sample, MSB-aligned
      uint32_t a = (uint32_t)(v < 0 ? -v : v);
      if (a > g_peak[sl]) g_peak[sl] = a;
      g_lowor[sl] |= (uint32_t)in[i] & 0xFFu;                // padding bits: must stay 0 if aligned
      int64_t o = 0;
      int64_t tone = (int64_t)sine32[(g_ph >> 16) & 31] * 65536;
      tone = g_tlvl >= 0 ? tone >> g_tlvl : tone * (1LL << (-g_tlvl)); // signed multiplication avoids negative-shift UB
      if (tone > 0x7FFFFF00LL) tone = 0x7FFFFF00LL; else if (tone < -0x7FFFFF00LL) tone = -0x7FFFFF00LL;
      if (sl == ns - 1) g_ph += tinc[g_tf];
      if (g_out) {
        int32_t src = in[i];
        if (g_route >= 0) {                                  // same frame's chosen slot
          int base = i - (int)sl;
          int k = base + g_route;
          src = (base >= 0 && k < 16 && g_route < (int)ns) ? in[k] : 0;
        }
        o = g_shift >= 0 ? (int64_t)(src >> g_shift) : (int64_t)src * (1LL << (-g_shift));
      }
      if (g_tone) o = g_mix ? o + (tone >> 3) : tone;        // mix: tone at -30 dBFS under the guitar
      if (sl < 4) o *= opat[g_pat][sl];                      // per-output-slot sign/mute pattern
      if (o > 0x7FFFFF00LL) { o = 0x7FFFFF00LL; g_clips++; }
      else if (o < -0x7FFFFF00LL) { o = -0x7FFFFF00LL; g_clips++; }
      { uint32_t oa = (uint32_t)((o < 0 ? -o : o) >> 8); if (oa > g_opeak[sl]) g_opeak[sl] = oa; }
      tx[c + (unsigned)i] = (int32_t)o;
      if (sl == 0) {
        if (g_capstate == 1 && a > 200000u) { g_capstate = 2; g_capn = 0; }
        if (g_capstate == 2) { g_cap[g_capn][0] = in[i]; g_cap[g_capn][1] = (int32_t)o; if (++g_capn >= CAPN) g_capstate = 3; }
      }
      if (++g_slot >= ns) { g_slot = 0; g_frames++; }
    }
  }
  if (S->RCSR & I2S_RCSR_FEF_MASK) { S->RCSR |= I2S_RCSR_FEF_MASK; g_rxerr++; }
  if (S->TCSR & I2S_TCSR_FEF_MASK) { S->TCSR |= I2S_TCSR_FEF_MASK; g_txerr++; }
  __DSB();
}

/* RX half complete: process it into the same half of the TX ring */
void DMA0_DMA16_IRQHandler(void) {
  DMA0->CINT = AUD_DMA_RX;
  uint32_t citer = DMA0->TCD[AUD_DMA_RX].CITER_ELINKNO & 0x7FFFu;
  unsigned done = citer <= AUD_RING / 2u ? 0u : 1u;     /* DMA now writing the second half -> first is complete */
  if (done != g_aud_half) {                             /* a half went by unprocessed: TX replays a stale half */
    g_txerr++;
#ifdef TONEX_DSP
    if (g_dsp_mode) dsp_guard_trip();
#endif
  }
  g_aud_half = done ^ 1u;
  const volatile int32_t *rx = &g_rx_ring[done * (AUD_RING / 2u)];
  volatile int32_t *tx = &g_tx_ring[done * (AUD_RING / 2u)];
#ifdef TONEX_DSP
  if (g_dsp_mode) { dsp_sai_isr(rx, tx, AUD_RING / 2u); return; }
#endif
  audio_plain(rx, tx, AUD_RING / 2u);
}

static bool ak_w(uint8_t r, uint8_t v) {
  LPI2C2->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK; LPI2C2->MSR = 0x7F00u;
  LPI2C2->MTDR = LPI2C_MTDR_CMD(4) | (AK_ADDR << 1);
  LPI2C2->MTDR = LPI2C_MTDR_CMD(0) | r;
  LPI2C2->MTDR = LPI2C_MTDR_CMD(0) | v;
  LPI2C2->MTDR = LPI2C_MTDR_CMD(2);
  for (uint32_t to = 0; !(LPI2C2->MSR & (LPI2C_MSR_SDF_MASK | LPI2C_MSR_NDF_MASK)) && to < 400000u; to++) {}
  uint32_t status = LPI2C2->MSR;
  bool ok = (status & LPI2C_MSR_SDF_MASK) && !(status & (LPI2C_MSR_NDF_MASK | LPI2C_MSR_ALF_MASK | LPI2C_MSR_FEF_MASK | LPI2C_MSR_PLTF_MASK));
  if (!ok) g_codec_errors++;
  LPI2C2->MSR = 0x7F00u;
  return ok;
}

static void audio_wait_ms(uint32_t duration) {
  uint32_t started = tusb_time_millis_api();
  while ((uint32_t)(tusb_time_millis_api() - started) < duration) tud_task();
}

static bool codec_verify(bool reset, bool soft_muted) {
  bool ok = true;
  for (uint8_t r = 0; r <= 0x14; r++) {
    if (r == 0x0c) continue; // reserved
    uint8_t expected = board_codec[r];
    if (r == 0x00 && reset) expected = 0x36;
    if (r == 0x14 && soft_muted) expected |= 0x30;
    if (lpi2c_rdreg(LPI2C2, AK_ADDR, r) != expected) { g_codec_errors++; ok = false; }
  }
  return ok;
}
static void clocks_init(void) {
  const clock_audio_pll_config_t pll = {.loopDivider = 30, .postDivider = 1,
                                        .numerator = 1056, .denominator = 10000};  // 722.5344 MHz
  CLOCK_InitAudioPll(&pll);
  CLOCK_SetMux(kCLOCK_Sai1Mux, 2);          // PLL4
  CLOCK_SetDiv(kCLOCK_Sai1PreDiv, 3);       // /4
  CLOCK_SetDiv(kCLOCK_Sai1Div, 15);         // /16 -> 11.2896 MHz = 256 x 44.1 kHz
  CLOCK_EnableClock(kCLOCK_Sai1);
  IOMUXC_SetSaiMClkClockSource(IOMUXC_GPR, kIOMUXC_GPR_SAI1MClk1Sel, 0);   // MCLK1 = SAI1 root
  IOMUXC_EnableMode(IOMUXC_GPR, kIOMUXC_GPR_SAI1MClkOutputDir, true);     // MCLK pin = output
}
static void pins_init(void) {
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_01_GPIO2_IO01, 0U);                     // timer pin: input only
  GPIO2->GDIR &= ~(1u << 1);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_13_SAI1_MCLK, 0U);       IOMUXC_SetPinConfig(IOMUXC_GPIO_B0_13_SAI1_MCLK, 0x10B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_14_SAI1_RX_SYNC, 0U);    IOMUXC_SetPinConfig(IOMUXC_GPIO_B0_14_SAI1_RX_SYNC, 0x10B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_15_SAI1_RX_BCLK, 0U);    IOMUXC_SetPinConfig(IOMUXC_GPIO_B0_15_SAI1_RX_BCLK, 0x10B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B1_00_SAI1_RX_DATA00, 0U);  IOMUXC_SetPinConfig(IOMUXC_GPIO_B1_00_SAI1_RX_DATA00, 0x10B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B1_01_SAI1_TX_DATA00, 0U);  IOMUXC_SetPinConfig(IOMUXC_GPIO_B1_01_SAI1_TX_DATA00, 0x10B0u);
}

static void sai_start(void) {
  I2S_Type *S = SAI1;
  aud_dma_stop();
  S->RCSR = 0; S->TCSR = 0;
  for (int t = 0; t < 100000 && ((S->RCSR & I2S_RCSR_RE_MASK) || (S->TCSR & I2S_TCSR_TE_MASK)); t++) {}
  S->TCSR = I2S_TCSR_SR_MASK | I2S_TCSR_FR_MASK; S->TCSR = 0;
  S->RCSR = I2S_RCSR_SR_MASK | I2S_RCSR_FR_MASK; S->RCSR = 0;
  uint32_t ns = g_fmt->slots, sywd = g_fmt->sywd, fse = g_fmt->fse;
  uint32_t r2 = I2S_RCR2_MSEL(1) | I2S_RCR2_BCD(1) | I2S_RCR2_DIV(0) | (g_bcp ? I2S_RCR2_BCP_MASK : 0);  // BCLK = MCLK/2
  uint32_t r4 = I2S_RCR4_FRSZ(ns - 1) | I2S_RCR4_SYWD(sywd - 1) | I2S_RCR4_MF(1) | I2S_RCR4_FSE(fse) | I2S_RCR4_FSD(1)
              | I2S_RCR4_FCONT_MASK;   // on FIFO error, resume at the same slot (keeps channel alignment)
  uint32_t r5 = I2S_RCR5_WNW(31) | I2S_RCR5_W0W(31) | I2S_RCR5_FBT(31);
  S->RCR1 = I2S_RCR1_RFW(0);                      // DMA request for every received word
  S->RCR2 = r2;                                   // async: RX is the master
  S->RCR3 = I2S_RCR3_RCE(1);
  S->RCR4 = r4; S->RCR5 = r5; S->RMR = 0;
  S->TCR1 = I2S_TCR1_TFW(4);                      // DMA keeps ~5 words queued (small lead: see AUD_RING)
  S->TCR2 = I2S_TCR2_SYNC(1) | (r2 & ~I2S_TCR2_SYNC_MASK);   // TX synchronous to RX
  S->TCR3 = I2S_TCR3_TCE(1);
  S->TCR4 = (r4 & ~I2S_TCR4_FSE_MASK) | I2S_TCR4_FSE(g_txfse);   // TX data 1 bit after sync (codec SDIN timing)
  S->TCR5 = r5; S->TMR = 0;
  g_slot = 0; g_frames = 0; g_rxerr = 0; g_txerr = 0;
  for (int i = 0; i < 8; i++) { g_peak[i] = 0; g_lowor[i] = 0; }
  aud_dma_arm();                                   // rings from index 0; the DMA fills the TX FIFO at once
  S->TCSR = I2S_TCSR_TE_MASK | I2S_TCSR_BCE_MASK | I2S_TCSR_FRDE_MASK;
  S->RCSR = I2S_RCSR_RE_MASK | I2S_RCSR_BCE_MASK | I2S_RCSR_FRDE_MASK;
  NVIC_SetPriority(AUDIO_IRQn, 0);  // audio first: see the USB priority note in main()
  NVIC_EnableIRQ(AUDIO_IRQn);
}

// A fresh PDN cycle proves initialization does not inherit stock's codec state.
// Failure leaves both sample output and the external analog stage muted; USB
// remains alive for status, recovery, or reset to stock. This never writes flash.
static void audio_apply_clean(void) {
  g_audio_ready = false; g_out = 0; g_tone = 0;
#ifdef TONEX_DSP
  g_dsp_load = 0; dsp_set_mode(0, 0); // safe profile is always the established dry path
#endif
  cp_set(AUDIO_OUTPUT_MUTE_CP, 'H');
  aud_dma_stop();
  SAI1->RCSR = 0; SAI1->TCSR = 0;
#ifdef TONEX_DSP
  dsp_apply_rate(); // requested PLL rate (44.1 kHz unless !~48); SAI stopped, output muted
#endif
  pad_drive(AUDIO_RAIL_PAD, 'H');
  pad_drive(AUDIO_CODEC_PDN_PAD, 'L');
  audio_wait_ms(2);
  pad_drive(AUDIO_CODEC_PDN_PAD, 'H');
  audio_wait_ms(20); // AK4619 control access requires >=10 ms after PDN release
  g_fmt = &fmt[0]; g_txfse = 0; g_bcp = 1; g_route = 0;
  g_shift = AUDIO_DEFAULT_SHIFT; g_pat = 0; g_mix = 0; g_output_volume = 0x18;
  if (!ak_w(0x00, 0x36)) return;
  for (uint8_t r = 1; r <= 0x14; r++) {
    if (r == 0x0c) continue;
    uint8_t value = board_codec[r];
    if (r == 0x14) value |= 0x30;
    if (!ak_w(r, value)) return;
  }
  if (!codec_verify(true, true)) return;
  sai_start(); // zero samples while output remains muted
  if (!ak_w(0x00, 0x37)) return;
  audio_wait_ms(120); // ADC input/HPF settling; no guitar/tone output during wait
  if (!codec_verify(false, true)) return;
  if (!ak_w(0x14, board_codec[0x14])) return;
  cp_set(AUDIO_OUTPUT_MUTE_CP, 'L');
  g_audio_ready = true;
}

#ifdef TONEX_NAM_BENCH
#include "nam_bench.h"
#endif

static uint32_t g_srsr;
int main(void) {
#ifdef TONEX_DSP
  dsp_stack_mark(); // observed high-water includes startup, USB, SAI and PendSV nesting
#endif
#ifdef TONEX_NAM_BENCH
  nam_stack_mark(); // include startup, nested USB/audio IRQs, and benchmark in high-water observation
#endif
  g_srsr = SRC->SRSR;            // reset cause since last clear (sticky): read before anything else
  SRC->SRSR = g_srsr;            // clear (w1c) so the next reset reports fresh
  board_init();  // built with -DPROBE_SKIP_MPU
  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  // USB below audio (2026-12-01). At priority 0 a USB bus reset (enumeration at plug-in, a driver
  // restart) ran TinyUSB's reset handler (prime spin + clearing its endpoint table in uncached
  // OCRAM) ahead of the SAI interrupt: a ~45 us stall, while the TX FIFO holds only 8 words
  // (42 us) when the SAI interrupt fires -> one TX underrun -> DSP guard trip -> the start-up blip.
  // Reproduced with `pnputil /restart-device`. USB hardware moves its own data; the controller
  // tolerates the few us the SAI interrupt takes (the reset window is >= 3 ms).
  NVIC_SetPriority(USB_OTG1_IRQn, 2);
  board_init_after_tusb();
  CCM->CCGR2 |= (3u << 8); CCM->CCGR0 |= (3u << 30);           // LPI2C2, GPIO2
  { volatile uint32_t *C = (volatile uint32_t *)0x400FC038u;   // LPI2C clock root = OSC 24 MHz
    *C = (*C & ~((0x3Fu << 19) | (1u << 18))) | (1u << 18); }
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, I2C_PADCFG);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, I2C_PADCFG);
  lpi2c_cfg(LPI2C2);

  CCM->CCGR1 |= (3u << 26); CCM->CCGR2 |= (3u << 26); CCM->CCGR3 |= (3u << 12);   // GPIO1, GPIO3, GPIO4
  for (unsigned k = 0; k < NCP; k++) cp_state[k] = 'z';
#ifdef TONEX_DSP
  dsp_init();
#endif
  clocks_init(); pins_init(); audio_apply_clean();
#ifdef TONEX_DSP
  dsp_pedal_mode_start();   // only when the flash boot selector started this image
  dsp_wdog_start();         // 8 s hardware watchdog, fed by the main loop
#endif

  uint32_t last = 0, t0 = tusb_time_millis_api(); char ln[640];
  while (1) {
#ifdef TONEX_DSP
    dsp_loop_mark(0);
#endif
    tud_task();
#ifdef TONEX_DSP
    dsp_wdog_feed();
    dsp_loop_mark(1);
#endif
    static int armed = 0; static char pend = 0; static char wbuf[8]; static int wn = 0;
#ifdef TONEX_A2_RUNTIME
    dsp_upload_poll();
    unsigned rx_budget = 256;   // bounded thread work, then service USB again
#endif
    while (tud_cdc_available()
#ifdef TONEX_A2_RUNTIME
           && rx_budget--
#endif
    ) {
      char c = (char)tud_cdc_read_char(); int re = 0;
#ifdef TONEX_DSP
      dsp_loop_byte(c);
#endif
#ifdef TONEX_A2_RUNTIME
      if (dsp_upload_byte((uint8_t)c, &armed, &pend, &wn)) continue;
#endif
      if (c == '!') { armed = 1; pend = 0; continue; }
      if (!armed) continue;
#ifdef TONEX_DSP
      if (dsp_console(c, &pend, &armed, wbuf, &wn)) continue;
#endif
      if (pend == 'l') { // exact sample gain, e.g. !l-12 / !l+06; -48..+12 dB in 6 dB steps
        wbuf[wn++] = c;
        if (wn == 3) {
          if ((wbuf[0] == '+' || wbuf[0] == '-') && wbuf[1] >= '0' && wbuf[1] <= '9' && wbuf[2] >= '0' && wbuf[2] <= '9') {
            int db = (wbuf[1] - '0') * 10 + wbuf[2] - '0';
            if (wbuf[0] == '-') db = -db;
            if (db >= -48 && db <= 12 && db % 6 == 0) g_shift = -db / 6;
          }
          pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'v') { // paired headphone DAC attenuation; hex 18..90 (0..-60 dB), FF=mute
        wbuf[wn++] = c;
        if (wn == 2) {
          unsigned value = 0; bool valid = true;
          for (unsigned k = 0; k < 2; k++) {
            char h = wbuf[k] | 0x20;
            if (h >= '0' && h <= '9') value = value * 16 + (unsigned)(h - '0');
            else if (h >= 'a' && h <= 'f') value = value * 16 + (unsigned)(h - 'a' + 10);
            else valid = false;
          }
          if (valid && ((value >= 0x18 && value <= 0x90) || value == 0xff)) {
            bool ok1 = ak_w(0x0e, (uint8_t)value), ok2 = ak_w(0x10, (uint8_t)value);
            if (ok1 && ok2) g_output_volume = (uint8_t)value;
            else { g_audio_ready = false; g_out = 0; cp_set(AUDIO_OUTPUT_MUTE_CP, 'H'); }
          }
          pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'z') { // diagnostic timeout in minutes, 001..999 (counted from boot); does not reset uptime
        wbuf[wn++] = c;
        if (wn == 3) {
          unsigned minutes = 0; bool valid = true;
          for (unsigned k = 0; k < 3; k++) {
            if (wbuf[k] < '0' || wbuf[k] > '9') valid = false;
            else minutes = minutes * 10 + (unsigned)(wbuf[k] - '0');
          }
          if (valid && minutes >= 1 && minutes <= 999) g_timeout_ms = minutes * 60000u;
          pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'O') { // explicit, idempotent sample-output state: !O0 / !O1
        if (c == '0' || c == '1') g_out = (c == '1' && g_audio_ready);
        pend = 0; armed = 0; continue;
      }
      if (pend == 'B') {                                   // "!Bnnnf": bit-bang pad nnn, f: 1=50k 2=100k 3=200k 4=400k, 1.5 s
        wbuf[wn++] = c;
        if (wn == 4) {
          static const uint32_t kh[5] = {0, 50, 100, 200, 400};
          int idx = (wbuf[0]-'0')*100 + (wbuf[1]-'0')*10 + (wbuf[2]-'0'); unsigned f = (unsigned)(wbuf[3]-'0');
          if (f >= 1 && f <= 4) bitbang_clock(idx, kh[f], 1500);
          pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'N') {                                   // "!N" + pad 0..2 + H/L/Z : drive SNVS pad as GPIO5
        wbuf[wn++] = c;
        if (wn == 2) {
          unsigned k = (unsigned)(wbuf[0] - '0'); char st = wbuf[1];
          if (k < 3) {
            CCM->CCGR1 |= (3u << 30);
            volatile uint32_t *mx = (volatile uint32_t *)(0x400A8000u + 4u * k), *pd = (volatile uint32_t *)(0x400A8018u + 4u * k);
            uint32_t m = 1u << k;
            if (st == 'H') { GPIO5->DR |= m; *pd = 0x1088u; *mx = 5u; GPIO5->GDIR |= m; }
            else if (st == 'L') { GPIO5->DR &= ~m; *pd = 0x1088u; *mx = 5u; GPIO5->GDIR |= m; }
            else { GPIO5->GDIR &= ~m; }
          }
          pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'S') {                                   // "!Snnn": SION readback self-test on pad idx nnn
        wbuf[wn++] = c;
        if (wn == 3) {
          int idx = (wbuf[0]-'0')*100 + (wbuf[1]-'0')*10 + (wbuf[2]-'0');
          GPIO_Type *G; int bit;
          if (idx < 32) { G = GPIO4; bit = idx; } else if (idx < 42) { G = GPIO3; bit = 18 + idx - 32; }
          else if (idx < 74) { G = GPIO1; bit = idx - 42; } else if (idx < 106) { G = GPIO2; bit = idx - 74; }
          else if (idx < 112) { G = GPIO3; bit = 12 + idx - 106; } else { G = GPIO3; bit = idx - 112; }
          volatile uint32_t *mx = (volatile uint32_t *)(0x401F8014u + 4u * (unsigned)idx);
          uint32_t old = *mx; *mx = old | 0x10u;
          uint32_t m = 1u << bit; int tog = 0, prev = (int)((G->PSR & m) != 0);
          for (int i = 0; i < 20000; i++) { int v = (int)((G->PSR & m) != 0); tog += (v != prev); prev = v; }
          *mx = old;
          static char sl2[80]; int n3 = snprintf(sl2, sizeof sl2, "SION %03d mux=%02lx toggles=%d\r\n", idx, (unsigned long)old, tog);
          tud_cdc_write(sl2, (uint32_t)n3); tud_cdc_write_flush(); pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'V') {                                   // "!V" + pad letter: count pad toggles via SION
        unsigned k = (unsigned)(c - 'a');
        if (k < 12) {
          *(volatile uint32_t *)QP[k].mux |= 0x10u;          // SION: pad input path on, readable in GPIO PSR
          uint32_t m = 1u << QG[k].bit; int tog = 0, prev = (int)((QG[k].g->PSR & m) != 0);
          for (int i = 0; i < 20000; i++) { int v = (int)((QG[k].g->PSR & m) != 0); tog += (v != prev); prev = v; }
          TMR_Type *T = QP[k].t; unsigned ch = QP[k].ch;
          uint16_t c1 = T->CHANNEL[ch].CNTR; for (volatile int d = 0; d < 100; d++) {} uint16_t c2 = T->CHANNEL[ch].CNTR;
          __attribute__((section("NonCacheable"))) static char vl[200];  /* line buffers in OCRAM: DTCM image cap 0x1D000 */ int n2 = snprintf(vl, sizeof vl,
            "VERIFY %c toggles=%d level=%d cntr %u->%u ctrl=%04x sctrl=%04x comp1=%u enbl=%04x ccgr6=%08lx mux=%02lx\r\n",
            c, tog, prev, c1, c2, T->CHANNEL[ch].CTRL, T->CHANNEL[ch].SCTRL, T->CHANNEL[ch].COMP1, T->CHANNEL[0].ENBL,
            (unsigned long)CCM->CCGR6, (unsigned long)*(volatile uint32_t *)QP[k].mux);
          tud_cdc_write(vl, (uint32_t)n2); tud_cdc_write_flush();
        }
        pend = 0; armed = 0; continue;
      }
      if (pend == 'T') {                                   // "!T" + pad letter a..l + freq digit 0..6
        wbuf[wn++] = c;
        if (wn == 2) { qt_clock((unsigned)(wbuf[0] - 'a'), (unsigned)(wbuf[1] - '0')); pend = 0; armed = 0; wn = 0; }
        continue;
      }
      if (pend == 'G') {                                   // "!Gnnn" + H/L/Z : drive pad idx nnn
        wbuf[wn++] = c;
        if (wn == 4) { int idx = (wbuf[0]-'0')*100 + (wbuf[1]-'0')*10 + (wbuf[2]-'0'); pad_drive(idx, wbuf[3] == 'Z' ? 'z' : wbuf[3]); pend = 0; armed = 0; wn = 0; }
        continue;
      }
      if (pend == 'W') {
        wbuf[wn++] = c;
        if (wn == 4) {
          unsigned rv = 0;
          for (int q = 0; q < 4; q++) { char h = wbuf[q]; rv = (rv << 4) | (unsigned)(h <= '9' ? h - '0' : (h | 0x20) - 'a' + 10); }
          ak_w((uint8_t)(rv >> 8), (uint8_t)rv); pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'M') {                                   // "!M" + 8 hex digits: peek a 32-bit word (read-only)
        wbuf[wn++] = c;
        if (wn == 8) {
          uint32_t a = 0;
          for (int q = 0; q < 8; q++) { char h = wbuf[q]; a = (a << 4) | (uint32_t)(h <= '9' ? h - '0' : (h | 0x20) - 'a' + 10); }
          static char ml[48]; int n6 = snprintf(ml, sizeof ml, "MEM %08lx=%08lx\r\n", (unsigned long)a, (unsigned long)*(volatile uint32_t *)a);
          tud_cdc_write(ml, (uint32_t)n6); tud_cdc_write_flush(); pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'E') {                                   // "!E" + freq digit: ALL 12 timer pins, strong square wave
        unsigned fi = (unsigned)(c - '0');
        if (fi < 7) for (unsigned k = 0; k < 12; k++) qt_clock_d(k, fi, 1);
        pend = 0; armed = 0; continue;
      }
      if (pend == 'j') {                                   // "!j" + letter a..l + freq digit: one pin, strong square wave
        wbuf[wn++] = c;
        if (wn == 2) { qt_clock_d((unsigned)(wbuf[0] - 'a'), (unsigned)(wbuf[1] - '0'), 1); pend = 0; armed = 0; wn = 0; }
        continue;
      }
      if (pend == 'J') {                                   // "!J" + letter a..l + duty 0..9: one pin, ~100 kHz variable-duty PWM
        wbuf[wn++] = c;
        if (wn == 2) {
          unsigned d = (unsigned)(wbuf[1] - '0'); if (d > 9) d = 5;
          uint16_t per = 1500, hi = (uint16_t)(per * (d + 1) / 11);     // ~9%..91% duty, ~100 kHz
          qt_pwm((unsigned)(wbuf[0] - 'a'), hi, (uint16_t)(per - hi));
          pend = 0; armed = 0; wn = 0;
        }
        continue;
      }
      if (pend == 'P') { unsigned k = (unsigned)(c - '0'); if (k < NPAT) g_pat = (int)k; pend = 0; armed = 0; continue; }
      if (pend) { unsigned k = (unsigned)(c - '1'); if (k < NCP) cp_set(k, pend); pend = 0; armed = 0; continue; }
      if (c == 'H' || c == 'L' || c == 'Z' || c == 'P') { pend = (char)(c == 'Z' ? 'z' : c); continue; }
      if (c == 'W') { pend = 'W'; wn = 0; continue; }
      if (c == 'O') { pend = 'O'; continue; }
      if (c == 'l' || c == 'v' || c == 'z') { pend = c; wn = 0; continue; }
      if (c == 'M') { pend = 'M'; wn = 0; continue; }
      if (c == 'E') { pend = 'E'; wn = 0; continue; }
      if (c == 'j') { pend = 'j'; wn = 0; continue; }
      if (c == 'J') { pend = 'J'; wn = 0; continue; }
      if (c == 'G') { pend = 'G'; wn = 0; continue; }
      if (c == 'T') { pend = 'T'; wn = 0; continue; }
      if (c == 'V') { pend = 'V'; wn = 0; continue; }
      if (c == 'S') { pend = 'S'; wn = 0; continue; }
      if (c == 'N') { pend = 'N'; wn = 0; continue; }
      if (c == 'B') { pend = 'B'; wn = 0; continue; }
      if (c == 'n') {   // SNVS pads: mux/pad + GPIO5 regs
        CCM->CCGR1 |= (3u << 30);
        volatile uint32_t *sv = (volatile uint32_t *)0x400A8000u;
        __attribute__((section("NonCacheable"))) static char nl[200]; int n5 = snprintf(nl, sizeof nl, "SNVS mux %08lx %08lx %08lx pad %08lx %08lx %08lx GPIO5 DR=%08lx GDIR=%08lx PSR=%08lx\r\n",
          (unsigned long)sv[0], (unsigned long)sv[1], (unsigned long)sv[2], (unsigned long)sv[6], (unsigned long)sv[7], (unsigned long)sv[8],
          (unsigned long)GPIO5->DR, (unsigned long)GPIO5->GDIR, (unsigned long)GPIO5->PSR);
        tud_cdc_write(nl, (uint32_t)n5); tud_cdc_write_flush();
      }
      if (c == 'Y') { static char yl[64]; int n4 = snprintf(yl, sizeof yl, "SRSR=%08lx\r\n", (unsigned long)g_srsr); tud_cdc_write(yl, (uint32_t)n4); tud_cdc_write_flush(); }
      if (c == 'U') rails_softstart(400);                  // soft-start the analog rails (~0.4 s ramp)
      if (c == 'u') rails_softstart(1500);                 // slower ramp (~1.5 s)
      if (c == 'Q') {
        __attribute__((section("NonCacheable"))) static char ql[160]; int m = snprintf(ql, sizeof ql, "CODEC");
        for (int r = 0; r <= 0x14; r++) { int v = lpi2c_rdreg(LPI2C2, AK_ADDR, (uint8_t)r); m += snprintf(ql + m, sizeof ql - m, " %02x", v < 0 ? 0xEE : v); }
        m += snprintf(ql + m, sizeof ql - m, "\r\n"); tud_cdc_write(ql, (uint32_t)m); tud_cdc_write_flush();
      }
      if (c == 'I') {   // full codec register map 0x00-0x3F (0xEE = NACK/absent); 0x15+ keep stock's config
        __attribute__((section("NonCacheable"))) static char il[360]; int mi = snprintf(il, sizeof il, "CODECX");
        for (int r = 0; r <= 0x3F; r++) { int v = lpi2c_rdreg(LPI2C2, AK_ADDR, (uint8_t)r); mi += snprintf(il + mi, sizeof il - mi, " %02x", v < 0 ? 0xEE : v); }
        mi += snprintf(il + mi, sizeof il - mi, "\r\n"); tud_cdc_write(il, (uint32_t)mi); tud_cdc_write_flush();
      }
      armed = 0;
#ifdef TONEX_NAM_BENCH
      if (c == 'y') nam_benchmark(); // isolated, muted test; no live NAM routing
#endif
      if (c == 'h') { g_out = 0; g_tone = 0; eeprom_dump_readonly(); } // read-only 0x53 address window
      if (c == 't') g_tone = !g_tone;
      if (c == 'R' || c == 'A') audio_apply_clean(); // safe profile, output muted until !O1
      for (unsigned i = 0; i < sizeof fmt / sizeof fmt[0]; i++) if (fmt[i].id == c) { g_fmt = &fmt[i]; re = 1; }
      if (c == 'p') { g_bcp = !g_bcp; re = 1; }
      if (c == 'X') { g_txfse = !g_txfse; re = 1; }
      if (c == 'o') g_out = g_audio_ready && !g_out;
      if ((c == 'g' || c == ']') && g_shift > -2) g_shift--; // louder, bounded at +12 dB
      if (c == '[' && g_shift < 8) g_shift++;              // quieter, bounded at -48 dB
      if (c == 'x') g_mix = !g_mix;
      if (c == 'F') g_tf = (g_tf + 1) % 5;
      if (c == 'w') g_pat = (g_pat + 1) % (int)NPAT;
      if (c == 'D') g_capstate = 1;
      if (c == 'C') { g_capn = 0; g_capstate = 2; }      // capture now (no trigger)
      if (c == 'k' && g_tlvl < 4) g_tlvl++;          // tone quieter
      if (c == 'K' && g_tlvl > -2) g_tlvl--;         // tone louder, up to 0 dBFS
      if (c >= '1' && c <= '8') g_route = c - '1';
      if (c == '0') g_route = -1;
      if (c == 'q') { __DSB(); SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2); for (;;) {} }
      if (re) { g_out = 0; ak_w(0x00, 0x36); sai_start(); audio_wait_ms(120); ak_w(0x00, 0x37); }
    }
    if (g_capstate == 3 && tud_cdc_connected()) {
      static char cl[96];
      for (int k = 0; k < CAPN; k++) {
        int m = snprintf(cl, sizeof cl, "CAP %d %08lx %08lx\r\n", k, (unsigned long)(uint32_t)g_cap[k][0], (unsigned long)(uint32_t)g_cap[k][1]);
        if (!eeprom_cdc_send(cl, (uint32_t)m)) break; // bounded, complete CDC record or abort
      }
      g_capstate = 0;
    }
    uint32_t now = tusb_time_millis_api();
#ifdef TONEX_DSP
    dsp_loop_mark(2);
    dsp_meter_tick(now);   // optional 20 Hz UI meters (!sMT1), default off
    dsp_boot_tick(now);    // flash boot selector: clear the failed-start counter after 3 s
#ifdef TONEX_A2_RUNTIME
    dsp_bank_tick(now);    // power-up amps: re-arm after a guard trip (max 5 per boot)
    dsp_ir_tick();         // cab IRs: rebuild the spectra when the amps or IRs change
    dsp_spx_tick(now);     // EQ view spectrum: one frame per editor request (!sSP1)
    dsp_ctl_tick(now);     // pedal knobs, ALT and footswitch (pedal mode / !sCT1)
#endif
#endif
#ifdef TONEX_DSP
    dsp_loop_mark(3);
#endif
    if (now - last >= 500 && tud_cdc_connected()) {
      last = now;
      int n = snprintf(ln, sizeof ln, "[%c %s bcp=%d txfse=%d] frames=%lu err rx=%lu tx=%lu out=%s route=%d gain=%+ddB | peak",
                       g_fmt->id, g_fmt->desc, g_bcp, g_txfse, (unsigned long)g_frames, (unsigned long)g_rxerr,
                       (unsigned long)g_txerr, g_out ? "ON" : "muted", g_route + 1, -6 * g_shift);
      for (unsigned s = 0; s < g_fmt->slots && n < (int)sizeof ln - 20; s++) {
        n += snprintf(ln + n, sizeof ln - n, " s%u=%06lx/%02lx", s + 1, (unsigned long)g_peak[s], (unsigned long)g_lowor[s]);
        g_peak[s] = 0; g_lowor[s] = 0; }
      n += snprintf(ln + n, sizeof ln - n, " | OUT");
      for (unsigned s2 = 0; s2 < g_fmt->slots && n < (int)sizeof ln - 16; s2++) { n += snprintf(ln + n, sizeof ln - n, " %06lx", (unsigned long)g_opeak[s2]); g_opeak[s2] = 0; }
      n += snprintf(ln + n, sizeof ln - n, " | pat=%d%d%d%d tone=%d %luHz %ddBFS mix=%d gpio",
                    opat[g_pat][0], opat[g_pat][1], opat[g_pat][2], opat[g_pat][3], g_tone,
                    (unsigned long)(44100u * tinc[g_tf] / 32u / 65536u), -12 - 6 * g_tlvl, g_mix);
      for (unsigned k = 0; k < NCP && n < (int)sizeof ln - 16; k++)
        n += snprintf(ln + n, sizeof ln - n, " %u:%c%lu", k + 1, cp_state[k], (unsigned long)((CP[k].g->PSR >> CP[k].bit) & 1u));
      n += snprintf(ln + n, sizeof ln - n, "\r\n");
      // Metadata is a separate line so existing status consumers remain usable.
#ifdef TONEX_DSP
      dsp_cdc_room((uint32_t)n);   // DSP builds also stream meters: never truncate a status line
#endif
      tud_cdc_write(ln, (uint32_t)n); tud_cdc_write_flush();
      n = snprintf(ln, sizeof ln, "AUDIO fw=%s ready=%d i2cerr=%lu uptime_ms=%lu cpu_hz=%lu volume_reg=%02x timeout_ms=%lu clips=%lu\r\n",
                   AUDIO_FIRMWARE_ID, g_audio_ready, (unsigned long)g_codec_errors,
                   (unsigned long)(now - t0), (unsigned long)SystemCoreClock,
                   g_output_volume, (unsigned long)g_timeout_ms, (unsigned long)g_clips);
#ifdef TONEX_DSP
      dsp_cdc_room((uint32_t)n);
#endif
      tud_cdc_write(ln, (uint32_t)n); tud_cdc_write_flush();
#ifdef TONEX_DSP
      n = dsp_status(ln, sizeof ln);
      dsp_cdc_room((uint32_t)n);
      tud_cdc_write(ln, (uint32_t)n); tud_cdc_write_flush();
#ifdef TONEX_A2_RUNTIME
      dsp_slots_status();
#endif
#endif
    }
    if (now - t0 > g_timeout_ms) { __DSB(); SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2); for (;;) {} }
  }
}


//--------------------------------------------------------------------+
// Device callbacks
//--------------------------------------------------------------------+

// Invoked when device is mounted
void tud_mount_cb(void) {
  blink_interval_ms = BLINK_MOUNTED;
}

// Invoked when device is unmounted
void tud_umount_cb(void) {
  blink_interval_ms = BLINK_NOT_MOUNTED;
}

// Invoked when usb bus is suspended
// remote_wakeup_en : if host allow us  to perform remote wakeup
// Within 7ms, device must draw an average of current less than 2.5 mA from bus
void tud_suspend_cb(bool remote_wakeup_en) {
  (void)remote_wakeup_en;
  blink_interval_ms = BLINK_SUSPENDED;
}

// Invoked when usb bus is resumed
void tud_resume_cb(void) {
  blink_interval_ms = tud_mounted() ? BLINK_MOUNTED : BLINK_NOT_MOUNTED;
}


//--------------------------------------------------------------------+
// USB CDC
//--------------------------------------------------------------------+
void cdc_task(void) {
  // connected() check for DTR bit
  // Most but not all terminal client set this when making connection
  // if ( tud_cdc_connected() )
  {
    // connected and there are data available
    if (tud_cdc_available()) {
      // read data
      char     buf[64];
      uint32_t count = tud_cdc_read(buf, sizeof(buf));
      (void)count;

      // Echo back
      // Note: Skip echo by commenting out write() and write_flush()
      // for throughput test e.g
      //    $ dd if=/dev/zero of=/dev/ttyACM0 count=10000
      tud_cdc_write(buf, count);
      tud_cdc_write_flush();
    }

    // Press on-board button to send Uart status notification
    static cdc_notify_uart_state_t uart_state = {.value = 0};

    static uint32_t btn_prev = 0;
    const uint32_t  btn      = board_button_read();

    if ((btn_prev == 0u) && (btn != 0u)) {
      uart_state.dsr ^= 1;
      uart_state.dcd ^= 1;
      tud_cdc_notify_uart_state(&uart_state);
    }
    btn_prev = btn;
  }
}

// Invoked when cdc when line state changed e.g connected/disconnected
void tud_cdc_line_state_cb(uint8_t itf, bool dtr, bool rts) {
  (void)itf;
  (void)rts;

  if (dtr) {
    // Terminal connected
    blink_enable = false;
    board_led_write(true);
  } else {
    // Terminal disconnected
    blink_enable = true;
  }
}

// Invoked when CDC interface received data from host
void tud_cdc_rx_cb(uint8_t itf) {
  (void)itf;
}

//--------------------------------------------------------------------+
// BLINKING TASK
//--------------------------------------------------------------------+
void led_blinking_task(void) {
  static uint32_t start_ms  = 0;
  static bool     led_state = false;

  if (blink_enable) {
    // Blink every interval ms
    if (tusb_time_millis_api() - start_ms < blink_interval_ms) {
      return; // not enough time
    }
    start_ms += blink_interval_ms;

    board_led_write(led_state);
    led_state = !led_state;
  }
}
