/* Watch: see any coworker working, take the wheel, hand it back.

   The wall shows every room at once: its screen when it has one, its feed
   when it does not. A room opens into a focused view with the feed beside the
   screen, Take over and Hand back, and its recordings.

   Watching is watch-only in the office itself (cos/watch_screen.py). This page
   does not even listen for keys until the office says this page is driving. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, StatePill, Avatar, Stack, Row, Grow, Hint, Label, Empty, Tabs, Sheet, TextArea, Input,
         Banner, Loaded, Spinner, ago } from '../design/ui.jsx';
import { demoFeed, demoInput, paintDemoScreen } from '../demo/watch.js';
import './watch.css';

const BASE = window.__COS_API_BASE__ || '';

/* This page, as the office knows it. Kept for the tab, so a reload is still the same driver. */
function viewerId() {
  try {
    let v = sessionStorage.getItem('cos.watch.viewer');
    if (!v) { v = 'v' + Math.random().toString(36).slice(2, 12) + Date.now().toString(36); sessionStorage.setItem('cos.watch.viewer', v); }
    return v;
  } catch { return viewerId.once || (viewerId.once = 'v' + Math.random().toString(36).slice(2, 12) + Date.now().toString(36)); }
}
const whose = (room) => (room.coworker ? room.coworker + '’s room' : room.name || 'This room');

/* What the last look at the wall found: for the dock badge and the command bar. */
const seen = { rooms: [], paused: [] };

/* ---- the feed: one stream for every room -------------------------------------------- */
const feed = { lines: new Map(), fns: new Set(), stop: null, last: '' };
function feedPush(line) {
  const have = feed.lines.get(line.room) || [];
  if (have.length && have[have.length - 1].id >= line.id) return;
  feed.lines.set(line.room, have.length > 600 ? have.slice(-500).concat(line) : have.concat(line));
  feed.last = line.id;
  feed.fns.forEach(fn => fn(line));
}
function feedOpen(demo) {
  if (demo) return demoFeed(feedPush);
  let es = null, timer = 0, closed = false;
  const open = () => {
    if (closed) return;
    es = new EventSource(`${BASE}/cos/watch/feed?viewer=${viewerId()}${feed.last ? '&after=' + feed.last : ''}`);
    es.onmessage = (m) => { try { feedPush(JSON.parse(m.data)); } catch { /* a keep-alive */ } };
    es.onerror = () => { es.close(); if (!closed) timer = setTimeout(open, 2000); };
  };
  open();
  return () => { closed = true; clearTimeout(timer); if (es) es.close(); };
}
/* The lines of one room, live. `first` is what the office already had. */
function useFeed(room, first, os) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (first && first.length) {
      const all = new Map((feed.lines.get(room) || []).map(l => [l.id, l]));
      first.forEach(l => { const old = all.get(l.id); all.set(l.id, old ? { ...l, ...old } : l); });
      feed.lines.set(room, [...all.values()].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)));
    }
  }, [room, first]);
  useEffect(() => {
    const fn = (line) => { if (!room || line.room === room) setTick(t => t + 1); };
    feed.fns.add(fn);
    if (!feed.stop) feed.stop = feedOpen(os.demo);
    return () => { feed.fns.delete(fn); if (!feed.fns.size && feed.stop) { feed.stop(); feed.stop = null; } };
  }, [room, os.demo]);
  return feed.lines.get(room) || first || [];
}

function Feed({ lines, small, live }) {
  const box = useRef(null);
  const stick = useRef(true);
  useEffect(() => { const el = box.current; if (el && stick.current) el.scrollTop = el.scrollHeight; }, [lines.length]);
  const shown = small ? lines.slice(-9) : lines;
  return (
    <div className={'watch-feed' + (small ? ' small' : '')} ref={box} role="log" aria-label="What the coworker is doing" tabIndex={small ? -1 : 0}
         onScroll={e => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}>
      {shown.map((l, i) => <div key={l.id || i} className={`watch-line ${l.kind}${l.coworker === 'You' ? ' byyou' : ''}`}>{l.text}</div>)}
      {!shown.length ? <div className="watch-line note">Nothing yet. Lines appear here as the coworker works.</div> : null}
      {live ? <div className="watch-line"><span className="watch-caret" aria-hidden="true" /></div> : null}
    </div>
  );
}

