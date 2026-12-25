/* Preview answers for the runtime piece (cos/runtime.py): the same shapes as
   the real routes, with a small office that keeps working while you watch. */
import { demoEmit, demoFollow } from './index.js';

const now = Date.now();
const min = (n) => now - n * 60000;
const usd = (amount) => ({ amount, currency: 'USD' });
let seq = 0;
const uid = (p) => p + '_demo' + (++seq);

const cast = [
  { name: 'Mara', role: 'Web builder', brain: 'Claude Code' },
  { name: 'Otto', role: 'Looks after Internet Computer apps', brain: 'Cafreso GPU' },
  { name: 'Vera', role: 'Research and writing', brain: 'LM Studio' },
  { name: 'Kai', role: 'Tests and reviews', brain: 'Codex' },
];
const ais = [
  { id: 'claude-code', label: 'Claude Code', ready: true }, { id: 'cafreso-gpu', label: 'Cafreso GPU', ready: true },
  { id: 'lmstudio', label: 'LM Studio', ready: true }, { id: 'codex', label: 'Codex', ready: true },
  { id: 'ollama', label: 'Ollama', ready: false },
];
const projects = [{ name: 'Website', path: 'Website' }, { name: 'ckBAT Pulse', path: 'ckBAT Pulse' }, { name: 'Weekly note', path: 'Weekly note' }];
const limits = { at_once: 4, at_once_most: 6, day: usd(25), spent_today: usd(11.37), job: usd(0), hold: false };
const bills = { 'Claude Code': 'Covered by a plan you already pay for', Codex: 'Covered by a plan you already pay for',
                'LM Studio': 'Free: it runs on this computer', Ollama: 'Free: it runs on this computer' };

const jobs = [];
const feeds = {};
function add(j, feed) {
  const job = { id: uid('job'), title: '', coworker: '', brain: '', state: 'waiting', room: '', room_state: '', started: 0, ended: 0,
                queued: now, cost: usd(0), cost_known: true, steps: 0, needs: '', doing: '', why: '', error: '', summary: '',
                project: 'Website', plan: '', plan_title: '', step: '', tries: 1, handed: [], changes: 0, origin: 'you', todo: [], ...j };
  jobs.push(job);
  feeds[job.id] = feed || [];
  return job;
}
const start = (who, ai, at) => ({ at, kind: 'start', text: `${who} started with ${ai}` });
const did = (at, text, ok = true, detail) => ({ at, kind: 'did', text, ok, ...(detail ? { detail } : {}) });
const said = (at, text) => ({ at, kind: 'said', text });
const end = (at, text, good) => ({ at, kind: 'end', text, good });

add({ id: 'job_pricing', title: 'Rebuild the pricing page', coworker: 'Mara', brain: 'Claude Code', state: 'done', room: 'room_pricing',
      started: min(52), ended: min(4), steps: 23, changes: 6, needs: 'Waiting for your yes: Keep 6 changed files in Website',
      summary: 'The pricing page has three plans side by side, works on a phone, and the tests pass. Six files changed.' },
    [start('Mara', 'Claude Code', min(52)), did(min(51), 'reading pricing.html'), did(min(48), 'changing pricing.html'),
     did(min(40), 'writing pricing.css'), did(min(22), 'running npm test in its room'),
     said(min(5), 'The pricing page has three plans side by side, works on a phone, and the tests pass. Six files changed.'),
     end(min(4), 'Finished', true)]);
add({ id: 'job_cycles', title: 'Top up the cycles of the four apps', coworker: 'Otto', brain: 'Cafreso GPU', state: 'asks', project: 'ckBAT Pulse',
      room: 'room_cycles', started: min(9), steps: 5, cost: usd(0.18), doing: 'checking what each app has left',
      needs: 'Otto wants to swap 5 ICP for ckUSDC' },
    [start('Otto', 'Cafreso GPU', min(9)), did(min(8), 'reading the cycles of ckBAT Pulse'), did(min(6), 'reading the cycles of three more apps'),
     said(min(2), 'Two of the four apps run out within a week. I would swap 5 ICP to top them up for a month.')]);
