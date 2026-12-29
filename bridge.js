(() => {
const html = document.documentElement, base = html.dataset.base;
const $$ = (q, r = document) => [...r.querySelectorAll(q)];

/* Calling into Blood */
const enc = new TextEncoder(), dec = new TextDecoder();
let mod, blood, out = 0, room = 1 << 18;
const start = async () => { blood = (await WebAssembly.instantiate(mod, {})).exports; blood.__wasm_call_ctors?.(); out = 0; };
const put = (s) => {
  const b = enc.encode(s);
  if (!b.length) return [0, 0];
  const p = blood.blood_alloc(b.length, 16) >>> 0;
  new Uint8Array(blood.memory.buffer).set(b, p);
  return [p, b.length];
};
const render = (...args) => {
  const sent = args.map(put);
  for (;;) {
    out ||= blood.blood_alloc(room, 16) >>> 0;
    const n = blood.bt_render(...sent.flat(), out, room) >>> 0;
    if (n <= room) {
      const text = dec.decode(new Uint8Array(blood.memory.buffer, out, n));
      sent.forEach(([p, len]) => p && blood.blood_free(p, len));
      return text;
    }
    blood.blood_free(out, room); out = 0; room = n * 2;
  }
};

/* Changing only what differs, so focus and scroll positions stay put */
const morph = (a, b) => {
  if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) return a.replaceWith(b);
  if (a.nodeType !== 1) { if (a.data !== b.data) a.data = b.data; return; }
  for (const { name, value } of b.attributes) if (a.getAttribute(name) !== value) a.setAttribute(name, value);
  for (const { name } of [...a.attributes]) if (!b.hasAttribute(name)) a.removeAttribute(name);
  const x = [...a.childNodes], y = [...b.childNodes];
  y.forEach((n, i) => (x[i] ? morph(x[i], n) : a.append(n)));
  x.slice(y.length).forEach((n) => n.remove());
};

/* Opens a pane a few lines above the first thing that was cut */
const show = (pre) => {
  const cut = pre.querySelector("s, mark");
  pre.scrollTo(0, cut ? pre.scrollTop + cut.getClientRects()[0].top - pre.getBoundingClientRect().top - 90 : 0);
};

/* Exhibits: a form holds the state, Blood turns the state into HTML */
const exhibit = (el) => {
  const form = el.querySelector("form"), target = el.querySelector("[data-out]"), box = document.createElement("template");
  let queued = 0, fresh = false;
  const draw = () => {
    queued = 0;
    const data = new FormData(form);
    try { box.innerHTML = render(el.dataset.view, new URLSearchParams(data).toString(), ""); }
    catch { start(); return; }
    const next = target.cloneNode(false);
    next.append(box.content);
    morph(target, next);
    if (fresh) $$("pre", target).forEach(show);
    fresh = false;
  };
  const ask = () => { queued ||= requestAnimationFrame(draw); };
  const set = (from) => {
    for (const [k, v] of new URLSearchParams(from)) if (form.elements[k]) form.elements[k].value = v;
    fresh = true;
    ask();
  };
  const follow = () => { if (form.elements.hash) { form.elements.hash.value = location.hash.slice(1); ask(); } };
  addEventListener("hashchange", follow);
  follow();
  form.addEventListener("submit", (e) => e.preventDefault());
  form.addEventListener("input", ask);
  el.addEventListener("click", (e) => {
    const hit = e.target.closest("[data-set]");
    if (hit) set(hit.dataset.set);
  });
};

/* Things that need no Blood */
document.addEventListener("click", async (e) => {
  const c = e.target.closest("[data-copy]"), f = e.target.closest("[data-film]");
  if (c) {
    const label = c.textContent;
    try { await navigator.clipboard.writeText(c.closest("[data-copybox]").querySelector("code").textContent); c.textContent = "Copied"; }
    catch { c.textContent = "Selected"; getSelection().selectAllChildren(c.closest("[data-copybox]").querySelector("code")); }
    setTimeout(() => { c.textContent = label; }, 1600);
  }
  if (f) { const box = f.parentElement, v = box.querySelector(".full"); box.classList.add("on"); box.querySelector(".tease").pause(); v.play(); v.focus({ preventScroll: true }); }
});

/* The picture on Home loops. It rests when it is out of sight, paused, or motion is unwelcome */
$$("video[data-loop]").forEach((v) => {
  const button = document.querySelector("[data-still]");
  let still = matchMedia("(prefers-reduced-motion: reduce)").matches, seen = true;
  const go = () => { if (still || !seen) v.pause(); else v.play().catch(() => {}); button.textContent = still ? "Play" : "Pause"; };
  if (still) { v.removeAttribute("autoplay"); v.load(); }
  button.addEventListener("click", () => { still = !still; go(); });
  new IntersectionObserver((e) => { seen = e[0].isIntersecting; go(); }).observe(v);
  go();
});

/* Silent clips play once when they come into view and rest on their last frame */
$$("video[data-end]").forEach((v) => {
  const rest = () => { v.pause(); v.removeAttribute("autoplay"); v.poster = v.dataset.end; v.load(); };
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return rest();
  new IntersectionObserver((seen, io) => { if (seen[0].isIntersecting) { io.disconnect(); v.play().catch(rest); } }, { threshold: 0.35 }).observe(v);
});

/* The star on Home bleeds before it opens GitHub. Its script loads once someone goes near it */
$$("[data-star]").forEach((a) => {
  const load = () => import(new URL(base + "splatter.js", document.baseURI));
  const open = () => { const tab = window.open(a.href, "_blank"); if (tab) tab.opener = null; else location.href = a.href; };
  const near = () => { load().catch(() => {}); };
  a.addEventListener("pointerenter", near, { once: true });
  a.addEventListener("focus", near, { once: true });
  a.addEventListener("click", (e) => {
    if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    e.preventDefault();
    load().then((m) => m.bleed(a, open)).catch(open);
  });
});

(async () => {
  if (!document.querySelector("[data-view]")) return;
  mod = await WebAssembly.compileStreaming(fetch(base + "transfusion.wasm"));
  await start();
  html.classList.add("alive");
  $$("[data-view]").forEach(exhibit);
})();
})();
