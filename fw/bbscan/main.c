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
static char g_report[16384];
static int g_rlen;
__attribute__((format(printf, 1, 2))) static void rp(const char *fmt, ...) {
  va_list ap; va_start(ap, fmt);
  int n = vsnprintf(g_report + g_rlen, sizeof(g_report) - g_rlen, fmt, ap);
  if (n > 0) g_rlen += n;
  va_end(ap);
}
// ================= Universal bit-bang I2C scanner (MCLK on B0_01) =================
// Tries a software I2C master on EVERY ordered pair of safe GPIO pads looking for the
// AK4619 (0x10/0x11), first as-is, then with each other pad driven HIGH (PDN candidate).
// All pads are open-drain + 22k pull-up (can only pull low). Runs BEFORE USB init and
// restores every pad afterwards, then reports over CDC.
#include "fsl_device_registers.h"

#define MUXR(idx) (*(volatile uint32_t *)(0x401F8014u + 4u * (idx)))
#define PADR(idx) (*(volatile uint32_t *)(0x401F8204u + 4u * (idx)))
#define PAD_OD_PU 0xF808u

static void mclk_start(void) {
  CCM->CCGR6 |= (3u << 26);                       // QTIMER1 clock gate (CCGR6 CG13)
  TMR_Type *T = TMR1;
  T->CHANNEL[1].CTRL = 0;
  T->CHANNEL[1].SCTRL = TMR_SCTRL_OEN_MASK;
  T->CHANNEL[1].LOAD = 0; T->CHANNEL[1].CNTR = 0;
  T->CHANNEL[1].COMP1 = 5; T->CHANNEL[1].CMPLD1 = 5;   // toggle every 6 IPG clks -> 12.5 MHz
  T->CHANNEL[0].ENBL |= (1u << 1);
  T->CHANNEL[1].CTRL = TMR_CTRL_CM(1) | TMR_CTRL_PCS(8) | TMR_CTRL_LENGTH_MASK | TMR_CTRL_OUTMODE(3);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_01_QTIMER1_TIMER1, 0U);
  IOMUXC_SetPinConfig(IOMUXC_GPIO_B0_01_QTIMER1_TIMER1, 0x00F9u);
}

typedef struct { GPIO_Type *g; uint8_t bit, idx; uint32_t m, p; } bpin_t;
static bpin_t P[160]; static int NP; static int NP_CORE;
static const char *pad_name(int idx, char *b) {
  const char *pf; int n;
  if (idx < 42) { pf = "EMC_"; n = idx; }
  else if (idx < 58) { pf = "AD_B0_"; n = idx - 42; } else if (idx < 74) { pf = "AD_B1_"; n = idx - 58; }
  else if (idx < 90) { pf = "B0_"; n = idx - 74; } else if (idx < 106) { pf = "B1_"; n = idx - 90; }
  else if (idx < 112) { pf = "SD_B0_"; n = idx - 106; }
  else { pf = "SD_B1_"; n = idx - 112; }
  snprintf(b, 12, "%s%02d", pf, n); return b;
}
static void add(GPIO_Type *g, int first_bit, int first_idx, int n) {
  for (int i = 0; i < n; i++) {
    int idx = first_idx + i;
    if (idx == 75 || idx == 88 || idx == 89 || idx == 90 || idx == 91) continue;  // MCLK, SYNC, BCLK, RX, TX
    P[NP].g = g; P[NP].bit = (uint8_t)(first_bit + i); P[NP].idx = (uint8_t)idx; NP++;
  }
}
static inline void dly(void) { for (volatile int d = 0; d < 600; d++) {} }
static inline void lo(bpin_t *x) { x->g->GDIR |= (1u << x->bit); }       // DR bit is 0 -> pull low
static inline void rel(bpin_t *x) { x->g->GDIR &= ~(1u << x->bit); }     // input -> pulled high
static inline int rd(bpin_t *x) { return (int)((x->g->PSR >> x->bit) & 1u); }
static int wait_high(bpin_t *x) { for (int t = 0; t < 2000; t++) if (rd(x)) return 1; return 0; }

