"""Wind the junk around the head, then blow it off.

Each strand is a long strip of paper laid taut over the head: every turn is the convex hull of a slice through it.
The free end sweeps in from the dark. At BURST the strands tear into pieces and fly, a strip-cloth simulation.

usage: python tape.py wind|burst|all   -> sim/tape/<frame>.mesh (60 fps, frame numbers of the film)
"""
import os, sys, time
import numpy as np
from scipy.spatial import ConvexHull
from head import ROOT, tris, catmull_clark

FPS = 60
T0, T_FULL, BURST, T_END = 1.62, 5.35, 7.20, 13.2
STRANDS, PER = 22, 90                 # samples per turn
WIDE = .225
PRESS = .82                          # how far the paper is pressed from taut towards the skin
OUT = f'{ROOT}/sim/tape'; os.makedirs(OUT, exist_ok=True)

d = np.load(f'{ROOT}/geo/head.npz'); P = d['closed']; q = d['q']
keep = (P[q][:, :, 1].min(1) > -2.0) & (np.abs(P[q][:, :, 0]).max(1) < 1.02)
TR = tris(q[keep])[::2]               # half the triangles are plenty for a hull
E = np.unique(np.sort(np.concatenate([TR[:, [0, 1]], TR[:, [1, 2]], TR[:, [2, 0]]]), 1), axis=0)
A, B = P[E[:, 0]], P[E[:, 1]]
ANG = np.arange(PER) / PER * 2 * np.pi

def unit(x): return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-9)

def hull_radius(c, n, u, v):
    """Taut radius of the slice through c, seen from c, at every angle."""
    a, b = (A - c) @ n, (B - c) @ n
    m = a * b < 0
    if m.sum() < 8: return None
    k = (a[m] / (a[m] - b[m]))[:, None]
    x = A[m] + (B[m] - A[m]) * k - c
    xy = np.stack([x @ u, x @ v], 1)
    h = ConvexHull(xy); nn, off = h.equations[:, :2], -h.equations[:, 2]
    if off.min() <= 0.02: return None
    dirs = np.stack([np.cos(ANG), np.sin(ANG)], 1)
    dn = dirs @ nn.T
    taut = np.where(dn > 1e-4, off / np.maximum(dn, 1e-4), 1e9).min(1)
    # The skin itself: the furthest point of the slice in each direction, softened like paper would be.
    b = ((np.arctan2(xy[:, 1], xy[:, 0]) / (2 * np.pi) * PER).round().astype(int)) % PER; r = np.zeros(PER)
    np.maximum.at(r, b, np.hypot(xy[:, 0], xy[:, 1]))
    r = np.where(r > taut * .55, r, np.nan); ok = ~np.isnan(r); i = np.arange(PER)
    if ok.sum() < 8: return taut
    r = np.interp(i, i[ok], r[ok], period=PER)
    for _ in range(3): r = np.maximum(r, .25 * np.roll(r, 1) + .5 * r + .25 * np.roll(r, -1))
    for _ in range(3): r = .25 * np.roll(r, 1) + .5 * r + .25 * np.roll(r, -1)
    return taut + PRESS * np.minimum(r - taut, 0)

rng = np.random.default_rng(21)

def frame_of(n):
    ref = np.array([0, 0, 1.]) if abs(n[2]) < .8 else np.array([1., 0, 0])
    u = unit(np.cross(np.cross(n, ref), n)); return u, np.cross(n, u)

