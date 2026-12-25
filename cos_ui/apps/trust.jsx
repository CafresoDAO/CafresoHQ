/* Trust: am I safe, what may happen without me, what it may cost, what
   protects me, what happened, and the one button that stops it all. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import {
  Page, Card, Button, Pill, Stack, Row, Grow, Label, Hint, Avatar, Meter, Tabs, Sheet, Banner, Loaded, Empty,
  Field, Input, Select, Toggle, List, Item, Spinner, money, ago, clock,
} from '../design/ui.jsx';
import './trust.css';

const TABS = [['ask', 'Ask me first'], ['limits', 'Limits'], ['protection', 'Protection'], ['logbook', 'Logbook']];
const dayWords = (s) => new Date(s * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'long' });
const hourWords = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function Mark({ ok }) {
  const tone = ok === true ? 'good' : ok === false ? 'bad' : 'unknown';
  return (
    <span className={'trust-mark ' + tone} role="img" aria-label={ok === true ? 'Held' : ok === false ? 'Did not hold' : 'Not tried'}>
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        {ok === true ? <path d="M3 7.5 6 10.5 11 4" /> : ok === false ? <path d="M4 4l6 6M10 4l-6 6" /> : <path d="M4 7h6" />}
      </svg>
    </span>
  );
}

/* ---- the answer at the top ---- */
function Safe({ t, run, busy }) {
  const s = t.safe || { tone: 'warn', line: '', backs: [] };
  return (
    <div className={'trust-safe ' + s.tone}>
      <ShieldBig tone={s.tone} />
      <Grow>
        <Label>Am I safe?</Label>
        <div className="trust-safe-line">{s.line}</div>
        {s.backs && s.backs.length ? <ul className="trust-backs">{s.backs.map((b, i) => <li key={i}>{b}</li>)}</ul> : null}
        <Row gap={2} wrap className="trust-safe-foot">
          {t.checking ? <Row gap={2}><Spinner /><Hint>Trying to break out now…</Hint></Row>
            : <Hint>{t.checked ? 'Proved ' + ago(t.checked * 1000) + ' by trying it.' : 'Not tried yet.'}</Hint>}
          <Button small kind="ghost" disabled={busy || t.checking} onClick={() => run(() => api.post('/cos/trust/check'))}>Try again now</Button>
        </Row>
      </Grow>
    </div>
  );
}

