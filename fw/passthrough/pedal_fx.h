/* Pedal effects in the audio path (2026-12-01): noise gate + compressor on the guitar input
 * (before the amp), stereo reverb after the amp(s) and EQ. EQ module (2026-12-02, fw/dsp/geq.h):
 * pre = on the guitar input after gate/compressor (mono, feeds both amps), post = on each output
 * channel after the amp(s) and their bass/treble, before the reverb. Cab IRs (2026-12-02,
 * fw/dsp/ir_conv.h, ir_store.h): after the amp(s) and their bass/treble, before the post EQ.
 *   two amps: IR A on the left (amp A), IR B on the right (amp B, its right channel if stereo);
 *   one amp:  that amp's IR; a stereo IR makes the output stereo (the g_fx_wide switch-over).
 *   An amp without an IR passes through. The IR spectra (ITCM, FlexRAM-checked) are rebuilt in
 *   thread mode (dsp_ir_tick) whenever the routing or an IR changes; meanwhile the IR stage
 *   outputs only its dry share (silence at 100% wet) for those few blocks. Algorithms: fw/dsp/dynamics.h,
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
#include "ir_store.h"
#include "reverb.h"
#include "spectrum.h"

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
/* Cab IRs */
__attribute__((section("NonCacheable"))) static ir_store g_ir_store;      /* OCRAM: uploads + time-domain IRs, thread mode only */
__attribute__((section(".itcm_bss"), aligned(8))) static irc_filter g_ir_f[2];   /* 0 left / mono, 1 right */
__attribute__((section(".itcm_bss"), aligned(8))) static irc_state g_ir_s[2];
static volatile bool g_ir_on, g_ir_ready;   /* ready = spectra match the routing (false while rebuilding) */
static volatile unsigned g_ir_route;     /* bit 0: left has an IR, bit 1: right has one, bit 2: one amp, stereo IR */
static float g_ir_g[2][4]; static volatile unsigned g_ir_gcur;   /* wet L, dry L, wet R, dry R */
static int8_t g_ir_mix = 100; static int16_t g_ir_level[2];      /* %, 0.1 dB per amp */
static uint32_t g_ir_key = 0xFFFFFFFFu;  /* routing the spectra were built for */
static unsigned g_ir_amp[2];             /* which amp's level each channel uses */
static unsigned g_ir_playing;            /* IR slots in use (bit 0 A, bit 1 B), for !sULS */
static float g_fx_in[DSP_BLOCK_FRAMES];
/* Spectrum for the editor's EQ view (fw/dsp/spectrum.h, 2026-12-03): tap 0 before the EQ, tap 1
 * after it, wherever the EQ sits (pre: the guitar input after gate/compressor; post: the left or
 * mono output after the amp and cab IR). Fed only while the editor asks (g_spx_on); copies only. */