/* ---- the screen ---------------------------------------------------------------------- */
const KEYS = { Backspace: 0xff08, Tab: 0xff09, Enter: 0xff0d, Escape: 0xff1b, Delete: 0xffff, Home: 0xff50, ArrowLeft: 0xff51, ArrowUp: 0xff52,
               ArrowRight: 0xff53, ArrowDown: 0xff54, PageUp: 0xff55, PageDown: 0xff56, End: 0xff57, Insert: 0xff63, Shift: 0xffe1, Control: 0xffe3,
               Alt: 0xffe9, Meta: 0xffeb, CapsLock: 0xffe5, F1: 0xffbe, F2: 0xffbf, F3: 0xffc0, F4: 0xffc1, F5: 0xffc2, F6: 0xffc3, F7: 0xffc4,
               F8: 0xffc5, F9: 0xffc6, F10: 0xffc7, F11: 0xffc8, F12: 0xffc9 };
function keysym(e) {
  if (KEYS[e.key]) return KEYS[e.key];
  const cp = e.key.length <= 2 ? e.key.codePointAt(0) : 0;
  return !cp || [...e.key].length !== 1 ? 0 : cp < 0x100 ? cp : 0x1000000 + cp;
}

/* A room's screen, live. While `driving` is false this component sends nothing
   but "I have drawn that frame"; the office would drop anything else anyway. */
