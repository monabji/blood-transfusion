"""The glowing core inside the wrapping (a skin just above the skin) and the ramp that lights the giant letters."""
import numpy as np
from PIL import Image
from head import ROOT, tris, catmull_clark, normals, write_mesh, compact

d = np.load(f'{ROOT}/geo/head.npz'); p, q = d['closed'], d['q']
t = tris(q[p[q][:, :, 1].min(1) > -1.45]); n = normals(p, t)
used, inv = np.unique(t, return_inverse=True)
write_mesh(f'{ROOT}/geo/core.mesh', (p + n * .006)[used], n[used], inv.reshape(-1, 3))

h = 1024; y = np.linspace(1, 0, h)[:, None]               # top row is the top of a letter
k = .16 + .84 * np.exp(-y * 1.9) + .20 * np.exp(-((y - 1) / .05) ** 2)
line = 1 - .22 * (np.sin(y * np.pi * 64) > .55)           # fine scan lines, like a lit tube wall
a = np.clip(k * line, 0, 1) ** (1 / 2.2)
Image.fromarray((np.repeat(np.repeat(a, 64, 1)[..., None], 3, 2) * 255).astype('uint8')).save(f'{ROOT}/tex/glow.png')
