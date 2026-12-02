/* Host harness for fw/dsp/pedal_settings.h: a NOR flash simulator (erase -> 0xFF, program
 * only clears bits) with power cuts injected after N byte-steps. */
#include "pedal_settings.h"
#include "pedal_params.h"
#include <stdlib.h>

static uint8_t nor[PS_AREA];
static long budget = -1;          /* byte-steps left before the power cut; -1 = never */
static int cut;
static unsigned rng = 1;
static unsigned rnd(void) { rng = rng * 1103515245u + 12345u; return rng >> 8; }
static unsigned erases[2];

static bool step(void) {
  if (budget < 0) return true;
  if (budget == 0) { cut = 1; return false; }
  budget--;
  return true;
}
static bool sim_erase(void *ctx, uint32_t off) {
  (void)ctx;
  if (off % PS_SECTOR || off >= PS_AREA) return false;
  erases[off / PS_SECTOR]++;
  for (uint32_t i = 0; i < PS_SECTOR; i++) {
    if (!step()) {                               /* cut: the rest stays as it was, this byte random */
      nor[off + i] = (uint8_t)rnd();
      return false;
    }
    nor[off + i] = 0xFF;
  }
  return true;
}
static bool sim_program(void *ctx, uint32_t off, const uint8_t *p, uint32_t n) {
  (void)ctx;
  for (uint32_t i = 0; i < n; i++) {
    if (!step()) {                               /* cut: some of this byte's 0-bits made it */
      nor[off + i] &= (uint8_t)(p[i] | (uint8_t)rnd());
      return false;
    }
    nor[off + i] &= p[i];
  }
  return true;
}
static const ps_flash flash = {NULL, nor, sim_erase, sim_program};

void sim_reset(void) { memset(nor, 0xFF, sizeof nor); budget = -1; cut = 0; erases[0] = erases[1] = 0; }
void sim_fill(unsigned char v) { memset(nor, v, sizeof nor); }
unsigned sim_erases(unsigned s) { return erases[s & 1u]; }
unsigned char *sim_area(void) { return nor; }
int restore_param(unsigned bank, unsigned id) {
  ps_settings s;
  const pp_def *d = pp_find(id);
  if (!d || !ps_load(nor, bank, &s)) return -9999;
  return ps_param_value(&s, d);
}

/* the 9 registry params from (mode, v[8] = A level/drive/bass/treble, B level/drive/bass/treble) */
static const uint8_t ids[8] = {PP_A_LEVEL, PP_A_DRIVE, PP_A_BASS, PP_A_TREBLE, PP_B_LEVEL, PP_B_DRIVE, PP_B_BASS, PP_B_TREBLE};
static ps_settings make(unsigned mode, const int v[8], unsigned bank) {
  ps_settings s; memset(&s, 0, sizeof s);
  s.bank_crc = bank;
  ps_put(&s, PP_MODE, (int8_t)mode);
  for (unsigned i = 0; i < 8; i++) ps_put(&s, ids[i], (int16_t)v[i]);
  return s;
}
/* registry range check (what the firmware does before saving) */
static int in_range(const ps_settings *s) {
  for (unsigned i = 0; i < s->count; i++) if (!pp_valid(s->id[i], s->val[i])) return 0;
  return 1;
}
int save(unsigned mode, const int v[8], unsigned bank) { ps_settings s = make(mode, v, bank); if (!in_range(&s)) return PS_SAVE_VALUES; return ps_save(&flash, &s); }
/* out: seq, mode, 8 values; returns 1 if settings for this bank exist */
int load(unsigned bank, int out[10]) {
  ps_settings s; int16_t v;
  if (!ps_load(nor, bank, &s)) return 0;
  out[0] = (int)s.seq; out[1] = ps_get(&s, PP_MODE, &v) ? v : -1;
  for (unsigned i = 0; i < 8; i++) out[2 + i] = ps_get(&s, ids[i], &v) ? v : -99;
  return 1;
}
void encode(unsigned seq, unsigned mode, const int v[8], unsigned bank, unsigned char r[PS_REC]) {
  ps_settings s = make(mode, v, bank); s.seq = seq; ps_encode(&s, r);
}

