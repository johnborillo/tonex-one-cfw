/* Repeatable cab IR diagnostic shared by the host (tools/tests/test_ir_conv.py) and the pedal's
 * !sVIR: two 1024-tap IRs from a fixed integer generator (decaying), two channels (the second at
 * 80% wet), fixed integer input; the CRC covers both outputs. Uses the caller's filter/state
 * memory (the pedal lends its IR buffers while the IR is off), never the live IR settings. */
#ifndef TONEX_IR_CHECK_H
#define TONEX_IR_CHECK_H
#include "ir_conv.h"
#if defined(__GNUC__) && !defined(__clang__)
#pragma GCC push_options
#pragma GCC optimize("fp-contract=off")
#endif
#define IR_CHECK_FRAMES 9600u
static inline void ir_check_taps(float *h, uint32_t seed) {
  uint32_t r = seed;
  for (unsigned i = 0; i < IRC_TAPS; i++) {
    r = r * 1664525u + 1013904223u;
    h[i] = ((float)(r >> 8) - 0x1p23f) * 0x1p-23f * (float)(IRC_TAPS - i) / (float)IRC_TAPS;
  }
}
/* f, s: two filters / two states; h: IRC_TAPS floats of scratch */
static inline uint32_t ir_check(irc_filter f[2], irc_state s[2], float *h) {
  ir_check_taps(h, 9u); irc_set(&f[0], h, IRC_TAPS);
  ir_check_taps(h, 11u); irc_set(&f[1], h, IRC_TAPS - 7u);
  irc_reset(&s[0]); irc_reset(&s[1]);
  uint32_t rng = 5u, crc = 0xffffffffu;
  float l[32], r[32];
  for (unsigned k = 0; k < IR_CHECK_FRAMES; k += 32) {
    for (unsigned j = 0; j < 32; j++) {
      rng = rng * 1664525u + 1013904223u;
      l[j] = k < 4800u ? ((float)(rng >> 8) - 0x1p23f) * 0x1p-24f : 0.0f;
      rng = rng * 1664525u + 1013904223u;
      r[j] = k < 4800u ? ((float)(rng >> 8) - 0x1p23f) * 0x1p-24f : 0.0f;
    }
    irc_process(&f[0], &s[0], l, l, 1.0f, 0.0f);
    irc_process(&f[1], &s[1], r, r, 0.8f, 0.2f);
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
