/**
 * graph-canvas.js — the graph without WebGL.
 *
 * Sigma draws its dots and links with WebGL and has no other way: where the browser has none it
 * throws "Cannot read properties of null (reading 'blendFunc')" and the Library shows no graph.
 * A browser on a computer without a graphics card can be in that state, Cafreso Linux desktops
 * included.
 *
 * Sigma already does everything else on plain 2D canvases or in plain code (camera, labels, hover,
 * mouse and touch). So this replaces only what touches WebGL: the three layers, the programs that
 * draw dots and links, and finding the dot under the pointer. With WebGL, Sigma is used as it is.
 */
import Sigma from 'sigma';

// Asked for exactly as Sigma asks, and several at once: Sigma keeps a context for each of its layers,
// and a browser that draws WebGL in software can hand out one and refuse the next.
const PROBES = 3;
export function hasWebGL() {
  const held = [];
  try {
    for (let i = 0; i < PROBES; i++) {
      const c = document.createElement('canvas'), how = { preserveDrawingBuffer: false, antialias: false };
      const gl = c.getContext('webgl2', how) || c.getContext('webgl', how);
      if (!gl || gl.isContextLost()) return false;
      held.push(gl);
    }
    return true;
  } catch (_) { return false; } finally {
    // Browsers allow only so many live contexts; give these back.
    for (const gl of held) { const lose = gl.getExtension('WEBGL_lose_context'); if (lose) lose.loseContext(); }
  }
}

// The few WebGL calls Sigma makes outside its programs, answered by a 2D canvas.
class Layer2D {
  constructor(ctx) { this.ctx = ctx; }
  clear() {
    this.ctx.setTransform(1, 0, 0, 1, 0, 0);
    this.ctx.clearRect(0, 0, this.ctx.canvas.width, this.ctx.canvas.height);
  }
  viewport() {}
  getExtension() { return null; }
}

// What Sigma expects of a program: it hands over one item per position, then asks for a drawing.
class Program2D {
  constructor(layer, _frameBuffer, renderer) { this.layer = layer; this.renderer = renderer; this.items = []; }
  reallocate(n) { this.items = new Array(n); }
  kill() { this.items = []; }
  begin() {
    const ctx = this.layer.ctx, k = this.renderer.pixelRatio;
    ctx.setTransform(k, 0, 0, k, 0, 0);
    return ctx;
  }
}

class Nodes2D extends Program2D {
  process(index, position, data) { this.items[position] = data.hidden ? null : { index, data }; }
  render() {
    const ctx = this.begin(), r = this.renderer;
    const { width, height } = r.getDimensions();
    // Neighbours in the list mostly share a colour, so each run of one colour is a single fill
    let color = null;
    for (const it of this.items) {
      if (!it) continue;
      const p = r.framedGraphToViewport(it.data), s = r.scaleSize(it.data.size);
      if (p.x < -s || p.y < -s || p.x > width + s || p.y > height + s) continue;
      if (it.data.color !== color) {
        if (color !== null) ctx.fill();
        color = it.data.color;
        ctx.beginPath();
        ctx.fillStyle = color;
      }
      ctx.moveTo(p.x + s, p.y);
      ctx.arc(p.x, p.y, s, 0, Math.PI * 2);
    }
    if (color !== null) ctx.fill();
  }
  // Last drawn is on top, so look from the end
  at(x, y) {
    const r = this.renderer;
    for (let i = this.items.length - 1; i >= 0; i--) {
      const it = this.items[i];
      if (!it) continue;
      const p = r.framedGraphToViewport(it.data);
      if (Math.hypot(p.x - x, p.y - y) <= r.scaleSize(it.data.size) + 1) return it.index;
    }
    return null;
  }
}

class Edges2D extends Program2D {
  process(_index, position, source, target, data) {
    this.items[position] = data.hidden || source.hidden || target.hidden ? null : { source, target, data };
  }
  render() {
    const ctx = this.begin(), r = this.renderer;
    const min = r.getSetting('minEdgeThickness');
    let color = null, wide = null;
    for (const it of this.items) {
      if (!it) continue;
      const a = r.framedGraphToViewport(it.source), b = r.framedGraphToViewport(it.target);
      // WebGL feathers a link's edges, so the same width there looks thinner than a solid line
      const w = Math.max(r.scaleSize(it.data.size), min) * 0.6;
      if (it.data.color !== color || w !== wide) {
        if (color !== null) ctx.stroke();
        color = it.data.color;
        wide = w;
        ctx.beginPath();
        ctx.strokeStyle = color;
        ctx.lineWidth = wide;
      }
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x, b.y);
    }
    if (color !== null) ctx.stroke();
  }
}

/* No class fields here: Sigma's constructor calls these methods before a field would be set. */
class CanvasSigma extends Sigma {
  constructor(graph, container, settings) {
    super(graph, container, {
      ...settings,
      nodeProgramClasses: { circle: Nodes2D },
      nodeHoverProgramClasses: { circle: Nodes2D },
      edgeProgramClasses: { line: Edges2D, arrow: Edges2D },
    });
  }
  createWebGLContext(id, options = {}) {
    const layer = new Layer2D(this.createCanvas(id, options).getContext('2d'));
    this.webGLContexts[id] = layer;
    return layer;
  }
  clear() {
    this.emit('beforeClear');
    for (const id in this.webGLContexts) this.webGLContexts[id].clear();
    for (const id of ['labels', 'hovers', 'edgeLabels']) this.canvasContexts[id].clearRect(0, 0, this.width, this.height);
    this.emit('afterClear');
    return this;
  }
  getNodeAtPosition({ x, y }) {
    for (const type in this.nodePrograms) {
      const item = this.itemIDsIndex[this.nodePrograms[type].at(x, y)];
      if (item && item.type === 'node') return item.id;
    }
    return null;
  }
  getEdgeAtPoint() { return null; }   // links are not clickable in our graphs
}

export function createRenderer(graph, container, settings) {
  if (hasWebGL()) {
    const before = new Set(container.childNodes);
    try { return new Sigma(graph, container, settings); } catch (e) {
      // It can still be refused between the question and the asking. Clear what Sigma left half made.
      console.warn('Library graph: WebGL failed, drawing without it', e);
      for (const el of [...container.childNodes]) if (!before.has(el)) el.remove();
    }
  }
  return new CanvasSigma(graph, container, settings);
}
