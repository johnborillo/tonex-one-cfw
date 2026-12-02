/* USB runtime-slot integration. Included after the DSP thread helpers.
 * All receive/validation/prewarm runs in thread mode. ISR/PendSV never parse data.
 */
#ifndef TONEX_A2_RUNTIME_H
#define TONEX_A2_RUNTIME_H
static void dsp_upload_reply(a2_rx_result result) {
  if (result==A2_RX_NONE) return;
  static const char *const names[]={"none","ready","ok","length","slot","crc",
    "nonfinite","metadata","timeout","disconnected","unavailable"};
  char line[128];
  int n=snprintf(line,sizeof line,"UPLOAD slot=%u kind=%c %s crc=%08lx\r\n",
    (unsigned)g_a2_slots.slot,g_a2_slots.kind,names[result],(unsigned long)g_a2_slots.crc);
  eeprom_cdc_send(line,(uint32_t)n);
}
/* Cab IR uploads (fw/dsp/ir_store.h): "!Ua"/"!Ub" + 8-byte header (length, CRC) + NIR1 payload.
 * Amp uploads send a digit after the U, so the byte after U tells them apart. */
static void dsp_ir_reply(a2_rx_result result) {
  if (result==A2_RX_NONE) return;
  static const char *const names[]={"none","ready","ok","length","slot","crc",
    "nonfinite","metadata","timeout","disconnected","unavailable"};
  char line[96];
  int n=snprintf(line,sizeof line,"IRUPLOAD slot=%c %s crc=%08lx\r\n",
    (char)('a'+g_ir_store.slot),names[result],(unsigned long)g_ir_store.crc);
  eeprom_cdc_send(line,(uint32_t)n);
}
static uint8_t g_up_kind;                /* 'U'/'u' seen, waiting for the byte that says which upload */
static uint32_t g_up_kind_ms;
static void dsp_upload_poll(void) {
  const uint32_t now=tusb_time_millis_api();
  dsp_upload_reply(a2_upload_tick(&g_a2_slots,now,tud_cdc_connected()));
  dsp_ir_reply(ir_upload_tick(&g_ir_store,now,tud_cdc_connected()));
  if (g_up_kind && (uint32_t)(now-g_up_kind_ms)>2000u) g_up_kind=0;
}
/* Must run before main's ! command delimiter: payload/header bytes include !. */
static bool dsp_upload_byte(uint8_t c,int *armed,char *pend,int *wn) {
  const uint32_t now=tusb_time_millis_api();
  if (g_ir_store.phase) { dsp_ir_reply(ir_upload_feed(&g_ir_store,c,now)); return true; }
  if (g_a2_slots.phase) {
    dsp_upload_reply(a2_upload_feed(&g_a2_slots,c,now)); return true;
  }
  if (g_up_kind) {
    uint8_t kind=g_up_kind; g_up_kind=0;
    if (kind=='U' && (c=='a' || c=='b')) { ir_upload_begin(&g_ir_store,(unsigned)(c-'a'),now); return true; }
    a2_upload_begin(&g_a2_slots,kind,now);
    dsp_upload_reply(a2_upload_feed(&g_a2_slots,c,now)); return true;
  }
  if (*armed && !*pend && (c=='U' || c=='u')) {
    *armed=0; *pend=0; *wn=0;
    g_up_kind=c; g_up_kind_ms=now; return true;
  }
  return false;
}
static bool dsp_slot_active(unsigned slot) {
  return g_proc_nam==2 && (g_a2_stereo || g_a2_selected==slot);
}
static void dsp_slot_code_default(void) {
  /* Runtime weights: ITCM won for mono, DTCM won for stereo. !sXIT/DT can still
   * override this until the next model selection; !m/!r preserve the override. */
  g_a2_code_itcm = !g_a2_stereo && g_a2_itcm_fn != NULL;
}
static void dsp_slot_balance(void) {
  unsigned left=g_a2_stereo?0u:g_a2_selected, right=g_a2_stereo?1u:left;
  g_bal_l=g_a2_slots.slots[left].meta.balance;
  g_bal_r=g_a2_slots.slots[right].meta.balance;
}
static void dsp_slots_status(void) {
  for (unsigned slot=0;slot<NAM_A2_SLOTS;slot++) {
    const a2_slot *v=&g_a2_slots.slots[slot]; char sha[65], name[65],line[320];
    unsigned pos=0;
    for (unsigned j=0;j<32 && v->meta.name[j];j++) {
      char c=v->meta.name[j]; if (c=='"' || c=='\\') name[pos++]='\\'; name[pos++]=c;
    }
    name[pos]=0;
    for (unsigned j=0;j<32;j++) snprintf(sha+2*j,3,"%02x",v->meta.sha[j]);
    int n=snprintf(line,sizeof line,
      "A2SLOT {\"slot\":%u,\"valid\":%s,\"active\":%s,\"flags\":%u,\"name\":\"%s\",\"sha256\":\"%s\","
      "\"loudness_milli\":%ld,\"balance_db\":%u,\"crc32\":\"%08lx\"}\r\n",
      slot,v->valid?"true":"false",dsp_slot_active(slot)?"true":"false",(unsigned)v->meta.flags,
      name,(v->meta.flags&2u)?sha:"",(long)v->meta.loudness_milli,(unsigned)v->meta.balance,(unsigned long)v->crc);
    eeprom_cdc_send(line,(uint32_t)n);
  }
}
/* !sU0A = commit staged weights, !sU0X = remove, !sU0S = select mono,
 * !sU0E = commit metadata edit, !sULS = list. Existing !sA2M/S pairs slots 0/1. */
