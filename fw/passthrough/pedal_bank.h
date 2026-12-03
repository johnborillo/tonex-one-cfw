/* Capture bank in flash: load at power-up and re-arm after a start-up guard trip.
 * Part of dsp_transport.h (split out 2026-12-01, no code changes): included once, at this
 * point, inside its TONEX_A2_RUNTIME section; relies on everything declared before it. */
/* Capture bank (fw/dsp/a2_bank.h) at flash 0x180000: the pedal's power-up amps.
 *   !sCBL  load the flash bank       !sCBR  load a test bank from RAM 0x20260000 (G4-style test)
 * Validated completely before any slot changes; each entry goes through the same staging and
 * commit as a USB upload. Output level semantics match the app (sample -18/-12 dB + DAC). */
#define DSP_BANK_FLASH ((const uint8_t *)0x60180000u)
#define DSP_BANK_RAM_TEST ((const uint8_t *)0x20260000u)
static int g_bank_result = -1;
static uint32_t g_bank_mode, g_bank_count, g_bank_guard_seen, g_bank_rearms;
static uint32_t g_bank_crc;              /* header CRC of the loaded bank: pedal settings key */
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
/* The bank's cab IRs (fw/dsp/ir_store.h block at +0x8000, keyed to the bank CRC): replace both IR
 * slots, so the pedal plays exactly what was saved; an absent or bad block leaves them empty. */
static int g_ir_bank_result = -1;        /* IR_BLOCK_*, -1 not loaded */
static void dsp_bank_load_irs(const uint8_t *addr) {
  ir_block_entry ie[IR_SLOTS]; unsigned n = 0;
  for (unsigned k = 0; k < IR_SLOTS; k++) (void)ir_remove(&g_ir_store, k);
  g_ir_bank_result = ir_block_parse(addr + IR_BLOCK_OFFSET, g_bank_crc, ie, &n);
  for (unsigned k = 0; k < n; k++)
    if (!ir_load_slot(&g_ir_store.slots[ie[k].slot], ie[k].payload, ie[k].len, ie[k].crc)) g_ir_bank_result = IR_BLOCK_ENTRY;
  g_ir_key = 0xFFFFFFFFu; dsp_ir_tick();
}
static int dsp_bank_load(const uint8_t *addr) {
  a2_bank_info info; a2_bank_entry e[NAM_A2_SLOTS];
  int r = g_a2_ok ? a2_bank_parse(addr, &info, e) : A2_BANK_HEADER;
  if (r != A2_BANK_OK) return g_bank_result = r;
  for (unsigned k = 0; k < info.count; k++) {
    if (!a2_bank_stage(&g_a2_slots, &e[k])) return g_bank_result = A2_BANK_ENTRY_BAD;
    g_slot_quiet = true; dsp_slot_command((char)('0' + e[k].slot), 'A'); g_slot_quiet = false;
    if (!g_a2_slots.slots[e[k].slot].valid) return g_bank_result = A2_BANK_ENTRY_BAD;
    g_slot_in_t[e[k].slot] = (int16_t)(5 * e[k].in_hd); g_slot_out_t[e[k].slot] = (int16_t)(5 * e[k].out_hd);   /* bank: half-dB */
  }
  g_a2_trim_hd = info.trim_hd;
  dsp_output_hd(info.output_hd);
  g_slot_quiet = true;
  if (info.mode == 1u || info.mode == 2u) { dsp_slot_command(info.mode == 1u ? '0' : '1', 'S'); dsp_a2_select('L'); }
  g_slot_quiet = false;
  if (info.mode == 3u) dsp_a2_select('S');
  if (info.mode) dsp_set_mode(1, 0);
  g_bank_mode = info.mode; g_bank_count = info.count; g_bank_guard_seen = g_dsp_guard;
  g_bank_crc = a2_get_u32(addr + 60);
  dsp_bank_load_irs(addr);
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
