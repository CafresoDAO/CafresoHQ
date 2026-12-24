/* The HQ desktop: top bar, windows, dock, command bar, notifications, doors.
   Owned by the shell piece. Apps reach it only through `os` (kernel/os.jsx). */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { OSContext, useMedia, api } from '../kernel/os.jsx';
import { allApps, dockApps, appById, onAppsChanged } from '../kernel/apps.js';
import { Button, Avatar, Pill, Stack, Row, Grow, Hint, ago } from '../design/ui.jsx';
import './shell.css';

const stored = (k, d) => { try { const v = localStorage.getItem('cos.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } };
const store = (k, v) => { try { localStorage.setItem('cos.' + k, JSON.stringify(v)); } catch { /* private window */ } };
const fromHash = () => { const [app, ...rest] = decodeURIComponent(window.location.hash.slice(1)).split('/'); return { app, params: rest.join('/') }; };

export function Shell() {
  const phone = useMedia('(max-width: 720px)');
  const [, setTick] = useState(0);
  useEffect(() => onAppsChanged(() => setTick(t => t + 1)), []);

  const [theme, setThemeState] = useState(() => stored('theme', 'auto'));
  const dark = useMedia('(prefers-color-scheme: dark)');
  useEffect(() => { document.documentElement.dataset.theme = theme === 'auto' ? (dark ? 'dark' : 'light') : theme; }, [theme, dark]);
  const setTheme = useCallback((t) => { setThemeState(t); store('theme', t); }, []);

  const [events, setEvents] = useState([]);
  const [notes, setNotes] = useState([]);
  const [toasts, setToasts] = useState([]);
  const [doors, setDoors] = useState([]);
  const [about, setAbout] = useState({ version: '', pieces: [], problems: {} });
  const [wins, setWins] = useState(() => { const h = fromHash(); return [{ id: 'home', params: '' }].concat(h.app && h.app !== 'home' ? [{ id: h.app, params: h.params }] : []); });
  const [bar, setBar] = useState(false);
  const [tray, setTray] = useState(false);

  const notify = useCallback((n) => {
    const note = { id: Math.random().toString(36).slice(2), at: Date.now(), tone: '', ...n };
    if (!n.quiet) setNotes(ns => [note, ...ns].slice(0, 100));
    setToasts(ts => [...ts, note]);
    setTimeout(() => setToasts(ts => ts.filter(t => t.id !== note.id)), n.tone === 'bad' ? 8000 : 4000);
  }, []);
  const loadDoors = useCallback(() => api.get('/cos/doors').then(j => setDoors(j.waiting || []), () => {}), []);
  useEffect(() => {
    api.get('/cos/about').then(setAbout, () => {});
    loadDoors();
    return api.follow((ev, old) => {
      setEvents(es => (es.length >= 500 ? es.slice(-400) : es).concat(ev));
      if (ev.kind.startsWith('door.')) loadDoors();
      if (!old && ev.data && ev.data.notify) notify({ title: ev.text, app: ev.data.app, tone: ev.data.tone || '' });
    });
  }, [loadDoors, notify]);

  const open = useCallback((id, params = '') => {
    if (!appById(id)) return;
    setWins(ws => ws.filter(w => w.id !== id).concat([{ id, params: String(params || '') }]));
    setBar(false); setTray(false);
  }, []);
  const close = useCallback((id) => setWins(ws => ws.length > 1 ? ws.filter(w => w.id !== id) : ws), []);
  const top = wins[wins.length - 1];
  useEffect(() => { const want = '#' + top.id + (top.params ? '/' + top.params : ''); if (window.location.hash !== want) window.history.replaceState(null, '', want); }, [top]);
  useEffect(() => {
    const fn = () => { const h = fromHash(); if (h.app) open(h.app, h.params); };
    window.addEventListener('hashchange', fn);
    return () => window.removeEventListener('hashchange', fn);
  }, [open]);
  useEffect(() => {
    const fn = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setBar(b => !b); }
      if (e.key === 'Escape') { setBar(false); setTray(false); }
    };
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, []);

  const answer = useCallback(async (door, allow) => {
    try { await api.answerDoor(door, allow); setDoors(ds => ds.filter(d => d.id !== door.id)); }
    catch (e) { notify({ title: 'That did not work', text: e.message, tone: 'bad' }); }
  }, [notify]);

  const os = useMemo(() => ({
    open, close, notify, events, doors, answer, about, phone, theme, setTheme, demo: api.DEMO,
    has: (piece) => (about.pieces || []).includes(piece),
    openBar: () => setBar(true),
  }), [open, close, notify, events, doors, answer, about, phone, theme, setTheme]);

  return (
    <OSContext.Provider value={os}>
      <div className={'sh' + (phone ? ' phone' : '')}>
        <header className="sh-top">
          <button className="sh-brand" onClick={() => open('home')} aria-label="Home">CafresoHQ</button>
          <button className="sh-search" onClick={() => setBar(true)}>Ask or search<kbd>{navigator.platform.includes('Mac') ? '⌘K' : 'Ctrl K'}</kbd></button>
          <Grow />
          {api.DEMO ? <Pill tone="accent">Preview</Pill> : null}
          <button className="sh-bell" onClick={() => setTray(t => !t)} aria-label={doors.length ? `${doors.length} waiting for your yes` : 'Notifications'}>
            <BellIcon />{doors.length ? <b>{doors.length}</b> : null}
          </button>
        </header>
        <main className="sh-desk">
          {(phone ? [top] : wins).map((w, i) => <Window key={w.id} win={w} os={os} front={w === top} depth={i} only={phone || wins.length === 1} />)}
        </main>
        <nav className="sh-dock" aria-label="Apps">
          {dockApps().map(a => {
            const Icon = a.icon || DotIcon;
            const n = a.badge ? a.badge(os) : 0;
            return (
              <button key={a.id} className={'sh-app' + (top.id === a.id ? ' on' : '') + (wins.some(w => w.id === a.id) ? ' open' : '')} onClick={() => open(a.id)} title={a.name}>
                <Icon /><span>{a.name}</span>{n ? <b>{n}</b> : null}
              </button>
            );
          })}
        </nav>
        {tray ? <Tray os={os} notes={notes} onClose={() => setTray(false)} /> : null}
        {bar ? <CommandBar os={os} onClose={() => setBar(false)} /> : null}
        <div className="sh-toasts" aria-live="polite">
          {toasts.map(t => <div key={t.id} className={'sh-toast ' + t.tone} onClick={() => t.app && open(t.app)}><strong>{t.title}</strong>{t.text ? <span>{t.text}</span> : null}</div>)}
        </div>
      </div>
    </OSContext.Provider>
  );
}

function Window({ win, os, front, depth, only }) {
  const app = appById(win.id);
  if (!app) return null;
  const App = app.component;
  const style = only ? undefined : { zIndex: 10 + depth, inset: `${12 + depth * 14}px ${12 + (3 - Math.min(depth, 3)) * 14}px 12px ${12 + depth * 22}px` };
  return (
    <section className={'sh-win' + (front ? ' front' : '') + (only ? ' only' : '')} style={style} aria-label={app.name}
             onMouseDown={() => { if (!front) os.open(win.id, win.params); }}>
      {win.id === 'home' && only ? null : (
        <div className="sh-win-bar"><strong>{app.name}</strong><Grow />{win.id !== 'home' ? <button aria-label={'Close ' + app.name} onClick={(e) => { e.stopPropagation(); os.close(win.id); }}>✕</button> : null}</div>
      )}
      <div className="sh-win-body"><Boundary name={app.name}><App params={win.params} os={os} /></Boundary></div>
    </section>
  );
}

import { Component } from 'react';
class Boundary extends Component {
  constructor(p) { super(p); this.state = { broke: false }; }
  static getDerivedStateFromError() { return { broke: true }; }
  render() {
    return this.state.broke
      ? <div className="c-empty"><h3>{this.props.name} hit a problem</h3><p>The rest of the office is fine.</p><Button onClick={() => this.setState({ broke: false })}>Open it again</Button></div>
      : this.props.children;
  }
}

/* A card that asks for the person's yes. The same card everywhere. */
export function DoorCard({ door, os }) {
  const [busy, setBusy] = useState(false);
  const go = async (allow) => { setBusy(true); await os.answer(door, allow); setBusy(false); };
  const what = { keep: 'Keep changes', publish: 'Put online', send: 'Send', spend: 'Spend', install: 'Change this computer', reach: 'Use the internet', share: 'Share', takeover: 'Take over' }[door.kind] || 'Asks';
  return (
    <div className="sh-door">
      <Row gap={2}><Avatar name={door.coworker} size={28} /><Grow><strong>{door.coworker || 'A coworker'}</strong> <span className="c-hint">asks · {ago(door.at * 1000)}</span></Grow><Pill tone="asks">{what}</Pill></Row>
      <div className="sh-door-title">{door.title}</div>
      {door.amount != null ? <div className="sh-door-amount">{door.amount} {door.currency}</div> : null}
      {door.detail ? <p className="sh-door-detail">{door.detail}</p> : null}
      {door.target ? <Hint>To: {door.target}</Hint> : null}
      <Row gap={2} style={{ justifyContent: 'flex-end' }}>
        {door.room ? <Button small kind="ghost" onClick={() => os.open('rooms', door.room)}>Look first</Button> : null}
        <Button small disabled={busy} onClick={() => go(false)}>No</Button>
        <Button small kind="primary" disabled={busy} onClick={() => go(true)}>Yes</Button>
      </Row>
    </div>
  );
}

function Tray({ os, notes, onClose }) {
  return (
    <aside className="sh-tray" aria-label="Notifications">
      <Row><strong className="c-grow">Needs you</strong><Button small kind="ghost" onClick={onClose}>Close</Button></Row>
      {os.doors.length ? os.doors.map(d => <DoorCard key={d.id} door={d} os={os} />) : <Hint>Nothing is waiting for your yes.</Hint>}
      <strong>Lately</strong>
      <Stack gap={2}>
        {notes.length ? notes.slice(0, 30).map(n => <div key={n.id} className="sh-note"><div>{n.title}</div>{n.text ? <Hint>{n.text}</Hint> : null}<Hint>{ago(n.at)}</Hint></div>)
          : os.events.slice(-12).reverse().map(e => <div key={e.id} className="sh-note"><div>{e.text}</div><Hint>{e.coworker ? e.coworker + ' · ' : ''}{ago(e.at)}</Hint></div>)}
      </Stack>
    </aside>
  );
}

function CommandBar({ os, onClose }) {
  const [q, setQ] = useState('');
  const [at, setAt] = useState(0);
  const input = useRef(null);
  useEffect(() => { input.current && input.current.focus(); }, []);
  const all = useMemo(() => {
    const out = allApps().filter(a => !a.hidden).map(a => ({ id: 'open:' + a.id, title: 'Open ' + a.name, hint: 'App', run: () => os.open(a.id) }));
    for (const a of allApps()) if (a.commands) { try { out.push(...a.commands(os).map(c => ({ hint: a.name, ...c }))); } catch { /* one app's list never breaks the bar */ } }
    out.push({ id: 'theme', title: os.theme === 'dark' ? 'Turn the lights on' : 'Turn the lights down', hint: 'Look', run: () => os.setTheme(os.theme === 'dark' ? 'light' : 'dark') });
    return out;
  }, [os]);
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const hits = all.filter(c => words.every(w => (c.title + ' ' + (c.hint || '')).toLowerCase().includes(w))).slice(0, 9);
  const run = (c) => { onClose(); c.run(); };
  return (
    <div className="sh-bar-back" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="sh-bar" role="dialog" aria-label="Ask or search">
        <input ref={input} value={q} placeholder="Type what you want to do" onChange={e => { setQ(e.target.value); setAt(0); }}
               onKeyDown={e => {
                 if (e.key === 'ArrowDown') { e.preventDefault(); setAt(a => Math.min(a + 1, hits.length - 1)); }
                 if (e.key === 'ArrowUp') { e.preventDefault(); setAt(a => Math.max(a - 1, 0)); }
                 if (e.key === 'Enter' && hits[at]) run(hits[at]);
               }} />
        <div role="listbox">
          {hits.map((c, i) => <button key={c.id} role="option" aria-selected={i === at} onMouseEnter={() => setAt(i)} onClick={() => run(c)}><span>{c.title}</span><em>{c.hint}</em></button>)}
          {!hits.length ? <Hint>Nothing matches that yet.</Hint> : null}
        </div>
      </div>
    </div>
  );
}

const BellIcon = () => <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M6 9a6 6 0 1 1 12 0c0 6 2.5 7 2.5 7h-17S6 15 6 9Z" /><path d="M10 20a2 2 0 0 0 4 0" /></svg>;
const DotIcon = () => <svg width="24" height="24" viewBox="0 0 24 24"><circle cx="12" cy="12" r="5" fill="currentColor" /></svg>;
