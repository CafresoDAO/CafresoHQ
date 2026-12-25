/* Work: everyone at work, what waits, plans, and one job's page.
   Owned by the runtime piece (cos/runtime.py). */
import { useEffect, useMemo, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, StatePill, Avatar, Stack, Row, Grow, Hint, Label, Field, Input, TextArea, Select, Toggle,
         Meter, Empty, Tabs, Sheet, Banner, Loaded, money, clock } from '../design/ui.jsx';
import { DoorCard } from '../shell/shell.jsx';
import { JobNotes } from './library_facts.jsx';
import { Talk } from './work_talk.jsx';
import { KeepSheet, keepRoom } from './rooms.jsx';
import { Repeats, RepeatSheet } from './work_repeats.jsx';
import './work.css';

const OVER = ['done', 'failed', 'stopped', 'interrupted'];
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;
function lasted(from, to) {
  if (!from) return '';
  const s = Math.max(0, ((to || Date.now()) - from) / 1000);
  if (s < 60) return plural(Math.round(s), 'second');
  if (s < 3600) return plural(Math.round(s / 60), 'minute');
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}
const lineOf = (j) => j.needs || j.error || (j.state === 'waiting' ? j.why : '') || (OVER.includes(j.state) ? j.summary : j.doing) || '';
const whenOf = (j) => j.state === 'waiting' ? '' : OVER.includes(j.state) ? `took ${lasted(j.started, j.ended)}` : `for ${lasted(j.started)}`;
const roomWords = (j) => j.room_state === 'kept' ? 'Room kept' : j.room_state === 'thrown_away' ? 'Room thrown away' : j.room ? 'In a room' : '';

function JobCard({ job, os, who = true }) {
  return (
    <button type="button" className={'work-job ' + job.state} onClick={() => os.open('work', job.id)}
            aria-label={`${job.title}, ${job.coworker || 'a coworker'}`}>
      <Row gap={2}><StatePill state={job.state} /><Grow />{whenOf(job) ? <Hint>{whenOf(job)}</Hint> : null}</Row>
      <div className="work-job-title">{job.title}</div>
      {lineOf(job) ? <div className="work-job-line">{lineOf(job)}</div> : null}
      <div className="work-job-foot">
        {who && job.coworker ? <><Avatar name={job.coworker} size={18} /><span>{job.coworker}</span></> : null}
        {job.brain ? <span>{who && job.coworker ? '· ' : ''}{job.brain}</span> : null}
        <Grow />
        {job.cost.amount ? <span>{money(job.cost.amount, job.cost.currency)}</span> : null}
        {roomWords(job) ? <span className="work-chip">{roomWords(job)}</span> : null}
        {job.plan_title ? <span className="work-chip">{job.plan_title}</span> : null}
      </div>
    </button>
  );
}

function Lanes({ data, os, onNew, onHire, onChange }) {
  const active = [...data.jobs.filter(j => !OVER.includes(j.state)), ...data.waiting];
  const named = new Set(data.coworkers.map(c => c.name.toLowerCase()));
  const others = active.filter(j => !named.has((j.coworker || '').toLowerCase()));
  if (!data.coworkers.length && !others.length) {
    return <Empty title="Nobody is at work yet" action={<Row gap={2}><Button kind="primary" onClick={onHire}>Hire a coworker</Button><Button onClick={onNew}>Give someone a job</Button></Row>}>
      Hire someone with a name and a way of working, or just start a job. Whoever takes it shows up here, with what they are doing and what it costs.</Empty>;
  }
  return (
    <div className="work-lanes">
      {data.coworkers.map(c => {
        const mine = active.filter(j => (j.coworker || '').toLowerCase() === c.name.toLowerCase());
        return (
          <div key={c.name} className="work-lane">
            <div className="work-who">
              <Avatar name={c.name} size={40} />
              <Grow>
                <button type="button" className="work-name" title={`Change ${c.name}`} onClick={() => onChange(c)}><strong>{c.name}</strong></button>
                <Hint>{[c.role, c.brain].filter(Boolean).join(' · ')}</Hint>
                <Row gap={2} style={{ marginTop: 4 }}>
                  {c.state === 'free' ? <Pill>Free</Pill> : <StatePill state={c.state} />}
                  <Button small kind="ghost" onClick={() => os.open('work', 'talk/' + c.name)}>Talk</Button>
                  {c.cost_today.amount ? <Hint>{money(c.cost_today.amount)} today</Hint> : null}
                </Row>
              </Grow>
            </div>
            <div className="work-lane-jobs">
              {mine.map(j => <JobCard key={j.id} job={j} os={os} who={false} />)}
              {!mine.length ? <div className="work-free">Nothing to do right now. <Button small kind="ghost" onClick={() => onNew(c.name)}>Give {c.name} a job</Button></div> : null}
            </div>
          </div>
        );
      })}
      {others.length ? (
        <div className="work-lane">
          <div className="work-who"><Avatar name="?" size={40} /><Grow><strong>Others</strong><Hint>Jobs started elsewhere in the office</Hint></Grow></div>
          <div className="work-lane-jobs">{others.map(j => <JobCard key={j.id} job={j} os={os} />)}</div>
        </div>
      ) : null}
    </div>
  );
}

/* Hiring, and changing how someone works. What a coworker knows is kept under
   its name in the Library, so a name is chosen once. */