static bool same(const ps_settings *a, const ps_settings *b) {
  return a->seq == b->seq && a->bank_crc == b->bank_crc && a->count == b->count &&
         !memcmp(a->id, b->id, a->count) && !memcmp(a->val, b->val, a->count);
}
/* Random saves with random power cuts. After every save (cut or not) the newest valid record
 * must be either the previous committed settings or the new ones, never anything else.
 * Returns the number of violations; *cuts_out = how many saves were cut. */
int fuzz(unsigned iterations, unsigned seed, unsigned *cuts_out) {
  sim_reset(); rng = seed ? seed : 1;
  ps_settings committed = {0}; bool have = false; int bad = 0; unsigned cuts = 0;
  for (unsigned it = 0; it < iterations; it++) {
    int vv[8];
    for (unsigned a = 0; a < 2; a++) {
      vv[4 * a] = (int)(rnd() % 97u) - 48; vv[4 * a + 1] = (int)(rnd() % 97u) - 48;
      vv[4 * a + 2] = (int)(rnd() % 49u) - 24; vv[4 * a + 3] = (int)(rnd() % 49u) - 24;
    }
    ps_settings s = make(1u + rnd() % 3u, vv, 0xC0FFEEu);
    cut = 0;
    budget = (rnd() % 3u) ? -1 : (rnd() & 1u) ? (long)(rnd() % 70u) : (long)(rnd() % (PS_SECTOR + PS_REC + 8u));
    ps_settings want = s;
    int r = ps_save(&flash, &s);
    want.seq = s.seq;
    budget = -1;
    ps_settings now;
    int at = ps_latest(nor, &now);
    if (!cut) {
      if (r != PS_SAVE_OK || at < 0 || !same(&now, &want)) bad++;
    } else {
      cuts++;
      bool old_ok = have ? (at >= 0 && same(&now, &committed)) : at < 0;
      bool new_ok = at >= 0 && same(&now, &want);
      if (!old_ok && !new_ok) bad++;
      if (r == PS_SAVE_OK && !new_ok) bad++;
    }
    if (at >= 0) { committed = now; have = true; }
  }
  if (cuts_out) *cuts_out = cuts;
  return bad;
}

/* Exhaustive: after `prefill` good saves, cut the next save at every possible byte-step
 * (0 .. a full erase + program). Each time the area must hold the old or the new settings,
 * and one more uncut save must then succeed. Returns violations. */
int sweep(unsigned prefill) {
  static uint8_t snap[PS_AREA];
  int bad = 0;
  int v[8] = {1, 2, 3, 4, 5, 6, 7, 8};
  sim_reset();
  for (unsigned i = 0; i < prefill; i++) { v[0] = (int)(i % 40u); if (save(1, v, 7) != PS_SAVE_OK) return -1; }
  ps_settings old; bool have = ps_latest(nor, &old) >= 0;
  memcpy(snap, nor, sizeof nor);
  for (long b = 0; b <= (long)(PS_SECTOR + PS_REC + 1u); b++) {
    memcpy(nor, snap, sizeof nor); cut = 0; budget = b; rng = (unsigned)b * 7919u + 1u;
    int sv[8] = {0, 0, 0, 11, -9, 0, 0, 0};
    ps_settings s = make(2, sv, 7);
    int r = ps_save(&flash, &s);
    budget = -1;
    ps_settings now; int at = ps_latest(nor, &now);
    ps_settings want = s;
    bool new_ok = at >= 0 && same(&now, &want), old_ok = have ? at >= 0 && same(&now, &old) : at < 0;
    if (!new_ok && !old_ok) bad++;
    if (!cut && (r != PS_SAVE_OK || !new_ok)) bad++;
    ps_settings again = want; ps_put(&again, PP_MODE, 3);
    if (ps_save(&flash, &again) != PS_SAVE_OK) bad++;               /* next save after the reboot works */
    int16_t m = 0;
    if (ps_latest(nor, &now) < 0 || !ps_get(&now, PP_MODE, &m) || m != 3 || now.seq <= (have ? old.seq : 0u)) bad++;
  }
  return bad;
}