def strand(i):
    """Centre line, band vector and outward normal for each sample along the strand."""
    kind = 'A' if i < 13 else 'B' if i < 19 else 'C'
    if kind == 'A':
        k = (i * 7 % 13) / 12
        y0 = .70 - 2.35 * k; tilt = rng.normal(0, .16); lean = rng.normal(0, .16); drift = rng.choice([-1, 1]) * .20; turns = rng.uniform(3.0, 4.2)
    elif kind == 'B':
        y0 = rng.uniform(-.75, .15); tilt = rng.choice([-1, 1]) * rng.uniform(.45, .85); lean = rng.uniform(-.5, .35); drift = rng.normal(0, .16); turns = rng.uniform(2.6, 3.6)
    else:
        y0 = -.28; tilt = [1.32, 1.50, -1.36][i - 19]; lean = [.10, -.18, .22][i - 19]; drift = .0; turns = 2.6
    if kind == 'A': y0 = np.clip(y0, -1.62, .62)
    way = rng.choice([-1, 1]); ph0 = rng.uniform(0, 2 * np.pi)
    knots = int(turns * 5) + 2; R = []; F = []
    for j in range(knots):
        t = j / 5
        y = np.clip(y0 + drift * (t - turns / 2) + (.10 * np.sin(t * 2.1 + i)), -1.72, .72)
        ti = tilt + .10 * np.sin(t * 1.7 + i * 2); le = lean + .10 * np.cos(t * 1.3 + i)
        n = unit(np.array([np.sin(ti), np.cos(ti) * np.cos(le), np.cos(ti) * np.sin(le)]))
        c = np.array([0, y, .12 if y > -1.2 else -.03])
        if kind == 'C': c = np.array([0, y0, .10 + .22 * (t - turns / 2) / turns * way])
        u, v = frame_of(n); rr = []
        for o in (-.5, 0, .5):
            r = hull_radius(c + n * o * WIDE, n, u, v)
            rr.append(r)
        if any(r is None for r in rr):
            g = [r for r in rr if r is not None]
            if g: rr = [r if r is not None else g[0] * .985 for r in rr]
            elif R: rr = list(R[-1])
            else: rr = [np.full(PER, .7)] * 3
        R.append(np.array(rr)); F.append((c, n, u, v))
    R = np.array(R); m = int(turns * PER)
    pos = np.zeros((m, 5, 3)); a = np.arange(m)
    t = a / PER; j = np.minimum((t * 5).astype(int), knots - 2); f = (t * 5 - j)[:, None]
    f = f * f * (3 - 2 * f)
    ph = ph0 + way * t * 2 * np.pi
    ai = (ph / (2 * np.pi) * PER) % PER; a0 = ai.astype(int) % PER; a1 = (a0 + 1) % PER; af = (ai - np.floor(ai))
    c = np.array([x[0] for x in F]); n = np.array([x[1] for x in F]); u = np.array([x[2] for x in F]); v = np.array([x[3] for x in F])
    L = lambda X: X[j] * (1 - f) + X[j + 1] * f
    cc, nn, uu, vv = L(c), unit(L(n)), unit(L(u)), unit(L(v))
    dirs = uu * np.cos(ph)[:, None] + vv * np.sin(ph)[:, None]
    rad = []
    for o in range(3):
        r0 = R[j, o, a0] * (1 - af) + R[j, o, a1] * af; r1 = R[j + 1, o, a0] * (1 - af) + R[j + 1, o, a1] * af
        rad.append(r0 * (1 - f[:, 0]) + r1 * f[:, 0])
    rad = np.array(rad)
    for s, x in enumerate(np.linspace(-.5, .5, 5)):
        w = np.array([(x) * (x - .5) * 2, 1 - 4 * x * x, x * (x + .5) * 2])
        pos[:, s] = cc + nn * (x * WIDE) + dirs * (w @ rad)[:, None]
    return pos, dirs, nn, way

def smooth_run(x, k):
    for _ in range(k): x[1:-1] = .25 * x[:-2] + .5 * x[1:-1] + .25 * x[2:]
    return x

S = []
order = rng.permutation(STRANDS)
for i in range(STRANDS):
    pos, dirs, nn, way = strand(i)
    smooth_run(pos, 3)
    k = int(np.where(order == i)[0][0])
    start = T0 + (T_FULL - 1.75 - T0) * (k / (STRANDS - 1)) ** 1.15
    dur = rng.uniform(1.35, 1.75) * len(pos) / PER / 3.3
    S.append(dict(pos=pos, dirs=dirs, n=nn, way=way, start=start, dur=dur, row=i % 8, u0=rng.uniform(0, 1), seed=i,
                  away=unit(np.array([rng.normal(0, 1.0), rng.uniform(.1, 1.1), rng.uniform(-1.2, .35)]))))
