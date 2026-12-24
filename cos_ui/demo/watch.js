/* Preview answers for the watch piece: the same shapes as cos/watch.py, with
   coworkers that keep working while you look. See demo/index.js for the shape.

   Besides the routes, the Watch app takes two things from here in the preview,
   because there is no office to stream them: `demoFeed` (the lines of every
   room's feed as they "happen") and `paintDemoScreen` (a picture of a room's
   desktop, drawn fresh for every frame). */
import { demoEmit } from './index.js';

const T0 = Date.now();
const MIN = 60000;

const rooms = [
  { id: 'room_pricing', name: 'Pricing page', coworker: 'Mara', project: 'Website', job: 'job_pricing', title: 'Rebuild the pricing page', state: 'working', screen: true, scene: 'browser' },
  { id: 'room_cycles', name: 'Cycles for 4 apps', coworker: 'Otto', project: 'ckBAT Pulse', job: 'job_cycles', title: 'Top up the apps that are running low', state: 'working', screen: true, scene: 'terminal' },
  { id: 'room_weekly', name: 'Weekly note', coworker: 'Vera', project: 'Weekly note', job: 'job_weekly', title: 'Write this week’s note', state: 'working', screen: false },
  { id: 'room_tests', name: 'Tests for Mara’s changes', coworker: 'Kai', project: 'Website', job: 'job_tests', title: 'Run every test on the new pricing page', state: 'working', screen: false },
];

/* What each coworker does, over and over. [kind, text] */
const SCRIPTS = {
  room_pricing: [
    ['said', 'The three plans are in. Checking how the page looks on a phone.'],
    ['command', 'npm run dev'],
    ['output', '  VITE v5.4  ready in 412 ms'],
    ['output', '  ➜  Local:   http://localhost:5173/'],
    ['file', 'Changed pricing.html'],
    ['file', 'Changed pricing.css'],
    ['command', 'npm test -- pricing'],
    ['output', ' ✓ shows three plans (41 ms)'],
    ['output', ' ✓ yearly price is twelve times monthly, less two months (9 ms)'],
    ['output', ' ✓ the middle plan is the one that stands out (12 ms)'],
    ['output', 'Tests: 14 passed, 14 total'],
    ['said', 'All 14 tests pass. The sign-in page of the picture library wants a person, so I am waiting there.'],
    ['file', 'Added pictures/plan-team.webp'],
    ['command', 'git diff --stat'],
    ['output', ' 6 files changed, 212 insertions(+), 38 deletions(-)'],
  ],
  room_cycles: [
    ['command', 'dfx canister status pulse_frontend --network ic'],
    ['output', 'Status: Running'],
    ['output', 'Balance: 1_204_556_113_882 Cycles'],
    ['output', 'Idle cycles burned per day: 38_114_207 Cycles'],
    ['said', 'The front end has enough for about three months. The index is the one running low.'],
    ['command', 'dfx canister status pulse_index --network ic'],
    ['output', 'Status: Running'],
    ['output', 'Balance: 212_870_004_113 Cycles'],
    ['output', 'Freezing threshold: 2_592_000'],
    ['said', 'Two weeks left on the index. I will ask before I spend anything.'],
    ['asks', 'Waiting for your yes: Swap 5 ICP for ckUSDC'],
    ['command', 'dfx canister status pulse_archive --network ic'],
    ['output', 'Status: Running'],
    ['output', 'Balance: 3_870_112_004_551 Cycles'],
  ],
  room_weekly: [
    ['command', 'ls notes/this-week'],
    ['output', 'monday.md  tuesday.md  wednesday.md  thursday.md'],
    ['file', 'Read notes/this-week/monday.md'],
    ['file', 'Read notes/this-week/thursday.md'],
    ['said', 'Four days of notes. The thread through them is the new pricing page and the cycles top-up.'],
    ['file', 'Wrote weekly/draft.md'],
    ['command', 'wc -w weekly/draft.md'],
    ['output', '  614 weekly/draft.md'],
    ['said', 'A little long. Cutting the part about the old layout.'],
    ['file', 'Changed weekly/draft.md'],
    ['command', 'wc -w weekly/draft.md'],
    ['output', '  488 weekly/draft.md'],
  ],
  room_tests: [
    ['command', 'npm test'],
    ['output', ' PASS  tests/pricing.test.js (14 tests)'],
    ['output', ' PASS  tests/checkout.test.js (22 tests)'],
    ['output', ' FAIL  tests/footer.test.js'],
    ['output', '   ● footer › links to the pricing page'],
    ['output', '     Expected "/pricing" but the link goes to "/plans"'],
    ['said', 'One test fails: the footer still links to the old address. Telling Mara.'],
    ['file', 'Read footer.html'],
    ['command', 'npm test -- footer'],
    ['output', ' PASS  tests/footer.test.js (6 tests)'],
    ['said', 'Mara fixed the link. Everything passes: 42 tests.'],
  ],
};

