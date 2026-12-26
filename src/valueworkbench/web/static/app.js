"use strict";
/* Draws the mirrored window (see web/mirror.py). The server sends plain descriptions of widgets; this file
   turns each into HTML and sends back taps and typing. No framework, no build step. */

const nodes = new Map();          // id -> {d: data, el: element}
let root = null, ws = null, seq = 0, acked = 0, slowTimer = 0, retry = 0;
let lastPoint = {x: 200, y: 120};
const $ = (s, el = document) => el.querySelector(s);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
};
const touch = matchMedia("(pointer: coarse)");

/* ---------- connection ---------- */
function connect() {
  if (ws && ws.readyState < 2) return;
  ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  ws.onmessage = (e) => receive(JSON.parse(e.data));
  ws.onopen = () => { retry = 0; };
  ws.onclose = async (e) => {
    if (document.hidden) return;
    $("#link").hidden = false;
    if (e.code === 4401 || e.code === 1006) {
      // signed out, or the server is restarting: find out which
      try { const r = await fetch("/", {redirect: "manual"}); if (r.type === "opaqueredirect") { location.href = "/login"; return; } }
      catch { /* offline */ }
    }
    setTimeout(connect, Math.min(8000, 500 * 2 ** retry++));
  };
}
let hideTimer = 0;
document.addEventListener("visibilitychange", () => {
  clearTimeout(hideTimer);
  if (document.hidden) {
    commitActive();
    hideTimer = setTimeout(() => ws && ws.close(), 120000);     // let the server sleep when you're away
  } else connect();
});
addEventListener("online", connect);
addEventListener("pagehide", commitActive);

function send(m) {
  if (!ws || ws.readyState !== 1) { toast("Not connected. That change wasn't sent."); return false; }
  m.seq = ++seq;
  ws.send(JSON.stringify(m));
  if (m.a !== "size" && m.a !== "mm" && m.a !== "ml") {
    clearTimeout(slowTimer);
    slowTimer = setTimeout(() => { if (acked < seq) document.body.classList.add("busy"); }, 500);
  }
  return true;
}

function receive(m) {
  if (m.seq != null && m.seq >= acked) {
    acked = m.seq;
    if (acked >= seq) { clearTimeout(slowTimer); document.body.classList.remove("busy"); }
  }
  if (m.k === "p") patch(m);
  else if (m.k === "open") openLink(m.url, m.name);
  else if (m.k === "copy") copyText(m.text);
  else if (m.k === "dl") download(m.url, m.name);
}

function patch(m) {
  if (m.full) {
    // a restart or a reconnect: ids may mean something else now
    if (m.seq < seq) { acked = seq; document.body.classList.remove("busy"); }
    nodes.clear();
    $("#app").textContent = "";
    $("#tops").textContent = "";
    root = null;
    $("#link").hidden = true;
  }
  const ids = Object.keys(m.n).map(Number);
  const fresh = [];
  for (const id of ids) {
    const n = nodes.get(id);
    if (n && n.d.t === m.n[id].t && n.el) { n.old = n.d; n.d = m.n[id]; fresh.push(id); }
    else {
      const was = n && n.el;
      nodes.set(id, {d: m.n[id], el: null});
      if (was && was.isConnected) was.replaceWith(mount(id));
    }
  }
  for (const id of fresh) { const n = nodes.get(id); if (n && n.el) draw(id, n); }
  for (const id of m.x) nodes.delete(id);
  if (m.root) {
    root = m.root;
    document.title = root.title || "ValueWorkbench";
    const app = $("#app"), main = mount(root.main);
    if (app.firstChild !== main) app.replaceChildren(main);
    drawTops();
  }
  chrome();
}

/* ---------- building ---------- */
function mount(id) {
  const n = nodes.get(id);
  if (!n) return el("span");
  if (!n.el) {
    const make = MAKE[n.d.t] || MAKE.box;
    n.el = make(id, n);
    n.el.dataset.id = id;
    draw(id, n);
  }
  return n.el;
}
function draw(id, n) {
  common(n);
  (DRAW[n.d.t] || DRAW.box)(id, n);
  n.old = n.d;
}
function common(n) {
  const d = n.d, e = n.el, o = n.old || {};
  if (d.o !== o.o || !n.old) { if (o.o) e.classList.remove("o-" + safe(o.o)); if (d.o) e.classList.add("o-" + safe(d.o)); }
  const css = (d.s || "") + (d.v === 1 && d.sc ? ";" + d.sc : "");
  if (css !== n.css) {
    n.css = css;
    if (d.t !== "tbl" && d.t !== "tree" && d.t !== "page") e.style.cssText = css;
    if (d.fw && ["btn", "in", "sp", "cb"].includes(d.t)) e.style.minWidth = d.fw + "px";
  } else if (!n.old && d.fw && ["btn", "in", "sp", "cb"].includes(d.t)) e.style.minWidth = d.fw + "px";
  e.classList.toggle("off", !!d.d);
  if (d.tip) e.dataset.tip = d.tip; else delete e.dataset.tip;
}
const safe = (s) => s.replace(/[^\w-]/g, "_");
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function fillItems(box, items, dir) {
  for (const it of items) {
    const c = item(it);
    if (!c) continue;
    if (it.s) c.style.flex = `${it.s} 1 0`;
    box.append(c);
  }
}
function item(it) {
  if (it.w != null) { const e = mount(it.w); e.style.flex = ""; return e; }
  if (it.L) return layout(it.L);
  if (it.sp) return el("i", "sp");
  if (it.sz) { const g = el("i", "gap"); g.style.flexBasis = Math.min(it.sz, 24) + "px"; return g; }
  return null;
}
function layout(L) {
  const [kind, gap, items, stretch] = L;
  if (kind === "form") {
    const f = el("div", "form");
    for (const r of items) {
      if (r.sp) { const w = el("div", "span"); w.append(item(r.sp)); f.append(w); continue; }
      const l = el("div", "fl"), v = el("div", "ff");
      if (r.l) l.append(item(r.l));
      if (r.f) v.append(item(r.f));
      if (!r.l) v.classList.add("span");
      else f.append(l);
      f.append(v);
    }
    return f;
  }
  if (kind === "grid") {
    const g = el("div", "grid");
    const cols = Math.max(1, ...items.map((i) => i.g[1] + i.g[3]));
    g.style.gridTemplateColumns = Array.from({length: cols}, (_, c) => (stretch && stretch[c]) ? `minmax(0,${stretch[c]}fr)` : "auto").join(" ");
    if (!(stretch || []).some(Boolean)) g.style.gridTemplateColumns = `repeat(${cols}, minmax(0, auto))`;
    for (const it of items) {
      const e = item(it);
      if (!e) continue;
      const cell = el("div", "gc");
      cell.style.gridArea = `${it.g[0] + 1} / ${it.g[1] + 1} / span ${it.g[2]} / span ${it.g[3]}`;
      cell.append(e);
      g.append(cell);
    }
    return g;
  }
  const b = el("div", kind === "h" ? "row" : "col");
  if (gap >= 0) b.style.setProperty("--g", Math.max(kind === "h" ? 4 : 2, gap) + "px");
  fillItems(b, items, kind);
  return b;
}

/* ---------- typing: commit rules shared by every box ---------- */
let active = null;               // {commit()} for the box being typed in
function commitActive() { if (active) { const a = active; active = null; a.commit(); } }

