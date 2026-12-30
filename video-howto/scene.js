// Draws any moment of the tutorial on a 1920x1080 canvas: render(t).
const W = 1920, H = 1080, WIN = { x: 181, y: 141, w: 1558, bar: 40, h: 891 }, CW = 13.2, CH = 27;
const BONE = '#f4f2f1', BG = '#0f090a', ART = '#b3091a', BRIGHT = '#ff3344';
const cv = document.querySelector('canvas'), g = cv.getContext('2d');
const TUI = DATA.tui, clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x));
const ease = x => { x = clamp(x); return x * x * (3 - 2 * x); };
const lerp = (a, b, k) => a + (b - a) * k;
const cell = (c, r) => [WIN.x + (c - 0.5) * CW, WIN.y + WIN.bar + (r - 0.5) * CH];

const T = { web: 2.6, copy: 5.8, term: 9.6, focus: 11.0, paste: 12.2, run: 13.8, type: 18.0, key0: 19.0, step: 0.14, enter: 21.2, tui: 21.7 };
T.end = T.tui + TUI.end; T.total = T.end + 4.6;
const CMD = 'curl -fsSL https://raw.githubusercontent.com/monabji/blood-transfusion/main/install.sh | sh';
const WORD = 'transfusion';
const OUT = DATA.install.split('\n');
const OUT_AT = OUT.map((l, i) => T.run + 0.25 + [0, 0.5, 1.4, 1.75, 2.1, 2.15, 2.2, 2.25, 2.3, 2.35, 2.4][Math.min(i, 10)]);

