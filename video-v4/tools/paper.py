"""Print the junk: eight strips of the noise an agent rereads, black ink on bone paper.
usage: python paper.py  ->  tex/paper.png (8 rows, tileable in u)"""
import os, random
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from head import ROOT
W, H, R = 8192, 256, 8
F = os.path.expanduser('~/.cache/transfusion-video-v3/fonts')
bold = [f'{F}/{x}' for x in sorted(os.listdir(F)) if 'jbb' in x.lower() or 'JetBrainsMono' in x and 'Bold' in x][0]
rnd = random.Random(5)
hx = lambda n: ''.join(rnd.choice('0123456789abcdef') for _ in range(n))
b64 = lambda n: ''.join(rnd.choice('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/') for _ in range(n))
pk = ['lodash', 'webpack', 'left-pad', 'eslint', 'babel-core', 'is-odd', 'chalk', 'glob', 'rimraf', 'postcss', 'react-dom', 'semver', 'minimist', 'tslib']
A = [lambda: f'npm WARN deprecated {rnd.choice(pk)}@{rnd.randint(1,9)}.{rnd.randint(0,30)}.{rnd.randint(0,9)}',
     lambda: f'"integrity": "sha512-{b64(44)}=="', lambda: f'"resolved": "registry.npmjs.org/{rnd.choice(pk)}/-/{rnd.choice(pk)}.tgz"',
     lambda: f'[INFO] Downloading {rnd.randint(3,99)}% {rnd.randint(10,900)} KB', lambda: f'PASS src/{rnd.choice(pk)}.test.ts ({rnd.randint(2,90)} ms)',
     lambda: f'    at Object.<anonymous> (node_modules/{rnd.choice(pk)}/index.js:{rnd.randint(10,900)}:{rnd.randint(2,60)})',
     lambda: f'Compiling {rnd.choice(pk)} v0.{rnd.randint(1,40)}.{rnd.randint(0,9)}', lambda: f'commit {hx(40)}',
     lambda: f'{rnd.randint(100,9999)}:DEBUG cache miss key={hx(16)}', lambda: f'node_modules/{rnd.choice(pk)}/node_modules/{rnd.choice(pk)}/package.json',
     lambda: 'warning: unused variable', lambda: 'up to date, audited 1,482 packages in 3s', lambda: f'0x{hx(12)} {hx(8)} {hx(8)} {hx(8)}']
im = Image.new('L', (W, H * R), 255); d = ImageDraw.Draw(im)
for r in range(R):
    one = r in (2, 5)
    f = ImageFont.truetype(bold, 150 if one else 92)
    for y in ([128] if one else [72, 184]):
        x = 0
        while x < W - 200:
            s = rnd.choice(A)().strip()
            w = d.textlength(s, font=f)
            if x + w > W - 60: s = s[:max(3, int(len(s) * (W - 60 - x) / w))]; w = d.textlength(s, font=f)
            d.text((x + 30, r * H + y), s, fill=0, font=f, anchor='lm'); x += w + 110
rng = np.random.default_rng(1)
ink = np.asarray(im, np.float32) / 255
fib = np.asarray(Image.fromarray((rng.random((H * R, W)) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.2)), np.float32) / 255
fib = (fib - fib.mean()) / fib.std()
paper = np.clip(.90 + .018 * fib, 0, 1)
k = ink * (1 - .06) + .06
rgb = np.stack([paper * k * c for c in (1.0, .965, .90)], -1)
Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8)).save(f'{ROOT}/tex/paper.png')
print('ok', rgb.mean())