/* ---- Ask me first ---- */
function AskFirst({ t, run, busy, reload, os }) {
  const [words, setWords] = useState('');
  const [reading, setReading] = useState(null);
  const timer = useRef(0);
  useEffect(() => {
    clearTimeout(timer.current);
    if (!words.trim()) { setReading(null); return undefined; }
    timer.current = setTimeout(() => {
      api.post('/cos/trust/standing/understand', { words }).then(j => setReading(j.reading), () => setReading(null));
    }, 350);
    return () => clearTimeout(timer.current);
  }, [words]);
  const give = async (body, done) => { const out = await run(() => api.post('/cos/trust/standing', body), done); if (out) { setWords(''); setReading(null); reload(); } };
  const byKind = useMemo(() => { const m = {}; (t.standing || []).forEach(r => { m[r.kind] = (m[r.kind] || 0) + 1; }); return m; }, [t.standing]);
  const q = t.quiet || {};
  return (
    <Stack gap={4}>
      {(t.stopped_asking || []).map((s, i) => (
        <Banner key={i} action={<Button small disabled={busy} onClick={() => run(() => api.post('/cos/trust/ask-again', { coworker: s.coworker, kind: s.kind }), 'It may ask again').then(reload)}>Let it ask again</Button>}>
          {s.words} It will not ask again until {hourWords(s.until)}.
        </Banner>
      ))}
      <Card>
        <Stack gap={3}>
          <div><Label>Standing permissions</Label><Hint>A yes you give ahead of time, for one coworker, one kind of thing and one place, with an end date. Everything else still asks.</Hint></div>
          <form onSubmit={e => { e.preventDefault(); if (reading && reading.ok) give({ words }, 'Permission given'); }}>
            <Field label="Say it in a sentence">
              <Input value={words} onChange={e => setWords(e.target.value)} placeholder="Mara may keep changes in Website until Friday" maxLength={300} />
            </Field>
            {reading ? (
              reading.ok
                ? <div className="trust-reading"><Grow><Hint>The office reads this as</Hint><div>{reading.sentence}</div>{reading.capped ? <Hint>A standing yes lasts 90 days at most.</Hint> : null}</Grow>
                    <Button kind="primary" disabled={busy} type="submit" onClick={() => give({ words }, 'Permission given')}>Give this permission</Button></div>
                : <div className="trust-reading no"><Hint>{reading.why}</Hint></div>
            ) : null}
          </form>
          {(t.suggest || []).map((s, i) => (
            <div key={i} className="trust-suggest">
              <Grow>You have said yes to this {plural(s.times, 'time', 'times')} lately: <strong>{s.words}</strong>.</Grow>
              <Button small disabled={busy} onClick={() => give({ coworker: s.coworker, kind: s.kind, target: s.target, days: 30 }, 'Permission given')}>Allow for 30 days</Button>
            </div>
          ))}
          {(t.standing || []).length ? (
            <List>
              {t.standing.map(r => (
                <Item key={r.id} lead={<Avatar name={r.coworker} size={28} />} title={r.words}
                      sub={r.used ? `Used ${plural(r.used, 'time', 'times')}, last ${ago(r.last_used * 1000)}.` : 'Not used yet.'}
                      trail={<Button small kind="danger" disabled={busy} aria-label={'Take back: ' + r.words}
                                     onClick={() => run(() => api.del('/cos/trust/standing/' + r.id), 'Taken back').then(reload)}>Take it back</Button>} />
              ))}
            </List>
          ) : <Hint>You have given none. Every door asks you.</Hint>}
        </Stack>
      </Card>

      <Card>
        <Stack gap={3}>
          <Row gap={3}>
            <Grow><Label>Quiet hours</Label><Hint>{q.on ? q.words : 'Choose hours when nobody asks you anything. A coworker that needs your yes waits; nothing is answered for you.'}</Hint></Grow>
            <Toggle label="Quiet hours" checked={!!q.on} disabled={busy} onChange={e => run(() => api.post('/cos/trust/quiet', { on: e.target.checked })).then(reload)} />
          </Row>
          <Row gap={3} wrap>
            <Field label="From"><Input type="time" value={q.from || '22:00'} disabled={busy} onChange={e => e.target.value && run(() => api.post('/cos/trust/quiet', { from: e.target.value })).then(reload)} /></Field>
            <Field label="Until"><Input type="time" value={q.to || '07:00'} disabled={busy} onChange={e => e.target.value && run(() => api.post('/cos/trust/quiet', { to: e.target.value })).then(reload)} /></Field>
          </Row>
          {(q.held || []).length ? (
            <List>
              {q.held.map(h => <Item key={h.id} lead={<Avatar name={h.coworker} size={28} />} title={h.title} sub={`${h.coworker || 'A coworker'} is waiting until ${hourWords(h.until)} to ask you.`}
                                     trail={<Button small disabled={busy} onClick={() => run(() => api.post('/cos/trust/ask-now', { door: h.id })).then(reload)}>Ask me now</Button>} />)}
            </List>
          ) : null}
        </Stack>
      </Card>

      <Card>
        <Stack gap={2}>
          <Row gap={3} wrap>
            <Grow><Label>The eight doors</Label><Hint>A coworker is free inside its room. You are asked when something would leave it, in one of these eight ways. Nothing else leaves.</Hint></Grow>
            {os.demo ? null : <Button small disabled={busy} onClick={() => run(() => api.post('/cos/trust/practice'), 'A practice card is waiting for you')}>Show me a practice card</Button>}
          </Row>
          <List>
            {(t.doors || []).map(d => (
              <Item key={d.kind} lead={<span className="trust-door-ico"><DoorIcon kind={d.kind} /></span>} title={d.name} sub={d.what}
                    trail={d.always_asked ? <Pill tone="asks">Always asked</Pill> : byKind[d.kind] ? <Pill tone="working">{plural(byKind[d.kind], 'standing yes', 'standing yeses')}</Pill> : <Pill>Asks you</Pill>} />
            ))}
          </List>
        </Stack>
      </Card>
    </Stack>
  );
}

