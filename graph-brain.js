/**
 * graph-brain.js — the shape of the Library's brain: its outline, its folds, where each note sits
 * and how a link runs. Plain geometry with no drawing and no renderer, so it is tested under node
 * (scripts/test_the_library_brain_has_a_shape.py).
 *
 * Coordinates are the graph's own: x to the right, y up. The brain is seen from its left side,
 * the front on the left. The same notes and links always give the same brain.
 */

// The outline, clockwise from the front. Closed, and smoothed through every point.
const OUTLINE = [
  [-70, -4], [-68, 14], [-57, 30], [-38, 41], [-14, 47], [12, 47], [36, 40], [55, 27], [65, 9],
  [65, -7], [57, -17], [59, -27], [52, -38], [37, -42], [24, -36], [17, -29], [3, -30], [-14, -34],
  [-31, -31], [-42, -21], [-56, -18],
];
// What the window is fitted to: the outline with room for the names around it.
export const BRAIN_BOX = { x: [-73, 69], y: [-50, 56] };

// Smooth closed curve through the points (Catmull-Rom), as a polygon.
function smooth(points, steps = 8) {
  const n = points.length, out = [];
  for (let i = 0; i < n; i++) {
    const [p0, p1, p2, p3] = [-1, 0, 1, 2].map((k) => points[(i + k + n) % n]);
    for (let s = 0; s < steps; s++) {
      const t = s / steps, t2 = t * t, t3 = t2 * t;
      out.push([0, 1].map((k) => 0.5 * (2 * p1[k] + (p2[k] - p0[k]) * t
        + (2 * p0[k] - 5 * p1[k] + 4 * p2[k] - p3[k]) * t2 + (3 * p1[k] - p0[k] - 3 * p2[k] + p3[k]) * t3)));
    }
  }
  return out;
}
export const BRAIN = smooth(OUTLINE);
// The stem, drawn behind the brain
export const STEM = smooth([[14, -27], [15, -37], [20, -46], [24, -49], [28, -47], [27, -38], [30, -28]]);

export function inside(x, y, poly = BRAIN) {
  let hit = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}
function edgeDistance(x, y) {
  let best = Infinity;
  for (let i = 0, j = BRAIN.length - 1; i < BRAIN.length; j = i++) {
    const [ax, ay] = BRAIN[j], [bx, by] = BRAIN[i];
    const dx = bx - ax, dy = by - ay;
    const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)));
    best = Math.min(best, Math.hypot(x - ax - dx * t, y - ay - dy * t));
  }
  return best;
}

// A steady "random" number in [0,1) for a grid cell: no Math.random, so nothing ever reshuffles.
function noise(i, j) {
  let h = Math.imul(i | 0, 374761393) + Math.imul(j | 0, 668265263);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}
function field(x, y) {
  const i = Math.floor(x), j = Math.floor(y), ease = (t) => t * t * (3 - 2 * t);
  const u = ease(x - i), v = ease(y - j);
  const top = noise(i, j) * (1 - u) + noise(i + 1, j) * u, low = noise(i, j + 1) * (1 - u) + noise(i + 1, j + 1) * u;
  return top * (1 - v) + low * v;
}

/** Which lobe a point belongs to: the nearest one, a lobe with more notes reaching further. */
export function regionOf(x, y, lobes) {
  let best = null, near = Infinity;
  for (const l of lobes) {
    const d = (((x - l.cx) / l.rx) ** 2 + ((y - l.cy) / l.ry) ** 2) / (l.reach || 1);
    if (d < near) { near = d; best = l.id; }
  }
  return best;
}

/** The folds of the cortex, as short line pieces [x1, y1, x2, y2]: level lines of a smooth field. */
export function folds() {
  const S = 1.25, out = [];
  const at = (x, y) => {
    // Bent by a second field, so the lines wander the way folds do
    const wx = x + 11 * (field(x / 15 + 40, y / 15) - 0.5), wy = y + 11 * (field(x / 15, y / 15 + 70) - 0.5);
    // The craft lobe (the cerebellum) is finely ridged, as in a real one
    return x > 22 && y < -15 - (x - 40) * 0.03 ? 0.5 + 0.5 * Math.sin((wy + wx * 0.25) * 1.15) : field(wx / 5.2, wy / 5.2);
  };
  for (let x = -74; x < 70; x += S) for (let y = -46; y < 50; y += S) {
    const cx = x + S / 2, cy = y + S / 2;
    if (!inside(cx, cy) || edgeDistance(cx, cy) < 2.2) continue;
    const c = [[x, y], [x + S, y], [x + S, y + S], [x, y + S]], v = c.map((p) => at(p[0], p[1]) - 0.5), cut = [];
    for (let k = 0; k < 4; k++) {
      const m = (k + 1) % 4;
      if ((v[k] > 0) !== (v[m] > 0)) { const t = v[k] / (v[k] - v[m]); cut.push([c[k][0] + (c[m][0] - c[k][0]) * t, c[k][1] + (c[m][1] - c[k][1]) * t]); }
    }
    for (let k = 0; k + 1 < cut.length; k += 2) out.push([cut[k][0], cut[k][1], cut[k + 1][0], cut[k + 1][1]]);
  }
  return out;
}

