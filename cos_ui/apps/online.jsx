/* Online: the apps this office can put on the Internet Computer, where they
   are, and how long their cycles last.

   "Put online" asks for the person's yes (the publish door), and then the
   member's own `icp` tool does it, signed in by them. The office never holds
   that sign-in. */
import { useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction } from '../kernel/os.jsx';
import * as api from '../kernel/api.js';
import { Page, Card, Button, Pill, Stack, Row, Grow, Hint, Label, Meter, Empty, Banner, Loaded, Spinner, ago } from '../design/ui.jsx';
import { Command } from './wallets.jsx';
import './online.css';

const STATES = {
  online: ['chain', 'Online'], not_online: ['', 'Not online yet'], waiting: ['asks', 'Needs your yes'], going_online: ['working', 'Going online'],
  failed: ['stopped', 'Did not go online'], in_a_room: ['', 'Still in a room'], being_built: ['working', 'Being built'],
};

function Asking({ app, os, reload }) {
  const [run, busy] = useAction();
  const door = (os.doors || []).find(d => d.kind === 'publish' && d.title === app.asking);
  const answer = (allow) => run(() => (os.demo ? api.post(`/cos/chain/online/${app.id}/answer`, { allow }) : os.answer(door, allow)).then(reload));
  return (
    <div className="online-ask">
      <Stack gap={2}>
        <b>{app.asking || `Put ${app.name} online`}?</b>
        <Hint>It goes to the Internet Computer with your own sign-in. Anyone with the address can open it.</Hint>
        {os.demo || door
          ? <Row gap={2} wrap><Button kind="primary" small disabled={busy} onClick={() => answer(true)}>Yes, put it online</Button><Button small disabled={busy} onClick={() => answer(false)}>No</Button></Row>
          : <Hint>Answer it where the office asks for your yes.</Hint>}
      </Stack>
    </div>
  );
}

