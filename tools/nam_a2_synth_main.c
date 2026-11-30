/* Host replay of the synthetic A2 model (fw/dsp/nam_a2_synth.h) with the MCU kernel.
 * Build with -DNAM_A2_C=3 or 8. Usage: nam_a2_synth <input.f32> <output.f32> */
#include <stdio.h>
#include "nam_a2_synth.h"

int main(int argc, char **argv) {
  if (argc != 3) return 2;
  static float weights[NAM_A2_WEIGHTS];
  static nam_a2_state state;
  nam_a2_synth(weights);
  nam_a2_model model = {weights, 48000u};
  nam_a2_reset(&state);
  FILE *input = fopen(argv[1], "rb"), *output = fopen(argv[2], "wb");
  if (!input || !output) return 4;
  float x[NAM_A2_BLOCK], y[NAM_A2_BLOCK]; size_t count;
  while ((count = fread(x, sizeof(float), NAM_A2_BLOCK, input)) > 0) {
    nam_a2_block(&model, &state, x, y, (unsigned)count);
    if (fwrite(y, sizeof(float), count, output) != count) return 5;
  }
  fclose(input);
  return fclose(output) ? 6 : 0;
}