static int bb_addr(bpin_t *c, bpin_t *d, uint8_t a) {   // START, addr+W, read ACK, STOP. 1 = ACK
  rel(d); rel(c); dly();
  if (!rd(c) || !rd(d)) return 0;
  lo(d); dly(); lo(c); dly();                          // START
  uint8_t byte = (uint8_t)(a << 1);
  for (int i = 7; i >= 0; i--) {
    if ((byte >> i) & 1) rel(d); else lo(d);
    dly(); rel(c); if (!wait_high(c)) goto out; dly(); lo(c);
  }
  rel(d); for (int k = 0; k < 10; k++) dly();      // ~60us: a slow/loaded line has risen by now
  rel(c); if (!wait_high(c)) goto out; dly();
  int ack = !rd(d);
  lo(c); dly();
  lo(d); dly(); rel(c); dly(); rel(d); dly();          // STOP
  return ack;
out:
  rel(c); rel(d); dly(); return 0;
}
static int bb_wbyte(bpin_t *c, bpin_t *d, uint8_t byte) {   // returns 1 on ACK
  for (int i = 7; i >= 0; i--) {
    if ((byte >> i) & 1) rel(d); else lo(d);
    dly(); rel(c); if (!wait_high(c)) return 0; dly(); lo(c);
  }
  rel(d); for (int k = 0; k < 10; k++) dly();
  rel(c); if (!wait_high(c)) return 0; dly();
  int ack = !rd(d); lo(c); dly(); return ack;
}
static int bb_rdreg(bpin_t *c, bpin_t *d, uint8_t a, uint8_t reg) {
  rel(d); rel(c); dly(); lo(d); dly(); lo(c); dly();                       // START
  if (!bb_wbyte(c, d, (uint8_t)(a << 1)) || !bb_wbyte(c, d, reg)) goto fail;
  rel(d); dly(); rel(c); wait_high(c); dly(); lo(d); dly(); lo(c); dly();  // repeated START
  if (!bb_wbyte(c, d, (uint8_t)((a << 1) | 1))) goto fail;
  rel(d); uint8_t v = 0;
  for (int i = 0; i < 8; i++) { dly(); rel(c); wait_high(c); dly(); v = (uint8_t)((v << 1) | rd(d)); lo(c); }
  rel(d); dly(); rel(c); wait_high(c); dly(); lo(c); dly();               // NACK
  lo(d); dly(); rel(c); dly(); rel(d); dly();                              // STOP
  return v;
fail:
  lo(d); dly(); rel(c); dly(); rel(d); dly(); return -1;
}
static int bb_wrreg(bpin_t *c, bpin_t *d, uint8_t a, uint8_t reg, uint8_t v) {
  rel(d); rel(c); dly(); lo(d); dly(); lo(c); dly();
  int ok = bb_wbyte(c, d, (uint8_t)(a << 1)) && bb_wbyte(c, d, reg) && bb_wbyte(c, d, v);
  lo(d); dly(); rel(c); dly(); rel(d); dly();
  return ok;
}
static uint8_t slow[256];
static int mark_slow(int except) {                     // pins that don't snap back high when released
  int n = 0;
  for (int i = 0; i < NP; i++) {
    bpin_t *x = &P[i]; slow[x->idx] = 0;
    if (i == except) continue;
    lo(x); for (int k = 0; k < 30; k++) dly(); rel(x);
    for (int k = 0; k < 5; k++) dly();
    if (!rd(x)) { slow[x->idx] = 1; n++; }
  }
  return n;
}
static int g_echo[3];
static int pair_hit(bpin_t *c, bpin_t *d) {            // must ACK 0x10/0x11, NACK look-alike decoys,
  if (slow[d->idx] || slow[c->idx]) return 0;           // and echo a value written to a gain register
  int a10 = bb_addr(c, d, 0x10), a11 = bb_addr(c, d, 0x11);
  if (!a10 && !a11) return 0;
  static const uint8_t decoy[] = {0x08, 0x20, 0x30, 0x50, 0x12, 0x55, 0x23, 0x18};
  for (unsigned i = 0; i < sizeof decoy; i++) if (bb_addr(c, d, decoy[i])) return 0;
  uint8_t a = a10 ? 0x10 : 0x11;
  int orig = bb_rdreg(c, d, a, 0x04);
  if (orig < 0) return 0;
  bb_wrreg(c, d, a, 0x04, 0x5A); int e1 = bb_rdreg(c, d, a, 0x04);
  bb_wrreg(c, d, a, 0x04, 0x25); int e2 = bb_rdreg(c, d, a, 0x04);
  bb_wrreg(c, d, a, 0x04, (uint8_t)orig);
  g_echo[0] = orig; g_echo[1] = e1; g_echo[2] = e2;
  if (e1 != 0x5A || e2 != 0x25) return -1;           // ACK-pattern ok but no echo: log as candidate
  return a;
}
static int g_ncand;
static int scan_pairs(int skip, int *sc, int *sd) {
  for (int i = 0; i < NP; i++) for (int j = 0; j < NP; j++) {
    if (i == j || i == skip || j == skip) continue;
    int a = pair_hit(&P[i], &P[j]);
    if (a < 0) {
      if (g_ncand++ < 10) { char n1[12], n2[12];
        rp("  candidate SCL=%s SDA=%s reg04=%02x echo %02x/%02x regs:", pad_name(P[i].idx, n1), pad_name(P[j].idx, n2), g_echo[0], g_echo[1], g_echo[2]);
        for (int r = 0; r <= 0x14; r++) { int v = bb_rdreg(&P[i], &P[j], 0x10, (uint8_t)r); if (v < 0) rp(" --"); else rp(" %02x", v); }
        rp("\r\n"); }
      continue;
    }
    if (a) { *sc = i; *sd = j; return a; }
  }
  return 0;
}