export function AppCard({ app, os, reload, lit }) {
  const [run, busy] = useAction();
  const [tone, word] = STATES[app.state] || ['', app.state];
  const put = () => run(() => api.post(`/cos/chain/online/${app.id}/put-online`).then(reload));
  const c = app.cycles;
  return (
    <Card className={lit ? 'online-card lit' : 'online-card'}>
      <Stack gap={3}>
        <Row gap={3}>
          <span className={'online-mark ' + (app.state === 'online' ? 'on' : '')} aria-hidden="true">{app.name.charAt(0).toUpperCase()}</span>
          <Grow><div className="online-name">{app.name}</div><Hint>{app.where}{app.at ? ` · put online ${ago(app.at)}` : ''}</Hint></Grow>
          <Pill tone={tone} live={app.state === 'going_online'}>{word}</Pill>
        </Row>

        {app.state === 'waiting' ? <Asking app={app} os={os} reload={reload} /> : null}
        {app.state === 'going_online' ? <Row gap={2}><Spinner /><Hint>Your icp tool is putting it on the Internet Computer. This can take a few minutes.</Hint></Row> : null}
        {app.state === 'failed' && app.error ? <Banner tone="bad">{app.error}</Banner> : null}

        {app.address ? (
          <div>
            <Label>Address</Label>
            <a className="online-addr" href={app.address} target="_blank" rel="noreferrer">{app.address.replace(/^https?:\/\//, '')}</a>
          </div>
        ) : null}

        {c ? (
          <div>
            <Label>Cycles</Label>
            {c.days !== null && c.days < 90 ? <Meter value={Math.max(0, 90 - Math.min(c.days, 90))} max={90} label={`${app.name} has about ${c.days} days of cycles`} /> : null}
            <div className={c.low ? 'online-low' : 'online-soft'}>{c.text}</div>
          </div>
        ) : app.state === 'online' ? <Hint>Cycles are what it pays with to stay online. They can be read once your icp tool is signed in as its owner.</Hint> : null}

        {app.why && !app.can && app.state !== 'waiting' && app.state !== 'going_online' ? <div className="online-soft">{app.why}</div> : null}

        <Row gap={2} wrap>
          {app.can ? <Button kind={app.state === 'online' ? '' : 'primary'} disabled={busy} onClick={put}>{app.state === 'online' ? 'Put the new version online' : app.state === 'failed' ? 'Try again' : 'Put online'}</Button> : null}
          {app.address ? <a className="c-btn online-go" href={app.address} target="_blank" rel="noreferrer">Open it</a> : null}
          {app.room ? <Button onClick={() => os.open('rooms', app.room)}>Open the room</Button> : null}
        </Row>
      </Stack>
    </Card>
  );
}

function OnlineApp({ params, os }) {
  const has = os.has('chain');
  const load = useLoad(has ? '/cos/chain/online' : '', { on: 'app.,door.,room.kept', every: 15000 });
  const d = load.data;
  if (!has) return <Page title="Online"><Empty title="Online is not running in this office">The part of the office that talks to the Internet Computer did not start. Nothing that is already online is affected.</Empty></Page>;
  const low = d ? d.apps.filter(a => a.cycles && a.cycles.low) : [];
  return (
    <Page title="Online" sub="Your apps on the Internet Computer: what is online, where, and how long it can stay there."
          actions={d ? <Button onClick={() => api.get('/cos/chain/online?fresh=1').then(load.reload, load.reload)}>Look again</Button> : null}>
      <Loaded load={load}>{d ? (
        <Stack gap={4}>
          {d.network === 'test' ? <Banner tone="info">This office is pointed at a test network on this computer. Nothing here goes to the real Internet Computer.</Banner> : null}
          {!d.tool.ok ? (
            <Card><Stack gap={3}>
              <Row gap={2} wrap><Pill tone="asks">One thing to set up</Pill><b>{d.tool.why}</b></Row>
              <div className="online-soft">Apps go online with the Internet Computer's own tool, signed in by you in your own terminal. The office never makes, reads or asks for that sign-in. It only asks the tool to act, after your yes.</div>
              {d.tool.steps.map(s => <Stack key={s.title} gap={1}><b>{s.title}</b><Hint>{s.text}</Hint><Command text={s.command} /></Stack>)}
            </Stack></Card>
          ) : null}
          {low.length ? <Banner>{low.length === 1 ? `${low[0].name} is running low on cycles.` : `${low.length} apps are running low on cycles.`} Cycles pay for keeping an app online. Add some before they run out, or the app stops answering.</Banner> : null}
          {d.apps.length ? (
            <div className="online-grid">{d.apps.map(a => <AppCard key={a.id} app={a} os={os} reload={load.reload} lit={!!params && params === a.id} />)}</div>
          ) : (
            <Empty title="Nothing here can go online yet">
              An app shows up here when a project in one of your folders is set up for the Internet Computer. Ask a coworker to build one, keep its changes, and it will be listed.
            </Empty>
          )}
          <div>
            <Label>Where your apps and tokens also live</Label>
            <div className="online-links">
              {(d.links || []).map(l => (
                <a key={l.id} className="online-link" href={l.url} target="_blank" rel="noreferrer"><b>{l.name}</b><span>{l.text}</span></a>
              ))}
              <button type="button" className="online-link" onClick={() => os.open('wallets')}><b>Wallets</b><span>What each coworker holds and may spend, with limits only you can change.</span></button>
            </div>
          </div>
        </Stack>
      ) : null}</Loaded>
    </Page>
  );
}

function OnlineSummary({ os }) {
  const has = os.has('chain');
  const load = useLoad(has ? '/cos/chain/online' : '', { on: 'app.' });
  const d = load.data;
  if (!has) return <Hint>Online is not running in this office.</Hint>;
  if (!d) return <Hint>Looking…</Hint>;
  const on = d.apps.filter(a => a.state === 'online');
  const low = on.filter(a => a.cycles && a.cycles.low);
  const asks = d.apps.filter(a => a.state === 'waiting').length;
  return (
    <Stack gap={2}>
      <Row gap={2} wrap>
        <Pill tone="chain">{on.length} online</Pill>
        {asks ? <Pill tone="asks">{asks} waiting for you</Pill> : null}
        {low.length ? <Pill tone="asks">{low.length} low on cycles</Pill> : null}
      </Row>
      {low.length ? <div>{low[0].name} has about {low[0].cycles.days} days of cycles left.</div>
        : on.length ? <Hint>{on.slice(0, 3).map(a => a.name).join(', ')}{on.length > 3 ? ` and ${on.length - 3} more` : ''}</Hint>
          : <Hint>{d.tool.ok ? 'Nothing is online yet.' : d.tool.why}</Hint>}
    </Stack>
  );
}

const OnlineIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <circle cx="12" cy="12" r="8.5" /><path d="M3.5 12h17" /><path d="M12 3.5c2.4 2.3 3.6 5.1 3.6 8.5s-1.2 6.2-3.6 8.5c-2.4-2.3-3.6-5.1-3.6-8.5S9.600 5.800 12 3.500Z" />
  </svg>
);

registerApp({
  id: 'online', name: 'Online', icon: OnlineIcon, order: 60, component: OnlineApp, summary: OnlineSummary, size: { w: 980, h: 700 },
  badge: (os) => (os.doors || []).filter(d => d.kind === 'publish').length,
  commands: (os) => [
    { id: 'online.open', title: 'Open Online', hint: 'Your apps on the Internet Computer', run: () => os.open('online') },
    { id: 'online.desktop', title: 'Open Obsidian.Computer', hint: 'Your desktop on the Internet Computer, in your own browser', run: () => window.open('https://obsidian.computer/', '_blank', 'noreferrer') },
  ],
});
