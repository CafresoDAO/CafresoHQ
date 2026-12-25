/* Library: what your coworkers remember, know how to do and are connected to.
   One place, shared across the team, and the same on any AI. Backend: cos/kit.py. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, Avatar, Stack, Row, Grow, Hint, Label, Field, Input, TextArea, Select, Toggle, Meter,
         Empty, Tabs, Sheet, List, Item, Spinner, Banner, Loaded, ago } from '../design/ui.jsx';
import './library.css';

const enc = encodeURIComponent;
const many = (n, one, more) => `${n} ${n === 1 ? one : (more || one + 's')}`;
const listed = (names) => names.length < 2 ? names.join('') : names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];

/* What the command bar, the badge and the Home card know between loads. */
const seen = { coworkers: [], waiting: 0, skills: 0, connectors: 0 };
const remember = (d) => {
  if (!d) return;
  seen.coworkers = (d.coworkers || []).map(c => c.name);
  seen.waiting = (d.skills || []).filter(s => s.state === 'new' || s.state === 'changed').length + (d.waiting || []).length;
  seen.skills = (d.skills || []).length;
  seen.connectors = (d.connectors || []).length;
};

/* #library/memory/coworker:Mara · #library/knows/Mara · #library/skills/<id> · #library/connectors/<id> */
function placeOf(params) {
  const [head, ...rest] = String(params || '').split('/');
  const tail = rest.join('/');
  if (head === 'knows' && tail) return { tab: 'memory', who: 'coworker:' + tail };
  if (head === 'memory') return { tab: 'memory', who: tail || 'team' };
  if (head === 'skills') return { tab: 'skills', skill: tail, add: tail === 'add' };
  if (head === 'connectors') return { tab: 'connectors', connector: tail, add: tail === 'add' };
  if (head === 'search') return { tab: 'memory', who: 'team', q: tail };
  return { tab: 'memory', who: '' };
}

function LibraryApp({ params, os }) {
  const here = os.has('kit');
  const load = useLoad(here ? '/cos/kit' : '', { on: 'kit.,door.' });
  const [place, setPlace] = useState(() => placeOf(params));
  const [q, setQ] = useState(() => placeOf(params).q || '');
  useEffect(() => { const p = placeOf(params); setPlace(p); if (p.q) setQ(p.q); }, [params]);
  useEffect(() => { remember(load.data); }, [load.data]);
  const go = (p) => { setQ(''); setPlace(p); };
  const openHit = (h) => {
    const o = h.open || {};
    if (o.tab === 'memory') go({ tab: 'memory', who: o.who, note: o.note });
    else if (o.tab === 'skills') go({ tab: 'skills', skill: o.id });
    else if (o.tab === 'connectors') go({ tab: 'connectors', connector: o.id });
    else os.open('classic', 'library/' + (o.path || h.path || ''));
  };
  if (!here) {
    return <Page title="Library"><Empty title="The Library is not running in this office">Memory, skills and connectors will show here once it is. The rest of the office works without it.</Empty></Page>;
  }
  const d = load.data;
  return (
    <Page title="Library" sub={os.phone ? '' : 'What your coworkers remember, know how to do and are connected to. It stays with them on any AI.'}
          actions={<Button small={os.phone} onClick={() => os.open('classic', 'library')}>{os.phone ? 'Library map' : 'Open the Library map'}</Button>}>
      <SearchBox q={q} setQ={setQ} />
      <Loaded load={load}>
        {d ? (q.trim() ? <SearchResults q={q.trim()} onOpen={openHit} /> : (
          <>
            <Waiting d={d} os={os} go={go} />
            <div className="library-tabs"><Tabs value={place.tab} onChange={(tab) => go({ tab, who: place.who })}
                  tabs={[['memory', 'Memory'], ['skills', `Skills${d.skills.length ? ' · ' + d.skills.length : ''}`],
                         ['connectors', `Connectors${d.connectors.length ? ' · ' + d.connectors.length : ''}`]]} /></div>
            {place.tab === 'memory' ? <MemoryTab d={d} place={place} go={go} os={os} /> : null}
            {place.tab === 'skills' ? <SkillsTab d={d} place={place} go={go} os={os} reload={load.reload} /> : null}
            {place.tab === 'connectors' ? <ConnectorsTab d={d} place={place} go={go} os={os} reload={load.reload} /> : null}
          </>
        )) : null}
      </Loaded>
    </Page>
  );
}

/* ---- search ---- */
function SearchBox({ q, setQ }) {
  return (
    <div className="library-search">
      <SearchIcon />
      <Input value={q} onChange={e => setQ(e.target.value)} placeholder="Search notes, skills, connectors and files" aria-label="Search the Library" />
      {q ? <Button small kind="ghost" onClick={() => setQ('')}>Clear</Button> : null}
    </div>
  );
}
const KIND = { memory: ['working', 'Memory'], skill: ['accent', 'Skill'], connector: ['chain', 'Connector'], file: ['', 'File'] };
function SearchResults({ q, onOpen }) {
  const [state, setState] = useState({ q: '', hits: null, error: '' });
  const latest = useRef('');
  useEffect(() => {
    latest.current = q;
    const t = setTimeout(() => {
      api.get('/cos/kit/search?limit=30&q=' + enc(q)).then(
        j => { if (latest.current === q) setState({ q, hits: j.hits, total: j.total, took: j.took_ms, searched: j.searched, error: '' }); },
        e => { if (latest.current === q) setState({ q, hits: [], error: e.message }); });
    }, 140);
    return () => clearTimeout(t);
  }, [q]);
  if (state.error) return <Banner tone="bad">{state.error}</Banner>;
  if (!state.hits) return <Row gap={2}><Spinner /><Hint>Looking…</Hint></Row>;
  if (!state.hits.length) return <Empty title="Nothing matches that">Try fewer words, or a word you remember from the note.</Empty>;
  return (
    <Stack gap={1}>
      <Hint>{many(state.total, 'match', 'matches')} in {many(state.searched, 'file')}{state.took != null ? `, found in ${state.took < 1 ? 'under a thousandth of a second' : Math.round(state.took) + ' thousandths of a second'}` : ''}.</Hint>
      {state.hits.map((h, i) => {
        const [tone, word] = KIND[h.kind] || KIND.file;
        return (
          <button key={h.kind + h.path + i} className="library-hit" onClick={() => onOpen(h)}>
            <Pill tone={tone}>{word}</Pill>
            <Grow><strong>{h.title}</strong> <span className="c-hint">{h.where}</span>{h.snippet ? <p>{h.snippet}</p> : null}</Grow>
          </button>
        );
      })}
    </Stack>
  );
}

