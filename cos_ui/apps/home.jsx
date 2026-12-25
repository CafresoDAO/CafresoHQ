/* Home: the desk itself. Say what you want done, answer what waits for your
   yes, see who is working, and glance at every app. A new office gets one
   calm first step and a ten-second picture of rooms and doors. */
import { useRef, useState } from 'react';
import { registerApp, dockApps, appById } from '../kernel/apps.js';
import { useLoad } from '../kernel/os.jsx';
import { Floor } from './floor.jsx';
import { Card, Button, Stack, Row, Grow, Label, Hint, Avatar, StatePill, Pill, Banner, ago } from '../design/ui.jsx';
import { NeedsYou, GiveOptions, AlertOffer, sayState } from '../shell/shell.jsx';
import { stored, store } from '../shell/store.js';
import { TalkIcon, RoomIcon, DoorIcon, SendIcon, CloseIcon } from '../shell/icons.jsx';
import { Component } from 'react';
import './home.css';

/* One app's card breaking never takes Home with it. */
class QuietCard extends Component {
  constructor(p) { super(p); this.state = { broke: false }; }
  static getDerivedStateFromError() { return { broke: true }; }
  render() { return this.state.broke ? <Hint>Open it to see more.</Hint> : this.props.children; }
}

const hello = () => { const h = new Date().getHours(); return h < 5 ? 'Still up' : h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening'; };
const TRY = ['Tidy up the README in my project', 'Find the slowest page of my website and make it faster', 'Write this week’s note from what changed'];
const count = (n, one, many) => n + ' ' + (n === 1 ? one : many);

function Home({ os }) {
  const [text, setText] = useState('');
  const [opts, setOpts] = useState({ coworker: '', room: true });
  const [sending, setSending] = useState(false);
  const [problem, setProblem] = useState('');
  const [given, setGiven] = useState(null);
  const [how, setHow] = useState(() => stored('home.how', true));
  const box = useRef(null);
  const brains = useLoad(os.has('brains') ? '/cos/brains' : '', { on: 'brain.' });
  const roomsLoad = useLoad(os.has('rooms') ? '/cos/rooms' : '', { on: 'room.', every: 30000 });

  const people = os.people || [];
  const jobs = (os.work && os.work.jobs) || [];
  const working = people.filter(p => p.state === 'working').length;
  /* New means no coworker has done anything yet. The office writes a few lines of its own as it starts
     (its safety check, for one), and those do not make it any less new. */
  const fresh = !os.events.some(e => e.coworker || e.job) && !os.doors.length && !people.length && !jobs.length;
  /* An AI that is here but not signed in, or one that can only chat, cannot do a job, so the step is still to connect one.
     One that is being looked at or stopped answering for now is left alone: it may well be back in a moment. */
  const ais = brains.data && Array.isArray(brains.data.brains) ? brains.data.brains : null;
  const noAI = !!ais && !brains.data.looking && !ais.some(b => b.use !== false && (b.state === 'checking' || (b.found !== false && b.state !== 'setup' && b.state !== 'limited')));
  const nearly = noAI ? ais.find(b => b.found && b.use !== false && b.state === 'setup' && b.why) : null;
  const can = os.has('runtime');
  const cards = dockApps().filter(a => a.summary);
  const needs = os.doors.length + jobs.filter(j => j.state === 'asks' && !os.doors.some(d => d.job === j.id)).length;

  const say = fresh ? 'Your office is ready. Say what should get done, and a coworker takes it from there.'
    : [working ? count(working, 'coworker is working', 'coworkers are working') : '', needs ? count(needs, 'thing waits for your yes', 'things wait for your yes') : '']
      .filter(Boolean).join(', and ').replace(/^(.)/, c => c.toUpperCase()).replace(/(.)$/, '$1.') || 'All quiet. Say what should get done.';

  const send = async () => {
    if (!text.trim() || sending) return;
    setSending(true); setProblem(''); setGiven(null);
    try { const job = await os.give(text, opts); setGiven({ who: job.coworker || opts.coworker || 'A coworker', job: job.id || '' }); setText(''); }
    catch (e) { setProblem(e.message); }
    setSending(false);
  };
  const hide = () => { setHow(false); store('home.how', false); };

  return (
    <div className="home">
      <div className="home-in">
        <header className="home-hello"><h1>{hello()}</h1><p>{say}</p></header>

        <form className="home-ask" onSubmit={e => { e.preventDefault(); send(); }}>
          <textarea ref={box} value={text} rows={2} placeholder="What should get done?" aria-label="What should get done?"
                    onChange={e => setText(e.target.value)}
                    onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
          <div className="home-ask-foot">
            <GiveOptions os={os} value={opts} onChange={setOpts} name="home-who" />
            <Button type="submit" kind="primary" disabled={!text.trim() || sending || !can} icon={<SendIcon size={16} />}>{sending ? 'Giving it…' : 'Give it to ' + (opts.coworker || 'a coworker')}</Button>
          </div>
          {!can ? <Banner tone="info">Coworkers cannot take jobs in this office yet. The part that runs them is not switched on.</Banner> : null}
          {problem ? <Banner tone="bad">{problem}</Banner> : null}
          {given ? <Banner tone="good" action={appById('work') ? <Button small onClick={() => os.open('work', given.job)}>See it</Button> : null}>{given.who} has it. You will be asked before anything leaves the room.</Banner> : null}
        </form>

        {fresh || noAI ? (
          <div className="home-first">
            <Label>{fresh ? 'A first step' : 'Before the next job'}</Label>
            {noAI
              ? <Row gap={3} wrap><Grow>{nearly ? 'Coworkers think with an AI, and none is ready yet. ' + nearly.why : 'Coworkers think with an AI. Connect one of yours first: one on this computer, or one you already pay for.'}</Grow><Button onClick={() => os.open('brains')}>Connect an AI</Button></Row>
              : <><p>Try a small job and watch what happens. Pick one, change the words, press Enter.</p>
                <Row gap={2} wrap>{TRY.map(t => <button key={t} type="button" className="home-try" onClick={() => { setText(t); if (box.current) box.current.focus(); }}>{t}</button>)}</Row></>}
          </div>
        ) : null}

        {fresh || how ? (
          <section className="home-how" aria-label="How it works">
            <ol>
              <li><span className="home-how-ico"><TalkIcon size={22} /></span><div><strong>You say what you want</strong><p>{os.phone ? 'In your own words, here or in the box at the top of any screen.' : 'In your own words, here or with ' + (/Mac/.test(navigator.platform) ? '⌘K' : 'Ctrl K') + ' from anywhere.'}</p></div></li>
              <li><span className="home-how-ico room"><RoomIcon size={22} /></span><div><strong>A coworker does it in a room</strong><p>A room is a spare computer with a copy of your project. In there it can build, break and try again without asking.</p></div></li>
              <li><span className="home-how-ico door"><DoorIcon size={22} /></span><div><strong>Nothing leaves without your yes</strong><p>Keeping changes, going online, sending, spending: each is a door, and only you can open it.</p></div></li>
            </ol>
            {fresh ? null : <button type="button" className="home-how-x" aria-label="Hide how it works" onClick={hide}><CloseIcon /></button>}
          </section>
        ) : null}

        <Floor people={people} shared={roomsLoad.data && roomsLoad.data.shared} os={os} />

        <div className="home-cols">
          <Stack gap={5} className="home-main">
            <section>
              <Row gap={2} className="home-head"><Label>Needs your yes</Label>{needs ? <Pill tone="asks">{needs}</Pill> : null}</Row>
              <AlertOffer os={os} />
              {needs
                ? <NeedsYou os={os} />
                : <div className="home-calm"><DoorIcon size={18} /> Nothing is waiting. When a coworker wants to let something out of its room, the card shows up here.</div>}
            </section>
            <section>
              <Row gap={2} className="home-head"><Label>Who is working</Label><Grow />{can ? <button type="button" className="home-link" onClick={() => os.open('work', 'hire')}>Hire a coworker</button> : null}</Row>
              {people.length ? (
                <div className="home-people">
                  {people.map(p => (
                    <div key={p.name} className={'home-person ' + (p.state || '')}>
                      <span className="home-face"><Avatar name={p.name} size={36} /><i aria-hidden="true" /></span>
                      <Grow><div className="home-person-name"><strong>{p.name}</strong>{p.role ? <span className="c-hint"> · {p.role}</span> : null}</div>
                        <div className="c-hint home-person-does">{p.state === 'asks' && p.asks ? 'Asks: ' + p.asks : p.title || sayState(p).replace(p.name + ' ', '').replace(/^./, c => c.toUpperCase())}{p.brain ? ' · ' + p.brain : ''}</div></Grow>
                      {p.state && p.state !== 'done' ? <StatePill state={p.state} /> : <Pill>Free</Pill>}
                      {p.room && os.has('watch') && appById('watch') && p.state === 'working' ? <Button small onClick={() => os.open('watch', p.room)}>Watch</Button> : null}
                      {!p.job && appById('work') ? <Button small kind="ghost" onClick={() => os.open('work', 'talk/' + p.name)}>Talk</Button> : null}
                      {p.job && appById('work') ? <Button small kind="ghost" onClick={() => os.open('work', p.job)}>Open</Button> : null}
                    </div>
                  ))}
                </div>
              ) : <div className="home-calm"><RoomIcon size={18} /> Nobody is working yet. The coworker who takes your first job shows up here, with its room.</div>}
            </section>
          </Stack>
          <Stack gap={5} className="home-side">
            {cards.length ? (
              <section>
                <Row gap={2} className="home-head"><Label>Your office</Label></Row>
                <div className="home-cards">
                  {cards.map(a => { const S = a.summary, Icon = a.icon; return (
                    <Card key={a.id} onPress={() => os.open(a.id)} aria-label={'Open ' + a.name}>
                      <Stack gap={2}><Row gap={2} className="home-card-head">{Icon ? <Icon /> : null}<strong>{a.name}</strong></Row><QuietCard><S os={os} /></QuietCard></Stack>
                    </Card>); })}
                </div>
              </section>
            ) : null}
            <section>
              <Row gap={2} className="home-head"><Label>Lately</Label><Grow />{os.events.length ? <button type="button" className="home-link" onClick={os.openTray}>See everything</button> : null}</Row>
              {os.events.length ? (
                <div className="home-lately">
                  {os.events.slice(-6).reverse().map(e => (
                    <div key={e.id} className="home-event">{e.coworker ? <Avatar name={e.coworker} size={22} /> : <span className="home-dot" />}<Grow>{e.text}</Grow><Hint>{ago(e.at)}</Hint></div>
                  ))}
                </div>
              ) : <Hint>Nothing has happened yet. Everything your coworkers do is written down here.</Hint>}
            </section>
          </Stack>
        </div>
      </div>
    </div>
  );
}
const HomeIcon = () => <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4v-5h-6v5H5a1 1 0 0 1-1-1Z" /></svg>;
registerApp({ id: 'home', name: 'Home', icon: HomeIcon, order: 0, component: Home, badge: (os) => os.doors.length });