add({ id: 'job_note', title: 'Draft this week’s note', coworker: 'Vera', brain: 'LM Studio', state: 'working', project: 'Weekly note',
      room: 'room_note', started: min(14), steps: 7, doing: 'reading last week’s note',
      todo: ['reading what changed in Website', 'reading the forum thread', 'writing weekly-note.md', 'changing weekly-note.md', 'searching for broken links'] },
    [start('Vera', 'LM Studio', min(14)), did(min(13), 'looking through the files'), did(min(11), 'reading last week’s note')]);
add({ title: 'Check the sign-up form on phones', coworker: 'Kai', brain: 'Codex', state: 'done', room: 'room_signup', room_state: 'kept',
      started: min(190), ended: min(171), steps: 12, changes: 2, summary: 'The form was cut off on small screens. Fixed the width and added a test for it.' },
    [start('Kai', 'Codex', min(190)), did(min(188), 'reading signup.html'), did(min(180), 'running npm test in its room', false, 'One test failed: the form is wider than a small screen.'),
     did(min(176), 'changing signup.css'), did(min(173), 'running npm test in its room'), end(min(171), 'Finished', true)]);
add({ title: 'Summarise the forum thread about fees', coworker: 'Vera', brain: 'Cafreso GPU', state: 'failed', project: 'Weekly note', room: 'room_forum',
      started: min(140), ended: min(128), steps: 3, tries: 2, cost: usd(0.07), error: 'The forum did not answer, twice.',
      handed: [{ at: min(133), from: 'LM Studio', to: 'Cafreso GPU', why: 'LM Studio stopped answering', to_coworker: '' }] },
    [start('Vera', 'LM Studio', min(140)), did(min(139), 'reading a web page', false, 'The page did not load.'),
     { at: min(133), kind: 'note', text: 'Moved from LM Studio to Cafreso GPU, because LM Studio stopped answering.' },
     { at: min(132), kind: 'start', text: 'Vera carried on with Cafreso GPU' }, did(min(130), 'reading a web page', false, 'The page did not load.'),
     end(min(128), 'Did not work: The forum did not answer, twice.', false)]);
add({ title: 'Watch the cycles overnight', coworker: 'Otto', brain: 'Cafreso GPU', state: 'interrupted', project: 'ckBAT Pulse', room: 'room_watching',
      started: min(600), ended: min(420), steps: 31, cost: usd(0.52), error: 'The office was closed during this job, so it stopped part-way. Carry on when you are ready.' },
    [start('Otto', 'Cafreso GPU', min(600)), did(min(590), 'reading the cycles of ckBAT Pulse'), end(min(420), 'Interrupted when the office closed', false)]);
add({ title: 'Tidy the footer links', coworker: 'Mara', brain: 'Claude Code', state: 'waiting', queued: min(3), why: 'Waiting for a free place: 4 jobs work at once.' });

const plans = [];
function plan(title, project, room, rows) {
  const p = { id: uid('plan'), title, project, room, room_state: '', made: min(40), ended: 0, keys: [] };
  for (const r of rows) {
    const job = add({ ...r.job, plan: p.id, plan_title: title, step: r.key, project, room: r.job.state === 'waiting' && !r.job.started ? '' : room }, r.feed);
    p.keys.push({ key: r.key, after: r.after || [], job: job.id, looks_only: !!r.looks });
  }
  plans.push(p);
  return p;
}
plan('Spring offer page', 'Website', 'room_spring', [
  { key: 'build', job: { title: 'Build the page', coworker: 'Mara', brain: 'Claude Code', state: 'done', started: min(38), ended: min(21), steps: 14, changes: 4,
                         summary: 'Built spring.html with the offer, the countdown and a sign-up button.' },
    feed: [start('Mara', 'Claude Code', min(38)), did(min(36), 'writing spring.html'), did(min(30), 'writing spring.css'), end(min(21), 'Finished', true)] },
  { key: 'review', after: ['build'], looks: true,
    job: { title: 'Review it', coworker: 'Kai', brain: 'Codex', state: 'working', started: min(20), steps: 6, doing: 'reading spring.html',
           todo: ['running npm test in its room', 'reading spring.css', 'searching for the old offer'] },
    feed: [start('Kai', 'Codex', min(20)), did(min(19), 'reading spring.html')] },
  { key: 'pictures', after: ['build'],
    job: { title: 'Make the pictures', coworker: 'Otto', brain: 'Cafreso GPU', state: 'working', started: min(20), steps: 3, cost: usd(0.31), doing: 'writing hero.png',
           todo: ['writing offer-card.png', 'writing phone.png'] },
    feed: [start('Otto', 'Cafreso GPU', min(20)), did(min(17), 'writing hero.png')] },
  { key: 'note', after: ['review', 'pictures'], job: { title: 'Write the note for members', coworker: 'Vera', brain: 'LM Studio', state: 'waiting', queued: min(40), why: 'After “Review it”' } },
  { key: 'check', after: ['note'], looks: true, job: { title: 'Read it all once more', coworker: 'Kai', brain: 'Codex', state: 'waiting', queued: min(40), why: 'After “Write the note for members”' } },
]);