/* ---- things a coworker asked for, waiting for the person ---- */
function Waiting({ d, os, go }) {
  const fresh = d.skills.filter(s => s.state === 'new' && !s.at && !d.waiting.some(w => w.skill === s.id));
  if (!d.waiting.length && !fresh.length) return null;
  return (
    <Stack gap={2}>
      {d.waiting.map(w => {
        const door = os.doors.find(x => x.kind === 'share' && x.title === w.title);
        return (
          <div key={w.id} className="library-wait">
            <Avatar name={w.coworker} size={28} />
            <Grow><strong>{w.coworker} asks:</strong> {w.title}{w.what === 'skill' ? <Hint>{d.warning}</Hint> : null}</Grow>
            {w.what === 'skill' && w.skill ? <Button small onClick={() => go({ tab: 'skills', skill: w.skill })}>Read it first</Button> : null}
            {door ? <><Button small onClick={() => os.answer(door, false)}>No</Button><Button small kind="primary" onClick={() => os.answer(door, true)}>Yes</Button></>
              : os.demo ? <><Button small onClick={() => api.post(`/cos/demo/kit/waiting/${w.id}/answer`, { allow: false })}>No</Button>
                <Button small kind="primary" onClick={() => api.post(`/cos/demo/kit/waiting/${w.id}/answer`, { allow: true })}>Yes</Button></>
                : <Hint>Answer on the card in Home.</Hint>}
          </div>
        );
      })}
      {fresh.map(s => (
        <div key={s.id} className="library-wait">
          <Grow><strong>The skill {s.name} waits for your yes.</strong> Nobody follows it until you have read it.</Grow>
          <Button small kind="primary" onClick={() => go({ tab: 'skills', skill: s.id })}>Read it</Button>
        </div>
      ))}
    </Stack>
  );
}

/* ---- memory ---- */
function MemoryTab({ d, place, go, os }) {
  const who = place.who || (os.phone ? '' : 'team');
  const [adding, setAdding] = useState(false);
  const pick = (w) => go({ tab: 'memory', who: w });
  const some = (n, word) => n ? many(n, word) : '';
  const line = (c) => [c.role, some(c.notes, 'note'), some(c.skills, 'skill')].filter(Boolean).join(' · ') || 'Nothing remembered yet';
  return (
    <div className={'library-split' + (who ? ' in' : '')}>
      <nav className="library-side" aria-label="Whose memory">
        <button className="library-who" aria-current={who === 'team'} onClick={() => pick('team')}>
          <span className="library-mark team"><TeamIcon /></span>
          <Grow><b>Team notes</b><small>What every coworker knows</small></Grow>
        </button>
        <div className="c-label">Coworkers</div>
        {d.coworkers.map(c => (
          <button key={c.who} className="library-who" aria-current={who === c.who} onClick={() => pick(c.who)} title={`What does ${c.name} know?`}>
            <Avatar name={c.name} size={30} />
            <Grow><b>{c.name}</b><small>{line(c)}</small></Grow>
          </button>
        ))}
        {!d.coworkers.length ? <Hint>No coworkers yet. When one remembers something it shows here.</Hint> : null}
        <div className="c-label">Projects</div>
        {d.projects.map(p => (
          <button key={p.who} className="library-who" aria-current={who === p.who} onClick={() => pick(p.who)}>
            <span className="library-mark"><FolderIcon /></span>
            <Grow><b>{p.name}</b><small>{p.core_size || p.notes ? [p.core_size ? 'Has a list' : '', some(p.notes, 'note')].filter(Boolean).join(' · ') : 'Nothing written yet'}</small></Grow>
          </button>
        ))}
        <Button small kind="ghost" onClick={() => setAdding(true)}>Add a project</Button>
      </nav>
      <div className="library-main">
        {who ? <Button small kind="ghost" className="library-back" onClick={() => pick('')}>Back to everyone</Button> : null}
        {!who ? <Empty title="Whose memory?">Pick the team, a coworker or a project. Everything here is a plain note in your Library folder that you can read and change.</Empty>
          : who.startsWith('coworker:') ? <Knows key={who} name={who.slice(9)} place={place} go={go} os={os} d={d} />
            : <ScopeView key={who} who={who} place={place} go={go} d={d} />}
      </div>
      {adding ? <AddProject onClose={() => setAdding(false)} onDone={(name) => { setAdding(false); pick('project:' + name); }} /> : null}
    </div>
  );
}