// ---------- terminal ----------
function parse(ansi) {
  let st = {}; const rows = [];
  for (const line of ansi.split('\n')) {
    const row = []; const re = /\x1b\[([0-9;]*)m|([\s\S])/gu; let m;
    while ((m = re.exec(line))) {
      if (m[2] !== undefined) { if (m[2] !== '\x1b') row.push([m[2], st]); continue; }
      const p = m[1].split(';').map(Number); st = { ...st };
      for (let i = 0; i < p.length; i++) {
        const c = p[i];
        if (c === 0) st = {};
        else if (c === 1) st.b = 1; else if (c === 2) st.d = 1; else if (c === 22) st.b = st.d = 0;
        else if (c === 3) st.i = 1; else if (c === 23) st.i = 0;
        else if (c === 4) st.u = 1; else if (c === 24) st.u = 0;
        else if (c === 7) st.v = 1; else if (c === 27) st.v = 0;
        else if (c === 39) delete st.f; else if (c === 49) delete st.g;
        else if (c === 38 || c === 48) {
          const k = c === 38 ? 'f' : 'g';
          if (p[i + 1] === 2) { st[k] = `rgb(${p[i + 2]},${p[i + 3]},${p[i + 4]})`; i += 4; }
          else if (p[i + 1] === 5) { st[k] = x256(p[i + 2]); i += 2; }
        } else if (c >= 30 && c <= 37) st.f = x256(c - 30); else if (c >= 90 && c <= 97) st.f = x256(c - 82);
        else if (c >= 40 && c <= 47) st.g = x256(c - 40);
      }
    }
    rows.push(row);
  }
  return rows;
}
function x256(n) {
  const base = ['#000','#cd3131','#0dbc79','#e5e510','#2472c8','#bc3fbc','#11a8cd','#e5e5e5','#666','#f14c4c','#23d18b','#f5f543','#3b8eea','#d670d6','#29b8db','#fff'];
  if (n < 16) return base[n];
  if (n > 231) { const v = 8 + (n - 232) * 10; return `rgb(${v},${v},${v})`; }
  const l = i => i ? 55 + i * 40 : 0; n -= 16;
  return `rgb(${l(n / 36 | 0)},${l((n / 6 | 0) % 6)},${l(n % 6)})`;
}
const QUAD = { '▘': 1, '▝': 2, '▖': 4, '▗': 8, '▀': 3, '▄': 12, '▌': 5, '▐': 10, '█': 15, '▙': 13, '▛': 7, '▜': 11, '▟': 14, '▚': 9, '▞': 6 };
// arms: left, right, up, down (1 thin, 2 heavy)
const BOX = { '─': [1,1,0,0], '━': [2,2,0,0], '│': [0,0,1,1], '┃': [0,0,2,2], '┌': [0,1,0,1], '┐': [1,0,0,1], '└': [0,1,1,0], '┘': [1,0,1,0], '├': [0,1,1,1], '┤': [1,0,1,1], '┬': [1,1,0,1], '┴': [1,1,1,0], '┼': [1,1,1,1], '╸': [2,0,0,0], '╺': [0,2,0,0], '╴': [1,0,0,0], '╶': [0,1,0,0] };
function glyph(ch, x, y, fg) {
  const x0 = Math.floor(x), x1 = Math.ceil(x + CW), w = x1 - x0;
  g.fillStyle = fg;
  if (ch in QUAD) { const m = QUAD[ch], hw = w / 2, hh = CH / 2;
    if (m === 15) return g.fillRect(x0, y, w, CH + .5);
    [[1, 0, 0], [2, 1, 0], [4, 0, 1], [8, 1, 1]].forEach(([b, i, j]) => m & b && g.fillRect(x0 + i * hw, y + j * hh, hw + .3, hh + .3)); return; }
  const u = ch.codePointAt(0);
  if (u >= 0x2581 && u <= 0x2587) { const h = CH * (u - 0x2580) / 8; return g.fillRect(x0, y + CH - h, w, h + .5); }
  if (u >= 0x2589 && u <= 0x258f) return g.fillRect(x0, y, w * (0x2590 - u) / 8, CH + .5);
  if (ch === '░' || ch === '▒' || ch === '▓') { g.globalAlpha *= { '░': .28, '▒': .5, '▓': .75 }[ch]; g.fillRect(x0, y, w, CH + .5); g.globalAlpha /= { '░': .28, '▒': .5, '▓': .75 }[ch]; return; }
  if (u >= 0x2800 && u <= 0x28ff) { const bits = u - 0x2800;
    [[0,0],[0,1],[0,2],[1,0],[1,1],[1,2],[0,3],[1,3]].forEach(([i, j], b) => { if (bits >> b & 1) g.fillRect(x + CW * (.14 + .46 * i), y + CH * (.07 + .235 * j), CW * .3, CW * .3); }); return; }
  const mx = x + CW / 2, my = y + CH / 2;
  if (ch === '╌') { g.fillRect(x + 1, my - 1, CW / 2 - 2.5, 2); g.fillRect(mx + 1, my - 1, CW / 2 - 2.5, 2); return; }
  if ('╭╮╯╰'.includes(ch)) {
    g.strokeStyle = fg; g.lineWidth = 1.6; g.beginPath();
    const ex = '╭╰'.includes(ch) ? x1 : x0, ey = '╭╮'.includes(ch) ? y + CH : y;
    g.moveTo(mx, ey); g.quadraticCurveTo(mx, my, ex, my); g.stroke(); return;
  }
  if (ch in BOX) { const [l, r, up, dn] = BOX[ch], t = n => n === 2 ? 3.6 : 1.6;
    if (l) g.fillRect(x0, my - t(l) / 2, CW / 2 + 1, t(l));
    if (r) g.fillRect(mx - 1, my - t(r) / 2, x1 - mx + 1, t(r));
    if (up) g.fillRect(mx - t(up) / 2, y, t(up), CH / 2 + 1);
    if (dn) g.fillRect(mx - t(dn) / 2, my - 1, t(dn), CH / 2 + 1.5);
    return; }
  g.fillText(ch, x, my + 1);
}
function grid(rows, ox, oy) {
  g.textBaseline = 'middle'; g.textAlign = 'left';
  rows.forEach((row, r) => row.forEach(([ch, s], c) => {
    const x = ox + c * CW, y = oy + r * CH; let fg = s.f || '#d9d2d0', bg = s.g;
    if (s.v) [fg, bg] = [bg || BG, fg];
    if (bg) { g.fillStyle = bg; g.fillRect(Math.floor(x), y, Math.ceil(x + CW) - Math.floor(x), CH + .5); }
    if (ch === ' ') return;
    g.globalAlpha = s.d ? .6 : 1;
    g.font = `${s.i ? 'italic ' : ''}${s.b ? 700 : 400} 22px Term`;
    glyph(ch, x, y, fg);
    if (s.u) g.fillRect(x, y + CH - 4, CW, 1.5);
    g.globalAlpha = 1;
  }));
}
const cache = new Map();
function tuiRows(t) {
  const f = TUI.frames; let lo = 0, hi = f.length - 1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; f[m][0] <= t ? lo = m : hi = m - 1; }
  if (!cache.has(lo)) cache.set(lo, parse(f[lo][1]));
  return cache.get(lo);
}

