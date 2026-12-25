/* Computer: the machine HQ runs on, at a glance. How much it has, how many
   rooms it can hold, how rooms are protected here, and what is wrong with it,
   each a sentence with a fix (cos/machine.py). */
import { useEffect, useRef } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, Stack, Row, Grow, Hint, Label, Meter, Loaded, Empty, Banner, List, Spinner, ago } from '../design/ui.jsx';
import './computer.css';

const gb = (mb) => mb >= 1024 ? `${(mb / 1024).toFixed(mb >= 10240 ? 0 : 1)} GB` : `${Math.round(mb)} MB`;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;
const STATE = { ok: ['working', 'Fine'], warn: ['asks', 'Worth a look'], bad: ['stopped', 'Needs you'] };
const HEALTH = { ok: 'Everything is fine', warn: 'Working, with something worth a look', bad: 'Something needs you' };
const ROOM_KIND = { container: 'A computer of its own', linux: 'A computer of its own', sandbox: 'A walled copy of your project', folder: 'A copy of your project' };

function Gauge({ label, value, max, text, hint }) {
  return (
    <div className="computer-gauge">
      <Row gap={2}><Grow><Label>{label}</Label></Grow><span className="computer-num">{text}</span></Row>
      <Meter value={value} max={max} label={label} />
      <Hint>{hint}</Hint>
    </div>
  );
}

/* One square for each room this computer can hold; the working ones are lit. */
function Slots({ max, working }) {
  const shown = Math.min(max, 32);
  return (
    <div className="computer-slots" role="img" aria-label={`${plural(working, 'room')} working, room for ${max}`}>
      {Array.from({ length: shown }, (_, i) => <i key={i} className={i < working ? 'on' : ''} />)}
    </div>
  );
}

function CheckRow({ check, canFix, onFix, busy }) {
  const [tone, word] = STATE[check.state] || STATE.warn;
  const press = check.fix_id && canFix;
  return (
    <div className={'computer-check ' + check.state}>
      <span className={'computer-dot ' + tone} aria-hidden="true" />
      <Grow>
        <Row gap={2} wrap><strong>{check.title}</strong>{check.state !== 'ok' ? <Pill tone={tone}>{word}</Pill> : null}</Row>
        <div className="computer-check-text">{check.text}</div>
        {check.fix && !press ? <Hint>{check.fix}</Hint> : null}
      </Grow>
      {press ? <Button small kind={check.state === 'bad' ? 'primary' : ''} disabled={busy} onClick={() => onFix(check)}>{check.fix.replace(/\.$/, '')}</Button> : null}
    </div>
  );
}

