/* The board: every agent in the office on one page. Who is working and on what,
   what is waiting to start and why, what repeats, and what today has cost.
   Also the When menu of the box on Home. The deciding is done by the office
   (crew.py); this shows it and passes on what the person picks. */
import { aiLabel, api, baseName, shortModel, statusOf, toneOf, verb } from './home.jsx';

const { useState, useEffect } = React;

/* ── Times ───────────────────────────────────────────────────────────────── */
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
const EVERY = [['15m', '15 minutes'], ['30m', '30 minutes'], ['1h', 'hour'], ['2h', '2 hours'], ['3h', '3 hours'], ['4h', '4 hours'], ['6h', '6 hours'], ['12h', '12 hours']];
export const NOW = { kind: 'now', at: '22:00', day: 1, every: '1h', cron: '0 9 * * 1-5', until: '', commands: '', catchUp: true };
const two = (n) => String(n).padStart(2, '0');
const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (_e) { return ''; } };

export function toCron(w) {
  const [h, m] = (w.at || '0:0').split(':').map(Number);
  if (w.kind === 'daily') return `${m} ${h} * * *`;
  if (w.kind === 'weekdays') return `${m} ${h} * * 1-5`;
  if (w.kind === 'weekly') return `${m} ${h} * * ${w.day}`;
  if (w.kind === 'every') return w.every.endsWith('m') ? `*/${parseInt(w.every, 10)} * * * *` : w.every === '1h' ? '0 * * * *' : `0 */${parseInt(w.every, 10)} * * *`;
  return w.cron.trim();
}
/* The same choice, read back from a cron line. One we did not write stays a cron line. */
export function fromCron(line) {
  const at = /^(\d+) (\d+) \* \* (\*|1-5|[0-6])$/.exec(line);
  if (at) {
    const kind = at[3] === '*' ? 'daily' : at[3] === '1-5' ? 'weekdays' : 'weekly';
    return { kind, at: `${two(at[2])}:${two(at[1])}`, ...(kind === 'weekly' ? { day: +at[3] } : {}) };
  }
  const every = line === '0 * * * *' ? '1h' : line.replace(/^\*\/(\d+) \* \* \* \*$/, '$1m').replace(/^0 \*\/(\d+) \* \* \*$/, '$1h');
  return EVERY.some(e => e[0] === every) ? { kind: 'every', every } : { kind: 'cron', cron: line };
}
export function sayWhen(w) {
  if (w.kind === 'now') return 'Now';
  if (w.kind === 'later') return 'At ' + w.at;
  if (w.kind === 'daily') return 'Every day at ' + w.at;
  if (w.kind === 'weekdays') return 'Weekdays at ' + w.at;
  if (w.kind === 'weekly') return `${DAYS[w.day]}s at ${w.at}`;
  if (w.kind === 'every') return 'Every ' + (EVERY.find(e => e[0] === w.every) || [])[1];
  return 'Repeats: ' + w.cron;
}
const nextAt = (hhmm) => {
  const [h, m] = hhmm.split(':').map(Number), d = new Date();
  d.setHours(h, m, 0, 0);
  if (d <= new Date()) d.setDate(d.getDate() + 1);
  return d.getTime();
};
const repeats = (w) => w.kind !== 'now' && w.kind !== 'later';

/* Start a job, put it in line, or make it repeat. → {id} | {queued} | {schedule} */
export function sendJob(job, w) {
  const more = { until: w.until, tz: zone(), commands: w.commands };
  if (repeats(w)) return api('/crew/schedules', { ...job, ...more, cron: toCron(w), catchUp: w.catchUp });
  return api('/runs', { ...job, ...more, queue: true, ...(w.kind === 'later' ? { startAt: nextAt(w.at) } : {}) });
}

