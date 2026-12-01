"""float64 reference of fw/dsp/reverb.h (same structure, independent code) for the tests."""
LINES = [1031, 1327, 1523, 1801, 2053, 2311, 2633, 2909]
APS = [142, 107, 379, 277]
APG = [0.75, 0.75, 0.625, 0.625]
SL = [1, -1, 1, -1, 1, -1, 1, -1]
SR = [1, 1, -1, -1, 1, 1, -1, -1]
PRE_MAX = 1920


def process(l, r, g, damp, wet, pre):
    pbuf = [0.0] * PRE_MAX; pw = 0
    ap = [[0.0] * n for n in APS]; apw = [0] * 4
    ln = [[0.0] * n for n in LINES]; lw = [0] * 8; lp = [0.0] * 8
    L, R = list(l), list(r)
    w = wet * 8 ** -0.5
    for k in range(len(L)):
        x = 0.5 * (L[k] + R[k])
        d = pbuf[(pw - pre) % PRE_MAX] if pre else x
        pbuf[pw] = x; pw = (pw + 1) % PRE_MAX
        for i in range(4):
            v = ap[i][apw[i]]; y = v - APG[i] * d
            ap[i][apw[i]] = d + APG[i] * y; apw[i] = (apw[i] + 1) % APS[i]; d = y
        o = [ln[i][lw[i]] for i in range(8)]
        ol = sum(s * v for s, v in zip(SL, o)); orr = sum(s * v for s, v in zip(SR, o))
        v = []
        for i in range(8):
            lp[i] = (1 - damp) * o[i] + damp * lp[i]
            v.append(g[i] * lp[i])
        h = 1
        while h < 8:
            for i in range(0, 8, 2 * h):
                for j in range(i, i + h):
                    a, b = v[j], v[j + h]; v[j], v[j + h] = a + b, a - b
            h *= 2
        for i in range(8):
            ln[i][lw[i]] = v[i] * 8 ** -0.5 + (-d if i & 1 else d) * 0.5
            lw[i] = (lw[i] + 1) % LINES[i]
        L[k] += w * ol; R[k] += w * orr
    return L, R
