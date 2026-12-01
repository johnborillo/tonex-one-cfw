/* Experimental mono DSP transport (opt-in: build_audio.py --dsp, -DTONEX_DSP).
 * Included by main.c after the dry-path state. The default build never includes it.
 *
 * Modes (!m): 0 = established dry FIFO path (default, unchanged ISR),
 *             1 = DSP, processing deferred to PendSV (lowest-priority exception),
 *             2 = DSP, processing inline in the SAI FIFO interrupt (comparison).
 * Both DSP modes have exactly DSP_LATENCY_FRAMES of added latency (see dsp_block.h).
 * Processor (!s+dd/-dd): 0 dB = bypass copy, otherwise exact 6 dB-step gain.
 * Source (!r0/!r1): input slot 1, or a deterministic test vector whose output is
 * captured/measured but never sent to the DAC (DAC words are zero).
 * Synthetic load (!iNNN): NNN thousand busy cycles added to each processed block,
 * for scheduling-headroom measurement.
 * NAM fixture (!sNAM, only with -DTONEX_DSP_NAM): the verified 48 kHz LSTM test
 * fixture as the processor. The transport runs at 44.1 kHz, so its output is
 * measured/captured only and DAC words are always zero. Model state, ring and
 * test-vector generator all reset together on every !m/!r, so the host can
 * replay the identical input stream through the same kernel.
 * Synthetic LSTM (!sLnn, nn = 01..24, -DTONEX_DSP_NAM): deterministic, untrained
 * weights from nam_synth.h, for model-size cost sweeps; same DAC-zero rule.
 * Sample rate (!~44 / !~48): reprograms the audio PLL for MCLK = 256fs and runs the
 * full clean-profile startup (PDN cycle, codec map, muted). AK4619 FS[2:0]=000
 * covers 8-48 kHz at 256fs and de-emphasis is off (0x13=05), so the verified codec
 * register map is unchanged. !A/!R always return to the established 44.1 kHz.
 * Guard: a late block or FIFO error while experimental work is active (synthetic
 * load or NAM) clears the load and falls back to bypass, so neither can starve
 * USB or keep missing deadlines.
 */
#ifndef TONEX_DSP_TRANSPORT_H
#define TONEX_DSP_TRANSPORT_H
#include "dsp_block.h"
#ifdef TONEX_DSP_NAM
#include "nam_fixture.h"
#include "nam_synth.h"
static nam_lstm_state g_nam_state;
static bool g_nam_valid;
#define DSP_SYNTH_MAX_HIDDEN 24u   /* hidden 32 would push .bss past the loader IVT at 0x2001D000 */
static float g_synth_weights[NAM_SYNTH_WEIGHTS(DSP_SYNTH_MAX_HIDDEN)];   /* !sLnn: size sweeps only */
static nam_lstm_model g_synth_model;
static const nam_lstm_model *g_nam_model = &nam_fixture_model;
#endif

#ifdef TONEX_DSP_A2
/* NAM A2 WaveNet (!sA2N). Needs IK's FlexRAM bank map, which survives into our RAM
 * image (GPR17 = 0xFFFFAAAA: 256 KB DTCM + 256 KB ITCM). The state lives in NOLOAD
 * regions beyond the loaded image (fw/tonex_dtcm.ld), so it is only touched after
 * dsp_flexram_ok() confirms the banks exist. Output never reaches the DAC here. */
#define NAM_A2_HOT_SECTION ".a2hot"   /* kernel entry in its own section, copied to ITCM */
#define NAM_A2_CYCLES() (DWT->CYCCNT)  /* per-stage kernel profile in the status line */
#define NAM_A2_HAVE_VMAXNM 1           /* -mfpu=fpv5-d16: VMAXNM exists (assembler rejects it otherwise) */
#define NAM_A2_ASM_M7 1                /* hand-scheduled 3-channel inner loops (bit-identical to C) */
#ifdef TONEX_A2_SYNTH
#include "nam_a2_synth.h"
__attribute__((section(".dtcm_hi"))) static float g_a2_weights[NAM_A2_WEIGHTS];
static nam_a2_model g_a2_model = {g_a2_weights, 48000u};
#define DSP_A2_NAME "a2synth"
#elif defined(TONEX_A2_RUNTIME)
#include "nam_a2.h"
#include "a2_upload.h"
#include "a2_bank.h"
#include "pedal_controls.h"
/* Pedal controls (see pedal_controls.h): EQ coefficient double buffer, per-channel EQ state,
 * master volume gain. Flat EQ and unity volume leave the audio path bit-identical. */
static pc_eq g_eq_set[2][2];           /* [buffer][channel: 0 = left/mono, 1 = right] */
static volatile unsigned g_eq_cur;
static volatile bool g_eq_on;
static pc_bq_state g_eq_st[2][2];
static volatile float g_vol_gain = 1.0f;
static bool g_slot_quiet;               /* controls/bank actions: no CDC replies (never block) */
_Static_assert(NAM_A2_WEIGHTS == A2_UPLOAD_FLOATS && NAM_A2_C == 3, "runtime slots require A2-Lite");
#define NAM_A2_MODELS 2
__attribute__((section(".itcm_bss"))) static float g_a2_slot_buffers[3][NAM_A2_WEIGHTS];
static a2_upload_store g_a2_slots;
static nam_a2_model nam_a2_models[NAM_A2_MODELS];
static unsigned g_a2_selected;
#define g_a2_model (nam_a2_models[g_a2_stereo ? 0u : g_a2_selected])
#define DSP_A2_NAME "a2slot"
#else
#include "nam_a2_model.h"
#define g_a2_model nam_a2_model_data
#define DSP_A2_NAME "a2model"
#endif
#ifndef NAM_A2_MODELS
#define NAM_A2_MODELS 1
#endif
#if NAM_A2_C <= 3
__attribute__((section(".dtcm_hi"))) static nam_a2_state g_a2_state;   /* ~95 KB, left / mono */
#else
__attribute__((section(".itcm_bss"))) static nam_a2_state g_a2_state;  /* ~240 KB */
#endif
#if NAM_A2_MODELS > 1
/* Stereo pair (!sA2M measure / !sA2S listen): one input, model 0 -> left (slots 1-2),
 * model 1 -> right (slots 3-4; slot 1 = jack left, slot 3 = jack right, confirmed by ear). */
__attribute__((section(".itcm_bss"))) static nam_a2_state g_a2_state_r;  /* ~95 KB, right */
#endif
static volatile int g_a2_stereo;
static bool g_a2_ok;
/* Listening (!sA2L) lets A2 output reach the DAC, but only with ADC input, sample
 * output on, and the model's own rate (48 kHz). !sA2N = measure only (DAC zero).
 * Input trim (!sT+n / !sT-n, 6 dB steps, -12..+18 dB) scales the model input only. */
static volatile int g_a2_listen;
/* Model input trim (drive) in 0.5 dB units, -24..+24 dB: !sDxx (xx hex, trim = (xx - 0x30) / 2 dB),
 * legacy !sT+n/-n = 6 dB steps. Exact float32(10^(dB/20)) table so host replay can match. */
static volatile int g_a2_trim_hd;
/* Per-amp (per-slot) controls, 0.5 dB units, -24..+24 dB, same table:
 *   !sExx / !sFxx = slot A / B input (drive, multiplies the master trim)
 *   !sGxx / !sHxx = slot A / B output (level; only while a model plays, so bypass stays at
 *                   the master level). Runtime values: the desktop app re-applies them. */
static volatile int8_t g_slot_in_hd[2], g_slot_out_hd[2];
static float g_a2_in_l[DSP_BLOCK_FRAMES], g_a2_in_r[DSP_BLOCK_FRAMES];   /* PendSV only */
#ifdef TONEX_A2_RUNTIME
#define DSP_MONO_SLOT g_a2_selected
#else
#define DSP_MONO_SLOT 0u
#endif
static int dsp_hex2(const char *h) {     /* two hex digits -> 0..255, -1 if invalid */
  int v = 0;
  for (int q = 0; q < 2; q++) {
    char c = h[q];
    int d = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
    if (d < 0) return -1;
    v = v * 16 + d;
  }
  return v;
}
static const float dsp_trim_gain[97] = {  /* index = half-dB + 48 */
  0x1.0270ac0000000p-4f, 0x1.11c0f00000000p-4f, 0x1.21f97e0000000p-4f, 0x1.33281c0000000p-4f,
  0x1.455b5a0000000p-4f, 0x1.58a2ac0000000p-4f, 0x1.6d0e700000000p-4f, 0x1.82aff60000000p-4f,
  0x1.99999a0000000p-4f, 0x1.b1dece0000000p-4f, 0x1.cb942a0000000p-4f, 0x1.e6cf7e0000000p-4f,
  0x1.01d3f20000000p-3f, 0x1.111aee0000000p-3f, 0x1.2149a60000000p-3f, 0x1.326dd80000000p-3f,
  0x1.44960c0000000p-3f, 0x1.57d1ae0000000p-3f, 0x1.6c310e0000000p-3f, 0x1.81c5760000000p-3f,
  0x1.98a1360000000p-3f, 0x1.b0d7b20000000p-3f, 0x1.ca7d760000000p-3f, 0x1.e5a8480000000p-3f,
  0x1.0137980000000p-2f, 0x1.1075500000000p-2f, 0x1.209a380000000p-2f, 0x1.31b4040000000p-2f,
  0x1.43d1360000000p-2f, 0x1.57012e0000000p-2f, 0x1.6b54340000000p-2f, 0x1.80db860000000p-2f,
  0x1.97a9680000000p-2f, 0x1.afd1360000000p-2f, 0x1.c9676c0000000p-2f, 0x1.e481c40000000p-2f,
  0x1.009b9c0000000p-1f, 0x1.0fd0160000000p-1f, 0x1.1feb340000000p-1f, 0x1.30faa00000000p-1f,
  0x1.430cd80000000p-1f, 0x1.56312c0000000p-1f, 0x1.6a77de0000000p-1f, 0x1.7ff2220000000p-1f,
  0x1.96b2300000000p-1f, 0x1.aecb580000000p-1f, 0x1.c8520a0000000p-1f, 0x1.e35bf20000000p-1f,
  0x1.0000000000000p+0f, 0x1.0f2b400000000p+0f, 0x1.1f3c9a0000000p+0f, 0x1.3041ae0000000p+0f,
  0x1.4248f00000000p+0f, 0x1.5561aa0000000p+0f, 0x1.699c100000000p+0f, 0x1.7f094c0000000p+0f,
  0x1.95bb900000000p+0f, 0x1.adc61a0000000p+0f, 0x1.c73d520000000p+0f, 0x1.e236d40000000p+0f,
  0x1.fec9820000000p+0f, 0x1.0e86d00000000p+1f, 0x1.1e8e6a0000000p+1f, 0x1.2f892c0000000p+1f,
  0x1.41857e0000000p+1f, 0x1.5492a40000000p+1f, 0x1.68c0c60000000p+1f, 0x1.7e21040000000p+1f,
  0x1.94c5840000000p+1f, 0x1.acc17a0000000p+1f, 0x1.c629400000000p+1f, 0x1.e112660000000p+1f,
  0x1.fd93c20000000p+1f, 0x1.0de2c20000000p+2f, 0x1.1de0a40000000p+2f, 0x1.2ed11a0000000p+2f,
  0x1.40c2840000000p+2f, 0x1.53c41c0000000p+2f, 0x1.67e6000000000p+2f, 0x1.7d394a0000000p+2f,
  0x1.93d00e0000000p+2f, 0x1.abbd780000000p+2f, 0x1.c515d60000000p+2f, 0x1.dfeeaa0000000p+2f,
  0x1.fc5ebc0000000p+2f, 0x1.0d3f180000000p+3f, 0x1.1d33460000000p+3f, 0x1.2e19780000000p+3f,
  0x1.4000000000000p+3f, 0x1.52f6100000000p+3f, 0x1.670bc00000000p+3f, 0x1.7c521a0000000p+3f,
  0x1.92db2c0000000p+3f, 0x1.aaba140000000p+3f, 0x1.c403140000000p+3f, 0x1.decba00000000p+3f,
  0x1.fb2a740000000p+3f};
