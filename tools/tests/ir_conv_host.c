/* Host harness for fw/dsp/ir_conv.h (tools/tests/test_ir_conv.py). */
#include "ir_conv.h"
static irc_filter F; static irc_state S;
void ir_set(const float *h, unsigned taps) { irc_set(&F, h, taps); irc_reset(&S); }
unsigned ir_parts(void) { return F.parts; }
void ir_run(float *x, unsigned n, float wet, float dry) { for (unsigned k = 0; k + 32u <= n; k += 32u) irc_process(&F, &S, x + k, x + k, wet, dry); }
void ir_rfft(const float *x, float *re, float *im) { irc_rfft64(x, re, im); }
void ir_irfft(const float *re, const float *im, float *x) { irc_irfft64(re, im, x); }
unsigned ir_sizes(unsigned which) { return which ? sizeof(irc_state) : sizeof(irc_filter); }
#include "ir_check.h"
static irc_filter CF[2]; static irc_state CS[2]; static float CH[IRC_TAPS];
uint32_t ir_check_crc(void) { return ir_check(CF, CS, CH); }
