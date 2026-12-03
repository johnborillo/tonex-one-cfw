// EQ response for drawing: the same RBJ biquads as fw/dsp/geq.h (in double precision).
import { EQ_HZ } from './params.js';

export const FS = 48000;
const Q = 1.414, SHELF_HZ = 11313.7;

function norm(b0, b1, b2, a0, a1, a2) { return [b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0]; }
export function cut(lowpass, hz) {
  const w = 2 * Math.PI * hz / FS, s = Math.sin(w), c = Math.cos(w), al = s * 0.70710678;
  return lowpass ? norm(0.5 * (1 - c), 1 - c, 0.5 * (1 - c), 1 + al, -2 * c, 1 - al)
                 : norm(0.5 * (1 + c), -(1 + c), 0.5 * (1 + c), 1 + al, -2 * c, 1 - al);
}
export function peak(hz, db) {
  const A = Math.pow(10, db / 40), w = 2 * Math.PI * hz / FS, s = Math.sin(w), c = Math.cos(w), al = s / (2 * Q);
  return norm(1 + al * A, -2 * c, 1 - al * A, 1 + al / A, -2 * c, 1 - al / A);
}
export function shelf(db) {
  const A = Math.pow(10, db / 40), sq = Math.pow(10, db / 80), w = 2 * Math.PI * SHELF_HZ / FS;
  const s = Math.sin(w), c = Math.cos(w), sa = 2 * sq * s * 0.70710678;
  return norm(A * ((A + 1) + (A - 1) * c + sa), -2 * A * ((A - 1) + (A + 1) * c), A * ((A + 1) + (A - 1) * c - sa),
              (A + 1) - (A - 1) * c + sa, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sa);
}
// |H(f)| in dB of one biquad
export function magDb(q, f) {
  const w = 2 * Math.PI * f / FS, c1 = Math.cos(w), s1 = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
  const nr = q[0] + q[1] * c1 + q[2] * c2, ni = -(q[1] * s1 + q[2] * s2);
  const dr = 1 + q[3] * c1 + q[4] * c2, di = -(q[3] * s1 + q[4] * s2);
  return 10 * Math.log10((nr * nr + ni * ni) / (dr * dr + di * di) + 1e-30);
}
/** stages of the EQ for settings {gains[10], lc_on, lc_hz, hc_on, hc_khz}: [{kind, idx, q}] */
export function stages(e) {
  const out = [];
  if (e.lc_on) out.push({ kind: 'lc', q: cut(false, e.lc_hz) });
  e.gains.forEach((g, i) => {
    g = Math.max(-12, Math.min(12, g));
    if (Math.abs(g) < 0.05) return;
    out.push({ kind: 'band', idx: i, q: i === 9 ? shelf(g) : peak(EQ_HZ[i], g) });
  });
  if (e.hc_on) out.push({ kind: 'hc', q: cut(true, e.hc_khz * 1000) });
  return out;
}
export function response(st, freqs) {
  return freqs.map((f) => st.reduce((a, s) => a + magDb(s.q, f), 0));
}