const KINDS = [['now', 'Now'], ['later', 'Later'], ['daily', 'Every day'], ['weekdays', 'Weekdays'], ['weekly', 'Once a week'], ['every', 'Every few hours'], ['cron', 'My own times']];
export function WhenForm({ when, setWhen, access, ownRules, only }) {
  const set = (p) => setWhen({ ...when, ...p });
  const timed = ['later', 'daily', 'weekdays', 'weekly'].includes(when.kind);
  return (
    <div className="hm-when">
      <label>Start
        <select value={when.kind} onChange={e => set({ kind: e.target.value })}>
          {KINDS.filter(x => !only || !['now', 'later'].includes(x[0])).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      {when.kind === 'weekly' && <label>Day
        <select value={when.day} onChange={e => set({ day: +e.target.value })}>{DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}</select>
      </label>}
      {timed && <label>Time<input type="time" required value={when.at} onChange={e => e.target.value && set({ at: e.target.value })} /></label>}
      {when.kind === 'every' && <label>Every
        <select value={when.every} onChange={e => set({ every: e.target.value })}>{EVERY.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
      </label>}
      {when.kind === 'cron' && <label>Minute, hour, day, month, weekday
        <input value={when.cron} spellCheck={false} onChange={e => set({ cron: e.target.value })} /></label>}
      <label>Keep working until
        <input type="time" value={when.until} onChange={e => set({ until: e.target.value })} />
        <span className="hm-dim">{when.until ? 'When it finishes early, it looks for the next useful piece of the same work. It stops when nothing is left.' : 'Leave empty to stop when the job is done.'}</span>
      </label>
      {access !== 'look' && !ownRules && <label>Commands it may run without asking
        <textarea rows={2} spellCheck={false} placeholder="npm test" value={when.commands} onChange={e => set({ commands: e.target.value })} />
        <span className="hm-dim">One per line, matched exactly. Anything else waits for your yes.</span>
      </label>}
      {repeats(when) && <label className="hm-tick"><input type="checkbox" checked={when.catchUp} onChange={e => set({ catchUp: e.target.checked })} />If the office was off, start when it is back</label>}
      {when.kind !== 'now' && access === 'ask' && <p className="hm-dim">It asks before every change, so it will wait for you. Pick “Edit files” or “Look only” to let it work while you are away.</p>}
    </div>
  );
}

/* ── Numbers ─────────────────────────────────────────────────────────────── */
export const tokens = (n) => (n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1000 ? Math.round(n / 1000) + 'k' : String(n || 0)) + ' tokens';
const dollars = (n) => (n > 0 && n < 0.01 ? 'under $0.01' : 'about $' + n.toFixed(2));
export function money({ billing, cost, known }) {
  if (billing === 'free') return 'free, on this computer';
  if (billing === 'plan') return 'in your plan';
  if (billing === 'unknown' || (!known && !cost)) return 'price not known';
  return (known ? '' : 'at least ') + dollars(cost);
}
export const moneyOf = (r) => money({ billing: r.billing, cost: r.cost || 0, known: r.costKnown });
const lasted = (ms) => { const m = Math.floor(Math.max(0, ms) / 60000); return m < 1 ? 'under a minute' : m < 60 ? m + ' min' : `${Math.floor(m / 60)} h ${m % 60} min`; };
export const tally = (r) => [r.tokens ? tokens(r.tokens) : '', r.billing && r.tokens ? moneyOf(r) : '', r.finishedAt ? lasted(r.finishedAt - r.startedAt) : ''].filter(Boolean).join(' · ');
function onDay(t) {
  const d = new Date(t), now = new Date(), days = Math.round((new Date(t).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / 86400000);
  const time = `${two(d.getHours())}:${two(d.getMinutes())}`;
  const day = days === 0 ? 'today' : days === 1 ? 'tomorrow' : days === -1 ? 'yesterday'
    : d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}) });
  return `${day} at ${time}`;
}

/* ── The board ───────────────────────────────────────────────────────────── */
const whoBy = (via) => (via.round > 1 ? `Night shift, round ${via.round}` : via.kind === 'schedule' ? 'Repeating job'
  : via.kind === 'agent' ? `Handed on by ${via.name}` : via.kind === 'shift' ? 'Night shift' : '');
const doing = (r) => (r.waiting ? 'Waiting for your yes' : r.doing && r.doing.name ? `${verb(r.doing)} ${r.doing.arg}` : r.kind === 'work' ? 'Thinking' : 'Working');

function Row({ tone, title, meta, onOpen, children }) {
  return (
    <li className="hm-crewrow">
      <span className={'hm-dot ' + tone} aria-hidden="true" />
      <div className="hm-crewtext">
        {onOpen ? <button type="button" className="hm-crewname" onClick={onOpen}>{title}</button> : <b className="hm-crewname">{title}</b>}
        {meta.filter(Boolean).map((m, i) => <span key={i} className="hm-dim">{m}</span>)}
      </div>
      <div className="hm-row">{children}</div>
    </li>
  );
}