function wireText(input, id, opts = {}) {
  let timer = 0, sentV = null;
  const push = (fin, enter) => {
    clearTimeout(timer);
    const v = input.value;
    if (!fin && v === sentV) return;
    if (fin && !input.dirty && !enter) return;
    sentV = v;
    if (fin) input.dirty = false;
    send({a: "text", i: id, v, ...(fin ? {fin: 1} : {}), ...(enter ? {enter: 1} : {})});
  };
  input.addEventListener("focus", () => { sentV = input.value; active = {commit: () => push(true)}; if (opts.select && !input.readOnly) setTimeout(() => input.select(), 0); });
  input.addEventListener("input", () => {
    input.dirty = true;
    if (opts.live) { clearTimeout(timer); timer = setTimeout(() => push(false), opts.live); }
  });
  input.addEventListener("blur", () => { active = null; push(true); const n = nodes.get(id); if (n) setTimeout(() => n.el && document.activeElement !== input && DRAW[n.d.t](id, n), 600); });
  if (!opts.multi) input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); push(true, true); if (touch.matches || opts.blur) input.blur(); }
    if (e.key === "Escape") { input.dirty = false; input.value = nodes.get(id)?.d.v ?? ""; input.blur(); }
    if (opts.step && (e.key === "ArrowUp" || e.key === "ArrowDown")) { e.preventDefault(); push(true); input.dirty = false; send({a: "step", i: id, v: e.key === "ArrowUp" ? 1 : -1}); input.stepping = true; }
  });
}
const editing = (input) => document.activeElement === input && input.dirty;

/* ---------- widgets ---------- */
const MAKE = {
  box: () => el("div", "box"),
  lab: (id) => {
    const e = el("div", "lab");
    e.addEventListener("click", (ev) => {
      const a = ev.target.closest("a");
      const n = nodes.get(id);
      if (a) { ev.preventDefault(); const h = a.getAttribute("href") || ""; if (/^https?:/i.test(h)) window.open(h, "_blank", "noopener"); else send({a: "link", i: id, v: h}); }
      else if (n && n.d.ck) send({a: "click", i: id});
    });
    return e;
  },
  btn: (id) => {
    const b = el("button", "btn");
    b.type = "button";
    b.addEventListener("pointerdown", (e) => { if (noteFocus()) e.preventDefault(); });    // keep the note's selection
    b.addEventListener("click", (e) => { point(e); if (noteFocus()) noteFlush(); else commitActive(); send({a: "click", i: id}); });
    return b;
  },
  chk: (id) => {
    const l = el("label", "chk"), i = el("input");
    i.type = "checkbox";
    i.addEventListener("change", () => send({a: "click", i: id}));
    l.append(i, el("span"));
    return l;
  },
  cb: (id, n) => {
    if (n.d.e != null) {
      const w = el("span", "combo"), i = el("input", "in"), dl = el("datalist");
      dl.id = "dl" + id;
      i.setAttribute("list", dl.id);
      wireText(i, id);
      w.append(i, dl);
      return w;
    }
    const s = el("select", "cb");
    s.addEventListener("pointerdown", () => { if (noteFocus()) noteFlush(); });
    s.addEventListener("change", () => { if (noteFocus()) noteFlush(); send({a: "pick", i: id, v: s.selectedIndex}); });
    return s;
  },
  in: (id, n) => { const i = el("input", "in"); i.type = n.d.pw ? "password" : n.d.col ? "color" : "text"; i.autocomplete = "off"; i.autocapitalize = n.d.o === "Command" ? "characters" : "sentences"; i.spellcheck = n.d.o !== "Command"; if (n.d.o === "Command") i.enterKeyHint = "go"; wireText(i, id, {live: 300}); return i; },
  sp: (id) => { const i = el("input", "in num"); i.type = "text"; i.inputMode = "decimal"; i.autocomplete = "off"; wireText(i, id, {select: true, step: true}); return i; },
  ta: (id, n) => { const t = el("textarea", "ta"); wireText(t, id, {live: 400, multi: true}); return t; },
  rt: (id, n) => makeNote(id, n),
  tabs: () => { const e = el("div", "tabs"); e.append(el("div", "tabbar"), el("div", "tabbody")); return e; },
  split: () => el("div", "split"),
  status: () => el("div", "statusline"),
  cv: (id, n) => makeChart(id, n),
  tbl: (id, n) => makeTable(id, n),
  tree: (id, n) => makeTree(id, n),
  list: (id, n) => makeList(id, n),
  page: () => el("div", "page"),
  dock: (id) => {
    const s = el("section", "panel"), h = el("header"), t = el("h2"), x = el("button", "hide", "–");
    x.type = "button";
    x.title = "Hide this panel (bring it back from Panels)";
    x.setAttribute("aria-label", "Hide panel");
    x.addEventListener("click", () => send({a: "hide", i: id}));
    h.append(t, x);
    s.append(h, el("div", "pbody"));
    return s;
  },
  main: (id) => {
    const m = el("div", "main");
    const names = el("aside", "side left"), body = el("div", "center"), right = el("aside", "side right"), st = el("footer", "status");
    st.append(el("span", "msg"));
    const out = el("button", "quiet", "Sign out");
    out.addEventListener("click", async () => { commitActive(); await fetch("/logout", {method: "POST", redirect: "manual"}); location.href = "/login"; });
    st.append(out);
    const shade = el("div", "shade");
    shade.addEventListener("click", () => document.body.classList.remove("names-open", "right-open"));
    m.append(names, body, right, st, shade);
    return m;
  },
};

