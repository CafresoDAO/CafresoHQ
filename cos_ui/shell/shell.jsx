/* The HQ desktop: a top bar that says how the office is, a desk with Home on
   it and apps in windows above, a dock, one bar to ask for anything, and one
   place for everything that needs the person or has happened.
   Owned by the shell piece. Apps reach it only through `os` (kernel/os.jsx). */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { OSContext, useMedia, api } from '../kernel/os.jsx';
import { appById, onAppsChanged } from '../kernel/apps.js';
import { Pill, Sheet, Button, money } from '../design/ui.jsx';
import { stored, store } from './store.js';
import { useWindows, Desk } from './windows.jsx';
import { useOffice } from './office.js';
import { Dock, Launcher, Switcher, switchList, PhoneTabs, MoreSheet } from './dock.jsx';
import { CommandBar, remember } from './bar.jsx';
import { Tray, Toasts, useToasts, useAlerts, placeOf } from './tray.jsx';
import { BellIcon, SearchIcon, TileIcon, SunIcon, MoonIcon, AutoIcon, Mark } from './icons.jsx';
import './shell.css';

export { DoorCard, DOOR_WORDS, NeedsYou } from './door.jsx';
export { GiveOptions } from './bar.jsx';
export { AlertOffer } from './tray.jsx';
export { sayState } from './dock.jsx';

