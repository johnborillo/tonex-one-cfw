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
// ================= Audio-config snapshot at RAM-image entry =================
// Copies CCM, CCM_ANALOG (audio PLL), IOMUXC_GPR, SAI1 and QTIMER1 registers BEFORE
// board_init touches clocks, then reads the AK4619 over LPI2C2 (SD_B1_11/10), reports.
// Peripheral reads are guarded by their clock gates (a gated read would bus-fault).
#include "fsl_device_registers.h"
static uint32_t s_ccm[0x8C / 4], s_ana[0x180 / 16], s_gpr[0x90 / 4], s_sai[0x100 / 4];
static uint16_t s_qt[0x80 / 2];
static int s_sai_on, s_qt_on;

int main(void) {
  for (unsigned i = 0; i < sizeof s_ccm / 4; i++) s_ccm[i] = *(volatile uint32_t *)(0x400FC000u + 4u * i);
  for (unsigned i = 0; i < sizeof s_ana / 4; i++) s_ana[i] = *(volatile uint32_t *)(0x400D8000u + 16u * i);
  for (unsigned i = 0; i < sizeof s_gpr / 4; i++) s_gpr[i] = *(volatile uint32_t *)(0x400AC000u + 4u * i);
  s_sai_on = ((s_ccm[0x7C / 4] >> 18) & 3u) != 0;   // CCGR5 CG9 = SAI1
  s_qt_on  = ((s_ccm[0x80 / 4] >> 26) & 3u) != 0;   // CCGR6 CG13 = QTIMER1
  if (s_sai_on) for (unsigned i = 0; i < sizeof s_sai / 4; i++) s_sai[i] = *(volatile uint32_t *)(0x40384000u + 4u * i);
  if (s_qt_on)  for (unsigned i = 0; i < sizeof s_qt / 2; i++)  s_qt[i]  = *(volatile uint16_t *)(0x401DC000u + 2u * i);

  board_init();  // built with -DPROBE_SKIP_MPU
  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  board_init_after_tusb();
  CCM->CCGR2 |= (3u << 8);                                     // LPI2C2
  { volatile uint32_t *C = (volatile uint32_t *)0x400FC038u;   // LPI2C clock root = OSC 24 MHz
    *C = (*C & ~((0x3Fu << 19) | (1u << 18))) | (1u << 18); }
  for (int t = 0; t < 4000; t++) { tud_task(); for (volatile int d = 0; d < 3000; d++) {} }

  g_rlen = 0;
  rp("\r\n=== ToneX audio-config snapshot ===\r\n");
  rp("CCM:");     for (unsigned i = 0; i < sizeof s_ccm / 4; i++) rp("%s%02x=%08lx", i % 6 ? " " : "\r\n  ", i * 4, (unsigned long)s_ccm[i]);
  rp("\r\nANALOG:"); for (unsigned i = 0; i < sizeof s_ana / 4; i++) rp("%s%03x=%08lx", i % 6 ? " " : "\r\n  ", i * 16, (unsigned long)s_ana[i]);
  rp("\r\nGPR:");    for (unsigned i = 0; i < sizeof s_gpr / 4; i++) rp("%s%02x=%08lx", i % 6 ? " " : "\r\n  ", i * 4, (unsigned long)s_gpr[i]);
  rp("\r\nSAI1 (clock %s):", s_sai_on ? "on" : "GATED");
  if (s_sai_on) for (unsigned i = 0; i < sizeof s_sai / 4; i++) rp("%s%02x=%08lx", i % 6 ? " " : "\r\n  ", i * 4, (unsigned long)s_sai[i]);
  rp("\r\nQTIMER1 (clock %s):", s_qt_on ? "on" : "GATED");
  if (s_qt_on) for (unsigned i = 0; i < sizeof s_qt / 2; i++) rp("%s%02x=%04x", i % 8 ? " " : "\r\n  ", i * 2, s_qt[i]);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, I2C_PADCFG);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, I2C_PADCFG);
  lpi2c_cfg(LPI2C2);
  rp("\r\nAK4619 regs 00-14:");
  for (int r = 0; r <= 0x14; r++) { int v = lpi2c_rdreg(LPI2C2, 0x10, (uint8_t)r); if (v < 0) rp(" --"); else rp(" %02x", v); }
  rp("\r\n=== done ===\r\n");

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
