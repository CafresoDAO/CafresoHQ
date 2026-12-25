/* The shape of the office's brain: plain geometry, no drawing, so it is tested
   under node (scripts/test_the_library_map_is_a_brain_you_can_read.py).

   Seen from its left side, front on the left. Every subject has a region of the
   cortex, every note is one fold of it, and a fold is as big as there is in the
   note. Nothing is random: the same Library always gives the same brain. */

export const W = 1000, H = 720;

/* The outline, clockwise from the front; smoothed through every point. */
const CORTEX = [[52, 402], [58, 290], [122, 176], [244, 94], [400, 52], [566, 50], [728, 92], [862, 180], [938, 306], [944, 422],
  [884, 512], [770, 548], [648, 540], [560, 560], [470, 606], [340, 622], [228, 584], [176, 520], [104, 484]];
const BACK = [[650, 540], [742, 536], [838, 528], [900, 536], [896, 604], [822, 658], [724, 666], [652, 622]];
const STEM = [[560, 580], [630, 566], [668, 612], [688, 668], [706, 716], [636, 718], [610, 660]];

function smooth(points, steps = 10) {
  const n = points.length, out = [];
  for (let i = 0; i < n; i++) {
    const [a, b, c, d] = [-1, 0, 1, 2].map(k => points[(i + k + n) % n]);
    for (let s = 0; s < steps; s++) {
      const t = s / steps, t2 = t * t, t3 = t2 * t;
      out.push([0, 1].map(k => 0.5 * (2 * b[k] + (c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t2 + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t3)));
    }
  }
  return out;
}

export function inside(x, y, poly) {
  let hit = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}

/* A steady "random" number for a grid cell, and a smooth field made of them. */
function chance(i, j) {
  let h = Math.imul(i | 0, 374761393) + Math.imul(j | 0, 668265263);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}
function field(x, y) {
  const i = Math.floor(x), j = Math.floor(y), ease = t => t * t * (3 - 2 * t);
  const u = ease(x - i), v = ease(y - j);
  return (chance(i, j) * (1 - u) + chance(i + 1, j) * u) * (1 - v) + (chance(i, j + 1) * (1 - u) + chance(i + 1, j + 1) * u) * v;
}
const hash = (text) => { let h = 2166136261; for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619); return h >>> 0; };

/* The edge ripples as the folds behind it do. */
const ripple = (poly, much) => poly.map(([x, y]) => [x + much * (field(x / 52 + 5, y / 52) - 0.5), y + much * (field(x / 52, y / 52 + 9) - 0.5)]);
export const cortex = ripple(smooth(CORTEX), 24), back = ripple(smooth(BACK), 14), stem = smooth(STEM);

/* Every border is bent by the same field, so two neighbours still meet exactly. */
export const bend = (x, y) => [
  x + 50 * (field(x / 96 + 31, y / 96) - 0.5) + 12 * (field(x / 30, y / 30 + 57) - 0.5),
  y + 50 * (field(x / 96, y / 96 + 83) - 0.5) + 12 * (field(x / 30 + 19, y / 30) - 0.5)];
export function unbend(x, y) {
  let u = x, v = y;
  for (let k = 0; k < 24; k++) { const [a, b] = bend(u, v); u += (x - a) * 0.7; v += (y - b) * 0.7; }
  return [u, v];
}

/* Share an area (given as points in it) between sites so each gets its due.
   Each step moves a site to the middle of what it holds and grows the ones that
   hold too little: a weighted Voronoi diagram, relaxed. */