# Every turn lies on top of whatever was wound before it.
stamp = np.concatenate([s['start'] + s['dur'] * np.arange(len(s['pos'])) / len(s['pos']) for s in S])
rank = np.argsort(np.argsort(stamp)) / len(stamp); o = 0
for s in S:
    m = len(s['pos']); lift = .014 + .13 * rank[o:o + m]; o += m
    s['pos'] = s['pos'] + s['dirs'][:, None] * lift[:, None, None]
    mid = s['pos'][:, 2]; s['arc'] = np.r_[0, np.cumsum(np.linalg.norm(np.diff(mid, axis=0), axis=1))]
print('turns', sum(len(s['pos']) for s in S) / PER, 'verts', sum(len(s['pos']) for s in S) * 5, 'last end', max(s['start'] + s['dur'] for s in S))

def grid_tris(m, c):
    i = np.arange(m - 1)[:, None] * c + np.arange(c - 1)[None]
    return np.concatenate([np.stack([i, i + c, i + 1], -1).reshape(-1, 3), np.stack([i + 1, i + c, i + c + 1], -1).reshape(-1, 3)])

def grid_normals(x):
    a = np.gradient(x, axis=-3); b = np.gradient(x, axis=-2)
    return unit(np.cross(a, b))

UPER = 7.68   # paper length in one texture repeat
def uvs(s, arc, c):
    sign = s['usign']; u = s['u0'] + sign * arc / UPER
    v = (s['row'] + .02 + .96 * np.linspace(1, 0, c)) / 8
    return np.stack(np.broadcast_arrays(u[:, None], v[None]), -1)

for s in S:
    T = np.gradient(s['pos'][:, 2], axis=0); W = s['pos'][:, 4] - s['pos'][:, 0]
    s['usign'] = np.sign((T * np.cross(W, s['dirs'])).sum(1).mean())
    up = np.sign((W[:, 1]).mean() + 1e-6)
    s['flip'] = up < 0

def save(f, parts):
    P_, N_, U_, T_ = [], [], [], []; o = 0
    for x, uv in parts:
        m, c = x.shape[:2]
        P_.append(x.reshape(-1, 3)); N_.append(grid_normals(x).reshape(-1, 3)); U_.append(uv.reshape(-1, 2)); T_.append(grid_tris(m, c) + o); o += m * c
    if not P_:
        open(f'{OUT}/{f}.mesh', 'wb').write(np.array([0, 0], '<u4').tobytes()); return
    P_, N_, U_, T_ = map(np.concatenate, (P_, N_, U_, T_))
    with open(f'{OUT}/{f}.mesh', 'wb') as h:
        np.array([len(P_), T_.size], '<u4').tofile(h); np.concatenate([P_, N_, U_], 1).astype('<f4').tofile(h); T_.astype('<u4').tofile(h)

