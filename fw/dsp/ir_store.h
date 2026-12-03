/* Cab IRs: payload format, USB upload store and the IR block of the flash bank (2026-12-02).
 * Pure C, host-testable (tools/tests/test_ir_store.py, ir_store_fuzz.c); Python twin: deskkit/ir_files.py.
 *
 * IR payload (the same bytes over USB and in flash), little-endian:
 *   magic "NIR1", channels u8 (1 mono, 2 stereo L/R), flags u8 = 0, taps u16 (1..1024),
 *   name[32] (printable ASCII, NUL-padded, ends at the first NUL), then channels x taps float32
 *   (channel 0 first), every value finite and |x| <= 8. Length = 40 + 4 * channels * taps.
 * USB: !U, then the slot character 'a' (amp A) or 'b' (amp B) instead of the capture slot digit,
 *   LE u32 length, LE CRC-32 of the payload; after READY exactly `length` bytes ("!" is data).
 *   Older firmware answers "slot" to 'a'/'b'. Commit with !sUaA / !sUbA, remove with !sUaX / !sUbX.
 *   A rejected or partial upload never touches the live IRs.
 * Flash: an IR block at offset 0x8000 of the capture bank region (flash 0x188000). The capture
 *   bank header (fw/dsp/a2_bank.h) is unchanged, so older firmware still loads the amps and
 *   ignores the block. Block header (32 B): magic "NIRB", version 1, count 0..2, bank_crc (bytes
 *   60..63 of the capture bank header it belongs to), entries_len, 2 zero words, CRC-32 of bytes
 *   0..27. Entries back to back: slot u8 (0 A, 1 B), 3 zero bytes, length u32, payload, CRC-32 of
 *   (slot .. payload). Validated completely before any IR changes. */
#ifndef TONEX_IR_STORE_H
#define TONEX_IR_STORE_H
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "a2_upload.h"
#include "ir_conv.h"

#define IR_MAGIC 0x3152494Eu            /* "NIR1" */
#define IR_HDR 40u
#define IR_MAX_CH 2u
#define IR_MAX_BYTES (IR_HDR + 4u * IR_MAX_CH * IRC_TAPS)
#define IR_SLOTS 2u
#define IR_BLOCK_MAGIC 0x4252494Eu      /* "NIRB" */
#define IR_BLOCK_OFFSET 0x8000u
#define IR_BLOCK_HDR 32u
#define IR_BLOCK_MAX (0xE000u - IR_BLOCK_OFFSET)   /* up to the pedal settings area */

typedef struct { uint8_t channels; uint16_t taps; char name[33]; } ir_info;
typedef struct { float h[IR_MAX_CH][IRC_TAPS]; ir_info info; uint32_t crc; bool valid; } ir_slot;
typedef struct {
  ir_slot slots[IR_SLOTS];
  uint8_t staging[IR_MAX_BYTES];
  bool staged_valid; uint8_t staged_slot; uint32_t staged_crc, staged_len;
  uint8_t phase, slot, header[8];
  uint32_t received, length, crc, expected_crc, started_ms, last_ms;
} ir_store;

static inline uint32_t ir_crc_buf(const uint8_t *p, uint32_t n) {
  uint32_t c = 0xffffffffu;
  while (n--) c = a2_crc_byte(c, *p++);
  return c ^ 0xffffffffu;
}
/* Check a payload; fills *info. */
static inline bool ir_parse(const uint8_t *p, uint32_t len, ir_info *info) {
  if (len < IR_HDR || a2_get_u32(p) != IR_MAGIC) return false;
  const unsigned ch = p[4], taps = (unsigned)p[6] | ((unsigned)p[7] << 8);
  if (ch < 1u || ch > IR_MAX_CH || p[5] || taps < 1u || taps > IRC_TAPS || len != IR_HDR + 4u * ch * taps) return false;
  memset(info, 0, sizeof *info);
  bool ended = false;
  for (unsigned i = 0; i < 32u; i++) {
    const uint8_t c = p[8 + i];
    if (!c) ended = true;
    else if (ended || c < 32u || c > 126u) return false;
    else info->name[i] = (char)c;
  }
  for (unsigned i = 0; i < ch * taps; i++) {
    uint32_t b = a2_get_u32(p + IR_HDR + 4u * i);
    if ((b & 0x7f800000u) == 0x7f800000u) return false;                 /* inf / NaN */
    float v; memcpy(&v, &b, 4);
    if (v > 8.0f || v < -8.0f) return false;
  }
  info->channels = (uint8_t)ch; info->taps = (uint16_t)taps;
  return true;
}
static inline void ir_store_init(ir_store *s) { memset(s, 0, sizeof *s); }

