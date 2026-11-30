/* Deterministic synthetic single-layer mono LSTM weights for cost/size sweeps.
 * Same code on the MCU and the host, so outputs can be replayed exactly. These
 * are NOT a trained model: magnitudes are scaled by 1/sqrt(hidden) so gate
 * pre-activations stay in a moderate range (transcendental cost is not skewed
 * by saturation). Each weight is one exactly rounded float multiply.
 */
#ifndef TONEX_NAM_SYNTH_H
#define TONEX_NAM_SYNTH_H
#include <math.h>
#include "nam_lstm.h"

#define NAM_SYNTH_WEIGHTS(n) (4u * (n) * ((n) + 1u) + 7u * (n) + 1u)
#define NAM_SYNTH_MAX_WEIGHTS NAM_SYNTH_WEIGHTS(NAM_LSTM_MAX_HIDDEN)

static inline bool nam_synth_make(nam_lstm_model *model, float *weights, unsigned hidden, unsigned sample_rate) {
  if (hidden < 1u || hidden > NAM_LSTM_MAX_HIDDEN) return false;
  unsigned count = NAM_SYNTH_WEIGHTS(hidden);
  uint32_t s = 0x9E3779B9u ^ hidden;
  float scale = 1.0f / sqrtf((float)hidden);
  for (unsigned k = 0; k < count; k++) {
    s = 1664525u * s + 1013904223u;
    float u = (float)((int32_t)(s >> 8) - 0x800000) * (1.0f / 8388608.0f);  /* exact */
    weights[k] = u * scale;
  }
  model->hidden = hidden; model->weight_count = count;
  model->weights = weights; model->sample_rate = sample_rate;
  return true;
}
#endif