def wind(f):
    t = f / FPS; parts = []
    for s in S:
        x = (t - s['start']) / s['dur']
        lead = (t - s['start'] + .55) / .55          # the free end flies in before it lands
        if lead <= 0: continue
        x = np.clip(x, 0, 1); x = x * (1.25 - .25 * x) if x < 1 else 1.0
        m = len(s['pos']); at = x * (m - 1.001); i = int(at); fr = at - i
        arc = s['arc']; total = arc[-1]
        body = s['pos'][:i + 1]
        F = s['pos'][i] * (1 - fr) + s['pos'][min(i + 1, m - 1)] * fr
        sf = arc[i] * (1 - fr) + arc[min(i + 1, m - 1)] * fr
        rows = [body, F[None]] if fr > .02 else [body]
        arcs = [arc[:i + 1], [sf]] if fr > .02 else [arc[:i + 1]]
        tail = min(8.5, total - sf)
        if tail > .05:
            j0 = max(i - 2, 0); j1 = min(i + 3, m - 1)
            T = unit(s['pos'][j1, 2] - s['pos'][j0, 2]); R = s['dirs'][i]; Wv = unit(F[4] - F[0])
            k = max(int(tail / .07), 3); ds = tail / k; dd = (np.arange(k) + .5) * ds
            b = 1 - np.exp(-dd / 1.5)
            away = unit(s['away'] + .55 * R)
            dr = unit(T * (1 - b)[:, None] + away * b[:, None] + R * (.75 * b * (1 - b) * 4 * .5)[:, None])
            e1 = unit(np.cross(away, [0, 1, .3])); e2 = np.cross(away, e1)
            w = np.clip(dd / 2.5, 0, 1)
            dr = unit(dr + (.55 * w * np.sin(dd * 1.5 - t * 11 + s['seed'] * 1.7))[:, None] * e1 + (.45 * w * np.sin(dd * 1.1 - t * 8 + s['seed'] * 2.9))[:, None] * e2)
            slide = (1 - np.clip(lead, 0, 1)) ** 2 * 7.0     # arrival
            C = F[2] + np.cumsum(dr * ds, 0)
            if slide > 0:
                C = C + away * slide * 1.4
            tw = .9 * w * np.sin(dd * .9 - t * 5 + s['seed'])
            Wd = Wv - (dr * Wv).sum(1, keepdims=True) * dr; Wd = unit(Wd); Nd = np.cross(dr, Wd)
            Wd = Wd * np.cos(tw)[:, None] + Nd * np.sin(tw)[:, None]
            half = np.linspace(-.5, .5, 5) * WIDE
            tailx = C[:, None] + Wd[:, None] * half[None, :, None]
            if slide > 0: rows, arcs = [], []
            rows.append(tailx); arcs.append(sf + dd + ds / 2)
        X = np.concatenate(rows); a = np.concatenate(arcs)
        if len(X) < 2: continue
        parts.append((X, uvs(s, a, 5)))
    save(f, parts)

# ---------------------------------------------------------------- the burst

def pace(t):
    """Film time to paper time: a crack at full speed, a long slow float, then let go."""
    s = t - BURST
    a = np.interp(s, [0, .10, .22, 1.10, 1.9, 7], [1.0, 1.0, .20, .16, .80, .9])
    return a