static dsp_dc_blocker g_a2_dc, g_a2_dc_r;
static volatile uint32_t g_a2_prewarm_cycles;
/* Kernel code location (!sXIT = ITCM copy, default when available; !sXDT = original in DTCM). Same machine code;
 * the copy keeps the original 8-byte alignment so PC-relative literal loads still work. */
typedef void (*dsp_a2_fn)(const nam_a2_model *, nam_a2_state *, const float *, float *, unsigned);
extern char __a2hot_start[], __a2hot_end[];
#if NAM_A2_C <= 3
__attribute__((section(".itcm_bss"), aligned(8))) static uint8_t g_a2_itcm_code[16384];
#else
static uint8_t g_a2_itcm_code[1];   /* A2-Full benchmark: its ~250 KB state needs all of ITCM */
#endif
static dsp_a2_fn g_a2_itcm_fn;
static volatile int g_a2_code_itcm;
static void dsp_a2_itcm_init(void) {
  if (sizeof g_a2_itcm_code < 1024) return;   /* no ITCM code copy in this build */
  uintptr_t start = (uintptr_t)__a2hot_start, end = (uintptr_t)__a2hot_end, off = start & 7u;
  uintptr_t fn = (uintptr_t)nam_a2_block_hot & ~1u;
  if (end <= start || end - start + off > sizeof g_a2_itcm_code || fn < start || fn >= end) return;
  volatile uint8_t *dst = g_a2_itcm_code + off;
  for (uintptr_t k = 0; k < end - start; k++) dst[k] = ((const uint8_t *)start)[k];
  for (uintptr_t k = 0; k < end - start; k++) if (dst[k] != ((const uint8_t *)start)[k]) return;
  __DSB(); __ISB();
  g_a2_itcm_fn = (dsp_a2_fn)((uintptr_t)g_a2_itcm_code + off + (fn - start) + 1u);   /* Thumb */
  g_a2_code_itcm = 1;      /* mono/compiled defaults; runtime stereo selection uses DTCM below */
}
static bool dsp_flexram_ok(void) {
  uint32_t gpr16 = IOMUXC_GPR->GPR16, gpr17 = IOMUXC_GPR->GPR17;
  uint32_t itcmcr = *(volatile uint32_t *)0xE000EF90u, dtcmcr = *(volatile uint32_t *)0xE000EF94u;
  bool banks = (gpr16 & 4u) && (gpr17 & 0xFFFFu) == 0xAAAAu && (gpr17 >> 16) == 0xFFFFu;
  bool tcm = (itcmcr & 1u) && (dtcmcr & 1u) && ((itcmcr >> 3) & 0xFu) >= 9u && ((dtcmcr >> 3) & 0xFu) >= 9u;
  return banks && tcm;                     /* >= 256 KB each, enabled */
}
#endif

#ifdef TONEX_DSP_A2
static bool dsp_a2_available(bool stereo) {
#ifdef TONEX_A2_RUNTIME
  return g_a2_ok && g_a2_slots.slots[stereo ? 0u : g_a2_selected].valid &&
         (!stereo || g_a2_slots.slots[1].valid);
#else
  (void)stereo; return g_a2_ok;
#endif
}
#ifdef TONEX_A2_RUNTIME
static void dsp_a2_prewarm(const nam_a2_model *m, nam_a2_state *state) {
  float zero[NAM_A2_BLOCK]={0}, out[NAM_A2_BLOCK];
  dsp_a2_fn fn=g_a2_code_itcm && g_a2_itcm_fn ? g_a2_itcm_fn : nam_a2_block_hot;
  for (unsigned left=NAM_A2_PREWARM;left;) {
    unsigned n=left<NAM_A2_BLOCK?left:NAM_A2_BLOCK;
    fn(m,state,zero,out,n); left-=n;
    tud_task();                         /* thread-mode prewarm never starves USB */
  }
}
#else
#define dsp_a2_prewarm nam_a2_prewarm
#endif
static void dsp_a2_restart(void) {          /* thread mode, with g_proc_nam != 2 */
  uint32_t t0 = DWT->CYCCNT;
  nam_a2_reset(&g_a2_state);
  dsp_a2_prewarm(&g_a2_model, &g_a2_state); /* ~200 blocks of silence, ~75 ms */
#if NAM_A2_MODELS > 1
  if (g_a2_stereo) { nam_a2_reset(&g_a2_state_r); dsp_a2_prewarm(&nam_a2_models[1], &g_a2_state_r); }
#endif
  g_a2_dc.primed = false; g_a2_dc_r.primed = false;
  g_a2_prewarm_cycles = DWT->CYCCNT - t0;
}
#endif

#define DSP_LOAD_MAX_KCYCLES 600u
static dsp_ring g_ring;
static dsp_processor g_proc = {DSP_PROC_BYPASS, 1.0f};
static volatile int g_dsp_mode = 0, g_dsp_src = 0, g_proc_db = 0, g_proc_nam = 0;
static volatile uint32_t g_dsp_load;            /* synthetic busy cycles per block */
static volatile uint32_t g_dsp_processed, g_dsp_skipped, g_dsp_unpublished, g_dsp_guard;
static volatile uint32_t g_proc_last, g_proc_max, g_proc_win, g_isr_max, g_isr_win;
static uint32_t g_dsp_last_block = DSP_NO_BLOCK, g_test_lcg = 1;
static float g_dsp_y;                           /* current frame's mono output (pre output gain) */
static int32_t g_dsp_word, g_dsp_word2;         /* current frame's output words (left/mono, right) */
static volatile int g_cap_right;                /* !sKRC: !C records the right output */
/* Optional left/right balance (!sBLn / !sBRn: turn that side down n dB, n = hex digit 0..F = 0..15 dB). Default 0 dB
 * on both = native capture levels (bit-identical to no balance); !A/!R reset it. A stereo
 * pair may carry an optional default from tools/prepare_a2_model.py --balance-db. */
static const float dsp_db_atten[16] = {  /* float32(10^(-n/20)), n = 0..15 dB */
  0x1.0000000000000p+0f, 0x1.c8520a0000000p-1f, 0x1.96b2300000000p-1f, 0x1.6a77de0000000p-1f,
  0x1.430cd80000000p-1f, 0x1.1feb340000000p-1f, 0x1.009b9c0000000p-1f, 0x1.c9676c0000000p-2f,
  0x1.97a9680000000p-2f, 0x1.6b54340000000p-2f, 0x1.43d1360000000p-2f, 0x1.209a380000000p-2f,
  0x1.0137980000000p-2f, 0x1.ca7d760000000p-3f, 0x1.98a1360000000p-3f, 0x1.6c310e0000000p-3f};
static volatile uint8_t g_bal_l, g_bal_r;
/* Optional fast meters for the desktop UI (!sMT1 on / !sMT0 off, default off): every 50 ms
 * "MTR in=<peak> l=<peak> r=<peak> clips=<n>" (24-bit peak magnitudes since the last line).
 * in = input slot 1 (ADC), l/r = words actually sent to the left (slot 1) / right (slot 3)
 * DAC, so mute/bypass/balance are reflected. Lines are dropped, never blocked, if the
 * CDC FIFO is busy. Only DSP modes (m1/m2) update them; the dry ISR (m0) does not. */
static volatile int g_mtr_on;
static volatile uint32_t g_mtr_in, g_mtr_l, g_mtr_r;

static void audio_apply_clean(void);
static volatile uint32_t g_rate = 44100, g_rate_req = 44100;
static void dsp_apply_rate(void) {          /* called by audio_apply_clean with SAI stopped */
  if (g_rate_req == g_rate) return;
  const clock_audio_pll_config_t pll44 = {.loopDivider = 30, .postDivider = 1, .numerator = 1056, .denominator = 10000}; /* 722.5344 MHz */
  const clock_audio_pll_config_t pll48 = {.loopDivider = 32, .postDivider = 1, .numerator = 768, .denominator = 1000};   /* 786.432 MHz */
  CLOCK_InitAudioPll(g_rate_req == 48000 ? &pll48 : &pll44);   /* /4 /16 -> 256fs MCLK */
  g_rate = g_rate_req;
}

/* Any CPU fault in an experimental DSP image resets the chip (SYSRESETREQ, like !q):
 * the ROM boots stock firmware instead of the pedal hanging until a power cycle. */
static void dsp_fault_reset(void) { __DSB(); SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2); for (;;) {} }
void HardFault_Handler(void) { dsp_fault_reset(); }
void MemManage_Handler(void) { dsp_fault_reset(); }
void BusFault_Handler(void) { dsp_fault_reset(); }
void UsageFault_Handler(void) { dsp_fault_reset(); }

static void dsp_guard_trip(void) {
  if (g_dsp_load || g_proc_nam) { g_dsp_load = 0; g_proc_nam = 0; g_dsp_guard++; }
}

extern uint32_t __StackLimit, __StackTop;
static bool g_dsp_stack_marked;
static void dsp_stack_mark(void) {        /* call first in main(): paints unused stack */
  uintptr_t lower = (uintptr_t)&__StackLimit, upper = (uintptr_t)__get_MSP() - 128u;
  if (upper <= lower || upper >= (uintptr_t)&__StackTop) return;
  for (uintptr_t q = lower; q < upper; q += sizeof(uint32_t)) *(volatile uint32_t *)q = 0xa5a55a5au;
  g_dsp_stack_marked = true;
}
static uint32_t dsp_stack_used(void) {    /* conservative observed high-water, bytes */
  if (!g_dsp_stack_marked) return 0;
  uintptr_t q = (uintptr_t)&__StackLimit, top = (uintptr_t)&__StackTop;
  while (q < top && *(volatile uint32_t *)q == 0xa5a55a5au) q += sizeof(uint32_t);
  return (uint32_t)(top - q);
}

