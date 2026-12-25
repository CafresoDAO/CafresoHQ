/* Rooms: every job's own computer. See what a coworker changed in its room,
   go back to a restore point, and decide what reaches your real folder. */
import { useMemo, useState } from 'react';
import { registerApp } from '../kernel/apps.js';
import { useLoad, useAction, api } from '../kernel/os.jsx';
import { Page, Card, Button, Pill, StatePill, Loaded, Empty, Stack, Row, Grow, Hint, Label, Avatar, Sheet, Field,
         Input, Banner, Spinner, Tabs, Meter, ago, clock } from '../design/ui.jsx';
import './rooms.css';

const KIND_WORDS = { container: 'A computer of its own', linux: 'A computer of its own', sandbox: 'A held copy of the project', folder: 'A copy of the project' };
const CHANGE_WORDS = { added: 'New', changed: 'Changed', removed: 'Removed' };
const many = (n, one, more) => `${n} ${n === 1 ? one : (more || one + 's')}`;
const sizeWords = (n) => n >= 1 << 30 ? (n / (1 << 30)).toFixed(1) + ' GB' : n >= 1 << 20 ? Math.round(n / (1 << 20)) + ' MB'
  : n > 0 ? Math.max(1, Math.round(n / 1024)) + ' KB' : 'Empty';
const whose = (r) => r.coworker ? `${r.coworker}’s room for ${r.name}` : `The room for ${r.name}`;
const when = (ms) => (Date.now() - ms < 86400000 ? clock(ms) + ', ' : '') + ago(ms);

const RoomsIcon = () => (
  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M4 20V6.5a1 1 0 0 1 .7-.95l8-2.5a1 1 0 0 1 1.3.95V20" /><path d="M14 8h5a1 1 0 0 1 1 1v11" /><path d="M2.5 20h19" /><path d="M10.5 12.5v1.5" />
  </svg>
);

function RoomPill({ room }) {
  if (room.full) return <Pill tone="stopped">Full</Pill>;
  if (room.paused) return <StatePill state="paused" />;
  if (room.state === 'kept') return <Pill tone="accent">Kept</Pill>;
  return <StatePill state={room.state} />;
}

function Counts({ changes }) {
  if (!changes || !changes.files) return <span>No changes</span>;
  return (
    <span>{many(changes.files, 'changed file')}{changes.added || changes.removed ? <> · <span className="rooms-plus">+{changes.added}</span> <span className="rooms-minus">−{changes.removed}</span> lines</> : null}</span>
  );
}

/* ── the list ─────────────────────────────────────────────────────────────── */
function KindCard({ can }) {
  return (
    <Card flat>
      <div className="rooms-kind">
        <div className="rooms-kind-mark" aria-hidden="true"><RoomsIcon /></div>
        <Grow>
          <Label>What a room is on this computer</Label>
          <p><strong>{KIND_WORDS[can.kind] || 'A copy of the project'}.</strong> {can.why}</p>
          <p>{can.network} {can.limits}</p>
        </Grow>
      </div>
    </Card>
  );
}

/* Where this computer cannot make separate computers itself: the Cafreso Linux
   underneath that can (cos/linux.py). Downloaded only after a yes. */
