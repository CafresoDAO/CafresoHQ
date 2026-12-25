/**
 * graph-engine.js — WebGL knowledge-graph engine (sigma.js v3 + graphology).
 *
 * Bundled by esbuild into bundle/graph-engine-<hash>.js (with sigma/graphology
 * inlined) and exposed as window.CafresoGraphEngine. Replaces the old custom
 * Canvas-2D force renderer in views.jsx GraphView. Responsibilities:
 *   - build a graphology graph from the backend /vault/graph {nodes, edges}
 *   - ForceAtlas2 layout in a Web Worker (UI never blocks)
 *   - sigma WebGL rendering with hover/selection highlight via reducers
 *     (on a 2D canvas where there is no WebGL: graph-canvas.js)
 *   - InfraNodus-style analytics (Louvain communities, betweenness, bc2, structure,
 *     gaps) computed in analytics.worker.js; betweenness → node/label size,
 *     community → color
 *   - the brain: one outline with five lobes (graph-brain.js), links as curved fibres, and the
 *     coworkers shown beside the notes they read and write (visit)
 *   - imperative API for the React shell (color modes, filter, local mode, focus,
 *     snapshot export for public sharing)
 *
 * Cross-file contract: window.CafresoGraphEngine.mount(container, data, opts) -> instance.
 */
import { DirectedGraph } from 'graphology';
import { createRenderer } from './graph-canvas.js';
import { BRAIN, BRAIN_BOX, STEM, along, bend, folds, placeNotes, route } from './graph-brain.js';
import FA2Layout from 'graphology-layout-forceatlas2/worker';
import forceAtlas2 from 'graphology-layout-forceatlas2';

// Distinct, theme-friendly community palette (warm + cool spread).
const COMMUNITY_COLORS = [
  '#E8A9A9', '#7DB5B5', '#C9B8E0', '#F0C674', '#A5C4A1', '#E0A47C',
  '#8FB7E0', '#D9A0C8', '#B7C97D', '#9C8FE0', '#E0C58F', '#7DC9B0',
];
const EDGE_SIZE = 0.6;        // Obsidian-thin links
const EDGE_SIZE_FOCUS = 1.4;  // a focused node's own links

/* CafresoHQ's own paper and ink, one palette per theme, with the office's gold for whatever has your
   attention and for writing, and its aqua for reading. Colours are solid, mixed against the ground:
   sigma's WebGL blending treats a translucent colour as premultiplied, so rgba(255,255,255,0.13)
   drew as solid white on the dark ground. */
const THEMES = {
  dark: {
    bg: '#17142a', node: '#9d96b5', attachment: '#c9b071', office: '#7f9cc0',
    dim: '#352f4f', edge: '#3a3458', edgeDim: '#221e38',
    accent: '#f8c840', read: '#58c8d8', label: '#ece7f7', labelDim: '#948cab',
    brain: '#211c3a', rim: '#6a5f96', fold: 'rgba(196,184,255,0.17)',
  },
  light: {
    bg: '#fffaf0', node: '#8d8172', attachment: '#a37b22', office: '#4f7396',
    dim: '#e6dccb', edge: '#d9ccb8', edgeDim: '#f1e9da',
    accent: '#b06d08', read: '#12788a', label: '#2b2115', labelDim: '#8a7a66',
    brain: '#fbf0dd', rim: '#3a2a18', fold: 'rgba(110,76,34,0.17)',
  },
};
const OFFICE_TYPES = new Set(['task', 'agent', 'decision', 'message-thread', 'mission', 'receipt', 'proposal', 'risk', 'memory']);

/* Plain text under the dot, no boxes (sigma's default hover paints a white card behind the label).
   A name that would run into one already written this frame is left out: `taken` is emptied before
   every frame, and the most linked notes are offered first. */
function labelDrawer(taken) {
  return function drawLabel(context, data, settings) {
    if (!data.label) return;
    const size = settings.labelSize;
    context.font = `${settings.labelWeight} ${size}px ${settings.labelFont}`;
    const w = context.measureText(data.label).width / 2 + 3, y = data.y + data.size + 3;
    const box = [data.x - w, y - 1, data.x + w, y + size + 2];
    if (!data.mustLabel && taken.some((b) => box[0] < b[2] && b[0] < box[2] && box[1] < b[3] && b[1] < box[3])) return;
    taken.push(box);
    context.textAlign = 'center';
    context.textBaseline = 'top';
    if (settings.labelHalo) { context.lineWidth = 3; context.lineJoin = 'round'; context.strokeStyle = settings.labelHalo(); context.strokeText(data.label, data.x, y); }
    context.fillStyle = data.labelColor || settings.labelColor.color;
    context.fillText(data.label, data.x, y);
    context.textAlign = 'left';
    context.textBaseline = 'alphabetic';
  };
}
function drawHover(context, data, settings) {
  const size = settings.labelSize;
  context.beginPath();
  context.arc(data.x, data.y, data.size + 2.5, 0, Math.PI * 2);
  context.strokeStyle = data.ringColor || '#f8c840';
  context.lineWidth = 1.5;
  context.stroke();
  if (!data.label) return;
  // Same place and weight as drawLabel, so the label layer's copy sits exactly under it.
  context.font = `${settings.labelWeight} ${size}px ${settings.labelFont}`;
  context.fillStyle = data.labelColor || settings.labelColor.color;
  context.textAlign = 'center';
  context.textBaseline = 'top';
  context.fillText(data.label, data.x, data.y + data.size + 3);
  context.textAlign = 'left';
  context.textBaseline = 'alphabetic';
}

function communityColor(c) {
  if (c == null) return '#9b93a8';
  return COMMUNITY_COLORS[((c % COMMUNITY_COLORS.length) + COMMUNITY_COLORS.length) % COMMUNITY_COLORS.length];
}

// Clean, evenly-spaced seed ring (with a touch of deterministic jitter so FA2 can
// break symmetry). It is only where the layout starts from: the map is laid out
// before it is first drawn, so nobody sees the ring.
function seedPositions(graph) {
  const n = graph.order;
  const R = 10 + Math.sqrt(n) * 1.5;
  let i = 0;
  graph.forEachNode((node) => {
    const a = (i / Math.max(1, n)) * Math.PI * 2;
    graph.setNodeAttribute(node, 'x', Math.cos(a) * R + (((i * 37) % 11) - 5) * 0.15);
    graph.setNodeAttribute(node, 'y', Math.sin(a) * R + (((i * 53) % 13) - 6) * 0.15);
    i++;
  });
}

// ── The brain layout ──────────────────────────────────────────────────────
// Where a note sits says what kind of thinking it is. Five lobes, drawn as a brain
// seen from its left side: plans at the front, work on top, research at the back,
// memory along the bottom, craft tucked in behind. Coordinates are in graph space
// (x to the right, y up); only their proportions matter.
// `at` is where its name goes, just outside the outline, and how much of it lies left of that point.
const LOBES = [
  { id: 'frontal', label: 'Plans', hint: 'deciding', cx: -47, cy: 6, rx: 25, ry: 25, hue: 268, at: [-50, 40, 1] },
  { id: 'parietal', label: 'Work', hint: 'doing', cx: 0, cy: 28, rx: 27, ry: 18, hue: 208, at: [2, 50.5, 0.5] },
  { id: 'occipital', label: 'Research', hint: 'taking in', cx: 45, cy: 10, rx: 20, ry: 24, hue: 162, at: [45, 40, 0] },
  { id: 'temporal', label: 'Memory', hint: 'remembering', cx: -8, cy: -12, rx: 32, ry: 16, hue: 38, at: [-30, -40, 0.5] },
  { id: 'cerebellum', label: 'Craft', hint: 'making', cx: 41, cy: -28, rx: 17, ry: 12, hue: 340, at: [46, -48, 0.5] },
];
const LOBE_BY_ID = Object.fromEntries(LOBES.map((l) => [l.id, l]));
// A folder name decides the lobe; the deepest folder that says something wins, then
// the note's type. Anything that says nothing is memory: it is something the office keeps.
const LOBE_WORDS = [
  ['cerebellum', /^(design|designs|design reviews|copy|drafts?|apps?|code|assets?|templates?|attachments?|media|mockups?)$/],
  ['occipital', /^(research|sources?|reading|study|inbox|web|clippings?|references?|papers?|feeds?)$/],
  ['parietal', /^(ops|operations|autopilot|logs?|tasks?|ships?|runs?|agents?|daily|journal|standups?|work|customer orders)$/],
  ['frontal', /^(plans?|planning|roadmaps?|strategy|goals?|backlog|decisions?|proposals?|ideas?|vision)$/],
  ['temporal', /^(reports?|reviews?|roundtable|memory|memories|archive|notes?|people|meetings?|library)$/],
];
const LOBE_TYPES = {
  decision: 'frontal', proposal: 'frontal', mission: 'frontal', risk: 'frontal',
  task: 'parietal', agent: 'parietal', 'message-thread': 'parietal', receipt: 'parietal',
  research: 'occipital', source: 'occipital',
  artifact: 'cerebellum',
  memory: 'temporal',
};
function lobeOf(id, type, raw) {
  const dirs = String(id || '').split('/').slice(0, -1).map((d) => d.trim().toLowerCase());
  for (let i = dirs.length - 1; i >= 0; i--) {
    for (const [lobe, re] of LOBE_WORDS) if (re.test(dirs[i])) return lobe;
  }
  if (raw && raw.isBinary) return 'cerebellum';
  return LOBE_TYPES[type] || 'temporal';
}
const PULSE_MS = 1400;        // one ring spreading out from a note that was just touched
const RECENT_MS = 24 * 3600 * 1000;   // a note touched in the last day keeps a faint glow
const FRESH_MS = 7 * 24 * 3600 * 1000;  // links between notes touched this week are drawn brighter
const LABEL_FROM = 6;         // a dot this big has its name written
const HOP_MS = 420;           // a signal crossing one link
const STAY_MS = 30 * 1000;    // a coworker stays by the last note they touched this long
const MAX_TRAILS = 60;
const MAX_RECENT = 24;
const LAYOUT_MS = 450;        // gliding between the links layout and the brain