const driving = {};                 // room -> { viewer, by, since }
const typed = {};                   // room -> what the person typed while driving, shown on the pretend screen
const feeds = {};
const at = {};
const listeners = new Set();
let n = 0, timer = 0;

function push(room, kind, text, coworker, when) {
  const line = { id: String(++n).padStart(20, '0'), at: when || Date.now(), room, kind, text, coworker: coworker || '' };
  (feeds[room] = feeds[room] || []).push(line);
  if (feeds[room].length > 400) feeds[room].shift();
  listeners.forEach(fn => fn(line));
  return line;
}
const roomOf = (id) => rooms.find(r => r.id === id);

/* A little history, so nothing opens empty. */
for (const r of rooms) {
  at[r.id] = 0;
  push(r.id, 'note', `${r.coworker} started: ${r.title}`, r.coworker, T0 - 9 * MIN);
  const lines = SCRIPTS[r.id];
  const start = 5 + rooms.indexOf(r);
  for (let i = 0; i < start; i++) { push(r.id, lines[i][0], lines[i][1], r.coworker, T0 - (start - i) * 20000); }
  at[r.id] = start;
}

function tick() {
  const r = rooms[Math.floor(Math.random() * rooms.length)];
  if (driving[r.id]) return;          // a paused coworker does nothing
  const lines = SCRIPTS[r.id];
  const [kind, text] = lines[at[r.id] % lines.length];
  at[r.id] += 1;
  push(r.id, kind, text, r.coworker);
}

/* Every new line in every room. Returns a function that stops it. */
export function demoFeed(onLine) {
  listeners.add(onLine);
  if (!timer) timer = setInterval(tick, 900);
  return () => { listeners.delete(onLine); if (!listeners.size) { clearInterval(timer); timer = 0; } };
}

/* What the person does to a pretend screen while driving it. */
export function demoInput(room, key) {
  if (!driving[room]) return;
  const now = typed[room] || '';
  typed[room] = key === 'Backspace' ? now.slice(0, -1) : key === 'Enter' ? now + '\n' : key.length === 1 ? (now + key).slice(-160) : now;
}

/* ---- a picture of a room's desktop -------------------------------------------------
   These colours are the picture of another computer, not part of HQ's own look. */
const C = { desk: '#2b3440', bar: '#1c232c', win: '#ffffff', ink: '#1d1b18', soft: '#6b7280', line: '#e5e7eb', term: '#10151c',
            green: '#4fd19c', amber: '#f2b24a', accent: '#d9481f', blue: '#3b82f6', pale: '#f3f4f6' };

function roundRect(g, x, y, w, h, r) {
  g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
}
function windowAt(g, x, y, w, h, title, dark) {
  g.save(); g.shadowColor = 'rgba(0,0,0,.35)'; g.shadowBlur = 24; g.shadowOffsetY = 8;
  roundRect(g, x, y, w, h, 10); g.fillStyle = dark ? C.term : C.win; g.fill(); g.restore();
  roundRect(g, x, y, w, 30, 10); g.fillStyle = dark ? '#0b0f14' : C.pale; g.fill();
  g.fillRect(x, y + 20, w, 10);
  ['#ff5f57', '#febc2e', '#28c840'].forEach((c, i) => { g.fillStyle = c; g.beginPath(); g.arc(x + 16 + i * 16, y + 15, 5, 0, 7); g.fill(); });
  g.fillStyle = dark ? '#9aa4b2' : C.soft; g.font = '600 12px system-ui, sans-serif'; g.textAlign = 'center';
  g.fillText(title, x + w / 2, y + 19); g.textAlign = 'left';
}
function pointer(g, x, y) {
  g.save(); g.translate(x, y); g.beginPath(); g.moveTo(0, 0); g.lineTo(0, 17); g.lineTo(4.5, 13); g.lineTo(8, 20); g.lineTo(10.5, 19); g.lineTo(7, 12.5); g.lineTo(12.5, 12.5); g.closePath();
  g.fillStyle = '#fff'; g.strokeStyle = '#000'; g.lineWidth = 1.2; g.fill(); g.stroke(); g.restore();
}