const MAC = /Mac|iPhone|iPad/.test(navigator.platform);
/* The pieces by the names people see, for the rare day one does not start. */
const PIECE_WORDS = { doors: 'Asking you', trust: 'Trust', machine: 'This computer', brains: 'Your AIs', rooms: 'Rooms', runtime: 'Work', watch: 'Watch', kit: 'Library', chain: 'The Internet Computer' };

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
  const [doors, setDoors] = useState([]);
  const [about, setAbout] = useState({ version: '', pieces: [], problems: {} });
  const [reached, setReached] = useState(true);
  const [sheet, setSheet] = useState(null);             // null | bar | tray | launcher | more
  const [barText, setBarText] = useState('');
  const [switching, setSwitching] = useState(null);     // null | how far along the list
  const wm = useWindows();
  const [toasts, pushToast, dropToast] = useToasts();
  const alerts = useAlerts();

  const notify = useCallback((n) => {
    const note = { id: Math.random().toString(36).slice(2), at: Date.now(), tone: '', ...n };
    if (!n.quiet) setNotes(ns => [note, ...ns].slice(0, 100));
    pushToast(note);
  }, [pushToast]);
  const loadDoors = useCallback(() => api.get('/cos/doors').then(j => setDoors(j.waiting || []), () => {}), []);
  useEffect(() => {
    let again = 0, gone = false;
    const hello = () => api.get('/cos/about').then(a => { if (!gone) { setAbout(a); setReached(true); } },
      () => { if (!gone) { setReached(false); again = setTimeout(hello, 5000); } });
    hello();
    loadDoors();
    const stop = api.follow((ev, old) => {
      setEvents(es => (es.length >= 500 ? es.slice(-400) : es).concat(ev));
      const d = ev.data || {};
      if (ev.kind.startsWith('door.')) loadDoors();
      if (old) return;
      if (ev.kind === 'door.asked') {
        const who = ev.coworker || 'A coworker', what = d.title || ev.text.replace(/^Waiting for your yes: /, '');
        pushToast({ id: ev.id, at: ev.at, title: who + ' needs your yes', text: what, tone: 'asks', tray: true });
        alerts.tell(who + ' needs your yes', what, () => setSheet('tray'));
      } else if (d.notify) {
        const go = d.place ? { app: d.app, place: d.place } : placeOf(ev);
        if (d.place && document.hasFocus() && decodeURIComponent(window.location.hash) === '#' + d.app + '/' + d.place) return;      // you are looking at it
        pushToast({ id: ev.id, at: ev.at, title: ev.text, tone: d.tone || '', app: d.app || (go && go.app), place: go && (!d.app || d.app === go.app) ? go.place : '' });
      }
    });
    return () => { gone = true; clearTimeout(again); stop(); };
  }, [loadDoors, pushToast, alerts.tell]);
  useEffect(() => { if (doors.length) alerts.seen(); }, [doors.length, alerts.seen]);
  

  const open = useCallback((id, params = '') => { if (appById(id)) { wm.open(id, params); setSheet(null); } }, [wm.open]);
  const close = wm.close;
  const openBar = useCallback((text) => { setBarText(typeof text === 'string' ? text : ''); setSheet('bar'); }, []);
  const openTray = useCallback(() => setSheet('tray'), []);
  const tile = useCallback((ids) => { wm.tile(ids); setSheet(null); }, [wm.tile]);

  const answer = useCallback(async (door, allow) => {
    try { await api.answerDoor(door, allow); setDoors(ds => ds.filter(d => d.id !== door.id)); }
    catch (e) { notify({ title: 'That did not work', text: e.message, tone: 'bad' }); }
  }, [notify]);
  /* Give a job to a coworker. Resolves to the job, or throws a sentence. */
  const give = useCallback(async (prompt, { coworker = '', room = true, project = '' } = {}) => {
    const body = { prompt: String(prompt || '').trim(), room: !!room };
    if (!body.prompt) throw new Error('Say what should get done first.');
    if (coworker) body.coworker = coworker;
    if (project) body.project = project;
    const job = (await api.post('/cos/work/jobs', body)).job || {};
    remember({ ask: body.prompt, coworker });
    notify({ title: (job.coworker || coworker || 'A coworker') + ' has it', text: body.prompt, tone: 'good', app: 'work', place: job.id || '' });
    return job;
  }, [notify]);

  /* When a sheet closes, the keyboard goes back to where it was. */
  const before = useRef(null);
  useEffect(() => {
    if (sheet) { if (!before.current) before.current = document.activeElement; return; }
    const el = before.current;
    before.current = null;
    if (el && el.isConnected && el !== document.body && (document.activeElement === document.body || !document.activeElement)) el.focus({ preventScroll: true });
  }, [sheet]);

  const office = useOffice({ events, doors, about });
  useEffect(() => { document.title = (office.needs ? '(' + office.needs + ') ' : '') + 'CafresoHQ'; }, [office.needs]);
  const os = useMemo(() => ({
    open, close, notify, events, doors, answer, about, phone, theme, setTheme, demo: api.DEMO,
    has: (piece) => (about.pieces || []).includes(piece),
    openBar, openTray, give, tile, alerts,
    people: office.people, work: office.work, spent: office.spent,
  }), [open, close, notify, events, doors, answer, about, phone, theme, setTheme, openBar, openTray, give, tile, alerts, office]);

  /* The keyboard. Refs, so one listener always sees today's windows. */
  const live = useRef({});
  live.current = { wm, sheet, switching, open };
  useEffect(() => {
    const down = (e) => {
      const { wm: w, sheet: s, switching: sw } = live.current;
      const mod = e.metaKey || e.ctrlKey;
      if (mod && !e.altKey && e.key.toLowerCase() === 'k') { e.preventDefault(); setBarText(''); setSheet(x => (x === 'bar' ? null : 'bar')); return; }
      if (e.key === 'Escape' && s) { e.preventDefault(); setSheet(null); return; }
      if (e.ctrlKey && e.code === 'Backquote') {
        e.preventDefault();
        const n = switchList(w).length;
        if (n > 1) setSwitching(((sw === null ? 0 : sw) + (e.shiftKey ? n - 1 : 1)) % n);
        return;
      }
      if (e.ctrlKey && e.altKey && w.front && /^Arrow/.test(e.key)) {
        e.preventDefault();
        if (e.key === 'ArrowLeft') w.snap(w.front.id, 'left');
        if (e.key === 'ArrowRight') w.snap(w.front.id, 'right');
        if (e.key === 'ArrowUp') w.snap(w.front.id, 'max');
        if (e.key === 'ArrowDown') { if (w.isMax(w.front)) w.snap(w.front.id, null); else w.minimise(w.front.id); }
      }
    };
    const up = (e) => {
      const { wm: w, switching: sw, open: go } = live.current;
      if (e.key !== 'Control' || sw === null) return;
      const list = switchList(w), id = list[sw % list.length];
      setSwitching(null);
      if (id === 'home') go('home'); else w.focus(id);
    };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    return () => { window.removeEventListener('keydown', down); window.removeEventListener('keyup', up); };
  }, []);

  const frontApp = wm.front ? appById(wm.front.id) : null;
  const broken = Object.keys(about.problems || {});
  return (
    <OSContext.Provider value={os}>
      <div className={'sh' + (phone ? ' phone' : '')}>
        <header className="sh-top">
          <div className="sh-top-side">
            <button className="sh-brand" onClick={() => open('home')} aria-label="CafresoHQ, show Home"><Mark /><span>CafresoHQ</span></button>
            {!phone && frontApp ? <span className="sh-top-app">{frontApp.name}</span> : null}
          </div>
          <button className="sh-search" onClick={() => openBar()} aria-label="Ask or search"><SearchIcon size={15} /><span>Ask or search</span><kbd>{MAC ? '⌘K' : 'Ctrl K'}</kbd></button>
          <div className="sh-top-side end">
          <Status os={os} office={office} reached={reached} broken={broken} phone={phone} />
          {api.DEMO ? <span title="A clickable preview. Nothing here is real, and nothing you press leaves this page."><Pill tone="accent">Preview</Pill></span> : null}
          {!phone && wm.wins.length > 1 ? <button className="sh-tool" onClick={() => tile()} aria-label="Tile the open windows side by side" data-tip="Tile windows"><TileIcon /></button> : null}
          {!phone ? <ThemeButton theme={theme} setTheme={setTheme} /> : null}
          <button className="sh-tool sh-bell" onClick={() => setSheet(s => (s === 'tray' ? null : 'tray'))} aria-expanded={sheet === 'tray'}
                  aria-label={office.needs ? office.needs + ' waiting for you. Open notifications' : 'Notifications'} data-tip="Notifications">
            <BellIcon />{office.needs ? <b>{office.needs}</b> : null}
          </button>
          {!phone ? <Clock /> : null}
          </div>
        </header>
        <Desk wm={wm} os={os} phone={phone} />
        {phone
          ? <PhoneTabs os={os} wm={wm} moreOpen={sheet === 'more'} onMore={() => setSheet(s => (s === 'more' ? null : 'more'))} />
          : <Dock os={os} wm={wm} launcherOpen={sheet === 'launcher'} onLauncher={() => setSheet(s => (s === 'launcher' ? null : 'launcher'))} />}
        {sheet === 'tray' ? <Tray os={os} notes={notes} onClose={() => setSheet(null)} /> : null}
        {sheet === 'launcher' ? <Launcher os={os} wm={wm} onClose={() => setSheet(null)} /> : null}
        {sheet === 'more' ? <MoreSheet os={os} onClose={() => setSheet(null)} onBar={() => openBar()} /> : null}
        {sheet === 'bar' ? <CommandBar os={os} wm={wm} startText={barText} onClose={() => setSheet(s => (s === 'bar' ? null : s))} onTray={openTray} onKeys={() => setSheet('keys')} /> : null}
        {sheet === 'keys' ? <Keys onClose={() => setSheet(null)} /> : null}
        {switching !== null ? <Switcher wm={wm} at={switching} /> : null}
        <Toasts toasts={toasts} drop={dropToast} onMore={openTray} onOpen={(t) => (t.tray ? openTray() : t.app ? open(t.app, t.place) : null)} />
      </div>
    </OSContext.Provider>
  );
}