function AddProject({ onClose, onDone }) {
  const [name, setName] = useState('');
  const [text, setText] = useState('');
  const [run, busy] = useAction();
  const save = () => run(() => api.post('/cos/kit/remember', { who: 'project:' + name.trim(), text }), 'Saved').then(ok => ok && onDone(name.trim()));
  return (
    <Sheet title="Add a project" onClose={onClose}
           actions={<><Button onClick={onClose}>Not now</Button><Button kind="primary" disabled={busy || !name.trim() || !text.trim()} onClick={save}>Save the first note</Button></>}>
      <Field label="The project's name"><Input value={name} onChange={e => setName(e.target.value)} placeholder="Website" autoFocus /></Field>
      <Field label="The first thing to know about it" hint="Every coworker who works on this project is told this before a job.">
        <TextArea value={text} onChange={e => setText(e.target.value)} placeholder="The site is plain HTML. Run npm test before saying it is done." />
      </Field>
    </Sheet>
  );
}

/* The short list that is always in mind: read it, change it in place. */
function CoreEditor({ who, core, max, label, hint, empty }) {
  const [text, setText] = useState(null);
  const [run, busy] = useAction();
  const editing = text !== null;
  const save = () => run(() => api.post('/cos/kit/memory', { who, text }), 'Saved').then(ok => ok && setText(null));
  return (
    <Card>
      <Stack gap={3} className="library-edit">
        <Row gap={2}><Grow><Label>{label}</Label></Grow>
          {editing ? <><Button small onClick={() => setText(null)}>Leave it</Button><Button small kind="primary" disabled={busy || text.length > max} onClick={save}>Save</Button></>
            : <Button small onClick={() => setText(core || '')}>{core ? 'Change' : 'Write'}</Button>}
        </Row>
        {editing ? <>
          <TextArea value={text} onChange={e => setText(e.target.value)} autoFocus aria-label={label} />
          <Row gap={3}><Grow><Meter value={text.length} max={max} label="How full the list is" /></Grow><Hint>{text.length.toLocaleString()} of {max.toLocaleString()} characters</Hint></Row>
          <Hint>The list this replaces is kept as a note, so nothing is lost. Passwords and keys are never saved here.</Hint>
        </> : core ? <div className="library-text">{core}</div> : <Hint>{empty}</Hint>}
        {!editing && hint ? <Hint>{hint}</Hint> : null}
      </Stack>
    </Card>
  );
}

function AddFact({ who, placeholder }) {
  const [text, setText] = useState('');
  const [topic, setTopic] = useState('');
  const [run, busy] = useAction();
  const add = async () => { const out = await run(() => api.post('/cos/kit/remember', { who, text, topic })); if (out) { setText(''); setTopic(''); } };
  return (
    <Row gap={2} wrap>
      <Grow style={{ minWidth: 200 }}><Input value={text} onChange={e => setText(e.target.value)} placeholder={placeholder} aria-label="Something to remember"
                  onKeyDown={e => { if (e.key === 'Enter' && text.trim()) add(); }} /></Grow>
      <Input value={topic} onChange={e => setTopic(e.target.value)} placeholder="Topic (optional)" aria-label="Topic" style={{ width: 150 }} />
      <Button kind="primary" disabled={busy || !text.trim()} onClick={add}>Remember this</Button>
    </Row>
  );
}

function Notes({ who, notes, open, onOpen }) {
  const [fresh, setFresh] = useState(false);
  return (
    <Card>
      <Stack gap={2}>
        <Row gap={2}><Grow><Label>Notes, looked up when they matter</Label></Grow><Button small onClick={() => setFresh(true)}>Write a note</Button></Row>
        {notes.length ? <List>{notes.map(n => (
          <Item key={n.path} title={n.title} sub={`${n.size.toLocaleString()} characters · changed ${ago(n.changed)}`} onPress={() => onOpen(n.path)}
                trail={<Hint>Open</Hint>} />
        ))}</List> : <Hint>No notes yet.</Hint>}
      </Stack>
      {open ? <NoteSheet who={who} path={open} onClose={() => onOpen('')} /> : null}
      {fresh ? <NoteSheet who={who} path="" onClose={() => setFresh(false)} /> : null}
    </Card>
  );
}

function NoteSheet({ who, path, onClose }) {
  const load = useLoad(path ? `/cos/kit/memory/note?who=${enc(who)}&path=${enc(path)}` : '');
  const [text, setText] = useState(path ? null : '');
  const [topic, setTopic] = useState('');
  const [run, busy] = useAction();
  useEffect(() => { if (load.data && text === null) setText(load.data.text); }, [load.data]);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = () => run(() => api.post('/cos/kit/memory/note', path ? { who, path, text } : { who, topic, text }), 'Saved').then(ok => ok && onClose());
  const remove = () => run(() => api.post('/cos/kit/memory/note/remove', { who, path }), 'Note removed').then(ok => ok && onClose());
  return (
    <Sheet title={path ? (load.data ? load.data.title : 'Note') : 'Write a note'} onClose={onClose}
           actions={<>{path ? <Button kind="danger" disabled={busy} onClick={remove}>Remove this note</Button> : null}<Grow />
             <Button onClick={onClose}>Leave it</Button>
             <Button kind="primary" disabled={busy || text === null || !String(text).trim() || (!path && !topic.trim())} onClick={save}>Save</Button></>}>
      {path ? null : <Field label="What it is about"><Input value={topic} onChange={e => setTopic(e.target.value)} placeholder="Pricing history" autoFocus /></Field>}
      {path && !load.data ? <Loaded load={load}><span /></Loaded>
        : <div className="library-edit"><TextArea value={text || ''} onChange={e => setText(e.target.value)} aria-label="The note" style={{ minHeight: 260 }} /></div>}
      <Hint>This is a plain Markdown file in your Library folder. You can also open it in any editor.</Hint>
    </Sheet>
  );
}

