/* Host harness for fw/dsp/spectrum.h (tools/tests/test_spectrum.py). */
#include "spectrum.h"
static float RA[SPX_RING], RB[SPX_RING];
static spx_work W;
/* write n samples of each tap ending at ring position `end` (wraps), then analyse */
void spx_run(const float *a, const float *b, unsigned n, uint32_t end, uint8_t *oa, uint8_t *ob) {
  for (unsigned k = 0; k < n; k++) { uint32_t q = (end - n + k) & (SPX_RING - 1u); RA[q] = a[k]; RB[q] = b[k]; }
  spx_analyse(RA, RB, end, &W, oa, ob);
}
unsigned spx_bins_n(void) { return SPX_BINS; }
unsigned spx_span(void) { return SPX_SPAN; }