function Screen({ room, driving, small, paused, os, onType }) {
  const canvas = useRef(null);
  const sock = useRef(null);
  const [state, setState] = useState('opening');       // opening | live | lost | a sentence from the office
  const send = useCallback((msg) => { const ws = sock.current; if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg)); }, []);

  // In the preview there is no office: the picture is drawn here.
  useEffect(() => {
    if (!os.demo) return undefined;
    const c = canvas.current, g = c.getContext('2d');
    c.width = 960; c.height = 600;
    let t = room.length * 977, alive = true, last = 0;
    const step = (now) => {
      if (!alive) return;
      if (now - last > (small ? 180 : 60)) {
        if (!paused.current && last) t += now - last;       // a paused coworker's screen stands still
        paintDemoScreen(g, room, t);
        last = now;
      }
      requestAnimationFrame(step);
    };
    setState('live');
    requestAnimationFrame(step);
    return () => { alive = false; };
  }, [os.demo, room, small, paused]);

  // The real thing: pictures from the office over one socket.
  useEffect(() => {
    if (os.demo) return undefined;
    let closed = false, timer = 0, tries = 0, chain = Promise.resolve();
    const c = canvas.current, g = c.getContext('2d');
    const open = () => {
      if (closed) return;
      const url = new URL(`${BASE}/cos/watch/${room}/screen?viewer=${viewerId()}`, window.location.href);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      const ws = new WebSocket(url.href);
      ws.binaryType = 'arraybuffer';
      sock.current = ws;
      let meant = '';
      ws.onmessage = (ev) => {
        if (typeof ev.data === 'string') {
          let m; try { m = JSON.parse(ev.data); } catch { return; }
          if (m.t === 'hello' || m.t === 'size') chain = chain.then(() => { c.width = m.w; c.height = m.h; if (m.t === 'hello') { tries = 0; setState('live'); } });
          if (m.t === 'bye') meant = m.reason || 'bye';
          return;
        }
        const v = new DataView(ev.data);
        if (v.getUint8(0) === 1) {
          const x = v.getUint16(1), y = v.getUint16(3);
          const pic = createImageBitmap(new Blob([new Uint8Array(ev.data, 10)], { type: v.getUint8(9) === 2 ? 'image/png' : 'image/jpeg' }));
          chain = chain.then(() => pic).then(bmp => { g.drawImage(bmp, x, y); bmp.close(); }, () => {});
        } else if (v.getUint8(0) === 3) {
          const seq = v.getUint32(1);
          chain = chain.then(() => { if (ws.readyState === 1) ws.send(JSON.stringify({ t: 'ack', seq })); });
        }
      };
      ws.onclose = () => {
        if (closed || sock.current !== ws) return;
        if (meant === 'mode') { timer = setTimeout(open, 60); return; }      // watching became driving, or back
        if (meant) { setState(meant); return; }                               // the office meant it, and said why
        setState('lost');
        timer = setTimeout(open, Math.min(4000, 500 * 2 ** tries++));
      };
    };
    open();
    const wake = () => { if (!document.hidden) send({ t: 'refresh' }); };
    document.addEventListener('visibilitychange', wake);
    return () => { closed = true; clearTimeout(timer); document.removeEventListener('visibilitychange', wake); const ws = sock.current; sock.current = null; if (ws) ws.close(); };
  }, [os.demo, room, send]);

  // Keys and pointer: only while this page is the driver.
  useEffect(() => {
    const c = canvas.current;
    if (!driving || !c) return undefined;
    const held = new Set();
    const at = (e) => {          // the picture is fitted inside the canvas box, with bars beside or above it
      const r = c.getBoundingClientRect(), k = Math.min(r.width / c.width, r.height / c.height) || 1;
      const x = (e.clientX - r.left - (r.width - c.width * k) / 2) / k, y = (e.clientY - r.top - (r.height - c.height * k) / 2) / k;
      return { x: Math.max(0, Math.min(c.width - 1, Math.round(x))), y: Math.max(0, Math.min(c.height - 1, Math.round(y))) };
    };
    const move = (e) => send({ t: 'move', ...at(e) });
    const down = (e) => { c.focus(); c.setPointerCapture(e.pointerId); send({ t: 'move', ...at(e) }); send({ t: 'btn', b: e.button === 2 ? 3 : e.button === 1 ? 2 : 1, down: true }); e.preventDefault(); };
    const up = (e) => { send({ t: 'btn', b: e.button === 2 ? 3 : e.button === 1 ? 2 : 1, down: false }); };
    const wheel = (e) => { send({ t: 'wheel', dx: Math.sign(e.deltaX), dy: Math.sign(e.deltaY) }); e.preventDefault(); };
    const letGo = () => { held.forEach(sym => send({ t: 'key', sym, down: false })); held.clear(); };
    const kd = (e) => {
      if (e.key === 'Escape' && e.ctrlKey) { letGo(); c.blur(); e.preventDefault(); return; }     // the way out for the keyboard
      const sym = keysym(e);
      if (!sym) return;
      if (os.demo && !e.ctrlKey && !e.metaKey) demoInput(room, e.key);
      held.add(sym); send({ t: 'key', sym, down: true }); e.preventDefault();
    };
    const ku = (e) => { const sym = keysym(e); if (!sym) return; held.delete(sym); send({ t: 'key', sym, down: false }); e.preventDefault(); };
    const menu = (e) => e.preventDefault();
    c.addEventListener('pointermove', move); c.addEventListener('pointerdown', down); c.addEventListener('pointerup', up);
    c.addEventListener('wheel', wheel, { passive: false }); c.addEventListener('keydown', kd); c.addEventListener('keyup', ku);
    c.addEventListener('blur', letGo); c.addEventListener('contextmenu', menu);
    if (onType) onType.current = (text) => { if (os.demo) [...text].forEach(ch => demoInput(room, ch === '\n' ? 'Enter' : ch)); send({ t: 'type', text }); };
    return () => {
      letGo();
      c.removeEventListener('pointermove', move); c.removeEventListener('pointerdown', down); c.removeEventListener('pointerup', up);
      c.removeEventListener('wheel', wheel); c.removeEventListener('keydown', kd); c.removeEventListener('keyup', ku);
      c.removeEventListener('blur', letGo); c.removeEventListener('contextmenu', menu);
      if (onType) onType.current = null;
    };
  }, [driving, room, send, os.demo, onType]);

  const words = state === 'opening' ? 'Opening the screen…' : state === 'lost' ? 'The screen stopped answering. Trying again…' : state === 'live' ? '' : state;
  return (
    <div className={'watch-screen' + (driving ? ' driving' : '')}>
      <canvas ref={canvas} tabIndex={driving ? 0 : -1} width={960} height={600}
              aria-label={driving ? 'The room’s screen. Your keys and clicks go to the room. Press Control and Escape together to leave it.' : 'The room’s screen. You are watching.'} />
      {words ? <div className="watch-screen-wait" role="status">{state === 'opening' || state === 'lost' ? <Spinner /> : null}<span>{words}</span></div> : null}
    </div>
  );
}