static void dsp_run_block(uint32_t b) {
  if (g_dsp_last_block != DSP_NO_BLOCK && b > g_dsp_last_block + 1u) g_dsp_skipped += b - g_dsp_last_block - 1u;
  g_dsp_last_block = b;
  uint32_t start = DWT->CYCCNT;
  dsp_processor p = g_proc;
  uint32_t load = g_dsp_load;
  if (load) while ((uint32_t)(DWT->CYCCNT - start) < load) {}
  bool published;
#ifdef TONEX_DSP_A2
  if (g_proc_nam == 2 && g_a2_ok) {
    unsigned idx = dsp_ring_begin(&g_ring, b);
    /* model input = guitar * master trim * that amp's trim (float32, in this order) */
    int hd = g_a2_trim_hd;
    if (hd < -48 || hd > 48) hd = 0;
    unsigned ls = g_a2_stereo ? 0u : DSP_MONO_SLOT;
    int hl = g_slot_in_hd[ls & 1u], hr = g_slot_in_hd[1];
    if (hl < -48 || hl > 48) hl = 0;
    if (hr < -48 || hr > 48) hr = 0;
    const float *raw = g_ring.in[idx], *in_l = raw, *in_r = raw;
    if (hd || hl) {                       /* no trim set: the raw block, bit-identical to before */
      float tl = dsp_trim_gain[hd + 48] * dsp_trim_gain[hl + 48];
      for (unsigned k = 0; k < DSP_BLOCK_FRAMES; k++) g_a2_in_l[k] = raw[k] * tl;
      in_l = g_a2_in_l;
    }
    if (hd || hr) {
      float tr = dsp_trim_gain[hd + 48] * dsp_trim_gain[hr + 48];
      for (unsigned k = 0; k < DSP_BLOCK_FRAMES; k++) g_a2_in_r[k] = raw[k] * tr;
      in_r = g_a2_in_r;
    }
    (void)in_r;
    dsp_a2_fn fn = g_a2_code_itcm && g_a2_itcm_fn ? g_a2_itcm_fn : nam_a2_block_hot;
    fn(&g_a2_model, &g_a2_state, in_l, g_ring.out[idx], DSP_BLOCK_FRAMES);
    if (g_a2_listen) dsp_dc_block(&g_a2_dc, g_ring.out[idx], DSP_BLOCK_FRAMES, DSP_DC_R_48K);
#if NAM_A2_MODELS > 1
    if (g_a2_stereo) {           /* same (trimmed) input block, second model, second output */
      fn(&nam_a2_models[1], &g_a2_state_r, in_r, g_ring.out2[idx], DSP_BLOCK_FRAMES);
      if (g_a2_listen) dsp_dc_block(&g_a2_dc_r, g_ring.out2[idx], DSP_BLOCK_FRAMES, DSP_DC_R_48K);
    }
#endif
#ifdef TONEX_A2_RUNTIME
    if (g_eq_on) {                /* pedal bass/treble after the amp(s) */
      const pc_eq *eq = g_eq_set[g_eq_cur & 1u];
      pc_eq_block(&eq[0], g_eq_st[0], g_ring.out[idx], DSP_BLOCK_FRAMES);
      if (g_a2_stereo) pc_eq_block(&eq[1], g_eq_st[1], g_ring.out2[idx], DSP_BLOCK_FRAMES);
    }
#endif
    published = dsp_ring_publish(&g_ring, b);
  } else
#endif
#ifdef TONEX_DSP_NAM
  if (g_proc_nam == 1 && g_nam_valid) {
    unsigned idx = dsp_ring_begin(&g_ring, b);
    nam_lstm_block(g_nam_model, &g_nam_state, g_ring.in[idx], g_ring.out[idx], DSP_BLOCK_FRAMES);
    published = dsp_ring_publish(&g_ring, b);
  } else
#endif
  published = dsp_ring_process(&g_ring, &p, b);
  uint32_t used = DWT->CYCCNT - start;
  g_proc_last = used;
  if (used > g_proc_max) g_proc_max = used;
  if (used > g_proc_win) g_proc_win = used;
  g_dsp_processed++;
  if (!published) { g_dsp_unpublished++; dsp_guard_trip(); }
}

void PendSV_Handler(void) {
  uint32_t b = g_ring.completed;
  if (g_dsp_mode != 1 || b == DSP_NO_BLOCK || b == g_dsp_last_block) return;
  dsp_run_block(b);
}

static inline int32_t dsp_test_word(void) {
  g_test_lcg = 1664525u * g_test_lcg + 1013904223u;
  return ((int32_t)g_test_lcg >> 10) * 256;     /* 22-bit value: about -12 dBFS peak */
}

static void dsp_sai_isr(void) {
  uint32_t isr_start = DWT->CYCCNT;
  I2S_Type *S = SAI1;
  uint32_t ns = g_fmt->slots;
  int pat = g_pat, out = g_out, src = g_dsp_src;
  int dac = out && !src && !g_proc_nam;          /* models never reach the DAC unless... */
#ifdef TONEX_DSP_A2
  if (out && !src && g_proc_nam == 2 && g_a2_listen && g_rate == g_a2_model.sample_rate) dac = 1;  /* ...A2 listening */
#endif
  float out_gain = dsp_shift_gain(g_shift);
#ifdef TONEX_A2_RUNTIME
  out_gain *= g_vol_gain;                          /* pedal volume knob (1.0 unless controls are on) */
#endif
#ifdef TONEX_DSP_A2
  const int stereo = g_proc_nam == 2 && g_a2_stereo;
#else
  const int stereo = 0;
#endif
  const unsigned bal_l = g_bal_l, bal_r = g_bal_r;
  float amp_l = 1.0f, amp_r = 1.0f;                /* per-amp output, only while a model plays */
  int ol = 0, orr = 0;
#ifdef TONEX_DSP_A2
  if (g_proc_nam == 2) {
    unsigned ls = stereo ? 0u : DSP_MONO_SLOT, rs = stereo ? 1u : ls;
    ol = g_slot_out_hd[ls & 1u]; orr = g_slot_out_hd[rs & 1u];
    if (ol < -48 || ol > 48) ol = 0;
    if (orr < -48 || orr > 48) orr = 0;
    amp_l = dsp_trim_gain[ol + 48];
    amp_r = dsp_trim_gain[orr + 48];
  }
#endif
  const float gain_l = out_gain * dsp_db_atten[bal_l < 16u ? bal_l : 0u] * amp_l;
  const float gain_r = out_gain * dsp_db_atten[bal_r < 16u ? bal_r : 0u] * amp_r;
  const int split = stereo || bal_l != bal_r || ol != orr;   /* left and right words differ */
  while (S->RCSR & I2S_RCSR_FRF_MASK) {
    int32_t in[16];
    for (int i = 0; i < 16; i++) in[i] = (int32_t)S->RDR[0];
    for (int i = 0; i < 16; i++) {
      uint32_t sl = g_slot;
      int32_t v = in[i] >> 8;
      uint32_t a = (uint32_t)(v < 0 ? -v : v);
      if (a > g_peak[sl]) g_peak[sl] = a;
      g_lowor[sl] |= (uint32_t)in[i] & 0xFFu;
      if (sl == 0) {                                   /* input slot 1 = start of each frame */
        int32_t x = src ? dsp_test_word() : in[i];
        bool done;
        g_dsp_y = dsp_ring_frame(&g_ring, dsp_word_to_float(x), &done);
        g_dsp_word = dsp_float_to_word(g_dsp_y * gain_l, &g_ring);
        g_dsp_word2 = split ? dsp_float_to_word((stereo ? g_ring.y2 : g_dsp_y) * gain_r, &g_ring) : g_dsp_word;
        if (g_capstate == 1 && a > 200000u) { g_capstate = 2; g_capn = 0; }
        if (g_capstate == 2) {
          g_cap[g_capn][0] = x; g_cap[g_capn][1] = g_cap_right ? g_dsp_word2 : g_dsp_word;
          if (++g_capn >= CAPN) g_capstate = 3;
        }
        if (done) {
          if (g_dsp_mode == 2) dsp_run_block(g_ring.completed);
          else SCB->ICSR = SCB_ICSR_PENDSVSET_Msk;
        }
      }
      int64_t o = (dac && sl < 4) ? (int64_t)(sl >= 2 ? g_dsp_word2 : g_dsp_word) * opat[pat][sl] : 0;
      if (o > 0x7FFFFF00LL) o = 0x7FFFFF00LL; else if (o < -0x7FFFFF00LL) o = -0x7FFFFF00LL;
      { uint32_t oa = (uint32_t)((o < 0 ? -o : o) >> 8); if (oa > g_opeak[sl]) g_opeak[sl] = oa;
        if (sl == 0 && oa > g_mtr_l) g_mtr_l = oa; else if (sl == 2 && oa > g_mtr_r) g_mtr_r = oa; }
      if (sl == 0 && a > g_mtr_in) g_mtr_in = a;
      S->TDR[0] = (uint32_t)o;
      if (++g_slot >= ns) { g_slot = 0; g_frames++; }
    }
  }
  bool fifo_error = false;
  if (S->RCSR & I2S_RCSR_FEF_MASK) { S->RCSR |= I2S_RCSR_FEF_MASK; g_rxerr++; fifo_error = true; }
  if (S->TCSR & I2S_TCSR_FEF_MASK) { S->TCSR |= I2S_TCSR_FEF_MASK; g_txerr++; fifo_error = true; }
  if (fifo_error) dsp_guard_trip();
  uint32_t used = DWT->CYCCNT - isr_start;
  if (used > g_isr_max) g_isr_max = used;
  if (used > g_isr_win) g_isr_win = used;
  __DSB();
}

static void dsp_stats_reset(void) {
  g_dsp_processed = 0; g_dsp_skipped = 0; g_dsp_unpublished = 0;
  g_proc_last = 0; g_proc_max = 0; g_proc_win = 0; g_isr_max = 0; g_isr_win = 0;
}

/* Thread mode only. Atomic with respect to the SAI interrupt and PendSV. */
static void dsp_set_mode(int mode, int src) {
#ifdef TONEX_DSP_A2
  int model = g_proc_nam;
  if (model == 2 && !dsp_a2_available(g_a2_stereo)) model = 0;
  g_proc_nam = 0;                       /* PendSV runs bypass while the large state is cleared */
  __DSB();
  if (g_a2_ok && model == 2) dsp_a2_restart();   /* zero histories + upstream prewarm */
#endif
  NVIC_DisableIRQ(SAI1_IRQn);
  SCB->ICSR = SCB_ICSR_PENDSVCLR_Msk;
  dsp_ring_reset(&g_ring);
  g_dsp_last_block = DSP_NO_BLOCK; g_test_lcg = 1; g_dsp_y = 0.0f; g_dsp_word = 0; g_dsp_word2 = 0;
#ifdef TONEX_DSP_NAM
  g_nam_valid = nam_lstm_reset(g_nam_model, &g_nam_state); /* no prewarm, like the host reference */
#endif
  dsp_stats_reset();
  g_dsp_mode = mode; g_dsp_src = src;
#ifdef TONEX_DSP_A2
  g_proc_nam = model;
#endif
  __DSB();
  if (SAI1->RCSR & I2S_RCSR_RE_MASK) NVIC_EnableIRQ(SAI1_IRQn);
}

