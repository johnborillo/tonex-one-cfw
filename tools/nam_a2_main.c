/* Host run of the MCU A2 kernel (fw/dsp/nam_a2.h) on the exported model.
 * Usage: nam_a2 <input.f32> <output.f32>   (32-frame blocks, zero initial state) */
#include <stdio.h>
#include "nam_a2_model.h"

int main(int argc, char **argv) {
  if (argc != 3) return 2;
  static nam_a2_state state;
  nam_a2_reset(&state);
  FILE *input = fopen(argv[1], "rb"), *output = fopen(argv[2], "wb");
  if (!input || !output) return 4;
  float x[NAM_A2_BLOCK], y[NAM_A2_BLOCK]; size_t count;
  while ((count = fread(x, sizeof(float), NAM_A2_BLOCK, input)) > 0) {
    nam_a2_block(&nam_a2_model_data, &state, x, y, (unsigned)count);
    if (fwrite(y, sizeof(float), count, output) != count) return 5;
  }
  fclose(input);
  return fclose(output) ? 6 : 0;
}