function LinuxCard({ linux, reload }) {
  const [ask, setAsk] = useState('');
  const [run, busy] = useAction();
  if (!linux || !linux.supported) return null;
  const act = async (what, done) => { await run(() => api.post('/cos/rooms/linux/' + what), done); setAsk(''); reload(); };
  const working = linux.state === 'working';
  const close = () => setAsk('');
  return (
    <Card flat>
      <Row gap={3} wrap>
        <Grow style={{ minWidth: 240 }}>
          <Label>Cafreso Linux</Label>
          {working ? <Row gap={2}><Spinner /><div>{linux.step}…</div></Row>
            : linux.ready ? <Hint>Set up. New rooms are Linux computers of their own. {linux.on ? `${many(linux.on, 'room')} on now.` : 'It is off while no room needs it.'}</Hint>
              : <Hint>Rooms here are copies of a project. With Cafreso Linux each one is a separate computer where a coworker can install and run anything, without touching yours.</Hint>}
          {working ? <Hint>This happens once and takes a few minutes. You can go on working.</Hint> : null}
        </Grow>
        {working ? null : linux.ready
          ? <Button small disabled={busy} onClick={() => setAsk('remove')}>Remove</Button>
          : <Button kind="primary" disabled={busy} onClick={() => setAsk('set-up')}>{linux.error ? 'Try again' : 'Set up Cafreso Linux'}</Button>}
      </Row>
      {!working && linux.error ? <Banner tone="bad">{linux.error}</Banner> : null}
      {!working && linux.note ? <Banner>{linux.note}</Banner> : null}
      {ask === 'set-up' ? (
        <Sheet title="Set up Cafreso Linux on this computer?" onClose={close}
               actions={<><Button onClick={close}>Not now</Button><Button kind="primary" disabled={busy} onClick={() => act('set-up')}>Set it up</Button></>}>
          <Hint>It downloads {linux.size} and takes a few minutes, once. Nothing in it can open your other files, this office or your home network.</Hint>
          {linux.why ? <Hint>{linux.why}. {linux.asks}</Hint> : null}
          <Hint>You can remove it here at any time.</Hint>
        </Sheet>
      ) : null}
      {ask === 'remove' ? (
        <Sheet title="Remove Cafreso Linux from this computer?" onClose={close}
               actions={<><Button onClick={close}>Keep it</Button><Button kind="danger" disabled={busy} onClick={() => act('remove', 'Cafreso Linux was removed')}>Remove it</Button></>}>
          <Hint>This frees the space it takes. Whatever coworkers installed in their rooms goes with it. Their work on your projects stays in the rooms, and your own files are not touched.</Hint>
        </Sheet>
      ) : null}
    </Card>
  );
}

function RoomCard({ room, os }) {
  return (
    <Card onPress={() => os.open('rooms', room.id)} aria-label={whose(room)}>
      <Stack gap={3}>
        <div className="rooms-card-top">
          <Avatar name={room.coworker || room.name} size={36} />
          <Grow style={{ minWidth: 0 }}>
            <div className="rooms-name">{room.name}</div>
            <Hint>{room.coworker ? room.coworker + ' · ' : ''}used {ago(room.used || room.made)}</Hint>
          </Grow>
          <RoomPill room={room} />
        </div>
        <div className="rooms-facts">
          <Counts changes={room.changes} />
        </div>
        <div className="rooms-facts">
          <span>{many(room.restore_points.length, 'restore point')}</span>
          <span>{sizeWords(room.size)}</span>
          {room.screen ? <span>Screen on</span> : null}
        </div>
        {room.changes && room.changes.clashes ? <Pill tone="asks">Your folder changed too</Pill> : null}
      </Stack>
    </Card>
  );
}

