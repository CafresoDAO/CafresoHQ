/* The map: the office's brain, made of its notes. Every subject has a region,
   every note is a fold, and close up you read the note where it is.
   Shape: library_map_shape.js. Drawing: library_map_paint.js. Data: cos/kit_map.py. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLoad, api } from '../kernel/os.jsx';
import { Avatar, Button, IconButton, Empty, Hint, Label, Row, Grow, Spinner, Banner, ago } from '../design/ui.jsx';
import { Brain, AGES } from './library_map_paint.js';
import { ReadNote } from './library_notes.jsx';
import './library_map.css';

const DAY = 86400000;
const many = (n, one, more) => `${n.toLocaleString()} ${n === 1 ? one : (more || one + 's')}`;
const words = (t) => t.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(w => w.length > 1);
const dayOf = (ms) => new Date(ms).toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });

export function MapTab({ q, setQ, go, os, d }) {
  const load = useLoad('/cos/kit/map', { on: 'kit.remembered,kit.shared' });
  /* The same Library again is not a new picture: only what changed is drawn anew. */
  const [data, setData] = useState(null), mark = useRef('');
  const notes = data ? data.notes : [];
  const box = useRef(null), canvas = useRef(null), brain = useRef(null), faces = useRef({});
  const [pick, setPick] = useState(-1);
  const [hover, setHover] = useState(-1);
  const [subject, setSubject] = useState(-1);
  const [who, setWho] = useState('');
  const [hits, setHits] = useState(null);
  const [until, setUntil] = useState(Infinity);
  const [playing, setPlaying] = useState(false);
  const [whole, setWhole] = useState(true);
  const [fibres, setFibres] = useState(true);
  const [text, setText] = useState({});

  useEffect(() => {
    const d2 = load.data; if (!d2) return;
    const key = (n) => n.path + '|' + (n.fact || ''), now = JSON.stringify([d2.notes.map(n => [key(n), n.at, n.title, n.subject]), d2.links]);
    if (now === mark.current) return;
    mark.current = now;
    /* What is open stays open, also when its place in the list moved. */
    if (data) {
      setPick(p => p < 0 ? p : d2.notes.findIndex(n => key(n) === key(data.notes[p])));
      setSubject(s => s < 0 ? s : d2.subjects.findIndex(x => x.name === data.subjects[s].name));
    }
    setHits(null); setData(d2);
  }, [load.data]);                                     // eslint-disable-line react-hooks/exhaustive-deps

  /* ---- the picture ---- */
  const people = useMemo(() => {                       // where each coworker last wrote
    const last = new Map();
    notes.forEach((n, i) => { if (n.by && n.at <= until && (!last.has(n.by) || notes[last.get(n.by)].at < n.at)) last.set(n.by, i); });
    return [...last].map(([name, i]) => ({ name, i })).sort((a, b) => notes[b.i].at - notes[a.i].at).slice(0, 12);
  }, [data, until]);                                   // eslint-disable-line react-hooks/exhaustive-deps
  const place = useRef(() => {});
  place.current = (b) => {
    const taken = [];
    for (const p of people) {
      const el = faces.current[p.name], f = b.map && b.map.folds[p.i];
      if (!el || !f) continue;
      let [x, y] = b.to(f.x, f.y);
      const on = x > 0 && y > 0 && x < b.w && y < b.h;
      if (f.h * b.view.k > 30) { [x, y] = b.to(f.cx - f.w / 2, f.cy - f.h / 2); y -= 6; }        // out of the way of the words
      for (const l of b.labels || []) if (Math.abs(l[0] - x) < l[2] / 2 + 12 && Math.abs(l[1] - y) < l[3] / 2 + 12) y = l[1] - l[3] / 2 - 15;
      while (taken.some(t => Math.abs(t[0] - x) < 24 && Math.abs(t[1] - y) < 24)) x += 25;
      if (on) taken.push([x, y]);
      el.style.transform = `translate(${Math.round(x - 14)}px, ${Math.round(y - 14)}px)`; el.style.visibility = on ? 'visible' : 'hidden';
    }
    setWhole(b.isWhole());
  };
  const asked = useRef(new Set());
  const want = useCallback((paths) => {
    const fresh = paths.filter(p => !asked.current.has(p));
    if (!fresh.length) return;
    fresh.forEach(p => asked.current.add(p));
    api.post('/cos/kit/map/texts', { paths: fresh }).then(out => {
      if (!brain.current) return;
      fresh.forEach(p => brain.current.texts.set(p, out.texts[p] || ''));
      setText(t => ({ ...t, ...out.texts })); brain.current.draw();
    }, () => fresh.forEach(p => asked.current.delete(p)));
  }, []);
  const ready = !!data && notes.length > 0;
  useEffect(() => {
    if (!ready) return undefined;
    const b = brain.current = new Brain(canvas.current, { view: (x) => place.current(x), texts: want });
    window.__libraryMap = b;                           // the tests look at it
    /* As tall as what is left of the window, so the whole brain is in sight; never taller than its own shape. */
    let page = box.current.parentElement;
    while (page && !/auto|scroll/.test(getComputedStyle(page).overflowY)) page = page.parentElement;
    const size = new ResizeObserver(() => {
      const el = box.current, w = el.clientWidth, top = page ? el.getBoundingClientRect().top - page.getBoundingClientRect().top + page.scrollTop : 0;
      if (!w) return;
      const h = Math.round(Math.max(Math.min(320, w * 0.8), Math.min(w * 0.8, (page ? page.clientHeight : window.innerHeight) - top - 92)));
      el.style.height = h + 'px'; b.resize(w, h);
    });
    size.observe(box.current.parentElement); if (page) size.observe(page);
    const theme = new MutationObserver(() => b.map && b.colours());
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => { size.disconnect(); theme.disconnect(); b.stop(); brain.current = null; };
  }, [ready, want]);
  useEffect(() => {
    if (!ready || !brain.current) return;
    asked.current.clear(); setText({}); setHover(-1);
    brain.current.give(data);
    brain.current.set({ pick, hover: -1 });
    if (pick >= 0 && !notes[pick].fact) want([notes[pick].path]);
  }, [data, ready]);                                   // eslint-disable-line react-hooks/exhaustive-deps

  /* ---- what is lit ---- */
  useEffect(() => {
    const ask = q.trim();
    if (!ask) { setHits(null); return undefined; }
    let live = true;
    const t = setTimeout(() => api.get('/cos/kit/search?limit=100&q=' + encodeURIComponent(ask)).then(j => {
      if (!live) return;
      const at = new Map(), w = words(ask); notes.forEach((n, i) => { if (!n.fact) at.set(n.path, i); });
      const found = j.hits.map(h => at.get(h.path)).filter(i => i !== undefined);
      notes.forEach((n, i) => { if (n.fact && w.every(x => n.title.toLowerCase().includes(x))) found.unshift(i); });
      setHits([...new Set(found)]);
    }, () => { if (live) setHits([]); }), 160);
    return () => { live = false; clearTimeout(t); };
  }, [q, data]);                                       // eslint-disable-line react-hooks/exhaustive-deps
  const lit = useMemo(() => {
    if (!hits && !who && subject < 0) return null;
    const out = new Set(), only = hits ? new Set(hits) : null;
    notes.forEach((n, i) => { if ((!only || only.has(i)) && (!who || (who === 'you' ? n.you : n.by === who)) && (subject < 0 || n.subject === subject)) out.add(i); });
    return out;
  }, [hits, who, subject, data]);                      // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (brain.current) brain.current.set({ lit, until, fibres }); }, [lit, until, fibres, data, ready]);

  const choose = (i, near) => {
    const b = brain.current;
    setPick(i);
    if (!b) return;
    b.set({ pick: i });
    if (i >= 0) { b.fire(i); if (near !== false) b.flyNote(i); if (!notes[i].fact) want([notes[i].path]); }
  };
  const showSubject = (s) => { setSubject(s); choose(-1); if (brain.current) { if (s < 0) brain.current.flyWhole(); else brain.current.flySubject(s); } };
  const out = () => { if (pick >= 0) choose(-1); else if (subject >= 0) showSubject(-1); else if (q) setQ(''); else if (who) setWho(''); else if (brain.current) brain.current.flyWhole(); };

  /* ---- hands ---- */
  useEffect(() => {
    const el = canvas.current;
    if (!ready || !el) return undefined;
    const down = new Map();
    let moved = 0, gap = 0;
    const spot = (e) => { const r = el.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    const wheel = (e) => {
      const b = brain.current; if (!b) return;
      if (b.isWhole() && e.deltaY > 0 && !e.ctrlKey) return;                      // all the way out: the page scrolls
      e.preventDefault(); b.zoom(Math.exp(-Math.max(-120, Math.min(120, e.deltaY * (e.deltaMode ? 30 : 1))) * (e.ctrlKey ? 0.012 : 0.0028)), ...spot(e));
    };
    const start = (e) => { down.set(e.pointerId, spot(e)); moved = down.size > 1 ? 99 : 0; gap = 0; if (e.pointerType === 'mouse') el.setPointerCapture(e.pointerId); };
    const move = (e) => {
      const b = brain.current, p = spot(e), was = down.get(e.pointerId); if (!b) return;
      if (!was) { if (e.pointerType === 'mouse') { const i = b.noteAt(...p); if (i !== b.hover) { b.set({ hover: i }); setHover(i); el.style.cursor = i >= 0 ? 'pointer' : 'grab'; } } return; }
      down.set(e.pointerId, p);
      if (down.size === 2) {
        const [m, n] = [...down.values()], g = Math.hypot(m[0] - n[0], m[1] - n[1]);
        if (gap) b.zoom(g / gap, (m[0] + n[0]) / 2, (m[1] + n[1]) / 2);
        gap = g; moved = 99; return;
      }
      moved += Math.abs(p[0] - was[0]) + Math.abs(p[1] - was[1]);
      if (moved > 5 && !b.isWhole()) b.pan(p[0] - was[0], p[1] - was[1]);
    };
    const end = (e) => {
      const b = brain.current, had = down.delete(e.pointerId); gap = 0;
      if (!had || !b || e.type === 'pointercancel' || moved > 5) return;
      const i = b.noteAt(...spot(e));
      act.current(i);
    };
    const leave = () => { if (brain.current && !down.size) { brain.current.set({ hover: -1 }); setHover(-1); } };
    el.addEventListener('wheel', wheel, { passive: false });
    const list = [['pointerdown', start], ['pointermove', move], ['pointerup', end], ['pointercancel', end], ['pointerleave', leave]];
    list.forEach(([n, f]) => el.addEventListener(n, f));
    return () => { el.removeEventListener('wheel', wheel); list.forEach(([n, f]) => el.removeEventListener(n, f)); };
  }, [ready]);
  const act = useRef(() => {});
  act.current = (i) => {
    const b = brain.current;
    if (i < 0) { choose(-1); return; }
    const f = b.map.folds[i];
    /* Far away the folds are too small to hit on purpose: a press goes to the subject first. */
    if (b.isWhole() && f.r * b.view.k < 15 && !(lit && lit.has(i) && lit.size < 60)) showSubject(notes[i].subject);
    else choose(i);
  };
  const keys = (e) => {
    const b = brain.current, to = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!b) return;
    if (to) { e.preventDefault(); choose(b.beside(pick, ...to), !b.isWhole()); } else if (e.key === 'Enter' && pick >= 0) { e.preventDefault(); b.flyNote(pick); } else if (e.key === 'Escape') { e.stopPropagation(); if (!b.isWhole() && pick < 0 && subject < 0) b.flyWhole(); else out(); } else if (e.key === '+' || e.key === '=') b.zoom(1.4); else if (e.key === '-') b.zoom(1 / 1.4);
  };

  /* ---- time ---- */
  const days = useMemo(() => { if (!notes.length) return null; let a = Infinity; for (const n of notes) a = Math.min(a, n.at); return { from: a, count: Math.max(1, Math.ceil((Date.now() - a) / DAY)) }; }, [data]);   // eslint-disable-line react-hooks/exhaustive-deps
  const at = until === Infinity && days ? days.count : days ? Math.max(0, Math.round((until - days.from) / DAY)) : 0;
  const setDay = (n) => setUntil(!days || n >= days.count ? Infinity : days.from + n * DAY);
  useEffect(() => {
    if (!playing || !days) return undefined;
    const steps = Math.min(60, days.count + 1);
    let k = 0;
    const t = setInterval(() => { k += 1; setDay(Math.round(k / steps * days.count)); if (k >= steps) setPlaying(false); }, 110);
    return () => clearInterval(t);
  }, [playing]);                                       // eslint-disable-line react-hooks/exhaustive-deps

  if (load.error && !data) return <Banner tone="bad" action={<Button small onClick={load.reload}>Try again</Button>}>{load.error}</Banner>;
  if (!data) return <Row gap={2}><Spinner /><Hint>Reading the Library…</Hint></Row>;
  if (!ready) {
    return <Empty title="The map grows as your office learns">{data.elsewhere ? 'Your Library is kept somewhere this map cannot read yet.'
      : 'Every note a coworker writes becomes a fold here, sorted into subjects. Give someone a job, or write the first note yourself under What they know.'}</Empty>;
  }
  const n = pick >= 0 ? notes[pick] : null, over = hover >= 0 && hover !== pick ? notes[hover] : null;
  const list = lit ? (hits ? hits.filter(i => lit.has(i)) : [...lit].sort((a, b) => notes[b].at - notes[a].at)).filter(i => notes[i].at <= until) : [];
  return (
    <div className="library-map">
      <div className="library-map-stage">
        <div className="library-map-box" ref={box}>
          <canvas ref={canvas} tabIndex={0} role="application" onKeyDown={keys} style={{ touchAction: whole ? 'pan-y' : 'none' }}
                  aria-label={`A map of ${many(data.total, 'note')} in ${many(data.subjects.length, 'subject')}. Arrow keys move from note to note, Enter opens one, plus and minus zoom, Escape goes back out.`} />
          {people.map(p => (
            <button key={p.name} type="button" className="library-map-face" ref={el => { faces.current[p.name] = el; }} onClick={() => choose(p.i)}
                    aria-label={`${p.name} last wrote ${notes[p.i].title}, ${ago(notes[p.i].at)}`} title={`${p.name} wrote this ${ago(notes[p.i].at)}`}><Avatar name={p.name} size={24} /></button>
          ))}
          <div className="library-map-zoom">
            <IconButton label="Closer" kind="" icon={<b>+</b>} onClick={() => brain.current.zoom(1.6)} />
            <IconButton label="Further away" kind="" icon={<b>−</b>} disabled={whole} onClick={() => brain.current.zoom(1 / 1.6)} />
            {!whole ? <Button small onClick={() => showSubject(-1)}>See all of it</Button> : null}
          </div>
          {over ? <div className="library-map-tip" aria-hidden="true"><b>{over.title}</b><span>{data.subjects[over.subject].name}, {over.you ? 'you' : over.by || over.where}, {ago(over.at)}</span></div> : null}
        </div>
        <div className="library-map-foot">
          <Button small onClick={() => { if (!playing) { choose(-1); setDay(0); } setPlaying(!playing); }}>{playing ? 'Stop' : 'Watch it grow'}</Button>
          <input type="range" min={0} max={days.count} value={at} onChange={e => { setPlaying(false); setDay(+e.target.value); }} aria-label="The Library as it was on a day"
                 aria-valuetext={until === Infinity ? 'Now' : dayOf(until)} />
          <span className="library-map-day">{until === Infinity ? 'Now' : dayOf(until)}</span>
        </div>
        <div className="library-map-key">
          {AGES.map(([name], i) => <span key={name}><i data-age={i} />{name === 'Older' ? 'Older' : name}</span>)}
          <button type="button" className="library-link" aria-pressed={fibres} onClick={() => setFibres(!fibres)}>{fibres ? 'Hide the links' : 'Show the links'}</button>
        </div>
      </div>
      <aside className="library-map-side" aria-label="What is on the map">
        <div className="library-sr" role="status">{n ? n.title : ''}</div>
        {n ? <NoteCard n={n} i={pick} data={data} text={text[n.path]} choose={choose} go={go} os={os} next={brain.current ? brain.current.next[pick] : []} onBack={() => choose(-1)} />
          : lit ? <>
            <Row gap={2}><Grow><div className="library-name">{hits ? 'Found' : subject >= 0 ? data.subjects[subject].name : who === 'you' ? 'You wrote' : who + ' wrote'}</div>
              <Hint>{many(list.length, 'note')}{subject >= 0 && (hits || who) ? ' in ' + data.subjects[subject].name : ''}{hits && hits.length >= 100 ? ', the closest ones' : ''}</Hint></Grow>
              <Button small onClick={() => { setQ(''); setWho(''); showSubject(-1); }}>Show all</Button></Row>
            <NoteList list={list} notes={notes} choose={choose} empty={hits ? 'Nothing on the map says that. Try fewer words.' : 'Nothing here yet.'} />
          </> : <Overview data={data} until={until} onSubject={showSubject} />}
        {!n && data.notes.some(x => x.by || x.you) ? <Writers notes={notes} who={who} setWho={(w) => { setWho(w); }} /> : null}
      </aside>
    </div>
  );
}

