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

static int ak_probe(LPI2C_Type *L) {          // returns addr (0x10/0x11) if a codec answers reg reads
  for (uint8_t a = 0x10; a <= 0x11; a++)
    if (lpi2c_ack(L, a) && lpi2c_rdreg(L, a, 0x00) >= 0 && lpi2c_rdreg(L, a, 0x01) >= 0) return a;
  return 0;
}
#define BUS(L, SCL, SDA) ( \
  IOMUXC_SetPinMux(SCL,1U), IOMUXC_SetPinConfig(SCL,I2C_PADCFG), \
  IOMUXC_SetPinMux(SDA,1U), IOMUXC_SetPinConfig(SDA,I2C_PADCFG), lpi2c_cfg(L), ak_probe(L))
static const char *bus_name[] = {"", "LPI2C1 AD_B1_00/01", "LPI2C1 AD_B0_00/01", "LPI2C2 B0_04/05",
                                 "LPI2C3 AD_B1_07/06", "LPI2C3 SD_B0_00/01", "LPI2C4 AD_B0_12/13"};
static int scan_all(int *addr) {
  int a;
  if ((a = BUS(LPI2C1, IOMUXC_GPIO_AD_B1_00_LPI2C1_SCL,  IOMUXC_GPIO_AD_B1_01_LPI2C1_SDA)))  { *addr = a; return 1; }
  if ((a = BUS(LPI2C1, IOMUXC_GPIO_AD_B0_00_LPI2C1_SCLS, IOMUXC_GPIO_AD_B0_01_LPI2C1_SDAS))) { *addr = a; return 2; }
  if ((a = BUS(LPI2C2, IOMUXC_GPIO_B0_04_LPI2C2_SCL,     IOMUXC_GPIO_B0_05_LPI2C2_SDA)))     { *addr = a; return 3; }
  if ((a = BUS(LPI2C3, IOMUXC_GPIO_AD_B1_07_LPI2C3_SCL,  IOMUXC_GPIO_AD_B1_06_LPI2C3_SDA)))  { *addr = a; return 4; }
  if ((a = BUS(LPI2C3, IOMUXC_GPIO_SD_B0_00_LPI2C3_SCL,  IOMUXC_GPIO_SD_B0_01_LPI2C3_SDA)))  { *addr = a; return 5; }
  if ((a = BUS(LPI2C4, IOMUXC_GPIO_AD_B0_12_LPI2C4_SCL,  IOMUXC_GPIO_AD_B0_13_LPI2C4_SDA)))  { *addr = a; return 6; }
  return 0;
}
static void dump_codec(int bus, int addr) {
  LPI2C_Type *L = bus <= 2 ? LPI2C1 : bus == 3 ? LPI2C2 : bus <= 5 ? LPI2C3 : LPI2C4;
  scan_all(&addr);                                   // re-mux the right bus last? (scan stops at it)
  rp("AK4619 regs:");
  for (int r = 0; r < 0x15; r++) { int v = lpi2c_rdreg(L, (uint8_t)addr, (uint8_t)r); rp(" %02x", v < 0 ? 0xEE : v); }
  rp("\r\n");
}
static bool is_skip_pin(int idx) {   // pins we must not wiggle in the PDN hunt
  static const int skip[] = {
    75 /*B0_01 MCLK*/, 88 /*B0_14 SYNC*/, 89 /*B0_15 BCLK*/, 90 /*B1_00 RX*/, 91 /*B1_01 TX*/,
    58, 59 /*AD_B1_00/01*/, 42, 43 /*AD_B0_00/01*/, 78, 79 /*B0_04/05*/, 64, 65 /*AD_B1_06/07*/,
    106, 107 /*SD_B0_00/01*/, 54, 55 /*AD_B0_12/13*/ };
  for (unsigned i = 0; i < sizeof skip / sizeof skip[0]; i++) if (skip[i] == idx) return true;
  return false;
}

int main(void) {
  board_init();  // built with -DPROBE_SKIP_MPU

  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  board_init_after_tusb();

  CCM->CCGR2 |= (3u << 6) | (3u << 8) | (3u << 10);  // LPI2C1-3
  CCM->CCGR6 |= (3u << 24);                          // LPI2C4
  CCM->CCGR1 |= (3u << 26); CCM->CCGR0 |= (3u << 30); // GPIO1, GPIO2
  { volatile uint32_t *C = (volatile uint32_t *)0x400FC038u;   // LPI2C clock root = OSC 24 MHz
    *C = (*C & ~((0x3Fu << 19) | (1u << 18))) | (1u << 18); }

  for (int t = 0; t < 4000; t++) { tud_task(); for (volatile int d = 0; d < 3000; d++) {} }

  g_rlen = 0;
  rp("\r\n=== ToneX MCLK(B0_01 QTIMER1) codec wake test ===\r\n");
  int addr = 0, bus = scan_all(&addr);
  rp("before MCLK: bus=%d\r\n", bus);

  mclk_start();
  for (volatile int d = 0; d < 2000000; d++) {}
  bus = scan_all(&addr);
  rp("with MCLK 12.5MHz: bus=%d %s addr=0x%02x\r\n", bus, bus_name[bus], addr);

  if (!bus) {  // PDN hunt with MCLK running: GPIO1 (AD_B0/AD_B1) + GPIO2 (B0/B1)
    int fpin = -1, flvl = 0;
    for (int bank = 0; bank < 2 && fpin < 0; bank++) {
      GPIO_Type *G = bank ? GPIO2 : GPIO1; int base = bank ? 74 : 42;
      for (int b = 0; b < 32 && fpin < 0; b++) {
        int idx = base + b; if (is_skip_pin(idx)) continue;
        uint32_t m = MUXR(idx), p = PADR(idx), gd = G->GDIR, dr = G->DR;
        for (int lvl = 1; lvl >= 0 && fpin < 0; lvl--) {
          if (lvl) G->DR |= (1u << b); else G->DR &= ~(1u << b);
          PADR(idx) = 0x10B0u; MUXR(idx) = 5u; G->GDIR |= (1u << b);
          for (volatile int d = 0; d < 300000; d++) {}
          int bb = scan_all(&addr);
          if (bb) { fpin = idx; flvl = lvl; bus = bb; }
        }
        if (fpin < 0) { G->GDIR = gd; G->DR = dr; MUXR(idx) = m; PADR(idx) = p; }
        tud_task();
      }
    }
    if (fpin >= 0) rp("*** CODEC AWAKE: PDN = pad idx %d driven %s; %s addr=0x%02x ***\r\n",
                      fpin, flvl ? "HIGH" : "LOW", bus_name[bus], addr);
    else rp("PDN hunt (MCLK on): no pin woke the codec.\r\n");
  }
  if (bus) dump_codec(bus, addr);
  rp("=== done ===\r\n");

  uint32_t ticks = 0;
  while (1) {
    tud_task();
    if (tud_cdc_connected()) {
      for (int i = 0; i < g_rlen;) {
        uint32_t n = tud_cdc_write(g_report + i, (uint32_t)(g_rlen - i));
        tud_cdc_write_flush(); tud_task();
        if (n == 0) break;
        i += (int)n;
      }
    }
    for (volatile int d = 0; d < 4000000; d++) {}
    if (++ticks > 2000) {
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