function Repeating({ s, act, onOpen }) {
  const [edit, setEdit] = useState(null), [sure, setSure] = useState(false), [err, setErr] = useState('');
  const shape = { ...NOW, ...fromCron(s.cron), until: s.until, commands: s.commands.join('\n'), catchUp: s.catchUp };
  const save = async (e) => {
    e.preventDefault();
    setErr('');
    if (await act('/crew/schedules', { id: s.id, prompt: edit.prompt, cron: toCron(edit.when), tz: zone(), until: edit.when.until, commands: edit.when.commands, catchUp: edit.when.catchUp }, 'POST', setErr)) setEdit(null);
  };
  return (<>
    <Row tone={!s.enabled ? '' : s.last && toneOf(s.last) === 'bad' ? 'bad' : 'ok'} title={s.name} onOpen={() => setEdit(edit ? null : { prompt: s.prompt, when: shape })}
      meta={[`${sayWhen(shape)}${s.until ? `, until ${s.until}` : ''} · ${aiLabel(s.driver)} · 📁 ${baseName(s.cwd)}`,
        s.enabled ? `Next: ${onDay(s.nextAt)}` : 'Paused', s.note]}>
      {s.last && <button type="button" className="hm-link" onClick={() => onOpen(s.last.id)}>Last: {statusOf(s.last)}</button>}
      <button type="button" className="hm-btn" onClick={() => act(`/crew/schedules/${s.id}/run`)}>Start now</button>
      <button type="button" className="hm-btn" onClick={() => act('/crew/schedules', { id: s.id, enabled: !s.enabled })}>{s.enabled ? 'Pause' : 'Turn on'}</button>
    </Row>
    {edit && (
      <li><form className="hm-edit" onSubmit={save}>
        <textarea aria-label="What it does" rows={3} value={edit.prompt} onChange={e => setEdit({ ...edit, prompt: e.target.value })} />
        <WhenForm only when={edit.when} setWhen={w => setEdit({ ...edit, when: w })} access={s.access} />
        <div className="hm-row"><button className="hm-btn primary">Save</button><button type="button" className="hm-btn" onClick={() => setEdit(null)}>Close</button>
          <span className="hm-grow" />
          {sure ? <><span>Remove it for good?</span><button type="button" className="hm-btn danger" onClick={() => act(`/crew/schedules/${s.id}`, null, 'DELETE')}>Remove</button><button type="button" className="hm-btn" onClick={() => setSure(false)}>Keep</button></>
            : <button type="button" className="hm-btn" onClick={() => setSure(true)}>Remove</button>}</div>
        {err && <p className="hm-err" role="alert">{err}</p>}
      </form></li>
    )}
  </>);
}

