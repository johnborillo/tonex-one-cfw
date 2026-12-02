/* Pedal effects in the audio path (2026-12-01): noise gate + compressor on the guitar input
 * (before the amp), stereo reverb after the amp(s) and EQ. Algorithms: fw/dsp/dynamics.h,
 * fw/dsp/reverb.h (host-verified, bit-identical on the Cortex-M7, docs/EFFECTS.md).
 * Part of dsp_transport.h (TONEX_A2_RUNTIME); included before dsp_post_amp().
 *
 * Every effect is OFF by default and then runs no code at all: the audio path is the same as
 * before. Settings come from the parameter registry (ids 0x20-0x34, pedal_settings_fw.h).
 * Threading: parameters are set in thread mode into the inactive half of a double buffer and
 * published with one index flip (as the EQ); thread code never runs while PendSV processes a block.
 * Mono amp + reverb: the block processor writes the second output channel; the SAI interrupt
 * switches to it (g_fx_wide) only after 3 consecutive blocks have it (the ring holds 3), and
 * back the same way, so it never plays a stale block. */
#include "dynamics.h"
#include "reverb.h"
#include "spring.h"

static volatile bool g_gate_on, g_comp_on, g_rev_on;
static dyn_gate_params g_gate_p[2]; static dyn_comp_params g_comp_p[2]; static rv_params g_rev_p[2];
static volatile unsigned g_gate_cur, g_comp_cur, g_rev_cur;
static dyn_gate_state g_gate_s; static dyn_comp_state g_comp_s;
__attribute__((section(".itcm_bss"), aligned(8))) static rv_state g_rev_s;   /* 74 KB, FlexRAM-checked use */
static sp_params g_spr_p[2]; static volatile unsigned g_spr_cur;
__attribute__((section(".itcm_bss"), aligned(8))) static sp_state g_spr_s;   /* ~16 KB: spring reverb */
static volatile unsigned g_rev_type;     /* 0 hall (reverb.h), 1 spring (spring.h) */
static int8_t g_gate_thr = -60, g_gate_range = -40, g_comp_thr = -24, g_comp_ratio = 4, g_comp_makeup = 0;
static int8_t g_rev_mix = -12, g_rev_decay = 18, g_rev_tone = 6, g_rev_pre = 10;
static int8_t g_rev_mod = 30, g_rev_mod_rate = 10, g_rev_low = 10;
static float g_fx_in[DSP_BLOCK_FRAMES];
static volatile int g_fx_wide;           /* SAI: right word from the second output channel */
static unsigned g_fx_wide_count;         /* PendSV: consecutive blocks with the second channel written */

/* thread mode: recompute the inactive buffer, then flip */
static void dsp_fx_update(void) {
  const float fs = 48000.0f;
  unsigned n = g_gate_cur ^ 1u;
  dyn_gate_set(&g_gate_p[n], (float)g_gate_thr, 6.0f, 50.0f, 80.0f, (float)g_gate_range, fs);
  __DSB(); g_gate_cur = n;
  n = g_comp_cur ^ 1u;
  dyn_comp_set(&g_comp_p[n], (float)g_comp_thr, (float)g_comp_ratio, 6.0f, 5.0f, 120.0f, (float)g_comp_makeup, fs);
  __DSB(); g_comp_cur = n;
  n = g_rev_cur ^ 1u;
  rv_set_hall(&g_rev_p[n], 0.1f * (float)g_rev_decay, 1000.0f * (float)g_rev_tone, (float)g_rev_mix, (float)g_rev_pre, fs, (float)g_rev_mod, 0.1f * (float)g_rev_mod_rate, 0.1f * (float)g_rev_low);
  __DSB(); g_rev_cur = n;
  n = g_spr_cur ^ 1u;
  sp_set(&g_spr_p[n], 0.1f * (float)g_rev_decay, 1000.0f * (float)g_rev_tone, (float)g_rev_mix, fs);
  __DSB(); g_spr_cur = n;
}
/* thread mode: switch an effect on/off; its state starts clean when switched on */
static void dsp_fx_enable(unsigned which, bool on) {
  dsp_fx_update();
  if (which == 0u) { if (on && !g_gate_on) dyn_gate_reset(&g_gate_s); g_gate_on = on; }
  else if (which == 1u) { if (on && !g_comp_on) dyn_comp_reset(&g_comp_s); g_comp_on = on; }
  else if (on && !g_rev_on) {
    if (!g_a2_ok) return;                                   /* reverb state lives in ITCM (FlexRAM-checked) */
    rv_reset(&g_rev_s); sp_reset(&g_spr_s); __DSB(); g_rev_on = true;
  } else if (!on) g_rev_on = false;
}

/* thread mode: hall (0) or spring (1); the newly chosen one starts with a clean tail */
static void dsp_fx_set_type(unsigned type) {
  if (type > 1u || type == g_rev_type) return;
  if (g_a2_ok) { if (type) sp_reset(&g_spr_s); else rv_reset(&g_rev_s); }
  __DSB(); g_rev_type = type;
}

/* PendSV: the model's input block, or the original pointer when gate and compressor are off */
static const float *dsp_fx_input(const float *raw) {
  if (!g_gate_on && !g_comp_on) return raw;
  memcpy(g_fx_in, raw, sizeof g_fx_in);
  if (g_gate_on) dyn_gate_process(&g_gate_p[g_gate_cur & 1u], &g_gate_s, g_fx_in, g_fx_in, DSP_BLOCK_FRAMES);
  if (g_comp_on) dyn_comp_process(&g_comp_p[g_comp_cur & 1u], &g_comp_s, g_fx_in, DSP_BLOCK_FRAMES);
  return g_fx_in;
}
/* PendSV, after DC blocker + EQ: reverb on out (and out2) */
static void dsp_fx_output(unsigned idx) {
  const bool two_amps = g_a2_stereo;
  if (g_rev_on || (!two_amps && g_fx_wide_count)) {
    if (!two_amps) memcpy(g_ring.out2[idx], g_ring.out[idx], sizeof g_ring.out2[idx]);   /* mono amp -> both sides */
    if (g_rev_on) {
      if (g_rev_type) sp_process(&g_spr_p[g_spr_cur & 1u], &g_spr_s, g_ring.out[idx], g_ring.out2[idx], DSP_BLOCK_FRAMES);
      else rv_process(&g_rev_p[g_rev_cur & 1u], &g_rev_s, g_ring.out[idx], g_ring.out2[idx], DSP_BLOCK_FRAMES);
    }
  }
  if (two_amps) { g_fx_wide_count = 0; g_fx_wide = 0; return; }   /* stereo amps: always two channels already */
  if (g_rev_on) { if (g_fx_wide_count < 3u) g_fx_wide_count++; }
  else if (g_fx_wide_count) g_fx_wide_count--;
  g_fx_wide = g_rev_on ? g_fx_wide_count >= 3u : g_fx_wide_count > 0u;
}
