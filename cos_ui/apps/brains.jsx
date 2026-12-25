/* Your AIs: every AI the coworkers can use, tested by itself, in your order.
   The office side is cos/brains.py; the preview's answers are demo/brains.js. */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, Stack, Row, Grow, Hint, Label, Field, Input, Select, Toggle, Sheet, Banner, Empty,
         Spinner, Avatar, Loaded, List, Item, ago } from '../design/ui.jsx';
import './brains.css';

const nth = (n) => ['First choice', 'Second', 'Third', 'Fourth', 'Fifth', 'Sixth', 'Seventh', 'Eighth', 'Ninth', 'Tenth'][n] || `Number ${n + 1}`;
const count = (n) => new Intl.NumberFormat().format(n);

/* What a state is called, and its colour. Colour means state and nothing else. */
function stateOf(b) {
  if (b.testing) return ['working', 'Testing', true];
  if (!b.use) return ['', 'Set aside'];
  if (b.state === 'ready') return ['working', b.depth === 'full' ? 'Ready' : 'Ready, not tried yet'];
  if (b.state === 'limited') return ['asks', 'Chat only'];
  if (b.state === 'down') return ['stopped', 'Not answering'];
  if (b.state === 'checking') return ['', 'Looking'];
  return ['', 'Needs setting up'];
}
function speedWords(b) {
  if (b.speed) return `About ${count(Math.max(1, Math.round(b.speed * 0.75)))} words a second`;
  return b.depth === 'full' && b.first_word_ms != null ? 'Answered too briefly to measure' : 'Not measured yet';
}
function firstWord(b) {
  if (b.first_word_ms == null) return '';
  const s = b.first_word_ms / 1000;
  return s < 1 ? 'First word in under a second' : `First word after ${s < 10 ? s.toFixed(1) : Math.round(s)} seconds`;
}
function holdsWords(b) {
  if (!b.holds) return b.by === 'tool' ? 'It looks after this itself' : 'Not known';
  const words = b.holds * 0.75;
  return `About ${count(words >= 10000 ? Math.round(words / 1000) * 1000 : Math.round(words / 100) * 100)} words at once`;
}

const StepMark = ({ state }) => (
  state === 'running' ? <Spinner />
    : <span className={'brains-mark ' + state} aria-hidden="true">{state === 'ok' ? '✓' : state === 'failed' ? '✕' : state === 'waiting' ? '' : '–'}</span>
);
const STEP_SAYS = { ok: 'passed', failed: 'did not pass', running: 'being tried now', waiting: 'still to come', skipped: 'not tried' };
function Steps({ steps }) {
  if (!steps || !steps.length) return <Hint>It has not been tested yet.</Hint>;
  return (
    <ol className="brains-steps">
      {steps.map(s => (
        <li key={s.id} className={s.state}>
          <StepMark state={s.state} />
          <div><strong>{s.name}</strong><span className="brains-sr">, {STEP_SAYS[s.state]}. </span>
            {s.text ? <div className="brains-step-text">{s.text}</div> : s.state === 'skipped' ? <div className="brains-step-text">Not tried.</div> : null}</div>
        </li>
      ))}
    </ol>
  );
}