__attribute__((section("NonCacheable"))) static float g_spx_ring[2][SPX_RING];
static volatile bool g_spx_on;
static volatile uint32_t g_spx_w;        /* samples written per tap (PendSV only) */
static inline void dsp_spx_put(unsigned tap, const float *x) {
  memcpy(&g_spx_ring[tap][g_spx_w & (SPX_RING - 1u)], x, DSP_BLOCK_FRAMES * sizeof(float));   /* never wraps: 32 | SPX_RING */
}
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
/* thread mode: IR gains (mix and per-amp level) into the inactive half, then flip */
static void dsp_ir_gains(void) {
  unsigned n = g_ir_gcur ^ 1u;
  const float wet = 0.01f * (float)g_ir_mix, dry = 1.0f - wet;
  for (unsigned c = 0; c < 2u; c++) {
    g_ir_g[n][2u * c] = wet * fx_db_to_lin(0.1f * (float)g_ir_level[g_ir_amp[c]]);
    g_ir_g[n][2u * c + 1u] = dry;
  }
  __DSB(); g_ir_gcur = n;
}
/* thread mode (main loop and after changes): rebuild the IR spectra when the routing changed */
static void dsp_ir_tick(void) {
  const ir_slot *A = &g_ir_store.slots[0], *B = &g_ir_store.slots[1];
  const bool active = g_ir_on && g_a2_ok && g_proc_nam == 2;
  const unsigned two = g_a2_stereo ? 1u : 0u, sel = g_a2_selected & 1u;
  uint32_t key = active ? (1u | two << 1 | sel << 2 | (A->valid ? 8u : 0u) | (B->valid ? 16u : 0u)) ^ (A->crc * 3u) ^ (B->crc * 5u) : 0u;
  if (key == g_ir_key) return;
  g_ir_ready = false; __DSB();                            /* PendSV stops using the spectra */
  unsigned route = 0;
  if (active) {
    const ir_slot *l = two ? A : sel ? B : A, *r = two ? B : l;
    g_ir_amp[0] = two ? 0u : sel; g_ir_amp[1] = two ? 1u : sel;
    if (l->valid) { irc_set(&g_ir_f[0], l->h[0], l->info.taps); route |= 1u; }
    if (two && r->valid) { irc_set(&g_ir_f[1], r->h[r->info.channels - 1u], r->info.taps); route |= 2u; }
    if (!two && l->valid && l->info.channels == 2u) { irc_set(&g_ir_f[1], l->h[1], l->info.taps); route |= 4u; }
  }
  g_ir_playing = two ? (route & 1u) | (route & 2u) : (route & 1u) << sel;
  irc_reset(&g_ir_s[0]); irc_reset(&g_ir_s[1]);
  dsp_ir_gains();
  g_ir_route = route; g_ir_key = key; __DSB();
  g_ir_ready = true;                                      /* route 0: nothing to convolve, the amps pass */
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
  const bool eq = g_geq_on && g_geq_pos == 0u, spx = g_spx_on && g_geq_pos == 0u;
  if (!g_gate_on && !g_comp_on && !eq) {
    if (spx) { dsp_spx_put(0, raw); dsp_spx_put(1, raw); g_spx_w += DSP_BLOCK_FRAMES; }
    return raw;
  }
  memcpy(g_fx_in, raw, sizeof g_fx_in);
  if (g_gate_on) dyn_gate_process(&g_gate_p[g_gate_cur & 1u], &g_gate_s, g_fx_in, g_fx_in, DSP_BLOCK_FRAMES);
  if (g_comp_on) dyn_comp_process(&g_comp_p[g_comp_cur & 1u], &g_comp_s, g_fx_in, DSP_BLOCK_FRAMES);
  if (spx) dsp_spx_put(0, g_fx_in);
  if (eq) geq_process(&g_geq_p[g_geq_cur & 1u], &g_geq_s[0], g_fx_in, DSP_BLOCK_FRAMES);
  if (spx) { dsp_spx_put(1, g_fx_in); g_spx_w += DSP_BLOCK_FRAMES; }
  return g_fx_in;
}
/* PendSV, after DC blocker + bass/treble: cab IR, post EQ, then reverb on out (and out2) */
static void dsp_fx_output(unsigned idx) {
  const bool two_amps = g_a2_stereo;
  bool own2 = two_amps;                                  /* out2 already holds its own channel */
  bool ir_wide = false;
  if (g_ir_on) {
    float *l = g_ring.out[idx], *r = g_ring.out2[idx];
    const float *g = g_ir_g[g_ir_gcur & 1u];
    const unsigned route = g_ir_ready ? g_ir_route : 0u;
    if (route & 4u) {                                    /* one amp, stereo IR: right from the same amp */
      memcpy(r, l, sizeof g_ring.out2[idx]); own2 = ir_wide = true;
      irc_process(&g_ir_f[1], &g_ir_s[1], r, r, g[2], g[3]);
    }
    if (route & 1u) irc_process(&g_ir_f[0], &g_ir_s[0], l, l, g[0], g[1]);
    if (route & 2u) irc_process(&g_ir_f[1], &g_ir_s[1], r, r, g[2], g[3]);
    if (!g_ir_ready) {                                   /* spectra being rebuilt: the dry share only */
      for (unsigned k = 0; k < DSP_BLOCK_FRAMES; k++) l[k] *= g[1];
      if (two_amps) for (unsigned k = 0; k < DSP_BLOCK_FRAMES; k++) r[k] *= g[3];
    }
  }
  const bool spx = g_spx_on && g_geq_pos == 1u;
  if (spx) dsp_spx_put(0, g_ring.out[idx]);
  if (g_geq_on && g_geq_pos == 1u) {                    /* one amp: out only (out2 is copied from it below) */
    const geq_params *q = &g_geq_p[g_geq_cur & 1u];
    geq_process(q, &g_geq_s[1], g_ring.out[idx], DSP_BLOCK_FRAMES);
    if (own2) geq_process(q, &g_geq_s[2], g_ring.out2[idx], DSP_BLOCK_FRAMES);
  }
  if (spx) { dsp_spx_put(1, g_ring.out[idx]); g_spx_w += DSP_BLOCK_FRAMES; }
  const bool want_wide = g_rev_on || ir_wide;
  if (g_rev_on || (!two_amps && (ir_wide || g_fx_wide_count))) {
    if (!own2) memcpy(g_ring.out2[idx], g_ring.out[idx], sizeof g_ring.out2[idx]);   /* mono amp -> both sides */
    if (g_rev_on) rv_process(&g_rev_p[g_rev_cur & 1u], &g_rev_s, g_ring.out[idx], g_ring.out2[idx], DSP_BLOCK_FRAMES);
  }
  if (two_amps) { g_fx_wide_count = 0; g_fx_wide = 0; return; }   /* stereo amps: always two channels already */
  if (want_wide) { if (g_fx_wide_count < 3u) g_fx_wide_count++; }
  else if (g_fx_wide_count) g_fx_wide_count--;
  g_fx_wide = want_wide ? g_fx_wide_count >= 3u : g_fx_wide_count > 0u;
}