/* ---- Limits ---- */
function Dollars({ label, hint, value, onSave, busy }) {
  const [v, setV] = useState(value == null ? '' : String(value));
  useEffect(() => { setV(value == null ? '' : String(value)); }, [value]);
  const changed = v !== (value == null ? '' : String(value));
  return (
    <form className="trust-dollars" onSubmit={e => { e.preventDefault(); if (changed) onSave(v === '' ? null : Number(v)); }}>
      <Field label={label} hint={hint}>
        <Row gap={2}><span className="trust-unit">$</span><Input type="number" min="0" step="0.5" inputMode="decimal" value={v} placeholder="No limit" onChange={e => setV(e.target.value)} />
          <Button small type="submit" kind={changed ? 'primary' : ''} disabled={busy || !changed}>Save</Button></Row>
      </Field>
    </form>
  );
}

function Limits({ t, run, busy, reload }) {
  const l = t.limits || {};
  const set = (body, done) => run(() => api.post('/cos/trust/limits', body), done || 'Limit saved').then(reload);
  const mine = useMemo(() => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch { return ''; } }, []);
  const left = l.day_ends ? Math.max(0, Math.round((l.day_ends * 1000 - Date.now()) / 3600000)) : 0;
  const [who, setWho] = useState('');
  return (
    <Stack gap={4}>
      {!l.zone_set && mine && (l.computer_is_utc || mine !== l.zone) && mine !== 'UTC' ? (
        <Banner action={<Button small disabled={busy} onClick={() => set({ zone: mine }, 'The day now follows your clock')}>Use {mine.replace(/_/g, ' ')}</Button>}>
          The office counts a day by {l.zone_label}. Your limit for today would start again at a strange hour.
        </Banner>
      ) : null}
      <Card>
        <Stack gap={3}>
          <Row gap={3} wrap>
            <Grow>
              <Label>Today</Label>
              <div className="trust-big">{money(l.office_spent_today ? l.office_spent_today.amount : 0)} <span>{l.office_day_unlimited ? 'spent, with no limit set' : 'of ' + money(l.office_day ? l.office_day.amount : 0)}</span></div>
            </Grow>
            {l.left_today ? <Pill tone={l.left_today.amount <= 0 ? 'stopped' : ''}>{l.left_today.amount <= 0 ? 'Limit reached' : money(l.left_today.amount) + ' left'}</Pill> : null}
          </Row>
          {!l.office_day_unlimited ? <Meter value={l.office_spent_today ? l.office_spent_today.amount : 0} max={l.office_day.amount || 0.0001} label="Spent today" /> : null}
          <Hint>The day ends at midnight, {l.zone_label}{left ? ` (in about ${plural(left, 'hour', 'hours')})` : ''}. When a limit is reached, coworkers stop spending and you are told. Nothing is asked: a limit is a no.</Hint>
          <div className="trust-two">
            <Dollars label="All coworkers, per day" hint="Paid AIs, cycles, payments: everything counted in dollars." value={l.office_day_unlimited ? null : l.office_day && l.office_day.amount} busy={busy} onSave={v => set({ day: v })} />
            <Dollars label="One job" hint="A single job stops spending here, however the day is going." value={l.job_unlimited ? null : l.job && l.job.amount} busy={busy} onSave={v => set({ job: v })} />
          </div>
        </Stack>
      </Card>
      <Card>
        <Stack gap={3}>
          <div><Label>By coworker</Label><Hint>Give one coworker a tighter day of its own. The limit for everyone still holds on top.</Hint></div>
          {(l.coworkers || []).length ? (l.coworkers || []).map(c => (
            <div key={c.coworker} className="trust-cw">
              <Row gap={3}><Avatar name={c.coworker} size={28} /><Grow><strong>{c.coworker}</strong> <Hint>{money(c.spent_today.amount)} today{c.day ? ' of ' + money(c.day.amount) : ''}</Hint></Grow>
                {c.day ? <Button small kind="ghost" disabled={busy} onClick={() => set({ coworker: c.coworker, day: null, job: null }, 'Own limit removed')}>Remove own limit</Button>
                  : <Button small kind="ghost" onClick={() => setWho(c.coworker)}>Set a limit</Button>}</Row>
              {c.day ? <Meter value={c.spent_today.amount} max={c.day.amount || 0.0001} label={c.coworker + ' today'} /> : null}
              {who === c.coworker && !c.day ? <Dollars label={`${c.coworker}, per day`} value={null} busy={busy} onSave={v => { setWho(''); set({ coworker: c.coworker, day: v }); }} /> : null}
            </div>
          )) : <Hint>Nobody has spent anything yet. Coworkers show up here when they do.</Hint>}
        </Stack>
      </Card>
      <Card>
        <Stack gap={2}>
          <Label>What was counted today</Label>
          {(l.recent || []).length ? (
            <List>{l.recent.map((r, i) => (
              <Item key={i} lead={<Avatar name={r.coworker} size={24} />}
                    title={<span>{r.what || 'A cost'} {r.ok ? null : <Pill tone="stopped">Refused</Pill>}</span>}
                    sub={(r.coworker || 'A coworker') + ' · ' + clock(r.at) + (r.ok ? '' : ' · ' + ({ day: 'Today\'s limit was reached.', coworker: 'Its own limit was reached.', job: 'The limit for one job was reached.', rate: 'Nobody said what that currency is worth in dollars.', stopped: 'Everything was stopped.', amount: 'The amount could not be read.' }[r.why] || 'Not allowed.'))}
                    trail={<span className="trust-num">{r.paid.currency !== 'USD' ? money(r.paid.amount, r.paid.currency) + (r.cost.amount ? ' · ' : '') : ''}{r.cost.amount || r.paid.currency === 'USD' ? money(r.cost.amount) : ''}</span>} />
            ))}</List>
          ) : <Hint>Nothing has been counted today.</Hint>}
        </Stack>
      </Card>
    </Stack>
  );
}

