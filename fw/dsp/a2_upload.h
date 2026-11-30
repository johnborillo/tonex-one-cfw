/* Runtime A2-Lite store/protocol, independent of USB/interrupts for host testing.
 * !U or !u followed by ASCII slot, LE u32 length, LE IEEE CRC32, then (after READY)
 * exactly length raw bytes. ! inside the frame is data. Three buffers: two live,
 * one staging. Commit flips pointers; rejected/partial frames never touch live data.
 * Metadata v1: version, presence flags, balance dB, reserved; name[32], SHA[32],
 * LE float32 loudness (72 bytes). Presence bits: name=1, SHA=2, loudness=4, balance=8.
 */
#ifndef TONEX_A2_UPLOAD_H
#define TONEX_A2_UPLOAD_H
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#define NAM_A2_SLOTS 2u
#define A2_UPLOAD_FLOATS 1871u
#define A2_UPLOAD_BYTES (A2_UPLOAD_FLOATS * 4u)
#define A2_META_BYTES 72u
typedef struct { uint8_t flags, balance; char name[33]; uint8_t sha[32]; int32_t loudness_milli; } a2_metadata;
typedef struct { float *weights; a2_metadata meta; uint32_t crc; bool valid; } a2_slot;
typedef struct {
  a2_slot slots[NAM_A2_SLOTS];
  float *staging;
  a2_metadata staged_meta, edit_meta;
  uint32_t staged_crc;
  bool initialized, staged_valid, edit_valid;
  uint8_t staged_slot, edit_slot;
  uint8_t phase, kind, slot, header[9], meta_bytes[A2_META_BYTES];
  uint32_t received, length, crc, expected_crc, started_ms, last_ms;
} a2_upload_store;
typedef enum { A2_RX_NONE, A2_RX_READY, A2_RX_OK, A2_RX_LENGTH, A2_RX_SLOT,
               A2_RX_CRC, A2_RX_NONFINITE, A2_RX_METADATA, A2_RX_TIMEOUT,
               A2_RX_DISCONNECTED, A2_RX_UNAVAILABLE } a2_rx_result;