/* How the office is, in a few words anyone can read at a glance. */
function Status({ os, office, reached, broken, phone }) {
  const chips = [];
  if (!reached) chips.push(<span key="gone" className="sh-chip stopped" role="status">The office is not answering</span>);
  if (office.working) chips.push(<button key="w" className="sh-chip working" onClick={() => os.open(appById('work') ? 'work' : 'home')} aria-label={office.working + ' working. Open Work'}><i className="c-dot live" />{office.working} working</button>);
  if (office.needs) chips.push(<button key="n" className="sh-chip asks" onClick={os.openTray} aria-label={office.needs + (office.needs === 1 ? ' needs you' : ' need you') + '. Open notifications'}>{office.needs} {office.needs === 1 ? 'needs you' : 'need you'}</button>);
  if (!phone && office.spent && os.has('trust')) {
    chips.push(<button key="s" className="sh-chip" onClick={() => os.open('trust')} aria-label={'Spent today: ' + money(office.spent.amount, office.spent.currency) + '. Open Trust'}>
      {money(office.spent.amount, office.spent.currency)} today{office.dayLimit ? <em> of {money(office.dayLimit.amount, office.dayLimit.currency)}</em> : null}</button>);
  }
  if (!phone && broken.length) chips.push(<span key="b" className="sh-chip stopped" role="status" title="Close CafresoHQ and open it again to try once more.">{broken.map(b => PIECE_WORDS[b] || 'A part').join(', ')} did not start</span>);
  if (!chips.length && !phone && reached) chips.push(<span key="q" className="sh-chip quiet">All quiet</span>);
  return <div className="sh-status">{chips}</div>;
}