const DRAW = {
  box(id, n) { if (n.old && n.built && same(n.old.L, n.d.L)) return; n.built = 1; n.el.classList.toggle("flow", !!n.d.flow); n.el.replaceChildren(layout(n.d.L || ["v", 0, []])); },
  lab(id, n) {
    const d = n.d, e = n.el;
    if (d.img) { const i = el("img"); i.src = "/img/" + d.img; i.width = d.iw; i.alt = ""; e.replaceChildren(i); return; }
    if (d.r) { e.replaceChildren(clean(d.x)); } else e.textContent = d.x;
    e.classList.toggle("empty", !d.x);
    e.classList.toggle("wrap", !!d.w);
    e.classList.toggle("mono", !!d.m);
    e.classList.toggle("tap", !!d.ck);
    if (d.fs) e.style.fontSize = d.fs + "px";
    if (d.b) e.style.fontWeight = 700;
    if (d.al) e.style.textAlign = d.al;
  },
  btn(id, n) {
    const d = n.d, b = n.el;
    if (d.o === "SubTab" || d.o === "Group") b.classList.add("nav");
    b.textContent = d.x;
    b.disabled = !!d.d;
    b.classList.toggle("on", d.v === 1);
    b.classList.toggle("primary", d.o === "Primary");
    b.classList.toggle("tool", !!d.tb);
    if (d.v != null) b.setAttribute("aria-pressed", d.v === 1);
    if (d.fx) { b.style.fontWeight = d.fx.includes("b") ? 700 : ""; b.style.fontStyle = d.fx.includes("i") ? "italic" : ""; b.style.textDecoration = d.fx.includes("u") ? "underline" : d.fx.includes("s") ? "line-through" : ""; }
    if (d.v === 1 && d.o === "SubTab" && (!n.old || n.old.v !== 1)) requestAnimationFrame(() => b.scrollIntoView({block: "nearest", inline: "nearest"}));
  },
  chk(id, n) { const [i, s] = n.el.children; i.checked = !!n.d.v; i.disabled = !!n.d.d; s.textContent = n.d.x; },
  cb(id, n) {
    const d = n.d;
    if (d.e != null) {
      const [i, dl] = n.el.children;
      if (!editing(i)) i.value = d.e;
      dl.replaceChildren(...d.it.map((x) => { const o = el("option"); o.value = x; return o; }));
      return;
    }
    if (!n.old || n.el.options.length !== d.it.length || !same(n.old.it, d.it)) n.el.replaceChildren(...d.it.map((x) => el("option", "", x)));
    n.el.selectedIndex = d.v;
    n.el.disabled = !!d.d;
  },
  in(id, n) { const i = n.el, d = n.d; if (!editing(i)) i.value = d.v; i.placeholder = d.ph || ""; i.readOnly = !!d.ro; i.disabled = !!d.d; },
  sp(id, n) { const i = n.el, d = n.d; if (!editing(i)) { i.value = d.v; i.stepping = false; } i.readOnly = !!d.ro; i.disabled = !!d.d; },
  ta(id, n) {
    const t = n.el, d = n.d;
    if (!editing(t) && t.value !== d.v) t.value = d.v;
    t.placeholder = d.ph || ""; t.readOnly = !!d.ro; t.disabled = !!d.d;
    t.classList.toggle("mono", !!d.m);
    if (!n.sized) { n.sized = 1; t.style.minHeight = (d.ro ? 0 : Math.max(64, Math.min(d.h, 200))) + "px"; }
    requestAnimationFrame(() => fit(t));
  },
  rt: (id, n) => drawNote(id, n),
  tabs(id, n) {
    const [bar, body] = n.el.children, d = n.d;
    bar.replaceChildren(...d.it.map((x, k) => { const b = el("button", "btn nav o-SubTab" + (k === d.v ? " on" : ""), x); b.type = "button"; b.addEventListener("click", () => { commitActive(); send({a: "tab", i: id, v: k}); }); return b; }));
    const c = d.c != null ? mount(d.c) : el("div");
    if (body.firstChild !== c) body.replaceChildren(c);
  },
  split(id, n) {
    if (n.built && same(n.old.c.map((x) => x[1]), n.d.c.map((x) => x[1]))) return;
    n.built = 1;
    n.el.className = "split " + n.d.dir;
    n.el.replaceChildren(...n.d.c.map(([s, c]) => { const w = el("div", "cell"); w.style.setProperty("--f", s); w.append(mount(c)); return w; }));
  },
  status(id, n) { n.el.textContent = n.d.x; },
  cv: (id, n) => drawChart(id, n),
  tbl: (id, n) => drawTable(id, n),
  tree: (id, n) => drawTree(id, n),
  list: (id, n) => drawList(id, n),
  page(id, n) {
    const d = n.d;
    if (n.built && same(n.old.lay, d.lay) && same(n.old.fl, d.fl) && n.old.c === d.c) return;
    n.built = 1;
    const parts = [];
    if (d.c != null) parts.push(mount(d.c));
    if (d.lay != null) parts.push(place(d.lay));
    for (const f of d.fl || []) parts.push(mount(f));
    n.el.replaceChildren(...parts);
    watchPage(n.el);
  },
  dock(id, n) {
    const d = n.d, [h, body] = n.el.children;
    h.firstChild.textContent = d.ti;
    h.lastChild.hidden = !d.cl;
    if (d.c != null) { const c = mount(d.c); if (body.firstChild !== c) body.replaceChildren(c); }
  },
  main(id, n) {
    const d = n.d, [names, center, right, st] = n.el.children;
    const c = mount(d.c);
    if (center.firstChild !== c) center.replaceChildren(c);
    if (!n.built || !same(n.old.left, d.left)) names.replaceChildren(...d.left.map(place));
    if (!n.built || !same(n.old.right, d.right)) right.replaceChildren(...d.right.map(place));
    n.built = 1;
    n.el.classList.toggle("has-right", d.right.length > 0);
    document.body.classList.toggle("has-right", d.right.length > 0);
    st.firstChild.textContent = d.st;
    document.body.classList.toggle("loading", !!d.busy);
  },
};

/* two buttons the desktop doesn't need: open the names list, open the side panels */
function chrome() {
  const bar = $(".o-CommandBar .row");
  if (!bar || $(".menu-names", bar)) return;
  const b = el("button", "btn quiet menu-names", "☰");
  b.type = "button";
  b.setAttribute("aria-label", "Your names");
  b.addEventListener("click", () => { document.body.classList.toggle(innerWidth >= 1300 ? "names-shut" : "names-open"); });
  const r = el("button", "btn quiet menu-right", "Source & checks");
  r.type = "button";
  r.addEventListener("click", () => document.body.classList.toggle("right-open"));
  bar.prepend(b);
  bar.append(r);
}

/* panels: nested rows and columns on a wide screen, one column on a narrow one (CSS decides) */
function place(x) {
  if (typeof x === "number") return mount(x);
  if (Array.isArray(x)) {
    const b = el("div", "split " + x[0]);
    for (const [s, k] of x[1]) { const w = el("div", "cell"); w.style.setProperty("--f", Math.max(1, Math.round(s))); w.append(place(k)); b.append(w); }
    return b;
  }
  const w = el("div", "stack"), bar = el("div", "tabbar");
  const cur = x.tabs[x.v];
  for (const id of x.tabs) {
    const d = nodes.get(id)?.d || {};
    const b = el("button", "btn nav o-SubTab" + (id === cur ? " on" : ""), title(d.ti));
    b.type = "button";
    b.addEventListener("click", () => { commitActive(); send({a: "front", i: id}); });
    bar.append(b);
  }
  w.append(bar, mount(cur));
  return w;
}
const title = (s) => (s || "").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

/* On a tablet or a small laptop the desktop's rows and columns leave holes: one tall panel next to a
   short one. There the panels are packed into two columns instead, and a panel takes the full width
   when its table needs it or when that leaves less empty space. Panels are only positioned, never moved
   in the document, so typing, focus and scroll positions survive. */