const JOBS = [
  ['Web builder', 'Build pages that are simple, quick and readable on a phone. Look at the page in a browser before you say it is done.'],
  ['Internet Computer builder', 'Build and change apps for the Internet Computer. Run the tests before you say it is done, and keep an eye on what the app will cost to run.'],
  ['Researcher', 'Find things out. Say where each fact comes from, and say plainly what you could not find.'],
  ['Reviewer', 'Read other people’s work closely, run the tests, and list what is wrong with the most serious first. Change nothing unless asked.'],
  ['Writer', 'Write short, plain sentences. Check every name, number and date against the source.'],
];
const NAMES = ['Mara', 'Otto', 'Vera', 'Kai', 'Nora', 'Leo', 'Ines', 'Hugo', 'Tess', 'Milo', 'Ada', 'Finn'];
export function Coworker({ mate, people, os, onClose }) {
  const [run, busy] = useAction();
  const [name, setName] = useState(mate ? mate.name : NAMES.find(n => !people.some(p => p.name.toLowerCase() === n.toLowerCase())) || '');
  const [role, setRole] = useState(mate ? mate.role : '');
  const [how, setHow] = useState(mate ? mate.how || '' : '');
  const ais = useLoad(os.has('brains') || os.demo ? '/cos/brains' : '');
  const list = ais.data ? ais.data.brains.filter(b => b.found !== false) : [];
  const now = (mate && ais.data && (ais.data.coworkers.find(c => c.name === mate.name) || {}).brain) || '';
  const [brain, setBrain] = useState(null);
  const [sure, setSure] = useState(false);
  const save = async () => {
    const out = await run(async () => {
      const r = await api.post('/cos/work/coworkers', { name, role, how, new: !mate });
      if (brain !== null && brain !== now) await api.post('/cos/brains/coworkers/' + encodeURIComponent(name.trim()), { brain });
      return r;
    }, mate ? 'Saved' : `${name.trim()} works here now`);
    if (out) onClose(out);
  };
  const letGo = () => run(() => api.post(`/cos/work/coworkers/${encodeURIComponent(mate.name)}/remove`), `${mate.name} no longer works here`).then(out => out && onClose(out));
  return (
    <Sheet title={mate ? `Change ${mate.name}` : 'Hire a coworker'} onClose={onClose} actions={<>
      {mate ? <Button kind="danger" disabled={busy} onClick={() => (sure ? letGo() : setSure(true))}>{sure ? `Yes, let ${mate.name} go` : 'Let go'}</Button> : null}<Grow />
      <Button onClick={() => onClose()}>Not now</Button>
      <Button kind="primary" disabled={busy || !name.trim()} onClick={save}>{mate ? 'Save' : 'Hire'}</Button></>}>
      {sure ? <Banner tone="info">What {mate.name} knows stays in the Library, and finished jobs stay in Work. Hire someone called {mate.name} again to pick it all up.</Banner> : null}
      {mate ? null : <Field label="What for"><div className="work-roles">{JOBS.map(([r, h]) => (
        <button key={r} type="button" className="work-role" aria-pressed={role === r} onClick={() => { setRole(r); setHow(h); }}>{r}</button>))}</div></Field>}
      <div className="work-two">
        {mate ? null : <Field label="Name"><Input value={name} maxLength={40} onChange={e => setName(e.target.value)} /></Field>}
        <Field label="Role"><Input value={role} maxLength={80} onChange={e => setRole(e.target.value)} placeholder="Web builder" /></Field>
      </div>
      <Field label="How they should work" hint="Told before every job, on any AI."><TextArea rows={4} maxLength={2000} value={how} onChange={e => setHow(e.target.value)} placeholder="Keep it simple. Show me before you change anything I wrote myself." /></Field>
      {list.length ? <Field label="Which AI they start on"><Select value={brain === null ? now : brain} onChange={e => setBrain(e.target.value)}>
        <option value="">Follows your list</option>
        {list.map(b => <option key={b.id} value={b.id}>{b.label}</option>)}
      </Select></Field> : null}
    </Sheet>
  );
}

function Board({ data, os }) {
  const cols = [
    ['Waiting', data.waiting],
    ['Working', data.jobs.filter(j => j.state === 'working' || j.state === 'paused')],
    ['Needs you', data.jobs.filter(j => j.state === 'asks' || j.state === 'interrupted')],
    ['Finished today', data.jobs.filter(j => ['done', 'failed', 'stopped'].includes(j.state))],
  ];
  return (
    <div className="work-board">
      {cols.map(([name, list]) => (
        <section key={name} className="work-col" aria-label={name}>
          <div className="work-col-head"><Label>{name}</Label><Hint>{list.length}</Hint></div>
          {list.map(j => <JobCard key={j.id} job={j} os={os} />)}
          {!list.length ? <Hint>Nothing here.</Hint> : null}
        </section>
      ))}
    </div>
  );
}

