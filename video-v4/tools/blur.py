"""Open the shutter and set the exposure: motion blur along each frame's own optical flow, in linear light.
usage: blur.py <shutter, 1 = the whole frame time> [frames...]   final/ -> blur/"""
import os, sys
from concurrent.futures import ProcessPoolExecutor
import cv2, numpy as np
W = os.path.expanduser('~/.cache/transfusion-video-v4'); SHUTTER = float(sys.argv[1]); LAST = 1175; cv2.setNumThreads(1)
read = lambda i: cv2.imread(f'{W}/final/f{i}.png', cv2.IMREAD_COLOR)

# The paper storms are held down: less glare from the flying strips, more punch in the moments they lead to.
EXPOSE = ((0, 1), (1.9, 1), (2.4, .74), (4.9, .74), (5.8, 1), (15.45, 1), (15.95, .80), (16.9, .80), (17.4, 1), (20, 1))
gain = lambda i: float(np.interp(i / 60, *zip(*EXPOSE)))

def flow(a, b):
    """Motion from a to b, kept only where going there and back lands home."""
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    f, g = dis.calc(a, b, None), dis.calc(b, a, None); h, w = a.shape
    X, Y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    back = cv2.remap(g, X + f[..., 0], Y + f[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    e = np.hypot(*cv2.split(f + back)); n = np.hypot(*cv2.split(f))
    return f, np.exp(-(e / (1.5 + .12 * n)) ** 2) * np.minimum(1, 90 / (n + 1e-3))

def one(i):
    x = read(i); tone = lambda q: cv2.GaussianBlur(cv2.cvtColor(q, cv2.COLOR_BGR2GRAY), (0, 0), 1.0); c = tone(x)
    # The next picture and the one before see round opposite edges of a moving strip: trust whichever agrees.
    fs, ks = zip(*[(s * f, k) for j, s in ((i + 1, 1), (i - 1, -1)) if 0 <= j <= LAST for f, k in [flow(c, tone(read(j)))]])
    k = np.stack(ks) + 1e-4; f = (np.stack(fs) * k[..., None]).sum(0) / k.sum(0)[..., None]
    f = f * cv2.GaussianBlur(k.max(0), (0, 0), 3)[..., None]
    f = cv2.GaussianBlur(cv2.merge([cv2.medianBlur(f[..., c].astype(np.float32), 5) for c in (0, 1)]), (0, 0), 3)
    h, w = f.shape[:2]; X, Y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    l = (x.astype(np.float32) / 255) ** 2.2; o = np.zeros_like(l); N = 21
    for s in (np.linspace(-.5, .5, N) * SHUTTER).tolist():
        o += cv2.remap(l, X - f[..., 0] * s, Y - f[..., 1] * s, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    cv2.imwrite(f'{W}/blur/f{i}.png', np.clip((o / N) ** (1 / 2.2) * gain(i) * 65535 + .5, 0, 65535).astype(np.uint16), [cv2.IMWRITE_PNG_COMPRESSION, 1])
    return float(np.percentile(np.hypot(f[..., 0], f[..., 1]), 95))

if __name__ == '__main__':
    os.makedirs(f'{W}/blur', exist_ok=True); todo = [int(q) for q in sys.argv[2:]] or range(LAST + 1)
    with ProcessPoolExecutor(12) as ex: m = list(ex.map(one, todo))
    print(len(m), 'frames; 95th percentile motion, px: median %.1f, most %.1f' % (np.median(m), max(m)))