int main(void) {
  board_init();  // built with -DPROBE_SKIP_MPU
  CCM->CCGR1 |= (3u << 26); CCM->CCGR0 |= (3u << 30); CCM->CCGR2 |= (3u << 26);  // GPIO1-3
  CCM->CCGR3 |= (3u << 12);                                                         // GPIO4

  g_rlen = 0;
  rp("\r\n=== ToneX universal bit-bang I2C scan (MCLK B0_01) ===\r\n");
  NP = 0;
  add(GPIO1, 0, 42, 16); add(GPIO1, 16, 58, 16); add(GPIO2, 0, 74, 16); add(GPIO2, 16, 90, 16);
  add(GPIO3, 12, 106, 6);
  NP_CORE = NP;
  add(GPIO3, 0, 112, 5);                 // SD_B1_00..04 (flash uses 05 DQS + 06..11: untouched)
  add(GPIO4, 0, 0, 32);                  // EMC_00..31 (SDRAM pads; SDRAM unused by this RAM image)
  add(GPIO3, 18, 32, 10);                // EMC_32..41
  uint32_t sv[4][2]; GPIO_Type *Gs[4] = {GPIO1, GPIO2, GPIO3, GPIO4};
  for (int k = 0; k < 4; k++) { sv[k][0] = Gs[k]->GDIR; sv[k][1] = Gs[k]->DR; }
  for (int i = 0; i < NP; i++) {
    bpin_t *x = &P[i]; x->m = MUXR(x->idx); x->p = PADR(x->idx);
    x->g->GDIR &= ~(1u << x->bit); x->g->DR &= ~(1u << x->bit);
    PADR(x->idx) = PAD_OD_PU; MUXR(x->idx) = 5u;
  }
  mclk_start();
  for (volatile int d = 0; d < 3000000; d++) {}
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_01_QTIMER1_TIMER1, 1U);   // SION: read the pad back via GPIO2.1
  { int tog = 0, prev = (int)((GPIO2->PSR >> 1) & 1u);
    for (int i = 0; i < 20000; i++) { int v = (int)((GPIO2->PSR >> 1) & 1u); tog += (v != prev); prev = v; }
    rp("MCLK self-check: B0_01 pad toggled %d times in 20000 reads\r\n", tog); }
  int nslow = mark_slow(-1);
  static uint8_t base_slow[256];
  for (int i = 0; i < 256; i++) base_slow[i] = slow[i];
  { char nb[12]; rp("slow/low pins at baseline (%d of %d):", nslow, NP);
    for (int i = 0; i < NP; i++) { if (slow[P[i].idx]) rp(" %s", pad_name(P[i].idx, nb)); }
    rp("\r\n"); }

  int sc = -1, sd = -1, pdn = -1;
  int a = scan_pairs(-1, &sc, &sd);
  if (!a) {
    for (int k = 0; k < NP_CORE && !a; k++) {          // PDN candidate k driven HIGH (push-pull)
      bpin_t *x = &P[k];
      x->g->DR |= (1u << x->bit); PADR(x->idx) = 0x10B0u; x->g->GDIR |= (1u << x->bit);
      for (volatile int d = 0; d < 6000000; d++) {}      // ~20 ms: let a regulator / codec power up
      mark_slow(k);
      int woke = 0; char nb[12];
      for (int i = 0; i < NP; i++) if (base_slow[P[i].idx] && !slow[P[i].idx]) woke++;
      if (woke) {
        rp("%s HIGH -> %d pins came up:", pad_name(x->idx, nb), woke);
        for (int i = 0; i < NP; i++) if (base_slow[P[i].idx] && !slow[P[i].idx]) rp(" %s", pad_name(P[i].idx, nb));
        rp("\r\n");
      }
      a = scan_pairs(k, &sc, &sd);
      if (a) pdn = k;
      else { x->g->GDIR &= ~(1u << x->bit); x->g->DR &= ~(1u << x->bit); PADR(x->idx) = PAD_OD_PU;
             for (int i = 0; i < 256; i++) slow[i] = base_slow[i]; }
    }
  }
  char n1[12], n2[12], n3[12];
  if (a) {
    for (int pass = 0; pass < 2; pass++) {
      rp("regs pass%d:", pass);
      for (int r = 0; r <= 0x15; r++) { int v = bb_rdreg(&P[sc], &P[sd], (uint8_t)a, (uint8_t)r); if (v < 0) rp(" --"); else rp(" %02x", v); }
      rp("\r\n");
    }
    TMR1->CHANNEL[1].CTRL = 0;                               // MCLK off: does it still answer?
    for (volatile int d = 0; d < 3000000; d++) {}
    rp("MCLK off: ack=%d reg00=%d\r\n", bb_addr(&P[sc], &P[sd], (uint8_t)a), bb_rdreg(&P[sc], &P[sd], (uint8_t)a, 0));
    rp("write/readback reg04: orig=%02x wrote 5a->%02x wrote 25->%02x (restored)\r\n", g_echo[0], g_echo[1], g_echo[2]);
    rp("*** CODEC FOUND (verified): addr 0x%02x  SCL=%s  SDA=%s  PDN=%s ***\r\n", a,
       pad_name(P[sc].idx, n1), pad_name(P[sd].idx, n2), pdn >= 0 ? pad_name(P[pdn].idx, n3) : "(not needed)");
  } else {
    rp("no pin pair answered at 0x10/0x11 (%d pads, with and without each PDN candidate).\r\n", NP);
  }
  // restore every pad before USB comes up
  for (int i = 0; i < NP; i++) { bpin_t *x = &P[i]; MUXR(x->idx) = x->m; PADR(x->idx) = x->p; }
  for (int k = 0; k < 4; k++) { Gs[k]->GDIR = sv[k][0]; Gs[k]->DR = sv[k][1]; }
  rp("=== done ===\r\n");

  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  board_init_after_tusb();

  uint32_t ticks = 0;
  while (1) {
    tud_task();
    if (tud_cdc_connected()) {
      for (int i = 0, stall = 0; i < g_rlen && stall < 200000;) {   // wait for the FIFO to drain
        uint32_t n = tud_cdc_write(g_report + i, (uint32_t)(g_rlen - i));
        tud_cdc_write_flush(); tud_task();
        if (n == 0) { stall++; continue; }
        stall = 0; i += (int)n;
      }
    }
    for (volatile int d = 0; d < 4000000; d++) {}
    if (++ticks > 120) {   // ~1 min to read the report, then back to stock
      __asm volatile("dsb");
      *(volatile uint32_t *)0xE000ED0C = (0x5FAUL << 16) | (1UL << 2);
      __asm volatile("dsb");
      for (;;) {}
    }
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