static void dsp_init(void) {
  MSDK_EnableCpuCycleCounter();
  NVIC_SetPriority(PendSV_IRQn, 14);             /* below USB (0), SAI (1); above SysTick (15) */
#ifdef TONEX_DSP_A2
  g_a2_ok = dsp_flexram_ok();
  if (g_a2_ok) dsp_a2_itcm_init();
#ifdef TONEX_A2_RUNTIME
  if (g_a2_ok) {
    a2_upload_init(&g_a2_slots, g_a2_slot_buffers);
    for (unsigned i=0;i<NAM_A2_SLOTS;i++)
      nam_a2_models[i]=(nam_a2_model){g_a2_slots.slots[i].weights,48000u};
  }
#endif
#ifdef TONEX_A2_SYNTH
  if (g_a2_ok) nam_a2_synth(g_a2_weights);
#endif
#endif
#if defined(TONEX_DSP_A2) && defined(NAM_A2_BALANCE_L_DB)
  g_bal_l = NAM_A2_BALANCE_L_DB; g_bal_r = NAM_A2_BALANCE_R_DB;  /* optional pair default */
#endif
  g_dsp_load = 0; g_proc_db = 0; g_proc_nam = 0; g_proc.kind = DSP_PROC_BYPASS; g_proc.gain = 1.0f;
  dsp_set_mode(0, 0);
}

#ifdef TONEX_A2_RUNTIME
#include "a2_runtime.h"
#endif

#ifdef TONEX_DSP_A2
/* !sA2N/L (mono measure/listen), !sA2M/S (stereo measure/listen). */
static bool dsp_a2_select(char k) {
  bool stereo = k == 'M' || k == 'S';
  if (!dsp_a2_available(stereo) || !(k == 'N' || k == 'L' || (NAM_A2_MODELS > 1 && stereo))) return false;
  g_proc_nam = 0; g_a2_listen = 0; __DSB();
  g_a2_stereo = stereo;
#ifdef TONEX_A2_RUNTIME
  dsp_slot_code_default(); dsp_slot_balance();
#endif
  dsp_a2_restart();                   /* zero history + upstream prewarm (host replay does the same) */
  NVIC_DisableIRQ(SAI1_IRQn); g_proc_nam = 2; g_a2_listen = k == 'L' || k == 'S';
  if (SAI1->RCSR & I2S_RCSR_RE_MASK) NVIC_EnableIRQ(SAI1_IRQn);
  return true;
}
#endif

#ifdef TONEX_A2_RUNTIME
/* Capture bank (fw/dsp/a2_bank.h) at flash 0x180000: the pedal's power-up amps.
 *   !sCBL  load the flash bank       !sCBR  load a test bank from RAM 0x20260000 (G4-style test)
 * Validated completely before any slot changes; each entry goes through the same staging and
 * commit as a USB upload. Output level semantics match the app (sample -18/-12 dB + DAC). */
#define DSP_BANK_FLASH ((const uint8_t *)0x60180000u)
#define DSP_BANK_RAM_TEST ((const uint8_t *)0x20260000u)
static int g_bank_result = -1;
static uint32_t g_bank_mode, g_bank_count, g_bank_guard_seen, g_bank_rearms;
static bool g_ctl_bypass;                /* pedal ALT+tap bypass (controls) */
static bool ak_w(uint8_t r, uint8_t v);
static void dsp_output_hd(int32_t hd) {
  int32_t dac_hd = hd <= 0 ? hd : hd - 12;
  int32_t reg = 0x18 - dac_hd;
  if (reg < 0x18 || reg > 0x90) return;
  g_shift = hd <= 0 ? 3 : 2;
  bool ok1 = ak_w(0x0e, (uint8_t)reg), ok2 = ak_w(0x10, (uint8_t)reg);
  if (ok1 && ok2) g_output_volume = (uint8_t)reg;
  else { g_audio_ready = false; g_out = 0; cp_set(AUDIO_OUTPUT_MUTE_CP, 'H'); }
}
static int dsp_bank_load(const uint8_t *addr) {
  a2_bank_info info; a2_bank_entry e[NAM_A2_SLOTS];
  int r = g_a2_ok ? a2_bank_parse(addr, &info, e) : A2_BANK_HEADER;
  if (r != A2_BANK_OK) return g_bank_result = r;
  for (unsigned k = 0; k < info.count; k++) {
    if (!a2_bank_stage(&g_a2_slots, &e[k])) return g_bank_result = A2_BANK_ENTRY_BAD;
    g_slot_quiet = true; dsp_slot_command((char)('0' + e[k].slot), 'A'); g_slot_quiet = false;
    if (!g_a2_slots.slots[e[k].slot].valid) return g_bank_result = A2_BANK_ENTRY_BAD;
    g_slot_in_hd[e[k].slot] = e[k].in_hd; g_slot_out_hd[e[k].slot] = e[k].out_hd;
  }
  g_a2_trim_hd = info.trim_hd;
  dsp_output_hd(info.output_hd);
  g_slot_quiet = true;
  if (info.mode == 1u || info.mode == 2u) { dsp_slot_command(info.mode == 1u ? '0' : '1', 'S'); dsp_a2_select('L'); }
  g_slot_quiet = false;
  if (info.mode == 3u) dsp_a2_select('S');
  if (info.mode) dsp_set_mode(1, 0);
  g_bank_mode = info.mode; g_bank_count = info.count; g_bank_guard_seen = g_dsp_guard;
  return g_bank_result = A2_BANK_OK;
}
/* After the bank started your amps, a guard trip (one late block or SAI FIFO error, e.g. a
 * glitch right after power-up) would leave the pedal on the clean signal for good. Re-arm the
 * bank's mode 0.5 s later. Give up (stay safely clean until the next boot) only after 5 trips
 * within 60 s, i.e. a real overload. Only acts while the bank's amps were what was running. */
static void dsp_bank_tick(uint32_t now) {
  static bool pending, given_up;
  static uint32_t due, window_start, window_trips;
  if (g_bank_result != A2_BANK_OK || !g_bank_mode || given_up || g_ctl_bypass) return;
  if (!pending) {
    if (g_dsp_guard == g_bank_guard_seen) return;
    g_bank_guard_seen = g_dsp_guard;
    if (g_proc_nam) return;
    if (!window_trips || (uint32_t)(now - window_start) > 60000u) { window_start = now; window_trips = 0; }
    if (++window_trips > 5u) { given_up = true; return; }
    pending = true; due = now + 500u;
    return;
  }
  if ((int32_t)(now - due) < 0) return;
  pending = false;
  g_bank_guard_seen = g_dsp_guard;
  if (g_proc_nam) return;
  g_bank_rearms++;
  if (g_bank_mode == 3u) dsp_a2_select('S');
  else { dsp_slot_command(g_bank_mode == 1u ? '0' : '1', 'S'); dsp_a2_select('L'); }
}
/* ADC1 one-shot reads (12-bit, 32-sample average). The knobs are on ch 3, 4, 9, 10; never
 * sample the flash pads AD_B1_08..15. */
#define DSP_ADC1 ((volatile uint32_t *)0x400C4000u)
static bool dsp_adc_ready;
static void dsp_adc_init(void) {
  if (dsp_adc_ready) return;
  CCM->CCGR1 |= (3u << 16);                                       /* adc1 clock */
  DSP_ADC1[0x44 / 4] = (2u << 2) | (3u << 5) | (1u << 4) | (3u << 14);  /* 12-bit, /8, long sample, 32 avg */
  DSP_ADC1[0x48 / 4] = (1u << 5);                                 /* AVGE */
  DSP_ADC1[0x48 / 4] |= (1u << 7);                                /* CAL */
  for (uint32_t n = 0; (DSP_ADC1[0x48 / 4] & (1u << 7)) && n < 10000000u; n++) {}
  dsp_adc_ready = true;
}
static uint32_t dsp_adc_read(unsigned ch) {
  DSP_ADC1[0] = ch & 0x1Fu;
  for (uint32_t n = 0; !(DSP_ADC1[0x20 / 4] & 1u) && n < 1000000u; n++) {}
  return DSP_ADC1[0x24 / 4] & 0xFFFu;
}

/* IK's 12 timer pads (LED lines; also used by the discovery probes) */
static const struct { uint32_t mux, pad; GPIO_Type *g; uint8_t bit; } DSP_RC_PADS[12] = {
  {0x401F80FCu, 0x401F82ECu, GPIO1, 16}, {0x401F8100u, 0x401F82F0u, GPIO1, 17},
  {0x401F8104u, 0x401F82F4u, GPIO1, 18}, {0x401F8108u, 0x401F82F8u, GPIO1, 19},
  {0x401F8148u, 0x401F8338u, GPIO2, 3},  {0x401F814Cu, 0x401F833Cu, GPIO2, 4},
  {0x401F8150u, 0x401F8340u, GPIO2, 5},  {0x401F81A0u, 0x401F8390u, GPIO2, 25},
  {0x401F8160u, 0x401F8350u, GPIO2, 9},  {0x401F8164u, 0x401F8354u, GPIO2, 10},
  {0x401F8168u, 0x401F8358u, GPIO2, 11}, {0x401F81A8u, 0x401F8398u, GPIO2, 27} };

