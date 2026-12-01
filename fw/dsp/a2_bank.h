/* Capture bank stored in flash (0x180000, outside IK's ranges and outside BEE: verified
 * 2026-11-30 by XIP peeks after a flash boot). Pure C, host-testable; the Python twin is
 * deskkit/capture_bank.py. Loaded at power-up in pedal mode so the pedal starts with the
 * user's amps; anything invalid -> the bank is ignored (clean signal, as without a bank).
 *
 * Header (64 B, little-endian): magic "NCB1", version 1, header_len 64, entry_len 7568,
 *   count 0..2, mode (0 none, 1 A, 2 B, 3 stereo), output_hd (int32 half-dB, -80..+12),
 *   trim_hd (int32 half-dB, -48..+48), 7 reserved zero words, header CRC-32 (bytes 0..59).
 * Entry (7568 B): slot u8, flags u8 (0), in_hd i8, out_hd i8 (-48..+48), metadata[72]
 *   (A2 upload metadata v1), weights[7484] (exactly the USB upload payload), weights CRC-32,
 *   entry CRC-32 (bytes 0..7563).
 */
#ifndef TONEX_A2_BANK_H
#define TONEX_A2_BANK_H
#include "a2_upload.h"

#define A2_BANK_MAGIC 0x3142434Eu
#define A2_BANK_HDR 64u
#define A2_BANK_ENTRY (4u + A2_META_BYTES + A2_UPLOAD_BYTES + 8u)
#define A2_BANK_REGION 0x10000u
enum { A2_BANK_OK = 0, A2_BANK_EMPTY, A2_BANK_HEADER, A2_BANK_ENTRY_BAD, A2_BANK_MODE };

typedef struct { uint32_t count, mode; int32_t output_hd, trim_hd; } a2_bank_info;
typedef struct { uint8_t slot; int8_t in_hd, out_hd; const uint8_t *meta, *weights; uint32_t crc; } a2_bank_entry;

static inline uint32_t a2_crc_buf(const uint8_t *p, uint32_t n) {
  uint32_t crc = 0xffffffffu;
  while (n--) crc = a2_crc_byte(crc, *p++);
  return crc ^ 0xffffffffu;
}

/* Validate everything before the caller touches any slot. Returns A2_BANK_*. */
static inline int a2_bank_parse(const uint8_t *b, a2_bank_info *info, a2_bank_entry e[NAM_A2_SLOTS]) {
  if (a2_get_u32(b) == 0xffffffffu) return A2_BANK_EMPTY;                  /* erased flash */
  if (a2_get_u32(b) != A2_BANK_MAGIC || a2_get_u32(b + 4) != 1u || a2_get_u32(b + 8) != A2_BANK_HDR ||
      a2_get_u32(b + 12) != A2_BANK_ENTRY || a2_crc_buf(b, 60) != a2_get_u32(b + 60)) return A2_BANK_HEADER;
  for (unsigned i = 32; i < 60; i += 4) if (a2_get_u32(b + i)) return A2_BANK_HEADER;
  info->count = a2_get_u32(b + 16); info->mode = a2_get_u32(b + 20);
  info->output_hd = (int32_t)a2_get_u32(b + 24); info->trim_hd = (int32_t)a2_get_u32(b + 28);
  if (info->count > NAM_A2_SLOTS || info->mode > 3u || info->output_hd < -80 || info->output_hd > 12 ||
      info->trim_hd < -48 || info->trim_hd > 48) return A2_BANK_HEADER;
  unsigned have = 0;
  for (unsigned k = 0; k < info->count; k++) {
    const uint8_t *p = b + A2_BANK_HDR + k * A2_BANK_ENTRY;
    a2_metadata m;
    int8_t in = (int8_t)p[2], out = (int8_t)p[3];
    if (p[0] >= NAM_A2_SLOTS || (have & (1u << p[0])) || p[1] || in < -48 || in > 48 || out < -48 || out > 48)
      return A2_BANK_ENTRY_BAD;
    if (a2_crc_buf(p, A2_BANK_ENTRY - 4u) != a2_get_u32(p + A2_BANK_ENTRY - 4u)) return A2_BANK_ENTRY_BAD;
    const uint8_t *w = p + 4u + A2_META_BYTES;
    uint32_t wcrc = a2_get_u32(w + A2_UPLOAD_BYTES);
    if (a2_crc_buf(w, A2_UPLOAD_BYTES) != wcrc || !a2_parse_metadata(p + 4, &m)) return A2_BANK_ENTRY_BAD;
    for (unsigned i = 0; i < A2_UPLOAD_FLOATS; i++)
      if ((a2_get_u32(w + 4u * i) & 0x7f800000u) == 0x7f800000u) return A2_BANK_ENTRY_BAD;
    have |= 1u << p[0];
    e[k].slot = p[0]; e[k].in_hd = in; e[k].out_hd = out; e[k].meta = p + 4; e[k].weights = w; e[k].crc = wcrc;
  }
  static const unsigned need[4] = {0u, 1u, 2u, 3u};
  if ((have & need[info->mode]) != need[info->mode]) return A2_BANK_MODE;
  return A2_BANK_OK;
}

/* Stage one validated entry exactly like a finished USB upload (then commit with !sUnA logic). */
static inline bool a2_bank_stage(a2_upload_store *s, const a2_bank_entry *e) {
  if (!s->initialized || s->phase) return false;
  a2_metadata m;
  if (!a2_parse_metadata(e->meta, &m)) return false;
  memcpy(s->staging, e->weights, A2_UPLOAD_BYTES);
  s->staged_meta = m; s->staged_slot = e->slot; s->staged_crc = e->crc; s->staged_valid = true;
  return true;
}
#endif
