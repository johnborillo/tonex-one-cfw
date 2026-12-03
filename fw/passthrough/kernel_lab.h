/* Kernel lab: time the A2 kernel option masks on the pedal.
 * Part of dsp_transport.h (split out 2026-12-01, no code changes): included once, at this
 * point, inside its TONEX_A2_RUNTIME section; relies on everything declared before it. */
/* ---- Kernel lab (2026-12-01): time the A2 kernel option masks on the pedal ----
 *   !sOxx   live kernel options = hex mask xx (from the next block; every mask is bit-identical)
 *   !sVST   live stats: "KS opts= blocks= proc_avg= proc_max= isr_max= late= guard="
 *   !sQxx   offline bench of mask xx: amps paused, 64 blocks of fixed noise through slot A's
 *           capture with interrupts off, in the three real placements (code ITCM + state DTCM =
 *           mono; code DTCM + state DTCM / ITCM = stereo left / right). Prints min/median
 *           cycles and an output CRC per placement; then restarts the amps (prewarm).
 *   !sVPR   CPU pipeline probes (cycles for 32 repetitions of each pattern).
 *   !sVRV / !sVEQ / !sVIR   reverb / EQ / cab IR fixed-input checks: "RVCHK|EQCHK|IRCHK ... crc=" */
static uint32_t dsp_lab_crc(uint32_t c, const float *p, unsigned n) {
  const uint8_t *b = (const uint8_t *)p;
  for (unsigned i = 0; i < 4u * n; i++) { c ^= b[i]; for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
  return c;
}
static void dsp_lab_send(const char *line, int n) { if (n > 0) eeprom_cdc_send(line, (uint32_t)n); }
static void dsp_lab_stats(void) {
  char line[160];
  uint32_t blocks = g_dsp_processed;
  uint64_t sum = g_proc_sum;
  uint32_t ic = g_isr_count; uint64_t is = g_isr_sum;
  int n = snprintf(line, sizeof line, "KS opts=%02lx blocks=%lu proc_avg=%lu proc_max=%lu isr_avg=%lu isr_max=%lu late=%lu guard=%lu\r\n",
                   (unsigned long)nam_a2_opts, (unsigned long)blocks, (unsigned long)(blocks ? sum / blocks : 0u),
                   (unsigned long)g_proc_max, (unsigned long)(ic ? is / ic : 0u), (unsigned long)g_isr_max,
                   (unsigned long)g_dsp_skipped, (unsigned long)g_dsp_guard);
  dsp_lab_send(line, n);
  n = snprintf(line, sizeof line, "LOOP max_ms=%lu tud=%lu rx=%lu ticks=%lu status=%lu last_rx=%s\r\n",
               (unsigned long)g_loop_max_ms, (unsigned long)g_loop_phase_ms[0], (unsigned long)g_loop_phase_ms[1],
               (unsigned long)g_loop_phase_ms[2], (unsigned long)g_loop_phase_ms[3], g_loop_tag);
  dsp_lab_send(line, n);
  n = snprintf(line, sizeof line, "LOOP2 byte_max_ms=%lu byte_tag=%s bytes_max=%lu send_max_ms=%lu timeouts=%lu drops=%lu\r\n",
               (unsigned long)g_loop_byte_max_ms, g_loop_btag, (unsigned long)g_loop_bytes_max,
               (unsigned long)g_cdc_send_max_ms, (unsigned long)g_cdc_timeouts, (unsigned long)g_cdc_drops);
  dsp_lab_send(line, n);
}
#define DSP_LAB_BLOCKS 64u
/* bench input in ITCM (FlexRAM-checked use, like the right amp's state): DTCM is nearly full */
__attribute__((section(".itcm_bss"), aligned(8))) static float g_lab_in[DSP_LAB_BLOCKS * NAM_A2_BLOCK];
static float g_lab_out[NAM_A2_BLOCK];
static uint32_t g_lab_cyc[DSP_LAB_BLOCKS];
static int dsp_lab_cmp(const void *a, const void *b) { uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b; return x < y ? -1 : x > y; }
static void dsp_lab_bench(uint32_t mask) {
  char line[200];
  if (!g_a2_ok || !g_a2_slots.slots[0].valid) { dsp_lab_send("KB error=no_capture_in_slot_A\r\n", 30); return; }
  int old = g_proc_nam;
  uint32_t old_opts = nam_a2_opts;
  g_proc_nam = 0; __DSB();                                       /* the amps stop using the states */
  for (uint32_t t0 = tusb_time_millis_api(); tusb_time_millis_api() - t0 < 3u;) {}
  uint32_t lcg = 12345u;
  for (unsigned i = 0; i < DSP_LAB_BLOCKS * NAM_A2_BLOCK; i++) { lcg = lcg * 1664525u + 1013904223u; g_lab_in[i] = (float)(int32_t)lcg * (0.3f / 2147483648.0f); }
  static const struct { const char *name; int itcm_code; int right_state; } P[3] = {{"mono", 1, 0}, {"stereoL", 0, 0}, {"stereoR", 0, 1}};
  for (unsigned q = 0; q < 3; q++) {
    dsp_a2_fn fn = P[q].itcm_code ? g_a2_itcm_fn : nam_a2_block_hot;
#if NAM_A2_MODELS > 1
    nam_a2_state *st = P[q].right_state ? &g_a2_state_r : &g_a2_state;
#else
    if (P[q].right_state) continue;
    nam_a2_state *st = &g_a2_state;
#endif
    if (!fn) continue;
    nam_a2_opts = mask;
    nam_a2_reset(st);
    dsp_a2_prewarm(&nam_a2_models[0], st);       /* through the hot entry (no extra kernel copy) */
    uint32_t crc = 0xFFFFFFFFu;
    for (unsigned b = 0; b < DSP_LAB_BLOCKS; b++) {
      __disable_irq();
      uint32_t t0 = DWT->CYCCNT;
      fn(&nam_a2_models[0], st, g_lab_in + b * NAM_A2_BLOCK, g_lab_out, NAM_A2_BLOCK);
      g_lab_cyc[b] = DWT->CYCCNT - t0;
      __enable_irq();
      crc = dsp_lab_crc(crc, g_lab_out, NAM_A2_BLOCK);
    }
    uint32_t prof[4] = {st->prof[0], st->prof[1], st->prof[2], st->prof[3]};
    qsort(g_lab_cyc, DSP_LAB_BLOCKS, sizeof g_lab_cyc[0], dsp_lab_cmp);
    int n = snprintf(line, sizeof line, "KB opts=%02lx where=%s min=%lu med=%lu max=%lu crc=%08lx wcrc=%08lx\r\n",
                     (unsigned long)mask, P[q].name, (unsigned long)g_lab_cyc[0], (unsigned long)g_lab_cyc[DSP_LAB_BLOCKS / 2],
                     (unsigned long)g_lab_cyc[DSP_LAB_BLOCKS - 1], (unsigned long)(crc ^ 0xFFFFFFFFu),
                     (unsigned long)g_a2_slots.slots[0].crc);   /* wcrc: slot A's weights CRC (identifies the capture) */
    (void)prof;
    dsp_lab_send(line, n);
  }
  nam_a2_opts = old_opts;
  g_proc_nam = old;                                              /* restart (zero + prewarm) as on any select */
  dsp_set_mode(g_dsp_mode, g_dsp_src);
}
/* Pipeline probes: each runs a 32x-unrolled pattern with interrupts off. */
#define DSP_LAB_PROBE(label, body, clob...) do { \
    uint32_t t0, t1; __disable_irq(); t0 = DWT->CYCCNT; \
    __asm volatile(".rept 32\n" body ".endr\n" : : "r"(g_lab_out) : clob); \
    t1 = DWT->CYCCNT; __enable_irq(); \
    n += snprintf(line + n, sizeof line - (size_t)n, " %s=%lu", label, (unsigned long)(t1 - t0)); } while (0)