function RoomList({ data, os, show, setShow, reload }) {
  const rooms = data.rooms || [];
  const can = data.can || {};
  const gone = data.gone || [];
  const shown = rooms.filter(r => show === 'changed' ? r.changes && r.changes.files > 0 && r.state !== 'kept'
    : show === 'asleep' ? r.state === 'asleep' : true);
  const waiting = rooms.filter(r => r.changes && r.changes.files > 0 && r.state !== 'kept').length;
  return (
    <>
      {can.kind ? <KindCard can={can} /> : null}
      <LinuxCard linux={can.linux} reload={reload} />
      {rooms.length ? (
        <>
          <Row gap={3} wrap>
            <div className="rooms-tabs"><Tabs tabs={[['all', `All ${rooms.length}`], ['changed', `With changes ${waiting}`], ['asleep', 'Asleep']]} value={show} onChange={setShow} /></div>
            <Grow />
            {can.max ? (
              <Row gap={2} style={{ minWidth: 180 }}>
                <Hint>{rooms.length} of {can.max} rooms</Hint>
                <Grow><Meter value={rooms.length} max={can.max} label="Rooms in use" /></Grow>
              </Row>
            ) : null}
          </Row>
          {shown.length
            ? <div className="rooms-grid">{shown.map(r => <RoomCard key={r.id} room={r} os={os} />)}</div>
            : <Empty title={show === 'asleep' ? 'No room is asleep' : 'Nothing is waiting to be kept'}>
                {show === 'asleep' ? 'A room goes to sleep when nobody has used it for a while, and wakes when it is needed.'
                  : 'When a coworker changes a project in its room, the changes show up here for you to keep or throw away.'}
              </Empty>}
        </>
      ) : (
        <Empty title="No rooms yet" action={os.has('runtime') ? <Button kind="primary" onClick={() => os.open('work')}>Give a coworker a job</Button> : null}>
          A room is made when a coworker starts a job on one of your projects. It works on a copy there, and nothing reaches your real folder until you press Keep.
        </Empty>
      )}
      {gone.length ? (
        <Stack gap={1}>
          <Label>Thrown away lately</Label>
          {gone.slice(0, 5).map(g => (
            <Row key={g.id} gap={2}><Grow><Hint>{whose(g)}{g.kept ? ', after its changes were kept' : ''}</Hint></Grow><Hint>{ago(g.at)}</Hint></Row>
          ))}
        </Stack>
      ) : null}
    </>
  );
}

/* ── a readable diff ──────────────────────────────────────────────────────── */
function splitDiff(text) {
  const by = {};
  let cur = null;
  for (const line of String(text || '').split('\n')) {
    let m;
    if ((m = /^--- before\/(.*)$/.exec(line))) { cur = by[m[1]] = { lines: [], note: '' }; continue; }
    if (/^\+\+\+ after\//.test(line) && cur) continue;
    if ((m = /^Binary file (.+) (added|changed|removed) \((.*)\)$/.exec(line))) {
      by[m[1]] = { lines: [], note: m[2] === 'removed' ? `Not text, so it is not shown. It was ${m[3]}.` : `Not text, so it is not shown. Size: ${m[3]}.` };
      cur = null; continue;
    }
    if ((m = /^Link (.+?): (.*)$/.exec(line))) { by[m[1]] = { lines: [], note: 'A link, ' + m[2] + '.' }; cur = null; continue; }
    if ((m = /^File (.+): only what it may do changed$/.exec(line))) { by[m[1]] = { lines: [], note: 'The text is the same. Only whether it may be run changed.' }; cur = null; continue; }
    if (line.startsWith('… more changes')) { cur = null; continue; }
    if (!cur) continue;
    if ((m = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line))) { cur.lines.push({ gap: true, old: +m[1], now: +m[2] }); cur.old = +m[1]; cur.now = +m[2]; continue; }
    const mark = line[0];
    if (mark === '+') cur.lines.push({ kind: 'add', n: cur.now++, text: line.slice(1) });
    else if (mark === '-') { cur.lines.push({ kind: 'del', n: cur.old++, text: line.slice(1) }); }
    else if (mark === ' ' || line === '') { if (line === '' && !cur.lines.length) continue; cur.lines.push({ kind: '', n: cur.now++, text: line.slice(1) }); cur.old++; }
  }
  return by;
}

function FileChange({ file, part, open }) {
  const lines = part ? part.lines : [];
  while (lines.length && !lines[lines.length - 1].gap && lines[lines.length - 1].kind === '' && lines[lines.length - 1].text === '') lines.pop();
  return (
    <details className="rooms-file" open={open}>
      <summary>
        <span className="rooms-path" title={file.path}><bdi>{file.path}</bdi></span>
        {file.clash ? <Pill tone="asks">Changed in your folder too</Pill> : null}
        <Pill tone={file.kind === 'removed' ? 'stopped' : file.kind === 'added' ? 'working' : ''}>{CHANGE_WORDS[file.kind] || file.kind}</Pill>
        {file.plus ? <span className="rooms-plus">+{file.plus}</span> : null}
        {file.minus ? <span className="rooms-minus">−{file.minus}</span> : null}
      </summary>
      <div className="rooms-diff">
        {part && part.note ? <div className="rooms-note">{part.note}</div> : null}
        {!part ? <div className="rooms-note">This change is in the room, but there were too many to show every one here.</div> : null}
        {lines.map((l, i) => l.gap
          ? (i ? <div key={i} className="rooms-gap">Further down, from line {l.now}</div> : null)
          : <div key={i} className={'rooms-line ' + l.kind}><i>{l.kind === 'del' ? '' : l.n}</i><b>{l.kind === 'add' ? '+' : l.kind === 'del' ? '−' : ''}</b><span>{l.text || ' '}</span></div>)}
      </div>
    </details>
  );
}

