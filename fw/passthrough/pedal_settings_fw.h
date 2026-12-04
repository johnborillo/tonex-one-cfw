/* Pedal parameters (editor) and saved settings (fw/dsp/pedal_params.h, fw/dsp/pedal_settings.h v4).
 * Part of dsp_transport.h: included once, inside its TONEX_A2_RUNTIME section; relies on everything
 * declared before it.
 *
 * Live editing (desktop editor):
 *   !#IIVVVV set parameter IIhex to int16 VVVVhex (two's complement), applied at once; replies "PRM ..."
 *   !sPRM   all parameters: "PRM 01=3 10=-6 ..." (hex id = decimal value)
 * Saved settings (power-cut-safe log at flash 0x18E000-0x18FFFF, applied at power-up after the bank):
 *   !sPSS status   !sPSW save to the RAM stand-in   !sPSE erase the RAM stand-in   !sPSR apply RAM
 *   !sPSL apply the flash copy (read-only)
 *   tests: !sPST per-amp bass/treble pattern + one mode cycle, !sPSZ zero per-amp values + cycle
 * Real flash: armed automatically when the pedal boots from flash (pedal mode, since 2026-12-01 after the
 * supervised test passed); RAM test sessions stay disarmed unless !sPSA. See docs/EDITOR.md.
 *   !sNOR   init the ROM NOR driver only (no write); RAM sessions need it before flash reads
 *   !sPSA   arm real-flash saves for this session      !sPSF  save to flash (needs to be armed) */
#define DSP_PS_FLASH ((const uint8_t *)0x60180000u + PS_BANK_OFFSET)
#define DSP_PS_RAM ((uint8_t *)0x20260000u + PS_BANK_OFFSET)
static int g_ps_result = -1;              /* last save result (PS_SAVE_*), -1 none */
static uint32_t g_ps_seq;                 /* seq of the settings applied or saved, 0 none */
static bool dsp_ps_mode_ok(unsigned m) {
  bool a = g_a2_slots.slots[0].valid, b = g_a2_slots.slots[1].valid;
  return (m == 1u && a) || (m == 2u && b) || (m == 3u && a && b);
}