/* ---- the wall ------------------------------------------------------------------------- */
function Tile({ room, os }) {
  const lines = useFeed(room.id, room.last, os);
  const paused = useRef(room.paused);
  paused.current = room.paused;
  const last = lines.length ? lines[lines.length - 1] : null;
  return (
    <Card className={'watch-tile' + (room.mode === 'driving' ? ' driving' : room.paused ? ' paused' : '')} onPress={() => os.open('watch', room.id)}
          aria-label={`Open ${whose(room)}`}>
      <Row gap={2}>
        <Avatar name={room.coworker || room.name} size={28} />
        <Grow><div className="watch-name">{room.coworker || room.name}</div><Hint>{room.title || room.name}</Hint></Grow>
        {room.mode === 'driving' ? <Pill tone="accent">You are driving</Pill> : room.paused ? <Pill tone="asks">Paused for you</Pill> : <StatePill state={room.state} />}
      </Row>
      <div className="watch-tile-view">
        {room.screen ? <Screen room={room.id} driving={false} small paused={paused} os={os} /> : <Feed lines={lines} small live={room.state === 'working'} />}
      </div>
      <div className="watch-last">{last ? last.text : 'Nothing yet.'}</div>
    </Card>
  );
}

function PausedBanner({ paused, os }) {
  return paused.map(p => (
    <Banner key={p.room} action={<Button small kind="primary" onClick={() => os.open('watch', p.room)}>Open the room</Button>}>
      <strong>{p.coworker ? p.coworker + ' is paused.' : 'A room is paused.'}</strong> You took over{p.since ? ' ' + ago(p.since) : ''} and have not handed back yet.
      {p.away ? ' Nothing starts again until you do.' : ''}
    </Banner>
  ));
}

function Wall({ os }) {
  const load = useLoad(`/cos/watch?viewer=${viewerId()}`, { on: 'watch.,room.,job.', every: 15000 });
  const [tab, setTab] = useState('now');
  const d = load.data;
  if (d) { seen.rooms = d.rooms; seen.paused = d.paused; }
  const active = d ? d.rooms.filter(r => r.state === 'working' || r.paused) : [];
  const quiet = d ? d.rooms.filter(r => !(r.state === 'working' || r.paused)) : [];
  const tabs = <Tabs tabs={[['now', 'Working now'], ['recordings', 'Recordings']]} value={tab} onChange={setTab} />;
  return (
    <Page title="Watch" sub="Every coworker that is working, live. Open one to look closer or to take over."
          actions={os.phone ? null : tabs}>
      {os.phone ? <div className="watch-wall-tabs">{tabs}</div> : null}
      <Loaded load={load}>
        {d ? <>
          <PausedBanner paused={d.paused} os={os} />
          {tab === 'now' ? <>
            {active.length ? <div className="watch-wall">{active.map(r => <Tile key={r.id} room={r} os={os} />)}</div>
              : <Empty title="Nobody is working right now" action={os.has('runtime') ? <Button kind="primary" onClick={() => os.open('work')}>Give a coworker a job</Button> : null}>
                  {d.has_rooms ? 'When a coworker starts a job, its room shows up here, live.' : 'Rooms are not running in this office, so there is nothing to watch yet.'}
                </Empty>}
            {quiet.length ? <Stack gap={2}><Label>Quiet rooms</Label>
              <div className="watch-recs">{quiet.map(r => (
                <Card key={r.id} flat onPress={() => os.open('watch', r.id)}><Row gap={2}><Avatar name={r.coworker || r.name} size={28} />
                  <Grow><div className="watch-name">{whose(r)}</div><Hint>{r.name}</Hint></Grow><StatePill state={r.state} /></Row></Card>))}
              </div></Stack> : null}
          </> : <Recordings list={d.recordings} os={os} reload={load.reload} />}
        </> : null}
      </Loaded>
    </Page>
  );
}

/* ---- recordings ------------------------------------------------------------------------- */
const length = (s) => s >= 90 ? Math.round(s / 60) + ' min' : Math.max(1, Math.round(s)) + ' s';
const PlayIcon = () => <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13l11-6.5z" /></svg>;