const PACK = {min: 760, max: 1640, gap: 14};
const sizes = new ResizeObserver((es) => {
  const pages = new Set(es.map((e) => e.target.closest(".page")));
  for (const p of pages) if (p) packSoon(p);
});
function watchPage(page) {
  if (page.watched) for (const e of page.watched) sizes.unobserve(e);
  page.watched = [page, ...leaves(page)];
  page.plan = null;
  for (const e of page.watched) sizes.observe(e);
}
function packSoon(page) {
  if (page.packing) return;
  page.packing = requestAnimationFrame(() => { page.packing = 0; pack(page); });
}
function leaves(page) {            // in reading order: by where the desktop puts them, top to bottom
  const out = [];
  const walk = (e, x, y, w, h) => {
    if (!e.classList.contains("split")) { out.push({e, x, y}); return; }
    const cells = [...e.children], f = cells.map((c) => Number(c.style.getPropertyValue("--f")) || 1), sum = f.reduce((a, b) => a + b, 0);
    let at = 0;
    cells.forEach((c, i) => {
      const part = f[i] / sum;
      if (e.classList.contains("r")) walk(c.firstChild, x + at * w, y, w * part, h); else walk(c.firstChild, x, y + at * h, w, h * part);
      at += part;
    });
  };
  for (const c of page.children) if (c.matches(".split, .panel, .stack")) walk(c, 0, c.matches(".split") ? 0 : 2, 1, 1);
  return out.sort((a, b) => Math.abs(a.y - b.y) > .04 ? a.y - b.y : a.x - b.x).map((o) => o.e);
}
const overflowOf = (e) => Math.max(0, ...[...e.querySelectorAll(".tw")].map((t) => t.scrollWidth - t.clientWidth));
function arrange(items, wide) {    // -> {spots: [{col, top, full}], height, cost}
  const y = [0, 0], spots = [], todo = items.map((_, i) => i);
  let used = 0, late = 0;
  const h = (i) => (wide[i] ? items[i].full : items[i].half) + PACK.gap;
  while (todo.length) {
    let k = 0;
    if (wide[todo[0]] && Math.abs(y[0] - y[1]) > 40) {          // fill the hole beside a short column first
      const hole = Math.abs(y[0] - y[1]);
      const next = todo.findIndex((i) => !wide[i] && Math.abs(hole - h(i)) < hole);
      if (next > 0) { k = next; late += next; }
    }
    const i = todo.splice(k, 1)[0];
    if (wide[i]) { const top = Math.max(...y); spots[i] = {col: 0, top, full: true}; y[0] = y[1] = top + h(i); used += 2 * h(i); }
    else { const col = y[1] < y[0] ? 1 : 0; spots[i] = {col, top: y[col], full: false}; y[col] += h(i); used += h(i); }
  }
  const height = Math.max(...y);
  let cost = height + (2 * height - used) + 30 * late;
  items.forEach((it, i) => { if (!wide[i] && it.over > 4) cost += Math.min(900, 150 + 4 * it.over); });
  return {spots, height, cost};
}
function pack(page) {
  if (!page.isConnected || !page.clientWidth) return;
  const pad = getComputedStyle(page), left = parseFloat(pad.paddingLeft), above = parseFloat(pad.paddingTop);
  const W = page.clientWidth - left - parseFloat(pad.paddingRight), on = W >= PACK.min && innerWidth <= PACK.max, els = leaves(page);
  if (!on || els.length < 2) {
    if (page.classList.contains("pack")) {
      page.classList.remove("pack");
      for (const e of els) e.style.left = e.style.top = e.style.width = "";
    }
    page.plan = null;
    return;
  }
  page.classList.add("pack");
  const half = Math.floor((W - PACK.gap) / 2);
  const old = page.plan && page.plan.W === W && page.plan.wide.length === els.length ? page.plan : null;
  const width = (f) => (f ? W : half) + "px";
  let wide = old && old.wide;
  const now = els.map((e) => e.offsetHeight);
  if (!old || now.some((h, i) => Math.abs(h - old.seen[i]) > 24)) {
    const busy = old && page.contains(document.activeElement) && document.activeElement.matches("input, textarea, select, [contenteditable]");
    if (!busy) {
      const items = els.map(() => ({}));
      const texts = page.querySelectorAll("textarea[readonly]");
      els.forEach((e) => { e.style.width = width(true); });
      texts.forEach(fit);
      els.forEach((e, i) => { items[i].full = e.offsetHeight; items[i].least = overflowOf(e); });
      els.forEach((e) => { e.style.width = width(false); });
      texts.forEach(fit);
      els.forEach((e, i) => { items[i].half = e.offsetHeight; items[i].over = Math.max(0, overflowOf(e) - items[i].least); });
      const n = Math.min(els.length, 9);
      let best = null;
      for (let m = 0; m < 1 << n; m++) {
        const w = els.map((_, i) => !!(m >> i & 1)), a = arrange(items, w);
        if (!best || a.cost < best.cost - 1) best = {...a, wide: w};
      }
      const keep = old && arrange(items, old.wide);
      wide = keep && keep.cost < best.cost * 1.1 ? old.wide : best.wide;      // don't shuffle for a small gain
    }
  }
  els.forEach((e, i) => { e.style.width = width(wide[i]); });
  page.querySelectorAll("textarea[readonly]").forEach(fit);
  const seen = els.map((e) => e.offsetHeight);
  const a = arrange(seen.map((h) => ({full: h, half: h, over: 0})), wide);
  const flow = [...page.children].filter((c) => !c.matches(".split, .panel, .stack"));
  const top = Math.max(above, ...flow.map((c) => c.offsetTop + c.offsetHeight));
  els.forEach((e, i) => {
    const s = a.spots[i];
    e.style.left = left + (s.col ? half + PACK.gap : 0) + "px";
    e.style.top = top + s.top + "px";
  });
  page.style.setProperty("--packed", Math.ceil(a.height) + "px");
  page.plan = {W, wide, seen};
}

function fit(t) {                 // text boxes grow with what's in them, up to a point
  if (!t.isConnected || document.activeElement === t && t.scrollHeight <= t.clientHeight) return;
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight + 4, innerHeight * .6) + "px";
}
document.addEventListener("input", (e) => { if (e.target.classList?.contains("ta")) fit(e.target); });

/* ---------- rich text from the app or from the web (headlines): only harmless tags survive ---------- */
const TAGS = new Set("A,B,STRONG,I,EM,U,S,STRIKE,DEL,BR,P,DIV,SPAN,H1,H2,H3,H4,H5,H6,UL,OL,LI,HR,TABLE,THEAD,TBODY,TR,TD,TH,PRE,CODE,FONT,SUB,SUP,BLOCKQUOTE,SMALL".split(","));
const STYLES = ["color", "background-color", "font-weight", "font-style", "text-decoration", "text-align", "font-size", "margin-left", "text-indent", "white-space"];
function clean(html, note) {
  const doc = new DOMParser().parseFromString(html || "", "text/html");
  const walk = (src, dst) => {
    for (const c of src.childNodes) {
      if (c.nodeType === 3) { dst.append(c.data); continue; }
      if (c.nodeType !== 1) continue;
      if (["SCRIPT", "STYLE", "HEAD", "TITLE", "IFRAME", "OBJECT"].includes(c.tagName)) continue;
      if (!TAGS.has(c.tagName)) { walk(c, dst); continue; }
      const e = document.createElement(c.tagName);
      for (const p of STYLES) { const v = c.style?.getPropertyValue(p); if (v && !/url|expression/i.test(v)) e.style.setProperty(p, v); }
      if (note) { for (const p of c.getAttribute("style")?.match(/-qt-(?:block|list)-indent:\s*-?\d+/g) || []) e.dataset.qt = (e.dataset.qt || "") + p + ";"; }
      if (c.tagName === "FONT" && c.getAttribute("color")) e.style.color = c.getAttribute("color");
      if (c.tagName === "A") { const h = c.getAttribute("href") || ""; if (!/^\s*(javascript|data|vbscript):/i.test(h)) e.setAttribute("href", h); }
      for (const a of ["colspan", "rowspan", "align", "start", "type"]) if (c.hasAttribute(a)) e.setAttribute(a, c.getAttribute(a));
      walk(c, e);
      dst.append(e);
    }
  };
  const f = document.createDocumentFragment();
  walk(doc.body, f);
  return f;
}

