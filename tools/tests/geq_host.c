/* Host harness for fw/dsp/geq.h (tools/tests/test_geq.py). */
#include "geq.h"
static geq_params P; static geq_state S;
void eq_init(const int *gains, int lc_on, float lc_hz, int hc_on, float hc_hz) {
  int16_t g[GEQ_BANDS];
  for (unsigned b = 0; b < GEQ_BANDS; b++) g[b] = (int16_t)gains[b];
  geq_set(&P, g, lc_on != 0, lc_hz, hc_on != 0, hc_hz, 48000.0f);
}
void eq_reset(void) { geq_reset(&S); }
unsigned eq_mask(void) { return P.mask; }
void eq_coef(unsigned i, float out[5]) { out[0] = P.q[i].b0; out[1] = P.q[i].b1; out[2] = P.q[i].b2; out[3] = P.q[i].a1; out[4] = P.q[i].a2; }
void eq_run(float *x, unsigned n) { for (unsigned k = 0; k < n; k += 32) geq_process(&P, &S, x + k, n - k < 32 ? n - k : 32); }
void eq_sincos(float w, float *s, float *c) { fx_sincos(w, s, c); }
#include "geq_check.h"
uint32_t eq_check_crc(void) { return geq_check(); }
