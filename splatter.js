/* One star, in seconds: it leaves the button, grows spikes, bursts, hangs in slow motion while the
   view swings around it, hits the glass, runs down, opens the link and drains away. */
const SPIKE = 0.8, BURST = 1.25, SLOW = 1.35, SLAM = 2.0, OPEN = 3.1, DRAIN = 3.25, END = 5.3;
const EDGE = 0.3;

const QUAD = `#version 300 es
layout(location=0) in vec4 box; layout(location=1) in vec3 turn;
uniform vec2 size; out vec2 q; out float force;
void main(){
  q = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2. - 1.;
  vec2 s = q * box.zw, p = box.xy + vec2(s.x*turn.x - s.y*turn.y, s.x*turn.y + s.y*turn.x);
  force = turn.z;
  gl_Position = vec4(p / size * vec2(2,-2) + vec2(-1,1), 0, 1);
}`;
const DROP = `#version 300 es
precision highp float; in vec2 q; in float force; out vec4 o;
void main(){ float k = max(0., 1. - dot(q,q)); o = vec4(k*k*force, 0, 0, 1); }`;
const FULL = `#version 300 es
void main(){ gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4. - 1., 0, 1); }`;
const LOOK = `#version 300 es
precision highp float;
uniform sampler2D air, glass; uniform vec2 res; uniform float dpr, time, drain, dim, flash;
uniform vec4 star; uniform vec3 pose; uniform vec2 burst; out vec4 o;

float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1,311.7))) * 43758.5453); }
float noise(vec2 p){ vec2 i=floor(p), f=fract(p); f=f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x), mix(hash(i+vec2(0,1)),hash(i+1.),f.x), f.y); }

/* A dark studio: one big window, a thin strip light and a red floor */
vec3 room(vec3 r){
  vec3 c = mix(vec3(.13,.004,.012), vec3(.03,.002,.006), smoothstep(-.7,.5,r.y));
  float w = max(abs(r.x + .42) - .24, abs(r.y - .5) - .2), s = max(abs(r.x - .74) - .035, abs(r.y - .05) - .5);
  c += vec3(1.,.93,.9) * smoothstep(.06, -.03, w) * 1.1;
  c += vec3(1.,.8,.78) * smoothstep(.04, -.02, s) * .8;
  return c;
}
vec3 blood(vec3 n, vec3 v, float thick){
  float up = clamp(dot(n, normalize(vec3(-.4,.6,.7))), 0., 1.), rim = pow(1. - clamp(dot(n,v),0.,1.), 4.);
  vec3 body = mix(vec3(.74,.012,.035), vec3(.3,.0,.014), clamp(thick,0.,1.));
  return body * (.28 + .85*up) + room(reflect(-v, n)) * (.3 + .7*rim) + vec3(.35,.01,.02)*rim;
}

/* The star as a solid */
mat3 spin(vec3 a){ vec3 c=cos(a), s=sin(a);
  return mat3(c.y,0,-s.y, 0,1,0, s.y,0,c.y) * mat3(1,0,0, 0,c.x,s.x, 0,-s.x,c.x) * mat3(c.z,s.z,0, -s.z,c.z,0, 0,0,1); }
float flat5(vec2 p, float r, float rf){
  const vec2 k1 = vec2(.809016994375,-.587785252292), k2 = vec2(-k1.x,k1.y);
  p.x = abs(p.x); p -= 2.*max(dot(k1,p),0.)*k1; p -= 2.*max(dot(k2,p),0.)*k2; p.x = abs(p.x); p.y -= r;
  vec2 ba = rf*vec2(-k1.y,k1.x) - vec2(0,1); float h = clamp(dot(p,ba)/dot(ba,ba), 0., r);
  return length(p-ba*h) * sign(p.y*ba.x - p.x*ba.y);
}
float solid(vec3 p, float spikes){
  float d2 = flat5(p.xy, .86, .47);
  float d = length(vec2(max(d2 + .02, 0.), p.z)) - .12 - .55*clamp(-d2, 0., .4);
  d += .018*sin(p.x*9. + time*7.)*sin(p.y*8. - time*6.)*sin(p.z*9. + time*5.);
  if (spikes > 0.) { vec3 a = normalize(p + 1e-4); float c = sin(a.x*15.+time*3.)*sin(a.y*15.-time*2.)*sin(a.z*15.); d -= spikes*.42*pow(abs(c), 3.); }
  return d * .55;
}

float level(vec2 p){
  vec2 u = p / res; float n = noise(vec2(u.x*17., 3.)) * .7 + noise(vec2(u.x*60., 9.)) * .3;
  float gone = clamp(drain*1.9 - (1.-u.y)*.75 - n*.2, 0., 1.);
  float g = texture(glass, u + vec2(0, drain*drain*.3*(.3 + n))).r;
  return texture(air, u).r + g - gone*1.1;
}
float dome(vec2 p){ return sqrt(clamp((min(level(p), 1.35) - ${EDGE}) / 1.05, 0., 1.)); }

void main(){
  vec2 p = gl_FragCoord.xy; vec4 c = vec4(0,0,0,dim);
  float far = length(p - burst) / min(res.x, res.y);
  c.rgb += vec3(.8,.02,.04) * (flash*.75*exp(-far*far*9.) + dim*.2*exp(-far*far*7.));

  float shade = smoothstep(${EDGE}, ${EDGE + 0.25}, level(p + vec2(-5,9)*dpr)) * .5;
  c = vec4(c.rgb*(1.-shade), c.a + (1.-c.a)*shade);

  vec2 q = (p - star.xy) / star.z;
  if (star.z > 0. && dot(q,q) < 2.6) {
    mat3 m = spin(pose); vec3 ro = vec3(0,0,4) * m, rd = normalize(vec3(q,-4)) * m;
    float t = 2.4, d = 1., near = 9.;
    for (int i=0; i<72; i++) { d = solid(ro + rd*t, star.w); near = min(near, d); if (d < .0015 || t > 5.8) break; t += d; }
    if (d < .004) {
      vec3 h = ro + rd*t; vec2 e = vec2(.006,-.006);
      vec3 n = normalize(e.xyy*solid(h+e.xyy,star.w) + e.yyx*solid(h+e.yyx,star.w) + e.yxy*solid(h+e.yxy,star.w) + e.xxx*solid(h+e.xxx,star.w));
      c = vec4(blood(m*n, m*-rd, .35 + .5*(m*n).z), 1);
    } else { float a = smoothstep(2.4/star.z, 0., near); c = mix(c, vec4(.3,0,.015,1), a); }
  }

  float h = level(p);
  if (h > ${EDGE}) {
    float e = 1.5*dpr;
    vec2 g = vec2(dome(p+vec2(e,0)) - dome(p-vec2(e,0)), dome(p+vec2(0,e)) - dome(p-vec2(0,e))) / (2.*e);
    vec3 n = normalize(vec3(-g*15.*dpr, 1));
    float a = smoothstep(${EDGE}, ${EDGE + 0.07}, h);
    c = mix(c, vec4(blood(n, vec3(0,0,1), dome(p)*1.1), 1), a);
  }
  o = vec4(min(c.rgb, vec3(c.a)), c.a);
}`;