/* ---------- tables ---------- */
const isLong = (s) => s && s.length > 46;
function cellStyle(td, css) {
  if (td._css === css) return;
  td._css = css;
  const mono = /(^|;)m(;|$)/.test(css);
  td.style.cssText = css.replace(/(^|;)m(?=;|$)/, "$1");
  td.classList.toggle("mono", mono);
}
function makeTable(id) {
  const w = el("div", "tw"), t = el("table", "tbl");
  t.append(el("thead"), el("tbody"));
  w.append(t);
  tableEvents(w, id);
  return w;
}
function where(e) {
  const td = e.target.closest?.("td,th");
  return td && td._r != null ? td : null;
}
function tableEvents(w, id) {
  let tapT = 0, tapCell = null;
  w.addEventListener("click", (e) => {
    if (w.pressed) { w.pressed = false; return; }
    point(e);
    const td = where(e);
    if (!td || e.target.closest("select,button,input,textarea,.lab a") && !e.target.classList.contains("tick")) return;
    if (td._h != null) { if (td.dataset.tip && !w.classList.contains("hclick")) tip(td); send({a: "head", i: id, r: td._h, v: td._v ? 1 : 0}); return; }
    if (e.target.classList.contains("tick")) { e.preventDefault(); send({a: "check", i: id, r: td._r, c: td._c}); return; }
    if (e.target.classList.contains("tw-arrow")) { send({a: "expand", i: id, r: td._r}); return; }
    const now = Date.now(), dbl = now - tapT < 380 && tapCell === td;
    tapT = now; tapCell = td;
    if (td._e) { commitActive(); send({a: "cell", i: id, r: td._r, c: td._c}); editCell(td, id); return; }
    commitActive();
    send({a: "cell", i: id, r: td._r, c: td._c, ...(dbl ? {dbl: 1} : {}), ...(e.metaKey || e.ctrlKey ? {add: 1} : {})});
    if (!dbl && (td.dataset.tip || td.scrollWidth > td.clientWidth + 1)) tip(td);
  });
  w.addEventListener("contextmenu", (e) => { const td = where(e); if (!td || td._h != null && !td._v) return; e.preventDefault(); point(e); send({a: "ctx", i: id, r: td._r ?? td._h, c: td._c ?? 0}); });
  longPress(w, (e) => { const td = where(e); if (td && (td._h == null || td._v)) { w.pressed = true; setTimeout(() => { w.pressed = false; }, 700); point(e.changedTouches ? e.changedTouches[0] : e); send({a: "ctx", i: id, r: td._r ?? td._h, c: td._c ?? 0}); } });
}
function longPress(w, fn) {      // iPad Safari never fires contextmenu
  let t = 0, p = null;
  w.addEventListener("touchstart", (e) => { if (e.touches.length > 1) { clearTimeout(t); return; } p = e.touches[0]; const ev = {target: e.target, clientX: p.clientX, clientY: p.clientY}; t = setTimeout(() => { t = 0; fn(ev); }, 520); }, {passive: true});
  w.addEventListener("touchmove", (e) => { const q = e.touches[0]; if (p && Math.hypot(q.clientX - p.clientX, q.clientY - p.clientY) > 8) clearTimeout(t); }, {passive: true});
  for (const k of ["touchend", "touchcancel"]) w.addEventListener(k, () => clearTimeout(t), {passive: true});
}
function editCell(td, id) {
  if (td.querySelector("input.ce,textarea.ce")) return;
  const old = td._t, long = isLong(old) || td.classList.contains("long");
  const i = el(long ? "textarea" : "input", "ce" + (td.classList.contains("mono") ? " mono" : ""));
  i.value = old;
  if (!long) i.type = "text";
  if (/^[\s($\-+]*[\d.,]+[)%x\s]*$/.test(old || "") || (!old && td.classList.contains("ar"))) i.inputMode = "decimal";
  td.classList.add("editing");
  const w = td.getBoundingClientRect().width;
  td.replaceChildren(i);
  if (!long) i.style.width = Math.max(70, w - 6) + "px";
  let done = false;
  const finish = (ok) => {
    if (done) return;
    done = true;
    if (active && active.i === i) active = null;
    td.classList.remove("editing");
    if (ok && i.value !== old) { td._t = i.value; td.textContent = i.value; send({a: "edit", i: id, r: td._r, c: td._c, v: i.value}); }
    else td.textContent = old;
    if (td._late) { const f = td._late; td._late = null; if (!ok || i.value === old) f(); }
  };
  active = {i, commit: () => finish(true)};
  i.addEventListener("blur", () => finish(true));
  i.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !(long && e.shiftKey)) { e.preventDefault(); const nx = below(td); finish(true); if (nx && !touch.matches) { nx.scrollIntoView({block: "nearest"}); } }
    else if (e.key === "Escape") finish(false);
    else if (e.key === "Tab") { e.preventDefault(); const nx = beside(td, e.shiftKey ? -1 : 1); finish(true); if (nx) editCell(nx, id); }
    e.stopPropagation();
  });
  i.focus();
  i.select();
}
const below = (td) => { const tr = td.parentNode.nextElementSibling; return tr && [...tr.children].find((x) => x._c === td._c); };
function beside(td, d) {
  const all = [...td.closest("tbody").querySelectorAll("td")].filter((x) => x._e);
  return all[all.indexOf(td) + d];
}
function setCell(td, c, styles, r, col, id) {
  td._r = r; td._c = col;
  const key = c === 0 ? "" : JSON.stringify(c) + (styles[c[1]] || "");
  if (td._k === key) return;
  if (td.classList.contains("editing")) { td._late = () => { td._k = null; setCell(td, c, styles, r, col, id); }; return; }
  td._k = key;
  const [text, st, flag, tp, wid, rs, cs] = c === 0 ? ["", 0, 0, ""] : c;
  td._t = text; td._e = !!(flag & 1);
  td.className = "";
  td._css = undefined;
  cellStyle(td, styles[st] || "");
  if (flag & 1) td.classList.add("ed");
  if (flag & 2) td.classList.add("ar");
  if (flag & 4) td.classList.add("ac");
  if (isLong(text)) td.classList.add("long");
  if (rs) td.rowSpan = rs;
  if (cs) td.colSpan = cs;
  if (tp && tp !== text) td.dataset.tip = tp; else delete td.dataset.tip;
  if (wid) { const e = mount(wid); if (td.firstChild !== e || td.childNodes.length > 1) td.replaceChildren(e); td.classList.add("cw"); return; }
  if (flag & 8) { const b = el("input", "tick"); b.type = "checkbox"; b.checked = !!(flag & 16); b.setAttribute("aria-label", text || "tick"); td.replaceChildren(b, " " + text); return; }
  td.textContent = text;
}
function drawTable(id, n) {
  const d = n.d, w = n.el, [head, body] = w.firstChild.children;
  const css = (d.s || "").replace(/background:[^;]*;?/g, "");
  if (w.style.cssText !== css) w.style.cssText = css;
  const shape = JSON.stringify([d.C, d.H, !!d.V, d.B.map((r) => r.map((c) => (c && c[5]) ? [c[5], c[6]] : 0).filter(Boolean))]);
  if (shape !== n.shape) {
    n.shape = shape;
    head.replaceChildren();
    body.replaceChildren();
    if (d.H) {
      const tr = el("tr");
      if (d.V) tr.append(el("th", "rh corner"));
      d.H.forEach(([t, tp], k) => { const th = el("th", "", t); th._h = d.C[k]; th._r = null; th._r = undefined; if (tp) th.dataset.tip = tp; th._r = -1; tr.append(th); });
      head.append(tr);
    }
  }
  // a heading lines up with its numbers
  if (d.H) d.H.forEach((h, x) => { const th = head.rows[0].children[x + (d.V ? 1 : 0)]; th.classList.toggle("ar", d.B.some((r) => r[x] && r[x][2] & 2)); });
  const spanned = new Set();
  d.B.forEach((row, y) => row.forEach((c, x) => { if (c && c[5]) for (let a = 0; a < c[5]; a++) for (let b = 0; b < c[6]; b++) if (a || b) spanned.add((y + a) + "," + (x + b)); }));
  while (body.rows.length > d.B.length) body.lastChild.remove();
  const sel = new Set((d.sel || []).map(String));
  d.B.forEach((row, y) => {
    let tr = body.rows[y];
    if (!tr) { tr = el("tr"); body.append(tr); }
    const r = d.R[y];
    let k = 0;
    if (d.V) {
      let th = tr.children[k++];
      if (!th) { th = el("th", "rh"); tr.append(th); }
      const [t, st, tp] = d.V[y];
      if (th.textContent !== t) th.textContent = t;
      cellStyle(th, d.S[st] || "");
      th._h = r; th._v = 1; th._r = r;
      if (tp) th.dataset.tip = tp; else delete th.dataset.tip;
    }
    row.forEach((c, x) => {
      if (spanned.has(y + "," + x)) return;
      let td = tr.children[k++];
      if (!td) { td = el("td"); tr.append(td); }
      setCell(td, c, d.S, r, d.C[x], id);
      if (!d.br) td.classList.toggle("sel", sel.has(r + "," + d.C[x]));
    });
    while (tr.children.length > k) tr.lastChild.remove();
    tr.classList.toggle("sel", !!d.br && sel.has(String(r)));
  });
  w.classList.toggle("wordy", !!d.V && d.V.some((v) => v[0].length > 16));     // long row labels may wrap on a tablet
  w.classList.toggle("none", !d.B.length && !(d.H || []).some((h) => h[0]));
  if (d.H) latest(w, n, d.H.map((h) => h[0]), d.V ? 1 : 0);
  if (d.drop && !n.dropWired) wireDrop(w, id, n);
}
function wireDrop(w, id, n) {
  n.dropWired = 1;
  const b = el("button", "btn addfiles", "Add files from this device");
  b.type = "button";
  b.addEventListener("click", () => pickFiles(true, (p) => send({a: "files", i: id, paths: p})));
  w.append(b);
  w.addEventListener("dragover", (e) => { e.preventDefault(); w.classList.add("over"); });
  w.addEventListener("dragleave", () => w.classList.remove("over"));
  w.addEventListener("drop", async (e) => { e.preventDefault(); w.classList.remove("over"); const p = await upload([...e.dataTransfer.files]); if (p.length) send({a: "files", i: id, paths: p}); });
}