function Changes({ room, changes }) {
  const parts = useMemo(() => splitDiff(changes.diff), [changes.diff]);
  const files = changes.files || [];
  if (!files.length) {
    return <Empty title={room.state === 'kept' ? 'Everything here has been kept' : 'No changes yet'}>
      {room.state === 'kept' ? 'Your real folder and this room hold the same files now.' : 'This room’s copy of the project is the same as your real folder.'}
    </Empty>;
  }
  return (
    <Stack gap={2}>
      {(changes.clashes || []).length ? (
        <Banner>
          {many(changes.clashes.length, 'file')} changed in your real folder after this room was made: {changes.clashes.slice(0, 4).join(', ')}{changes.clashes.length > 4 ? ' and more' : ''}. Keep is held back so neither version is lost.
        </Banner>
      ) : null}
      <Row gap={3} wrap><Hint>{many(files.length, 'file')} differ from your real folder.</Hint><span className="rooms-plus">+{changes.added || 0}</span><span className="rooms-minus">−{changes.removed || 0}</span></Row>
      {files.map((f, i) => <FileChange key={f.path} file={f} part={parts[f.path]} open={i < 3 && !f.binary} />)}
    </Stack>
  );
}

/* ── Keep ───────────────────────────────────────────────────────────────────
   The yes is for the changes in the sheet: `seen` says which those were, and
   the office refuses when the room has changed since. */
export const keepRoom = (id, changes) => api.post(`/cos/rooms/${id}/keep`, { seen: changes.seen });

export function KeepSheet({ room, changes, busy, onClose, onKeep, onLook }) {
  const files = changes.files || [], clashes = changes.clashes || [];
  return (
    <Sheet title={files.length ? `Keep ${many(files.length, 'change')} in ${room.name}?` : `Nothing to keep in ${room.name}`} onClose={onClose}
           actions={<>{onLook ? <><Button onClick={onLook}>See what changed</Button><Grow /></> : null}<Button onClick={onClose}>Not yet</Button>
             <Button kind="primary" disabled={busy || !files.length || clashes.length > 0} onClick={onKeep}>Keep {many(files.length, 'file')} in {room.name}</Button></>}>
      {clashes.length
        ? <Banner tone="bad">Nothing can be kept yet. These files changed in your real folder as well: {clashes.join(', ')}. Rewind the room or change your copy, then try again.</Banner>
        : files.length ? <Hint>These files are copied from the room into your real folder. Nothing else in your folder is touched, and the room stays until you throw it away.</Hint>
          : <Hint>This room is the same as your real folder.</Hint>}
      <ul className="rooms-sheet-files">{files.slice(0, 40).map(f => <li key={f.path}><em>{CHANGE_WORDS[f.kind]}</em><span>{f.path}</span></li>)}</ul>
      {files.length > 40 ? <Hint>and {files.length - 40} more.</Hint> : null}
    </Sheet>
  );
}

