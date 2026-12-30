"""Grow the veins: shortest paths over the skin from the chest to the face, merged into a tree,
thickened by Murray's law, cut into bins by arrival so the light can run along them.

usage: python veins.py            (reads geo/head.npz, writes geo/vein_*.mesh, geo/vein_all.mesh)
"""
import os
import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
from head import ROOT, normals, tris, write_mesh

BINS = 64
rng = np.random.default_rng(11)
d = np.load(f'{ROOT}/geo/head.npz'); p = d['closed']; q = d['q']; eyes = d['eyes']
t = tris(q); n = normals(p, t)
e = np.concatenate([q[:, [i, (i + 1) % 4]] for i in range(4)] + [q[:, [0, 2]], q[:, [1, 3]]])
e = np.unique(np.sort(e, 1), axis=0)

def bumps(x, freq, seed):
    r = np.random.default_rng(seed); s = 0
    for k in range(4):
        w = r.normal(size=(6, 3)) * freq * 1.9**k; ph = r.uniform(0, 6.28, 6)
        s = s + np.sin(x @ w.T + ph).sum(1) / 6 / 1.6**k
    return s

# Skin only: no mouth lining, no eye sockets, no nostrils, no ear folds.
c = np.array([0, -.35, .0]); out = p - c
facing = (n * out).sum(1) / np.linalg.norm(out, axis=1)
bad = np.zeros(len(p), bool)
for ey in eyes: bad |= np.linalg.norm((p - ey) * [1, 1.35, .6], axis=1) < .235
bad |= (np.abs(p[:, 0]) < .40) & (np.abs(p[:, 1] + .80) < .17) & (p[:, 2] > .55)      # lips
bad |= (np.abs(p[:, 0]) > .74) & (p[:, 1] > -.75) & (p[:, 1] < .30) & (p[:, 2] < .25) & (p[:, 2] > -.35)  # ears
bad |= (np.abs(p[:, 0]) < .2) & (np.abs(p[:, 1] + .52) < .10) & (p[:, 2] > .8)       # nostrils
above = p[:, 1] > -2.2
bad |= above & (p[:, 1] > -1.3) & (facing < .12)
print('blocked', bad.sum())

a, b = e[:, 0], e[:, 1]
L = np.linalg.norm(p[a] - p[b], axis=1)
f = np.exp(1.25 * bumps(p, 2.6, 3))
w = L * (f[a] + f[b]) / 2 * np.exp(rng.normal(0, .32, len(e)))
w *= np.where(bad[a] | bad[b], 60, 1)
G = sparse.csr_matrix((np.r_[w, w], (np.r_[a, b], np.r_[b, a])), (len(p), len(p)))

base = np.where((p[:, 1] < -3.0) & (p[:, 1] > -3.3) & (p[:, 2] > -.9))[0]
seeds = [(-.55, -3.1, .75), (.6, -3.1, .75), (.05, -3.1, .95), (-1.7, -3.1, .3), (1.7, -3.1, .3), (-.8, -3.1, -.8), (.8, -3.1, -.8)]
kd = cKDTree(p); roots = kd.query(np.array(seeds))[1]
dist, pred, _ = dijkstra(G, indices=roots, return_predecessors=True, min_only=True)