/* ── the shapes the real routes give ── */
const byId = (id) => jobs.find(j => j.id === id);
const can = (j) => ({ stop: ['waiting', 'working', 'asks', 'paused'].includes(j.state), again: ['failed', 'stopped', 'interrupted'].includes(j.state),
                      hand_over: ['waiting', 'working', 'asks', 'failed', 'interrupted'].includes(j.state), undo: false, room: !!j.room && !j.room_state });
const costSays = (j) => bills[j.brain] || (j.cost.amount ? 'About $' + j.cost.amount.toFixed(2) : 'Nothing yet');
const show = (j) => { const { todo, ...rest } = j; return { ...rest, cost_says: costSays(j), can: can(j) }; };
function planState(p) {
  const s = p.keys.map(k => byId(k.job).state);
  if (s.includes('asks')) return 'asks';
  if (s.includes('working')) return 'working';
  if (s.includes('interrupted')) return 'interrupted';
  if (s.includes('waiting')) return s.some(x => x !== 'waiting') ? 'working' : 'waiting';
  if (s.every(x => x === 'done')) return 'done';
  return s.includes('failed') ? 'failed' : 'stopped';
}
function showPlan(p) {
  const steps = p.keys.map(k => { const j = byId(k.job); return { key: k.key, after: k.after, job: j.id, title: j.title, coworker: j.coworker, brain: j.brain,
    state: j.state, why: j.why, error: j.error, doing: j.doing, needs: j.needs, started: j.started, ended: j.ended, cost: j.cost, looks_only: k.looks_only }; });
  const good = steps.filter(s => s.state === 'done').length;
  return { id: p.id, title: p.title, project: p.project, room: p.room, room_state: p.room_state, state: planState(p), made: p.made, ended: p.ended, steps,
           cost: usd(steps.reduce((a, s) => a + s.cost.amount, 0)), says: `${good} of ${steps.length} step${steps.length === 1 ? '' : 's'} done` };
}
function says() {
  const { day, spent_today: spent } = limits;
  if (!day.amount) return '';
  if (spent.amount >= day.amount) return `Today's spending limit of $${day.amount.toFixed(2)} is reached, so no new job starts. Jobs already working carry on.`;
  if (spent.amount >= .8 * day.amount) return `$${spent.amount.toFixed(2)} of today's $${day.amount.toFixed(2)} is spent. New jobs stop starting when it is reached.`;
  return '';
}
function view() {
  const rank = { asks: 0, working: 1, interrupted: 2, paused: 3 };
  const listed = jobs.filter(j => j.state !== 'waiting').map(show)
    .sort((a, b) => (rank[a.state] ?? 9) - (rank[b.state] ?? 9) || (b.ended || b.started) - (a.ended || a.started));
  const waiting = jobs.filter(j => j.state === 'waiting').map(show);
  const coworkers = cast.map(c => {
    const mine = [...listed, ...waiting].filter(j => j.coworker === c.name);
    const at = mine.find(j => j.state === 'asks') || mine.find(j => j.state === 'working') || mine.find(j => j.state === 'waiting');
    return { name: c.name, role: c.role, how: c.how || '', state: at ? at.state : 'free', job: at ? at.id : '', doing: at ? (at.needs || at.doing || at.title) : '',
             brain: at ? at.brain : c.brain, working: mine.filter(j => ['working', 'asks'].includes(j.state)).length,
             cost_today: usd(mine.reduce((a, j) => a + j.cost.amount, 0)) };
  });
  return { jobs: listed, waiting, plans: plans.map(showPlan), coworkers,
           limits: { ...limits, says: says(), reached: !!limits.day.amount && limits.spent_today.amount >= limits.day.amount },
           ais, projects, repeats, rooms: true, ready: true };
}
const tomorrow = (h) => new Date(new Date().setHours(24 + h, 0, 0, 0)).getTime();
const says_when = (r) => ({ day: 'Every day at ' + r.at, weekdays: 'Monday to Friday at ' + r.at, week: 'Every week at ' + r.at, hour: 'Every hour', once: 'Once, at ' + r.at })[r.every] + (r.until ? ', and keeps going until ' + r.until : '');
const repeat = (r) => ({ id: uid('rep'), title: r.prompt.split('\n')[0].slice(0, 78), on: true, next: tomorrow(parseInt(r.at || '9', 10)), note: '', from_office: false, last: null, ...r, says: says_when(r), project_name: (projects.find(p => p.path === r.project) || {}).name || '' });
const repeats = [
  repeat({ prompt: 'Tell me what changed in the ckBAT price and who moved it', coworker: 'Vera', every: 'weekdays', at: '08:00', day: 1, until: '', project: '', changes: false,
           last: { id: 'job_note', state: 'done', at: min(1100), says: 'The price rose 3% after a large buy on Tuesday. Nothing unusual since.' } }),
  repeat({ prompt: 'Work through the list of small fixes on the website', coworker: 'Mara', every: 'week', at: '22:00', day: 5, until: '06:00', project: (projects[0] || {}).path, changes: true }),
];
const talks = { Mara: [
  { by: 'you', text: 'Why is Team the highlighted plan?', at: Date.now() - 50 * 60000, job: 'talk', project: 'Website' },
  { by: 'them', ok: true, text: 'Because you told me on 20 December that it is the one to highlight. It is also the plan most visitors pick.', suggests: '', at: Date.now() - 49 * 60000, job: 'talk' }] };
