// Numerical oracle on the unmodified upstream NeuralAmpModelerCore (pinned, tools/_deps/nam-core).
//   nam_oracle <model.nam> <in.f32> <out.f32> [full|lite] [prewarm]
// full = what NAM players run by default for a slimmable A2 (the largest submodel);
// lite = the smallest submodel, the one the pedal runs. 32-frame blocks, exact tanh.
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include "NAM/get_dsp.h"
#include "NAM/activations.h"
#include "NAM/slimmable.h"

int main(int argc, char **argv) {
  if (argc < 4) return 2;
  bool lite = false, prewarm = false;
  for (int i = 4; i < argc; i++) {
    if (!std::strcmp(argv[i], "lite")) lite = true;
    else if (!std::strcmp(argv[i], "prewarm")) prewarm = true;
    else if (std::strcmp(argv[i], "full")) return 2;
  }
  nam::DspLoadOptions options; options.prewarm = false;
  auto model = nam::get_dsp(std::filesystem::path(argv[1]), options);
  if (model->NumInputChannels() != 1 || model->NumOutputChannels() != 1) return 3;
  auto *slim = dynamic_cast<nam::SlimmableModel *>(model.get());
  if (lite && !slim) return 5;                       // asked for lite, model is not slimmable
  nam::activations::Activation::disable_fast_tanh();
  model->SetPrewarmOnReset(prewarm);
  model->Reset(model->GetExpectedSampleRate(), 32);
  if (slim) slim->SetSlimmableSize(lite ? 0.0 : 1.0);
  model->Reset(model->GetExpectedSampleRate(), 32);
  std::ifstream input(argv[2], std::ios::binary);
  std::ofstream output(argv[3], std::ios::binary);
  float values[32], result[32]; NAM_SAMPLE x[32], y[32];
  NAM_SAMPLE *xp[] = {x}; NAM_SAMPLE *yp[] = {y};
  while (input.read(reinterpret_cast<char *>(values), sizeof values) || input.gcount()) {
    auto count = input.gcount() / sizeof(float);
    for (size_t i = 0; i < count; i++) x[i] = values[i];
    model->process(xp, yp, static_cast<int>(count));
    for (size_t i = 0; i < count; i++) result[i] = static_cast<float>(y[i]);
    output.write(reinterpret_cast<char *>(result), count * sizeof(float));
  }
  return output.good() ? 0 : 4;
}
