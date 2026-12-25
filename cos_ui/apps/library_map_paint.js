/* Draws the office's brain (library_map_shape.js) on a plain 2D canvas.

   Nothing here draws on its own: a frame is drawn when something changed, and
   an animation always ends. Cafreso Linux has no graphics card, so there is no
   WebGL, and while a big brain is being moved the last picture is moved
   instead of drawing thousands of folds again. */
import { W, H, layout, noteAt, cortex, back, stem } from './library_map_shape.js';

const DAY = 86400000;
export const AGES = [['Today', DAY], ['This week', 7 * DAY], ['This month', 30 * DAY], ['Older', Infinity]];
const ageOf = (at, now) => { const d = now - at; return d < DAY ? 0 : d < 7 * DAY ? 1 : d < 30 * DAY ? 2 : 3; };

const rgb = (hex) => { const h = hex.trim().replace('#', ''); const f = h.length === 3 ? [...h].map(c => c + c).join('') : h; return [0, 2, 4].map(i => parseInt(f.slice(i, i + 2), 16)); };
const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));
const css = (c, a) => a === undefined ? `rgb(${c.join(',')})` : `rgba(${c.join(',')},${a})`;

export function inks(el) {
  const s = getComputedStyle(el), v = (n) => rgb(s.getPropertyValue(n) || '#888888');
  const dark = s.colorScheme === 'dark' || v('--paper')[0] < 100;
  const paper = v('--paper-2'), ink = v('--ink'), accent = v('--accent');
  const old = dark ? mix(v('--paper-3'), ink, 0.10) : mix(v('--paper'), v('--line-2'), 0.42);
  return { dark, paper, ink, accent, ink2: v('--ink-2'),
    groove: dark ? mix(v('--paper'), [0, 0, 0], 0.45) : mix(v('--line-3'), v('--ink-2'), 0.45),
    under: dark ? mix(old, [0, 0, 0], 0.5) : mix(old, v('--ink-2'), 0.34),
    empty: dark ? mix(v('--paper'), ink, 0.05) : mix(v('--line-3'), v('--ink-2'), 0.22),
    stem: dark ? mix(v('--paper-3'), ink, 0.02) : v('--line-2'),
    age: dark ? [mix(old, accent, 0.6), mix(old, accent, 0.34), mix(old, accent, 0.15), old]
      : [mix(old, accent, 0.55), mix(old, accent, 0.3), mix(old, accent, 0.12), old],
    font: s.getPropertyValue('--font') || 'sans-serif' };
}

