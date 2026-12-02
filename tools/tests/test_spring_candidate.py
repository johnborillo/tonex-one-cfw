"""Host audition candidate: independently check the coupled tank before listening or RAM use."""
import math
import ctypes
import random
import test_spring as baseline

COEFFS = [-0.68, -0.81, -0.72, -0.84, -0.76, -0.66, -0.80, -0.70, -0.83, -0.74, -0.78, -0.69]


def reference(l, r, g, lp, wet):
    lines = [[0.0] * n for n in baseline.LEN]
    w = [0, 0]
    xs = [[[0.0] * 3 for _ in COEFFS] for _ in range(2)]
    ys = [[[0.0] * 3 for _ in COEFFS] for _ in range(2)]
    filt, hx, hy = [0.0, 0.0], [0.0, 0.0], [0.0, 0.0]
    L, R = list(l), list(r)
    for f in range(len(l)):
        x = 0.5 * (l[f] + r[f])
        for c in range(2):
            filt[c] = (1 - lp) * lines[c][w[c]] + lp * filt[c]
        v0, v1 = g[0] * filt[0], g[1] * filt[1]
        feedback = [0.70710678 * (v0 + v1), 0.70710678 * (v0 - v1)]
        out = []
        for c in range(2):
            v = x + feedback[c]
            for i, a in enumerate(COEFFS if c == 0 else COEFFS[::-1]):
                y = xs[c][i][f % (3 if c == 0 else 2)] + a * (v - ys[c][i][f % (3 if c == 0 else 2)])
                xs[c][i][f % (3 if c == 0 else 2)], ys[c][i][f % (3 if c == 0 else 2)] = v, y
                v = y
            lines[c][w[c]] = v
            w[c] = (w[c] + 1) % baseline.LEN[c]
            h = (filt[c] - hx[c]) + 0.995 * hy[c]
            hx[c], hy[c] = filt[c], h
            out.append(h)
        L[f] += wet * (0.8660254 * out[0] + 0.5 * out[1])
        R[f] += wet * (0.8660254 * out[1] - 0.5 * out[0])
    return L, R


class SpringCandidate(baseline.Spring):
    DEFINES = ['-DSPRING_CANDIDATE']

    def test_diagnostic_checksum(self):
        self.c.sp_check_crc.restype = ctypes.c_uint
        self.assertEqual(self.c.sp_check_crc(), 0x24ad455c)

    def test_matches_float64_reference(self):
        self.c.sp_init(1.5, 4000, -6)
        rnd = random.Random(2)
        l = [rnd.gauss(0, 0.2) if k < 2400 else 0.0 for k in range(12000)]
        r = [v * 0.3 for v in l]
        L, R = self.run_c(l, r)
        RL, RR = reference(l, r, [self.c.sp_g(0), self.c.sp_g(1)], self.c.sp_lp(), self.c.sp_wet())
        err = max(abs(a - b) for a, b in zip(L + R, RL + RR))
        peak = max(abs(a - b) for a, b in zip(RL, l))
        self.assertLess(20 * math.log10(err / peak), -100)

    def test_tone_filters_first_wet_reflection(self):
        import numpy as np
        def first(tone):
            l, _ = self.impulse(2, tone, 3190)
            return np.fft.rfft(l[1596:], 4096)
        dark, bright = first(1000), first(30000)
        hz = np.fft.rfftfreq(4096, 1 / baseline.FS)
        hi = hz > 5000
        self.assertLess(float(np.sum(abs(dark[hi]) ** 2) / np.sum(abs(bright[hi]) ** 2)), 0.1)

    def test_maximum_decay_30_seconds(self):
        self.c.sp_init(10, 30000, 0)
        rnd = random.Random(17)
        drive = [rnd.uniform(-1, 1) for _ in range(baseline.FS)]
        rms = []
        for second in range(30):
            x = drive if second < 10 else [0.0] * baseline.FS
            l, r = self.run_c(x, x)
            self.assertTrue(all(math.isfinite(v) for v in l + r))
            self.assertLess(max(abs(v) for v in l + r), 50)
            rms.append(math.sqrt(sum(v * v for v in l + r) / len(l + r)))
        self.assertLess(rms[9], 3 * rms[1])
        self.assertLess(rms[-1], 0.01 * rms[10])
