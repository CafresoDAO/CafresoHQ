/* What coworkers know, one fact at a time: where each came from, who may know
   it, when they are told it, and which jobs were. Backend: cos/kit_facts.py. */
import { useEffect, useState } from 'react';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Card, Button, Avatar, Stack, Row, Grow, Hint, Label, Field, Input, TextArea, Select, Toggle, Meter, Empty, Sheet, Banner, Loaded, Pill, ago } from '../design/ui.jsx';
import { Pages } from './library_notes.jsx';

const enc = encodeURIComponent;
const many = (n, one, more) => `${n} ${n === 1 ? one : (more || one + 's')}`;
const nameOf = (who) => who === 'team' ? 'Every coworker' : who.startsWith('project:') ? 'Whoever works on ' + who.slice(8) : 'Only ' + who.slice(9);
const act = (what, body) => api.post('/cos/kit/facts/' + what, body);

/* "Mara wrote this in Rebuild the pricing page, 2 days ago" */
function origin(f) {
  const when = f.at ? ', ' + ago(f.at) : f.date ? ', ' + f.date : '';
  const who = f.by === 'person' ? 'You wrote this' : f.by ? f.by + ' wrote this' : 'Already in the file. Nobody noted who wrote it';
  return who + (f.by && f.by !== 'person' && f.job_title ? ` in “${f.job_title}”` : '') + when + (f.changed ? '. You changed it ' + ago(f.changed) : '');
}

export function Fact({ f, d, os, showWho }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(null);
  const [run, busy] = useAction();
  const me = { who: f.who, id: f.id };
  const others = ['team', ...d.coworkers.map(c => c.who), ...d.projects.map(p => p.who)];
  const save = () => run(() => act('change', { ...me, text }), 'Changed').then(ok => ok && setText(null));
  return (
    <li className={'library-fact' + (open ? ' open' : '')}>
      <button type="button" className="library-fact-head" aria-expanded={open} onClick={() => { setOpen(!open); setText(null); }}>
        {f.by && f.by !== 'person' ? <Avatar name={f.by} size={26} /> : <span className="library-you" aria-hidden="true">{f.by ? 'You' : '…'}</span>}
        <span className="c-grow"><span className="library-fact-text">{f.text}</span>
          <small>{showWho ? nameOf(f.who) + ' · ' : ''}{f.used ? `Told to ${many(f.used, 'job')}` : 'Not used in a job yet'}</small></span>
      </button>
      {open ? (
        <div className="library-fact-more">
          <p>{origin(f)}.{f.job && os.has('runtime') ? <> <button type="button" className="library-link" onClick={() => os.open('work', f.job)}>Open that job</button></> : null}</p>
          {text !== null ? (
            <Stack gap={2}><TextArea value={text} onChange={e => setText(e.target.value)} aria-label="Say it differently" autoFocus rows={3} />
              <Row gap={2}><Button small kind="primary" disabled={busy || !text.trim() || text === f.text} onClick={save}>Save</Button><Button small onClick={() => setText(null)}>Leave it</Button></Row></Stack>
          ) : <>
            <div className="library-fact-set">
              <label className="library-fact-when"><Toggle label="Tell it before every job" checked={f.always} disabled={busy} onChange={e => run(() => act('always', { ...me, on: e.target.checked }))} />
                <span>{f.always ? 'Told before every job' : `Told when a job is about ${f.topic.toLowerCase()}`}</span></label>
              <label className="library-fact-who"><span>Who knows it</span>
                <Select value={f.who} disabled={busy} aria-label="Who knows it" onChange={e => run(() => act('give', { ...me, to: e.target.value }), 'Moved')}>
                  {[...new Set([f.who, ...others])].map(w => <option key={w} value={w}>{nameOf(w)}</option>)}
                </Select></label>
            </div>
            {f.jobs.length ? <div className="library-fact-jobs"><Label>Jobs that were told this</Label>
              {f.jobs.slice(0, 5).map(j => <button key={j.id} type="button" className="library-link" onClick={() => os.open('library', 'job/' + j.id)}>{j.title || 'A job'} <small>{ago(j.at)}</small></button>)}</div> : null}
            <Row gap={2}><Button small onClick={() => setText(f.text)}>Change</Button>
              <Button small kind="danger" disabled={busy} onClick={() => run(() => act('forget', me), 'Forgotten. You can bring it back under History')}>Forget this</Button></Row>
          </>}
        </div>
      ) : null}
    </li>
  );
}