export function share(points, sites, due, rounds) {
  const n = sites.length, m = points.length / 2;
  if (!n || !m) return sites.map(() => 0);
  const weight = new Float64Array(n), sum = due.reduce((a, b) => a + b, 0) || 1;
  const want = due.map(d => d / sum * m);
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (let i = 0; i < m; i++) { x0 = Math.min(x0, points[2 * i]); x1 = Math.max(x1, points[2 * i]); y0 = Math.min(y0, points[2 * i + 1]); y1 = Math.max(y1, points[2 * i + 1]); }
  const area = Math.max(1, (x1 - x0) * (y1 - y0)), each = area / m;            // what one point stands for
  const size = Math.max(4, Math.sqrt(area / n) * 1.1), cols = Math.ceil((x1 - x0) / size) + 1, lines = Math.ceil((y1 - y0) / size) + 1;
  const few = n < 24, near = new Array(few ? 0 : cols * lines);
  const all = Array.from({ length: n }, (_, i) => i);
  for (let r = 0; r < rounds; r++) {
    if (!few) {
      near.fill(null);
      for (let i = 0; i < n; i++) {
        const c = Math.floor((sites[i][0] - x0) / size), l = Math.floor((sites[i][1] - y0) / size);
        for (let dl = -2; dl <= 2; dl++) for (let dc = -2; dc <= 2; dc++) {
          if (c + dc < 0 || c + dc >= cols || l + dl < 0 || l + dl >= lines) continue;
          const at = (l + dl) * cols + c + dc;
          if (near[at]) near[at].push(i); else near[at] = [i];
        }
      }
    }
    const sx = new Float64Array(n), sy = new Float64Array(n), got = new Float64Array(n);
    for (let i = 0; i < m; i++) {
      const x = points[2 * i], y = points[2 * i + 1];
      const pool = few ? all : near[Math.floor((y - y0) / size) * cols + Math.floor((x - x0) / size)] || all;
      let best = -1, low = Infinity;
      for (let k = 0; k < pool.length; k++) {
        const s = pool[k], dx = x - sites[s][0], dy = y - sites[s][1], d = dx * dx + dy * dy - weight[s];
        if (d < low) { low = d; best = s; }
      }
      sx[best] += x; sy[best] += y; got[best]++;
    }
    const ease = r < rounds * 0.7 ? 0.8 : 0.35;
    let mean = 0;
    for (let s = 0; s < n; s++) {
      if (got[s]) { sites[s][0] += (sx[s] / got[s] - sites[s][0]) * ease; sites[s][1] += (sy[s] / got[s] - sites[s][1]) * ease; }
      else { const p = Math.floor(chance(s, r) * m); sites[s][0] = points[2 * p]; sites[s][1] = points[2 * p + 1]; weight[s] = 0; }
      weight[s] += (want[s] - got[s]) * each * 0.32;
      const most = size * size * 0.9; if (!few) weight[s] = Math.max(-most, Math.min(most, weight[s]));
      mean += weight[s] / n;
    }
    for (let s = 0; s < n; s++) weight[s] -= mean;
  }
  return Array.from(weight);
}

/* The cell of one site: the frame, cut by the line between it and each other one. */
export function cells(frame, sites, weight) {
  const n = sites.length;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const s of sites) { x0 = Math.min(x0, s[0]); x1 = Math.max(x1, s[0]); y0 = Math.min(y0, s[1]); y1 = Math.max(y1, s[1]); }
  const size = Math.max(3, Math.sqrt(Math.max(1, (x1 - x0) * (y1 - y0)) / n) * 1.5), cols = Math.ceil((x1 - x0) / size) + 1, lines = Math.ceil((y1 - y0) / size) + 1;
  const grid = new Map();
  sites.forEach((s, i) => { const k = Math.floor((s[1] - y0) / size) * cols + Math.floor((s[0] - x0) / size); if (grid.has(k)) grid.get(k).push(i); else grid.set(k, [i]); });
  return sites.map(([px, py], i) => {
    let poly = frame.map(p => [p[0], p[1]]);
    const c = Math.floor((px - x0) / size), l = Math.floor((py - y0) / size);
    for (let ring = 0; ring <= Math.max(cols, lines) && poly.length; ring++) {
      if (ring > 2) {
        const far = Math.max(...poly.map(p => Math.hypot(p[0] - px, p[1] - py)));
        if ((ring - 1) * size > far * 2.3) break;
      }
      for (let dl = -ring; dl <= ring; dl++) for (let dc = -ring; dc <= ring; dc += Math.abs(dl) === ring ? 1 : 2 * ring || 1) {
        if (c + dc < 0 || c + dc >= cols || l + dl < 0 || l + dl >= lines) continue;
        for (const j of grid.get((l + dl) * cols + c + dc) || []) {
          if (j === i) continue;
          const [qx, qy] = sites[j], nx = qx - px, ny = qy - py;
          const at = (qx * qx + qy * qy - px * px - py * py + weight[i] - weight[j]) / 2;
          const cut = [];
          for (let k = 0; k < poly.length; k++) {
            const a = poly[k], b = poly[(k + 1) % poly.length], da = a[0] * nx + a[1] * ny - at, db = b[0] * nx + b[1] * ny - at;
            if (da <= 0) cut.push(a);
            if ((da < 0 && db > 0) || (da > 0 && db < 0)) { const t = da / (da - db); cut.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]); }
          }
          poly = cut;
        }
      }
    }
    return poly;
  });
}