// ── Motion ────────────────────────────────────────────────────────────────
// Hover highlight fades like a CSS `ease` transition: in 150 ms, out 120 ms.
// Camera moves are on-screen movement, so ease-in-out, 300 ms (zoom/fit 250).
const FADE_IN_MS = 150;
const FADE_OUT_MS = 120;
const CAMERA_MS = 300;
const ZOOM_MS = 250;
const SETTLE_MS = 300;        // new dots settle in; the rest of the map stays put
// The map never animates into place on opening. It used to hold a ring and then run
// the force layout live for up to six seconds, while the renderer kept re-fitting
// the moving map to the window: everything swam at once ("the graph goes crazy when
// opening"). Now a first mount is laid out before the first paint, and every later
// mount keeps the map where it was. Only "Re-run layout" moves the whole map.
// Wheel zoom: one notch is a small step, not a jump.
const WHEEL_ZOOM = 1.35;
const KEY_PAN = 0.18;         // an arrow key moves the view by this share of its width
const DRAG_SLOP = 4;          // px the pointer must travel before a dot is dragged

function prefersReducedMotion() {
  try { return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches); }
  catch (_) { return false; }
}

// CSS `ease` = cubic-bezier(0.25, 0.1, 0.25, 1), solved for y at time x.
function cssEase(x) {
  if (x <= 0) return 0;
  if (x >= 1) return 1;
  const p1x = 0.25, p1y = 0.1, p2x = 0.25, p2y = 1;
  const bx = (t) => 3 * (1 - t) * (1 - t) * t * p1x + 3 * (1 - t) * t * t * p2x + t * t * t;
  const by = (t) => 3 * (1 - t) * (1 - t) * t * p1y + 3 * (1 - t) * t * t * p2y + t * t * t;
  let lo = 0, hi = 1, t = x;
  for (let i = 0; i < 18; i++) { t = (lo + hi) / 2; if (bx(t) < x) lo = t; else hi = t; }
  return by(t);
}

