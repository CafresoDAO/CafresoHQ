/* Preview answers for the rooms piece: the same shapes cos/rooms.py gives,
   with state that changes when buttons are pressed. See demo/index.js. */
import { demoEmit } from './index.js';

const MIN = 60000;
const now = Date.now();
const whose = (r) => r.coworker ? `${r.coworker}'s room for ${r.name}` : `The room for ${r.name}`;

const text = (path, kind, lines) => {
  const body = lines.join('\n');
  return { path, kind, binary: false, clash: false, plus: lines.filter(l => l[0] === '+').length, minus: lines.filter(l => l[0] === '-').length,
           diff: `--- before/${path}\n+++ after/${path}\n${body}\n` };
};
const picture = (path, kind, sizes) => ({ path, kind, binary: true, clash: false, plus: 0, minus: 0, diff: `Binary file ${path} ${kind} (${sizes})\n` });

const pricing = [
  text('pricing.html', 'changed', [
    '@@ -12,9 +12,12 @@',
    ' <section class="plans">',
    '   <h1>Simple prices</h1>',
    '-  <p class="lead">Pick a plan. Cancel any time.</p>',
    '+  <p class="lead">One price for the whole team. Cancel any time.</p>',
    '+  <div class="switch" role="tablist">',
    '+    <button role="tab" aria-selected="true">Pay monthly</button>',
    '+    <button role="tab">Pay yearly, two months free</button>',
    '+  </div>',
    '   <div class="plan">',
    '     <h2>Starter</h2>',
    '-    <p class="price">$12</p>',
    '+    <p class="price" data-yearly="$120">$12</p>',
    '   </div>',
    '@@ -40,4 +43,5 @@',
    '     <a class="button" href="/signup">Start free</a>',
    '+    <p class="small">No card needed for the first 14 days.</p>',
    '   </div>',
    ' </section>',
  ]),
  text('pricing.css', 'changed', [
    '@@ -3,6 +3,14 @@',
    ' .plans { display: grid; gap: 24px; }',
    '-.plan { padding: 16px; }',
    '+.plan { padding: 24px; border-radius: 14px; }',
    '+.switch { display: inline-flex; gap: 4px; padding: 4px; border-radius: 999px; }',
    '+.switch [aria-selected="true"] { background: #1d1b18; color: #fff; }',
    '+@media (max-width: 600px) {',
    '+  .plans { grid-template-columns: 1fr; }',
    '+}',
    ' .price { font-size: 40px; }',
  ]),
  text('src/yearly.js', 'added', [
    '@@ -0,0 +1,7 @@',
    '+// Swap every price between monthly and yearly.',
    '+export function showYearly(on) {',
    '+  for (const el of document.querySelectorAll("[data-yearly]")) {',
    '+    el.dataset.monthly = el.dataset.monthly || el.textContent;',
    '+    el.textContent = on ? el.dataset.yearly : el.dataset.monthly;',
    '+  }',
    '+}',
  ]),
  picture('img/team-plan.png', 'added', '184 KB'),
  picture('img/hero.png', 'changed', '412 KB → 96 KB'),
  text('old/pricing-2023.html', 'removed', ['@@ -1,3 +0,0 @@', '-<h1>Prices</h1>', '-<p>Starter $9, Team $29.</p>', '-<p>Ask us about yearly plans.</p>']),
];

const pulse = [
  text('src/pulse_backend/main.mo', 'changed', [
    '@@ -31,7 +31,10 @@',
    '   public query func latest() : async Reading {',
    '-    readings[readings.size() - 1]',
    '+    switch (readings.size()) {',
    '+      case 0 { emptyReading };',
    '+      case n { readings[n - 1] };',
    '+    }',
    '   };',
  ]),
  { ...text('dfx.json', 'changed', ['@@ -4,3 +4,4 @@', '     "pulse_backend": {', '+      "optimize": "cycles",', '       "main": "src/pulse_backend/main.mo",']), clash: true },
  text('test/latest.test.mo', 'added', ['@@ -0,0 +1,4 @@', '+// A fresh app has no readings yet, and must not trap.', '+let app = await Pulse.Pulse();', '+let r = await app.latest();', '+assert r.count == 0;']),
];

