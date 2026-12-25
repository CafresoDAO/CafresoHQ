/* Build: one place for a project. Its files, how its page looks, what
   coworkers are doing to it, what they know about it, and putting it online on
   the Internet Computer. Backend: cos/build.py. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, Avatar, Stack, Row, Grow, Hint, Label, Field, Input, TextArea, Select, Empty, Tabs, Sheet, Spinner, Banner, Loaded, StatePill, ago } from '../design/ui.jsx';
import { AppCard } from './online.jsx';
import { KnownBy } from './library_facts.jsx';
import { Terminal } from './build_terminal.jsx';
import './build.css';

const enc = encodeURIComponent;
const many = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;
const LIVE = ['waiting', 'working', 'asks'];
const REFUSED = { ready: false };

/* ---- all projects ---- */
function Projects({ os }) {
  const load = useLoad('/cos/build', { on: 'app.,room.kept,job.done', every: 20000 });
  const online = useLoad(os.has('chain') ? '/cos/chain/online' : '', { on: 'app.,door.' });
  const [making, setMaking] = useState(false);
  const ps = load.data ? load.data.projects : [];
  const apps = Object.fromEntries(((online.data || REFUSED).apps || []).map(a => [a.id, a]));
  const sorted = [...ps].sort((a, b) => b.icp - a.icp || b.changed - a.changed);
  return (
    <Page title="Build" sub="Your projects and your apps on the Internet Computer. Say what you want, watch it take shape, put it online."
          actions={<Button kind="primary" onClick={() => setMaking(true)}>New app</Button>}>
      <Loaded load={load}>
        {sorted.length ? <div className="build-grid">{sorted.map(p => {
          const a = apps[p.app];
          const low = a && a.cycles && a.cycles.low;
          return (
            <Card key={p.id} onPress={() => os.open('build', p.id)}>
              <Stack gap={2}>
                <Row gap={3}><span className={'build-mark' + (p.icp ? ' icp' : '')} aria-hidden="true">{p.name.charAt(0).toUpperCase()}</span>
                  <Grow><div className="build-name">{p.name}</div><Hint>{p.kind}</Hint></Grow>
                  {a && a.state === 'online' ? <Pill tone={low ? 'asks' : 'chain'}>{low ? 'Low on cycles' : 'Online'}</Pill> : a && a.state === 'waiting' ? <Pill tone="asks">Needs your yes</Pill> : null}</Row>
                {a && a.address ? <Hint>{a.address.replace(/^https?:\/\//, '')}</Hint> : <Hint>Changed {ago(p.changed)}</Hint>}
              </Stack>
            </Card>
          );
        })}</div> : <Empty title="No projects yet" action={<Button kind="primary" onClick={() => setMaking(true)}>Make your first app</Button>}>
          An app here is a folder on your computer. Coworkers build it with you, and one press puts it online on the Internet Computer.</Empty>}
      </Loaded>
      {making ? <NewApp os={os} onClose={() => setMaking(false)} /> : null}
    </Page>
  );
}

function NewApp({ os, onClose }) {
  const [name, setName] = useState('');
  const [want, setWant] = useState('');
  const [run, busy] = useAction();
  const make = async () => {
    const out = await run(() => api.post('/cos/build', { name }));
    if (!out) return;
    const p = out.project;
    if (want.trim() && os.has('runtime')) await run(() => os.give(want.trim(), { project: p.path }));
    onClose();
    os.open('build', p.id);
  };
  return (
    <Sheet title="New app" onClose={onClose} actions={<><Button onClick={onClose}>Not now</Button><Button kind="primary" disabled={busy || !name.trim()} onClick={make}>{want.trim() ? 'Make it and start' : 'Make it'}</Button></>}>
      <Field label="What it is called"><Input value={name} onChange={e => setName(e.target.value)} placeholder="Guest book" autoFocus /></Field>
      <Field label="What it should do" hint="A coworker starts on it in a room of its own. Leave this empty to start by yourself.">
        <TextArea value={want} onChange={e => setWant(e.target.value)} rows={4} placeholder="Visitors leave a message, and everyone sees the latest ones first." /></Field>
      <Hint>It is made as a folder on your computer. Nothing goes online until you press Put online and say yes.</Hint>
    </Sheet>
  );
}

/* ---- one project ---- */
function Project({ id, place, os }) {
  const load = useLoad('/cos/build/' + enc(id), { on: 'room.kept,project.saved,app.' });
  const online = useLoad(os.has('chain') ? '/cos/chain/online' : '', { on: 'app.,door.' });
  const lib = useLoad(os.has('kit') ? '/cos/kit' : '', { on: 'kit.' });
  const [want, setWant] = useState('');
  const d = load.data;
  const back = <Button kind="ghost" onClick={() => os.open('build', '')}>All projects</Button>;
  if (!d) return <Page title="Build" actions={back}><Loaded load={load} /></Page>;
  const p = d.project;
  const app = ((online.data || REFUSED).apps || []).find(a => a.id === p.app);
  const tab = place || (d.preview ? 'look' : 'files');
  const go = (t) => os.open('build', id + '/' + t);
  const tabs = [...(d.preview ? [['look', 'How it looks']] : []), ['files', `Files · ${d.files.length}${d.more ? '+' : ''}`], ['terminal', 'Terminal'],
                ...(lib.data ? [['knows', 'What coworkers know']] : []), ...(app ? [['online', 'Online']] : [])];
  return (
    <Page title={p.name} sub={p.kind + (app && app.address ? ' · ' + app.address.replace(/^https?:\/\//, '') : '')} actions={<>{back}
      {app && tab !== 'online' ? <Button kind={app.state === 'online' ? '' : 'primary'} onClick={() => go('online')}>{app.state === 'online' ? 'Online' : 'Put online'}</Button> : null}</>}>
      <div className="build-split">
        <div className="build-main">
          <Tabs value={tab} onChange={go} tabs={tabs} />
          {tab === 'look' && d.preview ? <Look src={d.preview} os={os} /> : null}
          {tab === 'files' ? <Files id={id} files={d.files} more={d.more} os={os} reload={load.reload} /> : null}
          {tab === 'terminal' ? <Terminal p={p} os={os} onAsk={os.has('runtime') ? setWant : null} /> : null}
          {tab === 'knows' && lib.data ? <KnownBy who={'project:' + p.name} d={lib.data} os={os} note={''} onNote={() => os.open('library', 'memory/project:' + p.name)}
            placeholder="Tell whoever works on this something" empty="Nothing yet. What you write here is told to every coworker who works on this project." /> : null}
          {tab === 'online' && app ? <AppCard app={app} os={os} reload={online.reload} /> : null}
        </div>
        <Beside p={p} os={os} want={want} setWant={setWant} />
      </div>
    </Page>
  );
}

/* The project's page, kept apart from the office: it can run, and reach nothing here. */
function Look({ src, os }) {
  const [n, setN] = useState(0);
  const [wide, setWide] = useState(true);
  const last = os.events.length ? os.events[os.events.length - 1] : null;
  useEffect(() => { if (last && (last.kind === 'room.kept' || last.kind === 'project.saved')) setN(x => x + 1); }, [last && last.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Stack gap={2}>
      <Row gap={2}><Grow><Hint>From your own folder, as it is now.</Hint></Grow>
        <Button small onClick={() => setWide(!wide)}>{wide ? 'As on a phone' : 'As on a computer'}</Button><Button small onClick={() => setN(n + 1)}>Load again</Button></Row>
      <div className={'build-look' + (wide ? '' : ' phone')}>
        {os.demo ? <iframe key={n} title="How it looks" sandbox="" srcDoc={DEMO_PAGE} />
          : <iframe key={n} title="How it looks" sandbox="allow-scripts allow-forms allow-popups allow-modals" src={src} />}
      </div>
    </Stack>
  );
}
const DEMO_PAGE = '<style>body{margin:0;font:16px/1.5 system-ui;background:#f7f4ff;color:#221c3a;display:grid;place-items:center;min-height:100vh}main{text-align:center;padding:24px}b{display:block;font-size:44px;letter-spacing:-1px}small{color:#6b6488}</style><main><small>ckBAT Pulse</small><b>0.1842 USD</b><p>4,218 holders, up 37 this week</p></main>';

/* ---- files ---- */
function Files({ id, files, more, os, reload }) {
  const [path, setPath] = useState('');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(null);           // { path, text, was, hash, why }
  const [run, busy] = useAction();
  const dirty = !!open && open.text !== open.was;
  const pick = async (next) => {
    if (dirty && !window.confirm(`Leave ${path} without saving what you changed?`)) return;
    const f = await run(() => api.get(`/cos/build/${enc(id)}/file?path=${enc(next)}`));
    if (f) { setPath(next); setOpen({ ...f, was: f.text }); }
  };
  const save = async () => {
    if (!dirty || busy) return;
    const text = open.text;
    const out = await run(() => api.post(`/cos/build/${enc(id)}/file`, { path, text, hash: open.hash }), 'Saved');
    if (out) { setOpen(o => ({ ...o, was: text, hash: out.hash })); reload(); }
  };
  const shown = files.filter(f => !q || f.path.toLowerCase().includes(q.toLowerCase())).slice(0, 400);
  return (
    <div className={'build-files' + (path ? ' open' : '')}>
      <nav aria-label="Files">
        <Input value={q} onChange={e => setQ(e.target.value)} placeholder="Find a file" aria-label="Find a file" />
        <div className="build-list">{shown.map((f, i) => {
          const at = f.path.lastIndexOf('/'), dir = f.path.slice(0, at + 1);
          const first = dir && (i === 0 || !shown[i - 1].path.startsWith(dir) || shown[i - 1].path.lastIndexOf('/') !== at);
          return <div key={f.path}>{first ? <small>{dir}</small> : null}
            <button type="button" className={dir ? 'in' : ''} aria-current={path === f.path} onClick={() => pick(f.path)}>{f.path.slice(at + 1)}</button></div>;
        })}</div>
        {more ? <Hint>There are more files than fit here. Find one by name.</Hint> : null}
      </nav>
      <section className="build-file">
        {open ? <>
          <Row gap={2}><Button small kind="ghost" className="build-back" onClick={() => { setPath(''); }}>Files</Button><Grow><b className="build-path">{path}</b></Grow>
            {dirty ? <Hint>Not saved</Hint> : null}<Button small kind="primary" disabled={!dirty || busy} onClick={save}>Save</Button></Row>
          {open.text === null ? <Empty title={open.why || 'This file cannot be shown here'}>It is still in your folder, and coworkers can use it.</Empty>
            : <Editor key={path} path={path} text={open.text} onChange={text => setOpen(o => ({ ...o, text }))} onSave={save} />}
        </> : <Empty title="Pick a file">Read it, change it, and save it in your own folder. Or tell a coworker what you want instead.</Empty>}
      </section>
    </div>
  );
}

/* A plain text box over a coloured copy of itself. */
const WORDS = /^(?:actor|async|await|break|case|catch|class|const|continue|def|do|elif|else|export|false|finally|fn|for|from|func|function|if|import|impl|in|let|loop|match|module|mut|new|null|object|persistent|private|pub|public|query|return|shared|stable|struct|switch|this|throw|true|try|type|use|var|while|None|True|False|self)$/;
const TOKEN = /(\/\*[\s\S]*?(?:\*\/|$)|<!--[\s\S]*?(?:-->|$))|("(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?|`(?:\\.|[^`\\])*`?)|(\b\d[\w.]*)|([A-Za-z_]\w*)/g;
function colours(text, hashes) {
  const out = [];
  let at = 0, n = 0;
  const line = hashes ? /#.*$|/ : /(?:^|[^:])\/\/.*$|/;
  for (const part of text.split(/(\n)/)) {
    if (part === '\n') { out.push('\n'); at = 0; continue; }
    const m = line.exec(part), cut = m && m[0] ? m.index : part.length;
    const code = part.slice(0, cut);
    at = 0;
    for (const t of code.matchAll(TOKEN)) {
      const kind = t[1] ? 'c' : t[2] ? 's' : t[3] ? 'n' : WORDS.test(t[4]) ? 'w' : '';
      if (!kind) continue;
      out.push(code.slice(at, t.index), <i key={n++} className={kind}>{t[0]}</i>);
      at = t.index + t[0].length;
    }
    out.push(code.slice(at));
    if (cut < part.length) out.push(<i key={n++} className="c">{part.slice(cut)}</i>);
  }
  return out;
}
function Editor({ path, text, onChange, onSave }) {
  const back = useRef(null);
  const plain = text.length > 120000 || /\.(md|txt|csv)$/i.test(path);
  const seen = useMemo(() => (plain ? text : colours(text, /\.(py|sh|toml|ya?ml|rb)$/i.test(path))), [text, path, plain]);
  const rows = text.split('\n').length;
  const key = (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') { e.preventDefault(); onSave(); }
  };
  const scroll = (e) => { back.current.scrollTop = e.target.scrollTop; back.current.scrollLeft = e.target.scrollLeft; };
  return (
    <div className="build-edit">
      <div className="build-code" ref={back} aria-hidden="true"><pre className="build-nums">{Array.from({ length: rows }, (_, i) => i + 1).join('\n')}</pre><pre>{seen}{'\n'}</pre></div>
      <textarea value={text} onChange={e => onChange(e.target.value)} onScroll={scroll} onKeyDown={key} wrap="off" spellCheck={false} autoCapitalize="off" autoCorrect="off" aria-label={'The text of ' + path} />
    </div>
  );
}

/* ---- the coworkers' side ---- */
function Beside({ p, os, want, setWant }) {
  const work = useLoad(os.has('runtime') ? '/cos/work' : '', { on: 'job.,door.', every: 5000 });
  const rooms = useLoad(os.has('rooms') ? '/cos/rooms' : '', { on: 'room.' });
  const [who, setWho] = useState('');
  const [run, busy] = useAction();
  if (!os.has('runtime')) return null;
  const jobs = work.data ? [...work.data.jobs, ...work.data.waiting].filter(j => j.project === p.name).sort((a, b) => LIVE.includes(b.state) - LIVE.includes(a.state) || (b.started || b.queued) - (a.started || a.queued)).slice(0, 6) : [];
  const ready = rooms.data ? rooms.data.rooms.filter(r => (r.project === p.path || (os.demo && r.name === p.name)) && r.changes && r.changes.files && r.state !== 'kept' && r.state !== 'thrown_away') : [];
  const ask = async () => { if (await run(() => os.give(want, { project: p.path, coworker: who }))) setWant(''); };
  return (
    <aside className="build-side" aria-label="Coworkers on this project">
      <Card><Stack gap={2}>
        <Label>What should change?</Label>
        <TextArea value={want} onChange={e => setWant(e.target.value)} rows={3} placeholder="Add a chart of the last 30 days" aria-label="What should change"
                  onKeyDown={e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && want.trim()) ask(); }} />
        <Row gap={2}><Grow><Select value={who} onChange={e => setWho(e.target.value)} aria-label="Who does it">
          <option value="">Whoever is free</option>{(work.data ? work.data.coworkers : []).map(c => <option key={c.name}>{c.name}</option>)}</Select></Grow>
          <Button kind="primary" disabled={busy || !want.trim()} onClick={ask}>Ask</Button></Row>
        <Hint>They work on a copy. Your files change when you keep it.</Hint>
      </Stack></Card>
      {ready.map(r => (
        <Banner key={r.id} action={<Button small kind="primary" onClick={() => os.open('rooms', r.id)}>Look and keep</Button>}>
          {r.coworker || 'A coworker'} has {many(r.changes.files, 'changed file')} for you.</Banner>
      ))}
      {jobs.length ? <Stack gap={1}><Label>Work on this</Label>{jobs.map(j => (
        <button key={j.id} type="button" className="build-job" onClick={() => os.open('work', j.id)}>
          <Avatar name={j.coworker || 'Coworker'} size={24} /><span className="c-grow"><b>{j.title}</b><small>{j.state === 'working' && j.doing ? j.doing : j.coworker}</small></span><StatePill state={j.state} /></button>
      ))}</Stack> : null}
      {work.loading ? <Spinner /> : null}
    </aside>
  );
}

function BuildApp({ params, os }) {
  const [id, place] = String(params || '').split('/');
  return id ? <Project key={id} id={id} place={place} os={os} /> : <Projects os={os} />;
}

const BuildIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="m12 3 8 4.500v9L12 21l-8-4.500v-9z" /><path d="m4 7.500 8 4.500 8-4.500M12 12v9" />
  </svg>
);
registerApp({
  id: 'build', name: 'Build', tab: 'Projects', icon: BuildIcon, order: 55, component: BuildApp, size: { w: 1240, h: 780 },
  commands: (os) => [
    { id: 'build:all', title: 'Open my projects', hint: 'Build', run: () => os.open('build') },
  ],
});
