/* Jobs that come back by themselves, and jobs for the night. */
import { useState } from 'react';
import { useAction, api } from '../kernel/os.jsx';
import { Button, Card, Row, Grow, Hint, Pill, StatePill, Avatar, Stack, Field, Input, TextArea, Select, Toggle, Sheet, Empty, ago } from '../design/ui.jsx';

const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const next = (ms) => {
  const d = new Date(ms), days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  const day = days === 0 ? 'today' : days === 1 ? 'tomorrow' : days < 7 ? 'on ' + DAYS[d.getDay()] : 'on ' + d.toLocaleDateString([], { day: 'numeric', month: 'long' });
  return `Next ${day} at ${d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}`;
};

export function Repeats({ data, os, onNew, onChange, reload }) {
  const [run, busy] = useAction();
  const act = (r, what, done) => run(() => api.post(`/cos/work/repeats/${r.id}/${what}`).then(reload), done);
  const rows = data.repeats || [];
  if (!rows.length) return <Empty title="Nothing repeats yet" action={<Button kind="primary" onClick={onNew}>Set up a repeating job</Button>}>
    A morning summary, a weekly check of your apps, or one long job for tonight. They start by themselves while the office is running.</Empty>;
  return (
    <Stack gap={3}>
      <Row><Grow><Hint>These start by themselves while the office is running.</Hint></Grow><Button small kind="primary" onClick={onNew}>New repeating job</Button></Row>
      {rows.map(r => (
        <Card key={r.id} className="work-repeat"><Stack gap={2}>
          <Row gap={3}><Avatar name={r.coworker || '?'} size={32} />
            <Grow><strong>{r.title}</strong><Hint>{[r.says, r.coworker || 'whoever is free', r.project ? r.project_name : ''].filter(Boolean).join(' · ')}</Hint></Grow>
            {r.on ? null : <Pill>{r.every === 'once' && r.last ? 'Has run' : 'Paused'}</Pill>}
            <Toggle label={`${r.title} starts by itself`} checked={r.on} disabled={busy} onChange={e => act(r, e.target.checked ? 'on' : 'off')} /></Row>
          <Row gap={2} wrap><Grow><Hint>{r.on && r.next ? next(r.next) + '. ' : ''}{r.note}</Hint></Grow>
            <Button small disabled={busy} onClick={() => act(r, 'start', 'On its way')}>Start now</Button>
            {r.from_office ? null : <Button small onClick={() => onChange(r)}>Change</Button>}
            <Button small kind="ghost" disabled={busy} onClick={() => act(r, 'remove', 'Removed')}>Remove</Button></Row>
          {r.last ? <button type="button" className="work-repeat-last" onClick={() => os.open('work', r.last.id)}><StatePill state={r.last.state} /><span>{r.last.says || 'Open it'}</span><Hint>{ago(r.last.at)}</Hint></button> : null}
        </Stack></Card>
      ))}
    </Stack>
  );
}

export function RepeatSheet({ data, was, onClose }) {
  const [run, busy] = useAction();
  const [f, setF] = useState(was ? { ...was, id: was.id } : { prompt: '', coworker: (data.coworkers[0] || {}).name || '', project: (data.projects[0] || {}).path || '', changes: false, every: 'day', at: '08:00', day: 1, until: '' });
  const set = (patch) => setF(x => ({ ...x, ...patch }));
  const save = async () => {
    const { id, prompt, coworker, project, changes, every, at, day, until } = f;
    const body = { prompt, coworker, project, changes, every, at, day, until: every === 'hour' ? '' : until, tz: Intl.DateTimeFormat().resolvedOptions().timeZone };
    if (await run(() => api.post('/cos/work/repeats', id ? { id, ...body } : body), 'It starts by itself from now on')) onClose();
  };
  return (
    <Sheet title={was ? 'Change this repeating job' : 'A job that starts by itself'} onClose={onClose} actions={<><Button onClick={onClose}>Not now</Button>
      <Button kind="primary" disabled={busy || !f.prompt.trim() || !f.at} onClick={save}>{was ? 'Save' : 'Set it up'}</Button></>}>
      <Field label="What should be done?"><TextArea rows={4} autoFocus value={f.prompt} onChange={e => set({ prompt: e.target.value })} placeholder="Read what changed since yesterday and tell me in five lines" /></Field>
      <div className="work-two">
        <Field label="How often"><Select value={f.every} onChange={e => set({ every: e.target.value, ...(e.target.value === 'once' && !f.until ? { at: '22:00', until: '06:00', changes: true } : {}) })}>
          <option value="day">Every day</option><option value="weekdays">Monday to Friday</option><option value="week">Every week</option><option value="hour">Every hour</option><option value="once">Once, tonight</option></Select></Field>
        {f.every === 'week' ? <Field label="On"><Select value={String(f.day)} onChange={e => set({ day: +e.target.value })}>{[1, 2, 3, 4, 5, 6, 0].map(d => <option key={d} value={d}>{DAYS[d]}</option>)}</Select></Field> : null}
        {f.every === 'hour' ? null : <Field label="Starts at"><Input type="time" value={f.at} onChange={e => set({ at: e.target.value })} /></Field>}
        {f.every === 'hour' ? null : <Field label="Keeps going until" hint="Empty: it does the job once and stops."><Input type="time" value={f.until} onChange={e => set({ until: e.target.value })} /></Field>}
      </div>
      <div className="work-two">
        <Field label="Who does it"><Select value={f.coworker} onChange={e => set({ coworker: e.target.value })}>{data.coworkers.map(c => <option key={c.name} value={c.name}>{c.name}</option>)}<option value="">Whoever is free</option></Select></Field>
        <Field label="In which project"><Select value={f.project} onChange={e => set({ project: e.target.value })}>{data.projects.map(p => <option key={p.path} value={p.path}>{p.name}</option>)}<option value="">A folder of its own</option></Select></Field>
      </div>
      <Row gap={3}><Toggle label="May change files" checked={f.changes} onChange={e => set({ changes: e.target.checked })} />
        <Grow><strong>May change files</strong><Hint>{!f.changes ? 'It only looks, and tells you what it found.' : f.project ? 'In a copy of the project. You keep it or throw it away afterwards.' : 'In its own folder, without asking each time.'}</Hint></Grow></Row>
      <Hint>Your spending limits count for these too.</Hint>
    </Sheet>
  );
}