/* ── one room ─────────────────────────────────────────────────────────────── */
function RoomPage({ id, os, can }) {
  const load = useLoad('/cos/rooms/' + encodeURIComponent(id), { on: 'room.' });
  const [run, busy] = useAction();
  const [tab, setTab] = useState('changes');
  const [ask, setAsk] = useState(null);         // { what: 'keep' | 'throw' | 'rewind' | 'save', point, changes }: what the page showed when Keep was pressed
  const [label, setLabel] = useState('');
  const back = <Button className="rooms-back" kind="ghost" onClick={() => os.open('rooms')}>← All rooms</Button>;
  if (load.error && !load.data) {
    return <Page title="Rooms">{back}<Empty title="That room has gone">It was thrown away, so there is nothing left to show. Your real folder was not touched.</Empty></Page>;
  }
  const d = load.data;
  const room = d && d.room;
  const changes = (d && d.changes) || { files: [], diff: '' };
  const files = changes.files || [];
  const points = room ? room.restore_points : [];
  const act = async (fn, done, leave) => { const out = await run(fn, done); setAsk(null); if (out !== undefined) { if (leave) os.open('rooms'); else load.reload(); } };
  const later = ask && ask.point ? points.length - 1 - points.findIndex(p => p.id === ask.point.id) : 0;
  const kept = room && room.state === 'kept';
  return (
    <Page title={room ? room.name : 'Rooms'} sub={room ? `${room.coworker ? room.coworker + ' is working' : 'A job is working'} on a copy of this project in a room of its own.` : ''}
          actions={room ? <>
            {os.has('watch') ? <Button onClick={() => os.open('watch', room.id)}>Watch</Button> : null}
            <Button kind="danger" onClick={() => setAsk({ what: 'throw' })}>Throw away</Button>
            <Button kind="primary" disabled={!files.length || busy} onClick={() => setAsk({ what: 'keep', changes })}>Keep changes</Button>
          </> : null}>
      {back}
      <Loaded load={load}>
        {room ? (
          <>
            <div className="rooms-head">
              <Avatar name={room.coworker || room.name} size={28} />
              <RoomPill room={room} />
              <Hint>{KIND_WORDS[room.kind]} · made {ago(room.made)} · {sizeWords(room.size)}</Hint>
            </div>
            {room.full ? <Banner tone="bad">This room is full, so nothing more can run in it. Keep what you want, then throw it away.</Banner> : null}
            <div className="rooms-tabs"><Tabs tabs={[['changes', `Changes ${files.length || ''}`.trim()], ['points', `Restore points ${points.length}`], ['about', 'About this room']]} value={tab} onChange={setTab} /></div>
            {tab === 'changes' ? <Changes room={room} changes={changes} /> : null}
            {tab === 'points' ? (
              <Stack gap={3}>
                <Row gap={3} wrap>
                  <Grow><Hint>{can && can.rewind === 'whole'
                    ? 'A restore point holds the whole room: the project, everything installed and every setting. Rewind puts all of it back.'
                    : 'A restore point holds the project and the room’s own files. Rewind puts them back exactly.'}</Hint></Grow>
                  <Button onClick={() => { setLabel(''); setAsk({ what: 'save' }); }}>Save a restore point</Button>
                </Row>
                <Card flat>
                  <div className="rooms-points">
                    {[...points].reverse().map((p, i) => (
                      <div key={p.id} className={'rooms-point' + (i === 0 ? ' now' : '')}>
                        <Grow><div style={{ fontWeight: 600 }}>{p.label}</div><Hint>{when(p.at)}</Hint></Grow>
                        <Button small disabled={busy} onClick={() => setAsk({ what: 'rewind', point: p })}>Rewind to here</Button>
                      </div>
                    ))}
                  </div>
                </Card>
              </Stack>
            ) : null}
            {tab === 'about' ? (
              <div className="rooms-two">
                <Stack gap={3}>
                  {can && can.kind ? <KindCard can={can} /> : null}
                  <Card flat>
                    <Stack gap={2}>
                      <Label>Left out on purpose</Label>
                      {(d.left_out || []).length
                        ? <><Hint>These files hold passwords or keys, so they were not copied into the room:</Hint>
                            <ul className="rooms-sites">{d.left_out.slice(0, 12).map(f => <li key={f}>{f}</li>)}</ul></>
                        : <Hint>Nothing in this project looked like a password or a key, so the whole project was copied in.</Hint>}
                    </Stack>
                  </Card>
                </Stack>
                <Stack gap={3}>
                  <Card flat>
                    <Stack gap={2}>
                      <Label>Right now</Label>
                      <Hint>{d.programs ? many(d.programs, 'program') + ' running in this room.' : 'Nothing is running in this room.'}</Hint>
                      {room.state === 'ready' && !room.paused ? <Button small disabled={busy} onClick={() => act(() => api.post(`/cos/rooms/${room.id}/sleep`), 'The room is asleep')}>Put it to sleep</Button> : null}
                      {room.state === 'asleep' ? <Hint>It is asleep and uses no memory. It wakes by itself when a coworker needs it.</Hint> : null}
                    </Stack>
                  </Card>
                  {d.reached ? <Card flat>
                    <Stack gap={2}>
                      <Label>Web sites it opened</Label>
                      {(d.reached || []).length ? <ul className="rooms-sites">{d.reached.slice(0, 10).map(s => <li key={s}>{s}</li>)}</ul> : <Hint>None so far.</Hint>}
                      {(d.refused || []).length ? <><Label>Turned away</Label><ul className="rooms-sites">{d.refused.slice(0, 10).map(s => <li key={s}>{s}</li>)}</ul></> : null}
                    </Stack>
                  </Card> : null}
                </Stack>
              </div>
            ) : null}
          </>
        ) : null}
      </Loaded>

      {ask && ask.what === 'keep' && room ? (
        <KeepSheet room={room} changes={ask.changes} busy={busy} onClose={() => setAsk(null)}
                   onKeep={() => act(() => keepRoom(room.id, ask.changes), 'Kept in your real folder')} />
      ) : null}
      {ask && ask.what === 'throw' && room ? (
        <Sheet title="Throw this room away?" onClose={() => setAsk(null)}
               actions={<><Button onClick={() => setAsk(null)}>Keep the room</Button>
                 <Button kind="danger" disabled={busy} onClick={() => act(() => api.post(`/cos/rooms/${room.id}/throw-away`), 'Room thrown away', true)}>Throw this room away</Button></>}>
          {files.length && !kept
            ? <Banner>{many(files.length, 'changed file')} in this room {files.length === 1 ? 'has' : 'have'} not been kept. Throwing the room away loses {files.length === 1 ? 'it' : 'them'} for good.</Banner>
            : null}
          <Hint>Everything in the room goes: its copy of the project, {many(points.length, 'restore point')} and anything installed in it. Your real folder is not touched. This cannot be undone.</Hint>
        </Sheet>
      ) : null}
      {ask && ask.what === 'rewind' && room ? (
        <Sheet title={`Go back to “${ask.point.label}”?`} onClose={() => setAsk(null)}
               actions={<><Button onClick={() => setAsk(null)}>Stay here</Button>
                 <Button kind="primary" disabled={busy} onClick={() => act(() => api.post(`/cos/rooms/${room.id}/rewind`, { point: ask.point.id }), 'The room went back')}>Rewind the room</Button></>}>
          <Hint>The room becomes exactly what it was at {clock(ask.point.at)}, {ago(ask.point.at)}. Everything it did since then is undone{later > 0 ? `, and the ${many(later, 'later restore point')} ${later === 1 ? 'goes' : 'go'} with it` : ''}. Anything still running in the room is stopped. Your real folder is not touched.</Hint>
        </Sheet>
      ) : null}
      {ask && ask.what === 'save' && room ? (
        <Sheet title="Save a restore point" onClose={() => setAsk(null)}
               actions={<><Button onClick={() => setAsk(null)}>Not now</Button>
                 <Button kind="primary" disabled={busy} onClick={() => act(() => api.post(`/cos/rooms/${room.id}/save`, { label: label.trim() || 'Saved by you' }), 'Restore point saved')}>Save it</Button></>}>
          <Field label="What should it be called?" hint="A few words, so you know later what the room looked like here.">
            <Input autoFocus value={label} maxLength={60} placeholder="Before the redesign" onChange={e => setLabel(e.target.value)} />
          </Field>
        </Sheet>
      ) : null}
    </Page>
  );
}