/* ---- Protection ---- */
function Protection({ t, run, busy }) {
  const p = t.protection || {};
  const groups = [['commands', 'Commands a coworker runs'], ['room', 'From inside a room'], ['office', 'The office itself']];
  const facts = [
    ['How commands are fenced', p.fence && p.fence.name, p.fence && p.fence.sentence, p.fence && p.fence.todo, p.fence ? (p.fence.on ? 'working' : 'stopped') : ''],
    ['What kind of rooms', p.rooms && { container: 'A computer of its own', sandbox: 'A fenced copy', folder: 'A plain copy', none: 'None yet', unknown: 'Unknown' }[p.rooms.kind], p.rooms && (p.rooms.sentence + (p.rooms.why ? ' ' + p.rooms.why : '')), '', p.rooms ? ({ container: 'working', sandbox: 'working', folder: 'asks' }[p.rooms.kind] || '') : ''],
    ['Who can open the office', p.office && (p.office.hosted ? 'You, through Cafreso' : p.office.network === 'open' ? 'Anyone on your network' : p.office.network === 'asks' ? 'Whoever has your key' : p.office.network === 'shut' ? 'This computer only' : 'Unknown'), p.office && p.office.sentence, '', p.office ? (p.office.network === 'open' ? 'stopped' : p.office.network === 'unknown' ? '' : 'working') : ''],
  ];
  return (
    <Stack gap={4}>
      <div className="trust-facts">
        {facts.map(([label, name, sentence, todo, tone]) => (
          <Card key={label} flat>
            <Stack gap={2}><Label>{label}</Label>{name ? <div><Pill tone={tone}>{name}</Pill></div> : <Hint>Not known yet.</Hint>}<div>{sentence}</div>{todo ? <Hint>What to do: {todo}</Hint> : null}</Stack>
          </Card>
        ))}
      </div>
      <Card>
        <Stack gap={3}>
          <Row gap={3} wrap>
            <Grow><Label>Tried on this computer</Label><Hint>The office does the dangerous thing for real, from where a coworker would, and expects to be stopped. Green means it was stopped.</Hint></Grow>
            {t.checking ? <Row gap={2}><Spinner /><Hint>Trying now…</Hint></Row> : <Button small disabled={busy} onClick={() => run(() => api.post('/cos/trust/check'))}>Try them all again</Button>}
          </Row>
          {(t.checks || []).length ? groups.map(([id, name]) => {
            const rows = t.checks.filter(c => c.where === id);
            if (!rows.length) return null;
            return (
              <div key={id}>
                <div className="trust-group">{name}</div>
                <List>{rows.map(c => (
                  <div key={c.id} className="trust-check">
                    <Mark ok={c.ok} />
                    <Grow><div className="trust-check-title">{c.title}</div><Hint>{c.result}</Hint>{c.todo ? <div className="trust-todo">What to do: {c.todo}</div> : null}</Grow>
                  </div>
                ))}</List>
              </div>
            );
          }) : <Hint>The first try is under way.</Hint>}
        </Stack>
      </Card>
    </Stack>
  );
}