function Overview({ data, until, onSubject }) {
  const rows = useMemo(() => {
    const now = until === Infinity ? Date.now() : until, out = data.subjects.map((s, i) => ({ ...s, i, count: 0, fresh: 0 }));
    for (const n of data.notes) if (n.at <= until) { const r = out[n.subject]; r.count += 1; if (now - n.at < 7 * DAY) r.fresh += 1; }
    return out.filter(r => r.count);
  }, [data, until]);
  const total = rows.reduce((a, r) => a + r.count, 0), fresh = rows.reduce((a, r) => a + r.fresh, 0);
  return (
    <>
      <div><div className="library-name">{many(total, 'note')}</div>
        <Hint>{fresh ? `${fresh.toLocaleString()} written ${until === Infinity ? 'this' : 'that'} week.` : 'Nothing new this week.'} Press a region to go in, then a fold to read it.{data.total > data.notes.length ? ` The map shows the newest ${data.notes.length.toLocaleString()} of ${data.total.toLocaleString()}.` : ''}</Hint></div>
      <div className="library-map-subjects">{rows.map(r => (
        <button key={r.i} type="button" onClick={() => onSubject(r.i)}><span>{r.name}</span><small>{r.fresh ? <b>{r.fresh} new</b> : null}{r.count.toLocaleString()}</small></button>
      ))}</div>
    </>
  );
}

