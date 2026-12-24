/* Notifications: what needs the person first, then everything that happened,
   grouped by day and by who did it. Short notes in the corner that never
   pile up. A polite offer to tell the person when the page is in the
   background, made only once a coworker has actually asked for something. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Avatar, Row, Grow, Hint, Label, Banner, clock } from '../design/ui.jsx';
import { appById } from '../kernel/apps.js';
import { NeedsYou } from './door.jsx';
import { jobsThatAsk } from './office.js';
import { stored, store } from './store.js';
import { CloseIcon } from './icons.jsx';

/* Which app shows more about an event, and where in it. */
const APP_FOR = { job: 'work', budget: 'trust', room: 'rooms', watch: 'watch', brain: 'brains', kit: 'library', app: 'online', wallet: 'wallets', trust: 'trust', machine: 'computer' };
export function placeOf(ev) {
  const app = APP_FOR[String(ev.kind || '').split('.')[0]];
  if (!app || !appById(app)) return null;
  return { app, place: app === 'rooms' || app === 'watch' ? ev.room || '' : app === 'work' ? ev.job || '' : '' };
}
const TONE = [[/\.(failed|refused|down|low|limit_reached|reached)$/, 'bad'], [/\.(asked|needs_you|warned)$/, 'asks'], [/\.(done|allowed|kept|put_online|back)$/, 'good']];
const toneOf = (kind) => (TONE.find(([rx]) => rx.test(kind)) || [0, ''])[1];

const dayOf = (ms) => {
  const d = new Date(ms), now = new Date();
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : d.toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
};

/* [{ day, groups: [{ who, items: [...] }] }], newest first */
export function history(events, notes) {
  const items = events.filter(e => e.text).map(e => ({ id: e.id, at: e.at, text: e.text, who: e.coworker || '', tone: toneOf(e.kind), go: placeOf(e) }))
    .concat(notes.map(n => ({ id: 'note-' + n.id, at: n.at, text: n.title, sub: n.text, who: '', tone: n.tone, go: n.app ? { app: n.app, place: n.place || '' } : null })))
    .sort((a, b) => b.at - a.at).slice(0, 300);
  const days = [];
  for (const it of items) {
    const day = dayOf(it.at);
    let d = days[days.length - 1];
    if (!d || d.day !== day) { d = { day, groups: [] }; days.push(d); }
    let g = d.groups[d.groups.length - 1];
    if (!g || g.who !== it.who) { g = { who: it.who, items: [] }; d.groups.push(g); }
    g.items.push(it);
  }
  return days;
}

export function useAlerts() {
  const can = typeof Notification !== 'undefined';
  const [state, setState] = useState(() => (can ? Notification.permission : 'unsupported'));
  const [answered, setAnswered] = useState(() => stored('alerts', ''));
  const [sawDoor, setSawDoor] = useState(() => stored('sawDoor', false));
  const live = useRef(state);
  live.current = state;
  const seen = useCallback(() => { setSawDoor(s => { if (!s) store('sawDoor', true); return true; }); }, []);
  const ask = useCallback(async () => {
    let r = 'denied';
    try { r = await Notification.requestPermission(); } catch { /* the browser said no for us */ }
    setState(r); setAnswered('asked'); store('alerts', 'asked');
  }, []);
  const later = useCallback(() => { setAnswered('no'); store('alerts', 'no'); }, []);
  /* Only when the person is looking elsewhere, and only if they said we may. */
  const tell = useCallback((title, body, onClick) => {
    if (live.current !== 'granted' || !document.hidden) return;
    try {
      const n = new Notification(title, { body, tag: 'cafresohq-needs-you', icon: 'assets/favicon-32.png' });
      n.onclick = () => { window.focus(); if (onClick) onClick(); n.close(); };
    } catch { /* some browsers only allow this from a service worker */ }
  }, []);
  return useMemo(() => ({ offering: can && state === 'default' && !answered && sawDoor, state, ask, later, tell, seen }),
    [can, state, answered, sawDoor, ask, later, tell, seen]);
}

export function AlertOffer({ os }) {
  const a = os.alerts;
  if (!a || !a.offering) return null;
  return (
    <Banner tone="info" action={<Row gap={2}><Button small kind="ghost" onClick={a.later}>Not now</Button><Button small onClick={a.ask}>Tell me</Button></Row>}>
      Want to be told when a coworker needs your yes while this page is in the background?
    </Banner>
  );
}