function hslToRgb(h, s, l) {
  h = ((h % 360) + 360) % 360 / 360;
  if (!s) return [l * 255, l * 255, l * 255];
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s, p = 2 * l - q;
  const f = (t) => { t = (t + 1) % 1; return t < 1 / 6 ? p + (q - p) * 6 * t : t < 1 / 2 ? q : t < 2 / 3 ? p + (q - p) * (2 / 3 - t) * 6 : p; };
  return [f(h + 1 / 3) * 255, f(h) * 255, f(h - 1 / 3) * 255];
}
const _rgbCache = new Map();
function toRgb(c) {
  if (c == null) return null;
  if (_rgbCache.has(c)) return _rgbCache.get(c);
  const str = String(c).trim();
  let out = null, m;
  if ((m = /^#([0-9a-f]{6})$/i.exec(str))) { const n = parseInt(m[1], 16); out = [(n >> 16) & 255, (n >> 8) & 255, n & 255]; }
  else if ((m = /^#([0-9a-f]{3})$/i.exec(str))) out = [...m[1]].map((h) => parseInt(h + h, 16));
  else if ((m = /^rgba?\(([^)]+)\)$/i.exec(str))) out = m[1].split(',').slice(0, 3).map(parseFloat);
  else if ((m = /^hsla?\(([^)]+)\)$/i.exec(str))) { const v = m[1].split(',').map((x) => parseFloat(x)); out = hslToRgb(v[0], v[1] / 100, v[2] / 100); }
  if (_rgbCache.size > 2000) _rgbCache.clear();
  _rgbCache.set(c, out);
  return out;
}
// a → b at t in [0,1]. Unparseable colours switch at the midpoint instead.
function mixColor(a, b, t) {
  if (t <= 0) return a;
  if (t >= 1) return b;
  const A = toRgb(a), B = toRgb(b);
  if (!A || !B) return t < 0.5 ? a : b;
  const ch = (i) => Math.round(A[i] + (B[i] - A[i]) * t);
  return `rgb(${ch(0)},${ch(1)},${ch(2)})`;
}

class GraphEngine {
  constructor(container, data, opts = {}) {
    this.container = container;
    this.opts = opts;
    this.dark = opts.dark !== false;
    this.colorMode = opts.colorMode || 'plain';
    this.t = THEMES[this.dark ? 'dark' : 'light'];
    this.colorFor = opts.colorFor || null;       // (id, node) => hex  (tags/folder/type modes)
    this.edgeMode = opts.edgeMode || 'always';   // 'always' (calm/faint) | 'hover' (hidden until hover)
    this.hovered = null;
    this.selected = null;
    this._reduced = opts.reducedMotion != null ? !!opts.reducedMotion : prefersReducedMotion();
    // The focus being SHOWN (it outlives `hovered` while it fades out) and how far.
    this._fx = { id: null, t: 0, from: 0, target: 0, start: 0, dur: 0, raf: 0 };
    this.hidden = new Set();
    this.filterText = '';
    this.filterFn = null;                          // predicate over the raw node record (see setFilter)
    this.localSet = null;                          // Set of ids when in local mode, else null
    this.analytics = null;
    this._analyticsSeq = 0;
    this._listeners = {};
    this._raw = data;
    this.layout = opts.layout === 'brain' ? 'brain' : 'links';
    this._pulses = [];                             // rings being drawn: { id, start, color }
    this._trails = [];                             // signals on their way: { path, start, color, light }
    this._people = new Map();                      // coworkers in the Library: key -> { note, path, start, ... }
    this._replay = null;                           // { cut } while the Library is replayed

    try { container.style.background = this.t.bg; } catch (_) {}
    this.graph = new DirectedGraph({ allowSelfLoops: false });
    this._build(data);
    this._sizeByLinks();
    this._assignLobes();
    // Where to start: the previous map's positions (a refresh), else a seed ring.
    // The brain puts every note in its lobe by rule, so it has nothing to remember.
    const kept = this.layout === 'brain' ? 0 : this._placeFrom(opts.positions);
    if (this.layout === 'brain') { this._mode = 'static'; this._place(this._brainPositions()); }
    else {
      if (!kept) seedPositions(this.graph);
      this._mode = kept ? 'settle' : 'static';
      if (this._mode === 'static') { this._layoutNow(); this._gatherStrays(); }
    }

    this.renderer = createRenderer(this.graph, container, {
      allowInvalidContainer: true,                 // tolerate transient 0-height; resize() repaints
      renderLabels: true,
      labelDensity: 0.55,
      labelGridCellSize: 90,
      labelRenderedSizeThreshold: LABEL_FROM,   // more names appear as you zoom in
      labelSize: 11,
      labelWeight: '400',
      labelColor: { color: this.t.label },
      labelFont: 'Inter, system-ui, -apple-system, sans-serif',
      defaultDrawNodeLabel: labelDrawer(this._labels = []),
      labelHalo: () => (this.layout === 'brain' ? this.t.brain : this.t.bg),
      defaultDrawNodeHover: drawHover,
      defaultNodeColor: this.t.node,
      defaultEdgeColor: this.t.edge,
      minCameraRatio: 0.05,
      maxCameraRatio: 4,                   // can't zoom out until the map is a speck
      zoomingRatio: WHEEL_ZOOM,
      zoomDuration: this._reduced ? 0 : 140,
      doubleClickZoomingRatio: 1,          // a double click opens a note; it must not also zoom
      stagePadding: 40,
      zIndex: true,
      nodeReducer: (id, d) => this._nodeReducer(id, d),
      edgeReducer: (id, d) => this._edgeReducer(id, d),
    });

    if ((kept || this.layout === 'brain') && opts.camera) { try { this.renderer.getCamera().setState(opts.camera); } catch (_) {} }
    this._grain();
    this._addLayers();
    if (this.layout === 'brain') { try { this.renderer.setCustomBBox(BRAIN_BOX); } catch (_) {} }
    if (this.layout === 'brain') this._recolor();   // lobe colours from the first frame, not after the analytics pass
    this._wireEvents();
    this._startLayout();
    this._runAnalytics();
  }

  // ── Graph construction ────────────────────────────────────────────────
  _build(data) {
    const g = this.graph;
    const nodes = (data && data.nodes) || [];
    const edges = (data && data.edges) || [];
    for (const n of nodes) {
      if (!n || n.id == null || g.hasNode(n.id)) continue;
      g.addNode(n.id, {
        label: n.title || n.label || String(n.id).split('/').pop(),
        size: 4,
        color: '#9b93a8',
        _node: n,                                  // carry the raw record for color modes
        _type: n.type || 'note',
        _tags: n.tags || [],
        _path: n.id,
        _inlinks: n.inlinks || 0,
        _mtime: n.mtime || 0,
        x: 0, y: 0,
      });
    }
    for (const e of edges) {
      if (!e) continue;
      const s = e.source, t = e.target;
      if (s == null || t == null || s === t || !g.hasNode(s) || !g.hasNode(t)) continue;
      if (g.hasDirectedEdge(s, t)) {
        g.updateDirectedEdgeAttribute(s, t, 'weight', (w) => (w || 1) + 1);
      } else {
        g.addDirectedEdge(s, t, {
          weight: 1,
          _type: e.type || 'links_to',
          _typeColor: e.color || this._edgeBase(),   // shown brighter on focus/hover
          color: this._edgeBase(),                   // visible neuron-link by default
          size: EDGE_SIZE,
        });
      }
    }
  }

  /* Dots are smaller in a narrow pane and in a big Library, so they never merge into one mass. */
  _grain() {
    const { width } = this.renderer.getDimensions();
    this._dot = Math.min(1, Math.max(0.4, width / 560)) * Math.max(0.3, Math.min(1, Math.sqrt(400 / Math.max(1, this.graph.order))));
    this.renderer.setSetting('labelRenderedSizeThreshold', LABEL_FROM * this._dot);
  }

  /* A dot is sized by how many links it has, so hubs read at a glance. */
  _sizeByLinks() {
    let max = 1;
    this.graph.forEachNode((id) => { max = Math.max(max, this.graph.degree(id)); });
    this.graph.forEachNode((id) => {
      this.graph.setNodeAttribute(id, 'size', 2.2 + Math.sqrt(this.graph.degree(id) / max) * 5.6);
    });
  }

  /* Put every node that was on the last map back where it was. A new node goes
     beside the ones it links to (or near the middle), so a refresh only has to
     settle the newcomers. Returns how many were kept; 0 means start fresh. */
  _placeFrom(positions) {
    this._newCount = 0;
    if (!positions) return 0;
    let kept = 0, cx = 0, cy = 0;
    const fresh = [];
    this.graph.forEachNode((id) => {
      const p = positions[id];
      if (p && isFinite(p[0]) && isFinite(p[1])) {
        this.graph.mergeNodeAttributes(id, { x: p[0], y: p[1] });
        kept++; cx += p[0]; cy += p[1];
      } else fresh.push(id);
    });
    if (!kept) return 0;
    cx /= kept; cy /= kept;
    for (const id of fresh) {
      let n = 0, x = 0, y = 0;
      this.graph.forEachNeighbor(id, (nb) => {
        if (positions[nb]) { x += positions[nb][0]; y += positions[nb][1]; n++; }
      });
      const jitter = () => (Math.random() - 0.5) * 2;
      this.graph.mergeNodeAttributes(id, n ? { x: x / n + jitter(), y: y / n + jitter() } : { x: cx + jitter() * 4, y: cy + jitter() * 4 });
    }
    this._newCount = fresh.length;
    return kept;
  }

  _fa2Settings() {
    const settings = forceAtlas2.inferSettings(this.graph);
    settings.barnesHutOptimize = this.graph.order > 800;
    settings.slowDown = 1 + Math.log(Math.max(2, this.graph.order));
    // Pulled together a little harder than before, so groups sit near each other
    // instead of drifting to the edges of the map.
    settings.gravity = 1.6;
    settings.scalingRatio = 6;
    settings.adjustSizes = true;
    return settings;
  }

  // Lay the map out before the first paint, so it appears already settled.
  _layoutNow(iterations) {
    const n = this.graph.order;
    const it = iterations || (n <= 600 ? 600 : n <= 2000 ? 200 : 60);
    const settings = this._fa2Settings();
    // Nobody watches this pass, so it can take bigger steps than the animated one
    // and reach a settled map in a fraction of a second.
    if (!iterations) settings.slowDown = Math.max(1, settings.slowDown / 3);
    try { forceAtlas2.assign(this.graph, { iterations: it, settings }); } catch (_) {}
  }

  /* Notes with no links have nothing to hold them, so the layout leaves them
     strewn around the edge and the linked part of the map shrinks to make room.
     Put them in a tidy band of rings just outside the linked notes instead: the
     map stays compact and the unlinked notes are easy to find. */
  _gatherStrays() {
    const g = this.graph;
    const strays = [];
    let cx = 0, cy = 0, linked = 0;
    g.forEachNode((id, a) => {
      if (g.degree(id) === 0) strays.push(id);
      else { cx += a.x; cy += a.y; linked++; }
    });
    if (!strays.length || !linked) return;
    cx /= linked; cy /= linked;
    // Radius that holds nearly all linked notes (the 95th percentile, so one far
    // outlier doesn't push the band away)
    const d = [];
    g.forEachNode((id, a) => { if (g.degree(id) > 0) d.push(Math.hypot(a.x - cx, a.y - cy)); });
    d.sort((p, q) => p - q);
    const core = Math.max(4, d[Math.min(d.length - 1, Math.floor(d.length * 0.95))]);
    const gap = Math.max(1.6, core * 0.07);
    let ring = 0, placed = 0;
    while (placed < strays.length) {
      const R = core + gap * (2 + ring);
      const fit = Math.max(6, Math.floor((2 * Math.PI * R) / gap));
      const count = Math.min(fit, strays.length - placed);
      for (let k = 0; k < count; k++) {
        const a = (k / count) * Math.PI * 2 + ring * 0.5;
        g.mergeNodeAttributes(strays[placed + k], { x: cx + Math.cos(a) * R, y: cy + Math.sin(a) * R });
      }
      placed += count; ring++;
    }
  }

  /* While dots move (a drag, a re-run of the layout) the renderer would keep
     re-fitting the whole map to the window, so everything shifts under the
     pointer. Holding the frame it had keeps the rest of the map still. */
  _holdFrame() { try { if (!this.renderer.getCustomBBox()) this.renderer.setCustomBBox(this.renderer.getBBox()); } catch (_) {} }
  // At rest the links map is fitted to its notes, and the brain to its whole outline, however few notes it has.
  _releaseFrame() { try { this.renderer.setCustomBBox(this.layout === 'brain' ? BRAIN_BOX : null); this.renderer.refresh(); } catch (_) {} }

  _ensureFa2() {
    if (!this.fa2) this.fa2 = new FA2Layout(this.graph, { settings: this._fa2Settings() });
    return this.fa2;
  }

  // ── The brain layout ─────────────────────────────────────────────────
  _assignLobes() {
    this._lobeCount = {};
    this.graph.forEachNode((id, a) => {
      const lobe = lobeOf(id, a._type, a._node);
      this.graph.setNodeAttribute(id, '_lobe', lobe);
      this._lobeCount[lobe] = (this._lobeCount[lobe] || 0) + 1;
    });
  }

  /* The lobes, each reaching further the more notes it holds, within limits that keep the whole
     thing looking like a brain. */
  _lobeShapes() {
    const total = Math.max(1, this.graph.order);
    return LOBES.map((l) => {
      const n = this._lobeCount[l.id] || 0;
      return { ...l, n, reach: Math.max(0.75, Math.min(1.5, Math.sqrt((n / total) * LOBES.length))) };
    });
  }

  /* Every note's place in the brain (graph-brain.js): in its lobe, beside the notes it is linked to.
     It depends only on the notes and their links, so the same Library always draws the same brain. */
  _brainPositions() {
    const g = this.graph;
    return placeNotes(g.mapNodes((id, a) => ({ id, lobe: a._lobe, links: g.neighbors(id) })), this._lobeShapes());
  }

  _place(positions) {
    this.graph.forEachNode((id) => { const p = positions[id]; if (p) this.graph.mergeNodeAttributes(id, { x: p[0], y: p[1] }); });
  }

  /* Switch between the links layout and the brain. Notes glide to their new places
     (or jump, with reduced motion); the links layout is remembered so coming back
     to it does not reshuffle the map. */
  setLayout(layout) {
    const next = layout === 'brain' ? 'brain' : 'links';
    if (next === this.layout) return;
    const from = this.positions();
    if (this.layout === 'links') this._linksPositions = from;
    this.layout = next;
    let to;
    if (next === 'brain') to = this._brainPositions();
    else if (this._linksPositions) to = this._linksPositions;
    else {
      // Opened in the brain, so the links layout was never made: make it now, unseen,
      // then put the notes back so they glide to it from where they are.
      seedPositions(this.graph); this._layoutNow(); this._gatherStrays();
      to = this._linksPositions = this.positions();
      this._place(from);
    }
    try { this.fa2 && this.fa2.stop(); } catch (_) {}
    cancelAnimationFrame(this._glide || 0);
    this._recolor();
    if (this._reduced) { this._place(to); this._releaseFrame(); this.fit(); return; }
    // The frame goes with the notes, so the view scales smoothly from one layout to the other.
    const start = performance.now();
    const box = (pos) => {
      const xs = Object.values(pos).map((p) => p[0]), ys = Object.values(pos).map((p) => p[1]);
      const ends = (v) => [v.reduce((a, b) => Math.min(a, b), Infinity), v.reduce((a, b) => Math.max(a, b), -Infinity)];
      return { x: ends(xs), y: ends(ys) };
    };
    const boxA = next === 'brain' ? box(from) : BRAIN_BOX, boxB = next === 'brain' ? BRAIN_BOX : box(to);
    const between = (p, q, k) => p.map((v, i) => v + (q[i] - v) * k);
    const step = (now) => {
      const k = cssEase(Math.min(1, (now - start) / LAYOUT_MS));
      this.graph.forEachNode((id) => {
        const a = from[id], b = to[id];
        if (a && b) this.graph.mergeNodeAttributes(id, { x: a[0] + (b[0] - a[0]) * k, y: a[1] + (b[1] - a[1]) * k });
      });
      try { this.renderer.setCustomBBox({ x: between(boxA.x, boxB.x, k), y: between(boxA.y, boxB.y, k) }); } catch (_) {}
      this._glide = k < 1 ? requestAnimationFrame(step) : 0;
      if (!this._glide) this._releaseFrame();
    };
    this._glide = requestAnimationFrame(step);
  }

  // ── Layers drawn around the dots ─────────────────────────────────────
  _addLayers() {
    try {
      this.renderer.createCanvasContext('lobes', { beforeLayer: 'edges', style: { pointerEvents: 'none' } });
      this.renderer.createCanvasContext('pulses', { beforeLayer: 'mouse', style: { pointerEvents: 'none' } });
      this.renderer.resize(true);   // a layer added after construction is 300x150 until this
      this.renderer.on('beforeRender', () => {
        this._labels.length = 0;
        // The note you point at has its name written on top; the others keep clear of it
        const focus = this._focusId(), p = focus && this._spot(focus);
        if (p) { const w = String(this.graph.getNodeAttribute(focus, 'label') || '').length * 3.4 + 6; this._labels.push([p.x - w, p.y - p.size - 4, p.x + w, p.y + p.size + 20]); }
      });
      this.renderer.on('afterRender', () => { this._drawLobes(); this._drawPulses(); });
      // Anything that moves or recolours a note redraws the links that hang on it
      this.graph.on('nodeAttributesUpdated', () => { this._fibres = null; });
      this.graph.on('eachNodeAttributesUpdated', () => { this._fibres = null; });
      // The first render has already happened, and a still map never renders again
      this.renderer.refresh();
    } catch (_) { /* the map still works without them */ }
  }
  _ctx(name) { try { return this.renderer.canvasContexts[name] || null; } catch (_) { return null; } }
  _seen(id) { return this.graph.hasNode(id) && this._visible(id, this.graph.getNodeAttributes(id)); }
  _xy(id) { const a = this.graph.getNodeAttributes(id); return [a.x, a.y]; }
  _curve(a, b) {
    const p = this._xy(a), q = this._xy(b);
    return [p, bend(p[0], p[1], q[0], q[1], this.layout === 'brain' && this.graph.getNodeAttribute(a, '_lobe') !== this.graph.getNodeAttribute(b, '_lobe')), q];
  }

  /* The links as curved fibres in graph space, one path per lobe and freshness. Kept until a note
     moves or what is shown changes, so moving the view only redraws them. */
  _makeFibres() {
    const g = this.graph, now = this.opts.now || Date.now(), groups = new Map();
    const fresh = (a) => a._mtime && now - a._mtime < FRESH_MS;
    g.forEachEdge((e, attr, s, t, as, at) => {
      if (!this._visible(s, as) || !this._visible(t, at)) return;
      const key = as._lobe + (fresh(as) && fresh(at) ? '+' : '');
      if (!groups.has(key)) groups.set(key, { lobe: as._lobe, fresh: key.endsWith('+'), path: new Path2D() });
      const [p, c, q] = this._curve(s, t), path = groups.get(key).path;
      path.moveTo(p[0], p[1]); path.quadraticCurveTo(c[0], c[1], q[0], q[1]);
    });
    this._backdropKey = null;
    return [...groups.values()];
  }

  /* Outline, folds, lobes and links. Painted once for each view of the brain and then copied, so a
     hover costs nothing extra. */
  _paintBrain(ctx, at, scale) {
    if (!this._shape) {
      const outline = new Path2D(), lines = new Path2D(), stem = new Path2D();
      BRAIN.forEach(([x, y], i) => (i ? outline.lineTo(x, y) : outline.moveTo(x, y))); outline.closePath();
      STEM.forEach(([x, y], i) => (i ? stem.lineTo(x, y) : stem.moveTo(x, y))); stem.closePath();
      for (const [x1, y1, x2, y2] of folds()) { lines.moveTo(x1, y1); lines.lineTo(x2, y2); }
      this._shape = { outline, lines, stem };
    }
    const { outline, lines, stem } = this._shape, px = 1 / scale;
    const o = at(0, 0);
    ctx.save();
    ctx.transform(scale, 0, 0, -scale, o.x, o.y);   // from here on, graph coordinates
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    ctx.fillStyle = this.t.brain; ctx.strokeStyle = this.t.rim;
    ctx.lineWidth = 2 * px; ctx.globalAlpha = 0.9; ctx.fill(stem); ctx.stroke(stem);
    ctx.globalAlpha = 1; ctx.fill(outline);
    ctx.save(); ctx.clip(outline);
    for (const l of this._lobeShapes()) {
      const r = Math.max(l.rx, l.ry) * 1.35, wash = ctx.createRadialGradient(l.cx, l.cy, 0, l.cx, l.cy, r);
      const ink = (a) => `hsla(${l.hue}, 65%, ${this.dark ? 62 : 52}%, ${a})`;
      wash.addColorStop(0, ink(this.dark ? 0.2 : 0.17)); wash.addColorStop(0.6, ink(this.dark ? 0.1 : 0.09)); wash.addColorStop(1, ink(0));
      ctx.fillStyle = wash; ctx.fillRect(l.cx - r, l.cy - r, r * 2, r * 2);
    }
    ctx.strokeStyle = this.t.fold; ctx.lineWidth = 1.6 * px; ctx.stroke(lines);
    ctx.restore();
    if (this.edgeMode !== 'hover') {
      // Many links are drawn lighter, so a big Library keeps its shape
      const many = Math.max(0.35, Math.min(1, 24 / Math.sqrt(Math.max(1, this.graph.size))));
      for (const f of this._fibres) {
        const l = LOBE_BY_ID[f.lobe];
        ctx.strokeStyle = `hsl(${l ? l.hue : 0}, ${this.dark ? 55 : 45}%, ${this.dark ? 72 : 40}%)`;
        ctx.globalAlpha = (f.fresh ? 0.62 : 0.26) * many; ctx.lineWidth = (f.fresh ? 1.3 : 0.9) * px;
        ctx.stroke(f.path);
      }
    }
    ctx.globalAlpha = 1; ctx.strokeStyle = this.t.rim; ctx.lineWidth = 2 * px; ctx.stroke(outline);
    ctx.restore();
  }

  _drawLobes() {
    const ctx = this._ctx('lobes');
    if (!ctx) return;
    const { width, height } = this.renderer.getDimensions();
    ctx.clearRect(0, 0, width, height);
    if (this.layout !== 'brain' || !width || !height) return;
    let at = (x, y) => this.renderer.graphToViewport({ x, y });
    const empty = !this.graph.order;
    if (empty) {   // with no notes the renderer has nothing to fit the window to
      const { x: [x0, x1], y: [y0, y1] } = BRAIN_BOX, fit = Math.min((width - 80) / (x1 - x0), (height - 80) / (y1 - y0));
      at = (x, y) => ({ x: width / 2 + (x - (x0 + x1) / 2) * fit, y: height / 2 - (y - (y0 + y1) / 2) * fit });
    }
    const o = at(0, 0), scale = Math.abs(at(100, 0).x - o.x) / 100;
    if (!(scale > 0)) return;
    if (!this._fibres) this._fibres = this._makeFibres();
    const key = [o.x.toFixed(2), o.y.toFixed(2), scale.toFixed(4), width, height, this.dark].join();
    const k = ctx.canvas.width / width;
    if (this._backdropKey !== key) {
      const c = this._backdrop || (this._backdrop = document.createElement('canvas'));
      c.width = ctx.canvas.width; c.height = ctx.canvas.height;
      const b = c.getContext('2d'); b.scale(k, k);
      this._paintBrain(b, at, scale);
      this._backdropKey = key;
    }
    // While one note has your attention, the rest steps back and only its own links light up
    const focus = this._focusId(), fade = focus && this._fx ? this._fx.t : 0;
    ctx.globalAlpha = 1 - 0.45 * fade;
    ctx.drawImage(this._backdrop, 0, 0, width, height);
    ctx.globalAlpha = 1;
    if (fade) {
      ctx.strokeStyle = this.t.accent; ctx.lineWidth = 1.8; ctx.globalAlpha = 0.9 * fade; ctx.beginPath();
      this.graph.forEachNeighbor(focus, (nb) => {
        if (!this._seen(nb)) return;
        const [p, c, q] = this._curve(focus, nb).map(([x, y]) => at(x, y));
        ctx.moveTo(p.x, p.y); ctx.quadraticCurveTo(c.x, c.y, q.x, q.y);
      });
      ctx.stroke(); ctx.globalAlpha = 1;
    }
    this._drawGlow(ctx);
    for (const l of this._lobeShapes()) {
      if (!l.n && !empty) continue;       // an empty Library shows what each part is for
      const p = at(l.at[0], l.at[1]);
      const roomy = scale > 5, size = roomy ? 14 : 12;
      ctx.font = `700 ${size}px Inter, system-ui, -apple-system, sans-serif`;
      ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
      const w = ctx.measureText(l.label).width, tail = empty ? ` ${l.hint}` : ` ${l.n}${roomy ? ` ${l.n === 1 ? 'note' : 'notes'}, ${l.hint}` : ''}`;
      ctx.font = `400 ${size}px Inter, system-ui, -apple-system, sans-serif`;
      const x = p.x - (w + ctx.measureText(tail).width) * l.at[2];
      ctx.fillStyle = this.t.labelDim; ctx.fillText(tail, x + w, p.y);
      ctx.font = `700 ${size}px Inter, system-ui, -apple-system, sans-serif`;
      ctx.fillStyle = `hsl(${l.hue}, ${this.dark ? 70 : 55}%, ${this.dark ? 80 : 32}%)`; ctx.fillText(l.label, x, p.y);
    }
  }

  // ── Activity: signals, coworkers, the recent glow, and replay ─────────
  // A still ring, in the office's gold, around what was touched in the last day.
  _drawGlow(ctx) {
    if (this._replay) return;
    const wall = this.opts.now || Date.now();
    ctx.strokeStyle = this.t.accent; ctx.lineWidth = 1.5;
    const quiet = this._focusId() && this._fx ? 1 - 0.7 * this._fx.t : 1;
    // Only the newest few, so a busy day in a big Library still points somewhere
    const recent = this._recent || (this._recent = this.graph.filterNodes((_id, a) => a._mtime && wall - a._mtime >= 0 && wall - a._mtime <= RECENT_MS)
      .sort((a, b) => this.graph.getNodeAttribute(b, '_mtime') - this.graph.getNodeAttribute(a, '_mtime')).slice(0, MAX_RECENT));
    recent.forEach((id) => {
      const age = wall - this.graph.getNodeAttribute(id, '_mtime');
      const p = this._spot(id); if (!p) return;
      ctx.globalAlpha = quiet * (0.3 + 0.6 * (1 - age / RECENT_MS)); ctx.beginPath(); ctx.arc(p.x, p.y, p.size + 2.5, 0, Math.PI * 2); ctx.stroke();
    });
    ctx.globalAlpha = 1;
  }
  _spot(id) {
    const d = this.renderer.getNodeDisplayData(id);
    if (!d || d.hidden) return null;
    const v = this.renderer.framedGraphToViewport(d);
    return { x: v.x, y: v.y, size: this.renderer.scaleSize(d.size) };
  }

  /* These notes fire: a ring spreads from each, and a signal runs out along its links. */
  pulse(ids, color) {
    const now = performance.now();
    for (const id of [].concat(ids || [])) {
      if (!this.graph.hasNode(id)) continue;
      if (this._pulses.length > 80) this._pulses.shift();
      this._pulses.push({ id, start: now, color: color || this.t.accent });
      if (this._reduced || this._replay) continue;
      this.graph.neighbors(id).slice(0, 8).forEach((nb) => this._trail([id, nb], color || this.t.accent, true));
    }
    this._animatePulses();
  }
  _trail(path, color, light) {
    if (this._trails.length >= MAX_TRAILS) this._trails.shift();
    this._trails.push({ path, color, light, start: performance.now() });
  }

  /* A coworker goes to a note to read or write it. They travel there along the links from the note
     they were at, when the two are joined, and the view stays where you put it. */
  visit(who, id, kind) {
    if (!who || who.id == null || !this.graph.hasNode(id)) return false;
    const key = String(who.id), was = this._people.get(key), color = kind === 'write' ? this.t.accent : this.t.read;
    let path = [id];
    if (was && was.note !== id && this.graph.hasNode(was.note) && !this._reduced) {
      path = route(was.note, id, (n) => this.graph.neighbors(n)) || [was.note, id];
      this._trail(path, color);
    }
    const start = performance.now();
    this._people.set(key, { who, kind, note: id, path, start, arrives: start + (path.length - 1) * HOP_MS, last: Date.now(), color, rung: false });
    this._emit('people', this.people());
    this._animatePulses();
    this._leaveSoon();
    return true;
  }
  people() { return [...this._people.values()].map(({ who, kind, note, last }) => ({ who, kind, note, last })); }
  leave(whoId) { if (this._people.delete(String(whoId))) { this._emit('people', this.people()); this._drawPulses(); } }
  // A map rebuilt under them keeps the coworkers where they were standing
  settlePeople(people) {
    for (const p of people || []) {
      if (!this.graph.hasNode(p.note) || Date.now() - p.last > STAY_MS) continue;
      this._people.set(String(p.who.id), { ...p, path: [p.note], start: 0, arrives: 0, rung: true, color: p.kind === 'write' ? this.t.accent : this.t.read });
    }
    this._emit('people', this.people());
    this._leaveSoon();
  }
  _leaveSoon() {
    clearTimeout(this._leaveTimer);
    if (!this._people.size) return;
    const next = Math.min(...[...this._people.values()].map((p) => p.last)) + STAY_MS - Date.now();
    this._leaveTimer = setTimeout(() => {
      for (const [k, p] of this._people) if (Date.now() - p.last >= STAY_MS) this._people.delete(k);
      this._emit('people', this.people()); this._drawPulses(); this._leaveSoon();
    }, Math.max(50, next));
  }
  // Where on a path of notes something is, `t` links along it, in the window's own pixels
  _onPath(path, t) {
    if (path.some((id) => !this.graph.hasNode(id))) return null;
    const i = Math.min(Math.max(0, Math.floor(t)), path.length - 1);
    if (i >= path.length - 1) { const [x, y] = this._xy(path[path.length - 1]); return this.renderer.graphToViewport({ x, y }); }
    const [x, y] = along(...this._curve(path[i], path[i + 1]), t - i);
    return this.renderer.graphToViewport({ x, y });
  }

  _animatePulses() {
    if (this._pulseRaf) return;
    const step = () => {
      this._pulseRaf = 0;
      const now = performance.now();
      this._pulses = this._pulses.filter((p) => now - p.start < (this._reduced ? PULSE_MS * 1.5 : PULSE_MS));
      this._trails = this._trails.filter((t) => now - t.start < t.path.length * HOP_MS);
      let walking = false;
      for (const p of this._people.values()) {
        if (now < p.arrives) walking = true;
        else if (!p.rung) { p.rung = true; this._pulses.push({ id: p.note, start: now, color: p.color }); }
      }
      this._drawPulses();
      // Nothing left on the move: stop. A quiet Library costs nothing.
      if (this._pulses.length || this._trails.length || walking) this._pulseRaf = requestAnimationFrame(step);
    };
    this._pulseRaf = requestAnimationFrame(step);
  }
  _drawPulses() {
    const ctx = this._ctx('pulses');
    if (!ctx) return;
    const { width, height } = this.renderer.getDimensions();
    ctx.clearRect(0, 0, width, height);
    if (this.layout !== 'brain') this._drawGlow(ctx);
    const now = performance.now();
    ctx.lineCap = 'round';
    for (const tr of this._trails) {
      const head = (now - tr.start) / HOP_MS, end = tr.path.length - 1;
      ctx.strokeStyle = tr.color;
      // A bright head and a tail that thins out behind it
      for (let k = 0; k < 9; k++) {
        const a = head - k * 0.07, b = a - 0.08;
        if (b >= end || a <= 0) continue;
        const p = this._onPath(tr.path, Math.min(a, end)), q = this._onPath(tr.path, Math.max(0, b));
        if (!p || !q) break;
        ctx.globalAlpha = (1 - k / 9) * (tr.light ? 0.6 : 1); ctx.lineWidth = (tr.light ? 2 : 3.6) * (1 - k / 14);
        ctx.beginPath(); ctx.moveTo(q.x, q.y); ctx.lineTo(p.x, p.y); ctx.stroke();
      }
    }
    for (const pl of this._pulses) {
      const p = this._spot(pl.id); if (!p) continue;
      // With reduced motion the ring does not travel: it appears, holds and goes
      const k = this._reduced ? 0.45 : Math.min(1, (now - pl.start) / PULSE_MS);
      const fade = this._reduced ? 0.7 : 1 - k;
      ctx.beginPath(); ctx.arc(p.x, p.y, p.size + 3 + 22 * (1 - Math.pow(1 - k, 3)), 0, Math.PI * 2);
      ctx.strokeStyle = pl.color; ctx.globalAlpha = 0.85 * fade; ctx.lineWidth = 2; ctx.stroke();
    }
    ctx.globalAlpha = 1;
    const places = {};
    for (const [key, p] of this._people) {
      const v = this._onPath(p.path, p.arrives > p.start ? (now - p.start) / HOP_MS : p.path.length - 1);
      if (v && this._seen(p.note)) places[key] = { x: v.x, y: v.y };
    }
    this._emit('places', places);
  }

  /* Replay: the Library fills in, note by note, in the order each was last edited.
     (A note only carries its last edit, so this is "as it stands today, oldest edit
     first", not a recording.) Emits 'replay' with { at, done, shown, total }. */
  replay(opts = {}) {
    this.stopReplay();
    const times = [];
    this.graph.forEachNode((id, a) => { if (a._mtime) times.push([a._mtime, id]); });
    if (times.length < 2) return false;
    times.sort((a, b) => a[0] - b[0]);
    const total = times.length;
    if (this._reduced) { this._emit('replay', { at: times[total - 1][0], done: true, shown: total, total }); return true; }
    const dur = opts.duration || Math.max(6000, Math.min(20000, total * 45));
    const start = performance.now();
    let shown = 0;
    this._replay = { cut: times[0][0] - 1 };
    const step = (now) => {
      // By count, not by clock: quiet weeks would otherwise be dead air
      const want = Math.min(total, Math.floor(((now - start) / dur) * total) + 1);
      const fresh = [];
      while (shown < want) { fresh.push(times[shown][1]); shown++; }
      if (fresh.length) {
        this._replay.cut = times[shown - 1][0];
        this._fibres = null;
        this._refreshReducers();
        this.pulse(fresh.slice(-6));
        this._emit('replay', { at: times[shown - 1][0], done: false, shown, total });
      }
      if (shown < total) this._replayRaf = requestAnimationFrame(step);
      else { this._replay = null; this._replayRaf = 0; this._fibres = null; this._refreshReducers(); this._emit('replay', { at: times[total - 1][0], done: true, shown: total, total }); }
    };
    this._fibres = null;
    this._refreshReducers();
    this._replayRaf = requestAnimationFrame(step);
    return true;
  }
  stopReplay() {
    if (!this._replay && !this._replayRaf) return;
    cancelAnimationFrame(this._replayRaf || 0);
    this._replay = null; this._replayRaf = 0; this._fibres = null;
    this._refreshReducers();
    this._emit('replay', { done: true, stopped: true });
  }

  // Run ForceAtlas2 in its worker for `ms`, then freeze. The frame is held while it
  // runs, so the map rearranges in place instead of swimming; `then` runs after.
  _runFa2(ms, then) {
    try {
      const f = this._ensureFa2();
      clearTimeout(this._fa2Timer);
      this._holdFrame();
      try { f.start(); } catch (_) {}
      this._fa2Timer = setTimeout(() => {
        try { f.stop(); } catch (_) {}
        if (then) { try { then(); } catch (_) {} }
        this._releaseFrame();
      }, ms);
    } catch (_) { /* layout is best-effort */ }
  }

  _relayoutMs() { return Math.min(2500, 900 + this.graph.order * 2); }

  _startLayout() {
    if (this._mode === 'settle' && this._newCount) {
      if (this._reduced) { this._layoutNow(30); this.renderer && this.renderer.refresh(); }
      else this._runFa2(SETTLE_MS);
    }
    // 'static' was laid out before the first paint: nothing moves.
  }

  // The "Re-run layout" button: the one time the whole map moves, because it was asked to.
  refreshLayout() {
    if (this.layout === 'brain') { this._place(this._brainPositions()); this._releaseFrame(); this.fit(); return; }
    if (this._reduced) { this._layoutNow(); this._gatherStrays(); try { this.renderer.refresh(); } catch (_) {} return; }
    try { if (this._ensureFa2().isRunning()) return; } catch (_) {}
    this._runFa2(this._relayoutMs(), () => { this._gatherStrays(); this.fit(); });
  }

  // What the next mount needs to pick up where this one left off.
  positions() {
    const out = {};
    this.graph.forEachNode((id, a) => { out[id] = [a.x, a.y]; });
    return out;
  }
  /* What the view keeps for the next mount: always the LINKS layout, never brain
     coordinates, so leaving the brain later does not hand the links view a brain. */
  keptPositions() { return this.layout === 'brain' ? (this._linksPositions || null) : this.positions(); }
  cameraState() { try { return this.renderer.getCamera().getState(); } catch (_) { return null; } }

  // ── Analytics worker ──────────────────────────────────────────────────
  _runAnalytics() {
    const url = (window.__CAFRESO_BUNDLE__ && window.__CAFRESO_BUNDLE__.analyticsWorker) || null;
    const payload = {
      id: ++this._analyticsSeq,
      nodes: this.graph.mapNodes((id) => ({ id })),
      edges: this.graph.mapEdges((e, attr, s, t) => ({ source: s, target: t })),
    };
    const apply = (res) => {
      if (!res || !res.ok) return;
      this.analytics = { metrics: res.metrics, clusters: res.clusters, topInfluential: res.topInfluential, gap: res.gap, nodeAttrs: res.nodeAttrs };
      this._applyAnalytics();
      this._emit('analytics', this.analytics);
    };
    if (url && typeof Worker !== 'undefined') {
      try {
        const w = new Worker(url);
        this._worker = w;
        w.onmessage = (ev) => { if (ev.data && ev.data.id === payload.id) apply(ev.data); };
        w.postMessage(payload);
        return;
      } catch (_) { /* fall through to inline */ }
    }
    // No worker URL (e.g. dev before injection) — skip; sizes/colors stay default.
  }

  _applyAnalytics() {
    const a = this.analytics;
    if (!a) return;
    const attrs = a.nodeAttrs || {};
    this.graph.forEachNode((id) => {
      const na = attrs[id];
      const bc = na ? na.betweenness : 0;
      this.graph.setNodeAttribute(id, '_community', na ? na.community : 0);
      this.graph.setNodeAttribute(id, '_bc', bc);
    });
    this._recolor();
  }

  // ── Coloring ──────────────────────────────────────────────────────────
  _recolor() {
    this.graph.forEachNode((id, d) => {
      this.graph.setNodeAttribute(id, 'color', this._baseColor(id, d));
    });
    if (this.renderer) this.renderer.refresh();
  }

  _baseColor(id, d) {
    // A note takes the colour of its part of the brain, on the links map too, unless a specific
    // colouring was chosen. One left alone for months sinks back toward the paper.
    if ((this.colorMode === 'plain' || (this.colorMode === 'community' && this.layout === 'brain')) && this.opts.lobes !== false) {
      const l = LOBE_BY_ID[d._lobe];
      // The renderer reads rgb(), not hsl()
      if (l) {
        const [r, g, b] = hslToRgb(l.hue, this.dark ? 0.7 : 0.58, this.dark ? 0.72 : 0.42);
        const color = `rgb(${Math.round(r)},${Math.round(g)},${Math.round(b)})`;
        const days = d._mtime ? ((this.opts.now || Date.now()) - d._mtime) / 86400000 : 0;
        return mixColor(color, this.t.brain, 0.45 * Math.max(0, Math.min(1, (days - 7) / 83)));
      }
    }
    if (this.colorMode === 'plain') {
      if (d._type === 'artifact' || (d._node && d._node.isBinary)) return this.t.attachment;
      if (OFFICE_TYPES.has(d._type)) return this.t.office;
      return this.t.node;
    }
    if (this.colorMode !== 'community' && this.colorFor) {
      const c = this.colorFor(id, d._node);
      if (c) return c;
    }
    return communityColor(d._community != null ? d._community : 0);
  }

  // Default neuron-link color — visible synapse web, still calmer than the nodes.
  _edgeBase() { return this.t.edge; }

  // ── Reducers (hover/selection/filter/local — no graph mutation) ───────
  _visible(id, d) {
    if (this.hidden.has(id)) return false;
    if (this._replay && !(d._mtime && d._mtime <= this._replay.cut)) return false;
    if (this.localSet && !this.localSet.has(id)) return false;
    if (this.filterFn) {
      // The shell's grammar-aware matcher (nodeMatchesFilter) gets the raw
      // backend record; fall back to the display attrs for nodes built
      // without one so a bad record can never blank the whole graph.
      if (!this.filterFn(d._node || { id, title: d.label, type: d._type, tags: d._tags })) return false;
    } else if (this.filterText) {
      const q = this.filterText;
      const hay = ((d.label || '') + ' ' + (d._path || '') + ' ' + (d._type || '') + ' ' + (d._tags || []).join(' ')).toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  _focusId() {
    // The focus being shown: it lingers while its highlight fades out. A
    // hovered/selected node that has since been filtered out, hidden, or
    // pushed outside local mode is no longer on the canvas — it must stop
    // acting as a focus, or every other node/edge gets dimmed (or, for
    // edges, hidden outright) around a phantom that nothing points at.
    const f = this._fx ? this._fx.id : (this.hovered || this.selected);
    if (f == null) return f;
    if (!this.graph.hasNode(f) || !this._visible(f, this.graph.getNodeAttributes(f))) return null;
    return f;
  }

  _neighborhood(focus) {
    if (!focus || !this.graph.hasNode(focus)) return null;
    const set = new Set([focus]);
    this.graph.forEachNeighbor(focus, (nb) => set.add(nb));
    return set;
  }

  _nodeReducer(id, data) {
    const res = { ...data };
    if (!this._visible(id, data)) { res.hidden = true; return res; }
    const focus = this._focusId();
    const k = this._fx ? this._fx.t : 1;            // how far the highlight has faded in
    const mix = (a, b) => (k >= 1 ? b : k <= 0 ? a : mixColor(a, b, k));
    res.size = data.size * (this._dot || 1);
    res.ringColor = this.t.accent;
    // The note you have open keeps the accent, as Obsidian marks the active file.
    if (id === this.active) { res.color = this.t.accent; res.forceLabel = true; res.mustLabel = true; res.zIndex = 2; }
    if (focus && k > 0) {
      const nbrs = this._nbrCache || (this._nbrCache = this._neighborhood(focus));
      if (nbrs && !nbrs.has(id)) {
        res.color = mix(res.color, this.t.dim);
        if (k > 0.5) res.label = '';
        res.zIndex = 0;
      } else {
        res.zIndex = 1;
        if (k > 0.5) res.forceLabel = true;     // the hovered note's neighbours are named, where there is room
        if (id === focus) { res.highlighted = true; res.color = mix(res.color, this.t.accent); res.zIndex = 2; }
      }
    }
    return res;
  }

  _edgeReducer(id, data) {
    const res = { ...data };
    const s = this.graph.source(id), tg = this.graph.target(id);
    if (!this._visible(s, this.graph.getNodeAttributes(s)) || !this._visible(tg, this.graph.getNodeAttributes(tg))) {
      res.hidden = true; return res;
    }
    // The brain draws its links as curves on its own layer (_drawFibres)
    if (this.layout === 'brain' && this._ctx('lobes')) { res.hidden = true; return res; }
    const focus = this._focusId();
    const k = this._fx ? this._fx.t : 1;
    const mix = (a, b) => (k >= 1 ? b : k <= 0 ? a : mixColor(a, b, k));
    const base = this._edgeBase();
    if (focus && k > 0) {
      if (s === focus || tg === focus) {
        // Reveal the focused node's own links in the accent (or their typed colour).
        const to = this.colorEdgesTyped && data._typeColor && data._typeColor !== this.t.edge ? data._typeColor : this.t.accent;
        res.color = mix(base, to);
        res.size = EDGE_SIZE + (EDGE_SIZE_FOCUS - EDGE_SIZE) * Math.min(1, k);
        res.zIndex = 1;
      } else if (this.edgeMode === 'hover') {
        res.hidden = true;
      } else { res.color = mix(base, this.t.edgeDim); res.zIndex = 0; }
    } else if (this.edgeMode === 'hover') {
      res.hidden = true;                 // declutter: edges stay hidden until a node is hovered
    } else {
      res.color = base; res.size = EDGE_SIZE; res.zIndex = 0;
    }
    return res;
  }

  /* Hover or selection changed: fade the highlight toward the new focus. Moving
     straight from one dot to a neighbour switches the focus without fading out. */
  _focusChanged() {
    const fx = this._fx;
    const want = this.hovered || this.selected || null;
    if (want) {
      const switched = fx.id !== want;
      fx.id = want; this._nbrCache = null;
      if (switched && fx.t >= 1 && fx.target === 1) { this._refreshReducers(); return; }
      this._fadeTo(1, FADE_IN_MS);
    } else this._fadeTo(0, FADE_OUT_MS);
  }

  _fadeTo(target, ms) {
    const fx = this._fx;
    if (fx.target === target && (fx.raf || fx.t === target)) return;
    if (fx.raf) cancelAnimationFrame(fx.raf);
    fx.target = target; fx.from = fx.t; fx.dur = this._reduced ? 0 : ms;
    fx.start = (typeof performance !== 'undefined' ? performance : Date).now();
    const step = (now) => {
      const p = fx.dur ? Math.min(1, (now - fx.start) / fx.dur) : 1;
      fx.t = fx.from + (fx.target - fx.from) * cssEase(p);
      if (p >= 1 && fx.target === 0) { fx.t = 0; fx.id = null; }
      this._nbrCache = null;
      if (this.renderer) this.renderer.refresh({ skipIndexation: true });
      fx.raf = p < 1 ? requestAnimationFrame(step) : 0;
    };
    if (!fx.dur) step(fx.start);
    else fx.raf = requestAnimationFrame(step);
  }

  _refreshReducers() {
    this._nbrCache = null;
    if (this.renderer) this.renderer.refresh({ skipIndexation: true });
  }

  // ── Events ────────────────────────────────────────────────────────────
  _wireEvents() {
    const r = this.renderer;
    r.on('enterNode', ({ node }) => { this.hovered = node; this._focusChanged(); this._emit('hover', node); });
    r.on('leaveNode', () => { this.hovered = null; this._focusChanged(); this._emit('hover', null); });
    r.on('clickNode', ({ node }) => { if (this._justDragged) return; this.selected = node; this._focusChanged(); this._emit('nodeClick', node); });
    r.on('rightClickNode', (e) => { if (e.event && e.event.original) e.event.original.preventDefault(); this._emit('nodeRightClick', e.node, e.event); });
    r.on('doubleClickNode', (e) => { if (e.preventSigmaDefault) e.preventSigmaDefault(); this._emit('nodeDoubleClick', e.node); });
    r.on('clickStage', () => { this.selected = null; this._focusChanged(); this._emit('stageClick'); });

    /* Dragging a dot. It only starts once the pointer has really moved, so a
       plain click never nudges a note; the rest of the map is held still while
       one dot moves; and letting go after a drag is not a click (it must not
       open the note you were only moving). */
    let downNode = null, downAt = null, dragging = false;
    const point = (e) => ({ x: e.x, y: e.y });
    const move = (e) => {
      if (!downNode) return;
      if (!dragging) {
        if (Math.hypot(e.x - downAt.x, e.y - downAt.y) < DRAG_SLOP) return;
        dragging = true;
        this._holdFrame();
        r.getCamera().disable();
      }
      const pos = r.viewportToGraph(point(e));
      this.graph.mergeNodeAttributes(downNode, { x: pos.x, y: pos.y });
      e.preventSigmaDefault();
      if (e.original && e.original.preventDefault) e.original.preventDefault();
      if (e.original && e.original.stopPropagation) e.original.stopPropagation();
    };
    const up = () => {
      if (dragging) {
        this._justDragged = true;
        setTimeout(() => { this._justDragged = false; }, 0);   // outlives the click that follows
        r.getCamera().enable();
        this._releaseFrame();
      }
      downNode = null; downAt = null; dragging = false;
    };
    r.on('downNode', (e) => { downNode = e.node; downAt = point(e.event); });
    r.getMouseCaptor().on('mousemovebody', move);
    r.getTouchCaptor().on('touchmovebody', (e) => { const t = e.touches && e.touches[0]; if (t) move({ ...e, x: t.x, y: t.y }); });
    r.getMouseCaptor().on('mouseup', up);
    r.getTouchCaptor().on('touchup', up);
    this.container.addEventListener('mouseleave', up);
    this._wireKeys();
  }

  /* Moving around without a mouse: arrows pan, + and - zoom, 0 or F fits the whole
     map. The map takes the keys only while it has focus, which a click gives it. */
  _wireKeys() {
    const el = this.container;
    try { if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '0'); el.style.outline = 'none'; } catch (_) {}
    this._onKey = (ev) => {
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
      const cam = this.renderer.getCamera();
      const st = cam.getState();
      const step = KEY_PAN * st.ratio;
      const go = (to) => (this._reduced ? cam.setState(to) : cam.animate(to, { duration: 120, easing: 'cubicInOut' }));
      switch (ev.key) {
        case 'ArrowLeft': go({ x: st.x - step }); break;
        case 'ArrowRight': go({ x: st.x + step }); break;
        case 'ArrowUp': go({ y: st.y + step }); break;
        case 'ArrowDown': go({ y: st.y - step }); break;
        case '+': case '=': this.zoom(1); break;
        case '-': case '_': this.zoom(-1); break;
        case '0': case 'f': case 'F': this.fit(); break;
        default: return;
      }
      ev.preventDefault();
    };
    el.addEventListener('keydown', this._onKey);
    this._onPointerFocus = () => { try { el.focus({ preventScroll: true }); } catch (_) {} };
    el.addEventListener('pointerdown', this._onPointerFocus);
  }

  on(ev, cb) { (this._listeners[ev] = this._listeners[ev] || []).push(cb); return this; }
  _emit(ev, ...args) { (this._listeners[ev] || []).forEach((cb) => { try { cb(...args); } catch (_) {} }); }

  // ── Public imperative API ─────────────────────────────────────────────
  setColorMode(mode) { this.colorMode = mode; this._recolor(); }
  setEdgeMode(mode) { this._backdropKey = null; this.edgeMode = mode || 'always'; this._refreshReducers(); }
  setColorFor(fn) { this.colorFor = fn; if (this.colorMode !== 'community') this._recolor(); }
  /* Accepts either a predicate over the RAW node record, or a plain string.
     The React shell passes nodeMatchesFilter wrapped in a closure, so the
     filter box's advertised syntax (tag:x, type:y, -term, OR, orphan/stale,
     accent folding) works on this renderer instead of being matched as one
     literal substring. The string path stays as the grammarless fallback. */
  setFilter(f) {
    this._fibres = null;
    if (typeof f === 'function') { this.filterFn = f; this.filterText = ''; }
    else { this.filterFn = null; this.filterText = (f || '').toLowerCase().trim(); }
    this._refreshReducers();
  }
  setHidden(idSet) { this._fibres = null; this.hidden = idSet instanceof Set ? idSet : new Set(idSet || []); this._refreshReducers(); }
  setLocalMode(rootId, depth) {
    this._fibres = null;
    if (!rootId || !depth) { this.localSet = null; this._refreshReducers(); return; }
    const set = new Set([rootId]);
    let frontier = [rootId];
    for (let d = 0; d < depth; d++) {
      const next = [];
      for (const nd of frontier) this.graph.forEachNeighbor(nd, (nb) => { if (!set.has(nb)) { set.add(nb); next.push(nb); } });
      frontier = next;
    }
    this.localSet = set; this._refreshReducers();
  }

  focusNode(id) {
    if (!this.graph.hasNode(id)) return;
    this.selected = id;
    this._moveCamera(id, { ratio: 0.35 }, true);
    this._focusChanged();
  }

  setActivePath(path) {
    // Marks the open note without dimming the rest (only hover dims), and brings it
    // into view only if it isn't already: a refresh must not yank the camera.
    this.active = path || null;
    if (path && this.graph.hasNode(path)) this._moveCamera(path, {}, false);
    this._refreshReducers();
  }
  _moveCamera(id, extra, always) {
    try {
      const disp = this.renderer.getNodeDisplayData(id);
      if (!disp) return;
      if (!always) {
        const vp = this.renderer.framedGraphToViewport(disp);
        const { width, height } = this.renderer.getDimensions();
        const m = 40;
        if (vp.x > m && vp.y > m && vp.x < width - m && vp.y < height - m) return;
      }
      const cam = this.renderer.getCamera();
      const to = { x: disp.x, y: disp.y, ...extra };
      if (this._reduced) cam.setState(to);
      else cam.animate(to, { duration: CAMERA_MS, easing: 'cubicInOut' });
    } catch (_) {}
  }

  getAnalytics() { return this.analytics; }
  getGraph() { return this.graph; }

  // Snapshot for public sharing (Phase 2): positions + community + bc baked in.
  exportSnapshot() {
    const exp = this.graph.export();
    /* Publish only what the boss is LOOKING at. A node dropped via "Hide
       node", excluded by the filter box, or outside the local-depth set is
       invisible on the canvas — but graph.export() carries the whole graph,
       so every one of them (title, path, tags, the raw backend record in
       `_node`) rode along into the snapshot JSON, which /graph/snapshot
       serves WITHOUT the API key by design. Anyone handed the share link
       could read the very notes the boss had just excluded from view.
       Prune those nodes, every edge touching them, and their analytics
       traces (nodeAttrs keys, top-influential rows, cluster exemplars,
       the gap's endpoint notes) before the payload leaves the office. */
    const dropped = new Set();
    exp.nodes = (exp.nodes || []).filter((n) => {
      if (this._visible(n.key, n.attributes || {})) return true;
      dropped.add(n.key);
      return false;
    });
    let analytics = this.analytics;
    if (dropped.size) {
      exp.edges = (exp.edges || []).filter((e) => !dropped.has(e.source) && !dropped.has(e.target));
      if (analytics) {
        const nodeAttrs = {};
        for (const id in (analytics.nodeAttrs || {})) { if (!dropped.has(id)) nodeAttrs[id] = analytics.nodeAttrs[id]; }
        analytics = {
          ...analytics,
          nodeAttrs,
          topInfluential: (analytics.topInfluential || []).filter((t) => t && !dropped.has(t.id)),
          clusters: (analytics.clusters || []).map((c) => (c ? { ...c, topNodes: (c.topNodes || []).filter((id) => !dropped.has(id)) } : c)),
          gap: (analytics.gap && (dropped.has(analytics.gap.aTop) || dropped.has(analytics.gap.bTop))) ? null : analytics.gap,
        };
      }
    }
    return { graph: exp, analytics, ts: this.opts.now || 0 };
  }

  resize() { try { this._grain(); this.renderer.refresh(); this.renderer.getCamera().setState(this.renderer.getCamera().getState()); } catch (_) {} }
  setDark(dark) {
    this.dark = dark; this.t = THEMES[dark ? 'dark' : 'light']; this._backdropKey = null;
    try { this.container.style.background = this.t.bg; } catch (_) {}
    try { this.renderer.setSetting('labelColor', { color: this.t.label }); } catch (_) {}
    this._recolor();
  }
  zoom(by) {
    try {
      const c = this.renderer.getCamera();
      const o = { duration: this._reduced ? 1 : ZOOM_MS, easing: 'cubicInOut' };
      by > 0 ? c.animatedZoom({ ...o, factor: 1.5 }) : c.animatedUnzoom({ ...o, factor: 1.5 });
    } catch (_) {}
  }
  fit() { try { this.renderer.getCamera().animatedReset({ duration: this._reduced ? 1 : ZOOM_MS, easing: 'cubicInOut' }); } catch (_) {} }

  destroy() {
    clearTimeout(this._fa2Timer);
    try { cancelAnimationFrame(this._glide || 0); cancelAnimationFrame(this._pulseRaf || 0); clearTimeout(this._leaveTimer); cancelAnimationFrame(this._replayRaf || 0); } catch (_) {}
    try { this.container.removeEventListener('keydown', this._onKey); this.container.removeEventListener('pointerdown', this._onPointerFocus); } catch (_) {}
    try { if (this._fx && this._fx.raf) cancelAnimationFrame(this._fx.raf); } catch (_) {}
    try { this.fa2 && this.fa2.kill(); } catch (_) {}
    try { this._worker && this._worker.terminate(); } catch (_) {}
    try { this.renderer && this.renderer.kill(); } catch (_) {}
    this.graph && this.graph.clear();
    this._listeners = {};
  }
}

window.CafresoGraphEngine = {
  version: 1,
  mount(container, data, opts) { return new GraphEngine(container, data, opts || {}); },
  communityColor,
  lobeOf,
  lobes: LOBES.map((l) => ({ id: l.id, label: l.label, hint: l.hint, hue: l.hue })),
};