/* Points on an even grid that lie in this shape. */
function fill(want, x0, y0, x1, y1, test) {
  let step = Math.sqrt((x1 - x0) * (y1 - y0) / want), out = [];
  for (let go = 0; go < 6; go++) {
    out = [];
    for (let y = y0 + step / 2; y < y1; y += step) for (let x = x0 + step / 2; x < x1; x += step) if (test(x, y)) out.push(x, y);
    if (out.length / 2 >= want * 0.75) break;
    step *= Math.max(0.35, Math.min(0.9, Math.sqrt((out.length / 2 + 1) / want)));
  }
  return out;
}
const box = (poly) => [Math.min(...poly.map(p => p[0])), Math.min(...poly.map(p => p[1])), Math.max(...poly.map(p => p[0])), Math.max(...poly.map(p => p[1]))];
const middle = (poly) => {
  let a = 0, x = 0, y = 0;
  for (let i = 0; i < poly.length; i++) { const p = poly[i], q = poly[(i + 1) % poly.length], c = p[0] * q[1] - q[0] * p[1]; a += c; x += (p[0] + q[0]) * c; y += (p[1] + q[1]) * c; }
  return Math.abs(a) < 1e-6 ? poly[0] || [0, 0] : [x / (3 * a), y / (3 * a)];
};
export const areaOf = (poly) => { let a = 0; for (let i = 0; i < poly.length; i++) { const p = poly[i], q = poly[(i + 1) % poly.length]; a += p[0] * q[1] - q[0] * p[1]; } return Math.abs(a / 2); };

/* One fold's outline: the cell drawn in a little from its neighbours, its edges
   cut into short pieces and bent. Drawn as curves through the middles, it has no corners. */
function outline(cell, gap) {
  if (cell.length < 3) return null;
  const c = middle(cell), r = Math.sqrt(areaOf(cell) / Math.PI), pull = Math.max(0.55, 1 - gap / Math.max(r, 1)), step = Math.max(2.5, Math.min(16, r * 0.55)), out = [];
  for (let i = 0; i < cell.length; i++) {
    const a = cell[i], b = cell[(i + 1) % cell.length], long = Math.hypot(b[0] - a[0], b[1] - a[1]), k = Math.max(1, Math.round(long / step));
    if (long < step * 0.2) continue;
    for (let s = 0; s < k; s++) {
      const t = (s + 0.5) / k, x = a[0] + (b[0] - a[0]) * t, y = a[1] + (b[1] - a[1]) * t;
      out.push(bend(c[0] + (x - c[0]) * pull, c[1] + (y - c[1]) * pull));
    }
  }
  return out.length > 2 ? out : null;
}

/* The widest box round (x, y) for words that stays inside the fold and the brain. */
function room(line, x, y, shell) {
  let best = { cx: x, cy: y, w: 0, h: 0 }, score = 0;
  let y0 = Infinity, y1 = -Infinity; for (const p of line) { y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]); }
  /* Where the fold is at a height: from its left edge to its right one. */
  const span = (at) => {
    const cuts = [];
    for (const poly of [line, shell]) {
      const xs = [];
      for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) { const a = poly[j], b = poly[i]; if ((a[1] > at) !== (b[1] > at)) xs.push(a[0] + (b[0] - a[0]) * (at - a[1]) / (b[1] - a[1])); }
      xs.sort((a, b) => a - b);
      let l = null; for (let k = 0; k + 1 < xs.length; k += 2) if (!l || xs[k + 1] - xs[k] > l[1] - l[0]) l = [xs[k], xs[k + 1]];
      if (!l) return null;
      cuts.push(l);
    }
    return [Math.max(cuts[0][0], cuts[1][0]), Math.min(cuts[0][1], cuts[1][1])];
  };
  const rows = 12, spans = Array.from({ length: rows }, (_, k) => span(y0 + (y1 - y0) * (k + 0.5) / rows));
  for (let a = 0; a < rows; a++) {
    let l = -Infinity, r = Infinity;
    for (let b = a; b < rows; b++) {
      if (!spans[b]) break;
      l = Math.max(l, spans[b][0]); r = Math.min(r, spans[b][1]);
      const w = r - l, h = (y1 - y0) * (b - a + 1) / rows, s = Math.min(w, h * 2.6) * Math.min(h, w * 0.8);
      if (w <= 0) break;
      if (s > score) { score = s; best = { cx: (l + r) / 2, cy: y0 + (y1 - y0) * (a + b + 1) / 2 / rows, w: w * 0.9, h: h * 0.9 }; }
    }
  }
  return best;
}