static inline uint32_t a2_get_u32(const uint8_t *p) {
  return (uint32_t)p[0] | (uint32_t)p[1]<<8 | (uint32_t)p[2]<<16 | (uint32_t)p[3]<<24;
}
static inline uint32_t a2_crc_byte(uint32_t crc, uint8_t value) {
  crc ^= value;
  for (unsigned i=0;i<8;i++) crc=(crc>>1)^((crc&1u)?0xedb88320u:0u);
  return crc;
}
static inline void a2_upload_init(a2_upload_store *s, float buffers[3][A2_UPLOAD_FLOATS]) {
  memset(s,0,sizeof *s);
  for (unsigned i=0;i<NAM_A2_SLOTS;i++) s->slots[i].weights=buffers[i];
  s->staging=buffers[2]; s->initialized=true;
}
static inline void a2_upload_begin(a2_upload_store *s, uint8_t kind, uint32_t now) {
  s->phase=1; s->kind=kind; s->received=0; s->slot=255;
  s->started_ms=s->last_ms=now; s->edit_valid=false;
  if (kind=='U') { s->staged_valid=false; memset(&s->staged_meta,0,sizeof s->staged_meta); }
}
static inline a2_rx_result a2_upload_abort(a2_upload_store *s, a2_rx_result result) {
  s->phase=0;
  if (s->kind=='U') s->staged_valid=false;
  /* A bad metadata update must not allow committing weights without the requested metadata. */
  if (s->kind=='u') { s->edit_valid=false; s->staged_valid=false; }
  return result;
}
static inline a2_rx_result a2_upload_tick(a2_upload_store *s, uint32_t now, bool connected) {
  if (!s->phase) return A2_RX_NONE;
  if (!connected) return a2_upload_abort(s,A2_RX_DISCONNECTED);
  if ((uint32_t)(now-s->last_ms)>2000u || (uint32_t)(now-s->started_ms)>10000u)
    return a2_upload_abort(s,A2_RX_TIMEOUT);
  return A2_RX_NONE;
}
static inline bool a2_parse_metadata(const uint8_t *p, a2_metadata *m) {
  if (p[0]!=1 || (p[1]&~15u) || p[3] || ((p[1]&8u) && p[2]>15u)) return false;
  memset(m,0,sizeof *m); m->flags=p[1]; m->balance=(p[1]&8u)?p[2]:0;
  if (p[1]&1u) {
    bool ended=false;
    for (unsigned i=0;i<32;i++) {
      uint8_t c=p[4+i];
      if (!c) ended=true;
      else if (ended || c<32u || c>126u) return false;
      m->name[i]=(char)c;
    }
  }
  if (p[1]&2u) memcpy(m->sha,p+36,32);
  if (p[1]&4u) {
    uint32_t bits=a2_get_u32(p+68); float value;
    if ((bits&0x7f800000u)==0x7f800000u) return false;
    memcpy(&value,&bits,4);
    if (value < -200.0f || value > 100.0f) return false;
    m->loudness_milli=(int32_t)(value*1000.0f);
  }
  return true;
}
static inline a2_rx_result a2_upload_feed(a2_upload_store *s, uint8_t byte, uint32_t now) {
  s->last_ms=now;
  if (s->phase==1) {
    s->header[s->received++]=byte;
    if (s->received<9) return A2_RX_NONE;
    s->slot=(uint8_t)(s->header[0]-'0');
    if (s->slot>=NAM_A2_SLOTS) return a2_upload_abort(s,A2_RX_SLOT);
    if (!s->initialized) return a2_upload_abort(s,A2_RX_UNAVAILABLE);
    s->length=a2_get_u32(s->header+1); s->expected_crc=a2_get_u32(s->header+5);
    if (s->length!=(s->kind=='U'?A2_UPLOAD_BYTES:A2_META_BYTES)) return a2_upload_abort(s,A2_RX_LENGTH);
    s->received=0; s->crc=0xffffffffu; s->phase=2; return A2_RX_READY;
  }
  if (s->phase!=2) return A2_RX_NONE;
  uint8_t *dst=s->kind=='U'?(uint8_t *)s->staging:s->meta_bytes;
  dst[s->received++]=byte; s->crc=a2_crc_byte(s->crc,byte);
  if (s->received<s->length) return A2_RX_NONE;
  s->crc^=0xffffffffu;
  if (s->crc!=s->expected_crc) return a2_upload_abort(s,A2_RX_CRC);
  if (s->kind=='U') {
    for (unsigned i=0;i<A2_UPLOAD_FLOATS;i++)
      if ((a2_get_u32(dst+4*i)&0x7f800000u)==0x7f800000u) return a2_upload_abort(s,A2_RX_NONFINITE);
    s->staged_slot=s->slot; s->staged_crc=s->crc; s->staged_valid=true;
  } else {
    a2_metadata m;
    if (!a2_parse_metadata(dst,&m)) return a2_upload_abort(s,A2_RX_METADATA);
    if (s->staged_valid && s->staged_slot==s->slot) s->staged_meta=m;
    else { s->edit_meta=m; s->edit_slot=s->slot; s->edit_valid=true; }
  }
  s->phase=0; return A2_RX_OK;
}
static inline bool a2_upload_commit(a2_upload_store *s, unsigned slot) {
  if (s->phase || !s->staged_valid || slot>=NAM_A2_SLOTS || slot!=s->staged_slot) return false;
  float *old=s->slots[slot].weights;
  s->slots[slot].weights=s->staging; s->staging=old;
  s->slots[slot].meta=s->staged_meta; s->slots[slot].crc=s->staged_crc;
  s->slots[slot].valid=true; s->staged_valid=false; s->edit_valid=false; return true;
}
static inline bool a2_upload_edit(a2_upload_store *s,unsigned slot) {
  if (s->phase || !s->edit_valid || slot>=NAM_A2_SLOTS || slot!=s->edit_slot || !s->slots[slot].valid) return false;
  s->slots[slot].meta=s->edit_meta; s->edit_valid=false; return true;
}
static inline bool a2_upload_remove(a2_upload_store *s,unsigned slot) {
  if (s->phase || slot>=NAM_A2_SLOTS) return false;
  s->slots[slot].valid=false; s->slots[slot].crc=0;
  memset(&s->slots[slot].meta,0,sizeof s->slots[slot].meta);
  if (s->staged_slot==slot) s->staged_valid=false;
  if (s->edit_slot==slot) s->edit_valid=false;
  return true;
}
#endif
