"""float64 reference for fw/dsp/geq.h: the same RBJ designs in double precision, and the response
of any cascade of biquads (b0, b1, b2, a1, a2)."""
import cmath
import math

FS = 48000.0
BANDS = (31.25, 62.5, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
Q = 1.414
SHELF_HZ = math.sqrt(8000.0 * 16000.0)


def _norm(b0, b1, b2, a0, a1, a2):
    return (b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def cut(lowpass, hz, fs=FS):
    w = 2 * math.pi * hz / fs
    c, alpha = math.cos(w), math.sin(w) / math.sqrt(2)
    if lowpass:
        return _norm((1 - c) / 2, 1 - c, (1 - c) / 2, 1 + alpha, -2 * c, 1 - alpha)
    return _norm((1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + alpha, -2 * c, 1 - alpha)


def peak(hz, db, fs=FS):
    A = 10 ** (db / 40)
    w = 2 * math.pi * hz / fs
    c, alpha = math.cos(w), math.sin(w) / (2 * Q)
    return _norm(1 + alpha * A, -2 * c, 1 - alpha * A, 1 + alpha / A, -2 * c, 1 - alpha / A)


def high_shelf(hz, db, fs=FS):
    A = 10 ** (db / 40)
    w = 2 * math.pi * hz / fs
    c, sa = math.cos(w), 2 * math.sqrt(A) * math.sin(w) / math.sqrt(2)
    return _norm(A * ((A + 1) + (A - 1) * c + sa), -2 * A * ((A - 1) + (A + 1) * c), A * ((A + 1) + (A - 1) * c - sa),
                 (A + 1) - (A - 1) * c + sa, 2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sa)


def stages(gains_tenths, lc_on, lc_hz, hc_on, hc_hz, fs=FS):
    out = []
    if lc_on:
        out.append(cut(False, lc_hz, fs))
    for b, g in enumerate(gains_tenths):
        g = max(-120, min(120, g))
        if g:
            out.append(high_shelf(SHELF_HZ, g / 10, fs) if b == 9 else peak(BANDS[b], g / 10, fs))
    if hc_on:
        out.append(cut(True, hc_hz, fs))
    return out


def response_db(cascade, hz, fs=FS):
    z = cmath.exp(-2j * math.pi * hz / fs)
    h = 1
    for b0, b1, b2, a1, a2 in cascade:
        h *= (b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z)
    return 20 * math.log10(abs(h))
