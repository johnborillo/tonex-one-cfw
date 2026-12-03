/* Host harness for fw/dsp/ir_store.h (tools/tests/test_ir_store.py). */
#include "ir_store.h"
static ir_store S;
static ir_block_entry E[IR_SLOTS];
void st_init(void) { ir_store_init(&S); }
int st_parse(const uint8_t *p, uint32_t len) { ir_info i; return ir_parse(p, len, &i) ? (int)(i.channels * 10000u + i.taps) : -1; }
void st_begin(unsigned slot) { ir_upload_begin(&S, slot, 100); }
int st_feed(const uint8_t *p, uint32_t n) { int r = A2_RX_NONE; for (uint32_t i = 0; i < n; i++) { r = ir_upload_feed(&S, p[i], 101); if (r != A2_RX_NONE && i + 1 < n) return 100 + r; } return r; }
int st_tick(uint32_t now, int connected) { return ir_upload_tick(&S, now, connected != 0); }
int st_commit(unsigned slot) { return ir_upload_commit(&S, slot); }
int st_remove(unsigned slot) { return ir_remove(&S, slot); }
int st_valid(unsigned slot) { return S.slots[slot].valid; }
unsigned st_crc(unsigned slot) { return S.slots[slot].crc; }
int st_shape(unsigned slot) { return S.slots[slot].info.channels * 10000 + S.slots[slot].info.taps; }
float st_tap(unsigned slot, unsigned ch, unsigned i) { return S.slots[slot].h[ch][i]; }
const char *st_name(unsigned slot) { return S.slots[slot].info.name; }
int blk_parse(const uint8_t *b, uint32_t bank_crc) {
  unsigned n; int r = ir_block_parse(b, bank_crc, E, &n);
  return r == IR_BLOCK_OK ? (int)n : -r;
}
int blk_slot(unsigned k) { return E[k].slot; }
unsigned blk_crc(unsigned k) { return E[k].crc; }
/* load each parsed entry into the store like the firmware */
int blk_load(const uint8_t *b, uint32_t bank_crc) {
  unsigned n; if (ir_block_parse(b, bank_crc, E, &n) != IR_BLOCK_OK) return -1;
  for (unsigned k = 0; k < n; k++) if (!ir_load_slot(&S.slots[E[k].slot], E[k].payload, E[k].len, E[k].crc)) return -2;
  return (int)n;
}