// ---------- windows ----------
function frameWindow(title, dy) {
  const { x, y, w, bar, h } = WIN;
  g.save(); g.shadowColor = 'rgba(0,0,0,.85)'; g.shadowBlur = 60; g.shadowOffsetY = 24;
  g.fillStyle = BG; g.beginPath(); g.roundRect(x, y + dy, w, h + bar, 14); g.fill(); g.restore();
  g.fillStyle = '#1d1315'; g.beginPath(); g.roundRect(x, y + dy, w, bar, [14, 14, 0, 0]); g.fill();
  g.fillStyle = '#a2908e'; g.font = '500 18px Sans'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText(title, x + w / 2, y + dy + bar / 2 + 1);
  g.strokeStyle = 'rgba(244,242,241,.14)'; g.lineWidth = 1; g.beginPath(); g.roundRect(x, y + dy, w, h + bar, 14); g.stroke();
}
function inside(dy, fn) {
  const { x, y, w, bar, h } = WIN;
  g.save(); g.beginPath(); g.roundRect(x, y + bar + dy, w, h, [0, 0, 14, 14]); g.clip(); fn(x, y + bar + dy); g.restore();
}
function browser(t) {
  frameWindow('monabji.github.io/blood-transfusion', 0);
  inside(0, (x, y) => g.drawImage(t < T.copy ? IMG.before : IMG.after, x, y, WIN.w, WIN.h));
}
function terminal(t, dy) {
  frameWindow(t >= T.tui ? 'transfusion' : 'Terminal', dy);
  inside(dy, (x, y) => {
    if (t >= T.tui) return grid(tuiRows(t - T.tui), x, y);
    const prompt = ['~ $ ', { f: BRIGHT, b: 1 }], plain = {}, dim = { f: '#a2908e' };
    const line = (...parts) => parts.flatMap(([s, st]) => [...s].map(ch => [ch, st]));
    const rows = [];
    rows.push(line(prompt, [t >= T.paste ? CMD : '', plain]));
    if (t >= T.run) {
      OUT.forEach((l, i) => t >= OUT_AT[i] && rows.push(line([l, l.startsWith('[') ? plain : dim])));
      const done = OUT_AT[OUT.length - 1] + 0.3;
      if (t >= done) { rows.push([]); rows.push(line(prompt, [WORD.slice(0, Math.max(0, Math.floor((t - T.key0) / T.step) + 1)), plain])); }
    }
    grid(rows, x + 14, y + 12);
    // caret
    const last = rows.length - 1;
    if (Math.floor(t * 1.8) % 2 === 0 || (t > T.key0 && t < T.enter)) { g.fillStyle = BONE; g.fillRect(x + 14 + rows[last].length * CW, y + 12 + last * CH + 2, CW, CH - 4); }
  });
}

