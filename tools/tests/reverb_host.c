#include "reverb.h"
#include "reverb_v1.h"
static rv1_params P1; static rv1_state S1;
static rv_params P; static rv_state S;
void rv_init(float decay, float damp_hz, float wet_db, float pre_ms) { rv_set(&P, decay, damp_hz, wet_db, pre_ms, 48000.0f); rv_reset(&S); }
void rv_run(float *l, float *r, unsigned n) { for (unsigned k = 0; k < n; k += 32) rv_process(&P, &S, l + k, r + k, n - k < 32 ? n - k : 32); }
void rv_run_once(float *l, float *r, unsigned n) { rv_process(&P, &S, l, r, n); }
float rv_gain(unsigned i) { return P.g[i]; }
float rv_damp(void) { return P.damp; }
float rv_wet(void) { return P.wet; }
unsigned rv_pre(void) { return P.pre; }

void rv_init_hall(float decay, float damp_hz, float wet_db, float pre_ms, float mod, float rate, float low) {
  rv_set_hall(&P, decay, damp_hz, wet_db, pre_ms, 48000.0f, mod, rate, low); rv_reset(&S);
}
void rv_init_v1(float decay, float damp_hz, float wet_db, float pre_ms) {
  rv1_set(&P1, decay, damp_hz, wet_db, pre_ms, 48000.0f); rv1_reset(&S1);
}
void rv_run_v1(float *l, float *r, unsigned n) { rv1_process(&P1, &S1, l, r, n); }
unsigned rv_state_size(void) { return sizeof S; }
unsigned rv_state_unchanged_when_off(void) {
  rv_state before; memcpy(&before, &S, sizeof S);
  float l[32] = {0}, r[32] = {0}; rv_process(&P, &S, l, r, 32);
  return !memcmp(&before, &S, sizeof S);
}

#include "reverb_check.h"
uint32_t rv_check_crc(void) { return rv_check(&S); }
