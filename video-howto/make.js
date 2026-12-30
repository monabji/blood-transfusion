// node make.js WORKDIR            render every frame and the video
// node make.js WORKDIR 3 12.5 40  render only those seconds as stills into WORKDIR/stills
const fs = require('fs'), path = require('path'), cp = require('child_process');
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright-core');
const here = __dirname, W = path.resolve(process.argv[2]), stills = process.argv.slice(3).map(Number), site = path.join(here, '../site/dist');
const FPS = 30, JOBS = 8, launch = () => chromium.launch({ executablePath: '/usr/bin/chromium', args: ['--allow-file-access-from-files'] });
const b64 = f => 'data:image/png;base64,' + fs.readFileSync(f).toString('base64');

async function website() {
  const b = await launch(), c = await b.newContext({ viewport: { width: 1558, height: 891 }, deviceScaleFactor: 2, permissions: ['clipboard-read', 'clipboard-write'] });
  const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.woff2': 'font/woff2', '.webp': 'image/webp', '.mp4': 'video/mp4', '.svg': 'image/svg+xml' };
  await c.route('http://site.test/**', r => { let f = decodeURIComponent(new URL(r.request().url()).pathname); if (f.endsWith('/')) f += 'index.html'; f = path.join(site, f);
    fs.existsSync(f) ? r.fulfill({ body: fs.readFileSync(f), contentType: types[path.extname(f)] }) : r.fulfill({ status: 404 }); });
  await c.route('http://site.test/**/*.mp4', r => r.abort());
  // served from localhost-like secure origin so the clipboard works
  const p = await c.newPage(); await p.goto('http://site.test/'); await p.waitForSelector('html.alive');
  await p.evaluate(() => { document.documentElement.style.scrollBehavior = 'auto'; Object.defineProperty(navigator, 'clipboard', { value: { writeText: async () => {} } }); document.querySelectorAll('img').forEach(i => i.loading = 'eager'); document.getElementById('use').scrollIntoView(); });
  await p.waitForFunction(() => [...document.querySelectorAll('#use img')].every(i => i.complete && i.naturalWidth));
  const btn = p.locator('#use [data-copy]'), r = await btn.boundingBox();
  await p.screenshot({ path: `${W}/before.png` }); await btn.click(); await p.waitForTimeout(200); await p.mouse.move(0, 0); await p.screenshot({ path: `${W}/after.png` });
  await b.close();
  return [r.x + r.width / 2, r.y + r.height / 2];
}

function sound(info) {
  const R = 48000, n = Math.ceil(info.total * R), a = new Float64Array(n);
  let seed = 7; const rnd = () => (seed = (seed * 48271) % 2147483647) / 1073741823.5 - 1;
  const add = (t, len, f) => { const s = Math.round(t * R); for (let i = 0; i < len * R && s + i < n; i++) if (s + i >= 0) a[s + i] += f(i / R); };
  for (const t of info.clicks) add(t, .05, x => .35 * rnd() * Math.exp(-x * 700) + .22 * Math.sin(2 * Math.PI * 1900 * x) * Math.exp(-x * 260));
  info.keys.forEach((t, i) => { let l = 0; add(t, .07, x => { l += .35 * (rnd() - l); return .42 * l * Math.exp(-x * 190) + .12 * Math.sin(2 * Math.PI * (170 + i % 5 * 14) * x) * Math.exp(-x * 90); }); });
  for (const t of info.whooshes) { let l = 0; add(t, .8, x => { l += (.01 + .05 * Math.sin(Math.PI * x / .8)) * (rnd() - l); return .5 * l * Math.sin(Math.PI * x / .8) ** 2; }); }
  add(0, info.total, x => .012 * (Math.sin(2 * Math.PI * 55 * x) + .6 * Math.sin(2 * Math.PI * 82.5 * x)) * Math.min(1, x / 2, (info.total - x) / 2));
  const wav = Buffer.alloc(44 + n * 2);
  wav.write('RIFF', 0); wav.writeUInt32LE(36 + n * 2, 4); wav.write('WAVEfmt ', 8); wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(R, 24); wav.writeUInt32LE(R * 2, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(n * 2, 40);
  a.forEach((v, i) => wav.writeInt16LE(Math.round(Math.max(-1, Math.min(1, v)) * 32000), 44 + i * 2));
  fs.writeFileSync(`${W}/sound.wav`, wav);
}

(async () => {
  const copy = await website();
  const install = fs.readFileSync(`${W}/install.out`, 'utf8').replace(/\/\S*\/home\/\.local/g, '/home/you/.local').trimEnd();
  fs.writeFileSync(`${W}/data.js`, `const DATA=${JSON.stringify({ tui: JSON.parse(fs.readFileSync(`${W}/tui.json`)), install, copy })};`);
  const font = (n, f, extra = '') => `@font-face{font-family:${n};src:url('file://${f}');${extra}}`, F = path.join(site, 'fonts'), N = '/usr/share/fonts/TTF/JetBrainsMonoNerdFont-';
  fs.writeFileSync(`${W}/scene.html`, `<!doctype html><meta charset="utf-8"><style>${font('Display', `${F}/caslon-condensed.woff2`)}${font('Sans', `${F}/archivo.woff2`, 'font-weight:100 900')}${font('Term', `${N}Regular.ttf`)}${font('Term', `${N}Bold.ttf`, 'font-weight:700')}${font('Term', `${N}Italic.ttf`, 'font-style:italic')}</style><canvas width="1920" height="1080"></canvas>
<script src="data.js"></script><script>const IMG={};window.ready=(async()=>{for(const k of ['before','after']){IMG[k]=new Image();IMG[k].src=k+'.png';await IMG[k].decode()}for(const f of ['40px Display','500 30px Sans','600 30px Sans','22px Term','700 22px Term','italic 22px Term'])await document.fonts.load(f);const s=document.createElement('script');s.src='file://${here}/scene.js';document.body.append(s);await new Promise(r=>s.onload=r)})()</script>`);
  const open = async () => { const b = await launch(), p = await b.newPage(); p.on('pageerror', e => { console.error(e.message); process.exit(1); }); await p.goto(`file://${W}/scene.html`); await p.evaluate(() => ready); return [b, p]; };
  const shot = async (p, t, file) => fs.writeFileSync(file, Buffer.from((await p.evaluate(t => render(t), t)).slice(23), 'base64'));
  const [b0, p0] = await open(), info = await p0.evaluate(() => window.info);
  if (stills.length) { fs.mkdirSync(`${W}/stills`, { recursive: true }); for (const t of stills) await shot(p0, t, `${W}/stills/${t}.jpg`); console.log('length', info.total.toFixed(1)); return b0.close(); }
  await b0.close();
  const dir = `${W}/frames`; fs.rmSync(dir, { recursive: true, force: true }); fs.mkdirSync(dir);
  const n = Math.round(info.total * FPS); let next = 0;
  await Promise.all([...Array(JOBS)].map(async () => { const [b, p] = await open(); for (let i; (i = next++) < n;) await shot(p, i / FPS, `${dir}/${String(i).padStart(5, '0')}.jpg`); await b.close(); }));
  sound(info);
  cp.execFileSync('ffmpeg', ['-v', 'error', '-y', '-framerate', `${FPS}`, '-i', `${dir}/%05d.jpg`, '-i', `${W}/sound.wav`, '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', '-shortest', path.join(here, 'blood-transfusion-how-to.mp4')]);
  console.log('frames', n, 'length', info.total.toFixed(1));
})();