# Targets: blue noise over the skin, denser on the face and scalp.
ok = np.where(~bad & (p[:, 1] > -3.1) & np.isfinite(dist))[0]
order = rng.permutation(ok); chosen = []; tree = None
pts = []
grid = {}
def near(x, r):
    k = tuple((x // .2).astype(int)); R = int(np.ceil(r / .2))
    for i in range(-R, R + 1):
        for j in range(-R, R + 1):
            for m in range(-R, R + 1):
                for y in grid.get((k[0] + i, k[1] + j, k[2] + m), ()):
                    if np.linalg.norm(x - y) < r: return True
    return False
for i in order:
    x = p[i]
    face = x[1] > -1.3
    r = .15 if face and x[2] > .1 else .24 if face else .30
    if near(x, r): continue
    grid.setdefault(tuple((x // .2).astype(int)), []).append(x); chosen.append(i)
print('targets', len(chosen))

flow = np.zeros(len(p)); used = np.zeros(len(p), bool)
paths = []
for i in chosen:
    path = [i]
    while pred[path[-1]] >= 0: path.append(pred[path[-1]])
    paths.append(path[::-1]); flow[path] += 1; used[path] = True
print('vein vertices', used.sum(), 'max flow', flow.max())

# Real length travelled from the root, for the arrival time.
idx = np.where(used)[0]; idx = idx[np.argsort(dist[idx])]
run = np.zeros(len(p))
for i in idx:
    if pred[i] >= 0: run[i] = run[pred[i]] + np.linalg.norm(p[i] - p[pred[i]])
kids = {}
for i in idx:
    if pred[i] >= 0: kids.setdefault(pred[i], []).append(i)

# Relax the staircase out of the paths, keep them on the skin.
x = p.copy(); has = idx[pred[idx] >= 0]
for _ in range(14):
    s = np.zeros_like(x); k = np.zeros(len(p))
    np.add.at(s, has, x[pred[has]]); np.add.at(k, has, 1)
    np.add.at(s, pred[has], x[has]); np.add.at(k, pred[has], 1)
    m = used & (k > 1)
    x[m] = .45 * x[m] + .55 * s[m] / k[m, None]
D, I = kd.query(x[used], k=3)
wt = 1 / np.maximum(D, 1e-5)**2; wt /= wt.sum(1, keepdims=True)
sk = (p[I] * wt[..., None]).sum(1); sn = (n[I] * wt[..., None]).sum(1); sn /= np.linalg.norm(sn, axis=1, keepdims=True)
h = ((x[used] - sk) * sn).sum(1, keepdims=True)
x[used] = x[used] - h * sn
nn = n.copy(); nn[used] = sn
rad = np.where(flow > 0,   .0048 * np.maximum(flow, 1)**(1 / 2.7), 0); rad = np.minimum(rad, .026)
# taper the last stretch of each twig
tip = np.zeros(len(p))
for i in idx[::-1]:
    if i not in kids: tip[i] = 0
    if pred[i] >= 0: tip[pred[i]] = max(tip[pred[i]], tip[i] + np.linalg.norm(x[i] - x[pred[i]]))
rad *= .35 + .65 * np.clip(tip / .25, 0, 1)

def tube(chain, sides):
    c = x[chain]; m = len(chain)
    tg = np.gradient(c, axis=0); tg /= np.maximum(np.linalg.norm(tg, axis=1, keepdims=True), 1e-9)
    u = nn[chain] - (nn[chain] * tg).sum(1, keepdims=True) * tg; u /= np.linalg.norm(u, axis=1, keepdims=True)
    v = np.cross(tg, u); ang = np.arange(sides) / sides * 2 * np.pi
    ring = np.cos(ang)[None, :, None] * u[:, None] + np.sin(ang)[None, :, None] * v[:, None]
    P = c[:, None] + ring * rad[chain][:, None, None] + nn[chain][:, None] * rad[chain][:, None, None] * .25
    i = np.arange(m - 1)[:, None] * sides + np.arange(sides)[None]; j = np.arange(m - 1)[:, None] * sides + (np.arange(sides)[None] + 1) % sides
    T = np.concatenate([np.stack([i, i + sides, j], -1).reshape(-1, 3), np.stack([j, i + sides, j + sides], -1).reshape(-1, 3)])
    segrun = np.tile(np.repeat(np.arange(m - 1), sides), 2)
    return P.reshape(-1, 3), ring.reshape(-1, 3), T, segrun

# Chains between forks.
P, N, T, R = [], [], [], []; off = 0
starts = [(r, k) for r in roots if r in kids for k in kids[r]] + [(i, k) for i in kids if len(kids[i]) > 1 and i not in set(roots) for k in kids[i]]
for i, k in starts:
    chain = [i, k]
    while chain[-1] in kids and len(kids[chain[-1]]) == 1: chain.append(kids[chain[-1]][0])
    if len(chain) < 3 and chain[-1] not in kids: continue
    chain = np.array(chain); a_, b_, c_, s_ = tube(chain, 7)
    P.append(a_); N.append(b_); T.append(c_ + off); R.append(run[chain][s_]); off += len(a_)
P, N, T, R = map(np.concatenate, (P, N, T, R))
top = np.quantile(R, .995); print('tube verts', len(P), 'tris', len(T), 'reach', R.max(), top)
bin_ = np.minimum((R / top * BINS).astype(int), BINS - 1)
for k in range(BINS):
    tt = T[bin_ == k]; used_ = np.unique(tt); m = np.zeros(len(P), int); m[used_] = np.arange(len(used_))
    write_mesh(f'{ROOT}/geo/vein_{k:02d}.mesh', P[used_], N[used_], m[tt])
write_mesh(f'{ROOT}/geo/vein_all.mesh', P, N, T)
np.savez(f'{ROOT}/geo/veins.npz', P=P, N=N, T=T, R=R, top=top)
