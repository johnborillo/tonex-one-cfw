#include "dynamics.h"
static dyn_gate_params GP; static dyn_gate_state GS;
static dyn_comp_params CP; static dyn_comp_state CS;
void gate_init(float thr, float hyst, float hold, float rel, float range) { dyn_gate_set(&GP, thr, hyst, hold, rel, range, 48000.0f); dyn_gate_reset(&GS); }
void gate_run(float *x, unsigned n) { for (unsigned k = 0; k < n; k += 32) dyn_gate_process(&GP, &GS, x + k, x + k, n - k < 32 ? n - k : 32); }
void comp_init(float thr, float ratio, float knee, float att, float rel, float makeup) { dyn_comp_set(&CP, thr, ratio, knee, att, rel, makeup, 48000.0f); dyn_comp_reset(&CS); }
void comp_run(float *x, unsigned n) { for (unsigned k = 0; k < n; k += 32) dyn_comp_process(&CP, &CS, x + k, n - k < 32 ? n - k : 32); }
float comp_curve(float level) { return dyn_comp_curve(&CP, level); }
float flog2(float x) { return fx_log2(x); }
float fexp2(float x) { return fx_exp2(x); }