const ease = (x) => { x = Math.min(1, Math.max(0, x)); return x * x * (3 - 2 * x); };
const some = (a, b) => a + Math.random() * (b - a);

const engine = (canvas) => {
  const gl = canvas.getContext("webgl2", { premultipliedAlpha: true, antialias: false, powerPreference: "high-performance" });
  if (!gl || !(gl.getExtension("EXT_color_buffer_float") || gl.getExtension("EXT_color_buffer_half_float"))) return null;
  const program = (...src) => {
    const p = gl.createProgram();
    src.forEach((s, i) => { const x = gl.createShader(i ? gl.FRAGMENT_SHADER : gl.VERTEX_SHADER); gl.shaderSource(x, s); gl.compileShader(x); gl.attachShader(p, x); });
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw Error([gl.getProgramInfoLog(p), ...gl.getAttachedShaders(p).map((x) => gl.getShaderInfoLog(x))].join(" "));
    const at = {};
    for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i--;) { const { name } = gl.getActiveUniform(p, i); at[name] = gl.getUniformLocation(p, name); }
    return [p, at];
  };
  const [drop, dropAt] = program(QUAD, DROP), [look, lookAt] = program(FULL, LOOK);
  const w = canvas.width, h = canvas.height, lw = w >> 1, lh = h >> 1;
  const layer = () => {
    const tex = gl.createTexture(), fbo = gl.createFramebuffer();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.R16F, lw, lh);
    for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
    for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, k, gl.LINEAR);
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw Error("no float target");
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    return { tex, fbo };
  };
  const air = layer(), glass = layer(), vao = gl.createVertexArray(), none = gl.createVertexArray(), buf = gl.createBuffer();
  gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  [[4, 0], [3, 16]].forEach(([n, off], i) => { gl.enableVertexAttribArray(i); gl.vertexAttribPointer(i, n, gl.FLOAT, false, 28, off); gl.vertexAttribDivisor(i, 1); });
  const stamp = (to, list, size, how, wipe) => {
    gl.bindFramebuffer(gl.FRAMEBUFFER, to.fbo); gl.viewport(0, 0, lw, lh);
    if (wipe) gl.clear(gl.COLOR_BUFFER_BIT);
    if (!list.length) return;
    gl.useProgram(drop); gl.bindVertexArray(vao); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(list), gl.STREAM_DRAW);
    gl.uniform2f(dropAt.size, ...size);
    gl.enable(gl.BLEND); gl.blendEquation(how); gl.blendFunc(gl.ONE, gl.ONE);
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, list.length / 7);
    gl.disable(gl.BLEND);
  };
  return {
    fly: (list, size) => stamp(air, list, size, gl.FUNC_ADD, true),
    stick: (list, size) => stamp(glass, list, size, gl.MAX, false),
    paint: (u) => {
      gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.viewport(0, 0, w, h);
      gl.useProgram(look); gl.bindVertexArray(none);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, air.tex);
      gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, glass.tex);
      gl.uniform1i(lookAt.air, 0); gl.uniform1i(lookAt.glass, 1); gl.uniform2f(lookAt.res, w, h);
      for (const k in u) { const v = [u[k]].flat(); gl["uniform" + v.length + "f"](lookAt[k], ...v); }
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    close: () => gl.getExtension("WEBGL_lose_context")?.loseContext(),
  };
};