/* The one folder every room sees. Coworkers hand each other files there. */
function SharedFolder({ shared }) {
  if (!shared) return null;
  const files = shared.files || [];
  return (
    <Card flat className="rooms-shared">
      <Stack gap={2}>
        <Row gap={2}><Grow><Label>Shared folder</Label></Grow>
          <Hint>{shared.count ? `${many(shared.count, 'file')} · ${sizeWords(shared.size)}` : 'Empty'}</Hint></Row>
        <Hint>Every room can see this folder. Coworkers pass files to each other here. It stays inside the office: keeping a file in your real folders still asks you.</Hint>
        {files.slice(0, 6).map(f => (
          <Row key={f.name} gap={2}><Grow><span className="rooms-shared-name">{f.name}</span></Grow><Hint>{sizeWords(f.size)} · {ago(f.at)}</Hint></Row>
        ))}
        {shared.count > 6 ? <Hint>and {shared.count - 6} more.</Hint> : null}
      </Stack>
    </Card>
  );
}

/* ── the app ──────────────────────────────────────────────────────────────── */
const FILTERS = ['all', 'changed', 'asleep'];

function RoomsApp({ params, os }) {
  const has = os.has('rooms');
  const load = useLoad(has ? '/cos/rooms' : '', { on: 'room.' });
  const place = String(params || '');
  const [picked, setPicked] = useState('');
  const show = picked || (FILTERS.includes(place) ? place : 'all');
  if (!has) {
    return <Page title="Rooms"><Empty title="Rooms are not running in this office">Without them a coworker works straight in your project folder, with nothing to rewind. Start the office again, and if this stays, look at Computer for what is missing.</Empty></Page>;
  }
  if (place && !FILTERS.includes(place)) return <RoomPage id={place} os={os} can={load.data && load.data.can} />;
  return (
    <Page title="Rooms" sub="Every job gets a computer of its own. Nothing leaves a room until you press Keep.">
      <Loaded load={load}>{load.data ? <><SharedFolder shared={load.data.shared} /><RoomList data={load.data} os={os} show={show} setShow={setPicked} reload={load.reload} /></> : null}</Loaded>
    </Page>
  );
}

