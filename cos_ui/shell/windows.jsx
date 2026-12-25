/* Windows: where each open app sits on the desk, which one is in front, and
   how a person moves them. Drag by the title bar, resize from any edge, push
   against an edge or a corner to snap, double-click the bar to fill the desk.
   Every app remembers its own size and place on this computer. */
import { Component, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { appById, placeWith } from '../kernel/apps.js';
import { Button, Grow } from '../design/ui.jsx';
import { stored, store } from './store.js';
import { PlaceTabs } from './dock.jsx';
import { MinIcon, MaxIcon, RestoreIcon, CloseIcon, LetterIcon } from './icons.jsx';

/* A snapped window is a part of the desk: [left, top, width, height] as fractions. */
export const SNAPS = {
  left: [0, 0, .5, 1], right: [.5, 0, .5, 1], max: [0, 0, 1, 1],
  tl: [0, 0, .5, .5], tr: [.5, 0, .5, .5], bl: [0, .5, .5, .5], br: [.5, .5, .5, .5],
};
const GAP = 8, MIN_W = 340, MIN_H = 240, EDGE = 14;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const isMax = (w) => !!w.snap && w.snap[2] === 1 && w.snap[3] === 1;

/* n windows side by side: the first gets the best place. */
export function tileLayout(n) {
  if (n <= 1) return [SNAPS.max];
  if (n === 2) return [SNAPS.left, SNAPS.right];
  if (n === 3) return [SNAPS.left, SNAPS.tr, SNAPS.br];
  if (n === 4) return [SNAPS.tl, SNAPS.tr, SNAPS.bl, SNAPS.br];
  const cols = Math.ceil(Math.sqrt(n)), rows = Math.ceil(n / cols), out = [];
  for (let i = 0; i < n; i++) {
    const r = Math.floor(i / cols), inRow = r === rows - 1 ? n - cols * (rows - 1) : cols;
    out.push([(i % cols) / inRow, r / rows, 1 / inRow, 1 / rows]);
  }
  return out;
}

function firstPlace(win, desk) {
  const app = appById(win.id) || {};
  const size = app.size || { w: 920, h: 640 };
  const w = Math.min(size.w, desk.w - GAP * 2), h = Math.min(size.h, desk.h - GAP * 2);
  const step = ((win.n || 0) % 5) * 28;
  return { x: Math.round((desk.w - w) / 2 + step - 28), y: Math.round(Math.max(GAP, (desk.h - h) * .4) + step), w, h };
}

/* Where a window is drawn, in pixels on the desk. */
export function geometry(win, desk) {
  if (win.snap) {
    const [fx, fy, fw, fh] = win.snap;
    if (fw === 1 && fh === 1) return { x: 0, y: 0, w: desk.w, h: desk.h };
    const l = fx < .001 ? GAP : GAP / 2, t = fy < .001 ? GAP : GAP / 2;
    const r = fx + fw > .999 ? GAP : GAP / 2, b = fy + fh > .999 ? GAP : GAP / 2;
    return { x: Math.round(fx * desk.w + l), y: Math.round(fy * desk.h + t), w: Math.round(fw * desk.w - l - r), h: Math.round(fh * desk.h - t - b) };
  }
  const r = win.rect || firstPlace(win, desk);
  const w = clamp(r.w, Math.min(MIN_W, desk.w), desk.w), h = clamp(r.h, Math.min(MIN_H, desk.h), desk.h);
  return { x: clamp(r.x, 96 - w, desk.w - 96), y: clamp(r.y, 0, Math.max(0, desk.h - 44)), w, h };
}

function zoneAt(x, y, desk) {
  if (x < EDGE) return y < desk.h * .25 ? 'tl' : y > desk.h * .75 ? 'bl' : 'left';
  if (x > desk.w - EDGE) return y < desk.h * .25 ? 'tr' : y > desk.h * .75 ? 'br' : 'right';
  if (y < 6) return 'max';
  return null;
}

const fromHash = () => {
  const [app, ...rest] = decodeURIComponent(window.location.hash.slice(1)).split('/');
  return { app, params: rest.join('/') };
};
let opened = 0;
const fresh = (id, params) => {
  const mem = stored('win.' + id, {});
  return { id, params: String(params || ''), min: false, rect: mem.rect || null, snap: mem.snap || null, n: opened++ };
};

/* The window manager. `wins` is in focus order, the front window last. */
export function useWindows() {
  const [wins, setWins] = useState(() => {
    const list = stored('open', []).filter(w => w && w.id !== 'home' && appById(w.id)).map(w => ({ ...fresh(w.id, w.params), min: !!w.min }));
    const h = fromHash();
    if (h.app === 'home') return list.map(w => ({ ...w, min: true }));
    if (h.app && appById(h.app)) return list.filter(w => w.id !== h.app).concat([fresh(h.app, h.params)]);
    return list;
  });
  useEffect(() => {
    store('open', wins.map(w => ({ id: w.id, params: w.params, min: w.min })));
    for (const w of wins) if (w.rect || w.snap) store('win.' + w.id, { rect: w.rect, snap: w.snap });
  }, [wins]);

  const open = useCallback((id, params = '') => {
    if (!appById(id)) return;
    setWins(ws => {
      if (id === 'home') return ws.some(w => !w.min) ? ws.map(w => ({ ...w, min: true })) : ws;
      const old = ws.find(w => w.id === id);
      return ws.filter(w => w.id !== id).concat([old ? { ...old, params: String(params || ''), min: false } : fresh(id, params)]);
    });
  }, []);
  /* Another tab of the same place: the same window, showing the other app. */
  const turn = useCallback((from, to, rect) => setWins(ws => {
    const old = ws.find(w => w.id === from), had = ws.find(w => w.id === to);
    if (!old || !appById(to)) return ws;
    return ws.filter(w => w !== old && w !== had).concat([{ ...fresh(to, had ? had.params : ''), rect: rect || old.rect, snap: old.snap }]);
  }), []);
  const focus = useCallback((id) => setWins(ws => {
    const old = ws.find(w => w.id === id);
    if (!old || (ws[ws.length - 1] === old && !old.min)) return ws;
    return ws.filter(w => w !== old).concat([{ ...old, min: false }]);
  }), []);
  const close = useCallback((id) => setWins(ws => ws.filter(w => w.id !== id)), []);
  const minimise = useCallback((id) => setWins(ws => {
    const old = ws.find(w => w.id === id);
    return old ? [{ ...old, min: true }].concat(ws.filter(w => w !== old)) : ws;
  }), []);
  const change = useCallback((id, patch) => setWins(ws => ws.map(w => (w.id === id ? { ...w, ...patch } : w))), []);
  const snap = useCallback((id, where) => change(id, { snap: typeof where === 'string' ? SNAPS[where] : where || null }), [change]);
  const toggleMax = useCallback((id) => setWins(ws => ws.map(w => (w.id === id ? { ...w, snap: isMax(w) ? null : SNAPS.max } : w))), []);
  /* Put windows side by side. With names, exactly those apps (opened if they
     were shut) and the rest step aside; without, everything that is showing. */
  const tile = useCallback((ids) => setWins(ws => {
    let next = ws;
    let show;
    if (ids && ids.length) {
      const want = ids.filter(id => id !== 'home' && appById(id));
      const keep = want.map(id => next.find(w => w.id === id) || fresh(id, ''));
      next = next.filter(w => !want.includes(w.id)).map(w => ({ ...w, min: true })).concat(keep.slice().reverse());
      show = want;
    } else {
      if (!next.some(w => !w.min)) next = next.map(w => ({ ...w, min: false }));
      show = next.filter(w => !w.min).map(w => w.id).reverse();
    }
    const places = tileLayout(show.length);
    return next.map(w => (show.includes(w.id) ? { ...w, min: false, snap: places[show.indexOf(w.id)] } : w));
  }), []);

  const showing = wins.filter(w => !w.min);
  const front = showing.length ? showing[showing.length - 1] : null;

  useEffect(() => {
    const want = '#' + (front ? front.id + (front.params ? '/' + front.params : '') : 'home');
    if (window.location.hash !== want) window.history.replaceState(null, '', want);
  }, [front && front.id, front && front.params]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const fn = () => { const h = fromHash(); if (h.app) open(h.app, h.params); };
    window.addEventListener('hashchange', fn);
    return () => window.removeEventListener('hashchange', fn);
  }, [open]);

  return { wins, front, open, turn, focus, close, minimise, change, snap, toggleMax, tile, isMax };
}