const note = [
  text('2026-week-52.md', 'added', [
    '@@ -0,0 +1,9 @@',
    '+# Week 52',
    '+',
    '+## What changed for members',
    '+- Pay yearly and get two months free.',
    '+- ckBAT Pulse no longer stops when it has no readings.',
    '+',
    '+## Coming next',
    '+- A phone-sized Rooms page.',
    '+- Fewer questions when a coworker installs something in its own room.',
  ]),
];

const room = (id, name, coworker, state, files, extra) => ({
  id, name, job: 'job_' + id.slice(5), coworker, state, kind: 'container', project: '/home/you/Projects/' + name,
  made: now - 95 * MIN, used: now - 2 * MIN, size: 180 << 20, paused: false, full: false, screen: false, left_out: 0,
  restore_points: [{ id: id + '_p0', at: now - 95 * MIN, label: 'When the room was made' }],
  _files: files, _left: [], _programs: 0, _reached: [], _refused: [], ...extra,
});

const rooms = [
  room('room_pricing', 'Website', 'Mara', 'working', pricing, {
    made: now - 74 * MIN, used: now - 20000, size: 412 << 20, screen: true, left_out: 2, _programs: 6,
    _left: ['.env', '.env.production'], _reached: ['registry.npmjs.org', 'fonts.googleapis.com', 'github.com'], _refused: ['this computer’s own address'],
    restore_points: [{ id: 'pp0', at: now - 74 * MIN, label: 'When the room was made' }, { id: 'pp1', at: now - 61 * MIN, label: 'Before installing the build tools' },
                     { id: 'pp2', at: now - 38 * MIN, label: 'Yearly switch works' }, { id: 'pp3', at: now - 9 * MIN, label: 'Tests pass' }] }),
  room('room_pulse', 'ckBAT Pulse', 'Otto', 'ready', pulse, {
    made: now - 190 * MIN, used: now - 14 * MIN, size: 1340 << 20, _programs: 2, _reached: ['icp0.io', 'github.com', 'crates.io'],
    restore_points: [{ id: 'cp0', at: now - 190 * MIN, label: 'When the room was made' }, { id: 'cp1', at: now - 150 * MIN, label: 'Local copy of the Internet Computer running' },
                     { id: 'cp2', at: now - 22 * MIN, label: 'Fix for the empty app' }] }),
  room('room_note', 'Weekly note', 'Vera', 'asleep', note, {
    made: now - 26 * 60 * MIN, used: now - 5 * 60 * MIN, size: 6 << 20,
    restore_points: [{ id: 'np0', at: now - 26 * 60 * MIN, label: 'When the room was made' }, { id: 'np1', at: now - 5 * 60 * MIN, label: 'First draft' }] }),
  room('room_review', 'Website', 'Kai', 'ready', [], {
    made: now - 31 * MIN, used: now - 6 * MIN, size: 205 << 20, left_out: 2, _left: ['.env', '.env.production'], _programs: 1, _reached: ['registry.npmjs.org'] }),
];
const shared = { count: 3, size: 412000, files: [
  { name: 'pricing-copy.md', size: 6200, at: now - 12 * MIN },
  { name: 'pulse/price-feed-notes.md', size: 3800, at: now - 41 * MIN },
  { name: 'logo-options.png', size: 402000, at: now - 3 * 60 * MIN },
] };
const gone = [
  { id: 'room_gone1', name: 'Website', coworker: 'Mara', job: 'job_footer', state: 'thrown_away', kind: 'container', project: '/home/you/Projects/Website', made: now - 3 * 24 * 60 * MIN, at: now - 28 * 60 * MIN, kept: true, why: '' },
  { id: 'room_gone2', name: 'ckBAT Pulse', coworker: 'Kai', job: 'job_try', state: 'thrown_away', kind: 'container', project: '/home/you/Projects/ckBAT Pulse', made: now - 2 * 24 * 60 * MIN, at: now - 47 * 60 * MIN, kept: false, why: '' },
];
const can = {
  kind: 'container', commands: true, root: true, rewind: 'whole', screens: true, max: 8,
  why: 'Every room on this computer is a separate Cafreso Linux computer of its own. A coworker has the run of its room and can install whatever a job needs; none of it touches your real computer.',
  network: 'A room can open public web sites. It cannot reach the office, this computer or anything else on your network.',
  limits: 'Each room may use up to 4 GB of memory, run 512 programs at once and fill 10 GB of disk.',
};