/* Places for `want` notes in one lobe: an even scatter that fills the region. */
function places(lobe, lobes, want) {
  const spots = (step) => {
    const out = [];
    for (let j = 0, y = -46; y < 50; j++, y += step * 0.866) for (let i = 0, x = -74 + (j % 2) * step / 2; x < 70; i++, x += step) {
      const px = x + (noise(i, j) - 0.5) * step * 0.7, py = y + (noise(i + 911, j) - 0.5) * step * 0.7;
      if (inside(px, py) && regionOf(px, py, lobes) === lobe.id && edgeDistance(px, py) > 3.2) out.push([px, py]);
    }
    return out;
  };
  // Wide apart when there are few, closer until there is a place for everyone
  let step = 9, got = spots(step);
  while (got.length < want * 1.15 && step > 0.25) { step *= 0.88; got = spots(step); }
  return got;
}

/**
 * Where every note sits. In its lobe, each note takes the free place nearest the note it is linked
 * to, the most linked first, so a subject grows outward from its main note like a branching cell.
 * `notes` is [{ id, lobe, links: [ids] }].
 */
export function placeNotes(notes, lobes) {
  const out = {};
  const byId = new Map(notes.map((n) => [n.id, n]));
  for (const lobe of lobes) {
    const mine = notes.filter((n) => n.lobe === lobe.id)
      .sort((a, b) => (b.links.length - a.links.length) || (a.id < b.id ? -1 : 1));
    if (!mine.length) continue;
    const free = places(lobe, lobes, mine.length);
    const take = (x, y) => {
      let k = 0, near = Infinity;
      for (let i = 0; i < free.length; i++) { const d = (free[i][0] - x) ** 2 + (free[i][1] - y) ** 2; if (d < near) { near = d; k = i; } }
      const p = free[k] || [lobe.cx, lobe.cy];
      free[k] = free[free.length - 1]; free.pop();
      return p;
    };
    const put = (n, x, y) => { out[n.id] = take(x, y); };
    // The main notes start the branches, spread around the lobe
    const starts = Math.max(1, Math.min(6, Math.round(Math.sqrt(mine.length) / 2.2)));
    mine.slice(0, starts).forEach((n, k) => {
      const a = (k / starts) * Math.PI * 2 + 0.6, r = starts === 1 ? 0 : 0.5;
      put(n, lobe.cx + Math.cos(a) * lobe.rx * r, lobe.cy + Math.sin(a) * lobe.ry * r);
    });
    const queue = mine.slice(0, starts);
    for (let q = 0, rest = starts; q < queue.length || rest < mine.length;) {
      if (q >= queue.length) {              // a subject linked to nothing placed so far starts its own branch
        const n = mine[rest++];
        if (out[n.id]) continue;
        put(n, lobe.cx, lobe.cy); queue.push(n); continue;
      }
      const from = queue[q++], at = out[from.id];
      for (const id of from.links) {
        const n = byId.get(id);
        if (!n || n.lobe !== lobe.id || out[id]) continue;
        put(n, at[0], at[1]); queue.push(n);
      }
    }
  }
  return out;
}

/** The control point of a link's curve: inside a lobe a slight bow, between lobes drawn through the
 *  middle of the brain, so links that go the same way run together like fibres. */
export function bend(ax, ay, bx, by, across) {
  const mx = (ax + bx) / 2, my = (ay + by) / 2;
  if (across) return [mx + (2 - mx) * 0.55, my + (3 - my) * 0.55];
  const side = ax < bx || (ax === bx && ay < by) ? 1 : -1;
  return [mx - (by - ay) * 0.14 * side, my + (bx - ax) * 0.14 * side];
}
export function along(a, c, b, t) {
  const u = 1 - t;
  return [u * u * a[0] + 2 * u * t * c[0] + t * t * b[0], u * u * a[1] + 2 * u * t * c[1] + t * t * b[1]];
}

/** The shortest way from one note to another by links, as ids, or null when there is none nearby. */
export function route(from, to, linksOf, most = 6) {
  if (from === to) return [from];
  const came = new Map([[from, null]]);
  let edge = [from];
  for (let hop = 0; hop < most && edge.length; hop++) {
    const next = [];
    for (const id of edge) for (const nb of linksOf(id)) {
      if (came.has(nb)) continue;
      came.set(nb, id);
      if (nb === to) { const path = [to]; let at = id; while (at !== null) { path.unshift(at); at = came.get(at); } return path; }
      next.push(nb);
    }
    edge = next;
  }
  return null;
}