function Recordings({ list, os, reload, compact }) {
  const [open, setOpen] = useState(null);
  if (compact) {
    return (
      <>
        {list.map(r => (
          <Button key={r.id} small onClick={() => setOpen(r)} icon={<PlayIcon />} aria-label={`Play ${r.title || whose(r)}, ${ago(r.at)}`}>
            {r.kind === 'video' ? (r.why === 'job' ? 'The job, sped up' : 'A clip') : 'Replay'} · {length(r.seconds)} · {ago(r.at)}
          </Button>
        ))}
        {open ? <Player rec={open} os={os} onClose={() => setOpen(null)} onGone={() => { setOpen(null); reload(); }} /> : null}
      </>
    );
  }
  if (!list.length) return <Empty title="No recordings yet">When a job finishes, a short recording of it is kept here. A room without a screen keeps a replay of its feed instead.</Empty>;
  return (
    <>
      <div className="watch-recs">
        {list.map(r => (
          <Card key={r.id} className="watch-rec" onPress={() => setOpen(r)} aria-label={`Play ${r.title || whose(r)}`}>
            <div className="watch-rec-thumb">
              {r.kind === 'video' ? (os.demo ? <Still room={r.room} /> : <video src={`${BASE}/cos/watch/recordings/${r.id}/film#t=0.1`} preload="metadata" muted playsInline tabIndex={-1} />) : <FeedIcon />}
              <span className="watch-play"><PlayIcon /></span>
            </div>
            <Row gap={2}><Avatar name={r.coworker || r.room_name} size={22} /><Grow><div className="watch-name">{r.title || whose(r)}</div>
              <Hint>{r.coworker ? r.coworker + ' · ' : ''}{r.kind === 'video' ? 'Screen' : 'Feed'} · {length(r.seconds)} · {ago(r.at)}</Hint></Grow></Row>
          </Card>
        ))}
      </div>
      {open ? <Player rec={open} os={os} onClose={() => setOpen(null)} onGone={() => { setOpen(null); reload(); }} /> : null}
    </>
  );
}
const FeedIcon = () => <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 7h10M5 12h14M5 17h8" /></svg>;

function Still({ room, moving }) {
  const ref = useRef(null);
  useEffect(() => {
    const g = ref.current.getContext('2d');
    let alive = true, t = 4000;
    const step = () => { if (!alive) return; paintDemoScreen(g, room, t); if (moving) { t += 400; setTimeout(step, 70); } };
    step();
    return () => { alive = false; };
  }, [room, moving]);
  return <canvas ref={ref} width={960} height={600} className={moving ? 'watch-player' : undefined} />;
}

function Player({ rec, os, onClose, onGone }) {
  const [run, busy] = useAction();
  const load = useLoad(rec.kind === 'replay' ? `/cos/watch/recordings/${rec.id}` : '');
  return (
    <Sheet title={rec.title || whose(rec)} onClose={onClose}
           actions={<><Button kind="danger" disabled={busy} onClick={() => run(() => api.del(`/cos/watch/recordings/${rec.id}`), 'Recording deleted').then(ok => { if (ok) onGone(); })}>Delete this recording</Button>
                      <Button kind="primary" onClick={onClose}>Close</Button></>}>
      <Hint>{rec.coworker ? rec.coworker + ', ' : ''}{ago(rec.at)}. {rec.kind === 'video'
        ? (rec.why === 'job' ? 'The whole job, sped up.' : 'A short clip of the screen.') : 'The feed, played back.'}</Hint>
      {rec.kind === 'video'
        ? (os.demo ? <Still room={rec.room} moving /> : <video className="watch-player" src={`${BASE}/cos/watch/recordings/${rec.id}/film`} controls autoPlay playsInline />)
        : <Loaded load={load}>{load.data ? <Replay lines={load.data.lines || []} /> : null}</Loaded>}
    </Sheet>
  );
}

/* A feed played back: the same lines, with the waiting squeezed out. */
function Replay({ lines }) {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (n >= lines.length) return undefined;
    const gap = n ? Math.min(700, Math.max(90, (lines[n].at - lines[n - 1].at) / 12)) : 200;
    const t = setTimeout(() => setN(n + 1), gap);
    return () => clearTimeout(t);
  }, [n, lines]);
  return (
    <Stack gap={2}>
      <div className="watch-replay"><Feed lines={lines.slice(0, n)} live={n < lines.length} /></div>
      <div className="watch-bar" role="progressbar" aria-label="How far the replay is" aria-valuemin={0} aria-valuemax={lines.length} aria-valuenow={n}><i style={{ width: (lines.length ? n / lines.length * 100 : 0) + '%' }} /></div>
      <Row gap={2}><Grow><Hint>{n < lines.length ? `Line ${n} of ${lines.length}` : 'That is all of it.'}</Hint></Grow><Button small onClick={() => setN(0)}>Play again</Button></Row>
    </Stack>
  );
}

