/* The clickable preview: answers for every /cos route, with nothing sent
   anywhere. Each piece keeps its own file here and exports

     export default {
       routes: { 'GET /cos/rooms': (req) => ({ rooms: [...] }),
                 'POST /cos/rooms/<id>/rewind': (req) => ({ ... }) },   // req = { params, query, body }
       events: [ { kind, text, coworker, ... } ],     // already in the office when the page opens
       start: (emit) => stopFn,                        // optional: things that happen while you watch
     }

   Keep the answers the same shape as the real routes: the same app code reads both. */
import kernel from './kernel.js';
import work from './work.js';
import rooms from './rooms.js';
import watch from './watch.js';
import brains from './brains.js';
import kit from './kit.js';
import map from './map.js';
import chain from './chain.js';
import trust from './trust.js';
import machine from './machine.js';
import build from './build.js';

const parts = [kernel, work, rooms, watch, brains, kit, map, chain, trust, machine, build];
const routes = [];
for (const p of parts) {
  for (const [key, fn] of Object.entries(p.routes || {})) {
    const [method, pattern] = key.split(' ');
    const names = [];
    const rx = new RegExp('^' + pattern.replace(/<([a-z_]+)(:path)?>/g, (_, n, deep) => { names.push(n); return deep ? '(.+)' : '([^/]+)'; }) + '$');
    routes.push({ method, rx, names, fn });
  }
}

let n = 0;
const events = [];
const listeners = new Set();
export function demoEmit(ev) {
  const at = ev.at || Date.now();
  const full = { id: String(at).padStart(16, '0') + '-' + String(++n).padStart(6, '0'), at, kind: '', text: '', coworker: '', job: '', room: '', data: {}, ...ev };
  events.push(full);
  listeners.forEach(fn => fn(full));
  return full;
}
parts.forEach(p => (p.events || []).forEach(demoEmit));

export async function demoCall(method, path, body) {
  const [plain, qs] = path.split('?');
  const query = Object.fromEntries(new URLSearchParams(qs || ''));
  await new Promise(r => setTimeout(r, 120));
  for (const r of routes) {
    const m = r.method === method && r.rx.exec(plain.replace(/\/$/, ''));
    if (!m) continue;
    const params = Object.fromEntries(r.names.map((k, i) => [k, decodeURIComponent(m[i + 1])]));
    const out = typeof r.fn === 'function' ? await r.fn({ params, query, body: body || {} }) : r.fn;
    if (out && out.ok === false) throw new Error(out.error || 'The office could not do that.');
    return { ok: true, ...JSON.parse(JSON.stringify(out || {})) };
  }
  throw new Error('This part is not in the preview yet.');
}

let started = false;
export function demoFollow(onEvent) {
  events.forEach(ev => onEvent(ev, true));
  listeners.add(onEvent);
  if (!started) { started = true; parts.forEach(p => p.start && p.start(demoEmit)); }
  return () => listeners.delete(onEvent);
}