static void dsp_lab_probe(void) {
  char line[400]; int n = snprintf(line, sizeof line, "KP");
  DSP_LAB_PROBE("empty", "", "memory");
  DSP_LAB_PROBE("fma_dep", "vfma.f32 s0, s1, s2\n", "s0", "memory");
  DSP_LAB_PROBE("fma_3ch", "vfma.f32 s0, s1, s2\n vfma.f32 s3, s1, s2\n vfma.f32 s4, s1, s2\n", "s0", "s3", "s4", "memory");
  DSP_LAB_PROBE("fma_6ch", "vfma.f32 s0, s1, s2\n vfma.f32 s3, s1, s2\n vfma.f32 s4, s1, s2\n vfma.f32 s5, s1, s2\n vfma.f32 s6, s1, s2\n vfma.f32 s7, s1, s2\n",
                "s0", "s3", "s4", "s5", "s6", "s7", "memory");
  DSP_LAB_PROBE("vldm3", "vldmia %0, {s8-s10}\n", "s8", "s9", "s10", "memory");
  DSP_LAB_PROBE("vldm6", "vldmia %0, {s8-s13}\n", "s8", "s9", "s10", "s11", "s12", "s13", "memory");
  DSP_LAB_PROBE("vstm3", "vstmia %0, {s8-s10}\n", "memory");
  DSP_LAB_PROBE("ldm3_fma3", "vldmia %0, {s8-s10}\n vfma.f32 s0, s1, s2\n vfma.f32 s3, s1, s2\n vfma.f32 s4, s1, s2\n",
                "s0", "s3", "s4", "s8", "s9", "s10", "memory");
  DSP_LAB_PROBE("load_use", "vldmia %0, {s8-s10}\n vfma.f32 s0, s1, s8\n", "s0", "s8", "s9", "s10", "memory");
  DSP_LAB_PROBE("vmaxnm_dep", "vmaxnm.f32 s0, s0, s1\n", "s0", "memory");
  DSP_LAB_PROBE("vadd_dep", "vadd.f32 s0, s0, s1\n", "s0", "memory");
  DSP_LAB_PROBE("vmul_vmax", "vmul.f32 s3, s0, s1\n vmaxnm.f32 s4, s0, s3\n", "s3", "s4", "memory");
  {                                               /* SAI register read cost (RCSR: read-only, harmless) */
    uint32_t t0, t1, acc = 0; __disable_irq(); t0 = DWT->CYCCNT;
    for (int i = 0; i < 32; i++) acc += SAI1->RCSR;
    t1 = DWT->CYCCNT; __enable_irq(); (void)acc;
    n += snprintf(line + n, sizeof line - (size_t)n, " sai_read32=%lu", (unsigned long)(t1 - t0));
  }
  n += snprintf(line + n, sizeof line - (size_t)n, "\r\n");
  dsp_lab_send(line, n);
}
#include "reverb_check.h"
static void dsp_lab_reverb(void) {
  if (!g_a2_ok) return;
  bool on = g_rev_on;
  g_rev_on = false; __DSB();             /* PendSV relinquishes the hall state */
  uint32_t crc = rv_check(&g_rev_s);
  rv_reset(&g_rev_s); __DSB(); g_rev_on = on;
  char line[96];
  int n = snprintf(line, sizeof line, "RVCHK frames=%u mod=50 rate=10 low=15 crc=%08lx\r\n",
                   RV_CHECK_FRAMES, (unsigned long)crc);
  dsp_lab_send(line, n);
}
#include "geq_check.h"
static void dsp_lab_geq(void) {                       /* own parameters and states: the live EQ keeps running */
  uint32_t crc = geq_check();
  char line[64];
  int n = snprintf(line, sizeof line, "EQCHK frames=%u crc=%08lx\r\n", GEQ_CHECK_FRAMES, (unsigned long)crc);
  dsp_lab_send(line, n);
}
#include "ir_check.h"
/* Borrows the live IR spectra and states (the IR stage plays its dry share for ~10 ms) and the
 * upload staging buffer as scratch, so it refuses while an IR upload is in flight or staged. */
