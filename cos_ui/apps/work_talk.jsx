/* Talking with one coworker. It answers and may look at files, and changes
   nothing: what should be done becomes a job with one press. */
import { useEffect, useRef, useState } from 'react';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Button, Avatar, Row, Grow, Hint, TextArea, Select, Banner, Loaded, ago } from '../design/ui.jsx';

const enc = encodeURIComponent;

export function Talk({ name, os, Change }) {
  const at = '/cos/work/talk/' + enc(name);
  const load = useLoad(at, { on: 'job.', every: 1500 });
  const [run, busy] = useAction();
  const [text, setText] = useState('');
  const [project, setProject] = useState(null);
  const [changing, setChanging] = useState(false);
  const end = useRef(null);
  const d = load.data;
  const rows = d ? d.messages : [];
  const last = rows.length ? rows[rows.length - 1].at : 0;
  const now = d && d.answering;
  useEffect(() => { if (end.current) end.current.scrollIntoView({ block: 'end' }); }, [last, !!now]);
  /* The project you last talked about stays picked. */
  const about = project !== null ? project : ((d && d.projects.find(p => p.name === ([...rows].reverse().find(r => r.by === 'you') || {}).project)) || {}).path || '';
  const say = async () => {
    if (!text.trim() || busy || now) return;
    const out = await run(() => api.post(at, { text, project: about }));
    if (out) { setText(''); load.reload(); }
  };
  const start = async (prompt) => {
    const out = await run(() => api.post('/cos/work/jobs', { prompt, coworker: d.coworker.name, project: about }), 'The job is on its way');
    if (out) os.open('work', out.job.id);
  };
  return (
    <Page title={d ? d.coworker.name : name} sub={d ? d.coworker.role : ''} actions={<>
      <Button kind="ghost" onClick={() => os.open('work', '')}>Back to everyone</Button>
      {os.has('kit') || os.demo ? <Button onClick={() => os.open('library', 'knows/' + name)}>What {name} knows</Button> : null}
      {d ? <Button onClick={() => setChanging(true)}>Change</Button> : null}</>}>
      <Loaded load={load}>{d ? <div className="work-talk">
        <div className="work-talk-rows" role="log" aria-label={'Your conversation with ' + d.coworker.name}>
          {rows.length ? null : <Hint>Ask {d.coworker.name} anything about your projects, or talk a job through before you start it. Nothing is changed while you talk.</Hint>}
          {rows.map((r, i) => r.by === 'you' ? <div key={i} className="work-talk-you"><div>{r.text}</div><Hint>{ago(r.at)}{r.project ? ' · about ' + r.project : ''}</Hint></div> : (
            <div key={i} className={'work-talk-them' + (r.ok ? '' : ' bad')}><Avatar name={d.coworker.name} size={30} />
              <div>{r.text ? <div className="work-talk-said">{r.text}</div> : null}
                {r.suggests ? <div className="work-talk-job"><Grow>{r.suggests}</Grow><Button small kind="primary" disabled={busy} onClick={() => start(r.suggests)}>Start this job</Button></div> : null}
                <Hint>{ago(r.at)}</Hint></div></div>))}
          {now ? <div className="work-talk-them"><Avatar name={d.coworker.name} size={30} />
            <div>{d.typing ? <div className="work-talk-said">{d.typing}</div> : null}
              <Row gap={2}><Hint>{now.state === 'waiting' ? now.why || 'Waiting for a turn' : now.state === 'asks' ? 'Needs your yes' : now.doing ? 'Is ' + now.doing : 'Is thinking'}</Hint>
                {os.demo ? null : <Button small kind="ghost" disabled={busy} onClick={() => run(() => api.post(`/cos/work/jobs/${now.job}/stop`)).then(load.reload)}>Stop</Button>}</Row></div></div> : null}
          {now && now.ask ? <Banner tone="asks" action={<Row gap={2}><Button small disabled={busy} onClick={() => run(() => os.answer({ id: now.ask.id, approval: now.ask.id }, false)).then(load.reload)}>No</Button>
            <Button small kind="primary" disabled={busy} onClick={() => run(() => os.answer({ id: now.ask.id, approval: now.ask.id }, true)).then(load.reload)}>Yes</Button></Row>}>{d.coworker.name} {now.ask.what}{now.ask.detail ? ': ' + now.ask.detail : ''}</Banner> : null}
          <div ref={end} />
        </div>
        <form className="work-talk-say" onSubmit={e => { e.preventDefault(); say(); }}>
          <TextArea rows={2} autoFocus={!os.phone} value={text} aria-label={'Say something to ' + d.coworker.name} placeholder={'Ask ' + d.coworker.name + ' something'} onChange={e => setText(e.target.value)}
                    onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); say(); } }} />
          <Row gap={2} wrap>
            <Select aria-label="What it is about" value={about} onChange={e => setProject(e.target.value)}>
              <option value="">No project</option>{d.projects.map(p => <option key={p.path} value={p.path}>About {p.name}</option>)}</Select>
            <Grow />
            {rows.length ? <Button type="button" kind="ghost" disabled={busy || !!now} onClick={() => run(() => api.post(at + '/forget'), 'A fresh page').then(load.reload)}>Start over</Button> : null}
            <Button type="submit" kind="primary" disabled={busy || !!now || !text.trim()}>Send</Button>
          </Row>
        </form>
        {changing ? <Change mate={d.coworker} people={os.people || []} os={os} onClose={(out) => { setChanging(false); if (out && !out.coworkers.some(c => c.name === name)) os.open('work', ''); else load.reload(); }} /> : null}
      </div> : null}</Loaded>
    </Page>
  );
}