/* ---- parameter registry glue: id -> the live variable ---- */
static bool dsp_param_get(unsigned id, int *v) {
  unsigned amp = (id & 0x08u) ? 1u : 0u;
  switch (id) {
    case PP_MODE: *v = (int)g_bank_mode; return g_bank_mode >= 1u && g_bank_mode <= 3u;
    case PP_BYPASS: *v = g_ctl_bypass ? 1 : 0; return g_bank_mode >= 1u && g_bank_mode <= 3u;
    case PP_OUT_LEVEL: *v = g_out_level; return true;
    case PP_A_LEVEL: case PP_B_LEVEL: *v = g_slot_out_t[amp]; return true;          /* 0.1 dB */
    case PP_A_DRIVE: case PP_B_DRIVE: *v = g_slot_in_t[amp]; return true;
    case PP_A_BASS: case PP_B_BASS: *v = dsp_clamp_hd(g_amp_bass_t[amp], 120); return true;
    case PP_A_TREBLE: case PP_B_TREBLE: *v = dsp_clamp_hd(g_amp_treble_t[amp], 120); return true;
    case PP_GATE_ON: *v = g_gate_on; return true;
    case PP_GATE_THR: *v = g_gate_thr; return true;
    case PP_GATE_RANGE: *v = g_gate_range; return true;
    case PP_COMP_ON: *v = g_comp_on; return true;
    case PP_COMP_THR: *v = g_comp_thr; return true;
    case PP_COMP_RATIO: *v = g_comp_ratio; return true;
    case PP_COMP_MAKEUP: *v = g_comp_makeup; return true;
    case PP_REV_ON: *v = g_rev_on; return true;
    case PP_REV_MIX: *v = g_rev_mix; return true;
    case PP_REV_DECAY: *v = g_rev_decay; return true;
    case PP_REV_TONE: *v = g_rev_tone; return true;
    case PP_REV_MOD: *v = g_rev_mod; return true;
    case PP_REV_MOD_RATE: *v = g_rev_mod_rate; return true;
    case PP_REV_LOW: *v = g_rev_low; return true;
    case PP_REV_PRE: *v = g_rev_pre; return true;
    case PP_EQ_ON: *v = g_geq_on; return true;
    case PP_EQ_POS: *v = (int)g_geq_pos; return true;
    case PP_EQ_LC_ON: *v = g_geq_lc_on; return true;
    case PP_EQ_LC_HZ: *v = g_geq_lc_hz; return true;
    case PP_EQ_HC_ON: *v = g_geq_hc_on; return true;
    case PP_EQ_HC: *v = g_geq_hc; return true;
    case PP_IR_ON: *v = g_ir_on; return true;
    case PP_IR_MIX: *v = g_ir_mix; return true;
    case PP_IR_A_LEVEL: case PP_IR_B_LEVEL: *v = g_ir_level[id - PP_IR_A_LEVEL]; return true;
    default:
      if (id >= PP_EQ_B31 && id <= PP_EQ_B16K) { *v = g_geq_gain[id - PP_EQ_B31]; return true; }
      return false;
  }
}
static bool dsp_param_set(unsigned id, int v) {
  if (!pp_valid(id, v)) return false;
  int old = 0; bool had = dsp_param_get(id, &old);
  unsigned amp = (id & 0x08u) ? 1u : 0u;
  switch (id) {
    case PP_MODE:
      if (!dsp_ps_mode_ok((unsigned)v)) return false;
      if ((unsigned)v != g_bank_mode || g_ctl_bypass) { g_bank_mode = (unsigned)v; g_ctl_bypass = false; dsp_ctl_select((unsigned)v); }
      break;
    case PP_OUT_LEVEL: g_out_level = (int16_t)v; g_out_level_gain = v ? dsp_gain_t[v + 240] : 1.0f; break;
    case PP_A_LEVEL: case PP_B_LEVEL: g_slot_out_t[amp] = (int16_t)v; break;
    case PP_A_DRIVE: case PP_B_DRIVE: g_slot_in_t[amp] = (int16_t)v; break;
    case PP_A_BASS: case PP_B_BASS: g_amp_bass_t[amp] = v; dsp_ctl_eq(); break;
    case PP_A_TREBLE: case PP_B_TREBLE: g_amp_treble_t[amp] = v; dsp_ctl_eq(); break;
    case PP_BYPASS: if ((v != 0) != g_ctl_bypass) dsp_ctl_bypass(); if ((v != 0) != g_ctl_bypass) return false; break;
    case PP_REV_TYPE: return true;             /* reserved (was the spring): only 0 is valid, nothing to do */
    case PP_GATE_ON: dsp_fx_enable(0u, v != 0); break;
    case PP_COMP_ON: dsp_fx_enable(1u, v != 0); break;
    case PP_REV_ON: dsp_fx_enable(2u, v != 0); if (v && !g_rev_on) return false; break;
    case PP_GATE_THR: g_gate_thr = (int8_t)v; dsp_fx_update(); break;
    case PP_GATE_RANGE: g_gate_range = (int8_t)v; dsp_fx_update(); break;
    case PP_COMP_THR: g_comp_thr = (int8_t)v; dsp_fx_update(); break;
    case PP_COMP_RATIO: g_comp_ratio = (int8_t)v; dsp_fx_update(); break;
    case PP_COMP_MAKEUP: g_comp_makeup = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_MIX: g_rev_mix = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_DECAY: g_rev_decay = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_TONE: g_rev_tone = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_MOD: g_rev_mod = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_MOD_RATE: g_rev_mod_rate = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_LOW: g_rev_low = (int8_t)v; dsp_fx_update(); break;
    case PP_REV_PRE: g_rev_pre = (int8_t)v; dsp_fx_update(); break;
    case PP_EQ_ON: dsp_geq_switch(v != 0, g_geq_pos); break;
    case PP_EQ_POS: dsp_geq_switch(g_geq_on, (unsigned)v); break;
    case PP_EQ_LC_ON: g_geq_lc_on = v != 0; dsp_fx_update(); break;
    case PP_EQ_LC_HZ: g_geq_lc_hz = (int16_t)v; dsp_fx_update(); break;
    case PP_EQ_HC_ON: g_geq_hc_on = v != 0; dsp_fx_update(); break;
    case PP_EQ_HC: g_geq_hc = (int16_t)v; dsp_fx_update(); break;
    case PP_IR_ON: g_ir_on = v != 0; dsp_ir_tick(); break;
    case PP_IR_MIX: g_ir_mix = (int8_t)v; dsp_ir_gains(); break;
    case PP_IR_A_LEVEL: case PP_IR_B_LEVEL: g_ir_level[id - PP_IR_A_LEVEL] = (int16_t)v; dsp_ir_gains(); break;
    default:
      if (id >= PP_EQ_B31 && id <= PP_EQ_B16K) { g_geq_gain[id - PP_EQ_B31] = (int16_t)v; dsp_fx_update(); break; }
      return false;
  }
  if (!had || old != v) g_control_chg++;
  if (g_layer != PC_LAYER_NORMAL) dsp_ctl_set_layer(g_layer);    /* knobs pick up the new values */
  return true;
}
static void dsp_param_report(void) {
  char line[512]; int n = snprintf(line, sizeof line, "PRM");     /* ~40 params x up to 9 chars */
  for (size_t i = 0; i < PP_COUNT; i++) {
    int v;
    if (dsp_param_get(pp_defs[i].id, &v)) n += snprintf(line + n, sizeof line - (size_t)n, " %02x=%d", pp_defs[i].id, v);
  }
  n += snprintf(line + n, sizeof line - (size_t)n, "\r\n");
  eeprom_cdc_send(line, (uint32_t)n);
}
static void dsp_param_command(const char *w) {      /* "IIVVVV" after !#: id, int16 value (hex) */
  int id = dsp_hex2(w), hi = dsp_hex2(w + 2), lo = dsp_hex2(w + 4);
  if (id > 0 && hi >= 0 && lo >= 0) (void)dsp_param_set((unsigned)id, (int)(int16_t)(uint16_t)((hi << 8) | lo));
  dsp_param_report();                                /* always the full state: the editor's confirmation */
}

