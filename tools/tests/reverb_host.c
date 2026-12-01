#include "reverb.h"
static rv_params P; static rv_state S;
void rv_init(float decay, float damp_hz, float wet_db, float pre_ms) { rv_set(&P, decay, damp_hz, wet_db, pre_ms, 48000.0f); rv_reset(&S); }
void rv_run(float *l, float *r, unsigned n) { for (unsigned k = 0; k < n; k += 32) rv_process(&P, &S, l + k, r + k, n - k < 32 ? n - k : 32); }
float rv_gain(unsigned i) { return P.g[i]; }
float rv_damp(void) { return P.damp; }
float rv_wet(void) { return P.wet; }
unsigned rv_pre(void) { return P.pre; }