/* ---- Logbook ---- */
function save(name, type, text) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

function Logbook({ run, busy, os }) {
  const [f, setF] = useState({ who: '', kind: '', room: '', from: '', to: '', q: '' });
  const [limit, setLimit] = useState(60);
  const [check, setCheck] = useState(null);
  const query = useMemo(() => {
    const p = new URLSearchParams();
    Object.entries(f).forEach(([k, v]) => { if (v) p.set(k, v); });
    return p.toString();
  }, [f]);
  const load = useLoad('/cos/trust/logbook?' + query + (query ? '&' : '') + 'limit=' + limit, { on: 'door.,job.,room.,trust.,budget.,wallet.,app.' });
  const d = load.data || {};
  const set = (k) => (e) => { setF(x => ({ ...x, [k]: e.target.value })); setLimit(60); };
  const days = useMemo(() => {
    const out = [];
    for (const e of d.entries || []) {
      const day = new Date(e.at).toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
      if (!out.length || out[out.length - 1].day !== day) out.push({ day, rows: [] });
      out[out.length - 1].rows.push(e);
    }
    return out;
  }, [d.entries]);
  const filtered = Object.values(f).some(Boolean);
  const exportAs = (format) => run(async () => { const j = await api.get('/cos/trust/logbook/export?' + query + (query ? '&' : '') + 'format=' + format); save(j.name, j.type, j.text); return j; }, 'Saved to your downloads');
  return (
    <Stack gap={4}>
      <Card>
        <Stack gap={3}>
          <div className="trust-filters">
            <Field label="Who"><Select value={f.who} onChange={set('who')}><option value="">Everyone</option>{(d.who || []).map(w => <option key={w} value={w}>{w}</option>)}</Select></Field>
            <Field label="What kind"><Select value={f.kind} onChange={set('kind')}><option value="">Everything</option>{(d.groups || []).map(g => <option key={g.id} value={g.id}>{g.name}</option>)}</Select></Field>
            <Field label="Which room"><Select value={f.room} onChange={set('room')}><option value="">Any room</option>{(d.rooms || []).map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</Select></Field>
            <Field label="From"><Input type="date" value={f.from} onChange={set('from')} /></Field>
            <Field label="To"><Input type="date" value={f.to} onChange={set('to')} /></Field>
            <Field label="Words"><Input type="search" value={f.q} onChange={set('q')} placeholder="pricing, Website, refused…" /></Field>
          </div>
          <Row gap={2} wrap>
            <div className="trust-sealline"><Hint>{d.count != null ? `${plural(d.count, 'entry', 'entries')} in all, sealed as they are written. Seal now: ` : ''}{d.seal ? <code className="trust-seal">{d.seal}</code> : null}</Hint></div>
            {filtered ? <Button small kind="ghost" onClick={() => setF({ who: '', kind: '', room: '', from: '', to: '', q: '' })}>Show everything</Button> : null}
            <Button small disabled={busy} onClick={() => run(() => api.get('/cos/trust/logbook/verify')).then(v => v && setCheck(v))}>Check for tampering</Button>
            <Button small disabled={busy} onClick={() => exportAs('html')}>Save as a page</Button>
            <Button small disabled={busy} onClick={() => exportAs('json')}>Save the full record</Button>
          </Row>
          {check ? (
            <Banner tone={check.ok ? 'good' : 'bad'} action={<Button small kind="ghost" onClick={() => setCheck(null)}>Close</Button>}>
              {check.ok ? `Read every entry again just now: all ${check.events} are exactly as they were written.` : 'Something changed the logbook after it was written. ' + check.problems.join(' ')}
              {check.unwatched ? ` ${plural(check.unwatched, 'entry was', 'entries were')} written while the logbook was not being kept, and sealed when found.` : ''}
              {' '}Keep the seal somewhere else and you can prove later that nothing before it was changed.
            </Banner>
          ) : null}
        </Stack>
      </Card>
      <Loaded load={load}>
        {days.length ? days.map(g => (
          <section key={g.day} className="trust-day">
            <h3>{g.day}</h3>
            {g.rows.map(e => (
              <div key={e.id} className={'trust-entry ' + e.tone}>
                <time>{clock(e.at)}</time>
                <span className="trust-rail"><i /></span>
                <div className="trust-entry-body">
                  <div>{e.coworker ? <><Avatar name={e.coworker} size={18} /> <strong>{e.coworker}</strong>{e.text.startsWith(e.coworker + ' ') ? '' : ' · '}</> : null}{e.coworker && e.text.startsWith(e.coworker + ' ') ? e.text.slice(e.coworker.length) : e.text}</div>
                  {(e.more || []).map((m, i) => <Hint key={i}>{m}</Hint>)}
                  {e.room && os.has('rooms') ? <button className="trust-link" onClick={() => os.open('rooms', e.room)}>Open the room</button> : null}
                </div>
              </div>
            ))}
          </section>
        )) : <Empty title={filtered ? 'Nothing matches' : 'Nothing has happened yet'}>{filtered ? 'Try fewer filters.' : 'Everything your coworkers do, ask and spend is written here as it happens.'}</Empty>}
        {d.more ? <Row style={{ justifyContent: 'center' }}><Button onClick={() => setLimit(n => n + 100)}>Show earlier</Button></Row> : null}
      </Loaded>
    </Stack>
  );
}

/* ---- the app ---- */
function TrustApp({ params, os }) {
  const load = useLoad(os.has('trust') ? '/cos/trust' : '', { on: 'trust.,budget.,door.' });
  const [run, busy] = useAction();
  const [tab, setTab] = useState(TABS.some(([id]) => id === params) ? params : 'ask');
  const [asking, setAsking] = useState(params === 'stop');
  useEffect(() => { if (TABS.some(([id]) => id === params)) setTab(params); if (params === 'stop') setAsking(true); }, [params]);
  const t = load.data || {};
  useEffect(() => {          // while a check runs, look again until it is in
    if (!t.checking) return undefined;
    const timer = setTimeout(load.reload, 1500);
    return () => clearTimeout(timer);
  }, [t.checking, t.checked, load.reload]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!os.has('trust')) {
    return <Page title="Trust"><Empty title="Trust is not running in this office">Limits, standing permissions and the logbook are switched off here. Every door still asks you, and money is still always asked.</Empty></Page>;
  }
  const st = t.stopped;
  const stop = async () => { setAsking(false); await run(() => api.post('/cos/trust/stop-everything')); load.reload(); };
  return (
    <Page title="Trust" sub="What may happen without you, what it may cost, what protects you, and what happened."
          actions={st ? null : <Button kind="danger" icon={<StopIcon />} onClick={() => setAsking(true)}>Stop everything</Button>}>
      <Loaded load={load}>
        {st ? (
          <div className="trust-stopped" role="alert">
            <Grow>
              <strong>Everything is stopped.</strong>
              <div>Since {hourWords(st.at)}: {plural(st.jobs || 0, 'job', 'jobs')} stopped, {plural(st.rooms || 0, 'room', 'rooms')} paused{st.wallets != null ? `, ${plural(st.wallets, 'wallet', 'wallets')} frozen` : ''}. Nothing can leave a room or spend until you say so.</div>
              {(st.notes || []).map((n, i) => <Hint key={i}>{n}</Hint>)}
            </Grow>
            <Button kind="primary" disabled={busy} onClick={() => run(() => api.post('/cos/trust/resume'), 'Work can start again').then(load.reload)}>Let work start again</Button>
          </div>
        ) : null}
        <Safe t={t} run={(fn) => run(fn).then(load.reload)} busy={busy} />
        <div className="trust-tabs"><Tabs tabs={TABS} value={tab} onChange={setTab} /></div>
        {tab === 'ask' ? <AskFirst t={t} run={run} busy={busy} reload={load.reload} os={os} /> : null}
        {tab === 'limits' ? <Limits t={t} run={run} busy={busy} reload={load.reload} /> : null}
        {tab === 'protection' ? <Protection t={t} run={(fn) => run(fn).then(load.reload)} busy={busy} /> : null}
        {tab === 'logbook' ? <Logbook run={run} busy={busy} os={os} /> : null}
      </Loaded>
      {asking ? (
        <Sheet title="Stop everything?" onClose={() => setAsking(false)}
               actions={<><Button onClick={() => setAsking(false)}>Keep working</Button><Button kind="primary" onClick={stop} autoFocus>Stop everything now</Button></>}>
          <div>Every job stops where it is. Every room is paused, with its work kept. Nothing can leave a room or spend, and no coworker can ask you anything, until you press “Let work start again”.</div>
          <Hint>Nothing is thrown away. Stopped jobs stay stopped until you start them again.</Hint>
        </Sheet>
      ) : null}
    </Page>
  );
}

function TrustSummary({ os }) {
  const load = useLoad(os.has('trust') ? '/cos/trust' : '', { on: 'trust.,budget.' });
  const t = load.data;
  if (!os.has('trust')) return <Hint>Trust is not running in this office.</Hint>;
  if (!t) return <Hint>Checking…</Hint>;
  const l = t.limits || {};
  const tone = { good: 'working', warn: 'asks', bad: 'stopped' }[t.safe.tone] || '';
  return (
    <Stack gap={2}>
      <Row gap={2}><Pill tone={tone}>{t.stopped ? 'Stopped' : { good: 'Safe', warn: 'Needs a look', bad: 'Not fully safe' }[t.safe.tone]}</Pill>
        <Hint>{plural((t.standing || []).length, 'standing yes', 'standing yeses')}</Hint></Row>
      <div>{t.safe.line}</div>
      {!l.office_day_unlimited && l.office_day ? <><Meter value={l.office_spent_today.amount} max={l.office_day.amount || 0.0001} label="Spent today" />
        <Hint>{money(l.office_spent_today.amount)} of {money(l.office_day.amount)} spent today</Hint></> : null}
    </Stack>
  );
}

const svg = (children) => <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{children}</svg>;
const TrustIcon = () => svg(<><path d="M12 3.5 5 6v5.5c0 4.3 2.9 7.7 7 9 4.1-1.3 7-4.7 7-9V6Z" /><path d="m9 12 2.2 2.2L15 10.3" /></>);
const StopIcon = () => <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>;
function ShieldBig({ tone }) {
  return (
    <span className="trust-shield" aria-hidden="true">
      <svg width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 3.5 5 6v5.5c0 4.3 2.9 7.7 7 9 4.1-1.3 7-4.7 7-9V6Z" />
        {tone === 'good' ? <path d="m9 12 2.2 2.2L15 10.3" /> : tone === 'bad' ? <path d="M12 8.5v4M12 15.5v.1" /> : <path d="M9.5 12h5" />}
      </svg>
    </span>
  );
}
function DoorIcon({ kind }) {
  const paths = {
    keep: <><path d="M5 5h10l4 4v10H5Z" /><path d="M8 5v5h6V5M8 19v-5h8v5" /></>,
    publish: <><circle cx="12" cy="12" r="8" /><path d="M4 12h16M12 4c2.5 2.5 2.5 13.5 0 16M12 4c-2.5 2.5-2.5 13.5 0 16" /></>,
    send: <><path d="m4 12 16-7-6 15-3-6Z" /><path d="m11 14 9-9" /></>,
    spend: <><circle cx="12" cy="12" r="8" /><path d="M14.5 9.5c-.5-1-1.400-1.500-2.500-1.500-1.500 0-2.500.8-2.500 2s1 1.700 2.500 2 2.500.8 2.500 2-1 2-2.500 2c-1.100 0-2-.5-2.500-1.500M12 6.500V8m0 8v1.500" /></>,
    install: <><rect x="4" y="5" width="16" height="11" rx="1.500" /><path d="M9 20h6M12 16v4M12 8v4m-2-1.500 2 2 2-2" /></>,
    reach: <><path d="M5 12a7 7 0 0 1 14 0M8 12a4 4 0 0 1 8 0" /><circle cx="12" cy="13" r="1.200" /><path d="M12 14.500V20" /></>,
    share: <><circle cx="7" cy="12" r="2.500" /><circle cx="17" cy="6.500" r="2.500" /><circle cx="17" cy="17.500" r="2.500" /><path d="m9.200 10.800 5.600-3.100M9.200 13.200l5.600 3.100" /></>,
    takeover: <><circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="2" /><path d="M12 4v6M5.100 16l5.200-3M18.900 16l-5.200-3" /></>,
  };
  return svg(paths[kind] || <circle cx="12" cy="12" r="6" />);
}

registerApp({
  id: 'trust', name: 'Trust', tab: 'Trust and limits', icon: TrustIcon, order: 80, component: TrustApp, summary: TrustSummary, size: { w: 980, h: 700 },
  badge: (os) => { const e = [...os.events].reverse().find(x => x.kind === 'trust.checked'); return e && e.data && e.data.failed ? e.data.failed : 0; },
  commands: (os) => [
    { id: 'trust:stop', title: 'Stop everything', hint: 'Trust', run: () => os.open('trust', 'stop') },
    { id: 'trust:check', title: 'Check that I am protected', hint: 'Trust', run: () => { api.post('/cos/trust/check').catch(() => {}); os.open('trust', 'protection'); } },
    { id: 'trust:limits', title: 'Set what coworkers may spend', hint: 'Trust', run: () => os.open('trust', 'limits') },
    { id: 'trust:standing', title: 'Let a coworker do something without asking', hint: 'Trust', run: () => os.open('trust', 'ask') },
    { id: 'trust:quiet', title: 'Set quiet hours', hint: 'Trust', run: () => os.open('trust', 'ask') },
    { id: 'trust:logbook', title: 'Open the logbook', hint: 'Trust', run: () => os.open('trust', 'logbook') },
  ].concat(os.demo ? [] : [
    { id: 'trust:practice', title: 'Show me a practice card', hint: 'Trust', run: () => api.post('/cos/trust/practice').then(() => os.notify({ title: 'A practice card is waiting for you', tone: 'good' }), () => {}) },
  ]),
});
