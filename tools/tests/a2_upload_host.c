#include "a2_upload.h"
static a2_upload_store store;
static float buffers[3][A2_UPLOAD_FLOATS];
void reset_store(void) { a2_upload_init(&store,buffers); }
void begin_frame(int kind,unsigned now) { a2_upload_begin(&store,(uint8_t)kind,now); }
int feed_byte(int byte,unsigned now) { return a2_upload_feed(&store,(uint8_t)byte,now); }
int tick(unsigned now,int connected) { return a2_upload_tick(&store,now,connected); }
int commit(int slot) { return a2_upload_commit(&store,(unsigned)slot); }
int edit(int slot) { return a2_upload_edit(&store,(unsigned)slot); }
int remove_slot(int slot) { return a2_upload_remove(&store,(unsigned)slot); }
int valid(int slot) { return store.slots[slot].valid; }
unsigned crc(int slot) { return store.slots[slot].crc; }
float weight(int slot,int index) { return store.slots[slot].weights[index]; }
int balance(int slot) { return store.slots[slot].meta.balance; }
int flags(int slot) { return store.slots[slot].meta.flags; }
int buffers_distinct(void) {
 return store.slots[0].weights!=store.slots[1].weights && store.slots[0].weights!=store.staging && store.slots[1].weights!=store.staging;
}