const Facts = ({ facts, ...rest }) => <ul className="library-facts">{facts.map(f => <Fact key={f.who + f.id} f={f} {...rest} />)}</ul>;

function AddFact({ who, placeholder }) {
  const [text, setText] = useState('');
  const [topic, setTopic] = useState('');
  const [run, busy] = useAction();
  const add = async () => { const out = await run(() => api.post('/cos/kit/remember', { who, text, topic })); if (out) { setText(''); setTopic(''); } };
  return (
    <Stack gap={2}>
      <Row gap={2}>
        <Grow><Input value={text} onChange={e => setText(e.target.value)} placeholder={placeholder} aria-label="Something to remember"
                     onKeyDown={e => { if (e.key === 'Enter' && text.trim()) add(); }} /></Grow>
        <Button kind="primary" disabled={busy || !text.trim()} onClick={add}>Remember this</Button>
      </Row>
      {text.trim() ? <Row gap={2} wrap><Hint>Told before every job. To tell it only when it matters, name a topic:</Hint>
        <Input value={topic} onChange={e => setTopic(e.target.value)} placeholder="Pricing" aria-label="Topic" style={{ width: 170 }} /></Row> : null}
    </Stack>
  );
}

function NoteSheet({ who, path, onClose }) {
  const load = useLoad(`/cos/kit/memory/note?who=${enc(who)}&path=${enc(path)}`);
  const [text, setText] = useState(null);
  const [run, busy] = useAction();
  useEffect(() => { if (load.data && text === null) setText(load.data.text); }, [load.data]);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = () => run(() => api.post('/cos/kit/memory/note', { who, path, text }), 'Saved').then(ok => ok && onClose());
  const remove = () => run(() => api.post('/cos/kit/memory/note/remove', { who, path }), 'Removed. You can bring it back under History').then(ok => ok && onClose());
  return (
    <Sheet title={load.data ? (/^#\s+(.+)/.exec(load.data.text) || [])[1] || load.data.title : 'Note'} onClose={onClose}
           actions={<><Button kind="danger" disabled={busy} onClick={remove}>Remove it</Button><Grow />
             <Button onClick={onClose}>Leave it</Button><Button kind="primary" disabled={busy || !String(text || '').trim()} onClick={save}>Save</Button></>}>
      {!load.data ? <Loaded load={load}><span /></Loaded>
        : <div className="library-edit"><TextArea value={text || ''} onChange={e => setText(e.target.value)} aria-label="All of it" style={{ minHeight: 260 }} /></div>}
      <Hint>This is a plain Markdown file in your Library folder. You can also open it in any editor.</Hint>
    </Sheet>
  );
}

function ListSheet({ who, onClose }) {
  const load = useLoad('/cos/kit/memory?who=' + enc(who));
  const [text, setText] = useState(null);
  const [run, busy] = useAction();
  useEffect(() => { if (load.data && text === null) setText(load.data.core); }, [load.data]);   // eslint-disable-line react-hooks/exhaustive-deps
  const max = load.data ? load.data.core_max : 1;
  const save = () => run(() => api.post('/cos/kit/memory', { who, text }), 'Saved').then(ok => ok && onClose());
  return (
    <Sheet title="The whole list" onClose={onClose} actions={<><Button onClick={onClose}>Leave it</Button><Button kind="primary" disabled={busy || text === null || text.length > max} onClick={save}>Save</Button></>}>
      <Field label="One fact to a line" hint="What you change here can be put back under History. Passwords and keys are never saved.">
        <div className="library-edit"><TextArea value={text || ''} onChange={e => setText(e.target.value)} aria-label="The whole list" style={{ minHeight: 260 }} /></div></Field>
      <Meter value={(text || '').length} max={max} label="How full the list is" />
    </Sheet>
  );
}

/* One memory: what is told before every job, then what is told when it matters. */
export function KnownBy({ who, d, os, note, onNote, empty, placeholder }) {
  const load = useLoad('/cos/kit/facts?who=' + enc(who), { on: 'kit.' });
  const [whole, setWhole] = useState(false);
  const facts = load.data ? load.data.facts : [];
  const always = facts.filter(f => f.always);
  const topics = [...new Map(facts.filter(f => !f.always).map(f => [f.path, f.topic]))];
  const size = load.data ? load.data.core_size[who] || 0 : 0;
  return (
    <Loaded load={load}>
      <AddFact who={who} placeholder={placeholder} />
      <section>
        <Row gap={2}><Grow><Label>Told before every job</Label></Grow><Button small kind="ghost" onClick={() => setWhole(true)}>{always.length ? 'Edit as one list' : 'Write a list'}</Button></Row>
        {always.length ? <Facts facts={always} d={d} os={os} /> : <Hint>{empty}</Hint>}
        {load.data && size > load.data.core_max * 0.6 ? <Row gap={3}><Grow><Meter value={size} max={load.data.core_max} label="How full the list is" /></Grow>
          <Hint>{Math.round(100 * size / load.data.core_max)}% full. Move what is rarely needed to a topic.</Hint></Row> : null}
      </section>
      {topics.length ? <section>
        <Label>Told when a job is about it</Label>
        {topics.map(([path, topic]) => (
          <div key={path} className="library-topic">
            <Row gap={2}><Grow><h3>{topic}</h3></Grow><Button small kind="ghost" onClick={() => onNote(path)}>Open the whole topic</Button></Row>
            <Facts facts={facts.filter(f => f.path === path)} d={d} os={os} />
          </div>
        ))}
      </section> : null}
      <Pages pages={load.data && load.data.pages} onOpen={(p) => onNote(p.path)} />
      {note ? <NoteSheet who={who} path={note} onClose={() => onNote('')} /> : null}
      {whole ? <ListSheet who={who} onClose={() => setWhole(false)} /> : null}
    </Loaded>
  );
}

/* Everything anyone knows, newest first. */
export function Everything({ d, os }) {
  const load = useLoad('/cos/kit/facts', { on: 'kit.' });
  const [show, setShow] = useState(30);
  const [note, setNote] = useState(null);
  const facts = load.data ? [...load.data.facts].sort((a, b) => Math.max(b.at, b.changed) - Math.max(a.at, a.changed)) : [];
  return (
    <Loaded load={load}>
      <div><div className="library-name">Everything your office knows</div>
        <Hint>{many(load.data ? load.data.total : 0, 'fact')}, newest first. Press one to see where it came from, change it, or choose who knows it.</Hint></div>
      {facts.length ? <Facts facts={facts.slice(0, show)} d={d} os={os} showWho />
        : <Empty title="Nothing here yet">As coworkers finish jobs they write down what is worth keeping, and it shows up here with their name on it. You can also start: pick Every coworker and write what you would tell someone on their first day.</Empty>}
      {facts.length > show ? <Button onClick={() => setShow(show + 50)}>Show more</Button> : null}
      <Pages pages={load.data && load.data.pages} onOpen={setNote} nameOf={nameOf} />
      {note ? <NoteSheet who={note.who} path={note.path} onClose={() => setNote(null)} /> : null}
    </Loaded>
  );
}

/* What one job was told from the Library, and what it wrote down. */
export function JobKnowledge({ id, d, os, onBack }) {
  const load = useLoad('/cos/kit/jobs/' + enc(id), { on: 'kit.' });
  const j = load.data;
  return (
    <Loaded load={load}>{j ? <>
      <Row gap={2} wrap><Button small kind="ghost" onClick={onBack}>Back to the Library</Button>{os.has('runtime') ? <Button small onClick={() => os.open('work', id)}>Open the job</Button> : null}</Row>
      <div><div className="library-name">{j.title || 'A job'}</div>
        <Hint>{j.told ? `What ${j.told.coworker} was told before it started, ${ago(j.told.at)}, and what it wrote down.` : 'Nothing was noted for this job.'}</Hint></div>
      <section><Label>It wrote down</Label>
        {j.learned.length ? <Facts facts={j.learned} d={d} os={os} showWho /> : <Hint>Nothing new.</Hint>}</section>
      {j.told ? <section><Label>It was told</Label>
        {j.told.facts.length ? <ul className="library-facts">{j.told.facts.map(f => (
          <li key={f.who + f.id} className="library-fact"><div className="library-fact-head">
            {f.by && f.by !== 'person' ? <Avatar name={f.by} size={26} /> : <span className="library-you" aria-hidden="true">{f.by ? 'You' : '…'}</span>}
            <span className="c-grow"><span className="library-fact-text">{f.text}</span><small>{nameOf(f.who)}{f.topic ? ' · ' + f.topic : ''}</small></span>
            {f.still ? null : <Pill>Changed or forgotten since</Pill>}</div></li>
        ))}</ul> : <Hint>No facts: nothing in the Library was for this job.</Hint>}
        {j.told.others.length ? <Hint>It also had {j.told.others.join(', ')}.</Hint> : null}
        {j.told.left_out.length ? <Banner tone="info">Left out to keep it short: {j.told.left_out.join('; ')}.</Banner> : null}
      </section> : null}
    </> : null}</Loaded>
  );
}

/* On a job's own page: what it knew and what it left behind, in one line. */
export function JobNotes({ id, os }) {
  const load = useLoad('/cos/kit/jobs/' + enc(id), { on: 'kit.' });
  const j = load.data;
  if (!j || (!j.told && !j.learned.length)) return null;
  const told = j.told ? j.told.facts.length : 0;
  return (
    <Card flat><Row gap={3} wrap><Grow><strong>{told ? `It was told ${many(told, 'fact')} from the Library` : 'It was told nothing from the Library'}</strong>
      <Hint>{j.learned.length ? `It wrote down ${many(j.learned.length, 'new one')}: ${j.learned[0].text}` : 'It has not written anything down.'}</Hint></Grow>
      <Button small onClick={() => os.open('library', 'job/' + id)}>See what it knew</Button></Row></Card>
  );
}

/* What changed in the Library, and putting it back. */
const DID = { added: 'wrote down', changed: 'changed', forgotten: 'took out', rewritten: 'rewrote', moved: 'gave to someone else', always: 'put in mind for every job', sometimes: 'moved to a topic' };
export function History() {
  const load = useLoad('/cos/kit/changes', { on: 'kit.' });
  const [run, busy] = useAction();
  const rows = load.data ? load.data.changes : [];
  return (
    <Loaded load={load}>
      <Hint>Everything that changed in the last {load.data ? load.data.days : 30} days, by you or a coworker. Any of it can be put back.</Hint>
      {rows.length ? <ul className="library-facts">{rows.map(c => {
        const moved = c.gone.length && c.new.length && c.gone[0].who !== c.new[0].who;
        return (
          <li key={c.id} className={'library-fact change' + (c.undone ? ' undone' : '')}>
            {c.by && c.by !== 'person' ? <Avatar name={c.by} size={26} /> : <span className="library-you" aria-hidden="true">You</span>}
            <div className="c-grow"><b>{c.by && c.by !== 'person' ? c.by : 'You'} {DID[c.what] || 'changed'}</b> <small>{ago(c.at)}{moved ? `. Now known by: ${nameOf(c.new[0].who).toLowerCase()}` : ''}</small>
              {moved || c.what === 'always' || c.what === 'sometimes' ? <p>{(c.gone[0] || c.new[0]).text}</p> : <>
                {c.gone.slice(0, 4).map((f, i) => <p key={'g' + i}><del>{f.text}</del></p>)}
                {c.new.slice(0, 4).map((f, i) => <p key={'n' + i}><ins>{f.text}</ins></p>)}
                {c.gone.length > 4 || c.new.length > 4 ? <small>and more</small> : null}</>}
            </div>
            {c.undone ? <Hint>Put back</Hint> : <Button small disabled={busy} onClick={() => run(() => api.post(`/cos/kit/changes/${c.id}/undo`), 'Put back')}>{c.what === 'added' ? 'Take it out' : 'Put it back'}</Button>}
          </li>
        );
      })}</ul> : <Empty title="No changes yet">When you or a coworker adds, changes or forgets something, it is listed here.</Empty>}
    </Loaded>
  );
}
