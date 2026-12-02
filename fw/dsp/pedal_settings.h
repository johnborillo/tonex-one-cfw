/* Pedal settings saved from the pedal itself (backlog #2): pure logic, host-testable
 * (tools/tests/test_pedal_settings.py, power cuts injected at every step). Python twin:
 * deskkit/pedal_settings.py.
 *
 * Where: the last two 4 KB sectors of the capture bank region, flash 0x18E000 and 0x18F000
 * (inside the installer's whitelisted 0x180000-0x18FFFF, outside IK's ranges and BEE). The
 * captures themselves (fw/dsp/a2_bank.h, written only by the app) are never touched by the
 * pedal. An app "Save amps to pedal" erases the whole region, so pedal tweaks reset whenever
 * the captures change; the app may write a first record itself.
 *
 * How: an append-only log of 128-byte records, 32 per sector. A save programs the next blank
 * record (no erase). Only when the current sector is full is the OTHER sector erased and the
 * record written at its start. The sector holding the newest valid record is never erased, so
 * a power cut at any moment loses at most the save in progress. Each record carries the CRC
 * of the bank header it was made for; a record for another bank is ignored.
 *
 * Record v3 (128 B, little-endian): magic "NPS2", seq u32 (1, 2, ...), bank_crc u32 (bytes 60..63
 *   of the bank header), version u8 = 3, count u8 (0..36), 2 zero bytes, then count triples of
 *   (id u8 != 0, value i16) from the parameter registry (fw/dsp/pedal_params.h), zero padding,
 *   CRC-32 of bytes 0..123. v2 records (pairs of id u8, value i8; per-amp dB values in half-dB)
 *   are still read: decode reports version 2 and the firmware converts (x5) when applying.
 *   Unknown ids are kept but ignored on apply; values are range-checked by the registry.
 * Freeze mode is deliberately not saved (every power-up starts with the knobs live).
 */
#ifndef TONEX_PEDAL_SETTINGS_H
#define TONEX_PEDAL_SETTINGS_H
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "pedal_params.h"

#define PS_MAGIC 0x3253504Eu          /* "NPS2" */
#define PS_VERSION 3u
#define PS_REC 128u
#define PS_MAX_PAIRS 54u          /* v2 capacity (read only); v3 holds PS_MAX_V3 */
#define PS_MAX_V3 36u
#define PS_SECTOR 0x1000u
#define PS_PER_SECTOR (PS_SECTOR / PS_REC)
#define PS_AREA (2u * PS_SECTOR)
#define PS_BANK_OFFSET 0xE000u        /* from the bank start: flash 0x18E000 */

typedef struct {
  uint32_t seq, bank_crc;
  uint8_t count, version;          /* version: as stored (2 or 3); encode always writes 3 */
  uint8_t id[PS_MAX_PAIRS];
  int16_t val[PS_MAX_PAIRS];
} ps_settings;

static inline uint32_t ps_get32(const uint8_t *p) {
  return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline void ps_put32(uint8_t *p, uint32_t v) {
  p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}
static inline uint32_t ps_crc(const uint8_t *p, uint32_t n) {      /* CRC-32 (zlib) */
  uint32_t c = 0xFFFFFFFFu;
  while (n--) { c ^= *p++; for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u))); }
  return c ^ 0xFFFFFFFFu;
}
/* structural validity (ids non-zero and unique, count in range); value ranges belong to the registry */
static inline bool ps_valid_values(const ps_settings *s) {
  if (s->count > PS_MAX_PAIRS) return false;
  for (unsigned i = 0; i < s->count; i++) {
    if (!s->id[i]) return false;
    for (unsigned j = 0; j < i; j++) if (s->id[j] == s->id[i]) return false;
  }
  return true;
}
/* value of an id, or false if absent */
static inline bool ps_get(const ps_settings *s, uint8_t id, int16_t *v) {
  for (unsigned i = 0; i < s->count; i++) if (s->id[i] == id) { *v = s->val[i]; return true; }
  return false;
}
/* Restore a known parameter in today's units. Older records omit newer IDs; a missing
 * or out-of-range value takes the registry default, including when reloading mid-session. */
static inline int ps_param_value(const ps_settings *s, const pp_def *d) {
  int16_t stored;
  if (!ps_get(s, d->id, &stored)) return d->def;
  int v = s->version == 2u && pp_is_amp_db(d->id) ? 5 * stored : stored;
  return pp_valid(d->id, v) ? v : d->def;
}
/* set (or add) an id's value; false if full */
static inline bool ps_put(ps_settings *s, uint8_t id, int16_t v) {
  for (unsigned i = 0; i < s->count; i++) if (s->id[i] == id) { s->val[i] = v; return true; }
  if (s->count >= PS_MAX_V3 || !id) return false;
  s->id[s->count] = id; s->val[s->count] = v; s->count++;
  return true;
}