/* The team's memory, or a project's. */
function ScopeView({ who, place, go }) {
  const load = useLoad(`/cos/kit/memory?who=${enc(who)}`, { on: 'kit.' });
  const team = who === 'team';
  return (
    <Loaded load={load}>{load.data ? (
      <>
        <Row gap={3}>
          <span className={'library-mark' + (team ? ' team' : '')}>{team ? <TeamIcon /> : <FolderIcon />}</span>
          <Grow><div className="library-name">{team ? 'Team notes' : load.data.name}</div>
            <Hint>{team ? 'Facts every coworker should know about you and your projects. Each of them is told this before every job.'
              : 'What this project knows. A coworker is told this before a job on it.'}</Hint></Grow>
        </Row>
        <CoreEditor who={who} core={load.data.core} max={load.data.core_max} label={team ? 'What every coworker knows' : 'What this project knows'}
                    empty={team ? 'Nothing yet. Write what you would tell a new coworker on their first day: how you like things done, what your projects are, what never to do.'
                      : 'Nothing yet. Write what anyone working on this project should know first.'} />
        <AddFact who={who} placeholder={team ? 'Add a fact for every coworker' : 'Add a fact about this project'} />
        <Notes who={who} notes={load.data.notes} open={place.note} onOpen={(note) => go({ ...place, note })} />
        <Hint>Kept in your Library, in the folder {load.data.folder}.</Hint>
      </>
    ) : null}</Loaded>
  );
}

