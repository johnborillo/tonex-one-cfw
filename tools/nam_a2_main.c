/* Host run of the MCU A2 kernel (fw/dsp/nam_a2.h) on the exported model.
 * Usage: nam_a2 <input.f32> <output.f32> [flags]   (32-frame blocks)
 * flags: 'p' = upstream prewarm after reset, 'd' = firmware DC blocker (listen mode),
 *        '1' = second model of a stereo pair (right) instead of the first */
#include <stdio.h>
#include <string.h>
#include "nam_a2_model.h"
#include "dsp_block.h"

int main(int argc, char **argv) {
  if (argc != 3 && argc != 4) return 2;
  const char *flags = argc == 4 ? argv[3] : "";
  static nam_a2_state state;
  dsp_dc_blocker dc = {0.0f, 0.0f, false};
  nam_a2_reset(&state);
  const nam_a2_model *model = &nam_a2_model_data;
#if NAM_A2_MODELS > 1
  if (strchr(flags, '1')) model = &nam_a2_models[1];
#endif
  if (strchr(flags, 'p')) nam_a2_prewarm(model, &state);
  FILE *input = fopen(argv[1], "rb"), *output = fopen(argv[2], "wb");
  if (!input || !output) return 4;
  float x[NAM_A2_BLOCK], y[NAM_A2_BLOCK]; size_t count;
  while ((count = fread(x, sizeof(float), NAM_A2_BLOCK, input)) > 0) {
    nam_a2_block(model, &state, x, y, (unsigned)count);
    if (strchr(flags, 'd')) dsp_dc_block(&dc, y, (unsigned)count, DSP_DC_R_48K);
    if (fwrite(y, sizeof(float), count, output) != count) return 5;
  }
  fclose(input);
  return fclose(output) ? 6 : 0;
}