/* Draw room `id` as it looks `t` milliseconds in, on a 960 by 600 picture. */
export function paintDemoScreen(g, id, t) {
  const room = roomOf(id) || rooms[0];
  const W = 960, H = 600;
  g.fillStyle = C.desk; g.fillRect(0, 0, W, H);
  g.fillStyle = C.bar; g.fillRect(0, 0, W, 26);
  g.fillStyle = '#c8d0da'; g.font = '600 12px system-ui, sans-serif'; g.fillText('Cafreso Linux', 12, 17);
  g.textAlign = 'right'; g.fillText(room.coworker + '’s room', W - 12, 17); g.textAlign = 'left';
  const mine = typed[id] || '';
  if (room.scene === 'terminal') {
    windowAt(g, 60, 56, 840, 500, 'Terminal', true);
    const lines = (feeds[id] || []).filter(l => l.kind === 'command' || l.kind === 'output').slice(-17);
    g.font = '14px ui-monospace, Menlo, Consolas, monospace';
    lines.forEach((l, i) => {
      g.fillStyle = l.kind === 'command' ? C.green : '#c8d0da';
      g.fillText((l.kind === 'command' ? '$ ' : '  ') + l.text.slice(0, 92), 80, 112 + i * 24);
    });
    const y = 112 + lines.length * 24;
    g.fillStyle = C.green; g.fillText('$ ' + mine.split('\n').pop(), 80, y);
    if (Math.floor(t / 500) % 2 === 0) g.fillRect(80 + g.measureText('$ ' + mine.split('\n').pop()).width + 2, y - 13, 8, 16);
    return;
  }
  windowAt(g, 40, 46, 880, 520, 'Pricing · Website', false);
  roundRect(g, 150, 84, 660, 26, 13); g.fillStyle = C.pale; g.fill();
  g.fillStyle = C.soft; g.font = '13px system-ui, sans-serif'; g.fillText('localhost:5173/pricing', 168, 102);
  g.fillStyle = C.ink; g.font = '700 30px system-ui, sans-serif'; g.textAlign = 'center'; g.fillText('Simple pricing', 480, 164);
  g.fillStyle = C.soft; g.font = '15px system-ui, sans-serif'; g.fillText('Start free. Pay when your team grows.', 480, 190);
  const yearly = Math.floor(t / 5200) % 2 === 1;
  roundRect(g, 400, 206, 160, 30, 15); g.fillStyle = C.pale; g.fill();
  roundRect(g, yearly ? 480 : 402, 208, 78, 26, 13); g.fillStyle = C.win; g.fill(); g.strokeStyle = C.line; g.stroke();
  g.fillStyle = C.ink; g.font = '600 12px system-ui, sans-serif'; g.fillText('Monthly', 441, 225); g.fillText('Yearly', 519, 225);
  const hot = Math.floor(t / 2600) % 3;
  [['Solo', yearly ? '$0' : '$0', 'One person'], ['Team', yearly ? '$190' : '$19', 'Up to ten'], ['Studio', yearly ? '$490' : '$49', 'Everyone']].forEach(([name, price, who], i) => {
    const x = 120 + i * 250, y = 258, on = i === 1;
    roundRect(g, x, y, 220, 250, 12); g.fillStyle = on ? '#fff7f3' : C.win; g.fill();
    g.lineWidth = i === hot ? 3 : 1; g.strokeStyle = i === hot ? C.blue : on ? C.accent : C.line; g.stroke(); g.lineWidth = 1;
    g.fillStyle = C.soft; g.font = '600 14px system-ui, sans-serif'; g.fillText(name, x + 110, y + 36);
    g.fillStyle = C.ink; g.font = '700 34px system-ui, sans-serif'; g.fillText(price, x + 110, y + 86);
    g.fillStyle = C.soft; g.font = '13px system-ui, sans-serif'; g.fillText(yearly ? 'a year' : 'a month', x + 110, y + 108); g.fillText(who, x + 110, y + 140);
    roundRect(g, x + 30, y + 190, 160, 36, 8); g.fillStyle = on ? C.accent : C.pale; g.fill();
    g.fillStyle = on ? '#fff' : C.ink; g.font = '600 14px system-ui, sans-serif'; g.fillText('Choose ' + name, x + 110, y + 213);
  });
  g.textAlign = 'left';
  if (mine) {
    roundRect(g, 150, 524, 660, 30, 6); g.fillStyle = '#fffbe6'; g.fill(); g.strokeStyle = C.amber; g.stroke();
    g.fillStyle = C.ink; g.font = '14px ui-monospace, Menlo, monospace'; g.fillText(mine.replace(/\n/g, ' ⏎ ').slice(-70), 162, 544);
  }
  const a = t / 1700;
  pointer(g, 230 + hot * 250 + Math.sin(a * 2.1) * 18, 470 + Math.cos(a * 1.7) * 10);
}