const counts = (r) => ({ files: r._files.length, added: r._files.reduce((a, f) => a + f.plus, 0), removed: r._files.reduce((a, f) => a + f.minus, 0),
                         clashes: r._files.filter(f => f.clash).length });
const shown = (r) => { const out = { ...r, changes: counts(r) }; Object.keys(out).filter(k => k[0] === '_').forEach(k => delete out[k]); return out; };
const need = (id) => rooms.find(r => r.id === id);
const missing = { ok: false, error: 'That room has gone.' };
const said = (kind, r, words, data) => demoEmit({ kind, text: words, coworker: r.coworker, job: r.job, room: r.id, data: data || {} });

export default {
  routes: {
    'GET /cos/rooms': () => ({ rooms: rooms.map(shown), can: { ...can, have: rooms.length }, gone, shared }),
    'GET /cos/rooms/<id>': ({ params }) => {
      const r = need(params.id);
      if (!r) return missing;
      const c = counts(r);
      return { room: shown(r), left_out: r._left, programs: r.state === 'asleep' ? 0 : r._programs, reached: r._reached, refused: r._refused,
               changes: { files: r._files.map(({ diff, ...f }) => f), diff: r._files.map(f => f.diff).join(''), added: c.added, removed: c.removed,
                          clashes: r._files.filter(f => f.clash).map(f => f.path) } };
    },
    'POST /cos/rooms/<id>/keep': ({ params }) => {
      const r = need(params.id);
      if (!r) return missing;
      const clash = r._files.filter(f => f.clash).map(f => f.path);
      if (!r._files.length) return { ok: false, error: 'There is nothing to keep: this room has not changed the project.' };
      if (clash.length) return { ok: false, error: `Nothing was kept, because these files changed in your real folder as well: ${clash.join(', ')}. Look at both, then rewind the room or change your copy.` };
      const n = r._files.length;
      r._files = [];
      r.state = 'kept';
      said('room.kept', r, `${n} changed ${n === 1 ? 'file' : 'files'} kept in ${r.name}.`, { files: n });
      return { room: shown(r), kept: n };
    },
    'POST /cos/rooms/<id>/throw-away': ({ params }) => {
      const i = rooms.findIndex(r => r.id === params.id);
      if (i < 0) return missing;
      const [r] = rooms.splice(i, 1);
      gone.unshift({ id: r.id, name: r.name, coworker: r.coworker, job: r.job, state: 'thrown_away', kind: r.kind, project: r.project, made: r.made, at: Date.now(), kept: r.state === 'kept', why: '' });
      said('room.thrown_away', r, `${whose(r)} was thrown away.`);
      return { room: gone[0] };
    },
    'POST /cos/rooms/<id>/rewind': ({ params, body }) => {
      const r = need(params.id);
      if (!r) return missing;
      const i = r.restore_points.findIndex(p => p.id === body.point);
      if (i < 0) return { ok: false, error: 'That restore point is not there any more.' };
      const p = r.restore_points[i];
      r.restore_points = r.restore_points.slice(0, i + 1);
      r._files = r._files.slice(0, Math.max(i === 0 ? 0 : 1, Math.round(r._files.length * i / Math.max(1, i + 1))));
      r._files.forEach(f => { f.clash = false; });
      r._programs = 0;
      r.state = r.state === 'asleep' ? 'asleep' : 'ready';
      r.used = Date.now();
      said('room.rewound', r, `${whose(r)} went back to "${p.label}".`, { point: p.id });
      return { room: shown(r) };
    },
    'POST /cos/rooms/<id>/save': ({ params, body }) => {
      const r = need(params.id);
      if (!r) return missing;
      const p = { id: 'point_' + Date.now(), at: Date.now(), label: String(body.label || 'Saved by you').slice(0, 60) };
      r.restore_points.push(p);
      said('room.saved', r, `Restore point saved in ${whose(r)[0].toLowerCase() + whose(r).slice(1)}: ${p.label}.`, { point: p.id });
      return { point: p, room: shown(r) };
    },
    'POST /cos/rooms/<id>/sleep': ({ params }) => {
      const r = need(params.id);
      if (!r) return missing;
      if (r.state !== 'ready') return { slept: false, room: shown(r) };
      r.state = 'asleep';
      r.screen = false;
      said('room.asleep', r, `${whose(r)} went to sleep. You put it to sleep.`);
      return { slept: true, room: shown(r) };
    },
  },
  events: [
    { kind: 'room.made', text: 'Mara got a room for Website.', coworker: 'Mara', job: 'job_pricing', room: 'room_pricing', at: now - 74 * MIN },
    { kind: 'room.saved', text: "Restore point saved in Otto's room for ckBAT Pulse: Fix for the empty app.", coworker: 'Otto', job: 'job_pulse', room: 'room_pulse', at: now - 22 * MIN },
    { kind: 'room.saved', text: "Restore point saved in Mara's room for Website: Tests pass.", coworker: 'Mara', job: 'job_pricing', room: 'room_pricing', at: now - 9 * MIN },
    { kind: 'room.asleep', text: "Vera's room for Weekly note went to sleep. It had been quiet for a while.", coworker: 'Vera', job: 'job_note', room: 'room_note', at: now - 5 * 60 * MIN + 15 * MIN },
  ],
  /* While you watch: Kai starts changing the Website in his room, and Mara saves another restore point. */
  start: (emit) => {
    const steps = [
      [9000, () => {
        const r = need('room_review');
        if (!r || r._files.length) return;
        r.state = 'working';
        r._files = [text('test/pricing.test.js', 'added', ['@@ -0,0 +1,5 @@', '+import { showYearly } from "../src/yearly.js";', '+test("yearly shows the yearly price", () => {', '+  showYearly(true);', '+  expect(price()).toBe("$120");', '+});'])];
        r.used = Date.now();
        emit({ kind: 'room.saved', text: "Restore point saved in Kai's room for Website: Before writing tests.", coworker: 'Kai', job: r.job, room: r.id });
        r.restore_points.push({ id: 'rp1', at: Date.now(), label: 'Before writing tests' });
      }],
      [22000, () => {
        const r = need('room_pricing');
        if (!r || r.state === 'kept') return;
        r.restore_points.push({ id: 'pp' + Date.now(), at: Date.now(), label: 'Phone layout done' });
        r.used = Date.now();
        emit({ kind: 'room.saved', text: "Restore point saved in Mara's room for Website: Phone layout done.", coworker: 'Mara', job: r.job, room: r.id });
      }],
      [34000, () => {
        const r = need('room_review');
        if (!r) return;
        r.state = 'ready';
        emit({ kind: 'room.saved', text: "Restore point saved in Kai's room for Website: Tests written.", coworker: 'Kai', job: r.job, room: r.id });
        r.restore_points.push({ id: 'rp2', at: Date.now(), label: 'Tests written' });
      }],
    ];
    const timers = steps.map(([ms, fn]) => setTimeout(fn, ms));
    return () => timers.forEach(clearTimeout);
  },
};