def burst():
    r = np.random.default_rng(4); pcs = []
    for s in S:
        m = len(s['pos']); i = 0
        while i < m - 8:
            L = int(PER * r.uniform(.35, 1.15)); j = min(i + L, m)
            if m - j < 10: j = m
            pcs.append((s, i, j)); i = j
    M = len(pcs); Lm = max(j - i for _, i, j in pcs)
    X = np.zeros((M, Lm, 3, 3)); K = np.zeros((M, Lm), bool); Rd = np.zeros((M, Lm, 3)); Tn = np.zeros((M, Lm, 3))
    for k, (s, i, j) in enumerate(pcs):
        x = s['pos'][i:j][:, [0, 2, 4]]; X[k, :j - i] = x; K[k, :j - i] = True; Rd[k, :j - i] = s['dirs'][i:j]
        X[k, j - i:] = x[-1]; Tn[k, :j - i] = np.gradient(s['pos'][i:j, 2], axis=0)
    Tn = unit(Tn)
    ds = np.linalg.norm(X[:, 1:] - X[:, :-1], axis=-1); ds2 = np.linalg.norm(X[:, 1:, 1:] - X[:, :-1, :-1], axis=-1); ds3 = np.linalg.norm(X[:, 1:, :-1] - X[:, :-1, 1:], axis=-1)
    wd = WIDE / 2; k1 = K[:, 1:] & K[:, :-1]; k3 = K[:, 6:] & K[:, :-6]
    flat6 = sum(ds[:, a:ds.shape[1] - 5 + a] for a in range(6))
    print('pieces', M, 'nodes', K.sum() * 3)
    hgt = X[..., 1:2]
    kick = r.uniform(3.2, 8.5, (M, 1, 1, 1)); spin = r.normal(0, 2.4, (M, 1, 1, 1)); lift = r.uniform(-.5, 2.6, (M, 1, 1, 1))
    # The tear starts at one end of a piece and opens towards the other.
    end = np.where(r.random((M, 1)) < .5, np.linspace(0, 1, Lm)[None], np.linspace(1, 0, Lm)[None])[..., None, None]
    V = Rd[:, :, None] * kick * (.55 + .9 * end) + Tn[:, :, None] * spin + np.array([0, 1., 0]) * lift
    V = V + r.normal(0, .5, (M, 1, 1, 3))
    V = np.repeat(V, 3, 2) if V.shape[2] == 1 else V
    W1 = r.normal(size=(7, 3)) * 1.1; Ph = r.uniform(0, 6.28, 7); D1 = unit(r.normal(size=(7, 3)))
    D1 = unit(np.cross(W1, D1))                       # divergence free gusts
    def gust(x, t): return (np.sin(x @ W1.T + Ph + t * 1.7) @ D1) * .9
    def project(a, b, rest, mask, stiff):
        v = b - a; l = np.linalg.norm(v, axis=-1, keepdims=True); c = v * ((l - rest[..., None]) / np.maximum(l, 1e-6)) * .5 * stiff
        c *= mask[..., None]; return c
    sub = 6; tau = 0.
    f0 = int(round(BURST * FPS)); f1 = int(T_END * FPS)
    for f in range(f0, f1):
        U = []
        for k, (s, i, j) in enumerate(pcs):
            x = X[k, :j - i]
            if x[..., 1].max() < -2.3: continue
            y = np.stack([x[:, 0], (x[:, 0] + x[:, 1]) / 2 , x[:, 1], (x[:, 1] + x[:, 2]) / 2, x[:, 2]], 1)
            U.append((y, uvs(s, s['arc'][i:j], 5)))
        save(f, U)
        h = pace(f / FPS) / FPS / sub
        for _ in range(sub):
            tau += h
            a = np.gradient(X, axis=1); n = unit(np.cross(a[:, :, 1], X[:, :, 2] - X[:, :, 0]))[:, :, None]
            rel = V - gust(X, tau); vn = (rel * n).sum(-1, keepdims=True) * n
            acc = -3.2 * vn - .22 * (rel - vn) + np.array([0, -3.4, 0])
            V = V + acc * h; Y = X + V * h
            for it in range(8):
                for p0 in (0, 1):
                    c = project(Y[:, p0:-1:2], Y[:, p0 + 1::2], ds[:, p0::2], k1[:, p0::2, None], 1.0)
                    Y[:, p0:-1:2] += c; Y[:, p0 + 1::2] -= c
                    c = project(Y[:, :, p0], Y[:, :, p0 + 1], np.full(Y.shape[:2], wd), K, 1.0); Y[:, :, p0] += c; Y[:, :, p0 + 1] -= c
                c = project(Y[:, :-1, :-1], Y[:, 1:, 1:], ds2, k1[..., None], .4); Y[:, :-1, :-1] += c * .5; Y[:, 1:, 1:] -= c * .5
                c = project(Y[:, :-1, 1:], Y[:, 1:, :-1], ds3, k1[..., None], .4); Y[:, :-1, 1:] += c * .5; Y[:, 1:, :-1] -= c * .5
            c = project(Y[:, :-6], Y[:, 6:], flat6, k3[..., None], .010); Y[:, :-6] += c; Y[:, 6:] -= c
            # Keep out of the head.
            z = (Y - np.array([0, -.15, .10])) / np.array([.86, 1.22, 1.12]); l = np.linalg.norm(z, axis=-1, keepdims=True)
            Y = np.where(l < 1, np.array([0, -.15, .10]) + z / np.maximum(l, .2) * np.array([.86, 1.22, 1.12]), Y)
            V = (Y - X) / h * .9995; X = Y
            V = np.where(X[..., 1:2] < -2.15, V * .9, V)
        sp = np.linalg.norm(V, axis=-1)[K].max()
        if f % 40 == 0: print(f, 'tau %.3f' % tau, 'max v %.1f' % sp, flush=True)

if __name__ == '__main__':
    what = sys.argv[1] if len(sys.argv) > 1 else 'all'; t = time.time()
    if what in ('wind', 'all'):
        only = [int(x) for x in sys.argv[2].split(',')] if len(sys.argv) > 2 else range(int(1.0 * FPS), int(round(BURST * FPS)))
        for f in only: wind(f)
    if what in ('burst', 'all'): burst()
    print('done', time.time() - t)