static inline void ps_encode(const ps_settings *s, uint8_t r[PS_REC]) {
  memset(r, 0, PS_REC);
  ps_put32(r, PS_MAGIC); ps_put32(r + 4, s->seq); ps_put32(r + 8, s->bank_crc);
  r[12] = PS_VERSION; r[13] = s->count;
  for (unsigned i = 0; i < s->count && i < PS_MAX_V3; i++) {
    uint16_t u = (uint16_t)s->val[i];
    r[16 + 3 * i] = s->id[i]; r[17 + 3 * i] = (uint8_t)u; r[18 + 3 * i] = (uint8_t)(u >> 8);
  }
  ps_put32(r + PS_REC - 4u, ps_crc(r, PS_REC - 4u));
}
static inline bool ps_decode(const uint8_t r[PS_REC], ps_settings *s) {
  const unsigned ver = r[12], width = ver == 3u ? 3u : 2u;
  if (ps_get32(r) != PS_MAGIC || (ver != 2u && ver != 3u) || r[14] || r[15] || r[13] > (ver == 3u ? PS_MAX_V3 : PS_MAX_PAIRS) ||
      ps_crc(r, PS_REC - 4u) != ps_get32(r + PS_REC - 4u)) return false;
  ps_settings t;
  memset(&t, 0, sizeof t);
  t.seq = ps_get32(r + 4); t.bank_crc = ps_get32(r + 8); t.count = r[13]; t.version = (uint8_t)ver;
  for (unsigned i = 0; i < t.count; i++) {
    t.id[i] = r[16 + width * i];
    t.val[i] = ver == 3u ? (int16_t)(uint16_t)(r[17 + 3 * i] | (r[18 + 3 * i] << 8)) : (int16_t)(int8_t)r[17 + 2 * i];
  }
  for (unsigned i = 16u + width * t.count; i < PS_REC - 4u; i++) if (r[i]) return false;
  if (!t.seq || t.seq == 0xFFFFFFFFu || !ps_valid_values(&t)) return false;
  *s = t;
  return true;
}
static inline bool ps_blank(const uint8_t *p, uint32_t n) {
  while (n--) if (*p++ != 0xFFu) return false;
  return true;
}

/* Newest valid record in the 8 KB area (any bank). Returns its index 0..127, or -1. */
static inline int ps_latest(const uint8_t *area, ps_settings *out) {
  int best = -1; ps_settings s, b;
  memset(&b, 0, sizeof b);
  for (unsigned i = 0; i < 2u * PS_PER_SECTOR; i++)
    if (ps_decode(area + i * PS_REC, &s) && (best < 0 || s.seq > b.seq)) { best = (int)i; b = s; }
  if (best >= 0 && out) *out = b;
  return best;
}
/* Settings for this bank, or false (none saved, or saved for other captures). */
static inline bool ps_load(const uint8_t *area, uint32_t bank_crc, ps_settings *out) {
  ps_settings s;
  if (ps_latest(area, &s) < 0 || s.bank_crc != bank_crc) return false;
  *out = s;
  return true;
}

/* Where the next save goes. erase = erase the sector at `off` first (never the sector holding
 * the newest valid record). seq = the sequence number the new record must carry. */
typedef struct { uint32_t off, seq; bool erase; } ps_plan;
static inline ps_plan ps_plan_save(const uint8_t *area) {
  ps_settings s; ps_plan p;
  int at = ps_latest(area, &s);
  unsigned cur = at < 0 ? 0u : (unsigned)at / PS_PER_SECTOR, first = at < 0 ? 0u : (unsigned)at % PS_PER_SECTOR + 1u;
  p.seq = at < 0 ? 1u : s.seq + 1u;
  for (unsigned i = first; i < PS_PER_SECTOR; i++) {                 /* blank slot after the newest */
    uint32_t off = cur * PS_SECTOR + i * PS_REC;
    if (ps_blank(area + off, PS_REC)) { p.off = off; p.erase = false; return p; }
  }
  unsigned other = at < 0 ? 1u : cur ^ 1u;                           /* full: start the other sector */
  if (at < 0 && !ps_blank(area, PS_SECTOR)) other = 0u;              /* nothing valid anywhere: reuse 0 */
  p.off = other * PS_SECTOR;
  p.erase = !ps_blank(area + p.off, PS_SECTOR);
  return p;
}

/* A flash backend: the pedal's NOR via the ROM driver, a RAM simulation for dry runs, or the
 * host tests' power-cut simulator. Offsets are within the 8 KB area. */
typedef struct {
  void *ctx;
  const uint8_t *area;                                               /* readable (XIP) view */
  bool (*erase)(void *ctx, uint32_t off);                            /* one 4 KB sector */
  bool (*program)(void *ctx, uint32_t off, const uint8_t *p, uint32_t n);
} ps_flash;

enum { PS_SAVE_OK = 0, PS_SAVE_VALUES, PS_SAVE_ERASE, PS_SAVE_PROGRAM, PS_SAVE_VERIFY };
/* Save `s` (seq is assigned here). Verified by reading back the newest valid record. */
static inline int ps_save(const ps_flash *f, ps_settings *s) {
  if (!ps_valid_values(s)) return PS_SAVE_VALUES;
  ps_plan p = ps_plan_save(f->area);
  s->seq = p.seq;
  uint8_t r[PS_REC];
  ps_encode(s, r);
  if (p.erase && (!f->erase(f->ctx, p.off) || !ps_blank(f->area + p.off, PS_SECTOR))) return PS_SAVE_ERASE;
  if (!f->program(f->ctx, p.off, r, PS_REC)) return PS_SAVE_PROGRAM;
  ps_settings back;
  if (ps_latest(f->area, &back) != (int)(p.off / PS_REC) || memcmp(f->area + p.off, r, PS_REC)) return PS_SAVE_VERIFY;
  return PS_SAVE_OK;
}
#endif