/* ---- saved settings ---- */
static bool dsp_ps_apply(const uint8_t *area) {
  ps_settings st;
  if (g_bank_result != A2_BANK_OK || !ps_load(area, g_bank_crc, &st)) return false;
  for (unsigned pass = 0; pass < 2; pass++)          /* values first, then the effect switches; the mode last */
    for (unsigned i = 0; i < PP_COUNT; i++) {
      unsigned id = pp_defs[i].id;
      bool sw = id == PP_GATE_ON || id == PP_COMP_ON || id == PP_REV_ON || id == PP_EQ_ON || id == PP_IR_ON;
      int v = ps_param_value(&st, &pp_defs[i]);
      if (id != PP_MODE && id != PP_BYPASS && sw == (pass == 1u)) (void)dsp_param_set(id, v);
    }
  int16_t m;
  if (ps_get(&st, PP_MODE, &m)) (void)dsp_param_set(PP_MODE, m);
  g_ps_seq = st.seq;
  return true;
}
static int dsp_ps_save(const ps_flash *f) {
  if (g_bank_result != A2_BANK_OK) return g_ps_result = PS_SAVE_VALUES;
  ps_settings st;
  memset(&st, 0, sizeof st);
  st.bank_crc = g_bank_crc;
  for (size_t i = 0; i < PP_COUNT; i++) {
    int v;
    if (pp_defs[i].id == PP_BYPASS) continue;                     /* every power-up starts un-bypassed */
    if (dsp_param_get(pp_defs[i].id, &v) && pp_valid(pp_defs[i].id, v)) (void)ps_put(&st, pp_defs[i].id, (int16_t)v);
  }
  g_ps_result = ps_save(f, &st);
  if (g_ps_result == PS_SAVE_OK) g_ps_seq = st.seq;
  return g_ps_result;
}
static bool dsp_ps_ram_erase(void *ctx, uint32_t off) { (void)ctx; memset(DSP_PS_RAM + off, 0xFF, PS_SECTOR); return true; }
static bool dsp_ps_ram_program(void *ctx, uint32_t off, const uint8_t *p, uint32_t n) {
  (void)ctx;
  for (uint32_t i = 0; i < n; i++) DSP_PS_RAM[off + i] &= p[i];  /* NOR semantics: only clears bits */
  return true;
}

/* ---- real flash through the RT1062 ROM FlexSPI NOR driver (verified on the pedal 2026-12-01) ----
 * Assumptions to confirm first with !sNOR (no write): ROM API tree at 0x0020001C (i.MX RT106x ROM),
 * FlexSPI instance 0, the same option words IK's updater and our verified flashloader use
 * (0xC1000207 / 0x40010000), 256-byte pages and 4 KB sectors, flash offsets (not XIP addresses).
 * Every write is limited to 0x18E000-0x18FFFF. Code and data run from TCM; nothing executes from
 * flash, so audio keeps running while the ROM erases/programs (to be measured). */