/* What does Mara know? Everything, on one screen. */
function Knows({ name, place, go, os }) {
  const [about, setAbout] = useState('');
  const [asked, setAsked] = useState('');
  const load = useLoad(`/cos/kit/knows?coworker=${enc(name)}${asked ? '&about=' + enc(asked) : ''}`, { on: 'kit.' });
  const k = load.data;
  const who = 'coworker:' + name;
  return (
    <Loaded load={load}>{k ? (
      <>
        <Row gap={3}>
          <Avatar name={k.name} size={44} />
          <Grow><div className="library-name">What {k.name} knows</div>
            <Hint>{k.role ? k.role + '. ' : ''}{k.name} keeps this on any AI: change the AI and the memory, skills and connectors stay.</Hint></Grow>
        </Row>
        <CoreEditor who={who} core={k.core} max={k.core_max} label={`Always in ${k.name}'s mind`}
                    empty={`${k.name} has not written anything down yet. You can start the list yourself.`}
                    hint={k.team ? `${k.name} also knows the team notes.` : ''} />
        <AddFact who={who} placeholder={`Tell ${k.name} something to remember`} />
        <Notes who={who} notes={k.notes} open={place.note} onOpen={(note) => go({ ...place, note })} />
        <Card>
          <Stack gap={3}>
            <Label>Skills {k.name} can follow</Label>
            {k.skills.length ? <div className="library-chips">{k.skills.map(s => (
              <button key={s.id} className="library-chip plain" title={s.about} onClick={() => go({ tab: 'skills', skill: s.id })}>{s.name}{s.owner ? ' · own' : ''}</button>
            ))}</div> : <Hint>None yet.</Hint>}
            {k.skills_waiting.length ? <Hint>{many(k.skills_waiting.length, 'skill')} of {k.name}'s own {k.skills_waiting.length === 1 ? 'waits' : 'wait'} for your yes.</Hint> : null}
            <Label>Connectors {k.name} may use</Label>
            {k.connectors.length ? <div className="library-chips">{k.connectors.map(c => (
              <button key={c.id} className="library-chip plain" onClick={() => go({ tab: 'connectors', connector: c.id })}>{c.name} · {many(c.tools, 'tool')}</button>
            ))}</div> : <Hint>None. Give {k.name} one under Connectors.</Hint>}
            {k.used.length ? <><Label>Skills followed lately</Label>
              <Stack gap={1}>{k.used.slice(0, 5).map((u, i) => <Row key={i} gap={2}><Grow>{u.name}</Grow><Hint>{ago(u.at)}</Hint></Row>)}</Stack></> : null}
          </Stack>
        </Card>
        <Card>
          <Stack gap={3}>
            <Label>What {k.name} is told before a job</Label>
            <Row gap={2} wrap>
              <Grow style={{ minWidth: 200 }}><Input value={about} onChange={e => setAbout(e.target.value)} placeholder="Try a job, like: rebuild the pricing page"
                          aria-label="A job to try" onKeyDown={e => { if (e.key === 'Enter') setAsked(about.trim()); }} /></Grow>
              <Button onClick={() => setAsked(about.trim())}>Show what {k.name} would be told</Button>
            </Row>
            {k.brief.text ? <pre className="library-pre">{k.brief.text}</pre> : <Hint>Nothing yet: there is no memory or skill to give.</Hint>}
            <Row gap={3}><Grow><Meter value={k.brief.size} max={k.brief.budget} label="How much of the room is used" /></Grow>
              <Hint>{k.brief.size.toLocaleString()} of {k.brief.budget.toLocaleString()} characters</Hint></Row>
            {k.brief.left_out.length ? <Banner tone="info">Left out to keep it short: {k.brief.left_out.join('; ')}.</Banner>
              : k.brief.text ? <Hint>Nothing was left out.</Hint> : null}
          </Stack>
        </Card>
        <Row gap={2} wrap>
          {os.has('runtime') ? <Button onClick={() => os.open('work', name)}>See {k.name}'s work</Button> : null}
        </Row>
      </>
    ) : null}</Loaded>
  );
}

/* ---- skills ---- */
const SKILL_STATE = {
  ready: ['working', 'Ready'], new: ['asks', 'Waits for your yes'], changed: ['asks', 'Changed since your yes'], broken: ['stopped', 'Cannot be read'],
};
const skillWho = (s) => s.owner ? `${s.owner}'s own` : s.only.length ? 'Only ' + listed(s.only) : s.off.length ? 'Everyone but ' + listed(s.off) : 'Every coworker';
const skillState = (s) => s.state === 'new' && s.at ? ['', 'Switched off'] : SKILL_STATE[s.state] || ['', s.state];

function SkillsTab({ d, place, go, os, reload }) {
  const [adding, setAdding] = useState(!!place.add);
  useEffect(() => { if (place.add) setAdding(true); }, [place.add]);
  const open = place.skill && !place.add ? place.skill : '';
  const sorted = useMemo(() => [...d.skills].sort((a, b) => (a.state === 'ready') - (b.state === 'ready') || b.last - a.last || a.name.localeCompare(b.name)), [d.skills]);
  return (
    <Stack gap={4}>
      <Row gap={3} wrap>
        <Grow><Hint>A skill is a how-to a coworker follows, written as a plain file. Coworkers write their own as they learn; you can add more and choose who follows them.</Hint></Grow>
        <Button kind="primary" onClick={() => setAdding(true)}>Add a skill</Button>
      </Row>
      {sorted.length ? <div className="library-grid">{sorted.map(s => {
        const [tone, word] = skillState(s);
        return (
          <Card key={s.id} onPress={() => go({ tab: 'skills', skill: s.id })}>
            <Stack gap={2}>
              <Row gap={2}><Grow><div className="library-name">{s.name}</div></Grow><Pill tone={tone}>{word}</Pill></Row>
              <div className="library-card-about">{s.about}</div>
              <Row gap={2}>{s.owner ? <Avatar name={s.owner} size={20} /> : null}<Grow><Hint>{skillWho(s)}</Hint></Grow>
                <Hint>{s.used ? `Followed ${many(s.used, 'time')}` : 'Not followed yet'}</Hint></Row>
            </Stack>
          </Card>
        );
      })}</div> : <Empty title="No skills yet" action={<Button kind="primary" onClick={() => setAdding(true)}>Add a skill</Button>}>
        When a coworker works out how to do something it writes it down here. You can also bring in skills written for other AI tools: they use the same open format.</Empty>}
      {adding ? <AddSkill onClose={() => { setAdding(false); if (place.add) go({ tab: 'skills' }); }}
                          onAdded={(s) => { setAdding(false); reload(); go({ tab: 'skills', skill: s.id }); }} /> : null}
      {open ? <SkillSheet id={open} d={d} os={os} onClose={() => go({ tab: 'skills' })} reload={reload} go={go} /> : null}
    </Stack>
  );
}

function AddSkill({ onClose, onAdded }) {
  const [from, setFrom] = useState('');
  const [run, busy] = useAction();
  const add = async () => { const out = await run(() => api.post('/cos/kit/skills', { from })); if (out) onAdded(out.skill); };
  return (
    <Sheet title="Add a skill" onClose={onClose}
           actions={<><Button onClick={onClose}>Not now</Button><Button kind="primary" disabled={busy || !from.trim()} onClick={add}>{busy ? 'Fetching and checking…' : 'Fetch it and check it'}</Button></>}>
      <Field label="Where the skill is" hint="Paste the skill's text, the address of its SKILL.md file, or a file or folder on this computer.">
        <TextArea value={from} onChange={e => setFrom(e.target.value)} autoFocus style={{ minHeight: 150 }}
                  placeholder={'https://github.com/someone/skills/tree/main/weekly-report\n\nor\n\n---\nname: weekly-report\ndescription: Write the weekly note from this week\'s finished jobs\n---\n\n1. …'} />
      </Field>
      <Banner>It is filed switched off and checked. Nobody follows it until you have read all of it and said yes.</Banner>
    </Sheet>
  );
}

function Findings({ findings }) {
  const loud = findings.filter(f => f.level !== 'note');
  return (
    <Stack gap={2}>
      <Label>What the check found</Label>
      {!loud.length ? <div className="library-finding"><i /><div>Nothing hidden, no request for keys and no attempt to answer for you. Read it anyway: a check cannot judge whether the steps are good.</div></div> : null}
      {findings.map((f, i) => <div key={i} className={'library-finding ' + f.level}><i /><div>{f.text}{f.quote ? <q>{f.quote}</q> : null}</div></div>)}
    </Stack>
  );
}

function SkillSheet({ id, d, os, onClose, reload, go }) {
  const load = useLoad('/cos/kit/skills/' + enc(id), { on: 'kit.' });
  const [run, busy] = useAction();
  const [sure, setSure] = useState(false);
  const s = load.data && load.data.skill;
  const act = (path, body, done, close) => run(() => api.post(`/cos/kit/skills/${enc(id)}/${path}`, body || {}), done).then(out => {
    if (!out) return; reload(); if (close) onClose(); else if (out.id && out.id !== id) go({ tab: 'skills', skill: out.id }); else load.reload();
  });
  if (!s) return <Sheet title="Skill" onClose={onClose}><Loaded load={load}><span /></Loaded></Sheet>;
  const waits = s.state === 'new' || s.state === 'changed';
  const stop = s.state === 'broken' || s.findings.some(f => f.level === 'stop');
  const door = s.waiting ? os.doors.find(x => x.kind === 'share' && x.title === s.waiting) : null;
  const names = d.coworkers.map(c => c.name);
  const has = (n) => s.owner ? s.owner === n : !s.off.includes(n) && (!s.only.length || s.only.includes(n));
  const [tone, word] = skillState(s);
  return (
    <Sheet title={s.name} onClose={onClose}
           actions={<>
             {sure ? <><Hint>Remove it from the Library for good?</Hint><Button kind="danger" disabled={busy} onClick={() => act('remove', {}, 'Skill removed', true)}>Yes, throw it away</Button><Button onClick={() => setSure(false)}>Keep it</Button></>
               : <Button kind="danger" onClick={() => setSure(true)}>Throw it away</Button>}
             <Grow />
             {s.state === 'ready' ? <Button disabled={busy} onClick={() => act('switch', { on: false }, 'Switched off for everyone')}>Switch it off</Button> : null}
             {waits && !stop && !door ? <Button kind="primary" disabled={busy} onClick={() => act('agree', { sha: s.sha }, s.owner ? 'Switched on' : 'Coworkers may follow it now')}>
               {s.owner ? `Yes, ${s.owner} may follow this` : 'Yes, coworkers may follow this'}</Button> : null}
           </>}>
      <Row gap={2} wrap><Pill tone={tone}>{word}</Pill><Hint>{skillWho(s)}{s.by ? ` · written by ${s.by}` : ''}{s.from ? ` · from ${s.from}` : ''}</Hint></Row>
      <div>{s.about}</div>
      {door ? <div className="library-wait"><Grow><strong>{s.asked_by || 'A coworker'} asks:</strong> {s.waiting}</Grow>
        <Button small onClick={() => os.answer(door, false)}>No</Button><Button small kind="primary" onClick={() => os.answer(door, true)}>Yes</Button></div> : null}
      {waits ? <Banner>{load.data.warning}</Banner> : null}
      {s.state === 'changed' ? <Banner>This is not the text you said yes to: the file was changed since. Nobody follows it until you have read it again.</Banner> : null}
      <Findings findings={s.findings} />
      <Stack gap={2}>
        <Label>All of it, exactly as a coworker reads it</Label>
        <pre className="library-pre tall" tabIndex={0}>{s.text}</pre>
        <Hint>{s.size.toLocaleString()} characters{s.files.length ? ` · comes with ${listed(s.files)}` : ''}</Hint>
      </Stack>
      {s.state === 'ready' ? (
        <Stack gap={2}>
          <Label>Who follows it</Label>
          {s.owner ? <Row gap={2} wrap><Grow><Hint>Only {s.owner}, who wrote it.</Hint></Grow>
            <Button small disabled={busy} onClick={() => act('share', { with: 'all' }, 'Shared with every coworker')}>Share it with every coworker</Button></Row>
            : <>
              <div className="library-chips">{names.map(n => (
                <button key={n} className="library-chip" aria-pressed={has(n)} disabled={busy}
                        onClick={() => act('switch', { on: !has(n), coworker: n })}><Avatar name={n} size={22} />{n}</button>
              ))}</div>
              {s.off.length || s.only.length ? <Row><Button small disabled={busy} onClick={() => act('share', { with: 'all' }, 'Shared with every coworker')}>Share it with every coworker</Button></Row> : null}
            </>}
        </Stack>
      ) : null}
      <Stack gap={2}>
        <Label>Who followed it, and when</Label>
        {s.used_by.length ? <List>{s.used_by.slice(0, 12).map((u, i) => (
          <Item key={i} lead={<Avatar name={u.coworker} size={24} />} title={u.coworker} sub={u.how} trail={<Hint>{ago(u.at)}</Hint>} />
        ))}</List> : <Hint>{s.used ? `Followed ${many(s.used, 'time')} before this desktop kept track of who.` : 'Nobody has followed it yet.'}</Hint>}
      </Stack>
    </Sheet>
  );
}

/* ---- connectors ---- */
const RULES = [['auto', 'Goes ahead'], ['ask', 'Asks you first'], ['off', 'Never']];

function ConnectorsTab({ d, place, go, os, reload }) {
  const [adding, setAdding] = useState(!!place.add);
  useEffect(() => { if (place.add) setAdding(true); }, [place.add]);
  const used = useLoad('/cos/kit/connectors', { on: 'kit.connector' });
  return (
    <Stack gap={4}>
      <Row gap={3} wrap>
        <Grow><Hint>A connector lets a coworker use a service outside the office. Looking things up goes ahead; anything that changes something asks you first, unless you say otherwise for that tool.</Hint></Grow>
        <Button kind="primary" onClick={() => setAdding(true)}>Add a connector</Button>
      </Row>
      {d.connectors.length ? d.connectors.map(c => <ConnectorCard key={c.id} c={c} d={d} reload={reload} open={place.connector === c.id} />)
        : <Empty title="No connectors yet" action={<Button kind="primary" onClick={() => setAdding(true)}>Add a connector</Button>}>
          Connect a service that speaks MCP, like a tracker, a calendar or your notes. You choose which coworkers may use it.</Empty>}
      {used.data && used.data.used.length ? (
        <Card><Stack gap={2}><Label>Used lately</Label>
          <List>{used.data.used.slice(0, 8).map((u, i) => (
            <Item key={i} lead={<Avatar name={u.coworker} size={24} />} title={`${u.coworker} used ${u.connector}`} sub={u.tool + (u.ok ? '' : ' · it did not work')} trail={<Hint>{ago(u.at)}</Hint>} />
          ))}</List></Stack></Card>
      ) : null}
      {adding ? <AddConnector d={d} onClose={() => { setAdding(false); if (place.add) go({ tab: 'connectors' }); }} onAdded={() => { setAdding(false); reload(); }} /> : null}
    </Stack>
  );
}

function ConnectorCard({ c, d, reload, open }) {
  const [run, busy] = useAction();
  const [more, setMore] = useState(open || c.tools.length <= 4);
  const [token, setToken] = useState(null);
  const [sure, setSure] = useState(false);
  const act = (path, body, done) => run(() => api.post(`/cos/kit/connectors/${enc(c.id)}/${path}`, body || {}), done).then(ok => { if (ok) reload(); return ok; });
  const everyone = c.who === 'all';
  const has = (n) => everyone || c.who.includes(n);
  const flip = (n) => {
    const names = d.coworkers.map(x => x.name);
    const next = has(n) ? names.filter(x => has(x) && x !== n) : [...(everyone ? names : c.who), n];
    act('who', { who: next }, has(n) ? `${n} can no longer use ${c.name}` : `${n} may now use ${c.name}`);
  };
  const asks = c.tools.filter(t => t.rule === 'ask').length, goes = c.tools.filter(t => t.rule === 'auto').length;
  return (
    <Card>
      <Stack gap={3}>
        <Row gap={3}>
          <span className="library-mark"><PlugIcon /></span>
          <Grow><div className="library-name">{c.name}</div>
            <Hint>{c.kind === 'address' ? (c.where === 'this computer' ? 'On ' : 'At ') : 'A program on this computer: '}{c.where}{c.has_token ? ' · its token is kept on this computer and is never shown' : ''}</Hint></Grow>
          <Toggle label={`${c.name} is switched on`} checked={c.on} disabled={busy} onChange={e => act('switch', { on: e.target.checked }, e.target.checked ? 'Switched on' : 'Switched off')} />
        </Row>
        {c.problem ? <Banner tone="bad" action={<Button small disabled={busy} onClick={() => act('check', {}, 'It answers again')}>Try it again</Button>}>{c.problem}</Banner> : null}
        <Stack gap={2}>
          <Label>Who may use it</Label>
          <div className="library-chips">
            <button className="library-chip plain" aria-pressed={everyone} disabled={busy} onClick={() => act('who', { who: everyone ? [] : 'all' }, everyone ? 'Nobody has it now' : `Every coworker may now use ${c.name}`)}>Every coworker</button>
            {d.coworkers.map(w => <button key={w.name} className="library-chip" aria-pressed={has(w.name)} disabled={busy} onClick={() => flip(w.name)}><Avatar name={w.name} size={22} />{w.name}</button>)}
          </div>
        </Stack>
        <Stack gap={1}>
          <Row gap={2}><Grow><Label>{many(c.tools.length, 'tool')}</Label><Hint>{goes} go ahead, {asks} ask you first.</Hint></Grow>
            {c.tools.length > 4 ? <Button small kind="ghost" onClick={() => setMore(m => !m)}>{more ? 'Show fewer' : 'Show them all'}</Button> : null}</Row>
          {(more ? c.tools : c.tools.slice(0, 4)).map(t => (
            <div key={t.name} className="library-tool">
              <Grow><strong>{t.title}</strong> {t.reads ? <Pill>Only looks</Pill> : <Pill tone="asks">Can change things</Pill>}<Hint>{t.about}</Hint></Grow>
              <Select aria-label={`When ${c.name} may ${t.title}`} value={t.rule} disabled={busy} onChange={e => act('rule', { tool: t.name, rule: e.target.value })}>
                {RULES.map(([v, w]) => <option key={v} value={v}>{w}</option>)}
              </Select>
            </div>
          ))}
        </Stack>
        <Row gap={2} wrap>
          <Button small disabled={busy} onClick={() => act('check', {}, 'It answers, and its tools are up to date')}>Check it</Button>
          {c.kind === 'address' ? <Button small onClick={() => setToken('')}>Replace its token</Button> : null}
          <Grow />
          {sure ? <><Hint>Remove {c.name} and its token?</Hint><Button small kind="danger" disabled={busy} onClick={() => act('remove', {}, 'Connector removed')}>Yes, remove it</Button><Button small onClick={() => setSure(false)}>Keep it</Button></>
            : <Button small kind="danger" onClick={() => setSure(true)}>Remove</Button>}
        </Row>
      </Stack>
      {token !== null ? (
        <Sheet title={`A new token for ${c.name}`} onClose={() => setToken(null)}
               actions={<><Button onClick={() => setToken(null)}>Leave it</Button><Button kind="primary" disabled={busy || !token.trim()} onClick={() => act('token', { token }, 'New token saved').then(ok => ok && setToken(null))}>Save the token</Button></>}>
          <Field label="Access token" hint="Paste it once. It is kept in one file on this computer and is never shown again, here or anywhere else.">
            <Input type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} autoFocus />
          </Field>
        </Sheet>
      ) : null}
    </Card>
  );
}

function AddConnector({ d, onClose, onAdded }) {
  const [from, setFrom] = useState('');
  const [token, setToken] = useState('');
  const [who, setWho] = useState([]);
  const [run, busy] = useAction();
  const names = d.coworkers.map(c => c.name);
  const add = async () => {
    const out = await run(() => api.post('/cos/kit/connectors', { from, token, who }));
    if (out) { setToken(''); onAdded(out); }
  };
  return (
    <Sheet title="Add a connector" onClose={onClose}
           actions={<><Button onClick={onClose}>Not now</Button><Button kind="primary" disabled={busy || !from.trim()} onClick={add}>{busy ? 'Asking it for its tools…' : 'Connect it'}</Button></>}>
      <Field label="Its address, command or settings" hint="Whatever the connector's own page says to use. Nothing is kept unless it answers.">
        <TextArea value={from} onChange={e => setFrom(e.target.value)} autoFocus placeholder={'https://mcp.example.com/mcp\n\nor a command, like: npx -y some-connector'} />
      </Field>
      <Field label="Access token, if it needs one" hint="Paste it once. It is kept in one file on this computer and is never shown again, here or anywhere else.">
        <Input type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} />
      </Field>
      <Stack gap={2}>
        <Label>Who may use it</Label>
        <div className="library-chips">
          <button className="library-chip plain" aria-pressed={who === 'all'} onClick={() => setWho(who === 'all' ? [] : 'all')}>Every coworker</button>
          {names.map(n => { const on = who === 'all' || who.includes(n); return (
            <button key={n} className="library-chip" aria-pressed={on}
                    onClick={() => setWho(on ? names.filter(x => (who === 'all' || who.includes(x)) && x !== n) : [...(who === 'all' ? names : who), n])}><Avatar name={n} size={22} />{n}</button>
          ); })}
        </div>
        <Hint>{who === 'all' ? 'Every coworker, and any you add later.' : who.length ? `Only ${listed(who)}.` : 'Nobody yet. You can choose later.'} A connector program runs on this computer as you, so add only ones you trust.</Hint>
      </Stack>
    </Sheet>
  );
}

