/* Pedal hardware inputs (ADC knobs, timer pads) and the knob/footswitch/ALT handling.
 * Part of dsp_transport.h (split out 2026-12-01, no code changes): included once, at this
 * point, inside its TONEX_A2_RUNTIME section; relies on everything declared before it. */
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
static uint32_t g_control_chg;               /* published in the 20 Hz meter stream */
static bool g_ctl_on;
static uint32_t g_knob[4];                       /* held raw ADC: big, left, middle, right */
static pc_footswitch g_fs;
static pc_altbtn g_altb;
static pc_pickup g_pick[4];
static unsigned g_layer;                         /* PC_LAYER_NORMAL / _A / _B */
static float g_vol_target_db, g_vol_cur_db;
static int g_bass_hd, g_treble_hd;               /* normal layer: both amps */
static int g_amp_bass_t[2], g_amp_treble_t[2];   /* amp layers, 0.1 dB */
static bool g_frozen;                            /* freeze mode: knobs ignored (ALT held 3 s) */
static uint32_t g_freeze_ref[4];                 /* knob positions for the "moved while frozen" flash */
static pc_flash g_flash;
static const uint8_t DSP_KNOB_CH[4] = {4, 10, 9, 3};   /* big, left, middle, right */
static bool dsp_ctl_footswitch(void) { return ((GPIO1->PSR >> 4) & 1u) && !((GPIO2->PSR >> 24) & 1u); }
static bool dsp_ctl_alt(void) { return !((GPIO3->PSR >> 4) & 1u); }
static int dsp_clamp_hd(int v, int lim) { return v > lim ? lim : v < -lim ? -lim : v; }
static void dsp_ctl_eq(void) {
  unsigned left = g_a2_stereo ? 0u : (g_a2_selected & 1u);           /* amp feeding each channel */
  /* totals in 0.1 dB: normal layer (half-dB knobs) + the amp's own (0.1 dB), +-18 dB */
  int lb = dsp_clamp_hd(5 * g_bass_hd + g_amp_bass_t[left], 180), lt = dsp_clamp_hd(5 * g_treble_hd + g_amp_treble_t[left], 180);
  int rb = dsp_clamp_hd(5 * g_bass_hd + g_amp_bass_t[1], 180), rt = dsp_clamp_hd(5 * g_treble_hd + g_amp_treble_t[1], 180);
  bool on = lb || lt || (g_a2_stereo && (rb || rt));
  if (on) {
    unsigned next = (g_eq_cur & 1u) ^ 1u;
    pc_shelf(&g_eq_set[next][0].bass, false, PC_BASS_HZ, 0.1f * (float)lb, (float)g_rate);
    pc_shelf(&g_eq_set[next][0].treble, true, PC_TREBLE_HZ, 0.1f * (float)lt, (float)g_rate);
    pc_shelf(&g_eq_set[next][1].bass, false, PC_BASS_HZ, 0.1f * (float)rb, (float)g_rate);
    pc_shelf(&g_eq_set[next][1].treble, true, PC_TREBLE_HZ, 0.1f * (float)rt, (float)g_rate);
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
  int scale = 1;                                 /* knob units (half-dB) -> target units (1, or 5 for 0.1 dB) */
  if (g_layer == PC_LAYER_NORMAL && k == 0) { knob = pc_volume_db(raw); cur = g_vol_target_db; eps = 0.75f; }
  else {
    knob = (float)pc_center_hd(raw, k == 0 ? 24 : (k == 1 ? PC_DRIVE_RANGE_HD : PC_EQ_RANGE_HD));
    if (g_layer != PC_LAYER_NORMAL && k < 2) {   /* per-amp level / drive: int16 0.1 dB, no target */
      cur = (float)(k == 0 ? g_slot_out_t[amp] : g_slot_in_t[amp]) / 5.0f;
    } else {                                      /* target is always set on this path */
      if (g_layer == PC_LAYER_NORMAL) target = k == 1 ? &g_a2_trim_hd : k == 2 ? &g_bass_hd : &g_treble_hd;
      else { target = k == 2 ? &g_amp_bass_t[amp] : &g_amp_treble_t[amp]; scale = 5; }
      cur = (float)*target / (float)scale;        /* pickup compares in knob units */
    }
  }
  if (arm_only) { pc_pickup_arm(&g_pick[k]); (void)pc_pickup_step(&g_pick[k], knob, cur, eps); return; }
  if (!pc_pickup_step(&g_pick[k], knob, cur, eps)) return;
  if (g_layer == PC_LAYER_NORMAL && k == 0) {
    if (knob < g_vol_target_db || knob > g_vol_target_db) { g_vol_target_db = knob; g_control_chg++; }
    return;
  }
  int v = (int)knob;
  if (g_layer != PC_LAYER_NORMAL && k < 2) {                       /* per-amp level / drive */
    int old = k == 0 ? g_slot_out_t[amp] : g_slot_in_t[amp];
    if (old != 5 * v) g_control_chg++;
    if (k == 0) g_slot_out_t[amp] = (int16_t)(5 * v); else g_slot_in_t[amp] = (int16_t)(5 * v);
    return;
  }
  if (!target) return;                           /* unreachable; keeps every compiler's null check quiet */
  if (*target == v * scale) return;
  *target = v * scale; g_control_chg++;
  if (k >= 2) dsp_ctl_eq();
}
static void dsp_ctl_set_layer(unsigned layer) {
  if (g_layer != layer) g_control_chg++;
  g_layer = layer;
  for (unsigned k = 0; k < 4; k++) dsp_ctl_apply(k, true);       /* no jumps: pickup per knob */
}
static void dsp_ctl_freeze(bool on, uint32_t now) {
  if (on == g_frozen) return;
  g_control_chg++;
  if (on) {
    if (g_layer != PC_LAYER_NORMAL) g_layer = PC_LAYER_NORMAL;   /* nothing to edit while frozen */
    for (unsigned k = 0; k < 4; k++) g_freeze_ref[k] = g_knob[k];
    g_frozen = true;
    pc_flash_start(&g_flash, PC_FLASH_FREEZE, now);
  } else {
    g_frozen = false;
    dsp_ctl_set_layer(g_layer);                                   /* re-arm pickup: no jumps */
    pc_flash_start(&g_flash, PC_FLASH_UNFREEZE, now);
  }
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
  g_control_chg++;
  g_ctl_bypass = false;
  g_bank_mode = next;
  dsp_ctl_select(next);
  if (g_layer != PC_LAYER_NORMAL) dsp_ctl_set_layer(PC_LAYER_NORMAL);
}
static void dsp_ctl_bypass(void) {
  if (!g_bank_mode) return;
  g_ctl_bypass = !g_ctl_bypass; g_control_chg++;
  if (g_ctl_bypass) { g_proc_nam = 0; g_a2_listen = 0; __DSB(); }   /* clean signal at the same volume */
  else dsp_ctl_select(g_bank_mode);
}