function RoomsSummary({ os }) {
  const load = useLoad(os.has('rooms') ? '/cos/rooms' : '', { on: 'room.' });
  if (!os.has('rooms')) return <Hint>Rooms are not running in this office.</Hint>;
  const rooms = (load.data && load.data.rooms) || [];
  if (!load.data) return <Hint>Opening…</Hint>;
  if (!rooms.length) return <Hint>No rooms yet. One is made when a coworker starts a job.</Hint>;
  const busy = rooms.filter(r => r.state === 'working').length;
  const waiting = rooms.filter(r => r.changes && r.changes.files > 0 && r.state !== 'kept');
  return (
    <Stack gap={2}>
      <div style={{ fontWeight: 650, fontSize: 'var(--t-lg)' }}>{many(rooms.length, 'room')}{busy ? `, ${busy} at work` : ''}</div>
      {waiting.slice(0, 2).map(r => <Row key={r.id} gap={2}><Avatar name={r.coworker || r.name} size={22} /><Grow><Hint>{r.name}: {many(r.changes.files, 'changed file')} to keep or throw away</Hint></Grow></Row>)}
      {!waiting.length ? <Hint>Nothing is waiting to be kept.</Hint> : null}
    </Stack>
  );
}

registerApp({
  id: 'rooms', name: 'Rooms', icon: RoomsIcon, order: 20, component: RoomsApp, summary: RoomsSummary,
  commands: (os) => [
    { id: 'rooms.all', title: 'Show every room', hint: 'Each job’s own computer', run: () => os.open('rooms') },
    { id: 'rooms.changed', title: 'Show rooms with changes to keep', hint: 'What coworkers changed and you have not kept yet', run: () => os.open('rooms', 'changed') },
    { id: 'rooms.asleep', title: 'Show rooms that are asleep', hint: 'Quiet rooms that wake when needed', run: () => os.open('rooms', 'asleep') },
  ],
  badge: () => 0,
});
