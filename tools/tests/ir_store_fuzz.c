/* Deterministic transaction fuzzing of the IR upload store (run under ASan/UBSan by
 * test_ir_store.py): live IRs must be unchanged after every failed or incomplete upload. */
#include <assert.h>
#include <stdio.h>
#include "ir_store.h"
static uint32_t rng = 0x2468ace1u;
static uint32_t next(void) { rng = 1664525u * rng + 1013904223u; return rng; }
static void put32(uint8_t *p, uint32_t n) { for (unsigned i = 0; i < 4; i++) p[i] = (uint8_t)(n >> (8 * i)); }
static ir_store s;
static ir_slot before[IR_SLOTS];
static uint8_t payload[IR_MAX_BYTES + 64];
int main(void) {
  ir_store_init(&s);
  unsigned committed = 0, rejected = 0;
  for (unsigned t = 0; t < 3000; t++) {
    const unsigned slot = next() % 2u, kind = next() % 9u, ch = 1u + next() % 2u, taps = 1u + next() % IRC_TAPS;
    uint32_t len = IR_HDR + 4u * ch * taps;
    memcpy(before, s.slots, sizeof before);
    put32(payload, IR_MAGIC); payload[4] = (uint8_t)ch; payload[5] = 0; payload[6] = (uint8_t)taps; payload[7] = (uint8_t)(taps >> 8);
    memset(payload + 8, 0, 32); memcpy(payload + 8, "cab", 3);
    for (unsigned i = 0; i < ch * taps; i++) put32(payload + IR_HDR + 4u * i, 0x3e000000u | (next() & 0x7fffffu) | (next() & 0x80000000u));
    if (kind == 2) put32(payload + IR_HDR + 4u * (next() % (ch * taps)), 0x7fc00000u);           /* NaN */
    if (kind == 3) put32(payload + IR_HDR + 4u * (next() % (ch * taps)), 0x41100000u);           /* 9.0: too big */
    if (kind == 4) payload[4] = 3;                                                                 /* 3 channels */
    if (kind == 5) payload[8 + next() % 32u] = 0x07;                                               /* bad name */
    uint32_t crc = ir_crc_buf(payload, len) ^ (kind == 1 ? 1u : 0u);
    uint8_t header[8]; put32(header, kind == 6 ? IR_MAX_BYTES + 4u : len); put32(header + 4, crc);
    ir_upload_begin(&s, slot, 100);
    a2_rx_result r = A2_RX_NONE;
    for (unsigned i = 0; i < 8; i++) r = ir_upload_feed(&s, header[i], 101);
    if (kind == 6) assert(r == A2_RX_LENGTH);
    else {
      assert(r == A2_RX_READY);
      uint32_t n = kind == 7 ? next() % len : len;
      for (uint32_t i = 0; i < n; i++) r = ir_upload_feed(&s, payload[i], 102);
      if (kind == 7) { r = ir_upload_tick(&s, 2300, true); assert(r == A2_RX_TIMEOUT); }
    }
    if (kind == 0 || kind == 8) {
      assert(r == A2_RX_OK);
      assert(!ir_upload_commit(&s, 1u - slot));
      assert(ir_upload_commit(&s, slot)); committed++;
      assert(s.slots[slot].valid && s.slots[slot].info.channels == ch && s.slots[slot].info.taps == taps);
      assert(!memcmp(&s.slots[1u - slot], &before[1u - slot], sizeof before[0]));
      assert(!ir_upload_commit(&s, slot));                                                        /* staging consumed */
    } else {
      assert(r != A2_RX_OK || kind == 0);
      assert(!ir_upload_commit(&s, slot)); rejected++;
      assert(!memcmp(s.slots, before, sizeof before));
    }
  }
  printf("3000 IR transactions: %u committed, %u rejected; live IRs intact after rejection\n", committed, rejected);
  return 0;
}