/* ---- the routes ----------------------------------------------------------------------- */
const recordings = [
  { id: 'rec_0000000000a1', room: 'room_pricing', room_name: 'Pricing page', coworker: 'Mara', project: 'Website', job: 'job_switch', title: 'Add the yearly price switch', kind: 'video', why: 'job', at: T0 - 190 * MIN, seconds: 30, size: 1480000, type: 'video/mp4' },
  { id: 'rec_0000000000a2', room: 'room_weekly', room_name: 'Weekly note', coworker: 'Vera', project: 'Weekly note', job: 'job_weekly_last', title: 'Write last week’s note', kind: 'replay', why: 'job', at: T0 - 26 * 60 * MIN, seconds: 312, size: 2200, lines: 12, type: '' },
  { id: 'rec_0000000000a3', room: 'room_cycles', room_name: 'Cycles for 4 apps', coworker: 'Otto', project: 'ckBAT Pulse', job: 'job_check', title: 'Check the cycles of every app', kind: 'video', why: 'job', at: T0 - 50 * MIN, seconds: 24, size: 910000, type: 'video/mp4' },
];

function entry(r, viewer) {
  const d = driving[r.id];
  return { id: r.id, name: r.name, coworker: r.coworker, project: r.project, job: r.job, title: r.title,
           state: d ? 'paused' : r.state, screen: r.screen, mode: d && d.viewer === viewer ? 'driving' : 'watching',
           by: d ? d.by : '', since: d ? d.since : 0, paused: !!d, away: false, elsewhere: !!d && d.viewer !== viewer,
           last: (feeds[r.id] || []).slice(-8).map(l => ({ id: l.id, kind: l.kind, text: l.text, at: l.at })),
           recordings: recordings.filter(x => x.room === r.id).length };
}
function one(id, viewer) {
  const r = roomOf(id);
  if (!r) return { ok: false, error: 'That room has gone.' };
  const e = entry(r, viewer);
  return { screen: e.screen, mode: e.mode, by: e.by, text: (feeds[id] || []).slice(-300), room: e,
           recordings: recordings.filter(x => x.room === id), can_record: true };
}