/* A plan as a small graph: a column for each wave of steps, a line from each step to the ones that wait for it. */
function PlanGraph({ plan, os }) {
  const W = 216, H = 64, GX = 44, GY = 12;
  const placed = useMemo(() => {
    const depth = {}, byKey = Object.fromEntries(plan.steps.map(s => [s.key, s]));
    const d = (k, seen = []) => depth[k] ?? (depth[k] = seen.includes(k) ? 0 : Math.max(-1, ...(byKey[k]?.after || []).filter(a => byKey[a]).map(a => d(a, [...seen, k]))) + 1);
    const rows = {};
    return plan.steps.map(s => { const col = d(s.key); const row = rows[col] = (rows[col] ?? -1) + 1; return { ...s, x: col * (W + GX), y: row * (H + GY) }; });
  }, [plan]);
  if (os.phone) {
    return (
      <div className="work-steps">
        {plan.steps.map(s => (
          <button key={s.key} type="button" className={'work-job ' + s.state} onClick={() => os.open('work', s.job)}>
            <Row gap={2}><StatePill state={s.state} /><Grow /><Hint>{s.coworker}</Hint></Row>
            <div className="work-job-title">{s.title}</div>
            {s.after.length ? <div className="work-job-line">After {s.after.map(a => `“${(plan.steps.find(x => x.key === a) || {}).title || a}”`).join(' and ')}</div> : null}
            {s.error || s.needs || s.doing ? <div className="work-job-line">{s.error || s.needs || s.doing}</div> : null}
          </button>
        ))}
      </div>
    );
  }
  const at = Object.fromEntries(placed.map(s => [s.key, s]));
  const width = Math.max(...placed.map(s => s.x)) + W, height = Math.max(...placed.map(s => s.y)) + H;
  return (
    <div className="work-graph" role="list" aria-label={`Steps of ${plan.title}`}>
      <div style={{ position: 'relative', width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          {placed.flatMap(s => s.after.filter(a => at[a]).map(a => {
            const x1 = at[a].x + W, y1 = at[a].y + H / 2, x2 = s.x, y2 = s.y + H / 2, mid = (x1 + x2) / 2;
            return <path key={a + '>' + s.key} className={at[a].state === 'done' ? 'done' : ''} d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`} />;
          }))}
        </svg>
        {placed.map(s => (
          <button key={s.key} type="button" role="listitem" className={'work-node ' + s.state} style={{ left: s.x, top: s.y, width: W, height: H }}
                  onClick={() => os.open('work', s.job)} title={s.error || s.why || s.doing || s.title}>
            <Row gap={2}><Avatar name={s.coworker} size={18} /><strong className="c-grow">{s.title}</strong></Row>
            <span>{s.coworker} · {s.state === 'working' ? (s.doing || 'working') : s.state === 'asks' ? 'needs your yes' : s.state === 'done' ? `done in ${lasted(s.started, s.ended)}`
              : s.state === 'waiting' ? (s.looks_only ? 'waits, then only looks' : 'waits its turn') : s.state === 'failed' ? 'did not work' : s.state === 'interrupted' ? 'interrupted' : 'not started'}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/* What the room holds is read when Keep is pressed, and that is what the yes is for. */
function RoomButtons({ room, state, over, os, run, busy, what = 'job' }) {
  const [ask, setAsk] = useState(null);         // the room and its changes, as GET /cos/rooms/<id> gave them
  const [look, looking] = useAction();
  const press = async () => { const out = await look(() => api.get('/cos/rooms/' + encodeURIComponent(room))); if (out) setAsk(out); };
  const keep = async () => { await run(() => keepRoom(room, ask.changes), 'The changes are in your project'); setAsk(null); };
  if (!room || !os.has('rooms')) return null;
  if (state) return <Hint>{state === 'kept' ? 'You kept this room’s changes.' : 'This room was thrown away.'}</Hint>;
  return (
    <Row gap={2} wrap>
      <Button small onClick={() => os.open('rooms', room)}>Look inside the room</Button>
      {!over ? <Button small onClick={() => os.open('watch', room)}>Watch</Button> : null}
      {over ? <Button small kind="primary" disabled={busy || looking} onClick={press}>Keep the changes</Button> : null}
      {over ? <Button small kind="danger" disabled={busy} onClick={() => run(() => api.post(`/cos/rooms/${room}/throw-away`), 'The room is gone')}>Throw this room away</Button> : null}
      {!over ? <Hint>You can keep or throw away the room when the {what} is over.</Hint> : null}
      {ask ? <KeepSheet room={ask.room} changes={ask.changes} busy={busy} onClose={() => setAsk(null)} onKeep={keep}
                        onLook={() => { setAsk(null); os.open('rooms', room); }} /> : null}
    </Row>
  );
}

function Plans({ data, os, onNew, focus }) {
  const [run, busy] = useAction();
  if (!data.plans.length) {
    return <Empty title="No plans today" action={<Button kind="primary" onClick={onNew}>Make a plan</Button>}>
      A plan splits one request across several coworkers: one builds it, one reviews it, one writes the note. Steps run side by side when they can.</Empty>;
  }
  return (
    <Stack gap={4}>
      {data.plans.map(p => {
        const over = ['done', 'failed', 'stopped'].includes(p.state);
        return (
          <Card key={p.id} className="work-plan" style={focus === p.id ? { borderColor: 'var(--accent)' } : undefined}>
            <Row gap={3} wrap>
              <Grow style={{ flexBasis: 180 }}><strong style={{ fontSize: 'var(--t-lg)' }}>{p.title}</strong>
                <Hint>{[p.project, p.says, p.cost.amount ? money(p.cost.amount) : ''].filter(Boolean).join(' · ')}</Hint></Grow>
              <StatePill state={p.state} />
              {!over ? <Button small kind="danger" disabled={busy} onClick={() => run(() => api.post(`/cos/work/plans/${p.id}/stop`), 'The plan is stopped')}>Stop this plan</Button> : null}
            </Row>
            <PlanGraph plan={p} os={os} />
            <RoomButtons room={p.room} state={p.room_state} over={over} os={os} run={run} busy={busy} what="plan" />
          </Card>
        );
      })}
    </Stack>
  );
}

function Finished({ data, os }) {
  const list = data.jobs.filter(j => OVER.includes(j.state));
  if (!list.length) return <Empty title="Nothing has finished today">Jobs that end today are listed here, with what they cost and what became of their rooms.</Empty>;
  return <div className="work-lane-jobs">{list.map(j => <JobCard key={j.id} job={j} os={os} />)}</div>;
}

function NewJob({ data, os, onClose, who }) {
  const [run, busy] = useAction();
  const [prompt, setPrompt] = useState('');
  const [coworker, setCoworker] = useState(who || (data.coworkers[0] || {}).name || '');
  const [project, setProject] = useState((data.projects[0] || {}).path || '');
  const [brain, setBrain] = useState('');
  const [room, setRoom] = useState(true);
  const go = async () => {
    const out = await run(() => api.post('/cos/work/jobs', { prompt, coworker, project, brain: brain || undefined, room }), 'The job is on its way');
    if (out) { onClose(); os.open('work', out.job.id); }
  };
  return (
    <Sheet title="New job" onClose={onClose} actions={<>
      <Button onClick={onClose}>Not now</Button>
      <Button kind="primary" disabled={busy || !prompt.trim()} onClick={go}>Start the job</Button></>}>
      <Field label="What should be done?"><TextArea rows={4} autoFocus value={prompt} onChange={e => setPrompt(e.target.value)} placeholder="Rebuild the pricing page with three plans side by side" /></Field>
      <div className="work-two">
        <Field label="Who does it">
          <Select value={coworker} onChange={e => setCoworker(e.target.value)}>
            {data.coworkers.map(c => <option key={c.name} value={c.name}>{c.name}{c.role ? ` · ${c.role}` : ''}</option>)}
            <option value="">Whoever is free</option>
          </Select>
        </Field>
        <Field label="In which project">
          <Select value={project} onChange={e => setProject(e.target.value)}>
            {data.projects.map(p => <option key={p.path} value={p.path}>{p.name}</option>)}
            <option value="">A new, empty folder</option>
          </Select>
        </Field>
      </div>
      <Field label="With which AI" hint="Leave it, and the coworker uses their usual one.">
        <Select value={brain} onChange={e => setBrain(e.target.value)}>
          <option value="">Their usual AI</option>
          {data.ais.map(a => <option key={a.id} value={a.id} disabled={!a.ready}>{a.label}{a.ready ? '' : ' (not answering)'}</option>)}
        </Select>
      </Field>
      {data.rooms && project ? (
        <Row gap={3}><Toggle label="Work in a room of its own" checked={room} onChange={e => setRoom(e.target.checked)} />
          <Grow><strong>Work in a room of its own</strong><Hint>{room ? 'Your project is copied in. Nothing changes in the real one until you keep the room.'
            : 'The coworker changes your real project, and asks before each change.'}</Hint></Grow></Row>
      ) : <Hint>{project ? 'Rooms are not running in this office, so the coworker works in the project itself and asks before each change.'
        : 'With no project there is nothing to copy, so the job gets a new folder of its own.'}</Hint>}
    </Sheet>
  );
}

const blank = (n, who) => ({ key: 's' + n, prompt: '', coworker: who || '', after: [], changes: true });
function NewPlan({ data, os, onClose }) {
  const [run, busy] = useAction();
  const names = data.coworkers.map(c => c.name);
  const [title, setTitle] = useState('');
  const [project, setProject] = useState((data.projects[0] || {}).path || '');
  const [steps, setSteps] = useState([blank(1, names[0])]);
  const set = (i, patch) => setSteps(ss => ss.map((s, n) => n === i ? { ...s, ...patch } : s));
  const example = () => {
    setTitle(t => t || 'Build it, review it, write the note');
    setSteps([
      { key: 's1', prompt: 'Build it: ', coworker: names[0] || '', after: [], changes: true },
      { key: 's2', prompt: 'Review what was built and list anything that is wrong.', coworker: names[names.length - 1] || '', after: ['s1'], changes: false },
      { key: 's3', prompt: 'Write a short note for members about what is new.', coworker: names[2] || names[0] || '', after: ['s2'], changes: true },
    ]);
  };
  const ready = steps.some(s => s.prompt.trim());
  const go = async () => {
    const out = await run(() => api.post('/cos/work/plans', { title, project, steps: steps.filter(s => s.prompt.trim()) }), 'The plan has started');
    if (out) { onClose(); os.open('work', out.plan.id); }
  };
  return (
    <Sheet title="New plan" onClose={onClose} actions={<>
      <Button kind="ghost" onClick={example}>Fill in an example</Button><Grow />
      <Button onClick={onClose}>Not now</Button>
      <Button kind="primary" disabled={busy || !ready} onClick={go}>Start the plan</Button></>}>
      <Hint>Each step goes to one coworker. A step starts when the steps it comes after are done, and steps that do not wait for each other run side by side.</Hint>
      <div className="work-two">
        <Field label="Name of the plan"><Input value={title} onChange={e => setTitle(e.target.value)} placeholder="Spring offer page" /></Field>
        <Field label="In which project">
          <Select value={project} onChange={e => setProject(e.target.value)}>
            {data.projects.map(p => <option key={p.path} value={p.path}>{p.name}</option>)}
            <option value="">A new, empty folder</option>
          </Select>
        </Field>
      </div>
      {steps.map((s, i) => (
        <div key={s.key} className="work-step-edit">
          <Row gap={2}><Label>Step {i + 1}</Label><Grow />
            {steps.length > 1 ? <Button small kind="ghost" onClick={() => setSteps(ss => ss.filter((_, n) => n !== i).map(x => ({ ...x, after: x.after.filter(a => a !== s.key) })))}>Remove this step</Button> : null}</Row>
          <TextArea rows={2} aria-label={`What step ${i + 1} does`} value={s.prompt} onChange={e => set(i, { prompt: e.target.value })} placeholder="What should be done in this step?" />
          <div className="work-two">
            <Field label="Who does it">
              <Select value={s.coworker} onChange={e => set(i, { coworker: e.target.value })}>
                {names.map(n => <option key={n} value={n}>{n}</option>)}<option value="">Whoever is free</option>
              </Select>
            </Field>
            <Field label="What it may do">
              <Select value={s.changes ? 'yes' : 'no'} onChange={e => set(i, { changes: e.target.value === 'yes' })}>
                <option value="yes">Change files</option><option value="no">Only look, and say what it found</option>
              </Select>
            </Field>
          </div>
          {i > 0 ? (
            <div className="work-after"><Label>Starts after</Label>
              {steps.slice(0, i).map((o, n) => (
                <label key={o.key}><input type="checkbox" checked={s.after.includes(o.key)}
                  onChange={e => set(i, { after: e.target.checked ? [...s.after, o.key] : s.after.filter(a => a !== o.key) })} /> Step {n + 1}</label>
              ))}
              {!s.after.length ? <Hint>Nothing: it starts right away, beside the others.</Hint> : null}
            </div>
          ) : null}
        </div>
      ))}
      {steps.length < 12 ? <Button onClick={() => setSteps(ss => [...ss, { ...blank(Math.max(...ss.map(x => +x.key.slice(1) || 0)) + 1, names[ss.length % Math.max(1, names.length)]), after: [ss[ss.length - 1].key] }])}>Add a step</Button> : null}
    </Sheet>
  );
}

function HandOver({ job, data, onClose, run, busy }) {
  const mates = data.coworkers.filter(c => c.name !== job.coworker);
  const others = data.ais.filter(a => a.ready && a.label !== job.brain);
  const [to, setTo] = useState((mates[0] || {}).name || (others[0] || {}).id || '');
  return (
    <Sheet title="Hand this job over" onClose={onClose} actions={<>
      <Button onClick={onClose}>Not now</Button>
      <Button kind="primary" disabled={busy || !to} onClick={async () => { if (await run(() => api.post(`/cos/work/jobs/${job.id}/hand-over`, { to }), 'Handed over')) onClose(); }}>Hand it over</Button></>}>
      <Hint>Whoever takes it carries on in the same {job.room ? 'room' : 'folder'}, and is told what was done so far.</Hint>
      <Field label="Who carries on">
        <Select value={to} onChange={e => setTo(e.target.value)}>
          {mates.length ? <optgroup label="Another coworker">{mates.map(c => <option key={c.name} value={c.name}>{c.name}{c.brain ? ` · ${c.brain}` : ''}</option>)}</optgroup> : null}
          {others.length ? <optgroup label={`${job.coworker || 'The same coworker'}, on another AI`}>{others.map(a => <option key={a.id} value={a.id}>{a.label}</option>)}</optgroup> : null}
        </Select>
      </Field>
      {!mates.length && !others.length ? <Banner tone="info">There is nobody else ready to take it. Connect another AI first.</Banner> : null}
    </Sheet>
  );
}

function FeedRow({ row }) {
  const bad = row.kind === 'did' && row.ok === false || row.kind === 'end' && !row.good;
  return (
    <div className={'work-feed-row ' + row.kind + (bad ? ' bad' : '')}>
      <time>{clock(row.at)}</time><i aria-hidden="true" />
      <div>
        {row.kind === 'said' ? <div className="work-said">{row.text}</div>
          : row.kind === 'plan' ? <Stack gap={1}><strong>{row.text}</strong>{row.steps.map((s, i) => <div key={i}>{s.done ? '✓' : '○'} {s.text}</div>)}</Stack>
            : <div>{row.kind === 'did' ? row.text.charAt(0).toUpperCase() + row.text.slice(1) : row.text}{row.kind === 'did' && row.ok === false ? ' (this did not work)' : ''}
              {row.kind === 'asked' && row.answer ? <Hint>{row.answer}</Hint> : null}</div>}
        {row.detail && row.kind !== 'asked' ? <div className="work-detail">{row.detail}</div> : null}
      </div>
    </div>
  );
}

function JobPage({ id, os }) {
  const load = useLoad('/cos/work/jobs/' + id, { on: 'job.,room.,door.', every: 2500 });
  const all = useLoad('/cos/work', { on: 'job.' });
  const [run, busy] = useAction();
  const [handing, setHanding] = useState(false);
  const act = (path, done, body) => run(() => api.post(`/cos/work/jobs/${id}/${path}`, body).then(load.reload), done);
  const back = <Button kind="ghost" onClick={() => os.open('work', '')}>Back to everyone</Button>;
  if (load.error && !load.data) return <Page title="This job" actions={back}><Banner tone="bad">{load.error}</Banner></Page>;
  if (!load.data) return <Page title="This job" actions={back}><Loaded load={load} /></Page>;
  const { job, feed, typing, ask, plan } = load.data;
  if (job.talk) return <Talk key={job.coworker} name={job.coworker} os={os} Change={Coworker} />;
  const over = OVER.includes(job.state);
  const doors = os.doors.filter(d => d.job === job.id);
  const answer = (yes) => run(() => (os.demo ? api.post(`/cos/work/jobs/${id}/answer`, { yes }) : os.answer({ id: ask.id, approval: ask.id }, yes)).then(load.reload), yes ? 'You said yes' : 'You said no');
  return (
    <Page title={job.title} sub={[job.coworker, job.brain, job.project].filter(Boolean).join(' · ')} actions={<>
      {back}
      {job.can.hand_over ? <Button disabled={busy} onClick={() => setHanding(true)}>Hand over</Button> : null}
      {job.can.again ? <Button kind="primary" disabled={busy} onClick={() => act('again', 'Back in line')}>{job.state === 'interrupted' ? 'Carry on' : 'Try again'}</Button> : null}
      {job.state === 'waiting' ? <Button disabled={busy} onClick={() => act('first', 'It goes first')}>Start it first</Button> : null}
      {job.can.stop ? <Button kind="danger" disabled={busy} onClick={() => act('stop', 'Stopped')}>Stop this job</Button> : null}
    </>}>
      {job.error ? <Banner tone="bad">{job.error}</Banner> : null}
      {job.state === 'waiting' && job.why ? <Banner tone="info">{job.why}</Banner> : null}
      {ask ? (
        <div className="work-ask" role="alert">
          <strong>{job.needs || 'This job needs your yes'}</strong>
          {ask.detail ? <pre>{ask.detail}</pre> : null}
          <Row gap={2} style={{ justifyContent: 'flex-end' }}>
            <Button disabled={busy} onClick={() => answer(false)}>No</Button>
            <Button kind="primary" disabled={busy} onClick={() => answer(true)}>Yes, go ahead</Button>
          </Row>
        </div>
      ) : null}
      {doors.map(d => <DoorCard key={d.id} door={d} os={os} />)}
      <Card flat>
        <div className="work-facts">
          <div className="work-fact"><Label>Now</Label><div><StatePill state={job.state} /></div>
            <Hint>{job.state === 'waiting' ? 'Not started yet' : over ? `Took ${lasted(job.started, job.ended)}` : `For ${lasted(job.started)}`}</Hint></div>
          <div className="work-fact"><Label>Cost</Label><strong>{job.cost.amount ? money(job.cost.amount, job.cost.currency) : 'Nothing'}</strong><Hint>{job.cost_says}</Hint></div>
          <div className="work-fact"><Label>Steps</Label><strong>{job.steps}</strong>
            <Hint>{job.tries > 1 ? `In ${plural(job.tries, 'try', 'tries')}` : job.changes ? plural(job.changes, 'file') + ' changed' : 'So far'}</Hint></div>
          {plan ? <div className="work-fact"><Label>Part of</Label><button type="button" className="c-btn ghost small" style={{ justifyContent: 'flex-start', padding: 0 }}
            onClick={() => os.open('work', plan.id)}>{plan.title}</button><Hint>{plan.says}</Hint></div> : null}
        </div>
      </Card>
      {job.room ? (
        <Card flat><Stack gap={2}><Label>Its room</Label>
          {plan ? <Hint>This step works in the room of the plan “{plan.title}”. Keep it or throw it away from the plan.</Hint> : null}
          {os.has('rooms') ? (plan ? <Row gap={2}><Button small onClick={() => os.open('rooms', job.room)}>Look inside the room</Button>{!over ? <Button small onClick={() => os.open('watch', job.room)}>Watch</Button> : null}</Row>
            : <RoomButtons room={job.room} state={job.room_state} over={over} os={os} run={(fn, done) => run(() => fn().then(load.reload), done)} busy={busy} />)
            : <Hint>Rooms are not running in this office right now.</Hint>}
        </Stack></Card>
      ) : job.can.undo ? (
        <Card flat><Row gap={3} wrap><Grow><strong>This job changed {plural(job.changes, 'file')} in the project itself</strong><Hint>It did not work in a room. You can put the files back as they were.</Hint></Grow>
          <Button disabled={busy} onClick={() => act('undo', 'The files are back as they were')}>Put the files back</Button></Row></Card>
      ) : null}
      {os.has('kit') ? <JobNotes id={job.id} os={os} /> : null}
      <Stack gap={2}>
        <Label>What happened</Label>
        {feed.length ? <div className="work-feed">{feed.map((row, i) => <FeedRow key={i} row={row} />)}</div> : <Hint>{job.state === 'waiting' ? 'Nothing yet. It has not started.' : 'Nothing to show yet.'}</Hint>}
        {typing ? <div className="work-typing" aria-live="polite">{typing}</div> : null}
      </Stack>
      {handing && all.data ? <HandOver job={job} data={all.data} onClose={() => { setHanding(false); load.reload(); }} run={run} busy={busy} /> : null}
    </Page>
  );
}

function WorkApp({ params, os }) {
  const isJob = params && !['new', 'new-plan', 'hire', 'plans', 'board', 'finished', 'repeats'].includes(params) && !params.startsWith('plan_');
  if (!os.has('runtime') && os.about.version) {
    return <Page title="Work"><Empty title="Jobs cannot run right now">The part of the office that runs jobs did not start. Close CafresoHQ and open it again. Your coworkers and their rooms are safe.</Empty></Page>;
  }
  if (params.startsWith('talk/')) return <Talk key={params} name={decodeURIComponent(params.slice(5))} os={os} Change={Coworker} />;
  return isJob ? <JobPage key={params} id={params} os={os} /> : <Everyone params={params} os={os} />;
}

function Everyone({ params, os }) {
  const load = useLoad('/cos/work', { on: 'job.,budget.,room.,door.,people.', every: 5000 });
  const [run, busy] = useAction();
  const [tab, setTab] = useState(params === 'board' ? 'board' : params === 'finished' || params === 'repeats' ? params : params.startsWith('plan') ? 'plans' : 'lanes');
  const [sheet, setSheet] = useState(params === 'new' ? { kind: 'job' } : params === 'new-plan' ? { kind: 'plan' } : params === 'hire' ? { kind: 'hire' } : null);
  useEffect(() => {
    if (params === 'new') setSheet({ kind: 'job' });
    else if (params === 'new-plan') setSheet({ kind: 'plan' });
    else if (params === 'hire') setSheet({ kind: 'hire' });
    else if (params.startsWith('plan')) setTab('plans');
    else if (['board', 'finished', 'repeats'].includes(params)) setTab(params);
  }, [params]);
  const d = load.data;
  const act = (path, done, body) => run(() => api.post(path, body).then(load.reload), done);
  const close = () => { setSheet(null); if (['new', 'new-plan', 'hire'].includes(params)) os.open('work', ''); load.reload(); };
  const working = d ? d.jobs.filter(j => j.state === 'working').length : 0;
  const asking = d ? d.jobs.filter(j => j.state === 'asks' || j.state === 'interrupted').length : 0;
  const anything = d ? working + asking + d.waiting.length : 0;
  return (
    <Page title="Work" sub="Everyone at work, what is waiting, and what it costs." actions={<>
      <Button kind="primary" onClick={() => setSheet({ kind: 'job' })}>New job</Button>
      <Button onClick={() => setSheet({ kind: 'plan' })}>New plan</Button>
      <Button onClick={() => setSheet({ kind: 'hire' })}>Hire</Button>
      {d && !d.limits.hold ? <Button kind="danger" disabled={busy || !anything} onClick={() => act('/cos/work/stop-everything', 'Everything is stopped')}>Stop everything</Button> : null}
    </>}>
      <Loaded load={load}>{d ? <>
        {d.limits.hold ? <Banner tone="bad" action={<Button kind="primary" disabled={busy} onClick={() => act('/cos/work/start-again', 'Work may start again')}>Let work start again</Button>}>
          <strong>Everything is stopped.</strong> Nothing new starts, from anywhere in the office, until you say so.</Banner> : null}
        {d.limits.says ? <Banner tone={d.limits.reached ? 'bad' : ''} action={os.has('trust') ? <Button small onClick={() => os.open('trust')}>Change the limit</Button> : null}>{d.limits.says}</Banner> : null}
        {!d.ready ? <Banner tone="info">The office is still opening. Jobs start in a moment.</Banner> : null}
        <div className="work-top">
          <div className="work-stat working"><Label>Working</Label><b>{working}</b><Hint>{plural(d.coworkers.filter(c => c.working).length, 'coworker')}</Hint></div>
          <div className="work-stat asks"><Label>Needs you</Label><b>{asking}</b><Hint>{asking ? 'Open them to answer' : 'Nothing waits for you'}</Hint></div>
          <div className="work-stat"><Label>Waiting</Label><b>{d.waiting.length}</b>
            <span className="work-stepper" role="group" aria-label="How many jobs work at once">
              <button type="button" aria-label="One fewer at once" disabled={busy || d.limits.at_once <= 1} onClick={() => act('/cos/work/limits', '', { at_once: d.limits.at_once - 1 })}>−</button>
              <Hint>up to {d.limits.at_once} at once</Hint>
              <button type="button" aria-label="One more at once" disabled={busy || d.limits.at_once >= d.limits.at_once_most} onClick={() => act('/cos/work/limits', '', { at_once: d.limits.at_once + 1 })}>+</button>
            </span></div>
          <div className="work-stat wide"><Label>Spent today</Label>
            <Row gap={2}><b>{money(d.limits.spent_today.amount, d.limits.spent_today.currency)}</b>
              <Hint>{d.limits.day.amount ? `of ${money(d.limits.day.amount, d.limits.day.currency)}` : 'No limit for the day is set'}</Hint></Row>
            {d.limits.day.amount ? <Meter value={d.limits.spent_today.amount} max={d.limits.day.amount} label="Spent of today's limit" /> : null}</div>
        </div>
        <div className="work-tabs"><Tabs value={tab} onChange={setTab} tabs={[['lanes', 'By coworker'], ['board', 'Board'], ['plans', `Plans${d.plans.length ? ` (${d.plans.length})` : ''}`], ['repeats', `Repeating${(d.repeats || []).length ? ` (${d.repeats.length})` : ''}`], ['finished', 'Finished today']]} /></div>
        {tab === 'lanes' ? <Lanes data={d} os={os} onNew={(who) => setSheet({ kind: 'job', who: typeof who === 'string' ? who : '' })} onHire={() => setSheet({ kind: 'hire' })} onChange={(mate) => setSheet({ kind: 'hire', mate })} /> : null}
        {tab === 'board' ? <Board data={d} os={os} /> : null}
        {tab === 'plans' ? <Plans data={d} os={os} onNew={() => setSheet({ kind: 'plan' })} focus={params} /> : null}
        {tab === 'repeats' ? <Repeats data={d} os={os} reload={load.reload} onNew={() => setSheet({ kind: 'repeat' })} onChange={(was) => setSheet({ kind: 'repeat', was })} /> : null}
        {tab === 'finished' ? <Finished data={d} os={os} /> : null}
        {sheet && sheet.kind === 'job' ? <NewJob data={d} os={os} onClose={close} who={sheet.who} /> : null}
        {sheet && sheet.kind === 'repeat' ? <RepeatSheet data={d} was={sheet.was} onClose={close} /> : null}
        {sheet && sheet.kind === 'hire' ? <Coworker mate={sheet.mate} people={d.coworkers} os={os} onClose={close} /> : null}
        {sheet && sheet.kind === 'plan' ? <NewPlan data={d} os={os} onClose={close} /> : null}
      </> : null}</Loaded>
    </Page>
  );
}

function WorkSummary({ os }) {
  const load = useLoad(os.has('runtime') || !os.about.version ? '/cos/work' : '', { on: 'job.,budget.', every: 8000 });
  const d = load.data;
  if (!d) return <Hint>{load.error || 'Looking who is at work…'}</Hint>;
  const busy = d.coworkers.filter(c => c.state === 'working' || c.state === 'asks');
  const asking = d.jobs.filter(j => j.state === 'asks' || j.state === 'interrupted').length;
  return (
    <Stack gap={2}>
      <Row gap={2}>{busy.slice(0, 5).map(c => <Avatar key={c.name} name={c.name} size={26} />)}
        <strong>{d.limits.hold ? 'Everything is stopped' : busy.length ? `${busy.map(c => c.name).slice(0, 3).join(', ')}${busy.length > 3 ? ' and more' : ''} at work` : 'Nobody is working right now'}</strong></Row>
      <Row gap={2} wrap>
        {asking ? <Pill tone="asks">{plural(asking, 'job needs', 'jobs need')} you</Pill> : null}
        {d.waiting.length ? <Pill>{d.waiting.length} waiting</Pill> : null}
        <Hint>{money(d.limits.spent_today.amount)} spent today{d.limits.day.amount ? ` of ${money(d.limits.day.amount)}` : ''}</Hint>
      </Row>
    </Stack>
  );
}

const WorkIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <circle cx="5" cy="6.5" r="1.6" /><path d="M10 6.5h10" /><circle cx="5" cy="12" r="1.6" /><path d="M10 12h6" /><circle cx="5" cy="17.5" r="1.6" /><path d="M10 17.5h8" />
  </svg>
);

/* Jobs whose last word on the bus is that they need the person. */
function needing(os) {
  const last = {};
  for (const e of os.events) {
    if (!e.job || !e.kind.startsWith('job.')) continue;
    if (e.kind === 'job.needs_you' || (e.kind === 'job.stopped' && e.data && e.data.interrupted)) last[e.job] = true;
    else if (e.kind !== 'job.queued') last[e.job] = false;
  }
  return Object.values(last).filter(Boolean).length;
}

registerApp({
  id: 'work', name: 'Work', tab: 'Jobs', icon: WorkIcon, order: 10, component: WorkApp, summary: WorkSummary, size: { w: 1080, h: 720 },
  badge: (os) => needing(os),
  commands: (os) => [
    ...(os.people || []).map(p => ({ id: 'work:talk:' + p.name, title: 'Talk with ' + p.name, hint: 'Work', run: () => os.open('work', 'talk/' + p.name) })),
    { id: 'work:repeats', title: 'Jobs that repeat', hint: 'Work', run: () => os.open('work', 'repeats') },
    { id: 'work:new', title: 'Start a new job', hint: 'Work', run: () => os.open('work', 'new') },
    { id: 'work:plan', title: 'Make a plan for several coworkers', hint: 'Work', run: () => os.open('work', 'new-plan') },
    { id: 'work:hire', title: 'Hire a coworker', hint: 'Work', run: () => os.open('work', 'hire') },
    { id: 'work:who', title: 'See who is working', hint: 'Work', run: () => os.open('work', '') },
    { id: 'work:board', title: 'See all jobs on a board', hint: 'Work', run: () => os.open('work', 'board') },
    { id: 'work:plans', title: 'See today’s plans', hint: 'Work', run: () => os.open('work', 'plans') },
    { id: 'work:stop', title: 'Stop everything now', hint: 'Work',
      run: () => api.post('/cos/work/stop-everything').then(
        (r) => os.notify({ title: 'Everything is stopped', text: `${plural(r.stopped, 'job')} stopped. Nothing starts until you say so.`, tone: 'bad', app: 'work' }),
        (e) => os.notify({ title: 'That did not work', text: e.message, tone: 'bad' })) },
  ],
});
