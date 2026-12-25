/* The one way the shell talks to the office (docs/os/CONTRACTS.md).

   get('/cos/rooms') · post('/cos/rooms', {...}) · del('/cos/rooms/abc')
   Each resolves to the answer's JSON, or throws an Error whose message is a
   sentence the person can read.

   With ?demo in the address, nothing leaves the page: answers come from
   cos_ui/demo/. That is the clickable preview, and what the screenshots and
   browser tests use. */
import { demoCall, demoFollow } from '../demo/index.js';

export const DEMO = new URLSearchParams(window.location.search).has('demo') || !!window.__COS_DEMO__;
const BASE = window.__COS_API_BASE__ || '';

async function call(method, path, body) {
  if (DEMO) return demoCall(method, path, body);
  let r;
  try {
    r = await fetch(BASE + path, {
      method,
      cache: 'no-store',
      headers: body === undefined ? {} : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error('The office is not answering. Check that CafresoHQ is still open.');
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.ok === false) throw new Error(j.error || 'The office could not do that.');
  return j;
}

export const get = (path) => call('GET', path);
export const post = (path, body) => call('POST', path, body || {});
export const del = (path, body) => call('DELETE', path, body);

/* Every event in the office, as it happens. Returns a function that stops it.
   Comes back by itself after a lost connection, without repeating events. */
export function follow(onEvent) {
  if (DEMO) return demoFollow(onEvent);
  let last = '', closed = false, es = null, timer = 0;
  const open = () => {
    if (closed) return;
    es = new EventSource(BASE + '/cos/events' + (last ? '?after=' + encodeURIComponent(last) : ''));
    es.onmessage = (m) => {
      try { const ev = JSON.parse(m.data); last = ev.id; onEvent(ev); } catch { /* a keep-alive */ }
    };
    es.onerror = () => { es.close(); if (!closed) timer = setTimeout(open, 2000); };
  };
  get('/cos/events/recent?limit=200').then(j => {
    for (const ev of j.events || []) { last = ev.id; onEvent(ev, true); }
  }).catch(() => {}).finally(open);
  return () => { closed = true; clearTimeout(timer); if (es) es.close(); };
}

/* Answer a door (a card asking for the person's yes). Only the person's own
   press may call this. */
export const answerDoor = (door, allow) => DEMO
  ? demoCall('POST', '/cos/demo/doors/' + door.door + '/answer', { allow })
  : fetch(BASE + '/approvals/external/decide', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ id: door.approval, decision: allow ? 'allow' : 'deny' }),
    }).then(r => { if (!r.ok && r.status !== 409) throw new Error('That answer did not reach the office.'); });
