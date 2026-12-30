"""Sculpt the bust: MakeHuman's CC0 base mesh and shape targets, blended, subdivided, eyelids posed.

usage: python head.py   (reads ~/.cache/transfusion-video-v4/src, writes geo/)
"""
import os, sys
import numpy as np
from scipy import sparse

ROOT = os.path.expanduser('~/.cache/transfusion-video-v4')
SRC, OUT = f'{ROOT}/src', f'{ROOT}/geo'

def load_obj(path):
    v, faces, groups, g = [], [], [], ''
    for line in open(path):
        p = line.split()
        if not p: continue
        if p[0] == 'v': v.append([float(x) for x in p[1:4]])
        elif p[0] == 'g': g = p[1]
        elif p[0] == 'f':
            q = [int(x.split('/')[0]) - 1 for x in p[1:]]
            faces.append(q); groups.append(g)
    return np.array(v), faces, np.array(groups)

def target(name, n):
    d = np.zeros((n, 3))
    for line in open(f'{SRC}/{name}.target'):
        if line.startswith('#') or not line.strip(): continue
        p = line.split()
        d[int(p[0])] = [float(x) for x in p[1:4]]
    return d

def catmull_clark(q, nv):
    """One Catmull-Clark step on quads. Returns new quads and a sparse stencil."""
    nf = len(q)
    e = np.stack([q, np.roll(q, -1, 1)], 2).reshape(-1, 2)
    es = np.sort(e, 1)
    uniq, inv, cnt = np.unique(es, axis=0, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1); ne = len(uniq)
    fi = np.repeat(np.arange(nf), 4)
    F = sparse.csr_matrix((np.full(nf * 4, .25), (fi, q.reshape(-1))), (nf, nv))
    Emid = sparse.csr_matrix((np.full(ne * 2, .5), (np.repeat(np.arange(ne), 2), uniq.reshape(-1))), (ne, nv))
    EF = sparse.csr_matrix((np.ones(nf * 4), (inv, fi)), (ne, nf))
    inner = (cnt == 2).astype(float)
    E = sparse.diags(inner * .5 + (1 - inner)) @ Emid + sparse.diags(inner * .25) @ EF @ F
    VF = sparse.csr_matrix((np.ones(nf * 4), (q.reshape(-1), fi)), (nv, nf))
    val = np.asarray(VF.sum(1)).ravel()
    VE = sparse.csr_matrix((np.ones(ne * 2), (uniq.reshape(-1), np.repeat(np.arange(ne), 2))), (nv, ne))
    ve = np.asarray(VE.sum(1)).ravel()
    bound = np.zeros(nv, bool); bound[uniq[cnt == 1].reshape(-1)] = True
    k = np.where(val > 0, val, 1); m = np.where(ve > 0, ve, 1)
    S = sparse.diags(1 / k**2) @ VF @ F + sparse.diags(2 / (k * m)) @ VE @ Emid + sparse.diags((k - 3) / k)
    be = sparse.diags((cnt == 1).astype(float))
    B = sparse.diags(np.full(nv, .25)) @ VE @ be @ Emid + sparse.diags(np.full(nv, .5))
    V = sparse.diags((~bound).astype(float)) @ S + sparse.diags(bound.astype(float)) @ B
    M = sparse.vstack([V, E, F]).tocsr()
    ei = inv.reshape(nf, 4) + nv; f0 = np.arange(nf) + nv + ne
    out = np.stack([np.stack([q[:, i], ei[:, i], f0, ei[:, i - 1]], 1) for i in range(4)], 1).reshape(-1, 4)
    return out, M

def tris(q): return np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])

def normals(p, t):
    n = np.zeros_like(p)
    c = np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]])
    for i in range(3): np.add.at(n, t[:, i], c)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)

def write_mesh(path, p, n, t, uv=None):
    uv = np.zeros((len(p), 2)) if uv is None else uv
    with open(path, 'wb') as f:
        np.array([len(p), t.size], '<u4').tofile(f)
        np.concatenate([p, n, uv], 1).astype('<f4').tofile(f)
        t.astype('<u4').tofile(f)

def compact(q, nv):
    used = np.unique(q); m = -np.ones(nv, int); m[used] = np.arange(len(used))
    return m[q], used

if __name__ == '__main__':
    v, faces, groups = load_obj(f'{SRC}/base.obj')
    n = len(v)
    mix = {'african-female': .20, 'african-male': .10, 'asian-female': .22, 'asian-male': .10, 'caucasian-female': .24, 'caucasian-male': .14}
    shape = v + sum(w * target(k, n) for k, w in mix.items())
    for extra in sys.argv[1:]:
        k, w = extra.split('='); shape = shape + float(w) * target(k, n)
    close = target('eye-left-closure', n) + target('eye-right-closure', n)
    wide = target('eye-left-opened-up', n) + target('eye-right-opened-up', n)
    eyes = [np.mean([shape[i] for f, g in zip(faces, groups) if g == f'joint-{s}-eye' for i in f], 0) for s in 'lr']
    body = np.array([f for f, g in zip(faces, groups) if g == 'body'])
    mid = (eyes[0] + eyes[1]) / 2
    origin = np.array([0, mid[1], mid[2] - .85])
    keep = (shape[body][:, :, 1].min(1) > mid[1] - 5.2) & (np.abs(shape[body][:, :, 0]).max(1) < 3.2)
    body = body[keep]
    print('eyes', eyes[0] - origin, eyes[1] - origin, 'faces', len(body))
    q, used = compact(body, n)
    A = (shape - origin)[used]; C = close[used]; W = wide[used]
    q1, M1 = catmull_clark(q, len(A))
    q2, M2 = catmull_clark(q1, M1.shape[0])
    M = (M2 @ M1).tocsr()
    p = M @ A
    print('fine verts', len(p), 'tris', len(q2) * 2, 'bbox', p.min(0), p.max(0))
    np.savez(f'{OUT}/head.npz', p=p, closed=M @ (A + C), open=p, wide=M @ (A + W), q=q2, eyes=np.array(eyes) - origin)
    t = tris(q2)
    for i in range(13):
        k = i / 12
        x = M @ (A + C * (1 - k) + W * .25 * k)
        write_mesh(f'{OUT}/head_{i:02d}.mesh', x, normals(x, t), t)
    t1 = tris(q1)
    for name, d in (('low_closed', C), ('low_open', W * .25)):
        x = M1 @ (A + d); write_mesh(f'{OUT}/{name}.mesh', x, normals(x, t1), t1)