static void dsp_lab_ir(void) {
  if (!g_a2_ok) return;
  char line[80]; int n;
  if (g_ir_store.phase || g_ir_store.staged_valid) {
    n = snprintf(line, sizeof line, "IRCHK busy\r\n"); dsp_lab_send(line, n); return;
  }
  g_ir_ready = false; __DSB();
  uint32_t crc = ir_check(g_ir_f, g_ir_s, (float *)(void *)g_ir_store.staging);
  g_ir_key = 0xFFFFFFFFu; dsp_ir_tick();          /* the live IRs back */
  n = snprintf(line, sizeof line, "IRCHK frames=%u crc=%08lx\r\n", IR_CHECK_FRAMES, (unsigned long)crc);
  dsp_lab_send(line, n);
}
static void dsp_lab_command(const char *w) {          /* w = the 3 characters after !s */
  int v = dsp_hex2(w + 1);
  if (w[0] == 'O' && v >= 0) { nam_a2_opts = (uint32_t)v; dsp_lab_stats(); }
  else if (w[0] == 'Q' && v >= 0) dsp_lab_bench((uint32_t)v);
  else if (w[0] == 'V' && w[1] == 'S' && w[2] == 'T') dsp_lab_stats();
  else if (w[0] == 'V' && w[1] == 'R' && w[2] == 'V') dsp_lab_reverb();
  else if (w[0] == 'V' && w[1] == 'E' && w[2] == 'Q') dsp_lab_geq();
  else if (w[0] == 'V' && w[1] == 'I' && w[2] == 'R') dsp_lab_ir();
  else if (w[0] == 'V' && w[1] == 'P' && w[2] == 'R') dsp_lab_probe();
}