export function Board({ crew, reload, onOpen, onNew, onBack }) {
  const [err, setErr] = useState('');
  const [cap, setCap] = useState(null);
  const [, beat] = useState(0);
  useEffect(() => { const t = setInterval(() => beat(n => n + 1), 30000); return () => clearInterval(t); }, []);
  /* `say` is where the bad news goes: beside the form that caused it. */
  const act = async (path, body = {}, method = 'POST', say = setErr) => {
    setErr('');
    try { await api(path, body, method); await reload(); return true; } catch (e) { say(e.message); return false; }
  };
  if (!crew) return <section className="hm-board"><p className="hm-dim">Looking…</p></section>;
  const lead = crew.now.filter(r => !r.helperOf), helpers = crew.now.filter(r => r.helperOf);
  const { today } = crew;
  const saveCap = () => { if (cap !== null && +cap !== crew.dayLimit) act('/crew/settings', { dayLimit: +cap || 0 }); setCap(null); };
  return (
    <section className="hm-board" aria-label="Everyone at work">
      <header className="hm-row">
        <button type="button" className="hm-btn hm-back" onClick={onBack} aria-label="Back to all jobs">←</button>
        <h1>Everyone at work</h1><span className="hm-grow" />
        <label className="hm-inline">Jobs at once
          <select value={crew.limit} onChange={e => act('/crew/settings', { limit: +e.target.value })}>
            {Array.from({ length: crew.limitMax }, (_x, i) => <option key={i + 1}>{i + 1}</option>)}
          </select>
        </label>
        <button type="button" className="hm-btn primary" onClick={onNew}>+ New job</button>
      </header>
      {err && <p className="hm-err" role="alert">{err}</p>}

      <h2>Working now <span className="hm-dim">{lead.filter(r => !r.waiting).length} of {crew.limit}</span></h2>
      {!lead.length && <p className="hm-dim">Nobody is working.</p>}
      <ul>{lead.map(r => {
        const mine = helpers.filter(h => h.helperOf === r.id);
        return (
          <React.Fragment key={r.id}>
            <Row tone={toneOf(r)} title={r.prompt.split('\n')[0]} onOpen={r.kind === 'work' ? () => onOpen(r.id) : null}
              meta={[doing(r), [r.agentId && r.agentName, r.driver ? aiLabel(r.driver) + (r.model ? ' · ' + shortModel(r.model) : '') : r.agentName, r.cwd && '📁 ' + baseName(r.cwd), lasted(Date.now() - r.startedAt), tally(r)].filter(Boolean).join(' · '), whoBy(r.via || {})]}>
              {r.waiting && <button type="button" className="hm-btn primary" onClick={() => onOpen(r.id)}>Answer</button>}
              <button type="button" className="hm-btn danger" onClick={() => act(`/runs/${r.id}/cancel`)}>Stop</button>
            </Row>
            {mine.length > 0 && <li className="hm-helpers"><ul>{mine.map(h => <Row key={h.id} tone="run" title={h.prompt.split('\n')[0]} meta={[`Helper · ${aiLabel(h.driver)} · ${doing(h)}`]} />)}</ul></li>}
          </React.Fragment>
        );
      })}</ul>

      <h2>Up next <span className="hm-dim">{crew.queue.length || ''}</span></h2>
      {!crew.queue.length && <p className="hm-dim">Nothing is waiting. A job that cannot start yet waits here.</p>}
      <ul>{crew.queue.map((q, i) => (
        <Row key={q.id} tone={q.needsYou ? 'wait' : ''} title={q.via.round > 1 ? 'The next round of the night shift' : q.prompt.split('\n')[0]}
          meta={[q.startAt > Date.now() ? `Starts ${onDay(q.startAt)}` : q.why, [aiLabel(q.driver), q.cwd ? '📁 ' + baseName(q.cwd) : 'New folder', whoBy(q.via)].filter(Boolean).join(' · ')]}>
          {i > 0 && !q.needsYou && <button type="button" className="hm-btn" onClick={() => act(`/crew/queue/${q.id}/first`)}>Move to top</button>}
          {(q.needsYou || q.startAt > Date.now() || /spending limit/.test(q.why)) && <button type="button" className="hm-btn" onClick={() => act(`/crew/queue/${q.id}/start`)}>Start now</button>}
          <button type="button" className="hm-btn" onClick={() => act(`/crew/queue/${q.id}/remove`)}>Remove</button>
        </Row>
      ))}</ul>

      <h2>Repeating</h2>
      {!crew.schedules.length && <p className="hm-dim">Start a new job and set When to a repeating time.</p>}
      <ul>{crew.schedules.map(s => <Repeating key={s.id} {...{ s, act, onOpen }} />)}</ul>

      <h2>Today</h2>
      {today.jobs ? (
        <table className="hm-spend">
          <thead><tr><th scope="col">AI</th><th scope="col">Jobs</th><th scope="col">Used</th><th scope="col">Cost</th></tr></thead>
          <tbody>{today.by.map(b => <tr key={b.driver + b.billing}><td>{b.driver ? aiLabel(b.driver) : 'Office coworkers'}</td><td>{b.jobs}</td><td>{tokens(b.tokens)}</td><td>{money(b)}</td></tr>)}</tbody>
          <tfoot><tr><th scope="row">Total</th><td>{today.jobs}</td><td>{tokens(today.tokens)}</td><td>{today.cost || today.known ? (today.known ? '' : 'at least ') + (today.cost ? dollars(today.cost) : '$0.00') : 'price not known'}</td></tr></tfoot>
        </table>
      ) : <p className="hm-dim">No jobs yet today.</p>}
      <label className="hm-inline">Spending limit a day, in dollars
        <input type="number" min="0" step="1" inputMode="decimal" placeholder="None" value={cap ?? (crew.dayLimit || '')} onChange={e => setCap(e.target.value)} onBlur={saveCap} onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur(); }} />
      </label>
      <p className="hm-dim">Past the limit, waiting and repeating jobs hold until tomorrow. Jobs already going finish, and you can still start one yourself. Costs are worked out from list prices, so your bill can differ. Plans and AIs with no known price are not counted.</p>
    </section>
  );
}

/* What is lined up behind one job, under its page. */
export function UpNext({ crew, id, reload }) {
  const mine = ((crew && crew.queue) || []).filter(q => q.continueFrom === id);
  return mine.map(q => (
    <div key={q.id} className="hm-next">
      <span className="hm-one"><b>Next:</b> {q.via.round > 1 ? 'the next round of the night shift' : q.prompt.split('\n')[0]}</span>
      <span className="hm-dim">{aiLabel(q.driver)}{q.needsYou ? ` · ${q.why}` : ''}</span>
      {q.needsYou && <button type="button" className="hm-link" onClick={() => api(`/crew/queue/${q.id}/start`, {}).then(reload, reload)}>Start now</button>}
      <button type="button" className="hm-link" onClick={() => api(`/crew/queue/${q.id}/remove`, {}).then(reload, reload)}>Remove</button>
    </div>
  ));
}