function Writers({ notes, who, setWho }) {
  const all = useMemo(() => { const c = new Map(); notes.forEach(n => { const w = n.you ? 'you' : n.by; if (w) c.set(w, (c.get(w) || 0) + 1); }); return [...c].sort((a, b) => b[1] - a[1]); }, [notes]);
  return (
    <section><Label>Who wrote it</Label>
      <div className="library-chips">{all.map(([w, count]) => (
        <button key={w} type="button" className={'library-map-who' + (w === 'you' ? ' plain' : '')} aria-pressed={who === w} onClick={() => setWho(who === w ? '' : w)}>
          {w === 'you' ? null : <Avatar name={w} size={22} />}{w === 'you' ? 'You' : w} <small>{count.toLocaleString()}</small></button>
      ))}</div></section>
  );
}

function NoteList({ list, notes, choose, empty }) {
  const [show, setShow] = useState(40);
  useEffect(() => setShow(40), [list.length]);
  if (!list.length) return <Hint>{empty}</Hint>;
  return (
    <div className="library-map-list">
      {list.slice(0, show).map(i => <button key={i} type="button" onClick={() => choose(i)}><span>{notes[i].title}</span><small>{[notes[i].you ? 'You' : notes[i].by, ago(notes[i].at)].filter(Boolean).join(', ')}</small></button>)}
      {list.length > show ? <Button small onClick={() => setShow(show + 80)}>Show more</Button> : null}
    </div>
  );
}