function ComputerApp({ params, os }) {
  const load = useLoad('/cos/machine', { every: 5000, on: 'machine.,room.' });
  const [run, busy] = useAction();
  const asked = useRef('');
  const lookAgain = () => run(() => api.post('/cos/machine/check').then(load.reload), 'Checked this computer');
  useEffect(() => {
    if (params === 'check' && asked.current !== 'check') { asked.current = 'check'; lookAgain(); }
    if (params !== 'check') asked.current = '';
  }, [params]);   // eslint-disable-line react-hooks/exhaustive-deps

  if (os.about.version && !os.has('machine') && !os.demo) {
    return <Page title="Computer"><Empty title="HQ cannot see this computer right now">The part of HQ that measures this computer did not start. Your coworkers and rooms work as before; restart HQ to bring it back.</Empty></Page>;
  }
  const m = load.data;
  const fix = (check) => run(() => api.post('/cos/machine/fix', { id: check.fix_id }).then(out => { load.reload(); return out; })
    .then(out => os.notify({ title: out.done || 'Done', tone: 'good', quiet: true })));
  return (
    <Page title="Computer" sub={m ? `${m.kind_words} · ${m.name}` : 'The computer your coworkers work on.'}
          actions={<Button onClick={lookAgain} disabled={busy} icon={busy ? <Spinner /> : null}>Look again</Button>}>
      <Loaded load={load}>{m ? (
        <Stack gap={4}>
          {m.health === 'bad' ? <Banner tone="bad">{m.checks[0].text}</Banner> : null}
          <div className="computer-top">
            <Card className="computer-hero">
              <Label>Rooms this computer can hold</Label>
              <Row gap={4} wrap style={{ alignItems: 'flex-end' }}>
                <div className="computer-big">{m.rooms_max}</div>
                <Grow>
                  <div className="computer-lead">{m.rooms.working ? `${plural(m.rooms.working, 'room')} working now` : 'No room is working now'}</div>
                  <Hint>Each working room needs memory and a share of a processor. HQ makes new jobs wait their turn rather than slow everything down.</Hint>
                </Grow>
              </Row>
              <Slots max={m.rooms_max} working={m.rooms.working} />
              <Row gap={2} wrap>
                <Pill tone={m.busy.busy ? 'working' : ''} live={m.busy.busy}>{m.busy.busy ? 'Staying awake' : 'Quiet'}</Pill>
                <Hint>{m.busy.text}</Hint>
              </Row>
            </Card>
            <Card className="computer-gauges">
              <Gauge label="Memory" value={m.memory.used_mb} max={m.memory.total_mb} text={`${gb(m.memory.used_mb)} of ${gb(m.memory.total_mb)}`}
                     hint={`${gb(m.memory.free_mb)} free for coworkers and rooms.`} />
              <Gauge label="Disk" value={m.disk.used_mb} max={m.disk.total_mb} text={`${gb(m.disk.free_mb)} free`}
                     hint={`Of ${gb(m.disk.total_mb)}, where your files and rooms live.`} />
              <div className="computer-gauge">
                <Row gap={2}><Grow><Label>Processors</Label></Grow><span className="computer-num">{m.cpus}</span></Row>
                <div className="computer-cores" aria-hidden="true">{Array.from({ length: Math.min(m.cpus, 32) }, (_, i) => <i key={i} />)}</div>
                <Hint>{m.cpus === 1 ? 'One build runs at a time.' : `${m.cpus} builds can run side by side.`}</Hint>
              </div>
            </Card>
          </div>

          <div className="computer-pair">
            <Card>
              <Stack gap={2}>
                <Row gap={2} wrap><Grow><Label>What a room gets here</Label></Grow>
                  {m.rooms.kind ? <Pill tone={['container', 'linux'].includes(m.rooms.kind) ? 'working' : 'asks'}>{ROOM_KIND[m.rooms.kind] || 'A copy of your project'}</Pill> : null}</Row>
                <div>{m.rooms.protection}</div>
                {m.rooms.network ? <Hint>{m.rooms.network}</Hint> : null}
                {m.rooms.limits ? <Hint>{m.rooms.limits}</Hint> : null}
                {os.has('rooms') || os.demo ? <Row><Button small onClick={() => os.open('rooms')}>Open Rooms</Button></Row> : null}
              </Stack>
            </Card>
            <Card>
              <Stack gap={2}>
                <Row gap={2} wrap><Grow><Label>GPU</Label></Grow>
                  {m.gpu.cafreso === 'answers' ? <Pill tone="working" live>Cafreso GPU answers</Pill>
                    : m.gpu.cafreso === 'silent' ? <Pill tone="asks">Cafreso GPU is quiet</Pill>
                      : m.gpu.local ? <Pill tone="working">In this computer</Pill> : <Pill>None here</Pill>}</Row>
                <div>{m.gpu.words}</div>
                <Hint>A room never reaches a GPU by itself. Coworkers think through the office, which decides which of your AIs answers.</Hint>
                {os.has('brains') || os.demo ? <Row><Button small onClick={() => os.open('brains')}>Open Your AIs</Button></Row> : null}
              </Stack>
            </Card>
          </div>

          <Card>
            <Row gap={2} wrap><Grow><Label>Health</Label><div className="computer-lead">{HEALTH[m.health]}</div></Grow>
              <Hint>{m.checked ? `Checked ${ago(m.checked)}` : ''}</Hint></Row>
            <List>
              {m.checks.map(c => <CheckRow key={c.id} check={c} canFix={m.can_fix.includes(c.fix_id)} onFix={fix} busy={busy} />)}
            </List>
          </Card>

          <Card flat className="computer-stronger">
            <Label>What would make it stronger</Label>
            <div>{m.stronger}</div>
          </Card>
        </Stack>) : null}
      </Loaded>
    </Page>
  );
}

function ComputerSummary({ os }) {
  const load = useLoad('/cos/machine', { every: 15000, on: 'machine.' });
  const m = load.data;
  if (!m) return <Hint>{load.error || 'Looking…'}</Hint>;
  const first = m.checks.find(c => c.state !== 'ok');
  return (
    <Stack gap={1}>
      <div className="computer-sum">Room for {plural(m.rooms_max, 'room')}</div>
      <Meter value={m.memory.used_mb} max={m.memory.total_mb} label="Memory" />
      <Hint>{gb(m.memory.free_mb)} of memory and {gb(m.disk.free_mb)} of disk free.</Hint>
      {first ? <div className={'computer-sum-note ' + first.state}>{first.text}</div> : null}
    </Stack>
  );
}

const ComputerIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /><path d="M7 11l2.5-3 2.5 3.5 2-2 3 2.5" />
  </svg>
);

registerApp({
  id: 'computer', name: 'Computer', icon: ComputerIcon, order: 90, component: ComputerApp, size: { w: 900, h: 720 },
  summary: ComputerSummary,
  commands: (os) => [
    { id: 'computer:check', title: 'Check this computer', hint: 'Memory, disk, rooms and the GPU', run: () => os.open('computer', 'check') },
    { id: 'computer:rooms', title: 'How many rooms can this computer hold?', run: () => os.open('computer') },
    { id: 'computer:gpu', title: 'Is the Cafreso GPU answering?', run: () => os.open('computer', 'check') },
  ],
});