/* ---- Home card, command bar, icons ---- */
function LibrarySummary({ os }) {
  const load = useLoad(os.has('kit') ? '/cos/kit' : '', { on: 'kit.' });
  useEffect(() => { remember(load.data); }, [load.data]);
  const d = load.data;
  if (!os.has('kit')) return <Hint>The Library is not running in this office.</Hint>;
  if (!d) return <Hint>Opening…</Hint>;
  const notes = d.team.notes + (d.team.core_size ? 1 : 0) + d.coworkers.reduce((a, c) => a + c.notes + (c.core_size ? 1 : 0), 0)
    + d.projects.reduce((a, p) => a + p.notes + (p.core_size ? 1 : 0), 0);
  const waits = d.skills.filter(s => s.state === 'new' || s.state === 'changed').length + d.waiting.length;
  const last = [...os.events].reverse().find(e => e.kind === 'kit.remembered' || e.kind === 'kit.skill_added');
  return (
    <Stack gap={2}>
      <div style={{ fontWeight: 700, fontSize: 'var(--t-lg)' }}>{many(notes, 'note')}, {many(d.skills.length, 'skill')}, {many(d.connectors.length, 'connector')}</div>
      {waits ? <Row><Pill tone="asks">{many(waits, 'thing')} {waits === 1 ? 'waits' : 'wait'} for your yes</Pill></Row> : null}
      {last ? <Hint>{last.text}</Hint> : <Hint>Shared by {many(d.coworkers.length, 'coworker')}, on any AI.</Hint>}
    </Stack>
  );
}

