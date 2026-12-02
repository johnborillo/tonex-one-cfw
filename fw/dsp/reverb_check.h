/* Repeatable hall diagnostic shared by host and the pedal's !sVRV command.
 * Fixed integer input, mod 50%, rate 1x, low decay 1.5x; output CRC covers both channels.
 * Call only with exclusive ownership of the supplied reverb state. No hardware or flash access. */
#ifndef TONEX_REVERB_CHECK_H
#define TONEX_REVERB_CHECK_H
#include "reverb.h"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif
#define RV_CHECK_FRAMES 24000u
static inline uint32_t rv_check(rv_state *s) {
  rv_params p;
  rv_set_hall(&p, 2.5f, 6000.0f, -8.0f, 15.0f, 48000.0f, 50.0f, 1.0f, 1.5f);
  rv_reset(s);
  uint32_t rng = 5u, crc = 0xffffffffu;
  float l[32], r[32];
  for (unsigned k = 0; k < RV_CHECK_FRAMES; k += 32) {
    for (unsigned j = 0; j < 32; j++) {
      rng = rng * 1664525u + 1013904223u;
      l[j] = k < 8000u ? ((float)(rng >> 8) - 0x1p23f) * 0x1p-24f : 0.0f;
      rng = rng * 1664525u + 1013904223u;
      r[j] = k < 8000u ? ((float)(rng >> 8) - 0x1p23f) * 0x1p-24f : 0.0f;
    }
    rv_process(&p, s, l, r, 32);
    for (unsigned j = 0; j < 32; j++) {
      uint32_t bits[2]; memcpy(&bits[0], &l[j], 4); memcpy(&bits[1], &r[j], 4);
      for (unsigned ch = 0; ch < 2; ch++) {
        uint32_t word = bits[ch];
        for (unsigned b = 0; b < 4; b++) {
          crc ^= word & 255u; word >>= 8;
          for (unsigned bit = 0; bit < 8; bit++) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
        }
      }
    }
  }
  return crc ^ 0xffffffffu;
}
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC pop_options
#endif
#endif