function NoteCard({ n, data, text, choose, go, os, next, onBack }) {
  const open = () => { const o = n.open; if (o.tab === 'memory') go({ tab: 'memory', who: o.who, note: o.note }); else os.open('classic', 'library/' + n.path); };
  const follow = (title) => {
    const t = title.toLowerCase().replace(/\.md$/, ''), last = t.split('/').pop();
    const i = next.find(j => { const m = data.notes[j]; return m.title.toLowerCase() === last || m.path.toLowerCase().replace(/\.[a-z]+$/, '').endsWith(t.replace(/[^\p{L}\p{N}/]+/gu, '-')) || m.path.toLowerCase().replace(/\.[a-z]+$/, '').split('/').pop() === last; });
    if (i !== undefined) choose(i);
  };
  return (
    <>
      <Row gap={2}><Button small onClick={onBack}>Back</Button><Grow /><Button small kind="primary" onClick={open}>{n.fact ? 'Change it' : 'Open and change'}</Button></Row>
      <Row gap={2}>{n.by ? <Avatar name={n.by} size={30} /> : null}<Grow>
        {n.fact ? null : <div className="library-name">{n.title}</div>}
        <Hint>{[n.you ? 'You' : n.by, ago(n.at), n.where].filter(Boolean).join(', ')}</Hint></Grow></Row>
      {n.fact ? <p className="library-map-fact">{n.title}</p> : text === undefined ? <Row gap={2}><Spinner /><Hint>Opening it…</Hint></Row> : text.trim() ? <ReadNote text={text} title={n.title} onLink={follow} /> : <Hint>There is nothing in this note yet.</Hint>}
      {next.length ? <section><Label>Linked with</Label>
        <div className="library-map-list">{next.slice(0, 30).map(j => <button key={j} type="button" onClick={() => choose(j)}><span>{data.notes[j].title}</span><small>{data.subjects[data.notes[j].subject].name}</small></button>)}</div></section> : null}
    </>
  );
}
