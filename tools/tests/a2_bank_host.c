#include "a2_bank.h"
static a2_upload_store store;
static float buffers[3][A2_UPLOAD_FLOATS];
static a2_bank_info info;
static a2_bank_entry entries[NAM_A2_SLOTS];
int parse(const unsigned char *bank) { return a2_bank_parse(bank, &info, entries); }
unsigned info_count(void) { return info.count; }
unsigned info_mode(void) { return info.mode; }
int info_output(void) { return info.output_hd; }
int info_trim(void) { return info.trim_hd; }
int entry_slot(int k) { return entries[k].slot; }
int entry_in(int k) { return entries[k].in_hd; }
int entry_out(int k) { return entries[k].out_hd; }
/* stage + commit every parsed entry the way the firmware does */
int load_all(void) {
  a2_upload_init(&store, buffers);
  for (unsigned k = 0; k < info.count; k++) {
    if (!a2_bank_stage(&store, &entries[k])) return -1;
    if (!a2_upload_commit(&store, entries[k].slot)) return -2;
  }
  return 0;
}
int slot_valid(int s) { return store.slots[s].valid; }
float slot_weight(int s, int i) { return store.slots[s].weights[i]; }
unsigned slot_crc(int s) { return store.slots[s].crc; }
int slot_balance(int s) { return store.slots[s].meta.balance; }
