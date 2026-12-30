"""Cut the chosen takes: trim, close the long pauses, level every line alike. voice.py <takes dir> <out dir>"""
import sys, os, subprocess, tempfile, numpy as np, soundfile as sf
from scipy.signal import butter, sosfilt
# take, longest pause kept (s), stretch (<1 is quicker; pitch stays)
PICK = {"01": (1, .30, 1.0), "02": (1, .16, .92), "03": (5, .30, 1.0), "04": (3, .2, 1.0), "05": (5, .2, 1.0), "06": (5, .2, 1.0), "07": (3, .34, 1.0)}
src, out = sys.argv[1:3]; os.makedirs(out, exist_ok=True)
for k, (n, gap, tempo) in PICK.items():
    x, sr = sf.read(f"{src}/v_{k}_{n}.wav"); x = x if x.ndim == 1 else x.mean(1)
    if tempo != 1.0:
        a, b = tempfile.mktemp(".wav"), tempfile.mktemp(".wav"); sf.write(a, x, sr, subtype="PCM_24")
        subprocess.run(["rubberband", "-q", "-3", "-t", str(tempo), a, b], check=True); x, _ = sf.read(b); os.remove(a); os.remove(b)
    x = sosfilt(butter(2, 48, "hp", fs=sr, output="sos"), x)
    w = int(.010 * sr); e = np.array([np.sqrt((x[i:i + w] ** 2).mean()) for i in range(0, len(x) - w, w)])
    loud = e > np.percentile(e, 95) * .035
    on = np.where(loud)[0]; a, b = max(on[0] - 2, 0), min(on[-1] + 12, len(e))
    keep, run, spans = [], 0, []
    for i in range(a, b):
        run = 0 if loud[i] else run + 1
        if run * .010 <= gap: keep.append(i)
        else: spans.append(i)
    parts, start = [], keep[0]
    for i, j in zip(keep, keep[1:] + [None]):
        if j != i + 1: parts.append(x[start * w:(i + 1) * w]); start = j
    f = int(.006 * sr); r = np.linspace(0, 1, f); y = parts[0].copy()
    for p in parts[1:]:
        p = p.copy(); y[-f:] = y[-f:] * (1 - r) + p[:f] * r; y = np.concatenate([y, p[f:]])
    y[:f] *= r; g = int(.05 * sr); y[-g:] *= np.linspace(1, 0, g)
    act = y[np.abs(y) > np.abs(y).max() * .05]; y *= .13 / np.sqrt((act ** 2).mean()); y = np.tanh(y * 1.25) / 1.25
    y = np.concatenate([y, np.zeros(int(.25 * sr))])
    sf.write(f"{out}/{k}.wav", y, sr, subtype="PCM_24")
    q = [np.sqrt((y[i:i + w] ** 2).mean()) for i in range(0, len(y) - w, w)]; m = max(q); s = "".join("#" if v > m * .1 else "-" if v > m * .03 else "." for v in q[::4])
    print(k, sr, "%.2f" % (len(y) / sr - .25), "cut %.2f" % (len(spans) * .01), s)
