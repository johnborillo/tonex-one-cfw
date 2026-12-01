#include "pedal_controls.h"
float volume_db(unsigned raw) { return pc_volume_db(raw); }
int center_hd(unsigned raw, int range) { return pc_center_hd(raw, range); }
int knob_accept(unsigned *held, unsigned raw) { uint32_t h = *held; bool r = pc_knob_accept(&h, raw); *held = h; return r; }
static pc_footswitch fs;
void fs_init(int pressed, unsigned now) { pc_fs_init(&fs, pressed, now); }
int fs_step(int pressed, int alt, unsigned now) { return pc_fs_step(&fs, pressed, alt, now); }
unsigned next_mode(unsigned cur, int a, int b) { return pc_next_mode(cur, a, b); }
/* magnitude response of the EQ at f (Hz), by running a sine through it */
float eq_gain_db(float bass_db, float treble_db, float f) {
  pc_eq e; pc_bq_state st[2] = {{0, 0}, {0, 0}};
  pc_shelf(&e.bass, false, PC_BASS_HZ, bass_db, 48000.0f);
  pc_shelf(&e.treble, true, PC_TREBLE_HZ, treble_db, 48000.0f);
  float buf[32], in[32]; double so = 0, si = 0; unsigned n = 0;
  for (unsigned blk = 0; blk < 3000; blk++) {
    for (unsigned k = 0; k < 32; k++, n++) in[k] = buf[k] = sinf(6.28318530718f * f * (float)n / 48000.0f);
    pc_eq_block(&e, st, buf, 32);
    if (blk > 1000) for (unsigned k = 0; k < 32; k++) { so += (double)buf[k] * buf[k]; si += (double)in[k] * in[k]; }
  }
  return (float)(10.0 * log10(so / si));
}

unsigned next_layer(unsigned layer, unsigned mode) { return pc_next_layer(layer, mode); }
static pc_pickup pk;
void pick_arm(void) { pc_pickup_arm(&pk); }
int pick_step(float knob, float cur) { return pc_pickup_step(&pk, knob, cur, 0.5f); }
static pc_altbtn ab;
void alt_init(int pressed, unsigned now) { pc_alt_init(&ab, pressed, now); }
int alt_step(int pressed, int fs, unsigned now) { return pc_alt_step(&ab, pressed, fs, now); }
/* returns packed rgb of LED i */
unsigned led(unsigned i, unsigned mode, int bypass, unsigned layer, unsigned hold, unsigned now) {
  pc_rgb o[4]; pc_led_frame(o, mode, bypass, layer, hold, now);
  return ((unsigned)o[i].r << 16) | ((unsigned)o[i].g << 8) | o[i].b;
}
int alt_event(int pressed, int fs, unsigned now) { return pc_alt_event(&ab, pressed, fs, now); }
int freeze_moved(unsigned *ref, unsigned raw) { uint32_t r = *ref; bool m = pc_freeze_moved(&r, raw); *ref = r; return m; }
static pc_flash fl;
void flash_start(unsigned kind, unsigned now) { pc_flash_start(&fl, kind, now); }
int flash_kind(void) { return fl.kind; }
/* LED i after the base frame and the flash overlay */
unsigned led_fl(unsigned i, unsigned mode, int bypass, unsigned now) {
  pc_rgb o[4]; pc_led_frame(o, mode, bypass, 0, 0, now); pc_flash_apply(&fl, o, mode, now);
  return ((unsigned)o[i].r << 16) | ((unsigned)o[i].g << 8) | o[i].b;
}
unsigned fs_hold_fired(void) { return fs.hold_fired; }