const svg = (children) => <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{children}</svg>;
const small = (children) => <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{children}</svg>;
const LibraryIcon = () => svg(<><path d="M5 4h3v16H5z" /><path d="M10.5 4h3v16h-3z" /><path d="m16 6.2 2.9-.8 3 13.6-2.9.8z" /></>);
const SearchIcon = () => small(<><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4.5 4.5" /></>);
const TeamIcon = () => small(<><circle cx="9" cy="9" r="3.2" /><path d="M3 19c.6-3 2.9-4.8 6-4.8s5.4 1.8 6 4.8" /><circle cx="17" cy="8" r="2.4" /><path d="M17.5 13.5c2 .4 3.2 1.8 3.600 3.8" /></>);
const FolderIcon = () => small(<path d="M3.5 7a1.5 1.5 0 0 1 1.5-1.5h4l2 2.2h8A1.5 1.5 0 0 1 20.5 9.200v8.300A1.5 1.5 0 0 1 19 19H5a1.5 1.5 0 0 1-1.5-1.5z" />);
const PlugIcon = () => small(<><path d="M9 3v5M15 3v5" /><path d="M6.5 8h11v3.5a5.5 5.5 0 0 1-11 0z" /><path d="M12 17v4" /></>);

registerApp({
  id: 'library', name: 'Library', icon: LibraryIcon, order: 50, component: LibraryApp, size: { w: 1040, h: 700 },
  summary: LibrarySummary,
  badge: () => seen.waiting,
  commands: (os) => {
    const names = seen.coworkers.length ? seen.coworkers : [...new Set(os.events.map(e => e.coworker).filter(Boolean))];
    return [
      ...names.map(n => ({ id: 'library:knows:' + n, title: `What does ${n} know?`, run: () => os.open('library', 'knows/' + n) })),
      { id: 'library:team', title: 'Open the team notes', run: () => os.open('library', 'memory/team') },
      { id: 'library:skill', title: 'Add a skill', run: () => os.open('library', 'skills/add') },
      { id: 'library:connector', title: 'Add a connector', run: () => os.open('library', 'connectors/add') },
      { id: 'library:skills', title: 'See every skill', run: () => os.open('library', 'skills') },
      { id: 'library:map', title: 'Open the Library map', run: () => os.open('classic', 'library') },
    ];
  },
});
