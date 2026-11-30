/* Allocation-free, single-layer mono LSTM compatible with NAM's weight layout.
 * Layout/equations reference NeuralAmpModelerCore NAM/lstm.cpp, MIT licensed.
 * See NOTICE.md. This kernel does not imply support for arbitrary NAM models.
 */
#ifndef TONEX_NAM_LSTM_H
#define TONEX_NAM_LSTM_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <math.h>

#define NAM_LSTM_MAX_HIDDEN 32u
typedef struct {
  unsigned hidden;
  size_t weight_count;
  const float *weights;
  unsigned sample_rate;
} nam_lstm_model;
typedef struct {
  float h[NAM_LSTM_MAX_HIDDEN], c[NAM_LSTM_MAX_HIDDEN];
} nam_lstm_state;

static inline bool nam_lstm_reset(const nam_lstm_model *model, nam_lstm_state *state) {
  if (!model || !state || !model->weights || model->hidden < 1 || model->hidden > NAM_LSTM_MAX_HIDDEN) return false;
  unsigned n = model->hidden;
  if (model->weight_count != 4u*n*(n+1u) + 7u*n + 1u) return false;
  for (size_t k = 0; k < model->weight_count; k++) if (!isfinite(model->weights[k])) return false;
  size_t offset = 4u*n*(n+1u) + 4u*n;
  for (unsigned j = 0; j < n; j++) {
    state->h[j] = model->weights[offset+j];
    state->c[j] = model->weights[offset+n+j];
  }
  return true;
}

static inline float nam_lstm_sigmoid(float x) { return 1.0f / (1.0f + expf(-x)); }

static inline float nam_lstm_sample(const nam_lstm_model *model, nam_lstm_state *state, float input) {
  unsigned n = model->hidden;
  float gates[4u*NAM_LSTM_MAX_HIDDEN];
  size_t bias = 4u*n*(n+1u);
  for (unsigned row = 0; row < 4u*n; row++) {
    size_t start = row*(n+1u);
    float sum = model->weights[start] * input;
    for (unsigned col = 0; col < n; col++) sum += model->weights[start+col+1u] * state->h[col];
    gates[row] = sum + model->weights[bias+row];
  }
  for (unsigned j = 0; j < n; j++) {
    state->c[j] = nam_lstm_sigmoid(gates[n+j]) * state->c[j]
                + nam_lstm_sigmoid(gates[j]) * tanhf(gates[2u*n+j]);
    state->h[j] = nam_lstm_sigmoid(gates[3u*n+j]) * tanhf(state->c[j]);
  }
  size_t head = bias + 6u*n;
  float output = 0;
  for (unsigned j = 0; j < n; j++) output += model->weights[head+j] * state->h[j];
  return output + model->weights[head+n];
}

static inline void nam_lstm_block(const nam_lstm_model *model, nam_lstm_state *state,
                                  const float *input, float *output, size_t frames) {
  for (size_t k = 0; k < frames; k++) output[k] = nam_lstm_sample(model,state,input[k]);
}
#endif