typedef struct {               /* RT1060 ROM driver table (layout from NXP fsl_romapi.c, BSD-3-Clause) */
  uint32_t version;
  status_t (*init)(uint32_t instance, flexspi_nor_config_t *config);
  status_t (*program)(uint32_t instance, flexspi_nor_config_t *config, uint32_t dst_addr, const uint32_t *src);
  status_t (*erase_all)(uint32_t instance, flexspi_nor_config_t *config);
  status_t (*erase)(uint32_t instance, flexspi_nor_config_t *config, uint32_t start, uint32_t lengthInBytes);
  status_t (*read)(uint32_t instance, flexspi_nor_config_t *config, uint32_t *dst, uint32_t addr, uint32_t lengthInBytes);
  void (*clear_cache)(uint32_t instance);
  status_t (*xfer)(uint32_t instance, flexspi_xfer_t *xfer);
  status_t (*update_lut)(uint32_t instance, uint32_t seqIndex, const uint32_t *lutBase, uint32_t seqNumber);
  status_t (*get_config)(uint32_t instance, flexspi_nor_config_t *config, serial_nor_config_option_t *option);
} dsp_rom_nor_if;
typedef struct {
  const uint32_t version; const char *copyright; void (*runBootloader)(void *arg); const uint32_t *reserved0;
  const dsp_rom_nor_if *flexSpiNorDriver; const uint32_t *reserved1[5];
} dsp_rom_tree;
#define DSP_ROM_TREE ((const dsp_rom_tree *)*(const uint32_t *)0x0020001Cu)
#define DSP_PS_FLASH_OFF (0x180000u + PS_BANK_OFFSET)          /* flash offset of the settings area */
static flexspi_nor_config_t g_nor_cfg;
static int g_nor_state;          /* 0 not tried, 1 ready, <0 failed step */
static bool g_ps_armed;          /* real-flash saves allowed: set at a flash boot (pedal mode) or by !sPSA */
static uint32_t dsp_ps_area_crc(void) { return ps_crc(DSP_PS_FLASH, PS_AREA) ^ ps_crc((const uint8_t *)0x60180000u, 64u); }
static int dsp_nor_init(void) {
  if (g_nor_state == 1) return 1;
  const dsp_rom_nor_if *d = DSP_ROM_TREE->flexSpiNorDriver;
  serial_nor_config_option_t opt;
  memset(&opt, 0, sizeof opt);
  opt.option0.U = 0xC1000207u; opt.option1.U = 0x40010000u;
  memset(&g_nor_cfg, 0, sizeof g_nor_cfg);
  if (d->get_config(0u, &g_nor_cfg, &opt) != kStatus_Success) return g_nor_state = -1;
  if (g_nor_cfg.memConfig.readSampleClkSrc == (uint8_t)kFLEXSPIReadSampleClk_LoopbackInternally)
    g_nor_cfg.memConfig.readSampleClkSrc = (uint8_t)kFLEXSPIReadSampleClk_LoopbackFromDqsPad;   /* as the SDK wrapper */
  if (d->init(0u, &g_nor_cfg) != kStatus_Success) return g_nor_state = -2;
  d->clear_cache(0u);
  if (g_nor_cfg.pageSize != 256u || g_nor_cfg.sectorSize != PS_SECTOR) return g_nor_state = -3;
  return g_nor_state = 1;
}
static bool dsp_ps_nor_erase(void *ctx, uint32_t off) {
  (void)ctx;
  if (!g_ps_armed || dsp_nor_init() != 1 || off % PS_SECTOR || off >= PS_AREA) return false;
  const dsp_rom_nor_if *d = DSP_ROM_TREE->flexSpiNorDriver;
  bool ok = d->erase(0u, &g_nor_cfg, DSP_PS_FLASH_OFF + off, PS_SECTOR) == kStatus_Success;
  d->clear_cache(0u);
  return ok;
}
static bool dsp_ps_nor_program(void *ctx, uint32_t off, const uint8_t *p, uint32_t n) {
  (void)ctx;
  if (!g_ps_armed || dsp_nor_init() != 1 || off + n > PS_AREA || (off & 255u) + n > 256u) return false;
  static uint32_t page[64];                                   /* one 256-byte page, 0xFF = leave as is */
  memset(page, 0xFF, sizeof page);
  memcpy((uint8_t *)page + (off & 255u), p, n);
  const dsp_rom_nor_if *d = DSP_ROM_TREE->flexSpiNorDriver;
  bool ok = d->program(0u, &g_nor_cfg, DSP_PS_FLASH_OFF + (off & ~255u), page) == kStatus_Success;
  d->clear_cache(0u);
  return ok;
}