function BrainCard({ b, place, total, open, onToggle, onTest, onMove, onRuns, onUse, grip, lifted, cardRef, busy }) {
  const [tone, word, live] = stateOf(b);
  const facts = [
    ['Speed', speedWords(b), firstWord(b)],
    ['Cost', b.cost.words, ''],
    ['Holds', holdsWords(b), ''],
  ];
  return (
    <div ref={cardRef} className={'c-card brains-card' + (lifted ? ' lifted' : '') + (b.use ? '' : ' aside')} data-brain={b.id}>
      <button type="button" className="brains-grip" {...grip}
              aria-label={`${b.label}, ${nth(place).toLowerCase()} of ${total}. Press the up or down arrow to move it.`}>
        <GripIcon />
      </button>
      <div className="brains-body">
        <div className="brains-head">
          <div className="c-grow">
            <div className="brains-place">{nth(place)}</div>
            <h3 className="brains-name">{b.label}</h3>
          </div>
          <Pill tone={tone} live={live}>{word}</Pill>
        </div>
        <p className={'brains-why ' + b.state} role={b.state === 'down' ? 'alert' : undefined}>{b.testing ? 'Testing it now. This asks it a small question and has it use a tool.' : b.why}</p>
        <dl className="brains-facts">
          {facts.map(([k, v, more]) => <div key={k}><dt className="c-label">{k}</dt><dd>{v}{more ? <span className="c-hint">{more}</span> : null}</dd></div>)}
        </dl>
        <p className="brains-good"><span className="c-label">Good for</span> {b.good_for}</p>
        {b.coworkers && b.coworkers.length ? (
          <Row gap={2} wrap className="brains-who">
            <span className="c-label">On it now</span>
            {b.coworkers.map(n => <span key={n} className="brains-chip"><Avatar name={n} size={20} />{n}</span>)}
          </Row>
        ) : null}
        <Row gap={2} wrap className="brains-acts">
          <Button small kind={b.state === 'down' || b.state === 'setup' ? 'primary' : ''} disabled={b.testing || busy} onClick={onTest}>
            {b.testing ? 'Testing…' : 'Test now'}
          </Button>
          <Button small kind="ghost" aria-expanded={open} onClick={onToggle}>{open ? 'Hide the test' : 'Show the test'}</Button>
          <Grow />
          <span className="brains-moves">
            <Button small kind="ghost" disabled={place === 0} aria-label={`Move ${b.label} up`} onClick={() => onMove(-1)}>↑</Button>
            <Button small kind="ghost" disabled={place === total - 1} aria-label={`Move ${b.label} down`} onClick={() => onMove(1)}>↓</Button>
          </span>
        </Row>
        {open ? (
          <div className="brains-more">
            <Steps steps={b.steps} />
            <Hint>
              {b.tested_at ? `Tested ${ago(b.tested_at * 1000)}.` : 'Not fully tested yet.'}
              {b.cost.kind === 'paid' || b.cost.kind === 'unknown' ? ' The office only looks at this one by itself; a full test happens when you press Test now, and uses a few words of it.' : ''}
              {b.version ? ` Version ${b.version}.` : ''}
            </Hint>
            {b.by === 'address' && b.runs && b.runs.length ? (
              <Field label="What it runs" hint={b.loaded && b.loaded.length ? 'In memory now: ' + b.loaded.join(', ') : ''}>
                <Select value={b.chosen || ''} onChange={e => onRuns(e.target.value)}>
                  <option value="">{b.model && !b.chosen ? `Let the office choose (now ${b.model})` : 'Let the office choose'}</option>
                  {b.runs.map(m => <option key={m} value={m}>{m}</option>)}
                </Select>
              </Field>
            ) : null}
            <label className="brains-switch"><Toggle label={`Use ${b.label} for jobs`} checked={b.use} onChange={e => onUse(e.target.checked)} />
              <span>Use it for jobs<span className="c-hint">Off keeps it on this list but never gives it work.</span></span></label>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* Add another AI: say what to do, take a key only where the old office keeps
   keys, then prove it with a real test before calling it added. */
function AddSheet({ more, startAt, onClose, onDone }) {
  const [id, setId] = useState(startAt || '');
  const [key, setKey] = useState('');
  const [address, setAddress] = useState('');
  const [stage, setStage] = useState('guide');     // guide | testing | done
  const [live, setLive] = useState(null);
  const [error, setError] = useState('');
  const [others, setOthers] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => clearInterval(timer.current), []);
  const b = more.find(x => x.id === id) || (live && live.id === id ? live : null);

  const watch = useCallback((bid) => {
    clearInterval(timer.current);
    const look = () => api.get('/cos/brains').then(d => {
      const now = [...d.brains, ...d.more].find(x => x.id === bid);
      if (!now) return;
      setLive(now);
      if (!now.testing) { clearInterval(timer.current); setStage('done'); onDone(); }
    }).catch(() => {});
    timer.current = setInterval(look, 700);
    look();
  }, [onDone]);

  const test = async (e) => {
    if (e) e.preventDefault();
    setError(''); setStage('testing'); setLive(null);
    try {
      const how = b.setup.how;
      if (how === 'key' || how === 'address') {
        // The key goes straight to where this office already keeps keys. It is not kept here.
        await api.post('/agent/key', { driver: b.setup.key_for, key: key.trim(), baseUrl: address.trim() });
        setKey('');
      }
      await api.post(`/cos/brains/${id}/test`, { wait: false });
      watch(id);
    } catch (x) { setError(x.message); setStage('guide'); }
  };

  if (!id) {
    const main = more.filter(x => !x.extra), rest = more.filter(x => x.extra);
    const row = (x) => <Item key={x.id} title={x.label} sub={x.good_for} onPress={() => { setId(x.id); setStage('guide'); setLive(null); setError(''); }}
                             trail={<span className="c-hint" aria-hidden="true">›</span>} />;
    return (
      <Sheet title="Add an AI" onClose={onClose} actions={<Button onClick={onClose}>Close</Button>}>
        {more.length ? <Hint>Pick one. The office walks you through it and finishes with a real test.</Hint> : <Hint>Every AI this office knows is already on your list.</Hint>}
        <List>{main.map(row)}{others ? rest.map(row) : null}</List>
        {rest.length && !others ? <Button kind="ghost" onClick={() => setOthers(true)}>Show {rest.length} more</Button> : null}
      </Sheet>
    );
  }
  if (!b) return <Sheet title="Add an AI" onClose={onClose} actions={<Button onClick={onClose}>Close</Button>}><Hint>That one is already on your list.</Hint></Sheet>;
  const s = b.setup;
  const shown = live || b;
  const passed = stage === 'done' && shown.state === 'ready';
  const partly = stage === 'done' && shown.state === 'limited';
  return (
    <Sheet title={s.title} onClose={onClose}
           actions={stage === 'done' && (passed || partly)
             ? <Button kind="primary" onClick={onClose}>Done</Button>
             : <><Button kind="ghost" onClick={() => { clearInterval(timer.current); setId(''); }}>Back</Button><Button onClick={onClose}>Close</Button></>}>
      <ol className="brains-guide">{s.steps.map((t, i) => <li key={i}>{t}</li>)}</ol>
      {s.link ? <a className="brains-link" href={s.link} target="_blank" rel="noopener noreferrer">Open {new URL(s.link).hostname.replace(/^www\./, '')} ↗</a> : null}
      {s.how === 'cafreso' || passed || partly ? null : (
        <form className="c-stack brains-form" onSubmit={test}>
          {s.how === 'address' ? (
            <Field label="Its address"><Input value={address} onChange={e => setAddress(e.target.value)} placeholder="https://ai.example.com/v1" required inputMode="url" autoComplete="off" /></Field>
          ) : null}
          {s.how === 'key' || s.how === 'address' ? (
            <Field label={s.how === 'address' ? 'Its key, if it needs one' : 'Your key'} hint="Kept where this office keeps its other keys. Never shown again, never written to the list of what happened.">
              <Input type="password" value={key} onChange={e => setKey(e.target.value)} required={s.how === 'key'} autoComplete="off" spellCheck={false} />
            </Field>
          ) : null}
          {stage !== 'testing' ? (
            <Button kind="primary" type="submit">{s.how === 'key' || s.how === 'address' ? 'Connect and test' : stage === 'done' ? 'Test it again' : 'I have done this. Test it now'}</Button>
          ) : null}
        </form>
      )}
      {error ? <Banner tone="bad">{error}</Banner> : null}
      {stage !== 'guide' ? (
        <div className="brains-result" aria-live="polite">
          {stage === 'testing' ? <Row gap={2}><Spinner /><span>Testing {b.label}. It is asked a small question, then to use a tool.</span></Row> : null}
          <Steps steps={shown.steps} />
          {passed ? <Banner tone="good">{b.label} answered and used a tool. It is on your list now, {shown.cost.kind === 'paid' || shown.cost.kind === 'unknown' ? 'after the ones that cost nothing.' : 'ready for work.'}</Banner> : null}
          {partly ? <Banner>{shown.why}</Banner> : null}
          {stage === 'done' && !passed && !partly ? <Banner tone="bad">{shown.why}</Banner> : null}
        </div>
      ) : null}
    </Sheet>
  );
}

function BrainsApp({ params, os }) {
  const [testingAny, setTestingAny] = useState(false);
  const load = useLoad('/cos/brains?look=1', { on: 'brain.', every: testingAny ? 800 : 0 });
  const [run, busy] = useAction();
  const data = load.data;
  const [order, setOrder] = useState(null);        // while the person is moving a card
  const [lifted, setLifted] = useState('');
  const [open, setOpen] = useState({});
  const [adding, setAdding] = useState(null);       // null | '' (pick) | an AI's id
  const [said, setSaid] = useState('');
  const cards = useRef({});
  const orderRef = useRef([]);

  useEffect(() => { setTestingAny(!!(data && data.brains.some(b => b.testing))); }, [data]);
  useEffect(() => {
    if (!params) return;
    const [what, which] = params.split('/');
    if (what === 'add') setAdding(which || '');
    else if (what === 'test-all') testAll();
    else setOpen(o => ({ ...o, [what]: true }));
  }, [params]);   // eslint-disable-line react-hooks/exhaustive-deps

  const brains = useMemo(() => {
    if (!data) return [];
    const by = Object.fromEntries(data.brains.map(b => [b.id, b]));
    const line = order ? order.concat(data.order.filter(i => !order.includes(i))) : data.order;
    return line.map(i => by[i]).filter(Boolean);
  }, [data, order]);
  orderRef.current = brains.map(b => b.id);
  const brainsRef = useRef([]), dataRef = useRef(null);
  brainsRef.current = brains;
  dataRef.current = data;

  const save = (ids, label) => run(async () => {
    await api.post('/cos/brains/order', { order: ids });
    await load.reload();
    setOrder(null);
  }).then(() => { if (label) setSaid(label); });
  const move = (id, by) => {
    const ids = orderRef.current.slice();
    const i = ids.indexOf(id), j = i + by;
    if (j < 0 || j >= ids.length) return;
    ids.splice(j, 0, ids.splice(i, 1)[0]);
    setOrder(ids);
    const b = brains.find(x => x.id === id);
    save(ids, `${b.label} is now ${nth(j).toLowerCase()} of ${ids.length}.`);
  };
  /* Dragging: the card changes place as it passes the middle of its neighbour.
     The page listens, not the handle: a card that moves in the list lets go of the pointer. */
  useEffect(() => {
    if (!lifted) return undefined;
    const id = lifted;
    const onMove = (e) => {
      const ids = orderRef.current.slice();
      const i = ids.indexOf(id);
      const mid = (k) => { const r = cards.current[ids[k]] && cards.current[ids[k]].getBoundingClientRect(); return r ? r.top + r.height / 2 : null; };
      let j = i;
      if (i > 0 && mid(i - 1) !== null && e.clientY < mid(i - 1)) j = i - 1;
      else if (i < ids.length - 1 && mid(i + 1) !== null && e.clientY > mid(i + 1)) j = i + 1;
      if (j !== i) { ids.splice(j, 0, ids.splice(i, 1)[0]); orderRef.current = ids; setOrder(ids); }
    };
    const onUp = () => {
      setLifted('');
      const ids = orderRef.current.slice();
      const b = brainsRef.current.find(x => x.id === id);
      if (dataRef.current && ids.join() !== dataRef.current.order.join()) save(ids, `${b ? b.label : 'It'} is now ${nth(ids.indexOf(id)).toLowerCase()} of ${ids.length}.`);
      else setOrder(null);
    };
    const onCancel = () => { setLifted(''); setOrder(null); };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    return () => { window.removeEventListener('pointermove', onMove); window.removeEventListener('pointerup', onUp); window.removeEventListener('pointercancel', onCancel); };
  }, [lifted]);   // eslint-disable-line react-hooks/exhaustive-deps
  const grip = (id) => ({
    onPointerDown: (e) => { if (e.button) return; e.preventDefault(); e.currentTarget.focus(); setOrder(orderRef.current.slice()); setLifted(id); },
    onKeyDown: (e) => {
      if (e.key === 'ArrowUp') { e.preventDefault(); move(id, -1); }
      if (e.key === 'ArrowDown') { e.preventDefault(); move(id, 1); }
    },
  });

  const test = (b) => run(async () => { await api.post(`/cos/brains/${b.id}/test`, { wait: false }); setOpen(o => ({ ...o, [b.id]: true })); await load.reload(); });
  function testAll() {
    return run(async () => {
      const d = await api.get('/cos/brains');
      await Promise.all(d.brains.filter(b => b.use).map(b => api.post(`/cos/brains/${b.id}/test`, { wait: false })));
      await load.reload();
    });
  }
  const post = (path, body, done) => run(async () => { await api.post(path, body); await load.reload(); }, done);

  if (os.about.version && !os.has('brains') && !os.demo) {
    return <Page title="Your AIs"><Empty title="This part of the office is not running">The office started without the part that looks after your AIs, so they cannot be shown or tested here. Jobs you start still use the AI you pick for them.</Empty></Page>;
  }
  const waiting = data && data.looking;
  const fresh = data && !data.arranged && brains.length > 0;
  const free = brains.filter(b => b.cost.kind !== 'paid' && b.cost.kind !== 'unknown').length;
  return (
    <Page title="Your AIs" sub="Every AI your coworkers can use, tested by itself. A job starts on the first healthy one and moves down your list if it goes quiet."
          actions={<>
            <Button disabled={busy} onClick={() => post('/cos/brains/find', {}, 'Looked again')}>Look again</Button>
            {brains.length > 1 ? <Button disabled={busy || testingAny} onClick={testAll}>Test them all</Button> : null}
            <Button kind="primary" onClick={() => setAdding('')}>Add an AI</Button>
          </>}>
      <Loaded load={load}>
        {data ? (
          <>
            <div className="brains-sr" aria-live="polite">{said}</div>
            {waiting ? <Row gap={2}><Spinner /><Hint>Looking for AIs already on this computer…</Hint></Row> : null}
            {!waiting && !brains.length ? (
              <Empty title="No AI yet" action={<Button kind="primary" onClick={() => setAdding('')}>Add an AI</Button>}>
                The office looked on this computer and found none it can use. Add one and your coworkers can start. The quickest are LM Studio, which is free and runs on your own computer, or a plan you already pay for.
              </Empty>
            ) : null}
            {fresh ? (
              <Banner tone="info">
                <strong>Found {brains.length === 1 ? 'one AI' : `${brains.length} AIs`} already here.</strong> {brains.length > 1 ? `They are in a sensible order to begin with${free ? ': what costs nothing comes first' : ''}. Drag a card by its handle to change it.` : 'It is tested by itself, and the office tells you if it goes quiet.'}
              </Banner>
            ) : null}
            <div className="brains-list">
              {brains.map((b, i) => (
                <BrainCard key={b.id} b={b} place={i} total={brains.length} open={!!open[b.id]} busy={busy} lifted={lifted === b.id}
                           cardRef={el => { cards.current[b.id] = el; }} grip={grip(b.id)}
                           onToggle={() => setOpen(o => ({ ...o, [b.id]: !o[b.id] }))} onTest={() => test(b)} onMove={(by) => move(b.id, by)}
                           onRuns={(runs) => post(`/cos/brains/${b.id}/runs`, { runs })}
                           onUse={(use) => post(`/cos/brains/${b.id}/use`, { use })} />
              ))}
            </div>

            {data.coworkers.length && brains.length ? (
              <section className="brains-section">
                <Label>Who uses which</Label>
                <Card flat>
                  <List>
                    {data.coworkers.map(c => {
                      const now = data.brains.find(b => b.id === c.uses);
                      return (
                        <div key={c.name} className="c-item brains-person">
                          <Avatar name={c.name} size={32} />
                          <Grow><div className="brains-person-name">{c.name}</div>
                            <div className="c-hint">{now ? `A job for ${c.name} would start on ${now.label} now.` : 'No AI could take a job right now.'}</div></Grow>
                          <Select aria-label={`The AI ${c.name} starts on`} className="brains-pick" value={c.brain} disabled={busy}
                                  onChange={e => post(`/cos/brains/coworkers/${encodeURIComponent(c.name)}`, { brain: e.target.value })}>
                            <option value="">Follows your list</option>
                            {brains.map(b => <option key={b.id} value={b.id}>{b.label} first</option>)}
                          </Select>
                        </div>
                      );
                    })}
                  </List>
                </Card>
              </section>
            ) : null}

            {brains.length ? (
              <section className="brains-section">
                <Label>When an AI goes quiet</Label>
                <Card flat>
                  <Stack gap={3}>
                    <label className="brains-switch"><Toggle label="Keep work on this computer" checked={!!data.rules.keep_near} disabled={busy} onChange={e => post('/cos/brains/rules', { keep_near: e.target.checked })} />
                      <span>Keep work that began on this computer on this computer<span className="c-hint">A job on your own GPU only moves to another AI that also runs here. Turn this off to let it move down the whole list.</span></span></label>
                    <label className="brains-switch"><Toggle label="Let a job move to a paid AI after asking me" checked={data.rules.paid === 'ask'} disabled={busy} onChange={e => post('/cos/brains/rules', { paid: e.target.checked ? 'ask' : 'never' })} />
                      <span>Let a job move to an AI that is paid by use, after asking me<span className="c-hint">You get a card with the price each time. Off means a job never moves from a free AI to a paid one. There is no setting that spends without asking.</span></span></label>
                    <label className="brains-switch"><Toggle label="Test free AIs in the background" checked={!!data.rules.quiet_tests} disabled={busy} onChange={e => post('/cos/brains/rules', { quiet_tests: e.target.checked })} />
                      <span>Test the AIs that cost nothing, quietly, about twice an hour<span className="c-hint">Paid AIs and plans are only looked at, never asked anything, until you press Test now.</span></span></label>
                  </Stack>
                </Card>
              </section>
            ) : null}

            {data.more.length ? (
              <section className="brains-section">
                <Label>Add another</Label>
                <div className="brains-offers">
                  {data.more.filter(m => !m.extra).map(m => (
                    <Card key={m.id} flat onPress={() => setAdding(m.id)} aria-label={`Add ${m.label}`}>
                      <div className="brains-offer-name">{m.label}</div>
                      <Hint>{m.good_for}</Hint>
                    </Card>
                  ))}
                </div>
              </section>
            ) : null}
          </>
        ) : null}
      </Loaded>
      {adding !== null && data ? <AddSheet more={data.more} startAt={adding} onClose={() => { setAdding(null); load.reload(); }} onDone={load.reload} /> : null}
    </Page>
  );
}

/* On Home: how many are ready, which one a job starts on, and anything quiet. */
function BrainsSummary() {
  const load = useLoad('/cos/brains', { on: 'brain.' });
  const d = load.data;
  if (!d) return <Hint>{load.error || 'Looking…'}</Hint>;
  if (!d.brains.length) return <Hint>No AI yet. Open this to add one.</Hint>;
  const able = d.brains.filter(b => b.use);
  const ready = able.filter(b => b.state === 'ready');
  const quiet = able.filter(b => b.state === 'down');
  return (
    <Stack gap={1}>
      <div className="brains-sum">{ready.length} of {able.length} ready</div>
      {ready.length ? <Hint>A new job starts on {ready[0].label}.</Hint> : <Hint>No AI can take a job right now.</Hint>}
      {quiet.length ? <div className="brains-sum-quiet">{quiet.map(b => b.label).join(', ')} {quiet.length === 1 ? 'is' : 'are'} not answering.</div> : null}
    </Stack>
  );
}

/* Which AIs are quiet, read from what happened: no extra request for a badge. */
function quietCount(os) {
  const last = {};
  for (const e of os.events) {
    if (e.kind === 'brain.down') last[e.data.brain] = true;
    else if ((e.kind === 'brain.back' || (e.kind === 'brain.tested' && e.data.state === 'ready')) && e.data.brain) last[e.data.brain] = false;
  }
  return Object.values(last).filter(Boolean).length;
}

const GripIcon = () => <svg width="16" height="24" viewBox="0 0 16 24" aria-hidden="true"><g fill="currentColor"><circle cx="5" cy="6" r="1.6" /><circle cx="11" cy="6" r="1.6" /><circle cx="5" cy="12" r="1.6" /><circle cx="11" cy="12" r="1.6" /><circle cx="5" cy="18" r="1.6" /><circle cx="11" cy="18" r="1.6" /></g></svg>;
const BrainsIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <rect x="6" y="6" width="12" height="12" rx="2.5" /><path d="M12 9.5l.9 1.6 1.6.9-1.6.9-.9 1.6-.9-1.6-1.6-.9 1.6-.9Z" />
    <path d="M9.5 3v3M14.5 3v3M9.5 18v3M14.5 18v3M3 9.5h3M3 14.5h3M18 9.5h3M18 14.5h3" />
  </svg>
);

registerApp({
  id: 'brains', name: 'Your AIs', icon: BrainsIcon, order: 40, component: BrainsApp, size: { w: 860, h: 700 },
  summary: BrainsSummary, badge: quietCount,
  commands: (os) => [
    { id: 'brains:test-all', title: 'Test all my AIs', run: () => os.open('brains', 'test-all') },
    { id: 'brains:add', title: 'Add an AI', run: () => os.open('brains', 'add') },
    { id: 'brains:add-lmstudio', title: 'Use my own GPU with LM Studio', run: () => os.open('brains', 'add/lmstudio') },
    { id: 'brains:add-openrouter', title: 'Add OpenRouter with a key', run: () => os.open('brains', 'add/openrouter') },
    { id: 'brains:order', title: 'Change which AI a job starts on', run: () => os.open('brains') },
  ],
});