/* ---- USB upload (thread mode). The caller saw "!U" and the slot character. ---- */
static inline void ir_upload_begin(ir_store *s, unsigned slot, uint32_t now) {
  s->phase = 1; s->slot = (uint8_t)slot; s->received = 0; s->staged_valid = false;
  s->started_ms = s->last_ms = now;
}
static inline a2_rx_result ir_upload_abort(ir_store *s, a2_rx_result r) { s->phase = 0; s->staged_valid = false; return r; }
static inline a2_rx_result ir_upload_tick(ir_store *s, uint32_t now, bool connected) {
  if (!s->phase) return A2_RX_NONE;
  if (!connected) return ir_upload_abort(s, A2_RX_DISCONNECTED);
  if ((uint32_t)(now - s->last_ms) > 2000u || (uint32_t)(now - s->started_ms) > 10000u) return ir_upload_abort(s, A2_RX_TIMEOUT);
  return A2_RX_NONE;
}
static inline a2_rx_result ir_upload_feed(ir_store *s, uint8_t byte, uint32_t now) {
  s->last_ms = now;
  if (s->phase == 1) {
    s->header[s->received++] = byte;
    if (s->received < 8u) return A2_RX_NONE;
    s->length = a2_get_u32(s->header); s->expected_crc = a2_get_u32(s->header + 4);
    if (s->slot >= IR_SLOTS) return ir_upload_abort(s, A2_RX_SLOT);
    if (s->length < IR_HDR + 4u || s->length > IR_MAX_BYTES || s->length % 4u) return ir_upload_abort(s, A2_RX_LENGTH);
    s->received = 0; s->crc = 0xffffffffu; s->phase = 2;
    return A2_RX_READY;
  }
  if (s->phase != 2) return A2_RX_NONE;
  s->staging[s->received++] = byte; s->crc = a2_crc_byte(s->crc, byte);
  if (s->received < s->length) return A2_RX_NONE;
  s->crc ^= 0xffffffffu;
  if (s->crc != s->expected_crc) return ir_upload_abort(s, A2_RX_CRC);
  ir_info info;
  if (!ir_parse(s->staging, s->length, &info)) return ir_upload_abort(s, A2_RX_METADATA);
  s->staged_valid = true; s->staged_slot = s->slot; s->staged_crc = s->crc; s->staged_len = s->length;
  s->phase = 0;
  return A2_RX_OK;
}
/* Copy a checked payload into a slot (the caller makes sure the audio is not using it). */
static inline bool ir_load_slot(ir_slot *d, const uint8_t *p, uint32_t len, uint32_t crc) {
  ir_info info;
  if (!ir_parse(p, len, &info)) return false;
  memset(d->h, 0, sizeof d->h);
  for (unsigned c = 0; c < info.channels; c++)
    for (unsigned i = 0; i < info.taps; i++) { uint32_t b = a2_get_u32(p + IR_HDR + 4u * (c * info.taps + i)); memcpy(&d->h[c][i], &b, 4); }
  d->info = info; d->crc = crc; d->valid = true;
  return true;
}
static inline bool ir_upload_commit(ir_store *s, unsigned slot) {
  if (s->phase || !s->staged_valid || slot >= IR_SLOTS || slot != s->staged_slot) return false;
  if (!ir_load_slot(&s->slots[slot], s->staging, s->staged_len, s->staged_crc)) return false;
  s->staged_valid = false;
  return true;
}
static inline bool ir_remove(ir_store *s, unsigned slot) {
  if (s->phase || slot >= IR_SLOTS) return false;
  memset(&s->slots[slot], 0, sizeof s->slots[slot]);
  if (s->staged_slot == slot) s->staged_valid = false;
  return true;
}

/* ---- flash: the IR block. Returns the number of entries (0..2) or -1 if invalid / not ours. ---- */
typedef struct { uint8_t slot; uint32_t len, crc; const uint8_t *payload; } ir_block_entry;
enum { IR_BLOCK_OK = 0, IR_BLOCK_EMPTY, IR_BLOCK_HEADER, IR_BLOCK_BANK, IR_BLOCK_ENTRY };
static inline int ir_block_parse(const uint8_t *b, uint32_t bank_crc, ir_block_entry e[IR_SLOTS], unsigned *count) {
  *count = 0;
  if (a2_get_u32(b) == 0xffffffffu) return IR_BLOCK_EMPTY;
  if (a2_get_u32(b) != IR_BLOCK_MAGIC || a2_get_u32(b + 4) != 1u || ir_crc_buf(b, 28) != a2_get_u32(b + 28) ||
      a2_get_u32(b + 20) || a2_get_u32(b + 24)) return IR_BLOCK_HEADER;
  const uint32_t n = a2_get_u32(b + 8), total = a2_get_u32(b + 16);
  if (n > IR_SLOTS || total > IR_BLOCK_MAX - IR_BLOCK_HDR) return IR_BLOCK_HEADER;
  if (a2_get_u32(b + 12) != bank_crc) return IR_BLOCK_BANK;
  uint32_t off = IR_BLOCK_HDR; unsigned have = 0;
  for (unsigned k = 0; k < n; k++) {
    if (off + 12u > IR_BLOCK_HDR + total) return IR_BLOCK_ENTRY;
    const uint8_t *p = b + off;
    const uint32_t len = a2_get_u32(p + 4);
    if (p[0] >= IR_SLOTS || (have & (1u << p[0])) || p[1] || p[2] || p[3] || len > IR_MAX_BYTES ||
        off + 12u + len > IR_BLOCK_HDR + total) return IR_BLOCK_ENTRY;
    ir_info info;
    if (ir_crc_buf(p, 8u + len) != a2_get_u32(p + 8u + len) || !ir_parse(p + 8, len, &info)) return IR_BLOCK_ENTRY;
    have |= 1u << p[0];
    e[k].slot = p[0]; e[k].len = len; e[k].payload = p + 8; e[k].crc = ir_crc_buf(p + 8, len);
    off += 12u + len;
  }
  if (off != IR_BLOCK_HDR + total) return IR_BLOCK_ENTRY;
  *count = n;
  return IR_BLOCK_OK;
}
#endif