function makeTree(id, n) { const w = makeTable(id, n); w.classList.add("tree"); return w; }
function drawTree(id, n) {
  const d = n.d, w = n.el, [head, body] = w.firstChild.children;
  const hk = JSON.stringify([d.C, d.H]);
  if (hk !== n.shape) {
    n.shape = hk;
    head.replaceChildren(); body.replaceChildren();
    if (d.H) { const tr = el("tr"); d.H.forEach(([t, tp], k) => { const th = el("th", k ? "ar" : "rh corner", t); th._h = d.C[k]; th._r = -1; if (tp) th.dataset.tip = tp; tr.append(th); }); head.append(tr); }
  }
  while (body.rows.length > d.B.length) body.lastChild.remove();
  d.B.forEach(([depth, kids, cells, cur], y) => {
    let tr = body.rows[y];
    if (!tr) { tr = el("tr"); body.append(tr); }
    cells.forEach((c, x) => {
      let td = tr.children[x];
      if (!td) { td = el(x ? "td" : "th", x ? "" : "rh"); tr.append(td); }
      const k = JSON.stringify([c, x ? 0 : [depth, kids], d.S[c[1]]]);
      td._r = y; td._c = d.C[x];
      td.classList.toggle("sel", !!cur && d.C[x] === d.cc);
      if (td._k === k) return;
      td._k = k;
      setTreeCell(td, c, d.S, x, depth, kids);
      td.classList.toggle("sel", !!cur && d.C[x] === d.cc);
    });
    while (tr.children.length > cells.length) tr.lastChild.remove();
    tr.classList.toggle("sel", !!cur);
  });
  if (d.H) latest(w, n, d.H.map((h) => h[0]), 0);
}
/* start with the newest period in view, like the desktop; forecasts start at the last actual period */
function latest(w, n, heads, off) {
  const key = heads.join("|");
  if (n.scrolled === key || heads.filter((h) => /^(FY|LTM)/.test(h)).length < 3) return;
  n.scrolled = key;
  let k = heads.length - 1;
  while (!/^(FY|LTM)/.test(heads[k])) k--;
  requestAnimationFrame(() => {
    if (heads.length - 1 - k <= 5) { w.scrollLeft = w.scrollWidth; return; }
    const th = $("thead tr", w).children[k + off];
    w.scrollLeft = th.offsetLeft + th.offsetWidth - w.clientWidth * .55;
  });
}
function setTreeCell(td, c, styles, x, depth, kids) {
  const [text, st, flag, tp] = c;
  td._t = text;
  td.className = x ? "" : "rh";
  td._css = undefined;
  cellStyle(td, styles[st] || "");
  if (flag & 2) td.classList.add("ar");
  if (tp && tp !== text) td.dataset.tip = tp; else delete td.dataset.tip;
  const parts = [];
  if (!x) { td.style.paddingLeft = 8 + depth * 16 + "px"; const a = el("span", "tw-arrow", kids === 2 ? "▾" : kids === 1 ? "▸" : ""); parts.push(a); }
  if (flag & 8) { const b = el("input", "tick"); b.type = "checkbox"; b.checked = !!(flag & 16); parts.push(b, " "); }
  parts.push(text);
  td.replaceChildren(...parts);
}

function makeList(id) {
  const w = el("div", "list");
  let tapT = 0, tapR = -1;
  w.addEventListener("click", (e) => {
    const r = e.target.closest(".li");
    if (!r || r.classList.contains("dead") || e.target.closest("input:not(.tick)")) return;
    if (e.target.classList.contains("tick")) { e.preventDefault(); send({a: "check", i: id, r: r._r}); return; }
    if (e.target.closest("[data-mv]")) { send({a: "move", i: id, r: r._r, v: r._r + Number(e.target.closest("[data-mv]").dataset.mv)}); return; }
    const now = Date.now(), dbl = now - tapT < 380 && tapR === r._r;
    tapT = now; tapR = r._r;
    if (dbl && r._e) { listEdit(r, id); return; }
    send({a: "cell", i: id, r: r._r, c: 0, ...(dbl ? {dbl: 1} : {})});
  });
  return w;
}
function listEdit(r, id) {
  const s = $(".tx", r), i = el("input", "ce");
  i.value = r._t;
  s.replaceChildren(i);
  let done = false;
  const fin = (ok) => { if (done) return; done = true; if (active && active.i === i) active = null; s.textContent = r._t; if (ok && i.value !== r._t) send({a: "edit", i: id, r: r._r, v: i.value}); };
  active = {i, commit: () => fin(true)};
  i.addEventListener("blur", () => fin(true));
  i.addEventListener("keydown", (e) => { if (e.key === "Enter") fin(true); if (e.key === "Escape") fin(false); });
  i.focus();
}
function drawList(id, n) {
  const d = n.d;
  if (n.el.contains(document.activeElement) && document.activeElement.classList.contains("ce")) return;
  n.el.replaceChildren(...d.B.map(([r, t, st, flag, tp]) => {
    const e = el("div", "li" + (flag & 32 ? " dead" : "") + (r === d.v ? " sel" : ""));
    e._r = r; e._t = t; e._e = !!(flag & 1);
    if (flag & 8) { const b = el("input", "tick"); b.type = "checkbox"; b.checked = !!(flag & 16); b.setAttribute("aria-label", t); e.append(b); }
    const s = el("span", "tx", t);
    cellStyle(s, d.S[st] || "");
    if (tp) e.dataset.tip = tp;
    e.append(s);
    if (d.mv && r === d.v) for (const [g, m] of [["▲", -1], ["▼", 1]]) { const b = el("button", "mv", g); b.type = "button"; b.dataset.mv = m; b.setAttribute("aria-label", m < 0 ? "Move up" : "Move down"); e.append(b); }
    return e;
  }));
}

