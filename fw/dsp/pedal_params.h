/* Pedal parameter registry (2026-12-01): one ID per editable setting, so the desktop editor can set
 * any of them live (!#IIVVVV), read all back (!sPRM) and the pedal can save them as (id, value) pairs
 * (fw/dsp/pedal_settings.h v3). Values are int16: 0.1 dB for the per-amp settings, plain numbers otherwise.
 * IDs are stable forever: never renumber; retired IDs stay reserved. Python twin: deskkit/pedal_settings.py.
 *   0x01        mode (1 A, 2 B, 3 stereo)
 *   0x02        bypass (0/1, the pedal's ALT + tap bypass)
 *   0x10-0x13   amp A: level (out), drive (in), bass, treble      (0.1 dB; were half-dB in settings v2)
 *   0x18-0x1B   amp B: same
 *   0x20-0x22   gate: on (0/1), threshold (dBFS), range (dB)
 *   0x28-0x2B   compressor: on, threshold (dBFS), ratio (x:1), makeup (dB)
 *   0x30-0x34   reverb: on, mix (wet level dB), decay (0.1 s), tone (kHz, 20 = bright), pre-delay (ms)
 *   0x35        reserved: reverb type (was 0 hall, 1 spring; the spring was removed 2026-12-02).
 *               Range 0..0, so a saved 1 restores the default (hall) and the rest of the record loads.
 *               Not reported in !sPRM and not saved. */
#ifndef TONEX_PEDAL_PARAMS_H
#define TONEX_PEDAL_PARAMS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum {
  PP_MODE = 0x01, PP_BYPASS = 0x02,
  PP_A_LEVEL = 0x10, PP_A_DRIVE = 0x11, PP_A_BASS = 0x12, PP_A_TREBLE = 0x13,
  PP_B_LEVEL = 0x18, PP_B_DRIVE = 0x19, PP_B_BASS = 0x1A, PP_B_TREBLE = 0x1B,
  PP_GATE_ON = 0x20, PP_GATE_THR = 0x21, PP_GATE_RANGE = 0x22,
  PP_COMP_ON = 0x28, PP_COMP_THR = 0x29, PP_COMP_RATIO = 0x2A, PP_COMP_MAKEUP = 0x2B,
  PP_REV_ON = 0x30, PP_REV_MIX = 0x31, PP_REV_DECAY = 0x32, PP_REV_TONE = 0x33, PP_REV_PRE = 0x34, PP_REV_TYPE = 0x35,
  PP_REV_MOD = 0x36, PP_REV_MOD_RATE = 0x37, PP_REV_LOW = 0x38,
};
typedef struct { uint8_t id; int16_t min, max, def; const char *name; } pp_def;
static const pp_def pp_defs[] = {
  {PP_MODE, 1, 3, 3, "mode"}, {PP_BYPASS, 0, 1, 0, "bypass"},
  {PP_A_LEVEL, -240, 240, 0, "a_level"}, {PP_A_DRIVE, -240, 240, 0, "a_drive"}, {PP_A_BASS, -120, 120, 0, "a_bass"}, {PP_A_TREBLE, -120, 120, 0, "a_treble"},
  {PP_B_LEVEL, -240, 240, 0, "b_level"}, {PP_B_DRIVE, -240, 240, 0, "b_drive"}, {PP_B_BASS, -120, 120, 0, "b_bass"}, {PP_B_TREBLE, -120, 120, 0, "b_treble"},
  {PP_GATE_ON, 0, 1, 0, "gate_on"}, {PP_GATE_THR, -90, -20, -60, "gate_threshold"}, {PP_GATE_RANGE, -80, -6, -40, "gate_range"},
  {PP_COMP_ON, 0, 1, 0, "comp_on"}, {PP_COMP_THR, -60, 0, -24, "comp_threshold"}, {PP_COMP_RATIO, 1, 20, 4, "comp_ratio"},
  {PP_COMP_MAKEUP, 0, 24, 0, "comp_makeup"},
  {PP_REV_ON, 0, 1, 0, "rev_on"}, {PP_REV_MIX, -40, 0, -12, "rev_mix"}, {PP_REV_DECAY, 2, 100, 18, "rev_decay"},
  {PP_REV_MOD, 0, 100, 30, "rev_mod"}, {PP_REV_MOD_RATE, 1, 30, 10, "rev_mod_rate"}, {PP_REV_LOW, 5, 20, 10, "rev_low"},
  {PP_REV_TONE, 1, 20, 6, "rev_tone"}, {PP_REV_PRE, 0, 39, 10, "rev_predelay"}, {PP_REV_TYPE, 0, 0, 0, "rev_type"},
};
#define PP_COUNT (sizeof pp_defs / sizeof pp_defs[0])
static inline const pp_def *pp_find(unsigned id) {
  for (size_t i = 0; i < PP_COUNT; i++) if (pp_defs[i].id == id) return &pp_defs[i];
  return NULL;
}
/* settings v2 stored the per-amp values in half-dB: their v3 value is 5x */
static inline bool pp_is_amp_db(unsigned id) { return (id >= 0x10u && id <= 0x13u) || (id >= 0x18u && id <= 0x1Bu); }
static inline bool pp_valid(unsigned id, int v) {
  const pp_def *d = pp_find(id);
  return d && v >= d->min && v <= d->max;
}
#endif