/* ---- one room ------------------------------------------------------------------------------ */
function Focus({ id, os }) {
  const viewer = viewerId();
  const load = useLoad(`/cos/watch/${id}?viewer=${viewer}`, { on: 'watch.,room.,job.' });
  const [run, busy] = useAction();
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState('');
  const [tab, setTab] = useState('screen');
  const [text, setText] = useState('');
  const type = useRef(null);
  const d = load.data;
  const room = d ? d.room : null;
  const lines = useFeed(id, d ? d.text : null, os);
  const paused = useRef(false);
  paused.current = !!(room && room.paused);

  if (!d) return <Page title="Watch"><Loaded load={load}><span /></Loaded>{load.error ? <Button onClick={() => os.open('watch')}>Back to everyone</Button> : null}</Page>;

  const driving = d.mode === 'driving';
  const who = room.coworker || 'The coworker';
  const takeOver = () => run(() => api.post(`/cos/watch/${id}/take-over`, { viewer, by: os.phone ? 'You, on your phone' : 'You' }).then(load.reload));
  const handBack = () => run(() => api.post(`/cos/watch/${id}/hand-back`, { viewer, note }).then(() => { setAsking(false); setNote(''); return load.reload(); }), `${who} carries on`);
  const sendText = (e) => {
    e.preventDefault();
    if (!text) return;
    if (d.screen) { if (type.current) type.current(text + '\n'); } else run(() => api.post(`/cos/watch/${id}/run`, { viewer, command: text }));
    setText('');
  };
  const record = () => run(() => api.post(`/cos/watch/${id}/record`, { seconds: 20 }), d.screen ? 'Recording the next 20 seconds' : 'Keeping a replay of the feed');

  return (
    <div className="watch-focus">
      <div className="watch-head">
        <div className="watch-who">
          <Button small kind="ghost" onClick={() => os.open('watch')} aria-label="Back to everyone">{os.phone ? '←' : '← Everyone'}</Button>
          <Avatar name={room.coworker || room.name} size={32} />
          <Grow><div className="watch-name">{whose(room)}</div><div className="c-hint watch-name">{room.title || room.name}</div></Grow>
        </div>
        <div className="watch-acts">
          {d.can_record || !d.screen ? <Button disabled={busy} onClick={record}>{d.screen ? 'Record 20 seconds' : 'Keep a replay'}</Button> : null}
          {driving ? <Button kind="primary" disabled={busy} onClick={() => setAsking(true)}>Hand back</Button>
            : room.paused ? <><Button disabled={busy} onClick={takeOver}>Drive from here</Button><Button kind="primary" disabled={busy} onClick={() => setAsking(true)}>Hand back</Button></>
              : <Button kind="primary" disabled={busy} onClick={takeOver}>Take over</Button>}
        </div>
      </div>
      <div className={'watch-mode' + (driving ? ' driving' : room.paused ? ' paused' : '')} role="status">
        {driving ? <><strong>You are driving.</strong><span>{who} is paused. {d.screen ? 'Your keys and clicks go to the room. Click the screen to type; Control and Escape together leave it.' : 'What you type below runs in the room.'}</span></>
          : room.paused ? <><strong>{who} is paused.</strong><span>You took over{room.since ? ' ' + ago(room.since) : ''} in another window. Nothing starts again until you hand back.</span></>
            : <><strong>You are watching.</strong><span>Nothing you press reaches the room. Take over to pause {who} and drive.</span></>}
      </div>
      {os.phone && d.screen ? <div className="watch-tabs"><Tabs tabs={[['screen', 'Screen'], ['feed', 'Feed']]} value={tab} onChange={setTab} /></div> : null}
      <div className={'watch-body' + (d.screen ? '' : ' textonly')}>
        {d.screen ? (
          <div className={'watch-stage' + (os.phone && tab !== 'screen' ? ' hide' : '')}>
            <div className={'watch-frame' + (driving ? ' driving' : '')}><Screen room={id} driving={driving} paused={paused} os={os} onType={type} /></div>
          </div>
        ) : null}
        <div className={'watch-side' + (os.phone && d.screen && tab !== 'feed' ? ' hide' : '')}>
          <div className="watch-side-head"><Label>What {who} is doing</Label><Grow />{room.paused ? <Pill tone="asks">Paused</Pill> : <StatePill state={room.state} />}</div>
          <Feed lines={lines} live={room.state === 'working' && !room.paused} />
        </div>
      </div>
      {driving ? (
        <form className="watch-type" onSubmit={sendText}>
          <Input value={text} onChange={e => setText(e.target.value)} aria-label={d.screen ? 'Type into the room' : 'Run a command in the room'}
                 placeholder={d.screen ? 'Type here to send a line to the room' : 'Run a command in the room'} autoCapitalize="off" autoCorrect="off" spellCheck={false} />
          <Button type="submit" disabled={!text}>{d.screen ? 'Send' : 'Run'}</Button>
        </form>
      ) : null}
      {d.recordings.length ? <div className="watch-strip"><Label>Recordings</Label><Recordings compact list={d.recordings} os={os} reload={load.reload} /></div> : null}
      {asking ? (
        <Sheet title={`Hand the room back to ${who}`} onClose={() => setAsking(false)}
               actions={<><Button onClick={() => setAsking(false)}>{driving ? 'Keep driving' : 'Not yet'}</Button><Button kind="primary" disabled={busy} onClick={handBack}>Hand back</Button></>}>
          <label className="c-field"><span className="c-label">What did you do? (optional)</span>
            <TextArea value={note} onChange={e => setNote(e.target.value)} placeholder="I signed in for you; carry on" maxLength={500} autoFocus />
            <span className="c-hint">{who} reads this first, then carries on from where you left the room.</span></label>
        </Sheet>
      ) : null}
    </div>
  );
}

