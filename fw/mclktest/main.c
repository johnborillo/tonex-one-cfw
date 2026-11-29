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
__attribute__((format(printf, 1, 2))) static void rp(const char *fmt, ...) {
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
static bool lpi2c_ack(LPI2C_Type *L, uint8_t a) {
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
// ================= MCLK-on-B0_01 codec wake test =================
// Pin map found with the logic analyzer + pin-ID firmware (2026-11-29):
//   MCLK pad = GPIO_B0_01 (QTIMER1_TIMER1 / FLEXIO2_01 -- no SAI function)
//   BCLK = B0_15 (SAI1_RX_BCLK), SYNC = B0_14 (SAI1_RX_SYNC), TX = B1_01 (SAI1_TX_DATA00)
// Plan: drive ~12.5 MHz MCLK out of B0_01 with QTIMER1 ch1, then look for the AK4619
// (0x10/0x11) on every LPI2C option; if silent, hunt for its PDN pin with MCLK running.
#include "fsl_device_registers.h"

#define MUXR(idx) (*(volatile uint32_t *)(0x401F8014u + 4u * (idx)))
#define PADR(idx) (*(volatile uint32_t *)(0x401F8204u + 4u * (idx)))

static void mclk_start(void) {
  CCM->CCGR6 |= (3u << 26);                       // QTIMER1 clock gate (CCGR6 CG13)
  TMR_Type *T = TMR1;
  T->CHANNEL[1].CTRL = 0;
  T->CHANNEL[1].SCTRL = TMR_SCTRL_OEN_MASK;       // drive the OFLAG output pin
  T->CHANNEL[1].LOAD = 0; T->CHANNEL[1].CNTR = 0;
  T->CHANNEL[1].COMP1 = 5; T->CHANNEL[1].CMPLD1 = 5;   // toggle every 6 IPG clks
  T->CHANNEL[0].ENBL |= (1u << 1);
  T->CHANNEL[1].CTRL = TMR_CTRL_CM(1) | TMR_CTRL_PCS(8) | TMR_CTRL_LENGTH_MASK | TMR_CTRL_OUTMODE(3);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B0_01_QTIMER1_TIMER1, 0U);
  IOMUXC_SetPinConfig(IOMUXC_GPIO_B0_01_QTIMER1_TIMER1, 0x00F9u);  // fast slew, strong drive
}


static void bus7(void) {
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, I2C_PADCFG);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, I2C_PADCFG);
  lpi2c_cfg(LPI2C2);
}
static void full_scan(const char *label) {
  bus7(); char ln[200]; int ll = 0, n = 0;
  for (uint8_t a = 0x08; a <= 0x77; a++) if (lpi2c_ack(LPI2C2, a)) { if (ll < 180) ll += snprintf(ln + ll, sizeof ln - ll, "%02x ", a); n++; }
  rp("%-28s %d acks: %s\r\n", label, n, n ? ln : "-");
}
static void dump_regs(uint8_t addr) {
  rp("AK4619 @0x%02x regs 00-14:", addr);
  for (int r = 0; r <= 0x14; r++) { int v = lpi2c_rdreg(LPI2C2, addr, (uint8_t)r); if (v < 0) rp(" --"); else rp(" %02x", v); }
  rp("\r\n");
}

int main(void) {
  board_init();  // built with -DPROBE_SKIP_MPU
  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  board_init_after_tusb();
  CCM->CCGR2 |= (3u << 8);                            // LPI2C2
  CCM->CCGR1 |= (3u << 26); CCM->CCGR0 |= (3u << 30); CCM->CCGR2 |= (3u << 26);  // GPIO1-3
  { volatile uint32_t *C = (volatile uint32_t *)0x400FC038u;   // LPI2C clock root = OSC 24 MHz
    *C = (*C & ~((0x3Fu << 19) | (1u << 18))) | (1u << 18); }
  for (int t = 0; t < 4000; t++) { tud_task(); for (volatile int d = 0; d < 3000; d++) {} }

  g_rlen = 0;
  rp("\r\n=== ToneX LPI2C2 SD_B1_11/10 codec test ===\r\n");
  full_scan("baseline");
  mclk_start(); for (volatile int d = 0; d < 2000000; d++) {}
  full_scan("MCLK on");
  // PDN candidates: GPIO pads the stock firmware configured (from the IOMUX snapshot)
  static const struct { const char *n; GPIO_Type *g; uint8_t bit; uint16_t idx; } C[] = {
    {"AD_B0_03", GPIO1, 3, 45}, {"AD_B0_04", GPIO1, 4, 46}, {"AD_B0_05", GPIO1, 5, 47},
    {"AD_B0_09", GPIO1, 9, 51}, {"B1_03", GPIO2, 19, 93}, {"B1_08", GPIO2, 24, 98},
    {"SD_B1_04", GPIO3, 4, 116}, {"SD_B1_05", GPIO3, 5, 117} };
  int found = 0;
  for (unsigned k = 0; k < sizeof C / sizeof C[0] && !found; k++) {
    C[k].g->DR |= (1u << C[k].bit); PADR(C[k].idx) = 0x10B0u; MUXR(C[k].idx) = 5u; C[k].g->GDIR |= (1u << C[k].bit);
    for (volatile int d = 0; d < 6000000; d++) {}       // ~20 ms
    char lab[40]; snprintf(lab, sizeof lab, "MCLK + %s HIGH", C[k].n);
    full_scan(lab);
    bus7();
    for (uint8_t a = 0x10; a <= 0x11; a++)
      if (lpi2c_ack(LPI2C2, a) && lpi2c_rdreg(LPI2C2, a, 0x00) >= 0) { rp("*** AK4619 answers at 0x%02x with PDN=%s HIGH ***\r\n", a, C[k].n); dump_regs(a); found = 1; break; }
    if (!found) { C[k].g->GDIR &= ~(1u << C[k].bit); C[k].g->DR &= ~(1u << C[k].bit); }
  }
  if (!found) {   // also try: codec may already be out of reset
    bus7();
    for (uint8_t a = 0x10; a <= 0x11; a++) if (lpi2c_ack(LPI2C2, a)) { rp("ack at 0x%02x without PDN\r\n", a); dump_regs(a); }
  }
  rp("=== done ===\r\n");

  uint32_t ticks = 0;
  while (1) {
    tud_task();
    if (tud_cdc_connected()) {
      for (int i = 0, stall = 0; i < g_rlen && stall < 200000;) {
        uint32_t n = tud_cdc_write(g_report + i, (uint32_t)(g_rlen - i));
        tud_cdc_write_flush(); tud_task();
        if (n == 0) { stall++; continue; }
        stall = 0; i += (int)n;
      }
    }
    for (volatile int d = 0; d < 4000000; d++) {}
    if (++ticks > 120) {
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