// ---------- cursor, keys, camera, captions ----------
function track(keys, t) {
  if (t <= keys[0][0]) return keys[0].slice(1);
  for (let i = 1; i < keys.length; i++) if (t <= keys[i][0]) {
    const a = keys[i - 1], b = keys[i], k = ease((t - a[0]) / (b[0] - a[0]));
    return a.slice(1).map((v, j) => lerp(v, b[j + 1], k));
  }
  return keys[keys.length - 1].slice(1);
}
const COPY = [WIN.x + DATA.copy[0], WIN.y + WIN.bar + DATA.copy[1]];
const rowY = r => cell(1, r)[1];
const before = [[0, 1500, 980], [3.4, 1500, 980], [T.copy - 0.25, ...COPY], [T.copy + 1.6, ...COPY], [T.focus - 0.1, 900, 560], [T.paste + 0.8, 900, 560], [T.run + 1, 1300, 760], [T.key0, 1420, 800], [T.tui, ...cell(70, 33)]];
const sm = s => s[1] === undefined ? null : s;
function cursorAt(t) {
  if (t < T.tui) return track(before, t);
  const S = TUI.steps, u = t - T.tui;
  for (let i = 1; i < S.length; i++) if (u < S[i][0]) {
    const a = S[i - 1], b = S[i], start = Math.max(a[0] + 0.25, b[0] - 1.1);
    const k = ease((u - start) / (b[0] - 0.12 - start)), p = cell(a[1], a[2]), q = cell(b[1], b[2]);
    return [lerp(p[0], q[0], k), lerp(p[1], q[1], k)];
  }
  return cell(S[S.length - 1][1], S[S.length - 1][2]);
}
const CLICKS = [T.copy, T.focus, ...TUI.steps.filter(s => s[3] === 'click').map(s => T.tui + s[0])];
function cursor(t, s) {
  const [x, y] = cursorAt(t);
  let press = 1;
  for (const c of CLICKS) {
    const a = t - c;
    if (a >= 0 && a < 0.55) { g.strokeStyle = BRIGHT; g.lineWidth = 4 * (1 - a / .55); g.beginPath(); g.arc(x, y, 8 + a * 80, 0, 7); g.stroke(); }
    if (a >= -0.06 && a < 0.14) press = 0.84;
  }
  g.save(); g.translate(x, y); const k = 1.55 * press / Math.sqrt(s); g.scale(k, k);
  g.shadowColor = 'rgba(0,0,0,.7)'; g.shadowBlur = 8; g.shadowOffsetY = 3;
  const p = new Path2D('M0 0V25L6 19.5L10 29L14.5 27L10.5 18L18.5 17.5Z');
  g.fillStyle = '#fff'; g.fill(p); g.shadowColor = 'transparent'; g.strokeStyle = '#140a0b'; g.lineWidth = 1.6; g.stroke(p); g.restore();
}
function keycaps(t) {
  const show = [[T.paste - 0.55, T.paste + 0.75, T.paste, ['Ctrl', 'Shift', 'V']], [T.run - 0.45, T.run + 0.65, T.run, ['Enter']], [T.enter - 0.35, T.enter + 0.55, T.enter, ['Enter']]];
  for (const s of TUI.steps) if (s[3] && s[3] !== 'click') { const at = T.tui + s[0]; show.push([at - 0.45, at + 0.8, at, [s[3] === 'Escape' ? 'Esc' : s[3]]]); }
  if (t > T.key0 - 0.1 && t < T.enter - 0.4) { const i = Math.floor((t - T.key0) / T.step); if (i >= 0 && i < WORD.length) show.push([t - 1, t + 1, T.key0 + i * T.step, [WORD[i].toUpperCase()]]); }
  for (const [a, b, hit, keys] of show) {
    if (t < a || t > b) continue;
    const down = t >= hit && t < hit + 0.11 ? 5 : 0;
    g.globalAlpha = Math.min(1, (t - a) / .15, (b - t) / .15);
    g.font = '600 30px Sans'; const ws = keys.map(k => Math.max(74, g.measureText(k).width + 44));
    let x = W / 2 - (ws.reduce((p, q) => p + q, 0) + 14 * (keys.length - 1)) / 2;
    keys.forEach((k, i) => {
      g.fillStyle = '#5a0a12'; g.beginPath(); g.roundRect(x, 938 + 7, ws[i], 70, 12); g.fill();
      g.fillStyle = BONE; g.beginPath(); g.roundRect(x, 938 + down, ws[i], 70, 12); g.fill();
      g.fillStyle = '#140a0b'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText(k, x + ws[i] / 2, 974 + down); x += ws[i] + 14;
    });
    g.globalAlpha = 1;
  }
}
// camera: [time, focus x, focus y, zoom]
const FULL = [960, 540, 1];
const tc = u => T.tui + u;
const cam = [
  [0, ...FULL], [T.web + 1.2, ...FULL], [T.copy - 0.5, COPY[0] - 250, COPY[1], 1.6], [T.copy + 1.5, COPY[0] - 250, COPY[1], 1.6], [T.term, ...FULL],
  [T.focus, ...FULL], [T.paste - 0.3, 850, 340, 1.34], [T.run + 0.2, 850, 340, 1.34], [T.run + 1.3, 930, 430, 1.22], [T.type + 0.2, 930, 430, 1.22],
  [T.key0 - 0.1, 620, 480, 2.0], [T.enter + 0.1, 620, 480, 2.0], [T.tui + 0.6, ...FULL],
  [tc(2.2), ...FULL], [tc(3.4), 800, 672, 1.35], [tc(7.6), 800, 672, 1.35], [tc(8.8), 760, 780, 1.4], [tc(12.2), 760, 780, 1.4], [tc(13.4), ...FULL],
  [tc(20.8), ...FULL], [tc(22.0), 780, 450, 1.25], [tc(23.4), 780, 450, 1.25], [tc(24.3), ...FULL], [tc(25.4), 960, 530, 1.14], [tc(30.0), 960, 530, 1.14], [tc(31.0), ...FULL], [tc(39.5), ...FULL],
];
const captions = [
  [T.web + 0.2, T.term, '1', 'Copy the install command'],
  [T.term, T.type, '1', 'Paste it into your terminal and press Enter'],
  [T.type, T.tui, '2', 'Type transfusion and press Enter'],
];
{ const S = TUI.steps.filter(s => s[4]); S.forEach((s, i) => captions.push([T.tui + (i ? s[0] - 0.7 : 0.4), i + 1 < S.length ? T.tui + S[i + 1][0] - 0.7 : T.end, '3', s[4]])); }
function caption(t) {
  const sc = g.createLinearGradient(0, 0, 0, 175); sc.addColorStop(0, '#080203'); sc.addColorStop(.74, '#080203'); sc.addColorStop(1, 'rgba(8,2,3,0)');
  g.fillStyle = sc; g.fillRect(0, 0, W, 175);
  for (const [a, b, n, text] of captions) {
    if (t < a || t >= b) continue;
    const k = ease((t - a) / .35), out = ease((b - t) / .2); g.globalAlpha = Math.min(k, out);
    g.textBaseline = 'alphabetic'; g.textAlign = 'left';
    g.font = '50px Display'; const w = g.measureText(text).width, x = W / 2 - (w + 74) / 2, y = 88 + (1 - k) * 14;
    g.fillStyle = ART; g.beginPath(); g.roundRect(x, y - 45, 54, 58, 6); g.fill();
    g.fillStyle = BONE; g.textAlign = 'center'; g.fillText(n, x + 27, y - 1);
    g.textAlign = 'left'; g.fillText(text, x + 78, y);
    g.globalAlpha = 1;
  }
}
function backdrop() {
  g.fillStyle = '#060203'; g.fillRect(0, 0, W, H);
  const r = g.createRadialGradient(W / 2, H * .62, 80, W / 2, H * .62, 1200); r.addColorStop(0, '#3a070d'); r.addColorStop(1, 'rgba(6,2,3,0)');
  g.fillStyle = r; g.fillRect(0, 0, W, H);
}
function card(lines, alpha) {
  g.globalAlpha = alpha; backdrop(); g.textAlign = 'center'; g.textBaseline = 'alphabetic';
  for (const [text, font, color, y] of lines) { g.font = font; g.fillStyle = color; g.fillText(text, W / 2, y); }
  g.globalAlpha = 1;
}
window.render = t => {
  backdrop();
  if (t >= T.web - 0.5) {
    const [cx, cy, s] = track(cam, t);
    g.save(); g.translate(W / 2, H / 2); g.scale(s, s); g.translate(-cx, -cy);
    const slide = ease((t - T.term + 0.2) / 0.8);
    if (slide < 1) browser(t);
    if (t >= T.term - 0.2) terminal(t, (1 - slide) * 1000);
    cursor(t, s);
    g.restore();
    caption(t); keycaps(t);
  }
  const intro = 1 - ease((t - T.web + 0.5) / 0.5);
  if (intro > 0) card([['How to use', '74px Display', '#c9b9b7', 440], ['Blood Transfusion', '168px Display', BONE, 610], ['Three steps', '500 34px Sans', BRIGHT, 710]], intro);
  const outro = ease((t - T.end) / 0.6);
  if (outro > 0) card([['Blood Transfusion', '168px Display', BONE, 500], ['Free and open source', '500 38px Sans', BRIGHT, 600], ['github.com/monabji/blood-transfusion', '30px Term', '#c9b9b7', 690]], outro);
  return cv.toDataURL('image/jpeg', 0.95);
};
window.info = { total: T.total, clicks: CLICKS, keys: [T.paste, T.run, T.enter, ...[...WORD].map((_, i) => T.key0 + i * T.step), ...TUI.steps.filter(s => s[3] && s[3] !== 'click').map(s => T.tui + s[0])], whooshes: [T.web - 0.4, T.term - 0.15, T.tui, T.end] };
