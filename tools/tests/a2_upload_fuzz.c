/* Deterministic transaction fuzzing of the actual runtime store under ASan/UBSan.
 * Live buffers must be unchanged after every failed/incomplete transaction.
 * This is native receiver testing, not a pedal/audio benchmark. */
#include <assert.h>
#include <stdio.h>
#include "a2_upload.h"
static uint32_t rng=0x13579bdfu;
static uint32_t next(void) { rng=1664525u*rng+1013904223u; return rng; }
static void put32(uint8_t *p,uint32_t n) { for(unsigned i=0;i<4;i++) p[i]=(uint8_t)(n>>(8*i)); }
static uint32_t crc_of(const uint8_t *p,unsigned n) {
  uint32_t c=0xffffffffu;for(unsigned i=0;i<n;i++) c=a2_crc_byte(c,p[i]);return c^0xffffffffu;
}
int main(void) {
  float buffers[3][A2_UPLOAD_FLOATS]={0};a2_upload_store s;
  float before[2][A2_UPLOAD_FLOATS];a2_slot previous[2];uint8_t payload[A2_UPLOAD_BYTES],header[9];
  a2_upload_init(&s,buffers);
  unsigned committed=0,rejected=0;
  for(unsigned transaction=0;transaction<5000;transaction++) {
    unsigned slot=next()%2,kind=next()%7;
    for(unsigned j=0;j<2;j++) { previous[j]=s.slots[j];memcpy(before[j],s.slots[j].weights,sizeof before[j]); }
    for(unsigned j=0;j<A2_UPLOAD_FLOATS;j++) put32(payload+4*j,0x3f000000u|(next()&0x7fffffu));
    if(kind==2) put32(payload+4*(next()%A2_UPLOAD_FLOATS),0x7f800000u|(next()&0x7fffffu));
    header[0]=(uint8_t)('0'+slot);put32(header+1,kind==4?0xffffffffu:A2_UPLOAD_BYTES);
    put32(header+5,crc_of(payload,sizeof payload)^(kind==1?1u:0u));
    a2_upload_begin(&s,'U',100);a2_rx_result result=A2_RX_NONE;
    for(unsigned j=0;j<sizeof header;j++) result=a2_upload_feed(&s,header[j],101);
    if(kind==4) assert(result==A2_RX_LENGTH);
    else {
      assert(result==A2_RX_READY);
      unsigned n=(kind==3||kind==5)?next()%A2_UPLOAD_BYTES:A2_UPLOAD_BYTES;
      for(unsigned j=0;j<n;j++) result=a2_upload_feed(&s,payload[j],102);
      if(kind==3) { result=a2_upload_tick(&s,2200,true);assert(result==A2_RX_TIMEOUT); }
      if(kind==5) { result=a2_upload_tick(&s,103,false);assert(result==A2_RX_DISCONNECTED); }
    }
    if(kind==0||kind==6) {
      assert(result==A2_RX_OK);
      if(kind==6) {  /* optional balanced metadata attached to staged weights */
        uint8_t metadata[A2_META_BYTES]={1,8,0,0};metadata[2]=(uint8_t)(next()%16);
        header[0]=(uint8_t)('0'+slot);put32(header+1,sizeof metadata);put32(header+5,crc_of(metadata,sizeof metadata));
        a2_upload_begin(&s,'u',103);
        for(unsigned j=0;j<sizeof header;j++) result=a2_upload_feed(&s,header[j],104);
        assert(result==A2_RX_READY);
        for(unsigned j=0;j<sizeof metadata;j++) result=a2_upload_feed(&s,metadata[j],105);
        assert(result==A2_RX_OK);
      }
      assert(!a2_upload_commit(&s,1-slot)); /* wrong-slot commit cannot consume staging */
      assert(a2_upload_commit(&s,slot));committed++;
      assert(!memcmp(s.slots[slot].weights,payload,sizeof payload));
      assert(!memcmp(s.slots[1-slot].weights,before[1-slot],sizeof payload));
    } else {
      assert(!a2_upload_commit(&s,slot));rejected++;
      for(unsigned j=0;j<2;j++) {
        assert(!memcmp(s.slots[j].weights,before[j],sizeof payload));
        assert(s.slots[j].valid==previous[j].valid && s.slots[j].crc==previous[j].crc);
        assert(!memcmp(&s.slots[j].meta,&previous[j].meta,sizeof(a2_metadata)));
      }
    }
    assert(s.slots[0].weights!=s.slots[1].weights && s.staging!=s.slots[0].weights && s.staging!=s.slots[1].weights);
  }
  printf("5000 transactions passed: %u committed, %u rejected; live data intact after rejection\n",committed,rejected);
  return 0;
}
