// Numerical oracle using the unmodified upstream NAM implementation.
#include <filesystem>
#include <string>
#include <fstream>
#include <vector>
#include "NAM/get_dsp.h"
#include "NAM/activations.h"

// Optional 4th argument "prewarm": upstream prewarm on reset (default off).
int main(int argc,char** argv) {
  if(argc!=4 && argc!=5) return 2;
  const bool prewarm=argc==5 && std::string(argv[4])=="prewarm";
  nam::DspLoadOptions options; options.prewarm=false;
  auto model=nam::get_dsp(std::filesystem::path(argv[1]),options);
  if(model->NumInputChannels()!=1 || model->NumOutputChannels()!=1) return 3;
  model->SetPrewarmOnReset(prewarm);
  nam::activations::Activation::disable_fast_tanh();
  model->Reset(model->GetExpectedSampleRate(),32);
  std::ifstream input(argv[2],std::ios::binary);
  std::ofstream output(argv[3],std::ios::binary);
  float values[32],result[32]; NAM_SAMPLE x[32],y[32];
  NAM_SAMPLE* xp[]={x}; NAM_SAMPLE* yp[]={y};
  while(input.read(reinterpret_cast<char*>(values),sizeof values) || input.gcount()) {
    auto count=input.gcount()/sizeof(float);
    for(int i=0;i<count;i++) x[i]=values[i];
    model->process(xp,yp,static_cast<int>(count));
    for(int i=0;i<count;i++) result[i]=static_cast<float>(y[i]);
    output.write(reinterpret_cast<char*>(result),count*sizeof(float));
  }
  return output.good()?0:4;
}
