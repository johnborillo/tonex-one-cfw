#!/usr/bin/env python3
"""Record the pedal's analog output via the server's Line In and analyse it.
Usage: linein.py record SECONDS OUT.wav        (arecord, 44.1 kHz, stereo, S32_LE)
       linein.py analyse IN.wav [F0_HZ]        (levels, flicker/periodic-noise scan, THD at F0)"""
import subprocess, sys, wave
import numpy as np

FS = 44100

def record(secs, path):
    subprocess.run(["arecord", "-q", "-D", "hw:0,0", "-f", "S32_LE", "-r", str(FS), "-c", "2",
                    "-d", str(int(secs)), path], check=True)

def load(path):
    w = wave.open(path, "rb")
    raw = w.readframes(w.getnframes())
    a = np.frombuffer(raw, dtype="<i4").reshape(-1, w.getnchannels()).astype(np.float64) / 2**31
    return a

def db(v):
    return 20 * np.log10(max(float(v), 1e-12))

def analyse(path, f0=None):
    a = load(path)
    print("%s: %.2f s" % (path, len(a) / FS))
    for ch, name in ((0, "L"), (1, "R")):
        x = a[:, ch] - a[:, ch].mean()
        rms = np.sqrt((x ** 2).mean())
        print("  %s: RMS %6.1f dBFS  peak %6.1f dBFS  DC %+.5f" % (name, db(rms), db(np.abs(x).max()), a[:, ch].mean()))
        # periodic "flicker": short-term RMS every 10 ms, look for repeating bursts
        blk = 441; nb = len(x) // blk
        env = np.sqrt((x[:nb * blk].reshape(nb, blk) ** 2).mean(axis=1))
        if nb > 50:
            e = env - env.mean()
            ac = np.correlate(e, e, "full")[nb - 1:]; ac /= ac[0] + 1e-30
            lag = np.argmax(ac[5:min(nb, 300)]) + 5
            print("     envelope: min %.1f / median %.1f / max %.1f dBFS; strongest repetition every %d ms (corr %.2f)"
                  % (db(env.min()), db(np.median(env)), db(env.max()), lag * 10, ac[lag]))
        n = min(len(x), 65536); seg = x[:n]; w = np.blackman(n)
        X = np.abs(np.fft.rfft(seg * w)) / (w.sum() / 2); f = np.fft.rfftfreq(n, 1 / FS)
        top = np.argsort(X * (f > 15))[-6:][::-1]
        print("     strongest: " + ", ".join("%d Hz %.1f dBFS" % (f[i], db(X[i])) for i in top))
        if f0:
            def band(fc, bw=15):
                m = (f > fc - bw) & (f < fc + bw); return np.sqrt((X[m] ** 2).sum())
            fund = band(f0); tot = np.sqrt((X[(f > 20) & (f < 20000)] ** 2).sum())
            harm = [db(band(k * f0)) - db(fund) for k in range(2, 6)]
            print("     tone %d Hz: %.1f dBFS, THD+N %.1f dB, H2..H5 %s" % (f0, db(fund), db(np.sqrt(max(tot**2 - fund**2, 1e-30))) - db(fund),
                                                                    [round(h, 1) for h in harm]))

if __name__ == "__main__":
    if sys.argv[1] == "record":
        record(float(sys.argv[2]), sys.argv[3])
    else:
        analyse(sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else None)