/* ---- pedal controls (pedal mode, or !sCT1 for tests) ---- */
static void dsp_boot_command(char op);
static void dsp_cdc_room(uint32_t need);
static bool g_ctl_on;
static uint32_t g_knob[4];                       /* held raw ADC: big, left, middle, right */
static pc_footswitch g_fs;
static pc_altbtn g_altb;
static pc_pickup g_pick[4];
static unsigned g_layer;                         /* PC_LAYER_NORMAL / _A / _B */
static float g_vol_target_db, g_vol_cur_db;
static int g_bass_hd, g_treble_hd;               /* normal layer: both amps */
static int g_amp_bass_hd[2], g_amp_treble_hd[2]; /* amp layers */
static const uint8_t DSP_KNOB_CH[4] = {4, 10, 9, 3};   /* big, left, middle, right */
static bool dsp_ctl_footswitch(void) { return ((GPIO1->PSR >> 4) & 1u) && !((GPIO2->PSR >> 24) & 1u); }
static bool dsp_ctl_alt(void) { return !((GPIO3->PSR >> 4) & 1u); }
static int dsp_clamp_hd(int v, int lim) { return v > lim ? lim : v < -lim ? -lim : v; }
static void dsp_ctl_eq(void) {
  unsigned left = g_a2_stereo ? 0u : (g_a2_selected & 1u);           /* amp feeding each channel */
  int lb = dsp_clamp_hd(g_bass_hd + g_amp_bass_hd[left], 36), lt = dsp_clamp_hd(g_treble_hd + g_amp_treble_hd[left], 36);
  int rb = dsp_clamp_hd(g_bass_hd + g_amp_bass_hd[1], 36), rt = dsp_clamp_hd(g_treble_hd + g_amp_treble_hd[1], 36);
  bool on = lb || lt || (g_a2_stereo && (rb || rt));
  if (on) {
    unsigned next = (g_eq_cur & 1u) ^ 1u;
    pc_shelf(&g_eq_set[next][0].bass, false, PC_BASS_HZ, 0.5f * (float)lb, (float)g_rate);
    pc_shelf(&g_eq_set[next][0].treble, true, PC_TREBLE_HZ, 0.5f * (float)lt, (float)g_rate);
    pc_shelf(&g_eq_set[next][1].bass, false, PC_BASS_HZ, 0.5f * (float)rb, (float)g_rate);
    pc_shelf(&g_eq_set[next][1].treble, true, PC_TREBLE_HZ, 0.5f * (float)rt, (float)g_rate);
    if (!g_eq_on) memset(g_eq_st, 0, sizeof g_eq_st);       /* PendSV is not using it while off */
    __DSB(); g_eq_cur = next; __DSB();
  }
  g_eq_on = on;
}
/* A knob moved (or a layer was entered: arm_only). Pickup decides whether it takes over. */
static void dsp_ctl_apply(unsigned k, bool arm_only) {
  uint32_t raw = g_knob[k];
  float knob, cur, eps = 0.5f;
  unsigned amp = g_layer == PC_LAYER_B ? 1u : 0u;
  volatile int *target = NULL;
  if (g_layer == PC_LAYER_NORMAL && k == 0) { knob = pc_volume_db(raw); cur = g_vol_target_db; eps = 0.75f; }
  else {
    knob = (float)pc_center_hd(raw, k == 0 ? 24 : (k == 1 ? PC_DRIVE_RANGE_HD : PC_EQ_RANGE_HD));
    if (g_layer == PC_LAYER_NORMAL) target = k == 1 ? &g_a2_trim_hd : k == 2 ? &g_bass_hd : &g_treble_hd;
    else target = k == 2 ? &g_amp_bass_hd[amp] : k == 3 ? &g_amp_treble_hd[amp] : NULL;
    if (g_layer != PC_LAYER_NORMAL && k < 2) cur = (float)(k == 0 ? g_slot_out_hd[amp] : g_slot_in_hd[amp]);
    else cur = (float)*target;
  }
  if (arm_only) { pc_pickup_arm(&g_pick[k]); (void)pc_pickup_step(&g_pick[k], knob, cur, eps); return; }
  if (!pc_pickup_step(&g_pick[k], knob, cur, eps)) return;
  if (g_layer == PC_LAYER_NORMAL && k == 0) { g_vol_target_db = knob; return; }
  int v = (int)knob;
  if (g_layer != PC_LAYER_NORMAL && k < 2) {                       /* per-amp level / drive */
    if (k == 0) g_slot_out_hd[amp] = (int8_t)v; else g_slot_in_hd[amp] = (int8_t)v;
    return;
  }
  if (*target == v) return;
  *target = v;
  if (k >= 2) dsp_ctl_eq();
}
static void dsp_ctl_set_layer(unsigned layer) {
  g_layer = layer;
  for (unsigned k = 0; k < 4; k++) dsp_ctl_apply(k, true);       /* no jumps: pickup per knob */
}
static void dsp_ctl_select(unsigned mode) {      /* 1 A, 2 B, 3 stereo */
  g_slot_quiet = true;
  if (mode == 3u) dsp_a2_select('S');
  else if (mode) { dsp_slot_command(mode == 1u ? '0' : '1', 'S'); dsp_a2_select('L'); }
  g_slot_quiet = false;
  if (mode) dsp_set_mode(1, 0);
  dsp_ctl_eq();                                   /* the amp per channel may have changed */
}
static void dsp_ctl_cycle(void) {
  unsigned next = pc_next_mode(g_bank_mode, g_a2_slots.slots[0].valid, g_a2_slots.slots[1].valid);
  if (!next || (next == g_bank_mode && !g_ctl_bypass)) return;
  g_ctl_bypass = false;
  g_bank_mode = next;
  dsp_ctl_select(next);
  if (g_layer != PC_LAYER_NORMAL) dsp_ctl_set_layer(PC_LAYER_NORMAL);
}
static void dsp_ctl_bypass(void) {
  if (!g_bank_mode) return;
  g_ctl_bypass = !g_ctl_bypass;
  if (g_ctl_bypass) { g_proc_nam = 0; g_a2_listen = 0; __DSB(); }   /* clean signal at the same volume */
  else dsp_ctl_select(g_bank_mode);
}

/* LEDs: 12 timer pads, one colour each (mapped 2026-11-30), high = on; QTIMER PWM for levels. */
static const uint8_t DSP_LED_PAD[4][3] = {   /* [left, middle, right, ALT][r, g, b] -> pad index a..l */
  {0, 11, 7}, {6, 9, 10}, {8, 5, 4}, {1, 2, 3} };
#define DSP_LED_LEVEL 140u                    /* brightness 0..255 */
static uint8_t g_led_now[12] = {0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA,0xAA};
static void dsp_led_out(unsigned k, uint8_t level) {
  if (g_led_now[k] == level) return;
  g_led_now[k] = level;
  uint32_t m = 1u << DSP_RC_PADS[k].bit;
  if (level == 0u || level == 255u) {
    qt_pwm(k, 0, 0);                                                 /* timer off, pad -> GPIO */
    if (level) DSP_RC_PADS[k].g->DR |= m; else DSP_RC_PADS[k].g->DR &= ~m;
    DSP_RC_PADS[k].g->GDIR |= m;
    return;
  }
  uint16_t hi = (uint16_t)(15000u * level / 255u);                   /* 10 kHz PWM */
  qt_pwm(k, hi, (uint16_t)(15000u - hi));
}
static void dsp_led_tick(uint32_t now) {
  pc_rgb f[4];
  uint32_t hold = g_fs.stable && !g_fs.hold_fired ? now - g_fs.press_at : 0u;
  pc_led_frame(f, g_bank_mode, g_ctl_bypass, g_layer, hold, now);
  for (unsigned i = 0; i < 4; i++) {
    const uint8_t c[3] = {f[i].r, f[i].g, f[i].b};
    for (unsigned j = 0; j < 3; j++) dsp_led_out(DSP_LED_PAD[i][j], (uint8_t)(c[j] * DSP_LED_LEVEL / 255u));
  }
}

static void dsp_ctl_start(void) {
  IOMUXC_SetPinMux(IOMUXC_GPIO_AD_B0_05_GPIO1_IO05, 0U);           /* control supply, as IK's bootloader */
  GPIO1->DR |= 1u << 5; GPIO1->GDIR |= 1u << 5;
  IOMUXC_SetPinMux(IOMUXC_GPIO_AD_B0_04_GPIO1_IO04, 0U); IOMUXC_SetPinConfig(IOMUXC_GPIO_AD_B0_04_GPIO1_IO04, 0x20B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_B1_08_GPIO2_IO24, 0U);    IOMUXC_SetPinConfig(IOMUXC_GPIO_B1_08_GPIO2_IO24, 0xD0B0u);
  IOMUXC_SetPinMux(IOMUXC_GPIO_SD_B1_04_GPIO3_IO04, 0U); IOMUXC_SetPinConfig(IOMUXC_GPIO_SD_B1_04_GPIO3_IO04, 0xD0B0u);
  GPIO1->GDIR &= ~(1u << 4); GPIO2->GDIR &= ~(1u << 24); GPIO3->GDIR &= ~(1u << 4);
  for (uint32_t t0 = DWT->CYCCNT; DWT->CYCCNT - t0 < SystemCoreClock / 100u;) {}   /* 10 ms: supply up */
  dsp_adc_init();
  g_layer = PC_LAYER_NORMAL;
  for (unsigned k = 0; k < 4; k++) {               /* power-up: the knobs set the normal layer */
    g_knob[k] = dsp_adc_read(DSP_KNOB_CH[k]);
    g_pick[k].live = true;
    dsp_ctl_apply(k, false);
  }
  g_vol_cur_db = -60.0f;                                           /* soft start: ramp up to the knob */
  g_vol_gain = pc_db_to_gain(g_vol_cur_db);
  uint32_t now = tusb_time_millis_api();
  pc_fs_init(&g_fs, dsp_ctl_footswitch(), now);
  pc_alt_init(&g_altb, dsp_ctl_alt(), now);
  g_ctl_bypass = false;
  g_ctl_on = true;
  dsp_led_tick(now);
}
static void dsp_ctl_stop(void) {
  g_ctl_on = false; g_vol_gain = 1.0f; g_eq_on = false; g_bass_hd = g_treble_hd = 0; g_a2_trim_hd = 0;
  g_amp_bass_hd[0] = g_amp_bass_hd[1] = g_amp_treble_hd[0] = g_amp_treble_hd[1] = 0; g_layer = PC_LAYER_NORMAL;
}
static void dsp_ctl_tick(uint32_t now) {
  static uint32_t last; static unsigned rr;
  if (!g_ctl_on || (uint32_t)(now - last) < 5u) return;
  last = now;
  bool fs = dsp_ctl_footswitch(), alt = dsp_ctl_alt();
  int ev = pc_fs_step(&g_fs, fs, alt, now);
  if (ev == PC_EV_HOLD) dsp_boot_command('T');                    /* ToneX for this session */
  else if (ev == PC_EV_ALT_TAP) dsp_ctl_bypass();
  else if (ev == PC_EV_TAP) dsp_ctl_cycle();
  if (pc_alt_step(&g_altb, alt, fs, now) && !g_ctl_bypass) dsp_ctl_set_layer(pc_next_layer(g_layer, g_bank_mode));
  unsigned k = rr++ & 3u;                                           /* each knob every 20 ms */
  if (pc_knob_accept(&g_knob[k], dsp_adc_read(DSP_KNOB_CH[k]))) dsp_ctl_apply(k, false);
  float t = g_vol_target_db < -60.0f ? -60.0f : g_vol_target_db, c = g_vol_cur_db;
  if (c < t) c = c + 0.5f > t ? t : c + 0.5f;          /* ramp <= 0.5 dB per 5 ms */
  else if (c > t) c = c - 0.5f < t ? t : c - 0.5f;
  g_vol_cur_db = c;
  g_vol_gain = (g_vol_target_db <= PC_MUTE_DB && c <= -60.0f) ? 0.0f : pc_db_to_gain(c);
  dsp_led_tick(now);
}
static void dsp_ctl_command(char op) {
  if (op == '1') dsp_ctl_start();
  else if (op == '0') dsp_ctl_stop();
  else if (op == 'S') {
    char line[320];
    int n = snprintf(line, sizeof line, "CTL on=%d layer=%u knobs=%lu/%lu/%lu/%lu vol=%ddB/10 drive=%d bass=%d treble=%d "
                     "ampA=%d/%d/%d/%d ampB=%d/%d/%d/%d mode=%lu bypass=%d fs=%d alt=%d live=%d%d%d%d\r\n",
                     g_ctl_on, g_layer, (unsigned long)g_knob[0], (unsigned long)g_knob[1], (unsigned long)g_knob[2], (unsigned long)g_knob[3],
                     (int)(g_vol_cur_db * 10.0f), g_a2_trim_hd, g_bass_hd, g_treble_hd,
                     g_slot_out_hd[0], g_slot_in_hd[0], g_amp_bass_hd[0], g_amp_treble_hd[0],
                     g_slot_out_hd[1], g_slot_in_hd[1], g_amp_bass_hd[1], g_amp_treble_hd[1], (unsigned long)g_bank_mode,
                     g_ctl_bypass, dsp_ctl_footswitch(), dsp_ctl_alt(), g_pick[0].live, g_pick[1].live, g_pick[2].live, g_pick[3].live);
    dsp_cdc_room((uint32_t)n); tud_cdc_write(line, (uint32_t)n); tud_cdc_write_flush();
  }
}

