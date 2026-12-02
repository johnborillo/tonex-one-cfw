#include "spring.h"
static sp_params P; static sp_state S;
void sp_init(float decay, float tone, float wet_db) { sp_set(&P, decay, tone, wet_db, 48000.0f); sp_reset(&S); }
void sp_run(float *l, float *r, unsigned n) { for (unsigned k = 0; k < n; k += 32) sp_process(&P, &S, l + k, r + k, n - k < 32 ? n - k : 32); }
float sp_g(unsigned c) { return P.g[c]; }
float sp_lp(void) { return P.lp; }
float sp_wet(void) { return P.wet; }