/* The desk: Home lies on it, windows float above. */
export function Desk({ wm, os, phone }) {
  const ref = useRef(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [ghost, setGhost] = useState(null);
  useLayoutEffect(() => {
    const el = ref.current;
    const measure = () => setSize(s => (s.w === el.clientWidth && s.h === el.clientHeight ? s : { w: el.clientWidth, h: el.clientHeight }));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  /* A press inside a page shown in a window (the old office) never reaches
     us, so notice the page taking the keyboard instead. */
  useEffect(() => {
    const fn = () => setTimeout(() => {
      const a = document.activeElement;
      const w = a && a.tagName === 'IFRAME' ? a.closest('[data-win]') : null;
      if (w) wm.focus(w.dataset.win);
    }, 0);
    window.addEventListener('blur', fn);
    return () => window.removeEventListener('blur', fn);
  }, [wm.focus]);

  const home = appById('home');
  const Home = home && home.component;
  const covered = !!wm.front && (phone || isMax(wm.front));
  return (
    <main className="sh-desk" ref={ref}>
      <div className="sh-home" hidden={phone && covered} {...(covered ? { inert: '' } : {})}>
        {Home ? <Boundary name="Home"><Home params="" os={os} /></Boundary> : null}
      </div>
      {size.w ? wm.wins.map((w, i) => (
        <Window key={w.id} win={w} wm={wm} os={os} desk={size} deskEl={ref} phone={phone} front={w === wm.front} z={i + 1} setGhost={setGhost} />
      )) : null}
      {ghost && !phone ? <div className="sh-ghost" style={box(geometry({ snap: SNAPS[ghost] }, size))} /> : null}
    </main>
  );
}
const box = (g) => ({ left: g.x, top: g.y, width: g.w, height: g.h });

const HANDLES = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];

function Window({ win, wm, os, desk, deskEl, phone, front, z, setGhost }) {
  const app = appById(win.id);
  const el = useRef(null);
  const g = geometry(win, desk);
  const max = isMax(win);

  useEffect(() => {
    if (!front || !el.current) return;
    const a = document.activeElement;
    if (a && (el.current.contains(a) || a.closest('.sh-bar, .sh-tray, .sh-launch, .sh-more, .c-sheet'))) return;
    el.current.focus({ preventScroll: true });
  }, [front]);

  /* Dragging and resizing write to the element directly and tell React once,
     at the end: the app inside is never redrawn while it moves. */
  const track = (e, onMove, onEnd) => {
    const node = el.current, deskNode = deskEl.current;
    const before = { left: node.style.left, top: node.style.top, width: node.style.width, height: node.style.height };
    const cls = node.className;
    const o = deskNode.getBoundingClientRect();
    let moved = false;
    const move = (ev) => {
      if (!moved && Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 4) return;
      if (!moved) { moved = true; deskNode.classList.add('moving'); }
      onMove(ev, o, node);
    };
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      deskNode.classList.remove('moving');
      if (!moved) return;
      /* A window dragged by one of its tabs must not turn to that tab on letting go. */
      const eat = (ev) => { ev.stopPropagation(); ev.preventDefault(); };
      window.addEventListener('click', eat, { capture: true, once: true });
      setTimeout(() => window.removeEventListener('click', eat, { capture: true }), 0);
      Object.assign(node.style, before);
      node.className = cls;
      onEnd();
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  };

  const startDrag = (e) => {
    if (phone || e.button !== 0 || (e.target.closest('button') && !e.target.closest('.sh-place'))) return;
    let cur = g, zone = null, base = null;
    track(e, (ev, o, node) => {
      if (!base) {
        base = g;
        if (win.snap) {           // pulling a snapped window off its edge gives it back its own size
          const f = geometry({ ...win, snap: null }, desk);
          const part = (e.clientX - o.left - g.x) / g.w;
          base = { x: e.clientX - o.left - f.w * part, y: g.y, w: f.w, h: f.h };
          node.style.width = f.w + 'px'; node.style.height = f.h + 'px';
          node.classList.remove('max');
        }
      }
      cur = { ...base, x: Math.round(base.x + ev.clientX - e.clientX), y: Math.round(clamp(base.y + ev.clientY - e.clientY, 0, desk.h - 44)) };
      node.style.left = cur.x + 'px'; node.style.top = cur.y + 'px';
      const zn = zoneAt(ev.clientX - o.left, ev.clientY - o.top, desk);
      if (zn !== zone) { zone = zn; setGhost(zn); }
    }, () => {
      setGhost(null);
      wm.change(win.id, zone ? { snap: SNAPS[zone] } : { snap: null, rect: cur });
    });
  };
  const startResize = (dir) => (e) => {
    if (e.button !== 0) return;
    e.preventDefault(); e.stopPropagation();
    let cur = g;
    track(e, (ev, o, node) => {
      const dx = ev.clientX - e.clientX, dy = ev.clientY - e.clientY;
      let { x, y, w, h } = g;
      if (dir.includes('e')) w = clamp(g.w + dx, MIN_W, desk.w - g.x);
      if (dir.includes('s')) h = clamp(g.h + dy, MIN_H, desk.h - g.y);
      if (dir.includes('w')) { w = clamp(g.w - dx, MIN_W, g.x + g.w); x = g.x + g.w - w; }
      if (dir.includes('n')) { h = clamp(g.h - dy, MIN_H, g.y + g.h); y = g.y + g.h - h; }
      cur = { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h) };
      Object.assign(node.style, { left: cur.x + 'px', top: cur.y + 'px', width: cur.w + 'px', height: cur.h + 'px' });
      node.classList.remove('max');
    }, () => wm.change(win.id, { snap: null, rect: cur }));
  };

  if (!app) return null;
  const App = app.component;
  const Icon = app.icon;
  const place = placeWith(win.id);
  const tabs = place && place.apps.length > 1 ? <PlaceTabs id={win.id} wm={wm} os={os} rect={phone || win.snap ? null : g} /> : null;
  return (
    <section ref={el} data-win={win.id} tabIndex={-1} aria-label={app.name} hidden={win.min || (phone && !front)}
             className={'sh-win' + (front ? ' front' : '') + (max ? ' max' : '') + (win.snap ? ' snapped' : '')}
             style={phone ? undefined : { ...box(g), zIndex: z }}
             onPointerDownCapture={() => { if (!front) wm.focus(win.id); }}>
      {phone ? null : (
        <header className="sh-win-bar" onPointerDown={startDrag} onDoubleClick={(e) => { if (!e.target.closest('button') || e.target.closest('.sh-place')) wm.toggleMax(win.id); }}>
          <span className="sh-win-ico">{Icon ? <Icon /> : <LetterIcon name={app.name} />}</span>
          {tabs || <strong>{app.name}</strong>}
          <Grow />
          <button aria-label={'Put ' + app.name + ' away in the dock'} title="Put away" onClick={() => wm.minimise(win.id)}><MinIcon /></button>
          <button aria-label={max ? 'Make ' + app.name + ' smaller' : 'Fill the desk with ' + app.name} title={max ? 'Smaller' : 'Fill the desk'} onClick={() => wm.toggleMax(win.id)}>{max ? <RestoreIcon /> : <MaxIcon />}</button>
          <button className="shut" aria-label={'Close ' + app.name} title="Close" onClick={() => wm.close(win.id)}><CloseIcon /></button>
        </header>
      )}
      {phone ? tabs : null}
      <div className="sh-win-body"><Boundary name={app.name}><App params={win.params} os={os} /></Boundary></div>
      {phone || max ? null : HANDLES.map(d => <i key={d} className={'sh-grip ' + d} onPointerDown={startResize(d)} />)}
    </section>
  );
}

/* One app breaking never takes the desktop with it. */
export class Boundary extends Component {
  constructor(p) { super(p); this.state = { broke: false }; }
  static getDerivedStateFromError() { return { broke: true }; }
  render() {
    return this.state.broke
      ? <div className="c-empty"><h3>{this.props.name} hit a problem</h3><p>The rest of the office is fine.</p><Button onClick={() => this.setState({ broke: false })}>Open it again</Button></div>
      : this.props.children;
  }
}
