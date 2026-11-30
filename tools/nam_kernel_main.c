/* The same allocation-free kernel that will be compiled for the M7. */
#include <stdio.h>
#include "nam_fixture.h"

int main(int argc,char** argv) {
  if(argc!=3) return 2;
  nam_lstm_state state;
  if(!nam_lstm_reset(&nam_fixture_model,&state)) return 3;
  FILE* input=fopen(argv[1],"rb"); FILE* output=fopen(argv[2],"wb");
  if(!input || !output) return 4;
  float x[32],y[32];size_t count;
  while((count=fread(x,sizeof(float),32,input))>0) {
    nam_lstm_block(&nam_fixture_model,&state,x,y,count);
    if(fwrite(y,sizeof(float),count,output)!=count) return 5;
  }
  fclose(input);return fclose(output)?6:0;
}