const KEYS = [
  [[MAC ? '⌘' : 'Ctrl', 'K'], 'Ask for anything: give a job to a coworker, open an app, run a command'],
  [['Ctrl', '`'], 'Go to the window behind. Keep Ctrl down and press ` again to go further'],
  [['Ctrl', 'Alt', '←'], 'Put this window on the left half'],
  [['Ctrl', 'Alt', '→'], 'Put this window on the right half'],
  [['Ctrl', 'Alt', '↑'], 'Fill the desk with this window'],
  [['Ctrl', 'Alt', '↓'], 'Make it smaller again, or put it away in the dock'],
  [['Esc'], 'Close whatever is on top'],
];
function Keys({ onClose }) {
  return (
    <Sheet title="Keyboard" onClose={onClose} actions={<Button kind="primary" onClick={onClose}>Done</Button>}>
      <div className="sh-keys">
        {KEYS.map(([keys, what]) => <div key={what}><span>{keys.map(k => <kbd key={k}>{k}</kbd>)}</span><p>{what}</p></div>)}
        <p className="c-hint">With the mouse: drag a window by its title bar, push it against an edge or a corner to snap it there, and double-click the bar to fill the desk.</p>
      </div>
    </Sheet>
  );
}

const THEME_NEXT = { light: 'dark', dark: 'auto', auto: 'light' };
const THEME_SAYS = { light: 'Lights on', dark: 'Lights down', auto: 'Lights follow this computer' };
function ThemeButton({ theme, setTheme }) {
  const Icon = theme === 'dark' ? MoonIcon : theme === 'light' ? SunIcon : AutoIcon;
  return (
    <button className="sh-tool sh-theme" data-theme-now={theme} onClick={() => setTheme(THEME_NEXT[theme] || 'light')}
            aria-label={THEME_SAYS[theme] + '. Press for: ' + THEME_SAYS[THEME_NEXT[theme]].toLowerCase()} data-tip={THEME_SAYS[theme]}><Icon /></button>
  );
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 15000); return () => clearInterval(t); }, []);
  return <time className="sh-clock" dateTime={now.toISOString()}><span className="sh-clock-day">{now.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })}</span><b>{now.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</b></time>;
}
