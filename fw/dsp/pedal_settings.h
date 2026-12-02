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
 * How: an append-only log of records (v4: 256 bytes = one NOR page, 16 per sector; older 128-byte
 * v2/v3 records are still read). A save programs the next blank page (no erase). Only when the current sector is full is the OTHER sector erased and the
 * record written at its start. The sector holding the newest valid record is never erased, so
 * a power cut at any moment loses at most the save in progress. Each record carries the CRC
 * of the bank header it was made for; a record for another bank is ignored.
 *
 * Record v4 (256 B at a 256-aligned offset, little-endian; 2026-12-02, for the EQ's 16 values):
 *   magic "NPS2", seq u32 (1, 2, ...), bank_crc u32 (bytes 60..63 of the bank header),
 *   version u8 = 4, count u8 (0..78), 2 zero bytes, then count triples of (id u8 != 0, value i16)
 *   from the parameter registry (fw/dsp/pedal_params.h), zero padding, CRC-32 of bytes 0..251.
 * Still read: v3 (the same layout in 128 B: count 0..36, CRC of bytes 0..123) and v2 (128 B,
 *   pairs of id u8, value i8; per-amp dB values in half-dB: decode reports version 2 and the
 *   firmware converts (x5) when applying). Records are 128-aligned; a v4 never crosses a sector.
 *   Unknown ids are kept but ignored on apply; values are range-checked by the registry.
 *   Old (v3) firmware ignores v4 records: after a downgrade it starts from the defaults.
 * Freeze mode is deliberately not saved (every power-up starts with the knobs live).
 */
#ifndef TONEX_PEDAL_SETTINGS_H
#define TONEX_PEDAL_SETTINGS_H
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "pedal_params.h"

#define PS_MAGIC 0x3253504Eu          /* "NPS2" */
#define PS_VERSION 4u
#define PS_REC 256u               /* v4 record: one NOR page */
#define PS_SLOT 128u              /* v2/v3 record size; the log is scanned in 128-byte steps */
#define PS_MAX_PAIRS 54u          /* v2 capacity (read only) */
#define PS_MAX_V3 36u             /* v3 capacity (read only) */
#define PS_MAX_V4 78u
#define PS_MAX_ENTRIES 78u        /* the largest of the three */
#define PS_SECTOR 0x1000u
#define PS_PER_SECTOR (PS_SECTOR / PS_REC)
#define PS_SLOTS (PS_SECTOR / PS_SLOT)
#define PS_AREA (2u * PS_SECTOR)
#define PS_BANK_OFFSET 0xE000u        /* from the bank start: flash 0x18E000 */

typedef struct {
  uint32_t seq, bank_crc;
  uint8_t count, version;          /* version: as stored (2, 3 or 4); encode always writes 4 */
  uint8_t id[PS_MAX_ENTRIES];
  int16_t val[PS_MAX_ENTRIES];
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
  if (s->count > PS_MAX_ENTRIES) return false;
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
  if (s->count >= PS_MAX_V4 || !id) return false;
  s->id[s->count] = id; s->val[s->count] = v; s->count++;
  return true;
}

static inline void ps_encode(const ps_settings *s, uint8_t r[PS_REC]) {
  memset(r, 0, PS_REC);
  ps_put32(r, PS_MAGIC); ps_put32(r + 4, s->seq); ps_put32(r + 8, s->bank_crc);
  r[12] = PS_VERSION; r[13] = s->count;
  for (unsigned i = 0; i < s->count && i < PS_MAX_V4; i++) {
    uint16_t u = (uint16_t)s->val[i];
    r[16 + 3 * i] = s->id[i]; r[17 + 3 * i] = (uint8_t)u; r[18 + 3 * i] = (uint8_t)(u >> 8);
  }
  ps_put32(r + PS_REC - 4u, ps_crc(r, PS_REC - 4u));
}
/* Decode the record starting at r, with `room` readable bytes up to the end of its sector.
 * Returns its length (128 for v2/v3, 256 for v4), or 0 if r does not start a valid record. */
static inline unsigned ps_decode(const uint8_t *r, uint32_t room, ps_settings *s) {
  if (room < PS_SLOT || ps_get32(r) != PS_MAGIC) return 0;
  const unsigned ver = r[12], width = ver == 2u ? 2u : 3u, len = ver == 4u ? PS_REC : PS_SLOT;
  const unsigned max = ver == 2u ? PS_MAX_PAIRS : ver == 3u ? PS_MAX_V3 : PS_MAX_V4;
  if (ver < 2u || ver > 4u || len > room || r[14] || r[15] || r[13] > max ||
      ps_crc(r, len - 4u) != ps_get32(r + len - 4u)) return 0;
  ps_settings t;
  memset(&t, 0, sizeof t);
  t.seq = ps_get32(r + 4); t.bank_crc = ps_get32(r + 8); t.count = r[13]; t.version = (uint8_t)ver;
  for (unsigned i = 0; i < t.count; i++) {
    t.id[i] = r[16 + width * i];
    t.val[i] = width == 3u ? (int16_t)(uint16_t)(r[17 + 3 * i] | (r[18 + 3 * i] << 8)) : (int16_t)(int8_t)r[17 + 2 * i];
  }
  for (unsigned i = 16u + width * t.count; i < len - 4u; i++) if (r[i]) return 0;
  if (!t.seq || t.seq == 0xFFFFFFFFu || !ps_valid_values(&t)) return 0;
  *s = t;
  return len;
}
static inline bool ps_blank(const uint8_t *p, uint32_t n) {
  while (n--) if (*p++ != 0xFFu) return false;
  return true;
}

/* Newest valid record in the 8 KB area (any bank). Returns its offset / 128 (0..63), or -1;
 * *len_out (if given) = its length. A v4 record is only read at a 256-aligned offset. */
static inline int ps_latest_len(const uint8_t *area, ps_settings *out, unsigned *len_out) {
  int best = -1; unsigned blen = 0; ps_settings s, b;
  memset(&b, 0, sizeof b);
  for (unsigned i = 0; i < 2u * PS_SLOTS; i++) {
    uint32_t off = i * PS_SLOT, room = PS_SECTOR - off % PS_SECTOR;
    if (off % PS_REC && area[off + 12] == 4u) continue;            /* misaligned v4: never written there */
    unsigned len = ps_decode(area + off, room, &s);
    if (len && (best < 0 || s.seq > b.seq)) { best = (int)i; b = s; blen = len; }
  }
  if (best >= 0 && out) *out = b;
  if (len_out) *len_out = blen;
  return best;
}
static inline int ps_latest(const uint8_t *area, ps_settings *out) { return ps_latest_len(area, out, NULL); }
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
  ps_settings s; ps_plan p; unsigned len = 0;
  int at = ps_latest_len(area, &s, &len);
  uint32_t end = at < 0 ? 0u : (uint32_t)at * PS_SLOT + len;        /* first byte after the newest */
  unsigned cur = at < 0 ? 0u : (unsigned)at / PS_SLOTS;
  p.seq = at < 0 ? 1u : s.seq + 1u;
  for (uint32_t off = (end + PS_REC - 1u) / PS_REC * PS_REC; off + PS_REC <= (cur + 1u) * PS_SECTOR; off += PS_REC)
    if (ps_blank(area + off, PS_REC)) { p.off = off; p.erase = false; return p; }   /* blank page after the newest */
  unsigned other = at < 0 ? 0u : cur ^ 1u;                           /* full: start the other sector */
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
  if (ps_latest(f->area, &back) != (int)(p.off / PS_SLOT) || memcmp(f->area + p.off, r, PS_REC)) return PS_SAVE_VERIFY;
  return PS_SAVE_OK;
}
#endif