export default {
  routes: {
    'GET /cos/watch': ({ query }) => {
      const list = rooms.map(r => entry(r, query.viewer)).sort((a, b) => Number(b.paused) - Number(a.paused));
      return { rooms: list, paused: list.filter(r => r.paused).map(r => ({ room: r.id, name: r.name, coworker: r.coworker, by: r.by, since: r.since, away: r.away })),
               recordings, can_record: true, has_rooms: true };
    },
    'GET /cos/watch/recordings': ({ query }) => ({ recordings: recordings.filter(r => !query.room || r.room === query.room) }),
    'GET /cos/watch/recordings/<id>': ({ params }) => {
      const rec = recordings.find(r => r.id === params.id);
      if (!rec) return { ok: false, error: 'That recording has gone.' };
      const lines = rec.kind === 'replay' ? SCRIPTS[rec.room].map(([kind, text], i) => ({ at: rec.at + i * 9000, kind, text, coworker: rec.coworker })) : undefined;
      return { recording: rec, lines };
    },
    'DELETE /cos/watch/recordings/<id>': ({ params }) => {
      const i = recordings.findIndex(r => r.id === params.id);
      if (i >= 0) recordings.splice(i, 1);
      return {};
    },
    'GET /cos/watch/<room>': ({ params, query }) => one(params.room, query.viewer),
    'POST /cos/watch/<room>/take-over': ({ params, body }) => {
      const r = roomOf(params.room);
      if (!r) return { ok: false, error: 'That room has gone.' };
      if (driving[r.id] && driving[r.id].viewer !== body.viewer) return { ok: false, error: 'You are already driving this room in another window. Hand it back there first.' };
      driving[r.id] = { viewer: body.viewer, by: body.by || 'You', since: Date.now() };
      typed[r.id] = '';
      push(r.id, 'you', `You took over. ${r.coworker} is paused until you hand the room back.`);
      demoEmit({ kind: 'watch.took_over', text: `You took over ${r.coworker}’s room. ${r.coworker} is paused until you hand it back.`, coworker: r.coworker, job: r.job, room: r.id, data: { by: 'You' } });
      return one(r.id, body.viewer);
    },
    'POST /cos/watch/<room>/hand-back': ({ params, body }) => {
      const r = roomOf(params.room);
      if (!r || !driving[r.id]) return { ok: false, error: 'Nobody is driving that room.' };
      delete driving[r.id];
      const note = String(body.note || '').trim();
      push(r.id, 'you', `You handed the room back. ${r.coworker} carries on.${note ? ` You said: “${note}”` : ''}`);
      demoEmit({ kind: 'watch.handed_back', text: `You handed ${r.coworker}’s room back.${note ? ` You said: “${note}”` : ''}`, coworker: r.coworker, job: r.job, room: r.id, data: { note } });
      if (note) setTimeout(() => push(r.id, 'said', `Thank you. Carrying on from where you left it.`, r.coworker), 1200);
      return one(r.id, body.viewer);
    },
    'POST /cos/watch/<room>/run': ({ params, body }) => {
      const r = roomOf(params.room);
      if (!r || !driving[r.id] || driving[r.id].viewer !== body.viewer) return { ok: false, error: 'Take over first. While you are watching, nothing you type reaches the room.' };
      push(r.id, 'command', String(body.command || ''), 'You');
      setTimeout(() => push(r.id, 'output', 'Done. (In the preview, commands are not really run.)', 'You'), 500);
      return {};
    },
    'POST /cos/watch/<room>/record': ({ params }) => {
      const r = roomOf(params.room);
      if (!r) return { ok: false, error: 'That room has gone.' };
      setTimeout(() => {
        const rec = { id: 'rec_' + Math.random().toString(16).slice(2, 14).padEnd(12, '0'), room: r.id, room_name: r.name, coworker: r.coworker, project: r.project, job: r.job,
                      title: r.title, kind: r.screen ? 'video' : 'replay', why: 'clip', at: Date.now(), seconds: r.screen ? 20 : 60, size: 800000, lines: 12, type: r.screen ? 'video/mp4' : '' };
        recordings.unshift(rec);
        demoEmit({ kind: 'watch.recorded', text: `A recording of ${r.coworker}’s room is ready.`, coworker: r.coworker, job: r.job, room: r.id, data: { recording: rec.id, seconds: rec.seconds } });
      }, 2500);
      return { seconds: r.screen ? 20 : 0 };
    },
  },
  events: [
    { kind: 'watch.recorded', text: 'A recording of Otto’s room is ready.', coworker: 'Otto', job: 'job_check', room: 'room_cycles', at: T0 - 50 * MIN, data: { recording: 'rec_0000000000a3', seconds: 24 } },
  ],
};