/* ---------- charts: drawn by the app at exactly this size ---------- */
const seen = new ResizeObserver((es) => {
  for (const e of es) {
    const id = Number(e.target.dataset.id), n = nodes.get(id);
    const w = Math.round(e.contentRect.width), h = Math.round(e.contentRect.height);
    if (!n || !w || !h || n.size === w + "x" + h) continue;
    n.size = w + "x" + h;
    clearTimeout(n.st);
    n.st = setTimeout(() => ws && ws.readyState === 1 && send({a: "size", i: id, w, h}), 60);
  }
});
function makeChart(id) {
  const w = el("div", "cv"), i = el("img");
  i.alt = "Chart";
  i.draggable = false;
  w.append(i);
  let last = 0, wait = 0;
  const move = (x, y) => {
    const r = w.getBoundingClientRect();
    const go = () => { last = Date.now(); send({a: "mm", i: id, x: Math.round(x - r.left), y: Math.round(y - r.top)}); };
    clearTimeout(wait);
    if (Date.now() - last > 90) go(); else wait = setTimeout(go, 90);
  };
  w.addEventListener("pointermove", (e) => { if (nodes.get(id)?.d.mm && e.pointerType !== "touch") move(e.clientX, e.clientY); });
  w.addEventListener("pointerleave", (e) => { clearTimeout(wait); if (nodes.get(id)?.d.mm && e.pointerType !== "touch") send({a: "ml", i: id}); });
  w.addEventListener("touchmove", (e) => { if (nodes.get(id)?.d.mm) move(e.touches[0].clientX, e.touches[0].clientY); }, {passive: true});
  w.addEventListener("click", (e) => { if (nodes.get(id)?.d.mm) move(e.clientX, e.clientY); });
  seen.observe(w);
  return w;
}
function drawChart(id, n) {
  const d = n.d;
  n.el.style.setProperty("--mh", Math.max(200, d.h) + "px");
  const img = n.el.firstChild, src = "/img/" + d.img;
  if (n.src === src) return;
  n.src = src;
  const next = new Image();
  next.onload = () => { if (n.src === src) img.src = src; };       // no flash between frames
  next.src = src;
}

/* ---------- notes editor ---------- */
const BLOCK = "p,h1,h2,h3,h4,h5,h6,li,hr,pre";
function blocksOf(e) { return [...e.querySelectorAll(BLOCK)].filter((b) => !(b.tagName === "LI" && b.querySelector("p,h1,h2,h3"))); }
function makeNote(id) {
  const e = el("div", "note");
  e.contentEditable = "true";
  e.spellcheck = true;
  let timer = 0;
  e.push = () => {
    clearTimeout(timer);
    const m = {a: "html", i: id, sel: noteSel(e) || e.lastSel};
    if (e.dirty) { m.v = noteHtml(e); e.dirty = false; }
    if (m.v != null || m.sel) send(m);
  };
  e.addEventListener("focus", () => { document.execCommand("defaultParagraphSeparator", false, "p"); active = {commit: e.push}; });
  e.addEventListener("blur", () => { active = null; e.push(); });
  document.addEventListener("selectionchange", () => { if (document.activeElement === e) e.lastSel = noteSel(e) || e.lastSel; });
  e.addEventListener("input", () => { e.dirty = true; e.classList.toggle("empty", !e.textContent.trim()); clearTimeout(timer); timer = setTimeout(e.push, 500); });
  e.addEventListener("paste", (ev) => {
    const h = ev.clipboardData.getData("text/html");
    ev.preventDefault();
    if (h) { const w = el("div"); w.append(clean(h)); for (const x of w.querySelectorAll("*")) { const bold = x.style.fontWeight; x.removeAttribute("style"); if (/bold|[6-9]00/.test(bold)) x.style.fontWeight = 700; } document.execCommand("insertHTML", false, w.innerHTML); }
    else document.execCommand("insertText", false, ev.clipboardData.getData("text/plain"));
  });
  e.addEventListener("click", (ev) => {
    const a = ev.target.closest("a");
    if (a && /^https?:/i.test(a.getAttribute("href") || "")) { ev.preventDefault(); window.open(a.href, "_blank", "noopener"); return; }
    const h = ev.target.closest("h1,h2,h3");
    if (h && ev.clientX < h.getBoundingClientRect().left + 22) { const k = blocksOf(e).indexOf(h); if (e.dirty) e.push(); send({a: "fold", i: id, v: k}); }
  });
  e.addEventListener("keydown", (ev) => {
    if (ev.key === "Tab") { ev.preventDefault(); document.execCommand(ev.shiftKey ? "outdent" : "indent"); }
    if (ev.key === "Enter" && !ev.shiftKey) setTimeout(() => {        // Enter after a heading starts plain text
      const s = getSelection(), h = (s.anchorNode?.nodeType === 1 ? s.anchorNode : s.anchorNode?.parentElement)?.closest("h1,h2,h3");
      if (h && !h.textContent.trim()) { document.execCommand("formatBlock", false, "p"); document.execCommand("removeFormat"); }
    }, 0);
  });
  return e;
}
function noteHtml(e) {
  const c = e.cloneNode(true);
  for (const x of c.querySelectorAll(".folded")) x.classList.remove("folded");
  for (const x of c.querySelectorAll("[data-qt]")) { x.setAttribute("style", (x.getAttribute("style") || "") + ";" + x.dataset.qt); x.removeAttribute("data-qt"); }
  for (const x of c.querySelectorAll("[class]")) x.removeAttribute("class");
  return c.innerHTML;
}
const noteFocus = () => { const a = document.activeElement; return a && a.classList.contains("note") ? a : null; };
const noteFlush = () => { const a = noteFocus(); if (a) a.push(); };
function noteSel(e) {
  const s = getSelection();
  if (!s.rangeCount || !e.contains(s.anchorNode) || !e.contains(s.focusNode)) return null;
  const bs = blocksOf(e);
  const at = (node, off) => {
    const b = (node.nodeType === 1 ? node : node.parentElement).closest(BLOCK);
    let k = bs.indexOf(b);
    if (k < 0) { const kid = node.nodeType === 1 ? node.childNodes[Math.min(off, node.childNodes.length - 1)] : null; k = Math.max(0, bs.findIndex((x) => x === kid || kid && kid.contains && kid.contains(x))); return [k, 0]; }
    const r = document.createRange();
    r.setStart(b, 0);
    r.setEnd(node, off);
    return [k, r.toString().length];
  };
  return [...at(s.anchorNode, s.anchorOffset), ...at(s.focusNode, s.focusOffset)];
}
function noteSetSel(e, sel) {
  const bs = blocksOf(e);
  const at = (k, off) => {
    const b = bs[k];
    if (!b) return null;
    const w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT);
    let t, left = off;
    while ((t = w.nextNode())) { if (left <= t.length) return [t, left]; left -= t.length; }
    return [b, 0];
  };
  const a = at(sel[0], sel[1]), f = at(sel[2], sel[3]);
  if (a && f) getSelection().setBaseAndExtent(a[0], a[1], f[0], f[1]);
}
function drawNote(id, n) {
  const e = n.el, d = n.d;
  e.contentEditable = d.ro ? "false" : "true";
  e.dataset.ph = d.ph || "";
  const focused = document.activeElement === e;
  if (!(d.own && n.shown) && !e.dirty && n.shown !== d.v) {
    e.replaceChildren(clean(d.v, true));
    if (e.childNodes.length === 1 && !e.textContent.trim() && !e.querySelector("li,h1,h2,h3,hr")) e.innerHTML = "<p><br></p>";
    if (focused && d.sel) noteSetSel(e, d.sel);
  }
  n.shown = d.v;
  e.classList.toggle("empty", !e.textContent.trim());
  // folded sections
  const bs = blocksOf(e), fold = new Set(d.fold || []);
  let hide = 9;
  bs.forEach((b, k) => {
    const lvl = /^H([1-6])$/.exec(b.tagName)?.[1];
    if (lvl && lvl <= hide) hide = 9;
    b.classList.toggle("folded", hide < 9);
    if (lvl) { b.classList.toggle("shut", fold.has(k)); if (fold.has(k) && hide === 9) hide = Number(lvl); }
  });
}

