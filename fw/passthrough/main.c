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
__attribute__((unused)) static int lpi2c_rdreg(LPI2C_Type *L, uint8_t addr, uint8_t reg) {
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
// ================= Milestone 3: SAI1 <-> AK4619 audio passthrough =================
// IK's design (from snapshots): SAI1 is clock master. Audio PLL -> SAI1 clock root ->
// MCLK OUT on B0_13 (GPR1 SAI1_MCLK_DIR=1), RX_BCLK B0_15, RX_SYNC B0_14 (outputs),
// RX_DATA00 B1_00 <- codec SDTO, TX_DATA00 B1_01 -> codec SDIN; TX synchronous to RX.
// Codec (LPI2C2 SD_B1_11/10 @0x10) keeps IK's config: TDM "PCM long frame", 32-bit slots,
// MCLK = 256fs. fs = 44.1 kHz -> MCLK 11.2896 MHz.
// SAFETY: output starts MUTED; 'o' enables passthrough at -12 dB. CDC commands:
//   a/b/c/d/e/f = frame variants (see fmt[]), p = flip BCLK polarity, o = output on/off,
//   1..8 = route input slot N to every output slot, 0 = straight slot-to-slot,
//   g = louder (-6 dB step), q = quit (reset to stock)
#include "fsl_device_registers.h"
#include "fsl_clock.h"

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
static volatile int g_bcp = 1, g_out = 0, g_route = -1, g_shift = 2;
static volatile uint32_t g_slot, g_frames, g_rxerr, g_txerr, g_peak[8], g_lowor[8];

void SAI1_IRQHandler(void) {
  I2S_Type *S = SAI1;
  uint32_t ns = g_fmt->slots;
  while (S->RCSR & I2S_RCSR_FRF_MASK) {
    int32_t in[16];
    for (int i = 0; i < 16; i++) in[i] = (int32_t)S->RDR[0];
    for (int i = 0; i < 16; i++) {
      uint32_t sl = g_slot;
      int32_t v = in[i] >> 8;                                // 24-bit sample, MSB-aligned
      uint32_t a = (uint32_t)(v < 0 ? -v : v);
      if (a > g_peak[sl]) g_peak[sl] = a;
      g_lowor[sl] |= (uint32_t)in[i] & 0xFFu;                // padding bits: must stay 0 if aligned
      int32_t o = 0;
      if (g_out) {
        int32_t src = in[i];
        if (g_route >= 0) {                                  // same frame's chosen slot
          int base = i - (int)sl;
          int k = base + g_route;
          src = (base >= 0 && k < 16 && g_route < (int)ns) ? in[k] : 0;
        }
        o = src >> g_shift;
      }
      S->TDR[0] = (uint32_t)o;
      if (++g_slot >= ns) { g_slot = 0; g_frames++; }
    }
  }
  if (S->RCSR & I2S_RCSR_FEF_MASK) { S->RCSR |= I2S_RCSR_FEF_MASK; g_rxerr++; }
  if (S->TCSR & I2S_TCSR_FEF_MASK) { S->TCSR |= I2S_TCSR_FEF_MASK; g_txerr++; }
  __DSB();
}

static void ak_w(uint8_t r, uint8_t v) {
  LPI2C2->MCR |= LPI2C_MCR_RRF_MASK | LPI2C_MCR_RTF_MASK; LPI2C2->MSR = 0x7F00u;
  LPI2C2->MTDR = LPI2C_MTDR_CMD(4) | (AK_ADDR << 1);
  LPI2C2->MTDR = LPI2C_MTDR_CMD(0) | r;
  LPI2C2->MTDR = LPI2C_MTDR_CMD(0) | v;
  LPI2C2->MTDR = LPI2C_MTDR_CMD(2);
  for (uint32_t to = 0; !(LPI2C2->MSR & (LPI2C_MSR_SDF_MASK | LPI2C_MSR_NDF_MASK)) && to < 400000u; to++) {}
  LPI2C2->MSR = 0x7F00u;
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
  NVIC_DisableIRQ(SAI1_IRQn);
  S->RCSR = 0; S->TCSR = 0;
  for (int t = 0; t < 100000 && ((S->RCSR & I2S_RCSR_RE_MASK) || (S->TCSR & I2S_TCSR_TE_MASK)); t++) {}
  S->TCSR = I2S_TCSR_SR_MASK | I2S_TCSR_FR_MASK; S->TCSR = 0;
  S->RCSR = I2S_RCSR_SR_MASK | I2S_RCSR_FR_MASK; S->RCSR = 0;
  uint32_t ns = g_fmt->slots, sywd = g_fmt->sywd, fse = g_fmt->fse;
  uint32_t r2 = I2S_RCR2_MSEL(1) | I2S_RCR2_BCD(1) | I2S_RCR2_DIV(0) | (g_bcp ? I2S_RCR2_BCP_MASK : 0);  // BCLK = MCLK/2
  uint32_t r4 = I2S_RCR4_FRSZ(ns - 1) | I2S_RCR4_SYWD(sywd - 1) | I2S_RCR4_MF(1) | I2S_RCR4_FSE(fse) | I2S_RCR4_FSD(1);
  uint32_t r5 = I2S_RCR5_WNW(31) | I2S_RCR5_W0W(31) | I2S_RCR5_FBT(31);
  S->RCR1 = I2S_RCR1_RFW(15);
  S->RCR2 = r2;                                   // async: RX is the master
  S->RCR3 = I2S_RCR3_RCE(1);
  S->RCR4 = r4; S->RCR5 = r5; S->RMR = 0;
  S->TCR1 = I2S_TCR1_TFW(16);
  S->TCR2 = I2S_TCR2_SYNC(1) | (r2 & ~I2S_TCR2_SYNC_MASK);   // TX synchronous to RX
  S->TCR3 = I2S_TCR3_TCE(1);
  S->TCR4 = r4; S->TCR5 = r5; S->TMR = 0;
  for (int i = 0; i < 16; i++) S->TDR[0] = 0;     // prefill (multiple of every slot count)
  g_slot = 0; g_frames = 0; g_rxerr = 0; g_txerr = 0;
  for (int i = 0; i < 8; i++) { g_peak[i] = 0; g_lowor[i] = 0; }
  S->TCSR = I2S_TCSR_TE_MASK | I2S_TCSR_BCE_MASK;
  S->RCSR = I2S_RCSR_RE_MASK | I2S_RCSR_BCE_MASK | I2S_RCSR_FRIE_MASK | I2S_RCSR_FEIE_MASK;
  NVIC_SetPriority(SAI1_IRQn, 1);
  NVIC_EnableIRQ(SAI1_IRQn);
}

int main(void) {
  board_init();  // built with -DPROBE_SKIP_MPU
  tusb_rhport_init_t dev_init = {.role = TUSB_ROLE_DEVICE, .speed = TUSB_SPEED_AUTO};
  tusb_init(BOARD_TUD_RHPORT, &dev_init);
  board_init_after_tusb();
  CCM->CCGR2 |= (3u << 8); CCM->CCGR0 |= (3u << 30);           // LPI2C2, GPIO2
  { volatile uint32_t *C = (volatile uint32_t *)0x400FC038u;   // LPI2C clock root = OSC 24 MHz
    *C = (*C & ~((0x3Fu << 19) | (1u << 18))) | (1u << 18); }
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_11_LPI2C2_SCL, I2C_PADCFG);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, 1U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_10_LPI2C2_SDA, I2C_PADCFG);
  lpi2c_cfg(LPI2C2);

  ak_w(0x00, 0x36);                 // codec: powered but held in reset (RSTN=0) while clocks start
  clocks_init(); pins_init(); sai_start();
  for (volatile int d = 0; d < 3000000; d++) {}
  ak_w(0x00, 0x37);                 // release RSTN: codec syncs to our MCLK/BCLK/SYNC

  uint32_t last = 0, t0 = tusb_time_millis_api(); char ln[256];
  while (1) {
    tud_task();
    static int armed = 0;
    while (tud_cdc_available()) {
      char c = (char)tud_cdc_read_char(); int re = 0;
      if (c == '!') { armed = 1; continue; }
      if (!armed) continue;
      armed = 0;
      for (unsigned i = 0; i < sizeof fmt / sizeof fmt[0]; i++) if (fmt[i].id == c) { g_fmt = &fmt[i]; re = 1; }
      if (c == 'p') { g_bcp = !g_bcp; re = 1; }
      if (c == 'o') g_out = !g_out;
      if (c == 'g' && g_shift > 0) g_shift--;
      if (c >= '1' && c <= '8') g_route = c - '1';
      if (c == '0') g_route = -1;
      if (c == 'q') { __DSB(); SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2); for (;;) {} }
      if (re) { g_out = 0; ak_w(0x00, 0x36); sai_start(); for (volatile int d = 0; d < 3000000; d++) {} ak_w(0x00, 0x37); }
    }
    uint32_t now = tusb_time_millis_api();
    if (now - last >= 500 && tud_cdc_connected()) {
      last = now;
      int n = snprintf(ln, sizeof ln, "[%c %s bcp=%d] frames=%lu err rx=%lu tx=%lu out=%s route=%d gain=-%ddB | peak",
                       g_fmt->id, g_fmt->desc, g_bcp, (unsigned long)g_frames, (unsigned long)g_rxerr,
                       (unsigned long)g_txerr, g_out ? "ON" : "muted", g_route + 1, 6 * g_shift);
      for (unsigned s = 0; s < g_fmt->slots && n < (int)sizeof ln - 20; s++) {
        n += snprintf(ln + n, sizeof ln - n, " s%u=%06lx/%02lx", s + 1, (unsigned long)g_peak[s], (unsigned long)g_lowor[s]);
        g_peak[s] = 0; g_lowor[s] = 0; }
      n += snprintf(ln + n, sizeof ln - n, "\r\n");
      tud_cdc_write(ln, (uint32_t)n); tud_cdc_write_flush();
    }
    if (now - t0 > 20u * 60u * 1000u) { __DSB(); SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2); for (;;) {} }  // 20 min safety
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