static const ps_flash g_ps_ram = {NULL, DSP_PS_RAM, dsp_ps_ram_erase, dsp_ps_ram_program};
static const ps_flash g_ps_nor = {NULL, DSP_PS_FLASH, dsp_ps_nor_erase, dsp_ps_nor_program};
/* ALT + footswitch held 2 s: same as the editor's Save settings (real flash only once armed). */
static int dsp_ps_gesture_save(void) { return dsp_ps_save(g_ps_armed ? &g_ps_nor : &g_ps_ram); }
static void dsp_ps_command(char op) {
  const ps_flash *const ram = &g_ps_ram, *const nor = &g_ps_nor;
  bool applied = false;
  uint32_t t0 = DWT->CYCCNT, took = 0;
  if (op == 'W') (void)dsp_ps_save(ram);
  else if (op == 'E') { memset(DSP_PS_RAM, 0xFF, PS_AREA); g_ps_result = -1; }
  else if (op == 'R') applied = dsp_ps_apply(DSP_PS_RAM);
  else if (op == 'L') applied = dsp_ps_apply(DSP_PS_FLASH);
  else if (op == 'A') g_ps_armed = true;
  else if (op == 'F') { (void)dsp_ps_save(nor); took = DWT->CYCCNT - t0; }
  else if (op == 'T' || op == 'Z') {
    static const int16_t pat[4] = {31, -23, -40, 57};             /* A bass, A treble, B bass, B treble (0.1 dB) */
    for (unsigned a = 0; a < 2; a++) {
      g_amp_bass_t[a] = op == 'T' ? pat[2 * a] : 0; g_amp_treble_t[a] = op == 'T' ? pat[2 * a + 1] : 0;
      if (op == 'Z') g_slot_out_t[a] = g_slot_in_t[a] = 0;
    }
    dsp_ctl_cycle();                                              /* the footswitch's mode cycle */
    dsp_ctl_eq();
  }
  ps_settings f, r;
  int fi = ps_latest(DSP_PS_FLASH, &f), ri = ps_latest(DSP_PS_RAM, &r);
  char line[240];
  int n = snprintf(line, sizeof line, "PS op=%c save=%d applied=%d seq=%lu bank=%08lx flash=%d/%lu ram=%d/%lu "
                   "A=%d/%d/%d/%d B=%d/%d/%d/%d mode=%lu armed=%d nor=%d took_us=%lu\r\n", op, g_ps_result, applied ? 1 : 0,
                   (unsigned long)g_ps_seq, (unsigned long)g_bank_crc, fi, fi >= 0 ? (unsigned long)f.seq : 0ul, ri,
                   ri >= 0 ? (unsigned long)r.seq : 0ul,
                   g_slot_out_t[0], g_slot_in_t[0], g_amp_bass_t[0], g_amp_treble_t[0],      /* 0.1 dB */
                   g_slot_out_t[1], g_slot_in_t[1], g_amp_bass_t[1], g_amp_treble_t[1], (unsigned long)g_bank_mode,
                   g_ps_armed ? 1 : 0, g_nor_state, (unsigned long)(took / (SystemCoreClock / 1000000u)));
  eeprom_cdc_send(line, (uint32_t)n);
}
static void dsp_nor_check(void) {                              /* !sNOR: init only, no write */
  uint32_t before = dsp_ps_area_crc();
  int r = dsp_nor_init();
  uint32_t after = dsp_ps_area_crc();
  char line[120];
  int n = snprintf(line, sizeof line, "NOR init=%d page=%lu sector=%lu readback=%s\r\n", r, (unsigned long)g_nor_cfg.pageSize,
                   (unsigned long)g_nor_cfg.sectorSize, before == after ? "same" : "CHANGED");
  eeprom_cdc_send(line, (uint32_t)n);
}