const answering = {};
const talkOf = (name) => { const c = cast.find(x => x.name === name); if (!c) throw new Error('Nobody here is called that.');
  return { coworker: { name: c.name, role: c.role, how: c.how || '' }, messages: [...(talks[name] || [])], typing: '', projects,
           answering: answering[name] ? { job: 'talk', state: 'working', doing: 'looking at the page', why: '', ask: null } : null }; };
const need = (id) => { const j = byId(id); if (!j) throw new Error('That job is not here any more.'); return j; };
const tell = (kind, text, j, data = {}) => demoEmit({ kind, text, coworker: j ? j.coworker : '', job: j ? j.id : '', room: j ? j.room : '', data });
const refuse = (error) => ({ ok: false, error });

function begin(j) {
  const again = feeds[j.id].some(f => f.kind === 'start');
  Object.assign(j, { state: 'working', why: '', error: '', ended: 0, started: j.started || Date.now(), room: j.room || (byPlan(j) || {}).room || uid('room'),
                     doing: 'looking through the files', todo: j.todo.length ? j.todo : ['reading the files it needs', 'changing what was asked', 'running the tests in its room'] });
  feeds[j.id].push({ at: Date.now(), kind: 'start', text: `${j.coworker} ${again ? 'carried on' : 'started'} with ${j.brain}` });
  tell('job.started', `${j.coworker} ${again ? 'carried on with' : 'started'}: ${j.title}`, j);
}
const byPlan = (j) => plans.find(p => p.id === j.plan);
function finish(j) {
  Object.assign(j, { state: 'done', ended: Date.now(), doing: '', needs: '', changes: j.changes || 3, summary: j.summary || `Finished “${j.title}”. Everything it changed is in its room.` });
  feeds[j.id].push(said(Date.now(), j.summary), end(Date.now(), 'Finished', true));
  tell('job.done', `${j.coworker} finished: ${j.title}.${j.plan ? '' : ' Its room is ready for you to keep or throw away.'}`, j, { notify: true, app: 'work', tone: 'good' });
  const p = byPlan(j);
  if (p && planState(p) === 'done' && !p.ended) {
    p.ended = Date.now();
    demoEmit({ kind: 'job.done', text: `The plan “${p.title}” is finished: all ${p.keys.length} steps done. Its room is ready for you to keep or throw away.`,
               room: p.room, data: { notify: true, app: 'work', tone: 'good', plan: p.id, whole: true } });
  }
}
function pump() {
  if (limits.hold) return;
  const over = limits.day.amount && limits.spent_today.amount >= limits.day.amount;
  for (const j of jobs.filter(x => x.state === 'waiting')) {
    const p = byPlan(j);
    const deps = p ? p.keys.find(k => k.job === j.id).after.map(a => byId(p.keys.find(k => k.key === a).job)) : [];
    const dead = deps.find(d => ['failed', 'stopped'].includes(d.state));
    if (dead) {
      Object.assign(j, { state: 'stopped', ended: Date.now(), why: '', error: `Not started, because “${dead.title}” ${dead.state === 'failed' ? 'did not work' : 'was stopped'}.` });
      tell('job.stopped', `${j.title}: ${j.error}`, j);
      continue;
    }
    const wait = deps.find(d => d.state !== 'done');
    const busy = jobs.filter(x => ['working', 'asks'].includes(x.state)).length;
    if (wait) j.why = `After “${wait.title}”`;
    else if (over) j.why = 'Today’s spending limit is reached, so this waits. Raise the limit to let it start.';
    else if (busy >= limits.at_once) j.why = `Waiting for a free place: ${limits.at_once} jobs work at once.`;
    else begin(j);
  }
}
function stop(j, why) {
  if (!can(j).stop) return false;
  Object.assign(j, { state: 'stopped', ended: Date.now(), doing: '', needs: '', why: '', error: why || '' });
  feeds[j.id].push(end(Date.now(), 'Stopped', false));
  tell('job.stopped', `${j.coworker || 'A coworker'} stopped: ${j.title}.`, j);
  return true;
}

