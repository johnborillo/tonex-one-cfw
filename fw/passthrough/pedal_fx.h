/* Pedal effects in the audio path (2026-12-01): noise gate + compressor on the guitar input
 * (before the amp), stereo reverb after the amp(s) and EQ. EQ module (2026-12-02, fw/dsp/geq.h):
 * pre = on the guitar input after gate/compressor (mono, feeds both amps), post = on each output
 * channel after the amp(s) and their bass/treble, before the reverb. Algorithms: fw/dsp/dynamics.h,
 * fw/dsp/reverb.h (host-verified, bit-identical on the Cortex-M7, docs/EFFECTS.md).
 * Part of dsp_transport.h (TONEX_A2_RUNTIME); included before dsp_post_amp().
 *
 * Every effect is OFF by default and then runs no code at all: the audio path is the same as
 * before. Settings come from the parameter registry (ids 0x20-0x51, pedal_settings_fw.h).
 * Threading: parameters are set in thread mode into the inactive half of a double buffer and
 * published with one index flip (as the EQ); thread code never runs while PendSV processes a block.
 * Mono amp + reverb: the block processor writes the second output channel; the SAI interrupt
 * switches to it (g_fx_wide) only after 3 consecutive blocks have it (the ring holds 3), and
 * back the same way, so it never plays a stale block. */
#include "dynamics.h"
#include "geq.h"
#include "reverb.h"

static volatile bool g_gate_on, g_comp_on, g_rev_on;
static dyn_gate_params g_gate_p[2]; static dyn_comp_params g_comp_p[2]; static rv_params g_rev_p[2];
static volatile unsigned g_gate_cur, g_comp_cur, g_rev_cur;
static dyn_gate_state g_gate_s; static dyn_comp_state g_comp_s;
__attribute__((section(".itcm_bss"), aligned(8))) static rv_state g_rev_s;   /* 74 KB, FlexRAM-checked use */
static int8_t g_gate_thr = -60, g_gate_range = -40, g_comp_thr = -24, g_comp_ratio = 4, g_comp_makeup = 0;
static int8_t g_rev_mix = -12, g_rev_decay = 18, g_rev_tone = 6, g_rev_pre = 10;
static int8_t g_rev_mod = 30, g_rev_mod_rate = 10, g_rev_low = 10;
/* EQ: one parameter set, a state per place it can run (pre: input; post: out, out2) */
static volatile bool g_geq_on; static volatile unsigned g_geq_pos = 1u;   /* 0 pre, 1 post */
static geq_params g_geq_p[2]; static volatile unsigned g_geq_cur;
static geq_state g_geq_s[3];             /* 0 pre, 1 post left / mono, 2 post right */
static int16_t g_geq_gain[GEQ_BANDS];    /* 0.1 dB */
static bool g_geq_lc_on, g_geq_hc_on; static int16_t g_geq_lc_hz = 80, g_geq_hc = 80;   /* Hz, x100 Hz */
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
  n = g_geq_cur ^ 1u;
  geq_set(&g_geq_p[n], g_geq_gain, g_geq_lc_on, (float)g_geq_lc_hz, g_geq_hc_on, 100.0f * (float)g_geq_hc, fs);
  __DSB(); g_geq_cur = n;
}
/* thread mode: EQ on/off and position; the states start clean whenever it is switched on or moved */
static void dsp_geq_switch(bool on, unsigned pos) {
  dsp_fx_update();
  if (on == g_geq_on && pos == g_geq_pos) return;
  g_geq_on = false; __DSB();                            /* PendSV stops using the states */
  memset(g_geq_s, 0, sizeof g_geq_s);
  g_geq_pos = pos; __DSB();
  g_geq_on = on;
}
/* thread mode: switch an effect on/off; its state starts clean when switched on */
static void dsp_fx_enable(unsigned which, bool on) {
  dsp_fx_update();
  if (which == 0u) { if (on && !g_gate_on) dyn_gate_reset(&g_gate_s); g_gate_on = on; }
  else if (which == 1u) { if (on && !g_comp_on) dyn_comp_reset(&g_comp_s); g_comp_on = on; }
  else if (on && !g_rev_on) {
    if (!g_a2_ok) return;                                   /* reverb state lives in ITCM (FlexRAM-checked) */
    rv_reset(&g_rev_s); __DSB(); g_rev_on = true;
  } else if (!on) g_rev_on = false;
}

/* PendSV: the model's input block, or the original pointer when gate, compressor and pre EQ are off */
static const float *dsp_fx_input(const float *raw) {
  const bool eq = g_geq_on && g_geq_pos == 0u;
  if (!g_gate_on && !g_comp_on && !eq) return raw;
  memcpy(g_fx_in, raw, sizeof g_fx_in);
  if (g_gate_on) dyn_gate_process(&g_gate_p[g_gate_cur & 1u], &g_gate_s, g_fx_in, g_fx_in, DSP_BLOCK_FRAMES);
  if (g_comp_on) dyn_comp_process(&g_comp_p[g_comp_cur & 1u], &g_comp_s, g_fx_in, DSP_BLOCK_FRAMES);
  if (eq) geq_process(&g_geq_p[g_geq_cur & 1u], &g_geq_s[0], g_fx_in, DSP_BLOCK_FRAMES);
  return g_fx_in;
}
/* PendSV, after DC blocker + bass/treble: post EQ, then reverb on out (and out2) */
static void dsp_fx_output(unsigned idx) {
  const bool two_amps = g_a2_stereo;
  if (g_geq_on && g_geq_pos == 1u) {                    /* one amp: out only (out2 is copied from it below) */
    const geq_params *q = &g_geq_p[g_geq_cur & 1u];
    geq_process(q, &g_geq_s[1], g_ring.out[idx], DSP_BLOCK_FRAMES);
    if (two_amps) geq_process(q, &g_geq_s[2], g_ring.out2[idx], DSP_BLOCK_FRAMES);
  }
  if (g_rev_on || (!two_amps && g_fx_wide_count)) {
    if (!two_amps) memcpy(g_ring.out2[idx], g_ring.out[idx], sizeof g_ring.out2[idx]);   /* mono amp -> both sides */
    if (g_rev_on) rv_process(&g_rev_p[g_rev_cur & 1u], &g_rev_s, g_ring.out[idx], g_ring.out2[idx], DSP_BLOCK_FRAMES);
  }
  if (two_amps) { g_fx_wide_count = 0; g_fx_wide = 0; return; }   /* stereo amps: always two channels already */
  if (g_rev_on) { if (g_fx_wide_count < 3u) g_fx_wide_count++; }
  else if (g_fx_wide_count) g_fx_wide_count--;
  g_fx_wide = g_rev_on ? g_fx_wide_count >= 3u : g_fx_wide_count > 0u;
}