function curve(ctx, line) {                         // through the middles of the pieces, so no corners
  const n = line.length;
  let a = line[n - 1], b = line[0];
  ctx.moveTo((a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
  for (let i = 0; i < n; i++) { a = line[i]; b = line[(i + 1) % n]; ctx.quadraticCurveTo(a[0], a[1], (a[0] + b[0]) / 2, (a[1] + b[1]) / 2); }
}
const pathOf = (line) => { const p = new Path2D(); curve(p, line); p.closePath(); return p; };

/* Text broken into lines that fit; the last one ends in … when there is more. */
function wrap(ctx, text, width, most) {
  const words = text.split(/\s+/).filter(Boolean), out = [];
  let line = '';
  for (let i = 0; i < words.length; i++) {
    let w = words[i];
    if (ctx.measureText(w).width > width) { while (w.length > 1 && ctx.measureText(w + '…').width > width) w = w.slice(0, -1); w += '…'; }
    const next = line ? line + ' ' + w : w;
    if (ctx.measureText(next).width <= width) { line = next; continue; }
    if (out.length === most - 1) { let l = line; while (l && ctx.measureText(l + '…').width > width) l = l.slice(0, -1); out.push(l.trimEnd() + '…'); return { lines: out, all: false }; }
    out.push(line); line = w;
  }
  if (line) out.push(line);
  return { lines: out, all: true };
}
const plain = (text) => text.replace(/```[\s\S]*?(```|$)/g, ' ').replace(/^#{1,6}\s+/gm, '').replace(/\[\[([^\]|]*\|)?([^\]]*)\]\]/g, '$2').replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/[*_`>|]+/g, '').trim();

export class Brain {
  constructor(canvas, on) {
    this.canvas = canvas; this.on = on;                    // on: {view, texts, focus}
    this.view = { x: W / 2, y: H / 2, k: 1 };
    this.still = matchMedia('(prefers-reduced-motion: reduce)');
    this.texts = new Map(); this.flash = new Map();
    this.hover = -1; this.pick = -1; this.lit = null; this.until = Infinity; this.fibres = true;
    this.paths = {}; this.frames = 0; this.seen = []; this.shot = { image: document.createElement('canvas'), view: null };
    for (const [n, l] of [['cortex', cortex], ['back', back], ['stem', stem]]) this.paths[n] = pathOf(l);
  }

  give(data) {
    const old = this.data ? new Map(this.data.notes.map(n => [n.path + (n.fact || ''), n.at])) : null;
    this.data = data;
    this.map = layout(data.notes, data.subjects, data.near);
    this.next = data.notes.map(() => []);
    data.links.forEach(([a, b]) => { this.next[a].push(b); this.next[b].push(a); });
    this.region = new Map(this.map.regions.map(g => [g.i, g]));
    this.texts.clear();
    if (old && !this.still.matches) data.notes.forEach((n, i) => { if (old.get(n.path + (n.fact || '')) !== n.at && this.flash.size < 40) this.flash.set(i, performance.now()); });
    this.colours();
  }
  colours() { this.ink = inks(this.canvas); this.draw(); }
  resize(w, h) {
    const whole = !this.w || this.isWhole();
    this.w = w; this.h = h;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    this.dpr = dpr; this.canvas.width = Math.round(w * dpr); this.canvas.height = Math.round(h * dpr);
    if (whole) this.view = this.whole();
    this.now();
  }
  whole() { return { x: W / 2, y: H / 2 + 2, k: Math.min(this.w / (W - 10), this.h / (H + 6)) }; }
  isWhole() { return this.view.k <= this.whole().k * 1.04; }
  at(x, y) { return [(x - this.w / 2) / this.view.k + this.view.x, (y - this.h / 2) / this.view.k + this.view.y]; }
  to(x, y) { return [(x - this.view.x) * this.view.k + this.w / 2, (y - this.view.y) * this.view.k + this.h / 2]; }
  noteAt(sx, sy) { const i = this.map ? noteAt(this.map, ...this.at(sx, sy)) : -1; return i >= 0 && this.data.notes[i].at <= this.until ? i : -1; }
  hold(v) {
    const low = this.whole().k, k = Math.max(low, Math.min(low * 60, v.k));
    const hw = this.w / 2 / k, hh = this.h / 2 / k;
    return { k, x: hw * 2 >= W ? W / 2 : Math.max(hw - 60, Math.min(W - hw + 60, v.x)), y: hh * 2 >= H ? H / 2 + 2 : Math.max(hh - 60, Math.min(H - hh + 60, v.y)) };
  }

  /* ---- moving ---- */
  zoom(by, sx = this.w / 2, sy = this.h / 2) {
    const [x, y] = this.at(sx, sy), k = Math.max(this.whole().k, Math.min(this.whole().k * 60, this.view.k * by));
    this.go({ k, x: x - (sx - this.w / 2) / k, y: y - (sy - this.h / 2) / k });
  }
  pan(dx, dy) { this.go({ ...this.view, x: this.view.x - dx / this.view.k, y: this.view.y - dy / this.view.k }); }
  go(v) { this.flying = null; this.view = this.hold(v); this.moving = performance.now(); this.draw(); }
  fly(v) {
    v = this.hold(v);
    if (this.still.matches) return this.go(v);
    this.flying = { from: this.view, to: v, at: performance.now(), ms: 460 };
    this.draw();
  }
  flyWhole() { this.fly(this.whole()); }
  flySubject(s) {
    const g = this.region.get(s);
    if (!g || !g.box) return;
    const [x0, y0, x1, y1] = g.box;
    this.fly({ x: (x0 + x1) / 2, y: (y0 + y1) / 2, k: Math.min(this.w / (x1 - x0 + 40), this.h / (y1 - y0 + 40)) });
  }
  /* Close enough to read it. */
  flyNote(i) {
    const f = this.map.folds[i];
    if (!f) return;
    const near = Math.min(this.w * 0.52 / Math.max(f.w, 1), this.h * 0.56 / Math.max(f.h, 1)), k = Math.max(Math.min(this.view.k, near * 1.3), near);
    this.fly({ x: f.cx, y: f.cy, k });
  }
  /* The next note that way, for the arrow keys. */
  beside(i, dx, dy) {
    const from = this.map.folds[i];
    if (!from) return this.map.folds.findIndex((f, j) => f && this.shown(j));
    let best = i, low = Infinity;
    this.map.folds.forEach((f, j) => {
      if (!f || j === i || !this.shown(j)) return;
      const x = f.x - from.x, y = f.y - from.y, along = x * dx + y * dy, off = Math.abs(x * dy - y * dx);
      if (along > 0 && along > off * 0.6) { const d = along + off * 1.6; if (d < low) { low = d; best = j; } }
    });
    return best;
  }
  shown(i) { return this.data.notes[i].at <= this.until; }
  /* What only lies on top (which note is pointed at or chosen) leaves the brain under it as drawn. */
  set(what) { const top = Object.keys(what).every(k => k === 'hover' || (k === 'pick' && (what.pick >= 0) === (this.pick >= 0))); Object.assign(this, what); this.draw(top); }
  /* A pulse runs out along the links of a note. */
  fire(i) { this.pulse = this.still.matches || !this.next[i].length ? null : { i, at: performance.now(), ms: 720 }; this.draw(true); }

  /* ---- drawing ---- */
  draw(top) { if (!top) this.stale = true; if (!this.wait && this.w) this.wait = requestAnimationFrame(() => { this.wait = 0; this.now(); }); }
  stop() { cancelAnimationFrame(this.wait); clearTimeout(this.settle); this.dead = true; }

  now() {
    if (this.dead || !this.map || !this.w || !this.ink) return;
    const t = performance.now(), ctx = this.canvas.getContext('2d');
    let more = false;
    if (this.flying) {
      const p = Math.min(1, (t - this.flying.at) / this.flying.ms), e = 1 - (1 - p) ** 3, { from, to } = this.flying;
      const k = from.k * (to.k / from.k) ** e, g = Math.abs(to.k - from.k) < 1e-6 ? e : (1 / k - 1 / from.k) / (1 / to.k - 1 / from.k);
      this.view = { k, x: from.x + (to.x - from.x) * g, y: from.y + (to.y - from.y) * g };
      if (p < 1) more = true; else this.flying = null;
    }
    const busy = more || (this.moving && t - this.moving < 130), s = this.shot, same = s.view && s.view.k === this.view.k && s.view.x === this.view.x && s.view.y === this.view.y && s.image.width === this.canvas.width && s.image.height === this.canvas.height;
    /* Thousands of folds are too slow to draw again for every step of a move: move the picture, then draw once it rests. */
    if (busy && s.view && !same && this.seen.length > 900) {
      const z = this.view.k / s.view.k, d = this.dpr;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.fillStyle = css(this.ink.paper); ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);
      ctx.drawImage(s.image, (this.w / 2 + (s.view.x - this.view.x) * this.view.k - this.w / 2 * z) * d, (this.h / 2 + (s.view.y - this.view.y) * this.view.k - this.h / 2 * z) * d, s.image.width * z, s.image.height * z);
      this.stale = true;
      clearTimeout(this.settle);
      if (more) this.draw(); else this.settle = setTimeout(() => this.draw(), 140);
      this.frames++; this.on.view(this);
      return;
    }
    if (this.stale || !same) {
      this.stale = false;
      if (s.image.width !== this.canvas.width || s.image.height !== this.canvas.height) { s.image.width = this.canvas.width; s.image.height = this.canvas.height; }
      this.scene(s.image.getContext('2d'));
      s.view = { ...this.view };
    }
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(s.image, 0, 0);
    if (this.running(ctx, t)) more = true;
    this.frames++;
    this.on.view(this);
    if (more) this.draw(!this.flying);
  }

  scene(ctx) {
    const { ink, view, map, data } = this, d = this.dpr, k = view.k, now = Date.now(), notes = data.notes;
    ctx.setTransform(d, 0, 0, d, 0, 0);
    ctx.fillStyle = css(ink.paper); ctx.fillRect(0, 0, this.w, this.h);
    const tx = this.w / 2 - view.x * k, ty = this.h / 2 - view.y * k;
    const world = (dy = 0) => ctx.setTransform(d * k, 0, 0, d * k, d * tx, d * (ty + dy));
    const [x0, y0] = this.at(0, 0), [x1, y1] = this.at(this.w, this.h);
    const seen = [];
    for (let i = 0; i < notes.length; i++) { const f = map.folds[i]; if (f && f.x + f.r * 3 > x0 && f.x - f.r * 3 < x1 && f.y + f.r * 3 > y0 && f.y - f.r * 3 < y1) seen.push(i); }
    this.seen = seen;
    world(); ctx.fillStyle = css(ink.stem); ctx.fill(this.paths.stem);
    const lift = Math.min(3, Math.max(0.7, k * 0.9));
    for (const shell of ['back', 'cortex']) {
      const mine = seen.filter(i => (map.folds[i].subject === map.small) === (shell === 'back'));
      ctx.save();
      world(lift + 1); ctx.fillStyle = css(ink.dark ? [0, 0, 0] : ink.ink2, ink.dark ? 0.5 : 0.35); ctx.fill(this.paths[shell]);
      world(); ctx.fillStyle = css(ink.groove); ctx.fill(this.paths[shell]); ctx.clip(this.paths[shell]);
      const heaps = new Map();
      for (const i of mine) {
        const n = notes[i], key = n.at > this.until ? 'none' : (this.lit && !this.lit.has(i) ? 'dim' : '') + ageOf(n.at, Math.min(now, this.until === Infinity ? now : this.until));
        if (heaps.has(key)) heaps.get(key).push(i); else heaps.set(key, [i]);
      }
      const trace = (list) => { ctx.beginPath(); for (const i of list) curve(ctx, map.folds[i].line); };
      for (const [key, list] of heaps) {
        if (key === 'none') { world(); trace(list); ctx.fillStyle = css(ink.empty); ctx.fill(); continue; }
        const dim = key.startsWith('dim'), top = ink.age[+key.slice(-1)];
        const face = dim ? mix(top, ink.groove, ink.dark ? 0.72 : 0.6) : top;
        world(lift); trace(list); ctx.fillStyle = css(mix(face, ink.under, dim ? 0.3 : 0.75)); ctx.fill();
        world(); trace(list); ctx.fillStyle = css(face); ctx.fill();
      }
      /* Light from above and to the left, so it is round. */
      world();
      const glow = shell === 'cortex' ? ctx.createRadialGradient(380, 190, 60, 470, 330, 600) : ctx.createRadialGradient(740, 560, 10, 770, 590, 170);
      glow.addColorStop(0, `rgba(255,255,255,${ink.dark ? 0.07 : 0.3})`); glow.addColorStop(0.55, 'rgba(255,255,255,0)'); glow.addColorStop(1, `rgba(${ink.dark ? '0,0,0,.42' : '60,42,20,.26'})`);
      ctx.fillStyle = glow; ctx.fillRect(0, 0, W, H);
      ctx.restore();
    }
    ctx.setTransform(d, 0, 0, d, 0, 0);
    if (this.fibres) this.links(ctx, now);
    this.names(ctx);
  }

  bow(a, b) {                                      // a link is an arc, and a long one bends towards the middle of the brain
    const A = this.map.folds[a], B = this.map.folds[b], mx = (A.x + B.x) / 2, my = (A.y + B.y) / 2, long = Math.hypot(A.x - B.x, A.y - B.y);
    const side = a < b ? 1 : -1, t = 0.22 * side * ((a + b) % 2 ? 1 : -1), pull = long / 1500;
    return [this.to(A.x, A.y), this.to(mx - (B.y - A.y) * t + (500 - mx) * pull, my + (B.x - A.x) * t + (330 - my) * pull), this.to(B.x, B.y)];
  }
  links(ctx) {
    const { ink, data, map } = this, n = data.links.length, all = !this.lit && this.pick < 0;
    const alpha = Math.min(0.2, Math.max(0.05, 1.7 / Math.sqrt(n + 1))) * (all ? 1 : 0.4);
    if (n > 6000 && this.view.k < this.whole().k * 3) return;      // too many to tell apart from here
    ctx.beginPath();
    for (const [a, b] of data.links) {
      if (!map.folds[a] || !map.folds[b] || !this.shown(a) || !this.shown(b)) continue;
      const [p, m, q] = this.bow(a, b);
      if (Math.max(p[0], q[0], m[0]) < 0 || Math.min(p[0], q[0], m[0]) > this.w || Math.max(p[1], q[1], m[1]) < 0 || Math.min(p[1], q[1], m[1]) > this.h) continue;
      ctx.moveTo(p[0], p[1]); ctx.quadraticCurveTo(m[0], m[1], q[0], q[1]);
    }
    ctx.strokeStyle = css(ink.ink, alpha); ctx.lineWidth = 1; ctx.stroke();
  }

  names(ctx) {
    const { ink, data, map, view } = this, k = view.k, ask = [], chosen = this.pick >= 0;
    ctx.textBaseline = 'middle';
    const fits = (f) => f && f.w * k >= 62 && f.h * k >= 14, titled = new Map();
    for (const i of this.seen) if (fits(map.folds[i])) titled.set(map.folds[i].subject, (titled.get(map.folds[i].subject) || 0) + 1);
    /* Subjects first, the biggest first, none over another. */
    const taken = this.labels = [];
    for (const g of map.regions.filter(x => x.box).sort((a, b) => b.r - a.r)) {
      const here = g.r * k * 2;
      if (here < 44 || here > Math.max(this.w, this.h) * 1.2 || chosen) continue;
      const high = titled.get(g.i) > g.notes.length * 0.45, dim = this.lit && !g.notes.some(i => this.lit.has(i));
      let [x, y] = this.to(g.x, g.y);
      if (x < 0 || y < 0 || x > this.w || y > this.h) continue;
      if (high) y = this.to(0, g.box[1])[1] + 10;                      // the notes say their own names now: move to the edge
      const size = high || dim ? 12.5 : Math.max(12.5, Math.min(17, here / 9));
      ctx.font = `700 ${size}px ${ink.font}`; ctx.textAlign = 'center';
      const w = ctx.measureText(g.name).width + 14, h = size + 9;
      if (w > here * 1.6) continue;
      x = Math.max(w / 2 + 4, Math.min(this.w - w / 2 - 4, x)); y = Math.max(h / 2 + 4, Math.min(this.h - h / 2 - 4, y));
      if (taken.some(b => Math.abs(b[0] - x) < (b[2] + w) / 2 && Math.abs(b[1] - y) < (b[3] + h) / 2)) continue;
      taken.push([x, y, w, h, g.name, size, dim]);
    }
    for (const i of this.seen) {
      const f = map.folds[i], n = data.notes[i], w = f.w * k, h = f.h * k;
      if (!fits(f) || !this.shown(i)) continue;
      const [cx, cy] = this.to(f.cx, f.cy);
      if (cx + w / 2 < 0 || cx - w / 2 > this.w || cy + h / 2 < 0 || cy - h / 2 > this.h) continue;
      const read = w > 210 && h > 92, big = w > 330 && h > 150, dim = this.lit && !this.lit.has(i), line = big ? 22 : 18, said = big ? 15 : 13;
      let got = null, size = 0;
      for (size of n.fact ? (big ? [19, 16, 13] : [15, 13, 12, 11]) : big ? [21, 18, 15] : read ? [17, 15, 13] : w > 130 && h > 50 ? [15, 13, 12, 11] : [12, 11]) {
        ctx.font = `650 ${size}px ${ink.font}`;
        const most = Math.floor((read && !n.fact ? h * 0.42 : h) / (size * 1.22));
        if (most < 1) continue;
        got = wrap(ctx, n.title, w, Math.min(most, n.fact ? 9 : 4));
        if (got.all) break;
      }
      if (!got || (!got.all && got.lines.join(' ').length < Math.min(26, n.title.length * 0.55))) continue;
      const step = size * 1.22, text = read && !n.fact ? this.texts.get(n.path) : null;
      let body = null, high = got.lines.length * step;
      if (read && !n.fact) {
        if (text === undefined) ask.push(n.path);
        const room = Math.floor((h - high - 8) / line);
        if (text && room > 0) {
          ctx.font = `400 ${said}px ${ink.font}`;
          let all = plain(text).replace(/\s+/g, ' '); if (all.toLowerCase().startsWith(n.title.toLowerCase())) all = all.slice(n.title.length).trim();
          body = wrap(ctx, all, w, Math.min(room, 40)).lines; high += 6 + body.length * line;
        }
      }
      const y = cy - high / 2 + step / 2, wide = Math.max(...got.lines.map(l => l.length)) * size * 0.56;
      if (!read && taken.some(b => Math.abs(b[0] - cx) < (b[2] + wide) / 2 && Math.abs(b[1] - cy) < (b[3] + high) / 2 - 2)) continue;
      ctx.textAlign = 'center'; ctx.font = `650 ${size}px ${ink.font}`; ctx.fillStyle = css(ink.ink, dim ? 0.5 : 0.96);
      got.lines.forEach((l, j) => ctx.fillText(l, cx, y + j * step));
      if (body) { ctx.font = `400 ${said}px ${ink.font}`; ctx.fillStyle = css(ink.ink, dim ? 0.45 : 0.86); ctx.textAlign = 'left'; const top = y + got.lines.length * step + 4; body.forEach((l, j) => ctx.fillText(l, cx - w / 2, top + j * line)); }
    }
    ctx.textAlign = 'center';
    for (const [x, y, w, h, name, size, dim] of taken) {
      ctx.font = `700 ${size}px ${ink.font}`;
      ctx.fillStyle = css(ink.paper, dim ? 0.6 : 0.9); ctx.beginPath(); ctx.roundRect(x - w / 2, y - h / 2, w, h, h / 2); ctx.fill();
      ctx.fillStyle = css(dim ? ink.ink2 : ink.ink); ctx.fillText(name, x, y + 0.5);
    }
    if (ask.length && !this.flying) this.on.texts(ask.slice(0, 40));
  }

  /* What is on top and may move: the chosen note, its links, new notes. True while it has more to do. */
  running(ctx, t) {
    const { ink, map } = this, d = this.dpr, k = this.view.k;
    let more = false;
    const ring = (i, colour, wide, alpha = 1) => {
      const f = map.folds[i]; if (!f) return;
      ctx.save(); ctx.setTransform(d * k, 0, 0, d * k, d * (this.w / 2 - this.view.x * k), d * (this.h / 2 - this.view.y * k));
      ctx.clip(this.paths[f.subject === map.small ? 'back' : 'cortex']);
      ctx.beginPath(); curve(ctx, f.line); ctx.closePath(); ctx.lineWidth = wide / k; ctx.strokeStyle = css(colour, alpha); ctx.stroke(); ctx.restore();
    };
    ctx.setTransform(d, 0, 0, d, 0, 0);
    const i = this.pick >= 0 ? this.pick : this.hover;
    if (i >= 0 && map.folds[i] && this.shown(i)) {
      let p = 1;
      if (this.pulse && this.pulse.i === i) { p = Math.min(1, (t - this.pulse.at) / this.pulse.ms); if (p < 1) more = true; else this.pulse = null; }
      const e = 1 - (1 - p) ** 2;
      /* Links leave from the edge of a fold, so they never run over its words. */
      ctx.save();
      const f = map.folds[i], z = this.view, hole = new Path2D(), own = new Path2D(); curve(own, f.line); own.closePath();
      hole.rect(-1e4, -1e4, 3e4, 3e4); hole.addPath(own, new DOMMatrix([z.k, 0, 0, z.k, this.w / 2 - z.x * z.k, this.h / 2 - z.y * z.k])); ctx.clip(hole, 'evenodd');
      for (const j of this.next[i].slice(0, 120)) {
        if (!map.folds[j] || !this.shown(j)) continue;
        const [a, m, b] = this.bow(i, j), at = [0, 1].map(q => (1 - e) ** 2 * a[q] + 2 * (1 - e) * e * m[q] + e * e * b[q]);
        const half = [0, 1].map(q => a[q] + (m[q] - a[q]) * e);
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.quadraticCurveTo(half[0], half[1], at[0], at[1]);
        ctx.lineCap = 'round'; ctx.strokeStyle = css(ink.paper, 0.85); ctx.lineWidth = 4.5; ctx.stroke(); ctx.strokeStyle = css(ink.ink); ctx.lineWidth = 1.8; ctx.stroke();
        ctx.beginPath(); ctx.arc(at[0], at[1], 4, 0, 6.3); ctx.fillStyle = css(ink.ink); ctx.fill(); ctx.lineWidth = 1.5; ctx.strokeStyle = css(ink.paper); ctx.stroke();
      }
      ctx.restore();
    }
    if (this.hover >= 0 && this.hover !== this.pick) ring(this.hover, ink.ink, 2.5);
    if (this.pick >= 0) { ring(this.pick, ink.paper, 7); ring(this.pick, ink.ink, 3.5); }
    for (const [n, at] of this.flash) {
      const p = (t - at) / 1500;
      if (p >= 1) { this.flash.delete(n); continue; }
      const f = map.folds[n]; more = true;
      if (f) { const [x, y] = this.to(f.x, f.y); ctx.beginPath(); ctx.arc(x, y, f.r * k + p * 60, 0, 6.3); ctx.lineWidth = 3; ctx.strokeStyle = css(ink.accent, 1 - p); ctx.stroke(); }
    }
    return more || this.flash.size > 0;
  }
}