export default {
  routes: {
    'GET /cos/work': () => view(),
    'POST /cos/work/jobs': ({ body }) => {
      if (!String(body.prompt || '').trim()) return refuse('Say what the job is.');
      const who = cast.find(c => c.name === body.coworker) || cast[0];
      const ai = ais.find(a => a.id === body.brain);
      const j = add({ title: String(body.prompt).trim().split('\n')[0].slice(0, 78), coworker: who.name, brain: ai ? ai.label : who.brain,
                      project: (projects.find(p => p.path === body.project) || {}).name || '', queued: Date.now() });
      tell('job.queued', `${j.coworker} has a new job: ${j.title}`, j);
      pump();
      return { job: show(j) };
    },
    'GET /cos/work/jobs/<id>': ({ params }) => {
      const j = need(params.id), p = byPlan(j);
      return { job: show(j), feed: feeds[j.id], typing: j.state === 'working' && j.todo[0] ? `Next: ${j.todo[0]}…` : '',
               ask: null, plan: p ? showPlan(p) : null, changed: [] };
    },
    'POST /cos/work/jobs/<id>/stop': ({ params }) => { const j = need(params.id); if (!stop(j, 'You stopped it.')) return refuse('That job is already over.'); pump(); return { job: show(j) }; },
    'POST /cos/work/jobs/<id>/again': ({ params }) => {
      const j = need(params.id);
      if (!can(j).again) return refuse(j.state === 'done' ? 'That job is finished. Start a new one to do more.' : 'That job is still going.');
      Object.assign(j, { state: 'waiting', error: '', ended: 0, tries: 1 });
      const p = byPlan(j);
      if (p) { p.ended = 0; for (const k of p.keys) { const o = byId(k.job); if (o.state === 'stopped' && o.error.startsWith('Not started')) Object.assign(o, { state: 'waiting', error: '', ended: 0 }); } }
      tell('job.queued', `${j.coworker} will carry on with: ${j.title}`, j);
      pump();
      return { job: show(j) };
    },
    'POST /cos/work/jobs/<id>/hand-over': ({ params, body }) => {
      const j = need(params.id);
      if (!can(j).hand_over) return refuse('That job is over. Start a new one for someone else.');
      const mate = cast.find(c => c.name === body.to), ai = ais.find(a => a.id === body.to);
      if (!mate && !ai) return refuse('Pick a coworker or one of your AIs.');
      const was = j.coworker, old = j.brain, to = mate ? mate.brain : ai.label;
      j.handed.push({ at: Date.now(), from: old, to, why: 'you asked for it', to_coworker: mate ? mate.name : '' });
      Object.assign(j, { brain: to, coworker: mate ? mate.name : j.coworker });
      feeds[j.id].push({ at: Date.now(), kind: 'note', text: `Moved from ${old} to ${to}, because you asked for it.` });
      tell('job.handed_over', mate ? `${was} handed “${j.title}” to ${mate.name}, who carries on with ${to}.` : `${was} carries on with “${j.title}” on ${to}, because you asked for it.`,
           j, { notify: true, app: 'work' });
      if (j.state !== 'waiting' && j.state !== 'working') { Object.assign(j, { state: 'waiting', error: '', ended: 0 }); pump(); }
      return { job: show(j) };
    },
    'POST /cos/work/jobs/<id>/first': ({ params }) => { const j = need(params.id); jobs.splice(jobs.indexOf(j), 1); jobs.unshift(j); pump(); return { job: show(j) }; },
    'POST /cos/work/jobs/<id>/undo': () => refuse('There is nothing here to put back. A job in a room is undone by throwing its room away.'),
    'POST /cos/work/jobs/<id>/answer': ({ params, body }) => {
      const j = need(params.id);
      Object.assign(j, { state: body.yes ? 'working' : 'working', needs: '' });
      return { job: show(j) };
    },
    'POST /cos/work/stop-everything': () => {
      limits.hold = true;
      const n = jobs.filter(j => stop(j, 'Stopped with everything else.')).length;
      demoEmit({ kind: 'job.stopped', text: `You stopped everything. ${n} job${n === 1 ? '' : 's'} stopped, and nothing new starts until you say so.`,
                 data: { notify: true, app: 'work', tone: 'bad', everything: true, stopped: n } });
      return { stopped: n, hold: true };
    },
    'POST /cos/work/start-again': () => { limits.hold = false; demoEmit({ kind: 'job.step', text: 'Work may start again.', data: { notify: true, app: 'work' } }); pump(); return { hold: false }; },
    'POST /cos/work/plans': ({ body }) => {
      const steps = (body.steps || []).filter(s => String(s.prompt || '').trim());
      if (!steps.length) return refuse('A plan needs at least one step.');
      const title = String(body.title || steps[0].prompt).trim().slice(0, 78);
      const p = plan(title, (projects.find(x => x.path === body.project) || {}).name || '', uid('room'), steps.map((s, n) => {
        const who = cast.find(c => c.name === s.coworker) || cast[n % cast.length];
        return { key: s.key || 's' + (n + 1), after: s.after || [], looks: s.changes === false,
                 job: { title: String(s.title || s.prompt).trim().split('\n')[0].slice(0, 78), coworker: who.name, brain: who.brain, state: 'waiting', queued: Date.now() } };
      }));
      p.made = Date.now();
      pump();
      return { plan: showPlan(p) };
    },
    'GET /cos/work/plans/<id>': ({ params }) => { const p = plans.find(x => x.id === params.id); return p ? { plan: showPlan(p) } : refuse('That plan is not here any more.'); },
    'POST /cos/work/plans/<id>/stop': ({ params }) => {
      const p = plans.find(x => x.id === params.id);
      if (!p) return refuse('That plan is not here any more.');
      p.keys.forEach(k => stop(byId(k.job), 'You stopped the plan.'));
      return { plan: showPlan(p) };
    },
    'POST /cos/work/limits': ({ body }) => {
      if ('at_once' in body) {
        if (!(body.at_once >= 1 && body.at_once <= limits.at_once_most)) return refuse(`This computer can run between 1 and ${limits.at_once_most} jobs at once.`);
        limits.at_once = body.at_once;
      }
      if ('day' in body) return refuse('Spending limits are set in the Trust app.');
      pump();
      return { limits: view().limits };
    },
    'POST /cos/work/repeats': ({ body }) => { const r = repeat(body), at = repeats.findIndex(x => x.id === body.id); if (at >= 0) repeats[at] = r; else repeats.push(r); return { repeats }; },
    'POST /cos/work/repeats/<id>/<what>': ({ params }) => { const at = repeats.findIndex(r => r.id === params.id), r = repeats[at]; if (!r) return refuse('That repeating job is not here any more.');
      if (params.what === 'remove') repeats.splice(at, 1);
      else if (params.what === 'start') { const j = add({ title: r.title, coworker: r.coworker, brain: 'Claude Code', project: r.project_name, queued: Date.now() }); r.last = { id: j.id, state: 'working', at: Date.now(), says: '' }; pump(); }
      else r.on = params.what === 'on';
      return { repeats }; },
    'GET /cos/work/talk/<name>': ({ params }) => talkOf(params.name),
    'POST /cos/work/talk/<name>': ({ params, body }) => {
      const t = talkOf(params.name);
      if (t.answering) return refuse(`${params.name} is still answering. Wait a moment, or stop the answer first.`);
      if (!String(body.text || '').trim()) return refuse('Say something first.');
      const rows = talks[params.name] = [...t.messages, { by: 'you', text: body.text, at: Date.now(), job: 'talk', project: '' }];
      answering[params.name] = true;
      setTimeout(() => { delete answering[params.name];
        rows.push({ by: 'them', ok: true, at: Date.now(), job: 'talk', text: 'I had a look. The page still shows the old prices in one place, under the three plans.', suggests: 'Replace the old prices under the plans on the pricing page with the new ones, and check it on a phone.' });
        demoEmit({ kind: 'job.done', text: params.name + ' answered you', coworker: params.name, data: { notify: true, app: 'work', place: 'talk/' + params.name } }); }, 2200);
      return talkOf(params.name);
    },
    'POST /cos/work/talk/<name>/forget': ({ params }) => { talks[params.name] = []; return talkOf(params.name); },
    'POST /cos/work/coworkers': ({ body }) => {
      const name = String(body.name || '').trim();
      if (!name) return refuse('Give the coworker a name.');
      const ai = ais.find(a => a.id === body.brain);
      const at = cast.findIndex(c => c.name.toLowerCase() === name.toLowerCase());
      if (body.new && at >= 0) return refuse(`${cast[at].name} already works here. Pick another name.`);
      const mate = { name, role: String(body.role || '').trim(), how: String(body.how || ''), brain: ai ? ai.label : at >= 0 ? cast[at].brain : 'Claude Code' };
      if (at >= 0) cast[at] = mate; else cast.push(mate);
      return { coworkers: view().coworkers };
    },
    'POST /cos/work/coworkers/<name>/remove': ({ params }) => { const at = cast.findIndex(c => c.name === params.name); if (at >= 0) cast.splice(at, 1); return { coworkers: view().coworkers }; },
  },
  events: [
    { kind: 'job.started', text: 'Vera started: Draft this week’s note', coworker: 'Vera', job: 'job_note', room: 'room_note', at: min(14) },
    { kind: 'job.needs_you', text: 'Otto wants to swap 5 ICP for ckUSDC', coworker: 'Otto', job: 'job_cycles', room: 'room_cycles', at: min(2) },
    { kind: 'job.done', text: 'Mara finished: Rebuild the pricing page. Its room is ready for you to keep or throw away.', coworker: 'Mara', job: 'job_pricing', room: 'room_pricing', at: min(4) },
  ],
  /* Things that happen while you watch: steps tick by, money is spent, jobs end and the next ones begin. */
  start: () => {
    const stopHearing = demoFollow((ev, old) => {
      if (old) return;
      if (ev.kind === 'room.kept' || ev.kind === 'room.thrown_away') {
        const state = ev.kind === 'room.kept' ? 'kept' : 'thrown_away';
        jobs.filter(j => j.room === ev.room).forEach(j => { j.room_state = state; if (j.needs.startsWith('Waiting for your yes')) j.needs = ''; });
        plans.filter(p => p.room === ev.room).forEach(p => { p.room_state = state; });
      }
      if ((ev.kind === 'door.allowed' || ev.kind === 'door.refused') && byId(ev.job)) {
        const j = byId(ev.job);
        j.needs = '';
        if (j.state === 'asks') { j.state = 'working'; j.todo = ['topping up the four apps', 'checking what each app has now']; }
        if (j.id === 'job_pricing' && ev.kind === 'door.allowed') j.room_state = 'kept';
      }
    });
    const t = setInterval(() => {
      const working = jobs.filter(j => j.state === 'working');
      const j = working[Math.floor(Math.random() * working.length)];
      if (j) {
        const next = j.todo.shift();
        if (next) {
          j.doing = next; j.steps += 1;
          feeds[j.id].push(did(Date.now(), next));
          if (!bills[j.brain]) { j.cost = usd(+(j.cost.amount + .04).toFixed(2)); limits.spent_today = usd(+(limits.spent_today.amount + .04).toFixed(2)); }
          tell('job.step', `${j.coworker} is ${next}`, j);
        } else finish(j);
      }
      pump();
    }, 3200);
    return () => { clearInterval(t); stopHearing(); };
  },
};
