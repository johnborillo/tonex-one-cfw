/* Deterministic synthetic A2 weights (kernel layout) for cost benchmarks only,
 * e.g. A2-Full whose real 48.6 KB of weights cannot be part of the loaded image.
 * Same code on MCU and host. Not a trained model. Each weight is one exactly
 * rounded multiply; |w| <= 0.1 keeps the 23 residual layers well-conditioned.
 */
#ifndef TONEX_NAM_A2_SYNTH_H
#define TONEX_NAM_A2_SYNTH_H
#include "nam_a2.h"

static inline void nam_a2_synth(float *weights) {
  uint32_t s = 0xA2A2A2A2u ^ (uint32_t)NAM_A2_C;
  for (unsigned k = 0; k < NAM_A2_WEIGHTS; k++) {
    s = 1664525u * s + 1013904223u;
    weights[k] = (float)((int32_t)(s >> 8) - 0x800000) * (0.1f / 8388608.0f);
  }
}
#endif