static void dsp_bank_command(char src) {
  if (src != 'L' && src != 'R') return;
  int r = dsp_bank_load(src == 'L' ? DSP_BANK_FLASH : DSP_BANK_RAM_TEST);
  static const char *const names[] = {"ok", "empty", "header", "entry", "mode"};
  char line[96];
  int n = snprintf(line, sizeof line, "BANK src=%s result=%s mode=%lu count=%lu\r\n", src == 'L' ? "flash" : "ram",
                   names[r], (unsigned long)g_bank_mode, (unsigned long)g_bank_count);
  eeprom_cdc_send(line, (uint32_t)n);
}
#endif

/* !sROM (G1 used ROM runBootloader directly) now goes through a reset with IK's loader
 * request (same as !sBTI): with the watchdog running, the ROM loader must start from a reset. */

/* Flash boot selector state (fw/boot_selector/sel_logic.h): SNVS LPGPR3 holds
 * [31:16] magic 0x5E1C | [15:8] flags (1 = ToneX next, 2 = NAM next) | [7:4] last selector
 * decision | [3:0] failed-start counter. Cleared by power-off. IK's bootloader uses LPGPR1
 * (0xDEADBEE5 = "reboot into the ROM USB loader"); we only ever write that exact request.
 *   !sBTS  print the state      !sBTT  ToneX on next boot + reset   !sBTN  NAM on next boot + reset
 *   !sBTC  clear the counter    !sBTI  IK's USB-loader request + reset   !sBTH  hang (watchdog test)
 * Without the NAM boot sector in flash a reset simply boots stock ToneX as before. */
static void dsp_cdc_room(uint32_t need);
#define DSP_SNVS_LPGPR1 (*(volatile uint32_t *)0x400D4094u)
#define DSP_SNVS_LPGPR3 (*(volatile uint32_t *)0x400D409Cu)
#define DSP_SEL_MAGIC 0x5E1C0000u
#define DSP_SNVS_LPCR (*(volatile uint32_t *)0x400D4038u)
static void dsp_state_write(uint32_t v) {           /* GPR_Z_DIS first, as IK's bootloader does */
  if (!(DSP_SNVS_LPCR & (1u << 24))) DSP_SNVS_LPCR = DSP_SNVS_LPCR | (1u << 24);
  DSP_SNVS_LPGPR3 = v;
}
static uint32_t dsp_boot_state(void) {
  uint32_t s = DSP_SNVS_LPGPR3;
  return (s & 0xFFFF0000u) == DSP_SEL_MAGIC ? s : DSP_SEL_MAGIC;
}
static void dsp_warm_reset(void) {
  g_out = 0;
  cp_set(AUDIO_OUTPUT_MUTE_CP, 'H');
  tud_disconnect();
  for (uint32_t t0 = DWT->CYCCNT; (uint32_t)(DWT->CYCCNT - t0) < SystemCoreClock / 5u;) {}
  __DSB(); SCB->AIRCR = (0x5FAUL << 16) | (1UL << 2);
  for (;;) {}
}
/* Hardware watchdog (WDOG1, 8 s): a hung NAM image resets the chip, the flash boot selector
 * runs again and, after 2 starts that never reached 3 s uptime, boots ToneX. Once enabled it
 * cannot be stopped; any reset disables it. So nothing here may hand the running chip to the
 * ROM loader directly (it would be reset mid-session): !sROM goes through a reset instead. */
#define DSP_WDOG1_WCR (*(volatile uint16_t *)0x400B8000u)
#define DSP_WDOG1_WSR (*(volatile uint16_t *)0x400B8002u)
static void dsp_wdog_start(void) {
  CCM->CCGR3 |= (3u << 16);                                   /* CG8: wdog1 clock */
  DSP_WDOG1_WSR = 0x5555u; DSP_WDOG1_WSR = 0xAAAAu;
  DSP_WDOG1_WCR = (uint16_t)((15u << 8) | (1u << 5) | (1u << 4) | (1u << 2));  /* WT=8 s, WDA, SRS, WDE */
}
static inline void dsp_wdog_feed(void) { DSP_WDOG1_WSR = 0x5555u; DSP_WDOG1_WSR = 0xAAAAu; }

/* Booted from flash by the selector (state reason 6 = image A, 7 = image B): no PC needed,
 * so set up what the app's "Start NAM" does: 48 kHz, deferred DSP path in bypass, the fixed
 * native -18 dB output gain, output ON, no diagnostic timeout. The reason is consumed so a
 * later RAM-loaded image never mistakes itself for a flash boot. */
static bool g_pedal_mode;
static void dsp_pedal_mode_start(void) {
  uint32_t s = DSP_SNVS_LPGPR3, reason = (s >> 4) & 0xFu;
  if ((s & 0xFFFF0000u) != DSP_SEL_MAGIC || (reason != 6u && reason != 7u)) return;
  dsp_state_write(s & ~0xF0u);
  g_pedal_mode = true;
  g_rate_req = 48000u;
  audio_apply_clean();                         /* codec re-init at 48 kHz, output muted */
  dsp_set_mode(1, 0);                          /* deferred block path, bypass processor */
  g_shift = 3;                                 /* -18 dB: the fixed native capture level */
  g_timeout_ms = 0xFFFFFFFFu;                  /* a pedal never times out */
  g_out = g_audio_ready;                       /* sound only if the codec came up verified */
#ifdef TONEX_A2_RUNTIME
  dsp_bank_load(DSP_BANK_FLASH);               /* your amps; invalid/absent bank = clean signal */
  dsp_ctl_start();                             /* knobs, ALT, footswitch */
#endif
}

/* Once this image has run for 3 s, tell the selector the start succeeded. */
static void dsp_boot_tick(uint32_t now) {
  static bool done;
  if (done || now < 3000u) return;
  done = true;
  uint32_t s = DSP_SNVS_LPGPR3;
  if ((s & 0xFFFF0000u) == DSP_SEL_MAGIC && (s & 0xFu)) dsp_state_write(s & ~0xFu);
}
static void dsp_boot_command(char op) {
  uint32_t s = dsp_boot_state();
  if (op == 'S') {
    char line[64];
    int n = snprintf(line, sizeof line, "SEL st=%08lx ik=%08lx pedal=%d bank=%d rearms=%lu\r\n", (unsigned long)DSP_SNVS_LPGPR3,
                     (unsigned long)DSP_SNVS_LPGPR1, g_pedal_mode ? 1 : 0,
#ifdef TONEX_A2_RUNTIME
                     g_bank_result, (unsigned long)g_bank_rearms
#else
                     -1, 0ul
#endif
                     );
    dsp_cdc_room((uint32_t)n);
    if (n > 0) { tud_cdc_write(line, (uint32_t)n); tud_cdc_write_flush(); }
  } else if (op == 'C') {
    dsp_state_write(s & ~0xFu);
  } else if (op == 'T' || op == 'N') {
    s &= ~0x30Fu;                                   /* drop both one-shots and the counter */
    dsp_state_write(s | (op == 'T' ? 0x100u : 0x200u));
    dsp_warm_reset();
  } else if (op == 'H') {                         /* watchdog test: hang with IRQs off */
    g_out = 0; cp_set(AUDIO_OUTPUT_MUTE_CP, 'H');
    __disable_irq();
    for (;;) {}
  } else if (op == 'I') {
    if ((DSP_SNVS_LPGPR3 & 0xFFFF0000u) == DSP_SEL_MAGIC) dsp_state_write(DSP_SNVS_LPGPR3 & ~0xF0u);
    if (!(DSP_SNVS_LPCR & (1u << 24))) DSP_SNVS_LPCR = DSP_SNVS_LPCR | (1u << 24);
    DSP_SNVS_LPGPR1 = 0xDEADBEE5u;                  /* exactly what IK's app does */
    dsp_warm_reset();
  }
}

#ifdef TONEX_A2_RUNTIME
/* !sRCP: controls discovery. For each of IK's 12 timer pads: GPIO, no keeper, drive high
 * 100 us then release and time the fall to 0; drive low 100 us, release, time the rise to 1
 * (each max 4 ms). Reveals pots read by RC timing (time changes with the knob). Leaves the
 * pads as GPIO inputs. Main-loop only; audio keeps running in its interrupts. */