/* How much of the cortex a note takes: more for more words, but gently. */
export const weigh = (words) => 1 + Math.sqrt(Math.min(words || 0, 4000)) / 11;

/* notes: [{subject, words, path}], subjects: [{name, other}], near: [[a, b, how much]]
   -> { regions: [{x, y, r, cell, notes}], folds: [{x, y, r, room, line}] } */
export function layout(notes, subjects, near) {
  const regions = subjects.map((s, i) => ({ i, name: s.name, other: !!s.other, notes: [], due: 0 }));
  notes.forEach((n, i) => { const g = regions[n.subject]; if (g) { g.notes.push(i); g.due += weigh(n.words); } });
  const folds = new Array(notes.length).fill(null);
  /* What fits no subject lives in the small brain at the back, when there are subjects beside it. */
  const small = regions.length > 1 ? regions.find(g => g.other) : null, big = regions.filter(g => g !== small && g.notes.length);
  const [bx0, by0, bx1, by1] = box(cortex);
  const points = fill(5200, bx0, by0, bx1, by1, (x, y) => { const p = bend(x, y); return inside(p[0], p[1], cortex); });
  /* Start where the name says, then pull subjects that share notes together. */
  const at = new Map(), sites = big.map((g, k) => { const h = hash(g.name), a = (k + 0.5) / big.length * 6.283 * 2.4, r = Math.sqrt((k + 0.5) / big.length); at.set(g.i, k); return [500 + Math.cos(a) * r * 330 + (h % 40), 330 + Math.sin(a) * r * 190 + ((h >>> 8) % 40)]; });
  const ties = near.map(([a, b, w]) => [at.get(a), at.get(b), w / Math.sqrt(big[at.get(a)] && big[at.get(b)] ? big[at.get(a)].notes.length * big[at.get(b)].notes.length : 1)]).filter(t => t[0] !== undefined && t[1] !== undefined);
  for (let r = 0; r < 60 && sites.length > 2; r++) {
    const push = sites.map(() => [0, 0]);
    for (let a = 0; a < sites.length; a++) for (let b = a + 1; b < sites.length; b++) {
      const dx = sites[b][0] - sites[a][0], dy = sites[b][1] - sites[a][1], d = Math.hypot(dx, dy) || 1, f = 52000 / sites.length / d;
      push[a][0] -= dx / d * f * 0.1; push[a][1] -= dy / d * f * 0.1; push[b][0] += dx / d * f * 0.1; push[b][1] += dy / d * f * 0.1;
    }
    for (const [a, b, w] of ties) { const f = Math.min(0.06, w * 0.05), dx = sites[b][0] - sites[a][0], dy = sites[b][1] - sites[a][1]; push[a][0] += dx * f; push[a][1] += dy * f; push[b][0] -= dx * f; push[b][1] -= dy * f; }
    sites.forEach((s, i) => { s[0] = Math.max(110, Math.min(890, s[0] + push[i][0])); s[1] = Math.max(110, Math.min(560, s[1] + push[i][1])); });
  }
  const weight = share(points, sites, big.map(g => g.due), 70);
  const frame = [[bx0 - 60, by0 - 60], [bx1 + 60, by0 - 60], [bx1 + 60, by1 + 60], [bx0 - 60, by1 + 60]];
  cells(frame, sites, weight).forEach((cell, k) => { big[k].cell = cell; big[k].shell = cortex; });
  if (small) { const [x0, y0, x1, y1] = box(back); small.cell = [[x0 - 30, y0 - 30], [x1 + 30, y0 - 30], [x1 + 30, y1 + 30], [x0 - 30, y1 + 30]]; small.shell = back; }

  for (const g of regions) {
    if (!g.cell || !g.notes.length || g.cell.length < 3) continue;
    const c = middle(g.cell), wide = g.shell === back ? 0 : Math.min(5, Math.sqrt(areaOf(g.cell)) * 0.03);
    const pull = 1 - wide / Math.max(1, Math.sqrt(areaOf(g.cell) / Math.PI));
    const own = g.cell.map(p => [c[0] + (p[0] - c[0]) * pull, c[1] + (p[1] - c[1]) * pull]);
    const [x0, y0, x1, y1] = box(own), sx0 = Math.max(x0, 0), sy0 = Math.max(y0, 0), sx1 = Math.min(x1, W), sy1 = Math.min(y1, H);
    const here = fill(Math.max(500, g.notes.length * 14), sx0, sy0, sx1, sy1, (x, y) => { if (!inside(x, y, own)) return false; const p = bend(x, y); return inside(p[0], p[1], g.shell); });
    const m = here.length / 2;
    if (!m) continue;
    const turn = (hash(g.name) % 100 / 100 - 0.5) * 1.1, co = Math.cos(turn), si = Math.sin(turn), long = g.notes.length < 5 ? 1.15 : 1.34;
    const lean = ([x, y]) => [(x * co + y * si) / long, (y * co - x * si) * long];
    const stand = ([u, v]) => [u * long * co - v / long * si, u * long * si + v / long * co];
    const flat = new Array(here.length);
    for (let i = 0; i < m; i++) { const [u, v] = lean([here[2 * i], here[2 * i + 1]]); flat[2 * i] = u; flat[2 * i + 1] = v; }
    /* The newest notes in the middle of the subject, older ones outwards. */
    let cx = 0, cy = 0; for (let i = 0; i < m; i++) { cx += here[2 * i] / m; cy += here[2 * i + 1] / m; }
    const order = Array.from({ length: m }, (_, i) => i).sort((a, b) => Math.hypot(here[2 * a] - cx, here[2 * a + 1] - cy) - Math.hypot(here[2 * b] - cx, here[2 * b + 1] - cy) || a - b);
    const many = g.notes.length, seeds = g.notes.map((_, k) => { const p = order[Math.min(m - 1, Math.floor((k + 0.5) / many * m))]; return [flat[2 * p] + (chance(k, 3) - 0.5), flat[2 * p + 1] + (chance(k, 7) - 0.5)]; });
    const w = share(flat, seeds, g.notes.map(i => weigh(notes[i].words)), many > 400 ? 14 : many > 60 ? 22 : 40);
    /* Folds are longer than they are high, each subject's leaning its own way. */
    const own_cells = cells(own.map(lean), seeds, w).map(cell => cell.map(stand)), one = Math.sqrt(areaOf(own) / many);
    g.notes.forEach((i, k) => {
      const cell = own_cells[k], line = cell && outline(cell, Math.min(2.2, one * 0.05));
      if (!line) return;
      const mid = stand(seeds[k]), size = Math.sqrt(areaOf(cell) / Math.PI);
      const [x, y] = bend(mid[0], mid[1]);
      folds[i] = { x, y, r: Math.min(size, 200), ...room(line, x, y, g.shell), line, subject: g.i };
    });
    const [x, y] = bend(cx, cy);
    g.x = x; g.y = y;
    let bx = Infinity, by = Infinity, ex = -Infinity, ey = -Infinity;
    for (let i = 0; i < m; i++) { const [px, py] = bend(here[2 * i], here[2 * i + 1]); bx = Math.min(bx, px); ex = Math.max(ex, px); by = Math.min(by, py); ey = Math.max(ey, py); }
    g.box = [bx, by, ex, ey]; g.r = Math.sqrt((ex - bx) * (ey - by)) / 2;
    g.seeds = seeds; g.weight = w; g.lean = lean;
  }
  return { regions, folds, sites, weight, big: big.map(g => g.i), small: small ? small.i : -1 };
}

/* Which note is at this place, or -1. */
export function noteAt(map, x, y) {
  let g = null;
  if (inside(x, y, cortex)) {
    const [u, v] = unbend(x, y);
    let low = Infinity;
    map.sites.forEach((s, k) => { const d = (u - s[0]) ** 2 + (v - s[1]) ** 2 - map.weight[k]; if (d < low) { low = d; g = map.regions[map.big[k]]; } });
  } else if (map.small >= 0 && inside(x, y, back)) g = map.regions[map.small];
  if (!g || !g.seeds) return -1;
  const [u, v] = g.lean(unbend(x, y));
  let low = Infinity, best = -1;
  g.seeds.forEach((s, k) => { const d = (u - s[0]) ** 2 + (v - s[1]) ** 2 - g.weight[k]; if (d < low) { low = d; best = g.notes[k]; } });
  return best;
}
