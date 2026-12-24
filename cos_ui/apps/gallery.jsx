/* Building blocks: every Daylight token and block, in every state. Hidden from the dock; open it
   at #gallery (or #gallery/<section>). It is the reference the other apps copy from: each block
   shows the line of code that makes it. Rules and reasons are in docs/os/DESIGN.md. */
import { useEffect, useRef, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import {
  Page, Button, IconButton, ConfirmButton, Card, Pill, StatePill, STATE_WORDS, Tag, Avatar, Stack, Row, Grow, Grid, Divider,
  Title, Sub, Hint, Label, Field, Input, TextArea, Select, Toggle, Segmented, Meter, ProgressRing, Stat, Empty, Tabs, List, Item,
  Table, Timeline, Diff, CodeBlock, KeyHint, Sheet, Drawer, Menu, Tooltip, Spinner, Skeleton, Banner, Loaded, Theme, money, ago,
} from '../design/ui.jsx';
import * as icons from '../design/icons.jsx';
import './gallery.css';

const { ICONS, Play, Stop, Rewind, Keep, Trash, Eye, Hand, Plus, Search, Rooms, Globe, Sun, Moon, Phone, Computer, Out, Copy, Lock, Check, Coin, Spark } = icons;

const SECTIONS = [
  ['colour', 'Colour'], ['type', 'Type'], ['shape', 'Space and shape'], ['motion', 'Motion'], ['icons', 'Icons'],
  ['buttons', 'Buttons'], ['forms', 'Forms'], ['state', 'State and people'], ['telling', 'Waiting and telling'],
  ['numbers', 'Numbers'], ['lists', 'Lists and tables'], ['text', 'Code and changes'], ['overlays', 'Sheets and menus'],
];

/* ---- small helpers for this page only ---- */
const Section = ({ id, title, sub, children }) => (
  <section className="gallery-section" id={'gallery-' + id} data-section={id}>
    <div className="gallery-section-head"><Title>{title}</Title>{sub ? <Sub>{sub}</Sub> : null}</div>
    {children}
  </section>
);
const Spec = ({ name, code, children, plain }) => (
  <div className="gallery-spec">
    <div className="gallery-spec-name">{name}</div>
    <div className={'gallery-spec-body' + (plain ? ' plain' : '')}>{children}</div>
    {code ? <CodeBlock code={code} wrap /> : null}
  </div>
);
const Case = ({ label, children }) => <div className="gallery-case"><div className="gallery-case-body">{children}</div><Hint>{label}</Hint></div>;

function useToken(name) {
  const ref = useRef(null);
  const [value, setValue] = useState('');
  useEffect(() => {
    if (!ref.current) return;
    const v = getComputedStyle(ref.current).getPropertyValue('--' + name).trim();
    if (v !== value) setValue(v);
  });
  return [ref, value];
}
const Swatch = ({ name, on, note }) => {
  const [ref, value] = useToken(name);
  return (
    <div className="gallery-swatch" ref={ref}>
      <div className="gallery-swatch-chip" style={{ background: `var(--${name})`, color: on ? `var(--${on})` : undefined }}>{on ? 'Aa' : ''}</div>
      <div><code>--{name}</code><Hint>{note || value}</Hint></div>
    </div>
  );
};
const StateRow = ({ name, means }) => (
  <div className="gallery-state-row">
    <div className="gallery-state-what"><b>{name}</b><Hint>{means}</Hint></div>
    <Swatch name={name} note="words, icons" />
    <Swatch name={name + '-soft'} on={name} note="a patch behind them" />
    <Swatch name={name + '-strong'} on={name + '-ink'} note="solid: dots, rings" />
  </div>
);
const TokenValue = ({ name }) => { const [ref, value] = useToken(name); return <span ref={ref} className="c-hint">{value}</span>; };

/* ---- the sections ---- */
function Colour() {
  return (
    <Section id="colour" title="Colour" sub="Warm paper, dark ink, one orange for the thing to press. Colour means state and nothing else. Every pair here is checked for contrast in both themes.">
      <Spec name="Paper and ink">
        <Grid min={170}>
          <Swatch name="paper" /><Swatch name="paper-2" /><Swatch name="paper-3" />
          <Swatch name="ink" /><Swatch name="ink-2" /><Swatch name="ink-3" />
          <Swatch name="line" /><Swatch name="line-2" /><Swatch name="line-3" />
        </Grid>
      </Spec>
      <Spec name="The accent: one per screen, on the thing to press">
        <Grid min={170}>
          <Swatch name="accent" on="accent-ink" /><Swatch name="accent-strong" on="accent-ink" /><Swatch name="accent-soft" on="accent" /><Swatch name="focus-ring" />
        </Grid>
      </Spec>
      <Spec name="State: four forms of each" code={'color: var(--working);  background: var(--working-soft);     /* words on a patch */\nbackground: var(--working-strong);  color: var(--working-ink);  /* a solid mark */'}>
        <Stack gap={3}>
          <StateRow name="working" means="A coworker is working. Ready." />
          <StateRow name="asks" means="Waiting for your yes." />
          <StateRow name="stopped" means="Stopped, refused, did not work." />
          <StateRow name="quiet" means="Done, idle, nothing to say." />
          <StateRow name="chain" means="On the Internet Computer." />
        </Stack>
      </Spec>
      <Spec name="A few fixed jobs">
        <Grid min={170}>
          <Swatch name="tip" on="tip-ink" /><Swatch name="code" on="ink" /><Swatch name="add-soft" on="add" /><Swatch name="remove-soft" on="remove" /><Swatch name="knob" /><Swatch name="scrim" />
        </Grid>
      </Spec>
    </Section>
  );
}
function Type() {
  const sizes = [['3xl', 'One big thing on a screen'], ['2xl', 'Page titles and big numbers'], ['xl', 'Titles'], ['lg', 'A lead line, a question'], ['md', 'Everything you read'], ['sm', 'Hints and times'], ['xs', 'Small labels']];
  return (
    <Section id="type" title="Type" sub="The system’s own typeface, so it is sharp everywhere and costs nothing to load. Seven sizes, three weights.">
      <Spec name="Sizes" code={'font-size: var(--t-lg);   /* or use the blocks: <Title> <Sub> <Hint> <Label> */'}>
        <Stack gap={3}>
          {sizes.map(([s, what]) => (
            <div key={s} className="gallery-type-row">
              <div className="gallery-type-name"><code>--t-{s}</code> <TokenValue name={'t-' + s} /></div>
              <div style={{ fontSize: `var(--t-${s})`, lineHeight: s.includes('xl') ? 'var(--lh-tight)' : 'var(--lh)', fontWeight: s.includes('xl') ? 'var(--w-bold)' : undefined, letterSpacing: s.includes('xl') ? 'var(--track-tight)' : undefined }}>{what}</div>
            </div>
          ))}
        </Stack>
      </Spec>
      <Spec name="The blocks for words" code={'<Title>Rooms</Title>\n<Sub>Every job gets a computer of its own.</Sub>\n<Label>Needs your yes</Label>\n<Hint>3 min ago</Hint>'}>
        <Stack gap={2}>
          <Title>Rooms</Title>
          <Sub>Every job gets a computer of its own. Keep what it made, or throw the room away.</Sub>
          <Label>Needs your yes</Label>
          <Hint>3 min ago</Hint>
          <div><span style={{ fontWeight: 'var(--w-regular)' }}>Regular for reading, </span><span style={{ fontWeight: 'var(--w-medium)' }}>medium for names and buttons, </span><span style={{ fontWeight: 'var(--w-bold)' }}>bold for titles and numbers.</span></div>
          <code>mono: npm test passed, 41 of 41</code>
        </Stack>
      </Spec>
    </Section>
  );
}
function Shape() {
  return (
    <Section id="shape" title="Space and shape" sub="Space comes in steps of four. Corners get rounder as things get bigger. Three heights of shadow.">
      <Spec name="Space" code={'<Stack gap={3}> … </Stack>      /* gap is the step: 3 is var(--s-3), 12px */'}>
        <Stack gap={2}>
          {[0, 1, 2, 3, 4, 5, 6, 7, 8].map(n => (
            <Row key={n} gap={3}><code className="gallery-w">--s-{n}</code><i className="gallery-space" style={{ width: `var(--s-${n})` }} /><TokenValue name={'s-' + n} /></Row>
          ))}
        </Stack>
      </Spec>
      <Spec name="Corners">
        <Row gap={4} wrap>
          {[['xs', 'marks'], ['sm', 'small buttons, tags'], ['md', 'buttons, inputs'], ['lg', 'cards, windows'], ['xl', 'sheets'], ['pill', 'pills']].map(([r, what]) => (
            <Case key={r} label={<><code>--r-{r}</code> {what}</>}><i className="gallery-corner" style={{ borderRadius: `var(--r-${r})` }} /></Case>
          ))}
        </Row>
      </Spec>
      <Spec name="Height" plain>
        <Row gap={5} wrap>
          {[['1', 'Rests on the desk: cards, buttons'], ['2', 'Floats: menus, a card under the pointer'], ['3', 'In front of everything: sheets, the window you are using']].map(([n, what]) => (
            <div key={n} className="gallery-height" style={{ boxShadow: `var(--shadow-${n})` }}><code>--shadow-{n}</code><Hint>{what}</Hint></div>
          ))}
        </Row>
      </Spec>
      <Spec name="Sizes of things you press">
        <Row gap={4} wrap style={{ alignItems: 'flex-end' }}>
          {[['h-sm', 'small, in a tight row'], ['h-md', 'the usual'], ['h-touch', 'everything on a phone']].map(([h, what]) => (
            <Case key={h} label={<><code>--{h}</code> {what}</>}><i className="gallery-corner" style={{ height: `var(--${h})`, width: 96, borderRadius: 'var(--r-md)' }} /></Case>
          ))}
        </Row>
      </Spec>
    </Section>
  );
}
function Motion() {
  const [go, setGo] = useState(0);
  return (
    <Section id="motion" title="Motion" sub="Quick, and never in the way. Nothing moves for longer than a blink unless a coworker is alive behind it, and then it breathes.">
      <Spec name="Three speeds" code={'transition: transform var(--med) var(--ease);'}>
        <Stack gap={3}>
          {[['fast', 'Under the pointer, pressed'], ['med', 'Things that appear: menus, sheets'], ['slow', 'A whole surface moving, a meter filling']].map(([d, what]) => (
            <Row key={d} gap={3}>
              <div className="gallery-w"><code>--{d}</code> <TokenValue name={d} /></div>
              <div className="gallery-track"><i key={go} className={go ? 'run' : ''} style={{ animationDuration: `var(--${d})` }} /></div>
              <Hint>{what}</Hint>
            </Row>
          ))}
          <Row><Button small icon={<Play />} onClick={() => setGo(g => g + 1)}>Play them</Button></Row>
        </Stack>
      </Spec>
      <Spec name="Alive" code={'<Pill tone="working" live>Working</Pill>\n<Avatar name="Mara" state="working" />'}>
        <Row gap={5} wrap>
          <Case label="A coworker is working: the dot breathes"><Pill tone="working" live>Working</Pill></Case>
          <Case label="So does the ring"><Avatar name="Mara" size={40} state="working" /></Case>
          <Case label="Nobody knows how long"><Spinner /></Case>
          <Case label="Something is on its way"><div style={{ width: 160 }}><Skeleton lines={2} /></div></Case>
        </Row>
      </Spec>
    </Section>
  );
}
function Icons() {
  return (
    <Section id="icons" title="Icons" sub="24 by 24, one stroke weight, the colour of the words around them. An icon never speaks alone: put a word beside it or give it a title.">
      <Spec name="Every icon" code={"import { Rooms, Play } from '../design/icons.jsx';\n<Rooms />   <Play size={16} />   <Lock title=\"Locked\" />"}>
        <div className="gallery-icons">
          {Object.entries(ICONS).map(([name, I]) => <div key={name} className="gallery-icon"><I /><span>{name}</span></div>)}
        </div>
      </Spec>
      <Spec name="Sizes and colour">
        <Row gap={4} wrap>
          <Rooms size={16} /><Rooms size={20} /><Rooms /><Rooms size={32} />
          <span style={{ color: 'var(--working)' }}><Check /></span><span style={{ color: 'var(--asks)' }}><Hand /></span><span style={{ color: 'var(--stopped)' }}><Stop /></span><span style={{ color: 'var(--chain)' }}><Globe /></span><span style={{ color: 'var(--accent)' }}><Spark /></span>
        </Row>
      </Spec>
    </Section>
  );
}
function Buttons() {
  const [said, setSaid] = useState('');
  const kinds = [['primary', 'Keep changes'], ['', 'Look first'], ['danger', 'Stop'], ['ghost', 'Not now']];
  return (
    <Section id="buttons" title="Buttons" sub="A button says what happens. One primary button on a screen: the thing we think you came to do.">
      <Spec name="Kinds and states" code={'<Button kind="primary" onClick={keep}>Keep changes</Button>\n<Button>Look first</Button>   <Button kind="danger">Stop</Button>   <Button kind="ghost">Not now</Button>\n<Button busy>Keeping…</Button>   <Button disabled>Keep changes</Button>'}>
        <div className="gallery-matrix">
          <span /><Hint>Resting</Hint><Hint>Pointer over</Hint><Hint>Pressed</Hint><Hint>Keyboard on it</Hint><Hint>Cannot yet</Hint><Hint>Busy</Hint>
          {kinds.map(([k, words]) => [
            <code key={k + 'n'}>{k || 'plain'}</code>,
            <Button key={k + 1} kind={k}>{words}</Button>,
            <Button key={k + 2} kind={k} className="is-hover">{words}</Button>,
            <Button key={k + 3} kind={k} className="is-active">{words}</Button>,
            <Button key={k + 4} kind={k} className="is-focus">{words}</Button>,
            <Button key={k + 5} kind={k} disabled>{words}</Button>,
            <Button key={k + 6} kind={k} busy>{words}</Button>,
          ])}
        </div>
      </Spec>
      <Spec name="Small, with an icon, only an icon" code={'<Button small icon={<Rewind />}>Rewind</Button>\n<IconButton label="Watch Mara’s screen" icon={<Eye />} />'}>
        <Row gap={2} wrap>
          <Button kind="primary" icon={<Plus />}>New job</Button>
          <Button icon={<Eye />}>Watch</Button>
          <Button small icon={<Rewind />}>Rewind</Button>
          <Button small kind="primary">Yes</Button><Button small>No</Button>
          <IconButton label="Watch Mara’s screen" icon={<Eye />} />
          <IconButton label="Search" icon={<Search />} kind="" />
          <IconButton small label="Copy" icon={<Copy />} />
        </Row>
      </Spec>
      <Spec name="ConfirmButton: for what cannot be undone" code={'<ConfirmButton onConfirm={throwAway} confirm="Press again to throw it away">Throw this room away</ConfirmButton>\n<ConfirmButton hold onConfirm={stopAll} icon={<Stop />}>Stop everything</ConfirmButton>'}>
        <Stack gap={3}>
          <Row gap={3} wrap>
            <ConfirmButton icon={<Trash />} confirm="Press again to throw it away" onConfirm={() => setSaid('The room was thrown away.')}>Throw this room away</ConfirmButton>
            <ConfirmButton hold icon={<Stop />} onConfirm={() => setSaid('Everything was stopped.')}>Stop everything</ConfirmButton>
            <ConfirmButton small confirm="Sure?" onConfirm={() => setSaid('Forgotten.')}>Forget</ConfirmButton>
          </Row>
          <Hint>{said || 'The first asks for a second press. The second wants you to press and hold; with a keyboard it asks twice instead.'}</Hint>
        </Stack>
      </Spec>
    </Section>
  );
}
function Forms() {
  const [on, setOn] = useState(true);
  const [seg, setSeg] = useState('day');
  const [view, setView] = useState('wide');
  const [tab, setTab] = useState('now');
  return (
    <Section id="forms" title="Forms" sub="A label above, a hint below, and the mistake said in a sentence where it happened.">
      <Spec name="Field, Input, TextArea, Select" code={'<Field label="What should be done?" hint="Say it the way you would to a person.">\n  <TextArea value={ask} onChange={e => setAsk(e.target.value)} />\n</Field>\n<Field label="Limit for one day" error="That is more than the wallet holds."><Input value="900" /></Field>'}>
        <Grid min={240} gap={4}>
          <Field label="Name" hint="Shown to everyone in the office."><Input placeholder="Mara" /></Field>
          <Field label="Pointer over"><Input className="is-hover" defaultValue="Website" /></Field>
          <Field label="Keyboard on it"><Input className="is-focus" defaultValue="Website" /></Field>
          <Field label="Cannot change"><Input disabled defaultValue="ckBAT Pulse" /></Field>
          <Field label="Limit for one day" error="That is more than the wallet holds."><Input defaultValue="900 ICP" aria-invalid="true" /></Field>
          <Field label="Which AI"><Select defaultValue="b"><option value="a">Claude Code</option><option value="b">Cafreso GPU</option><option value="c">LM Studio</option></Select></Field>
          <Field label="What should be done?" hint="Say it the way you would to a person."><TextArea placeholder="Rebuild the pricing page and run the tests" /></Field>
        </Grid>
      </Spec>
      <Spec name="Toggle" code={'<Toggle label="Ask before using the internet" checked={on} onChange={e => setOn(e.target.checked)} />'}>
        <Row gap={5} wrap>
          <Row gap={2}><Toggle label="Ask before using the internet" checked={on} onChange={e => setOn(e.target.checked)} /><span>Ask before using the internet</span></Row>
          <Row gap={2}><Toggle label="Off" checked={false} onChange={() => {}} /><Hint>Off</Hint></Row>
          <Row gap={2}><Toggle label="Cannot change" checked disabled onChange={() => {}} /><Hint>Cannot change</Hint></Row>
        </Row>
      </Spec>
      <Spec name="Segmented: choose a setting" code={"<Segmented label=\"Show\" value={seg} onChange={setSeg} options={[['day', 'Today'], ['week', 'This week'], ['all', 'Everything']]} />"}>
        <Row gap={4} wrap>
          <Segmented label="Show" value={seg} onChange={setSeg} options={[['day', 'Today'], ['week', 'This week'], ['all', 'Everything']]} />
          <Segmented label="Size" value={view} onChange={setView} options={[['wide', 'Desk', <Computer key="i" />], ['phone', 'Phone', <Phone key="i" />]]} />
          <Segmented small label="Show" value={seg} onChange={setSeg} options={[['day', 'Day'], ['week', 'Week'], ['all', 'All']]} />
        </Row>
      </Spec>
      <Spec name="Tabs: change what is shown below" code={"<Tabs value={tab} onChange={setTab} tabs={[['now', 'Now', 3], ['waiting', 'Waiting', 1], ['done', 'Done']]} />"}>
        <Tabs value={tab} onChange={setTab} tabs={[['now', 'Now', 3], ['waiting', 'Waiting', 1], ['done', 'Done'], ['all', 'Everything']]} />
      </Spec>
    </Section>
  );
}
const CAST = ['Mara', 'Otto', 'Vera', 'Kai'];
function State() {
  const [tags, setTags] = useState(['Website', 'ckBAT Pulse', 'Weekly note']);
  return (
    <Section id="state" title="State and people" sub="The same words for the same state, everywhere. A coworker has one face, grown from the name, with a ring that says how they are.">
      <Spec name="StatePill: every state a job or a room can be in" code={'<StatePill state={job.state} />'}>
        <Row gap={2} wrap>{Object.keys(STATE_WORDS).map(s => <Case key={s} label={<code>{s}</code>}><StatePill state={s} /></Case>)}</Row>
      </Spec>
      <Spec name="Pill: a state in your own words" code={'<Pill tone="chain">On the Internet Computer</Pill>   <Pill tone="working" live>Building</Pill>'}>
        <Row gap={2} wrap>
          <Pill>Nothing to say</Pill><Pill tone="working" live>Building</Pill><Pill tone="working" dot>Ready</Pill><Pill tone="asks">Keep changes</Pill>
          <Pill tone="stopped">Refused</Pill><Pill tone="chain" icon={<Globe />}>On the Internet Computer</Pill><Pill tone="accent">Preview</Pill>
        </Row>
      </Spec>
      <Spec name="Tag: a kind of thing, not a state" code={'<Tag icon={<Folder />}>Website</Tag>   <Tag onRemove={() => drop(t)}>ckBAT Pulse</Tag>'}>
        <Row gap={2} wrap>
          {tags.map(t => <Tag key={t} onRemove={() => setTags(ts => ts.filter(x => x !== t))}>{t}</Tag>)}
          <Tag icon={<Lock />}>Private</Tag><Tag tone="chain" icon={<Globe />}>Online</Tag><Tag tone="working">Tests pass</Tag><Tag tone="stopped">2 tests fail</Tag>
          {!tags.length ? <Button small kind="ghost" onClick={() => setTags(['Website', 'ckBAT Pulse', 'Weekly note'])}>Put them back</Button> : null}
        </Row>
      </Spec>
      <Spec name="Avatar: a face per name" code={'<Avatar name="Mara" />   <Avatar name="Mara" size={40} state="working" />   /* state: working | asks | stopped, or a job’s state */'}>
        <Stack gap={4}>
          <Row gap={4} wrap>
            {CAST.concat(['Ada', 'Noor', 'Tomas', 'Juno', 'Lev', 'Imani', 'Sol', 'Rhea']).map(n => <Case key={n} label={n}><Avatar name={n} size={48} /></Case>)}
          </Row>
          <Row gap={5} wrap>
            <Case label="Working"><Avatar name="Mara" size={44} state="working" /></Case>
            <Case label="Needs your yes"><Avatar name="Otto" size={44} state="asks" /></Case>
            <Case label="Stopped"><Avatar name="Kai" size={44} state="stopped" /></Case>
            <Case label="Nothing to say"><Avatar name="Vera" size={44} /></Case>
            <Case label="Sizes"><Row gap={3}>{[20, 24, 32, 40, 64].map(s => <Avatar key={s} name="Vera" size={s} />)}</Row></Case>
          </Row>
        </Stack>
      </Spec>
    </Section>
  );
}
function Telling() {
  const [tries, setTries] = useState(0);
  const reload = () => setTries(t => t + 1);
  return (
    <Section id="telling" title="Waiting and telling" sub="Say what is happening in a sentence. Never say a thing worked unless it did.">
      <Spec name="Banner" code={'<Banner tone="bad" action={<Button small onClick={retry}>Try again</Button>}>The room could not be opened.</Banner>\n/* tone: \'\' needs attention | bad | good | info */'}>
        <Stack gap={2}>
          <Banner action={<Button small kind="primary">Look</Button>}>Otto is waiting for your yes to spend 5 ICP.</Banner>
          <Banner tone="bad" action={<Button small>Try again</Button>}>The room could not be opened. This computer is out of space.</Banner>
          <Banner tone="good">6 changed files were kept in Website.</Banner>
          <Banner tone="info">Rooms on this computer are folders. They cannot be rewound as a whole.</Banner>
        </Stack>
      </Spec>
      <Spec name="Loaded, Skeleton, Spinner" code={"const load = useLoad('/cos/rooms', { on: 'room.' });\n<Loaded load={load}> … </Loaded>          /* the shape while loading, the sentence when it fails */\n<Skeleton lines={3} />   <Skeleton round w={32} />   <Spinner />"}>
        <Grid min={240} gap={4}>
          <Stack gap={2}><Label>Opening</Label><Loaded load={{ loading: true, data: null, error: '' }}><span /></Loaded></Stack>
          <Stack gap={2}><Label>It failed</Label><Loaded load={{ loading: false, data: null, error: 'The office did not answer.', reload }}><span /></Loaded></Stack>
          <Stack gap={2}><Label>Your own shape</Label><Row gap={3}><Skeleton round w={36} /><Grow><Skeleton lines={2} /></Grow></Row><Row gap={2}><Skeleton w={84} h={28} /><Skeleton w={84} h={28} /><Spinner /></Row></Stack>
        </Grid>
        {tries ? <Hint>You pressed Try again {tries === 1 ? 'once' : tries + ' times'}.</Hint> : null}
      </Spec>
      <Spec name="Empty" code={'<Empty title="No rooms yet" icon={<Rooms />} action={<Button kind="primary">Start a job</Button>}>\n  A room is made when a coworker starts a job.\n</Empty>'}>
        <Card flat><Empty title="No rooms yet" icon={<Rooms />} action={<Button kind="primary" icon={<Plus />}>Start a job</Button>}>A room is made when a coworker starts a job. It is thrown away when you are done with it.</Empty></Card>
      </Spec>
    </Section>
  );
}
function Numbers() {
  const [v, setV] = useState(62);
  return (
    <Section id="numbers" title="Numbers" sub="One big number says more than a chart. Green is good news, red is bad, whichever way the number went.">
      <Spec name="Stat" code={'<Stat label="Spent today" value={money(4.18)} trend={-12} good="down" trendLabel="than yesterday" spark={[5, 6, 4, 7, 5, 4.2]} />'}>
        <Grid min={200} gap={3}>
          <Card><Stat label="Jobs done today" value="14" trend={27} trendLabel="than yesterday" spark={[6, 9, 8, 11, 10, 14]} tone="working" /></Card>
          <Card><Stat label="Spent today" value={money(4.18)} trend={-12} good="down" trendLabel="than yesterday" spark={[5, 6, 4, 7, 5, 4.2]} /></Card>
          <Card><Stat label="Otto’s wallet" value="41.6" unit="ICP" trend="+5 ICP" good="none" trendLabel="this week" tone="chain" spark={[36, 36, 38, 37, 41, 41.6]} /></Card>
          <Card><Stat label="Tests failing" value="2" trend={100} good="down" trendLabel="since the last job" /></Card>
          <Card><Stat label="Rooms open" value="3" unit="of 6" trendLabel="Room for 3 more" /></Card>
        </Grid>
      </Spec>
      <Spec name="Meter" code={'<Meter value={spent} max={limit} label="Spent of today’s limit" />    /* amber at 80%, red when over */'}>
        <Grid min={220} gap={4}>
          <Stack gap={2}><Row><Grow>Today’s limit</Grow><Hint>{money(4.18)} of {money(10)}</Hint></Row><Meter value={4.18} max={10} label="Spent of today’s limit" /></Stack>
          <Stack gap={2}><Row><Grow>Memory</Grow><Hint>13 of 16 GB</Hint></Row><Meter value={13} max={16} label="Memory in use" /></Stack>
          <Stack gap={2}><Row><Grow>Disk</Grow><Hint>Full</Hint></Row><Meter value={51} max={50} label="Disk in use" /></Stack>
        </Grid>
      </Spec>
      <Spec name="ProgressRing" code={'<ProgressRing value={3} max={5} label="Steps done">3/5</ProgressRing>   <ProgressRing label="Starting" />   /* no value: it turns */'}>
        <Row gap={5} wrap>
          <Case label="Steps done"><ProgressRing value={3} max={5} label="Steps done">3/5</ProgressRing></Case>
          <Case label="Press to move it"><button type="button" className="gallery-bare" onClick={() => setV(x => (x + 19) % 119)}><ProgressRing value={Math.min(v, 100)} max={100} size={64} label="Progress">{Math.min(v, 100)}%</ProgressRing></button></Case>
          <Case label="Near the limit"><ProgressRing value={9} max={10} tone="asks" label="Limit used" /></Case>
          <Case label="Over"><ProgressRing value={10} max={10} tone="stopped" label="Limit used" /></Case>
          <Case label="On the Internet Computer"><ProgressRing value={2} max={3} tone="chain" size={32} label="Putting online" /></Case>
          <Case label="Nobody knows how long"><ProgressRing label="Starting" /></Case>
        </Row>
      </Spec>
    </Section>
  );
}
const ROWS = [
  { id: 1, who: 'Mara', job: 'Rebuild the pricing page', project: 'Website', state: 'asks', cost: 0.42, steps: 18 },
  { id: 2, who: 'Otto', job: 'Top up the four apps', project: 'ckBAT Pulse', state: 'working', cost: 0.07, steps: 6 },
  { id: 3, who: 'Vera', job: 'Draft this week’s note', project: 'Weekly note', state: 'done', cost: 0, steps: 11 },
  { id: 4, who: 'Kai', job: 'Review Mara’s changes', project: 'Website', state: 'waiting', cost: 0.11, steps: 2 },
  { id: 5, who: 'Kai', job: 'Run every test again', project: 'ckBAT Pulse', state: 'failed', cost: 0.31, steps: 9 },
];
function Lists() {
  const [picked, setPicked] = useState('');
  const now = Date.now();
  return (
    <Section id="lists" title="Lists and tables" sub="A list for things you open, a table for things you compare, a timeline for what happened.">
      <Spec name="List and Item" code={'<List>\n  <Item lead={<Avatar name="Mara" state="working" />} title="Mara" sub="Rebuilding the pricing page" trail={<StatePill state="working" />} onPress={() => os.open(\'work\', job.id)} />\n</List>'}>
        <List>
            <Item lead={<Avatar name="Mara" state="working" />} title="Mara" sub="Rebuilding the pricing page · Website" trail={<StatePill state="working" />} onPress={() => setPicked('Mara')} />
            <Item lead={<Avatar name="Otto" state="asks" />} title="Otto" sub="Wants to swap 5 ICP for ckUSDC" trail={<StatePill state="asks" />} onPress={() => setPicked('Otto')} />
            <Item lead={<Avatar name="Vera" />} title="Vera" sub="Finished this week’s note 12 min ago" trail={<StatePill state="done" />} onPress={() => setPicked('Vera')} />
            <Item lead={<Avatar name="Kai" state="stopped" />} title="Kai" sub="2 tests failed in ckBAT Pulse" trail={<Menu label="More for Kai" align="end" items={[{ id: 'a', label: 'Try again', icon: <Rewind /> }, { id: 'b', label: 'Hand over to Mara', icon: <Hand /> }]} />} />
        </List>
          {picked ? <Hint>You pressed {picked}.</Hint> : null}
      </Spec>
      <Spec name="Table" code={"<Table rows={jobs} onRow={j => os.open('work', j.id)} columns={[\n  { id: 'job', label: 'Job', sort: true },\n  { id: 'state', label: 'State', render: j => <StatePill state={j.state} /> },\n  { id: 'cost', label: 'Cost', num: true, sort: true, render: j => money(j.cost) },\n]} />      /* on a phone each row folds into a small card */"}>
        <Table rows={ROWS} onRow={r => setPicked(r.who)} columns={[
          { id: 'job', label: 'Job', sort: true, render: r => <Row gap={2}><Avatar name={r.who} size={24} /><span>{r.job}</span></Row> },
          { id: 'project', label: 'Project', sort: true, render: r => <Tag>{r.project}</Tag> },
          { id: 'state', label: 'State', render: r => <StatePill state={r.state} /> },
          { id: 'steps', label: 'Steps', num: true, sort: true },
          { id: 'cost', label: 'Cost', num: true, sort: true, render: r => money(r.cost) },
        ]} />
        <Table rows={[]} empty="No jobs match that." columns={[{ id: 'job', label: 'Job' }, { id: 'state', label: 'State' }, { id: 'cost', label: 'Cost', num: true }]} />
      </Spec>
      <Spec name="Timeline" code={"<Timeline items={events.map(e => ({ id: e.id, at: e.at, who: e.coworker, title: e.text, tone: toneOf(e.kind) }))} />"}>
        <Card>
          <Timeline items={[
            { id: 1, at: now - 60e3, who: 'Otto', title: 'asks to swap 5 ICP for ckUSDC', tone: 'asks', icon: <Hand />, action: <Row gap={2}><Button small kind="primary">Yes</Button><Button small>No</Button></Row> },
            { id: 2, at: now - 4 * 60e3, who: 'Mara', title: 'ran the tests', text: '41 of 41 passed.', tone: 'working', icon: <Check /> },
            { id: 3, at: now - 9 * 60e3, who: 'Mara', title: 'saved a restore point', text: 'Before changing the pricing page.' },
            { id: 4, at: now - 21 * 60e3, who: 'Kai', title: 'stopped: 2 tests failed', tone: 'stopped' },
            { id: 5, at: now - 44 * 60e3, who: 'Otto', title: 'put ckBAT Pulse online', text: 'It is on the Internet Computer now.', tone: 'chain', icon: <Globe /> },
            { id: 6, at: now - 61 * 60e3, title: 'The office opened' },
          ]} />
        </Card>
      </Spec>
      <Spec name="Card" code={'<Card onPress={() => os.open(\'rooms\')}> … </Card>   <Card flat> … </Card>'}>
        <Grid min={220}>
          <Card><Stack gap={1}><Label>Card</Label><div>Rests on the desk.</div></Stack></Card>
          <Card onPress={() => setPicked('the card')}><Stack gap={1}><Label>With onPress</Label><div>Lifts under the pointer.</div></Stack></Card>
          <Card flat><Stack gap={1}><Label>Flat</Label><div>A quiet outline, inside another card.</div></Stack></Card>
        </Grid>
      </Spec>
    </Section>
  );
}
const DIFF = `diff --git a/pricing.html b/pricing.html
--- a/pricing.html
+++ b/pricing.html
@@ -12,7 +12,8 @@ <section class="plans">
   <div class="plan">
     <h3>Team</h3>
-    <p class="price">$29 <small>a month</small></p>
-    <a class="button" href="/buy">Buy</a>
+    <p class="price">$24 <small>a month, paid yearly</small></p>
+    <p class="note">Or $29 month by month.</p>
+    <a class="button primary" href="/start">Start free for 14 days</a>
   </div>
   <div class="plan">
     <h3>Office</h3>
@@ -40,2 +41,2 @@ <footer>
-  <p>Prices in USD.</p>
+  <p>Prices in USD. Tax is added where it applies.</p>
 </footer>
diff --git a/notes/launch.md b/notes/launch.md
new file mode 100644
--- /dev/null
+++ b/notes/launch.md
@@ -0,0 +1,3 @@
+# Launch note
+
+The yearly price goes live with the new page.
`;
function Text() {
  return (
    <Section id="text" title="Code and changes" sub="What a computer wrote, kept apart from what we say. Added and removed lines carry a + and a − as well as a colour.">
      <Spec name="Diff" code={'<Diff text={changes.diff} />      /* what `git diff` prints; max={80} lines a file before "Show the other…" */'}>
        <Diff text={DIFF} />
      </Spec>
      <Spec name="CodeBlock" code={'<CodeBlock title="What Mara ran" code={out} lines />\n<CodeBlock code="npm test" />'}>
        <Stack gap={3}>
          <CodeBlock title="What Mara ran" lines code={'$ npm test\n\n> website@2.4.0 test\n> node --test\n\n✔ pricing shows the yearly price (41 ms)\n✔ the buy button starts a trial (18 ms)\nℹ tests 41   pass 41   fail 0'} />
          <CodeBlock code="dfx deploy --network ic pulse_frontend" />
        </Stack>
      </Spec>
      <Spec name="KeyHint" code={'<KeyHint keys="Mod K" />      /* ⌘ K on a Mac, Ctrl K elsewhere */'}>
        <Row gap={4} wrap>
          <Row gap={2}><span>Ask for anything</span><KeyHint keys="Mod K" /></Row>
          <Row gap={2}><span>Close</span><KeyHint keys="Esc" /></Row>
          <Row gap={2}><span>Say yes</span><KeyHint keys="Mod Enter" /></Row>
          <Row gap={2}><span>Move</span><KeyHint keys="Up Down" /></Row>
        </Row>
      </Spec>
    </Section>
  );
}
function Overlays() {
  const [open, setOpen] = useState('');
  const [said, setSaid] = useState('');
  const close = () => setOpen('');
  return (
    <Section id="overlays" title="Sheets and menus" sub="A sheet to decide, a drawer to look closer without losing your place, a menu for the things you do less often. On a phone they all come up from the bottom.">
      <Spec name="Sheet and Drawer" code={'<Sheet title="Give Otto a wallet" onClose={close} actions={<><Button onClick={close}>Not now</Button><Button kind="primary">Make the wallet</Button></>}> … </Sheet>\n<Drawer title="Mara’s room" onClose={close}> … </Drawer>        /* side="left" for the other edge */'}>
        <Row gap={2} wrap>
          <Button onClick={() => setOpen('sheet')}>Open a sheet</Button>
          <Button onClick={() => setOpen('drawer')}>Open a drawer</Button>
          <Button kind="ghost" onClick={() => setOpen('left')}>A drawer from the left</Button>
        </Row>
        {open === 'sheet' ? (
          <Sheet title="Give Otto a wallet" onClose={close} actions={<><Button onClick={close}>Not now</Button><Button kind="primary" onClick={close}>Make the wallet</Button></>}>
            <Sub>Otto gets a wallet of his own on the Internet Computer. He can never spend more than you allow here.</Sub>
            <Field label="Most in one payment" hint="Anything larger is refused before it is asked."><Input defaultValue="5 ICP" /></Field>
            <Field label="Most in one day"><Input defaultValue="20 ICP" /></Field>
            <Row gap={2}><Toggle label="Ask me every time" defaultChecked /><span>Ask me every time he wants to pay</span></Row>
          </Sheet>
        ) : null}
        {open === 'drawer' || open === 'left' ? (
          <Drawer title="Mara’s room" side={open === 'left' ? 'left' : 'right'} onClose={close}
                  actions={<><ConfirmButton onConfirm={close} confirm="Press again to throw it away">Throw away</ConfirmButton><Button kind="primary" icon={<Keep />} onClick={close}>Keep 6 changes</Button></>}>
            <Row gap={3}><Avatar name="Mara" size={40} state="asks" /><Grow><b>Rebuild the pricing page</b><Hint>Website · started {ago(Date.now() - 26 * 60e3)}</Hint></Grow><StatePill state="asks" /></Row>
            <Grid min={120}><Stat label="Changed files" value="6" /><Stat label="Tests" value="41" unit="pass" /><Stat label="Cost" value={money(0.42)} /></Grid>
            <Diff text={DIFF} max={12} />
          </Drawer>
        ) : null}
      </Spec>
      <Spec name="Menu" code={"<Menu label=\"More for this room\" items={[\n  { id: 'rewind', label: 'Rewind to a restore point', icon: <Rewind /> },\n  '-',\n  { id: 'away', label: 'Throw this room away', icon: <Trash />, danger: true, onPress: throwAway },\n]} />\n<Menu trigger={<Button>Hand over</Button>} items={…} />"}>
        <Row gap={3} wrap>
          <Menu label="More for this room" items={[
            { id: 'watch', label: 'Watch the screen', icon: <Eye />, hint: 'W', onPress: () => setSaid('Watch the screen') },
            { id: 'rewind', label: 'Rewind to a restore point', icon: <Rewind />, onPress: () => setSaid('Rewind') },
            { id: 'online', label: 'Put it online', icon: <Out />, disabled: true, sub: 'Nothing to put online yet' },
            '-',
            { id: 'away', label: 'Throw this room away', icon: <Trash />, danger: true, onPress: () => setSaid('Throw this room away') },
          ]} />
          <Menu trigger={<Button icon={<Hand />}>Hand over</Button>} label="Hand over to" items={CAST.map(n => ({ id: n, label: n, icon: <Avatar name={n} size={20} />, onPress: () => setSaid('Hand over to ' + n) }))} />
          <Hint>{said ? 'You picked: ' + said + '.' : 'Arrow keys move, Enter picks, Escape closes.'}</Hint>
        </Row>
      </Spec>
      <Spec name="Tooltip" code={'<Tooltip text="Only you can answer this"><Pill tone="asks">Needs your yes</Pill></Tooltip>'}>
        <Row gap={4} wrap>
          <Tooltip text="Only you can answer this. No coworker can."><span tabIndex={0}><Pill tone="asks">Needs your yes</Pill></span></Tooltip>
          <IconButton label="Watch Mara’s screen" icon={<Eye />} />
          <Tooltip text="Limits are kept on the Internet Computer, not by this app." side="bottom"><Button small icon={<Coin />}>5 ICP a day</Button></Tooltip>
        </Row>
      </Spec>
    </Section>
  );
}

const Everything = () => <><Colour /><Type /><Shape /><Motion /><Icons /><Buttons /><Forms /><State /><Telling /><Numbers /><Lists /><Text /><Overlays /></>;

function Gallery({ params, os }) {
  const framed = typeof window !== 'undefined' && window.self !== window.top;
  const [look, setLook] = useState('');            /* '' this desktop | light | dark | both */
  const [size, setSize] = useState('wide');
  const root = useRef(null);
  const jump = (id) => { const el = root.current && root.current.querySelector(`[data-section="${id}"]`); if (el) el.scrollIntoView({ block: 'start', behavior: 'smooth' }); };
  useEffect(() => { if (params) { const el = root.current && root.current.querySelector(`[data-section="${params}"]`); if (el) el.scrollIntoView({ block: 'start' }); } }, [params]);
  const here = (typeof window !== 'undefined' ? window.location.pathname + window.location.search : '') + '#gallery';
  return (
    <div ref={root} className="gallery">
      <Page title="Building blocks" sub="Daylight: every colour, size and block the desktop is made of, in every state. Copy from here."
            actions={<>
              <Segmented label="Lights" value={look} onChange={setLook} options={[['', 'As the desktop'], ['light', 'Light', <Sun key="i" />], ['dark', 'Dark', <Moon key="i" />], ['both', 'Both']]} />
              {framed ? null : <Segmented label="Size" value={size} onChange={setSize} options={[['wide', 'Desk', <Computer key="i" />], ['phone', 'Phone', <Phone key="i" />]]} />}
            </>}>
        <nav className="gallery-nav" aria-label="Sections">
          {SECTIONS.map(([id, name]) => <button key={id} type="button" onClick={() => jump(id)}>{name}</button>)}
        </nav>
        {size === 'phone' && !framed ? (
          <div className="gallery-phones">
            <div className="gallery-phone"><iframe title="The gallery at phone width" src={here} /></div>
            <Stack gap={2} style={{ maxWidth: 320 }}>
              <Label>390 wide</Label>
              <Sub>The same page on a phone. Everything you press is at least 44 px, sheets and menus come up from the bottom, and a table folds into cards.</Sub>
              <Hint>It follows the desktop’s lights: {os.theme === 'dark' ? 'down' : os.theme === 'light' ? 'on' : 'as the computer has them'}.</Hint>
              <Row gap={2}><Button small icon={<Sun />} onClick={() => os.setTheme('light')}>Lights on</Button><Button small icon={<Moon />} onClick={() => os.setTheme('dark')}>Lights down</Button></Row>
            </Stack>
          </div>
        ) : look === 'both' ? (
          <div className="gallery-both">
            <Theme mode="light" className="gallery-pane"><Everything /></Theme>
            <Theme mode="dark" className="gallery-pane"><Everything /></Theme>
          </div>
        ) : look ? <Theme mode={look} className="gallery-pane"><Everything /></Theme>
          : <Everything />}
      </Page>
    </div>
  );
}
const GalleryIcon = icons.Spark;
registerApp({ id: 'gallery', name: 'Building blocks', icon: GalleryIcon, hidden: true, component: Gallery });