let hurry = null;

/* Plays once from the star in `link`, and calls `open` when the glass is covered. */
export const bleed = (link, open) => {
  if (hurry) return hurry();
  const canvas = document.createElement("canvas"), W = innerWidth, H = innerHeight, M = Math.min(W, H);
  const dpr = Math.min(devicePixelRatio || 1, 1.5), size = [W, H];
  canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  canvas.className = "splatter"; canvas.setAttribute("aria-hidden", "true");
  let gpu = null;
  try { gpu = engine(canvas); } catch (e) { console.warn(e); }
  if (!gpu) return open();
  document.body.append(canvas);

  const icon = link.querySelector("svg").getBoundingClientRect();
  const from = [icon.x + icon.width / 2, icon.y + icon.height / 2, icon.width / 2], to = [W / 2, H * 0.48, M * 0.27];
  const deep = M * 1.1, pane = deep * 0.62;
  let t = 0, last = 0, slow = 0, drops = null, opened = false, frame = 0;
  const fresh = [], runs = [], main = document.querySelector("main");
  const sprite = (list, x, y, a, b, angle, force) => list.push(x, y, a * 1.45, b * 1.45, Math.cos(angle), Math.sin(angle), force);
  const go = () => { if (!opened) { opened = true; open(); } };
  hurry = go;
  link.classList.add("gone");
  const finish = () => {
    go(); cancelAnimationFrame(frame); gpu.close(); canvas.remove(); main.classList.remove("hit");
    link.classList.remove("gone"); link.classList.add("lit"); hurry = null;
  };

  /* The star comes apart into drops, each thrown from where it was */
  const explode = () => {
    drops = [];
    while (drops.length < 720) {
      const a = some(0, 6.283), k = Math.abs(((a / 6.283 * 5) % 1) - 0.5) * 2, r = Math.sqrt(Math.random()) * (0.42 + 0.5 * k * k);
      const at = [Math.sin(a) * r, -Math.cos(a) * r, some(-0.2, 0.2)];
      const d = [at[0] * 1.5 + some(-0.75, 0.75), at[1] * 1.5 + some(-0.75, 0.75), some(-0.4, 2.4)];
      const n = Math.hypot(...d), v = M * some(0.7, 2.7) / n;
      drops.push({ p: at.map((x) => x * to[2]), v: d.map((x) => x * v), r: M * (0.0035 + 0.024 * Math.random() ** 4) });
    }
  };
  /* A drop lands: a body, lobes, streaks away from the middle and flecks further out */
  const land = (x, y, r) => {
    const out = Math.atan2(y - to[1], x - to[0]), push = Math.min(1, Math.hypot(x - to[0], y - to[1]) / M), bits = [];
    bits.push([0, 0, r * (1 + push * 0.5), r, out, 1.25]);
    for (let i = 0; i < 7; i++) { const a = some(0, 6.283), d = r * some(0.45, 1.05); bits.push([Math.cos(a) * d, Math.sin(a) * d, r * some(0.3, 0.7), r * some(0.3, 0.6), some(0, 3), 0.95]); }
    const flecks = r > M * 0.012 ? 20 : 5;
    for (let i = 0; i < flecks; i++) {
      const ahead = Math.random() < 0.35 + 0.5 * push, a = ahead ? out + some(-0.45, 0.45) : some(0, 6.283);
      const d = r * (1.25 + (ahead ? 4.5 : 2.2) * Math.random() ** 1.6), s = r * (0.035 + 0.16 * Math.random() ** 2);
      bits.push([Math.cos(a) * d, Math.sin(a) * d, s * (ahead ? some(1, 3) : some(1, 1.4)), s, a, 0.9]);
    }
    fresh.push({ x, y, bits, age: 0 });
    if (r > M * 0.016 && runs.length < 70 && Math.random() < 0.75) {
      const w = Math.min(r * 0.24, M * 0.011) * some(0.7, 1.2);
      runs.push({ x: x + some(-0.4, 0.4) * r, y: y + r * 0.4, w, left: r * some(3, 13), v: 0, wait: some(0.05, 0.6), seed: some(0, 99) });
    }
  };

  const tick = (now) => {
    const gap = last ? (now - last) / 1000 : 1 / 60, dt = Math.min(0.1, gap); last = now; t += dt;
    /* A machine that cannot keep up gets the link instead of a slideshow */
    slow = gap > 0.09 ? slow + 1 : 0;
    if (slow > 7) return finish();
    const air = [], wet = [];
    if (t >= BURST && !drops) { explode(); main.classList.add("hit"); }
    if (drops) {
      const rate = t < SLOW ? 1 : t < SLAM ? 0.09 : 1.45, step = dt * rate;
      const turn = 0.95 * ease((t - SLOW + 0.05) / (SLAM - SLOW)), c = Math.cos(turn), s = Math.sin(turn);
      drops = drops.filter((d) => {
        d.v[1] += M * 1.5 * step;
        const old = d.seen;
        for (let i = 0; i < 3; i++) d.p[i] += d.v[i] * step;
        const x = d.p[0] * c + d.p[2] * s, z = d.p[2] * c - d.p[0] * s, k = deep / (deep - Math.min(z, pane));
        const sx = to[0] + x * k, sy = to[1] + d.p[1] * k, r = d.r * k;
        if (z >= pane) { if (sx > -r && sx < W + r && sy > -r && sy < H + r) land(sx, sy, Math.min(r * 1.25, M * 0.085)); return false; }
        if (sy > H + 60 || z < -deep * 4) return false;
        const vx = old ? sx - old[0] : 0, vy = old ? sy - old[1] : 0, long = Math.min(r * 2.2, Math.hypot(vx, vy) * 0.5);
        sprite(air, sx, sy, r + long, r * (1 - 0.25 * Math.min(1, long / r / 2)), Math.atan2(vy, vx), 1);
        d.seen = [sx, sy];
        return true;
      });
    }
    for (let i = fresh.length; i--;) {
      const f = fresh[i]; f.age += dt;
      const g = 1 - (1 - Math.min(1, f.age / 0.13)) ** 3;
      for (const [x, y, a, b, turn, force] of f.bits) sprite(wet, f.x + x * g, f.y + y * g, a * g, b * g, turn, force);
      if (f.age > 0.13) fresh.splice(i, 1);
    }
    for (let i = runs.length; i--;) {
      const r = runs[i];
      if ((r.wait -= dt) > 0) continue;
      const pull = Math.max(0.12, Math.sin(t * 2.3 + r.seed) * 0.6 + 0.7) * (M * 0.05 + r.w * 26);
      r.v += (pull - r.v) * Math.min(1, dt * 5);
      const go = r.v * dt; r.y += go; r.left -= go; r.x += Math.sin(r.y * 0.045 + r.seed) * go * 0.13;
      sprite(wet, r.x, r.y, r.w * 0.6, r.w * 0.6 + go, 0, 0.72);
      sprite(air, r.x, r.y, r.w, r.w * 1.35, 0, 0.8);
      if (r.left < 0 || r.y > H + 20) { sprite(wet, r.x, r.y, r.w, r.w * 1.35, 0, 1); runs.splice(i, 1); }
    }
    gpu.stick(wet, size); gpu.fly(air, size);

    const k = ease(t / 0.85), up = Math.sin(k * Math.PI) * M * 0.07, spikes = ease((t - SPIKE) / (BURST - SPIKE)), shake = spikes * spikes * M * 0.007;
    const big = from[2] + (to[2] - from[2]) * k ** 1.4, squeeze = 1 - 0.2 * spikes;
    gpu.paint({
      dpr, time: t, drain: Math.max(0, (t - DRAIN) / (END - DRAIN)),
      dim: 0.62 * ease(t / 0.6) * (1 - ease((t - SLAM) / 0.5)), flash: t < BURST ? 0 : Math.exp((BURST - t) * 5),
      burst: [to[0] * dpr, (H - to[1]) * dpr],
      star: [(from[0] + (to[0] - from[0]) * k + some(-shake, shake)) * dpr, (H - (from[1] + (to[1] - from[1]) * k - up) + some(-shake, shake)) * dpr, drops ? 0 : big * squeeze * dpr, spikes],
      pose: [Math.sin(k * Math.PI) * 0.5 + 0.12, k * 6.283 - 0.35 * k + spikes * 0.7, (1 - k) * 0.4 * Math.sin(k * 9)],
    });
    if (t >= OPEN) go();
    if (t > OPEN) { link.classList.remove("gone"); link.classList.add("lit"); }
    if (t < END) frame = requestAnimationFrame(tick);
    else finish();
  };
  frame = requestAnimationFrame(tick);
};
