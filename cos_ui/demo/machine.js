/* Preview answers for the machine piece: a Cafreso Linux desktop with 3 GB and
   2 processors, where Mara and Otto are working. Shaped like cos/machine.py. */
import { demoEmit } from './index.js';

const born = Date.now();
const s = { leftovers: true, recipes: true, gpu: 'answers', checked: Date.now() - 70000, disk_free: 11264, working: 2 };
const gb = (mb) => mb >= 1024 ? (mb / 1024).toFixed(1) + ' GB' : mb + ' MB';
const check = (id, title, state, text, fix = '', fix_id = '') => ({ id, title, state, text, fix, fix_id });

function look() {
  const t = (Date.now() - born) / 1000;
  const used = Math.round(1380 + 170 * Math.sin(t / 9) + 60 * Math.sin(t / 2.3) + s.working * 190);
  const total = 3072;
  const rooms_max = Math.max(1, Math.min(8, Math.floor((total - (used - s.working * 400) - 300) / 400)));
  const checks = [
    check('rooms', 'Rooms', 'ok', 'Every room on this computer is a separate Cafreso Linux computer of its own. A coworker is root inside its room and can install whatever a job needs; none of it touches your real computer.'),
    check('memory', 'Memory', used / total >= .8 ? 'warn' : 'ok', `${gb(used)} of ${gb(total)} is in use. There is room for about ${rooms_max} working rooms at once.`),
    check('disk', 'Disk', 'ok', `${gb(s.disk_free)} is free where your files live.`),
    s.gpu === 'answers'
      ? check('cafreso-gpu', 'Cafreso GPU', 'ok', 'The Cafreso GPU answers. Coworkers can think on it at no cost to you.')
      : check('cafreso-gpu', 'Cafreso GPU', 'warn', 'The Cafreso GPU is not answering right now. Coworkers who use it wait or hand over to another of your AIs.', 'Nothing to do: HQ asks it again by itself.'),
    check('network', 'A room’s network', 'ok', 'A room reaches the internet through a gate that refuses this computer, the office on it and the network around it.'),
    check('limits', 'Limits', 'ok', 'A guard watches every room: one that passes its limit is ended, and when this computer runs short the hungriest room is paused first. The desktop and the office are never touched.'),
    check('base', 'Room base', 'ok', 'Every room starts from one shared copy of a small Ubuntu, so a new room costs only what it changes.'),
  ];
  if (s.leftovers) checks.push(check('leftovers', 'Thrown-away rooms', 'warn', '3 thrown-away rooms still take 640 MB on disk.', 'Remove them.', 'clean'));
  if (s.recipes) checks.push(check('recipes', 'Recipes', 'warn', 'The recipe default changed since being prepared. New rooms start without it until then.', 'Prepare it now (a few minutes).', 'warm'));
  const order = { bad: 0, warn: 1, ok: 2 };
  checks.sort((a, b) => order[a.state] - order[b.state]);
  return {
    kind: 'cafreso', kind_words: 'Cafreso Linux desktop', name: 'Cafreso Linux 0.9',
    memory: { used_mb: used, total_mb: total, free_mb: total - used },
    disk: { used_mb: 20480 - s.disk_free, total_mb: 20480, free_mb: s.disk_free },
    cpus: 2,
    gpu: { local: '', cafreso: s.gpu, any: s.gpu === 'answers',
           words: s.gpu === 'answers' ? 'No GPU in this computer. The Cafreso GPU answers, and coworkers can think on it.' : 'No GPU in this computer, and the Cafreso GPU is not answering right now.' },
    rooms_max,
    rooms: { working: s.working, here: 3, kind: 'container',
             protection: 'Every room on this computer is a separate Cafreso Linux computer of its own. A coworker is root inside its room and can install whatever a job needs; none of it touches your real computer.',
             network: 'A room can open public web sites. It cannot reach the office, this computer or anything else on your network.',
             limits: 'Each room has up to 1 GB of memory and 768 processes. One that passes its limit is ended, never the office.' },
    checks, health: checks.some(c => c.state === 'bad') ? 'bad' : checks.some(c => c.state === 'warn') ? 'warn' : 'ok',
    stronger: 'This desktop has 3.0 GB of memory for you, the office and every room. More memory is what would let more coworkers work at once; ask Cafreso for a larger desktop.',
    busy: { busy: s.working > 0, rooms: s.working, jobs: s.working, at: Math.round(Date.now() / 1000),
            text: s.working ? `${s.working} jobs and ${s.working} rooms are working, so this computer stays awake.` : 'Nothing is working right now.' },
    checked: s.checked, can_fix: ['caches', 'clean', 'warm'],
  };
}

const DONE = { clean: 'What thrown-away rooms left behind was removed.',
               warm: 'Your room recipes are being prepared. New rooms start with them once that is done.',
               caches: 'The downloads kept for rooms were cleared.' };

export default {
  routes: {
    'GET /cos/machine': () => look(),
    'GET /cos/machine/busy': () => look().busy,
    'POST /cos/machine/check': () => {
      s.checked = Date.now();
      const m = look();
      const n = m.checks.filter(c => c.state !== 'ok').length;
      demoEmit({ kind: 'machine.checked', text: `This computer was checked: ${n ? `${n} thing${n === 1 ? '' : 's'} to look at` : 'everything is fine'}.`, data: { health: m.health } });
      return m;
    },
    'POST /cos/machine/fix': ({ body }) => {
      if (!DONE[body.id]) return { ok: false, error: 'HQ does not know that fix.' };
      if (body.id === 'clean') { s.leftovers = false; s.disk_free += 640; }
      if (body.id === 'warm') s.recipes = false;
      s.checked = Date.now();
      demoEmit({ kind: 'machine.checked', text: DONE[body.id], data: { fix: body.id, health: 'ok' } });
      return { ...look(), done: DONE[body.id] };
    },
  },
  events: [
    { kind: 'machine.checked', text: 'This computer was checked: 2 things to look at.', at: Date.now() - 70000, data: { health: 'warn' } },
  ],
  start: (emit) => {
    const timers = [
      setTimeout(() => { s.gpu = 'silent'; emit({ kind: 'machine.gpu', text: 'The Cafreso GPU stopped answering. Coworkers who use it wait or hand over to another of your AIs.', data: { answers: false, notify: true, app: 'computer' } }); }, 75000),
      setTimeout(() => { s.gpu = 'answers'; emit({ kind: 'machine.gpu', text: 'The Cafreso GPU is answering again.', data: { answers: true } }); }, 110000),
      setTimeout(() => { s.working = 3; emit({ kind: 'machine.checked', text: 'A third room started working. This computer has room for one more.', data: { health: 'ok' } }); }, 40000),
    ];
    return () => timers.forEach(clearTimeout);
  },
};