static uint32_t dsp_rc_time(unsigned k, unsigned level) {
  GPIO_Type *g = DSP_RC_PADS[k].g; uint32_t m = 1u << DSP_RC_PADS[k].bit, us = SystemCoreClock / 1000000u;
  if (level) g->DR |= m; else g->DR &= ~m;
  g->GDIR |= m;
  for (uint32_t t0 = DWT->CYCCNT; DWT->CYCCNT - t0 < 100u * us;) {}
  g->GDIR &= ~m;
  uint32_t t0 = DWT->CYCCNT, lim = 4000u * us;
  while (((g->PSR & m) != 0) == (level != 0) && DWT->CYCCNT - t0 < lim) {}
  return (DWT->CYCCNT - t0) / us;
}
static void dsp_rc_probe(void) {
  CCM->CCGR1 |= (3u << 26); CCM->CCGR0 |= (3u << 30);           /* GPIO1, GPIO2 clocks */
  char line[320]; int n = snprintf(line, sizeof line, "RCP");
  for (unsigned k = 0; k < 12; k++) {
    *(volatile uint32_t *)DSP_RC_PADS[k].mux = 5u;                /* GPIO */
    *(volatile uint32_t *)DSP_RC_PADS[k].pad = 0x100B0u;          /* HYS, no keeper/pull, DSE6 */
    uint32_t fall = dsp_rc_time(k, 1), rise = dsp_rc_time(k, 0);
    n += snprintf(line + n, sizeof line - (size_t)n, " %c=%lu/%lu", 'a' + k, (unsigned long)fall, (unsigned long)rise);
  }
  /* passive: AD_B0_12 (GPIO1.12) / AD_B0_13 (GPIO1.13) as GPIO inputs, count edges for 200 ms */
  *(volatile uint32_t *)0x401F80ECu = 5u; *(volatile uint32_t *)0x401F80F0u = 5u;
  GPIO1->GDIR &= ~((1u << 12) | (1u << 13));
  {
    uint32_t e12 = 0, e13 = 0, prev = GPIO1->PSR, us = SystemCoreClock / 1000000u;
    for (uint32_t t0 = DWT->CYCCNT; DWT->CYCCNT - t0 < 200000u * us;) {
      uint32_t v = GPIO1->PSR, x = v ^ prev; prev = v;
      e12 += (x >> 12) & 1u; e13 += (x >> 13) & 1u;
    }
    n += snprintf(line + n, sizeof line - (size_t)n, " UART12=%lu/%lu UART13=%lu/%lu", (unsigned long)e12,
                  (unsigned long)((prev >> 12) & 1u), (unsigned long)e13, (unsigned long)((prev >> 13) & 1u));
  }
  dsp_adc_init();
  static const uint8_t chans[7] = {3, 4, 9, 10, 11, 12, 25};
  n += snprintf(line + n, sizeof line - (size_t)n, " ADC");
  for (unsigned i = 0; i < 7; i++)
    n += snprintf(line + n, sizeof line - (size_t)n, " %u=%lu", chans[i], (unsigned long)dsp_adc_read(chans[i]));
  n += snprintf(line + n, sizeof line - (size_t)n, " cfg=%lx gc=%lx gs=%lx hs=%lx", (unsigned long)DSP_ADC1[0x44/4], (unsigned long)DSP_ADC1[0x48/4], (unsigned long)DSP_ADC1[0x4C/4], (unsigned long)DSP_ADC1[0x20/4]);
  n += snprintf(line + n, sizeof line - (size_t)n, "\r\n");
  dsp_cdc_room((uint32_t)n);
  tud_cdc_write(line, (uint32_t)n); tud_cdc_write_flush();
}

/* !sLDx: LED mapping. All 12 timer pads as GPIO outputs at their resting level (low, AD_B1_03
 * high); x = 'a'..'l' flips that one pad, 'Z' flips all, 'z' = all resting. Control supply on. */
static void dsp_led_test(char x) {
  CCM->CCGR1 |= (3u << 26); CCM->CCGR0 |= (3u << 30);
  IOMUXC_SetPinMux(IOMUXC_GPIO_AD_B0_05_GPIO1_IO05, 0U);
  GPIO1->DR |= 1u << 5; GPIO1->GDIR |= 1u << 5;
  for (unsigned k = 0; k < 12; k++) {
    uint32_t m = 1u << DSP_RC_PADS[k].bit;
    bool rest_high = false, flip = x == 'Z' || x == (char)('a' + k);
    *(volatile uint32_t *)DSP_RC_PADS[k].mux = 5u; *(volatile uint32_t *)DSP_RC_PADS[k].pad = 0x10B0u;
    if (rest_high != flip) DSP_RC_PADS[k].g->DR |= m; else DSP_RC_PADS[k].g->DR &= ~m;
    DSP_RC_PADS[k].g->GDIR |= m;
  }
}

/* !sRCQ: drive one timer pad high at a time (others low), read the analog pads. Finds
 * multiplexer select lines (an ADC reading that changes with the selected pad). */
static void dsp_rc_select_probe(void) {
  CCM->CCGR1 |= (3u << 26); CCM->CCGR0 |= (3u << 30);
  dsp_adc_init();
  {  /* first: ADC with AD_B0_05 (GPIO1.5) driven high, exactly as IK's bootloader does at reset */
    char l0[160]; int n0 = snprintf(l0, sizeof l0, "RCQ AD_B0_05 before:");
    static const uint8_t ch[6] = {3, 4, 9, 10, 11, 12};
    for (unsigned i = 0; i < 6; i++) n0 += snprintf(l0 + n0, sizeof l0 - (size_t)n0, " %u=%lu", ch[i], (unsigned long)dsp_adc_read(ch[i]));
    *(volatile uint32_t *)0x401F80D0u = 5u;                        /* AD_B0_05 -> GPIO1_IO05 */
    GPIO1->DR |= 1u << 5; GPIO1->GDIR |= 1u << 5;
    for (uint32_t t0 = DWT->CYCCNT; DWT->CYCCNT - t0 < SystemCoreClock / 100u;) {}   /* 10 ms */
    n0 += snprintf(l0 + n0, sizeof l0 - (size_t)n0, " after:");
    for (unsigned i = 0; i < 6; i++) n0 += snprintf(l0 + n0, sizeof l0 - (size_t)n0, " %u=%lu", ch[i], (unsigned long)dsp_adc_read(ch[i]));
    n0 += snprintf(l0 + n0, sizeof l0 - (size_t)n0, "\r\n");
    dsp_cdc_room((uint32_t)n0); tud_cdc_write(l0, (uint32_t)n0); tud_cdc_write_flush();
  }
  uint32_t us = SystemCoreClock / 1000000u;
  for (unsigned k = 0; k < 12; k++) {
    *(volatile uint32_t *)DSP_RC_PADS[k].mux = 5u; *(volatile uint32_t *)DSP_RC_PADS[k].pad = 0x100B0u;
    DSP_RC_PADS[k].g->DR &= ~(1u << DSP_RC_PADS[k].bit); DSP_RC_PADS[k].g->GDIR |= 1u << DSP_RC_PADS[k].bit;
  }
  static const uint8_t chans[6] = {3, 4, 9, 10, 11, 12};
  for (int k = -1; k < 12; k++) {
    if (k >= 0) DSP_RC_PADS[k].g->DR |= 1u << DSP_RC_PADS[k].bit;
    for (uint32_t t0 = DWT->CYCCNT; DWT->CYCCNT - t0 < 2000u * us;) {}
    char line[120]; int n = snprintf(line, sizeof line, "RCQ %c", k < 0 ? '-' : 'a' + k);
    for (unsigned i = 0; i < 6; i++) n += snprintf(line + n, sizeof line - (size_t)n, " %u=%lu", chans[i], (unsigned long)dsp_adc_read(chans[i]));
    n += snprintf(line + n, sizeof line - (size_t)n, "\r\n");
    dsp_cdc_room((uint32_t)n); tud_cdc_write(line, (uint32_t)n); tud_cdc_write_flush();
    if (k >= 0) DSP_RC_PADS[k].g->DR &= ~(1u << DSP_RC_PADS[k].bit);
  }
  for (unsigned k = 0; k < 12; k++) DSP_RC_PADS[k].g->GDIR &= ~(1u << DSP_RC_PADS[k].bit);   /* release */
}
#endif

