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
// ================= IOMUX snapshot: what pin setup survived into the ROM loader? =========
// Copies every pad's mux + pad-config and GPIO1-4 DR/GDIR/PSR as the very first thing in
// main (before board_init touches anything), then reports over CDC. Read-only.
#include "fsl_device_registers.h"
static uint32_t s_mux[124], s_pad[124], s_gpio[5][3];
static const char *pad_name(int idx, char *b) {
  const char *pf; int n;
  if (idx < 42) { pf = "EMC_"; n = idx; }
  else if (idx < 58) { pf = "AD_B0_"; n = idx - 42; } else if (idx < 74) { pf = "AD_B1_"; n = idx - 58; }
  else if (idx < 90) { pf = "B0_"; n = idx - 74; } else if (idx < 106) { pf = "B1_"; n = idx - 90; }
  else if (idx < 112) { pf = "SD_B0_"; n = idx - 106; } else { pf = "SD_B1_"; n = idx - 112; }
  snprintf(b, 12, "%s%02d", pf, n); return b;
}

int main(void) {
  for (int i = 0; i < 124; i++) {
    s_mux[i] = *(volatile uint32_t *)(0x401F8014u + 4u * i);
    s_pad[i] = *(volatile uint32_t *)(0x401F8204u + 4u * i);
  }
  GPIO_Type *G[5] = {GPIO1, GPIO2, GPIO3, GPIO4, GPIO5};
  for (int k = 0; k < 5; k++) { s_gpio[k][0] = G[k]->DR; s_gpio[k][1] = G[k]->GDIR; s_gpio[k][2] = G[k]->PSR; }

  board_init();  // built with -DPROBE_SKIP_MPU
  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  board_init_after_tusb();

  g_rlen = 0;
  rp("\r\n=== ToneX IOMUX snapshot (at RAM-image entry) ===\r\n");
  int non_gpio = 0; char nb[12];
  for (int i = 0; i < 124; i++) {
    if ((s_mux[i] & 0xF) != 5u) non_gpio++;
    rp("%-9s mux=%02lx pad=%05lx\r\n", pad_name(i, nb), (unsigned long)s_mux[i], (unsigned long)s_pad[i]);
  }
  for (int k = 0; k < 5; k++)
    rp("GPIO%d DR=%08lx GDIR=%08lx PSR=%08lx\r\n", k + 1, (unsigned long)s_gpio[k][0],
       (unsigned long)s_gpio[k][1], (unsigned long)s_gpio[k][2]);
  rp("pads not in GPIO mode (ALT5): %d of 124\r\n=== done ===\r\n", non_gpio);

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