function Group({ group, os, onClose }) {
  const [all, setAll] = useState(false);
  const shown = all ? group.items : group.items.slice(0, 4);
  return (
    <div className="sh-hist">
      <div className="sh-hist-who">{group.who ? <Avatar name={group.who} size={24} /> : <span className="sh-hist-office" aria-hidden="true" />}</div>
      <div className="sh-hist-lines">
        <div className="sh-hist-name">{group.who || 'The office'}</div>
        {shown.map(it => {
          const body = <><span className={'sh-hist-dot ' + (it.tone || '')} aria-hidden="true" /><span className="sh-hist-text">{it.text}{it.sub ? <em> {it.sub}</em> : null}</span><time>{clock(it.at)}</time></>;
          return it.go
            ? <button key={it.id} className="sh-hist-line" onClick={() => { onClose(); os.open(it.go.app, it.go.place); }}>{body}</button>
            : <div key={it.id} className="sh-hist-line">{body}</div>;
        })}
        {group.items.length > shown.length ? <button className="sh-hist-more" onClick={() => setAll(true)}>and {group.items.length - shown.length} more</button> : null}
      </div>
    </div>
  );
}

export function Tray({ os, notes, onClose }) {
  const days = useMemo(() => history(os.events, notes), [os.events, notes]);
  const ref = useRef(null);
  useEffect(() => { if (ref.current) ref.current.focus(); }, []);
  return (
    <aside className="sh-tray" role="dialog" aria-label="Notifications" tabIndex={-1} ref={ref}>
      <Row gap={2} className="sh-tray-head"><strong className="c-grow">Notifications</strong><button className="sh-x" aria-label="Close notifications" onClick={onClose}><CloseIcon /></button></Row>
      <div className="sh-tray-body">
        <AlertOffer os={os} />
        <Label>Needs you</Label>
        {os.doors.length || jobsThatAsk(os.work, os.doors).length
          ? <NeedsYou os={os} />
          : <div className="sh-calm">Nothing is waiting for your yes.</div>}
        {days.length ? days.map(d => (
          <div key={d.day} className="sh-day">
            <Label>{d.day}</Label>
            {d.groups.map((g, i) => <Group key={d.day + i + (g.items[0] ? g.items[0].id : '')} group={g} os={os} onClose={onClose} />)}
          </div>
        )) : <><Label>What happened</Label><Hint>Nothing has happened in this office yet. Everything your coworkers do will be listed here.</Hint></>}
      </div>
    </aside>
  );
}

/* Notes in the corner. At most three show; the rest wait behind one line. */
const SHOW = 3;
export function useToasts() {
  const [toasts, setToasts] = useState([]);
  const push = useCallback((note) => setToasts(ts => {
    const life = note.tone === 'bad' ? 9000 : note.tone === 'asks' ? 8000 : 4500;
    const same = ts.find(t => t.title === note.title && (t.text || '') === (note.text || ''));
    if (same) return ts.map(t => (t === same ? { ...t, times: (t.times || 1) + 1, until: Date.now() + life } : t));
    return ts.concat([{ ...note, until: Date.now() + life }]).slice(-12);
  }), []);
  const drop = useCallback((id) => setToasts(ts => (id ? ts.filter(t => t.id !== id) : [])), []);
  const busy = toasts.length > 0;
  useEffect(() => {
    if (!busy) return undefined;
    const t = setInterval(() => setToasts(ts => {
      const now = Date.now();
      /* Only what is on screen runs out; what waits behind keeps its time. */
      const next = [];
      ts.forEach((x, i) => {
        if (i >= SHOW) next.push(x.until - now < 2500 ? { ...x, until: now + 2500 } : x);
        else if (x.until > now) next.push(x);
      });
      return next.length === ts.length && next.every((x, i) => x === ts[i]) ? ts : next;
    }), 500);
    return () => clearInterval(t);
  }, [busy]);
  return [toasts, push, drop];
}

export function Toasts({ toasts, drop, onOpen, onMore }) {
  const shown = toasts.slice(0, SHOW), more = toasts.length - shown.length;
  return (
    <div className="sh-toasts" aria-live="polite">
      {shown.map(t => (
        <div key={t.id} className={'sh-toast ' + (t.tone || '')}>
          <button className="sh-toast-body" onClick={() => { drop(t.id); onOpen(t); }}>
            <strong>{t.title}{t.times > 1 ? <i> ×{t.times}</i> : null}</strong>{t.text ? <span>{t.text}</span> : null}
          </button>
          <button className="sh-toast-x" aria-label="Dismiss" onClick={() => drop(t.id)}><CloseIcon /></button>
        </div>
      ))}
      {more > 0 ? <button className="sh-toast-more" onClick={() => { drop(); onMore(); }}>and {more} more</button> : null}
    </div>
  );
}