static void dsp_ir_status(void) {
  for (unsigned slot=0;slot<IR_SLOTS;slot++) {
    const ir_slot *v=&g_ir_store.slots[slot]; char name[67],line[200]; unsigned pos=0;
    for (unsigned j=0;j<32 && v->info.name[j];j++) {
      char c=v->info.name[j]; if (c=='"' || c=='\\') name[pos++]='\\'; name[pos++]=c;
    }
    name[pos]=0;
    int n=snprintf(line,sizeof line,
      "IRSLOT {\"slot\":\"%c\",\"valid\":%s,\"active\":%s,\"channels\":%u,\"taps\":%u,\"name\":\"%s\",\"crc32\":\"%08lx\"}\r\n",
      (char)('a'+slot),v->valid?"true":"false",
      (g_ir_ready && ((g_ir_playing>>slot)&1u))?"true":"false",
      (unsigned)v->info.channels,(unsigned)v->info.taps,name,(unsigned long)v->crc);
    eeprom_cdc_send(line,(uint32_t)n);
  }
}
/* !sUaA / !sUbA = commit the staged IR to A/B, !sUaX / !sUbX = remove it */
static void dsp_ir_command(unsigned slot,char action) {
  const char *error=NULL;
  if (action=='A') { if (!ir_upload_commit(&g_ir_store,slot)) error="not_staged"; }
  else if (action=='X') { if (!ir_remove(&g_ir_store,slot)) error="busy"; }
  else error="action";
  g_ir_key=0xFFFFFFFFu; dsp_ir_tick();        /* rebuild: the IR may be playing */
  if (g_slot_quiet) return;
  char line[64]; int n=snprintf(line,sizeof line,"IRSLOT slot=%c action=%c %s\r\n",(char)('a'+slot),action,error?error:"ok");
  eeprom_cdc_send(line,(uint32_t)n);
}
static void dsp_slot_command(char digit,char action) {
  if (digit=='L' && action=='S') { dsp_slots_status(); dsp_ir_status(); return; }
  if (digit=='a' || digit=='b') { dsp_ir_command((unsigned)(digit-'a'),action); return; }
  unsigned slot=(unsigned)(digit-'0'); const char *error=NULL;
  bool was_active=slot<NAM_A2_SLOTS && dsp_slot_active(slot);
  int old_model=g_proc_nam;
  if (!g_a2_ok) error="unavailable";
  else if (slot>=NAM_A2_SLOTS) error="slot";
  else if (action=='A') {
    if (!g_a2_slots.staged_valid || g_a2_slots.staged_slot!=slot) error="not_staged";
    else {
      if (was_active) { g_proc_nam=0; __DSB(); }
      if (!a2_upload_commit(&g_a2_slots,slot)) error="busy";
      else {
        nam_a2_models[slot].weights=g_a2_slots.slots[slot].weights;
        if (was_active) { dsp_slot_balance(); dsp_a2_restart(); }
      }
      if (was_active) { __DSB(); g_proc_nam=old_model; }
    }
  } else if (action=='X') {
    if (was_active) { g_proc_nam=0; g_a2_listen=0; __DSB(); }
    if (!a2_upload_remove(&g_a2_slots,slot)) error="busy";
    if (was_active) { g_a2_stereo=0; g_bal_l=g_bal_r=0; }
  } else if (action=='S') {
    if (!g_a2_slots.slots[slot].valid) error="empty";
    else {
      g_proc_nam=0; __DSB(); g_a2_stereo=0; g_a2_selected=slot;
      dsp_slot_code_default(); dsp_slot_balance(); dsp_a2_restart(); __DSB(); g_proc_nam=2;
    }
  } else if (action=='E') {
    if (!a2_upload_edit(&g_a2_slots,slot)) error="not_staged";
    else if (was_active) dsp_slot_balance();
  } else error="action";
  if (g_slot_quiet) return;
  char line[96]; int n=snprintf(line,sizeof line,"SLOT slot=%u action=%c %s\r\n",slot,action,error?error:"ok");
  eeprom_cdc_send(line,(uint32_t)n);
}
#endif