/* ---------- menus, dialogs, windows ---------- */
function drawTops() {
  const box = $("#tops"), want = root.tops || [];
  const have = new Map([...box.children].map((e) => [Number(e.dataset.top), e]));
  for (const [k, e] of have) if (!want.includes(k)) e.remove();
  for (const id of want) if (!have.has(id)) box.append(top1(id));
  for (const id of want) refreshTop(id);
  document.body.classList.toggle("modal", want.length > 0);
}
function top1(id) {
  const d = nodes.get(id).d, wrap = el("div", "over k-" + d.t);
  wrap.dataset.top = id;
  if (d.t === "menu") {
    const m = el("div", "menu");
    m.setAttribute("role", "menu");
    wrap.append(m);
    wrap.addEventListener("click", (e) => { if (e.target === wrap) send({a: "menu", i: id, v: -1}); });
    requestAnimationFrame(() => {
      const r = m.getBoundingClientRect();
      m.style.left = Math.max(8, Math.min(lastPoint.x, innerWidth - r.width - 8)) + "px";
      m.style.top = Math.max(8, Math.min(lastPoint.y, innerHeight - r.height - 8)) + "px";
      m.style.visibility = "visible";
    });
    return wrap;
  }
  const w = el("div", "sheet"), h = el("header"), x = el("button", "hide", "✕");
  w.setAttribute("role", "dialog");
  x.type = "button";
  x.setAttribute("aria-label", "Close");
  x.addEventListener("click", () => { commitActive(); send({a: "close", i: nodes.get(id).d.id}); });
  h.append(el("h2"), x);
  w.append(h, el("div", "sbody"));
  wrap.append(w);
  setTimeout(() => { if (!touch.matches) $("input:not([type=checkbox]):not([readonly]),textarea:not([readonly])", w)?.focus(); }, 60);
  return wrap;
}
function refreshTop(id) {
  const n = nodes.get(id), wrap = $(`#tops > [data-top="${id}"]`);
  if (!n || !wrap) return;
  const d = n.d;
  if (d.t === "menu") {
    if (wrap._k === JSON.stringify(d)) return;
    wrap._k = JSON.stringify(d);
    wrap.firstChild.replaceChildren(...d.a.map(([t, on, sep, ck], k) => {
      if (sep) return t ? el("div", "msec", t) : el("hr");
      const b = el("button", "mi", (ck ? (ck === 2 ? "✓ " : "   ") : "") + t);
      b.type = "button"; b.disabled = !on;
      b.setAttribute("role", "menuitem");
      b.addEventListener("click", (e) => { point(e); send({a: "menu", i: id, v: k}); });
      return b;
    }));
    return;
  }
  $("h2", wrap).textContent = d.ti || "ValueWorkbench";
  const body = $(".sbody", wrap), c = mount(d.c);
  if (body.firstChild !== c) body.replaceChildren(c);
  if (d.up && !$(".addfiles", body)) {
    const b = el("button", "btn primary addfiles", "Choose files");
    b.type = "button";
    b.addEventListener("click", () => pickFiles(d.up === 2, (p) => send({a: "files", i: d.id, paths: p})));
    body.append(b);
  }
}
addEventListener("keydown", (e) => {
  const mod = e.metaKey || e.ctrlKey;
  if (mod && e.key.toLowerCase() === "k" && !noteFocus()) { e.preventDefault(); const c = $(".o-Command"); c?.focus(); c?.select(); }
  else if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); commitOrFlush(); send({a: "save"}); }
  else if (e.key === "Escape" && root?.tops?.length && !active) {
    const d = nodes.get(root.tops[root.tops.length - 1])?.d;
    if (d) send(d.t === "menu" ? {a: "menu", i: root.tops[root.tops.length - 1], v: -1} : {a: "close", i: d.id});
  }
});
const commitOrFlush = () => { if (noteFocus()) noteFlush(); else if (active) active.commit(); };

/* ---------- tips, toasts, files ---------- */
function point(e) { if (e.clientX || e.clientY) lastPoint = {x: e.clientX, y: e.clientY}; }
let tipEl = null;
function tip(t) {
  tipEl?.remove();
  const text = t.dataset.tip || t.textContent;
  if (!text) return;
  tipEl = el("div", "tip", text);
  document.body.append(tipEl);
  const r = t.getBoundingClientRect(), b = tipEl.getBoundingClientRect();
  tipEl.style.left = Math.max(8, Math.min(r.left, innerWidth - b.width - 8)) + "px";
  tipEl.style.top = (r.bottom + b.height + 10 < innerHeight ? r.bottom + 6 : Math.max(8, r.top - b.height - 6)) + "px";
}
addEventListener("pointerdown", () => { tipEl?.remove(); tipEl = null; }, true);
addEventListener("scroll", () => { tipEl?.remove(); tipEl = null; }, true);
let hover = 0;
document.addEventListener("pointerover", (e) => {
  clearTimeout(hover);
  if (e.pointerType === "touch") return;
  const t = e.target.closest?.("[data-tip]");
  if (t) hover = setTimeout(() => t.isConnected && tip(t), 550);
});
document.addEventListener("pointerout", (e) => { clearTimeout(hover); if (e.pointerType !== "touch" && tipEl && e.target.closest?.("[data-tip]")) { tipEl.remove(); tipEl = null; } });
document.addEventListener("click", (e) => {          // no hover on the iPad: tap a label to read its tip
  const t = e.target.closest?.(".lab[data-tip]");
  if (t && !t.classList.contains("tap") && touch.matches) tip(t);
});

function toast(text, act, fn) {
  const t = el("div", "toast");
  t.append(el("span", "", text));
  if (act) { const b = el("button", "btn primary", act); b.type = "button"; b.addEventListener("click", () => { fn(); t.remove(); }); t.append(b); }
  const x = el("button", "hide", "✕");
  x.setAttribute("aria-label", "Dismiss");
  x.addEventListener("click", () => t.remove());
  t.append(x);
  $("#toasts").replaceChildren(t);
  setTimeout(() => t.remove(), act ? 15000 : 4000);
}
function openLink(url, name) {
  const w = window.open(url, "_blank");
  if (w) { try { w.opener = null; } catch { /* cross-site */ } }
  else toast(name, "Open", () => window.open(url, "_blank", "noopener"));       // Safari blocks it without a tap
}
function download(url, name) {
  const go = () => { const a = el("a"); a.href = url; a.download = name; document.body.append(a); a.click(); a.remove(); };
  toast(name + " is ready.", "Download", go);
  if (!touch.matches) go();
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied."); }
  catch { toast("Ready to copy.", "Copy", () => navigator.clipboard.writeText(text).then(() => toast("Copied."), () => toast("Your browser blocked copying."))); }
}
function pickFiles(many, done) {
  const i = el("input");
  i.type = "file";
  i.multiple = many;
  i.addEventListener("change", async () => { const p = await upload([...i.files]); if (p.length) done(p); });
  i.click();
}
async function upload(files) {
  const out = [];
  for (const f of files) {
    toast(`Uploading ${f.name}…`);
    try {
      const r = await fetch("/upload?name=" + encodeURIComponent(f.name), {method: "POST", body: f});
      const j = await r.json();
      if (r.ok) out.push(j.path); else { toast(j.error || "Upload failed."); return out; }
    } catch { toast("Upload failed."); return out; }
  }
  if (out.length) toast(out.length === 1 ? "File added." : `${out.length} files added.`);
  return out;
}
setInterval(() => { if (ws && ws.readyState === 1 && !document.hidden) ws.send('{"a":"ping"}'); }, 25000);
connect();
