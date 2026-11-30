/* Host replay of a synthetic LSTM (fw/dsp/nam_synth.h) with the MCU's kernel.
 * Usage: nam_synth <hidden> <input.f32> <output.f32>
 */
#include <stdio.h>
#include <stdlib.h>
#include "nam_synth.h"

int main(int argc, char **argv) {
  if (argc != 4) return 2;
  static float weights[NAM_SYNTH_MAX_WEIGHTS];
  nam_lstm_model model; nam_lstm_state state;
  if (!nam_synth_make(&model, weights, (unsigned)atoi(argv[1]), 48000u)) return 3;
  if (!nam_lstm_reset(&model, &state)) return 3;
  FILE *input = fopen(argv[2], "rb"), *output = fopen(argv[3], "wb");
  if (!input || !output) return 4;
  float x[32], y[32]; size_t count;
  while ((count = fread(x, sizeof(float), 32, input)) > 0) {
    nam_lstm_block(&model, &state, x, y, count);
    if (fwrite(y, sizeof(float), count, output) != count) return 5;
  }
  fclose(input);
  return fclose(output) ? 6 : 0;
}