/* Returns true if the character belonged to a DSP command. */
static bool dsp_console(char c, char *pend, int *armed, char *wbuf, int *wn) {
  if (!*pend) {
#ifdef TONEX_DSP_A2
    if ((c == 'C' || c == 'D') && !g_a2_ok) return true;   /* g_cap lives in upper DTCM in A2 builds */
#endif
    if (c == 'm' || c == 's' || c == 'i' || c == 'r' || c == '~') { *pend = c; *wn = 0; return true; }
    if (c == 'A' || c == 'R') {                    /* safe profile: 44.1 kHz, no model on the DAC */
      g_rate_req = 44100; g_bal_l = 0; g_bal_r = 0;
#ifdef TONEX_DSP_A2
      g_slot_in_hd[0] = g_slot_in_hd[1] = g_slot_out_hd[0] = g_slot_out_hd[1] = 0; g_a2_trim_hd = 0;
#endif
#ifdef TONEX_DSP_A2
      g_a2_listen = 0;
#endif
    }
    return false;
  }
  if (*pend != 'm' && *pend != 's' && *pend != 'i' && *pend != 'r' && *pend != '~') return false;
  wbuf[(*wn)++] = c;
  int need = (*pend == 'm' || *pend == 'r') ? 1 : *pend == '~' ? 2 : 3;
  if (*wn < need) return true;
  if (*pend == '~' && wbuf[0] == '4' && (wbuf[1] == '4' || wbuf[1] == '8')) {
    *pend = 0; *armed = 0; *wn = 0;
    g_rate_req = wbuf[1] == '8' ? 48000u : 44100u;
    audio_apply_clean();                        /* muted; !O1 needed afterwards */
    return true;
  }
  if (*pend == 'm' && c >= '0' && c <= '2') dsp_set_mode(c - '0', g_dsp_src);
  if (*pend == 'r' && (c == '0' || c == '1')) dsp_set_mode(g_dsp_mode, c - '0');
#ifdef TONEX_DSP_NAM
  if (*pend == 's' && wbuf[0] == 'N' && wbuf[1] == 'A' && wbuf[2] == 'M') {
    NVIC_DisableIRQ(SAI1_IRQn); g_proc_nam = 1; g_nam_model = &nam_fixture_model;
    g_nam_valid = nam_lstm_reset(g_nam_model, &g_nam_state);
    if (SAI1->RCSR & I2S_RCSR_RE_MASK) NVIC_EnableIRQ(SAI1_IRQn);
  }
  if (*pend == 's' && wbuf[0] == 'L' && wbuf[1] >= '0' && wbuf[1] <= '3' && wbuf[2] >= '0' && wbuf[2] <= '9') {
    unsigned hidden = (unsigned)(wbuf[1] - '0') * 10u + (unsigned)(wbuf[2] - '0');
    if (hidden >= 1u && hidden <= DSP_SYNTH_MAX_HIDDEN) {
      g_proc_nam = 0;             /* PendSV cannot be active here; stop it using the weights first */
      __DSB();
      nam_synth_make(&g_synth_model, g_synth_weights, hidden, g_rate);   /* IRQs stay on */
      NVIC_DisableIRQ(SAI1_IRQn);
      g_nam_model = &g_synth_model;
      g_nam_valid = nam_lstm_reset(g_nam_model, &g_nam_state);
      g_proc_nam = 1;
      if (SAI1->RCSR & I2S_RCSR_RE_MASK) NVIC_EnableIRQ(SAI1_IRQn);
    }
  }
#endif
#ifdef TONEX_DSP_A2
  if (*pend == 's' && wbuf[0] == 'A' && wbuf[1] == '2') dsp_a2_select(wbuf[2]);
#ifdef TONEX_A2_RUNTIME
  if (*pend == 's' && wbuf[0] == 'U') dsp_slot_command(wbuf[1], wbuf[2]);
#endif
  if (*pend == 's' && wbuf[0] == 'B' && (wbuf[1] == 'L' || wbuf[1] == 'R')) {
    char h = wbuf[2];
    int db = h >= '0' && h <= '9' ? h - '0' : h >= 'A' && h <= 'F' ? h - 'A' + 10 : h >= 'a' && h <= 'f' ? h - 'a' + 10 : -1;
    if (db >= 0) { if (wbuf[1] == 'L') g_bal_l = (uint8_t)db; else g_bal_r = (uint8_t)db; }
  }
  if (*pend == 's' && wbuf[0] == 'M' && wbuf[1] == 'T' && (wbuf[2] == '0' || wbuf[2] == '1'))
    g_mtr_on = wbuf[2] == '1';
  if (*pend == 's' && wbuf[0] == 'K' && (wbuf[1] == 'L' || wbuf[1] == 'R') && wbuf[2] == 'C')
    g_cap_right = wbuf[1] == 'R';       /* which output channel !C records */
  if (*pend == 's' && wbuf[0] == 'X' && (wbuf[1] == 'I' || wbuf[1] == 'D') && wbuf[2] == 'T')
    g_a2_code_itcm = wbuf[1] == 'I' && g_a2_itcm_fn;   /* next block onwards; same code either way */
  if (*pend == 's' && wbuf[0] == 'T' && (wbuf[1] == '+' || wbuf[1] == '-') && wbuf[2] >= '0' && wbuf[2] <= '3') {
    int steps = wbuf[2] - '0';
    if (wbuf[1] == '-') steps = -steps;
    if (steps >= -2) g_a2_trim_hd = 12 * steps;
  }
  if (*pend == 's' && (wbuf[0] == 'D' || (wbuf[0] >= 'E' && wbuf[0] <= 'H'))) {
    int v = dsp_hex2(wbuf + 1);
    if (v >= 0 && v <= 96) {
      if (wbuf[0] == 'D') g_a2_trim_hd = v - 48;
      else if (wbuf[0] <= 'F') g_slot_in_hd[wbuf[0] - 'E'] = (int8_t)(v - 48);
      else g_slot_out_hd[wbuf[0] - 'G'] = (int8_t)(v - 48);
    }
  }
#endif
  if (*pend == 's' && wbuf[0] == 'R' && wbuf[1] == 'O' && wbuf[2] == 'M') dsp_boot_command('I'); /* via reset: watchdog-safe */
  if (*pend == 's' && wbuf[0] == 'B' && wbuf[1] == 'T') dsp_boot_command(wbuf[2]);
#ifdef TONEX_A2_RUNTIME
  if (*pend == 's' && wbuf[0] == 'L' && wbuf[1] == 'D') dsp_led_test(wbuf[2]);
  if (*pend == 's' && wbuf[0] == 'R' && wbuf[1] == 'C' && wbuf[2] == 'P') dsp_rc_probe();
  if (*pend == 's' && wbuf[0] == 'R' && wbuf[1] == 'C' && wbuf[2] == 'Q') dsp_rc_select_probe();
#endif
#ifdef TONEX_A2_RUNTIME
  if (*pend == 's' && wbuf[0] == 'C' && wbuf[1] == 'B') dsp_bank_command(wbuf[2]);
  if (*pend == 's' && wbuf[0] == 'C' && wbuf[1] == 'T') dsp_ctl_command(wbuf[2]);
#endif         /* all DSP builds */
  if (*pend == 's' && (wbuf[0] == '+' || wbuf[0] == '-') && wbuf[1] >= '0' && wbuf[1] <= '9' && wbuf[2] >= '0' && wbuf[2] <= '9') {
    int db = (wbuf[1] - '0') * 10 + wbuf[2] - '0';
    if (wbuf[0] == '-') db = -db;
    if (db >= -48 && db <= 12 && db % 6 == 0) {
      dsp_processor p = {db ? DSP_PROC_GAIN : DSP_PROC_BYPASS, dsp_shift_gain(-db / 6)};
      NVIC_DisableIRQ(SAI1_IRQn); g_proc = p; g_proc_db = db; g_proc_nam = 0;
#ifdef TONEX_DSP_A2
      g_a2_listen = 0;
#endif
      if (SAI1->RCSR & I2S_RCSR_RE_MASK) NVIC_EnableIRQ(SAI1_IRQn);
    }
  }
  if (*pend == 'i') {
    unsigned k = 0; bool valid = true;
    for (int q = 0; q < 3; q++) { if (wbuf[q] < '0' || wbuf[q] > '9') valid = false; else k = k * 10 + (unsigned)(wbuf[q] - '0'); }
    if (valid && k <= DSP_LOAD_MAX_KCYCLES) { g_dsp_load = k * 1000u; dsp_stats_reset(); }
  }
  *pend = 0; *armed = 0; *wn = 0;
  return true;
}

/* TinyUSB's CDC TX FIFO is 512 B and tud_cdc_write() silently drops what does not fit.
 * Before each status line wait (bounded, still servicing USB) until the whole line fits. */
static void dsp_cdc_room(uint32_t need) {
  for (uint32_t t0 = tusb_time_millis_api(); tud_cdc_connected() && tud_cdc_write_available() < need
       && (uint32_t)(tusb_time_millis_api() - t0) < 25u;) tud_task();
}

static void dsp_meter_tick(uint32_t now) {   /* main loop, thread mode */
  static uint32_t last;
  if (!g_mtr_on || (uint32_t)(now - last) < 50u || !tud_cdc_connected()) return;
  last = now;
  uint32_t in = g_mtr_in, l = g_mtr_l, r = g_mtr_r;   /* a peak landing between read and clear is lost: fine for meters */
  g_mtr_in = 0; g_mtr_l = 0; g_mtr_r = 0;
  char line[64];
  int n = snprintf(line, sizeof line, "MTR in=%06lx l=%06lx r=%06lx clips=%lu\r\n",
                   (unsigned long)in, (unsigned long)l, (unsigned long)r, (unsigned long)g_ring.clips);
  /* leave room for a status line: drop this reading rather than crowd the FIFO */
  if (n > 0 && tud_cdc_write_available() >= (uint32_t)n + 384u) { tud_cdc_write(line, (uint32_t)n); tud_cdc_write_flush(); }
}

/* Status: writes the DSP line itself (each CDC write must stay < 512 B, the TinyUSB
 * TX FIFO), then formats the model line into `line` for main.c to send. */
static int dsp_status(char *line, int size) {
  static const char *const names[] = {"dry", "deferred", "inline"};
  uint32_t deadline = (uint32_t)((uint64_t)SystemCoreClock * DSP_BLOCK_FRAMES / g_rate);
#if defined(TONEX_DSP_A2)
  const char *model = g_proc_nam != 2 ? (g_a2_ok ? "a2ready" : "a2unavailable")
                    : g_a2_stereo ? (g_a2_listen ? "a2duallisten" : "a2dual") : (g_a2_listen ? "a2listen" : DSP_A2_NAME);
  unsigned hidden = NAM_A2_C;
  int dac = g_out && !g_dsp_src && (!g_proc_nam || (g_proc_nam == 2 && g_a2_listen && g_rate == g_a2_model.sample_rate));
#elif defined(TONEX_DSP_NAM)
  const char *model = g_nam_model == &nam_fixture_model ? "fixture" : "synth";
  unsigned hidden = g_nam_model->hidden;
  int dac = g_out && !g_dsp_src && !g_proc_nam;
#else
  const char *model = "none"; unsigned hidden = 0; int dac = g_out && !g_dsp_src && !g_proc_nam;
#endif
  int n = snprintf(line, (size_t)size,
    "DSP rate=%lu mode=%s src=%s proc=%s%+ddB block=%u latency_frames=%u blocks=%lu processed=%lu skipped=%lu late=%lu unpublished=%lu "
    "proc_last=%lu proc_win=%lu proc_max=%lu isr_win=%lu isr_max=%lu deadline_cycles=%lu load=%lu guard=%lu clips=%lu nonfinite=%lu stack_used=%lu nam_model=%s nam_hidden=%u dac=%d\r\n",
    (unsigned long)g_rate, names[g_dsp_mode], g_dsp_src ? "test" : "adc", g_proc_nam ? "nam" : g_proc.kind == DSP_PROC_GAIN ? "gain" : "bypass", g_proc_nam ? 0 : g_proc_db,
    DSP_BLOCK_FRAMES, DSP_LATENCY_FRAMES, (unsigned long)g_ring.block, (unsigned long)g_dsp_processed,
    (unsigned long)g_dsp_skipped, (unsigned long)g_ring.late, (unsigned long)g_dsp_unpublished,
    (unsigned long)g_proc_last, (unsigned long)g_proc_win, (unsigned long)g_proc_max,
    (unsigned long)g_isr_win, (unsigned long)g_isr_max, (unsigned long)deadline,
    (unsigned long)g_dsp_load, (unsigned long)g_dsp_guard, (unsigned long)g_ring.clips, (unsigned long)g_ring.nonfinite, (unsigned long)dsp_stack_used(),
    model, hidden, dac);
  g_proc_win = 0; g_isr_win = 0;
#if defined(TONEX_DSP_A2)
  if (n > 0) { dsp_cdc_room((uint32_t)n); tud_cdc_write(line, (uint32_t)(n < size ? n : size - 1)); tud_cdc_write_flush(); }
  n = snprintf(line, (size_t)size, "A2 a2_models=%d a2_stereo=%d cap=%c bal=L-%u/R-%udB a2_trim=%c%d.%ddB amp_in=%d/%d amp_out=%d/%d a2_prewarm_cycles=%lu a2_code=%s a2_prof=%lu/%lu/%lu/%lu\r\n",
    NAM_A2_MODELS, g_a2_stereo, g_cap_right ? 'R' : 'L', (unsigned)g_bal_l, (unsigned)g_bal_r,
    g_a2_trim_hd < 0 ? '-' : '+', (g_a2_trim_hd < 0 ? -g_a2_trim_hd : g_a2_trim_hd) / 2,
    (g_a2_trim_hd & 1) ? 5 : 0,
    (int)g_slot_in_hd[0], (int)g_slot_in_hd[1], (int)g_slot_out_hd[0], (int)g_slot_out_hd[1],  /* half-dB */
    (unsigned long)g_a2_prewarm_cycles,
    g_a2_code_itcm ? "itcm" : g_a2_itcm_fn ? "dtcm(itcm_ready)" : "dtcm",
    (unsigned long)g_a2_state.prof[0], (unsigned long)g_a2_state.prof[1],
    (unsigned long)g_a2_state.prof[2], (unsigned long)g_a2_state.prof[3]);
  /* main.c writes this line next: give the DSP line time to leave the 512 B FIFO */
  for (uint32_t t0 = tusb_time_millis_api(); n > 0 && tud_cdc_write_available() < (uint32_t)n
       && (uint32_t)(tusb_time_millis_api() - t0) < 20u;) tud_task();
#endif
  return n;
}
#endif
