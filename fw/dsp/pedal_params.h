/* Pedal parameter registry (2026-12-01): one ID per editable setting, so the desktop editor can set
 * any of them live (!#IIVV), read all back (!sPRM) and the pedal can save them as (id, value) pairs
 * (fw/dsp/pedal_settings.h v2). Values are int8: half-dB for levels/EQ, plain numbers otherwise.
 * IDs are stable forever: never renumber; retired IDs stay reserved. Python twin: deskkit/pedal_settings.py.
 *   0x01        mode (1 A, 2 B, 3 stereo)
 *   0x10-0x13   amp A: level (out), drive (in), bass, treble      (half-dB)
 *   0x18-0x1B   amp B: same
 *   0x20-0x3F   reserved for gate / compressor / reverb (not active yet) */
#ifndef TONEX_PEDAL_PARAMS_H
#define TONEX_PEDAL_PARAMS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum {
  PP_MODE = 0x01,
  PP_A_LEVEL = 0x10, PP_A_DRIVE = 0x11, PP_A_BASS = 0x12, PP_A_TREBLE = 0x13,
  PP_B_LEVEL = 0x18, PP_B_DRIVE = 0x19, PP_B_BASS = 0x1A, PP_B_TREBLE = 0x1B,
};
typedef struct { uint8_t id; int8_t min, max, def; const char *name; } pp_def;
static const pp_def pp_defs[] = {
  {PP_MODE, 1, 3, 3, "mode"},
  {PP_A_LEVEL, -48, 48, 0, "a_level"}, {PP_A_DRIVE, -48, 48, 0, "a_drive"}, {PP_A_BASS, -24, 24, 0, "a_bass"}, {PP_A_TREBLE, -24, 24, 0, "a_treble"},
  {PP_B_LEVEL, -48, 48, 0, "b_level"}, {PP_B_DRIVE, -48, 48, 0, "b_drive"}, {PP_B_BASS, -24, 24, 0, "b_bass"}, {PP_B_TREBLE, -24, 24, 0, "b_treble"},
};
#define PP_COUNT (sizeof pp_defs / sizeof pp_defs[0])
static inline const pp_def *pp_find(unsigned id) {
  for (size_t i = 0; i < PP_COUNT; i++) if (pp_defs[i].id == id) return &pp_defs[i];
  return NULL;
}
static inline bool pp_valid(unsigned id, int v) {
  const pp_def *d = pp_find(id);
  return d && v >= d->min && v <= d->max;
}
#endif
