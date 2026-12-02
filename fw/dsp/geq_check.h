/* Repeatable EQ diagnostic shared by the host (tools/tests/test_geq.py) and the pedal's !sVEQ:
 * every stage on (low cut 80 Hz, 10 bands, high cut 6.5 kHz), two channels, fixed integer input;
 * the CRC covers both outputs. Own parameters and states: never touches the live EQ. */
#ifndef TONEX_GEQ_CHECK_H
#define TONEX_GEQ_CHECK_H
#include "geq.h"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif
#define GEQ_CHECK_FRAMES 24000u
static inline uint32_t geq_check(void) {
  static const int16_t g[GEQ_BANDS] = {35, -60, 120, -120, 77, -5, 90, -110, 60, 120};
  geq_params p; geq_state sl, sr;
  geq_set(&p, g, true, 80.0f, true, 6500.0f, 48000.0f);
  geq_reset(&sl); geq_reset(&sr);
  uint32_t rng = 7u, crc = 0xffffffffu;
  float l[32], r[32];
  for (unsigned k = 0; k < GEQ_CHECK_FRAMES; k += 32) {
    for (unsigned j = 0; j < 32; j++) {
      rng = rng * 1664525u + 1013904223u;
      l[j] = k < 16000u ? ((float)(rng >> 8) - 0x1p23f) * 0x1p-24f : 0.0f;
      rng = rng * 1664525u + 1013904223u;
      r[j] = k < 16000u ? ((float)(rng >> 8) - 0x1p23f) * 0x1p-25f : 0.0f;
    }
    geq_process(&p, &sl, l, 32);
    geq_process(&p, &sr, r, 32);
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