function WatchApp({ params, os }) {
  if (!os.has('watch')) return <Page title="Watch"><Empty title="Watching is not running in this office">Open the Computer app to see what this office can do, or update CafresoHQ.</Empty></Page>;
  return params ? <Focus key={params} id={params} os={os} /> : <Wall os={os} />;
}

/* On Home: who can be watched, and above all which room is waiting for the person. */
function WatchSummary({ os }) {
  const load = useLoad(os.has('watch') ? `/cos/watch?viewer=${viewerId()}` : '', { on: 'watch.,job.,room.' });
  const d = load.data;
  useFeed('', null, os);                 // any new line anywhere redraws the card
  if (!os.has('watch')) return <Hint>Watching is not running in this office.</Hint>;
  if (!d) return <Hint>Looking…</Hint>;
  seen.rooms = d.rooms; seen.paused = d.paused;
  const working = d.rooms.filter(r => r.state === 'working');
  return (
    <Stack gap={2}>
      {d.paused.map(p => <Row key={p.room} gap={2}><Pill tone="asks">Paused for you</Pill><Grow><strong>{p.coworker || p.name}</strong> waits until you hand the room back.</Grow></Row>)}
      {working.slice(0, 4).map(r => <Row key={r.id} gap={2}><Avatar name={r.coworker || r.name} size={22} /><Grow><div className="watch-last">{(feed.lines.get(r.id) || r.last).slice(-1).map(l => l.text)[0] || r.title || r.name}</div></Grow></Row>)}
      {!working.length && !d.paused.length ? <Hint>Nobody is working right now.</Hint> : <Hint>{working.length === 1 ? 'One coworker is' : working.length + ' coworkers are'} working. Open to watch them all at once.</Hint>}
    </Stack>
  );
}

const WatchIcon = () => <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z" /><circle cx="12" cy="12" r="3" /></svg>;

registerApp({
  id: 'watch', name: 'Watch', icon: WatchIcon, order: 30, component: WatchApp, summary: WatchSummary, size: { w: 1080, h: 700 },
  badge: () => seen.paused.length,
  commands: (os) => [
    { id: 'watch:all', title: 'Watch everyone working', run: () => os.open('watch') },
    ...seen.rooms.filter(r => r.state === 'working' || r.paused).map(r => ({ id: 'watch:' + r.id, title: `Watch ${whose(r)}`, hint: r.paused ? 'Paused for you' : 'Watch', run: () => os.open('watch', r.id) })),
    ...seen.paused.map(p => ({ id: 'watch:back:' + p.room, title: `Hand back ${p.coworker ? p.coworker + '’s room' : 'the paused room'}`, hint: 'Watch', run: () => os.open('watch', p.room) })),
  ],
});
