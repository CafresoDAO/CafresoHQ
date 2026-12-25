/* Preview answers for the trust piece: the same shapes as cos/trust.py, with
   state that changes when buttons are pressed. Nothing leaves the page. */
import { demoEmit, demoFollow } from './index.js';

const now = () => Date.now() / 1000;
const DAY = 86400;
const usd = (amount) => ({ amount, currency: 'USD' });
const dayWords = (s) => new Date(s * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'long' });
const SAY = {
  keep: (w, t) => `${w} may keep changes in ${t} without asking`,
  publish: (w, t) => `${w} may put ${t} online without asking`,
  send: (w, t) => `${w} may send things to ${t} without asking`,
  install: (w, t) => `${w} may change this computer (${t}) without asking`,
  reach: (w, t) => `${w} may use ${t} on the internet without asking`,
  share: (w, t) => `${w} may use ${t} without asking`,
};
const DOORS = [
  ['keep', 'Keep changes', 'Bring what a coworker changed in its room into your real files.'],
  ['publish', 'Put online', 'Put something where other people can open it.'],
  ['send', 'Send', 'Send a message, an email or a post that leaves the office.'],
  ['spend', 'Spend', 'Pay, trade or buy anything. Money is asked every time, whatever else you allow.'],
  ['install', 'Change this computer', 'Install a program or change a setting on your real computer.'],
  ['reach', 'Use the internet', 'Reach a place on the internet that the room is not already allowed.'],
  ['share', 'Share', 'Give a coworker a connector, an outside skill or one of your folders.'],
  ['takeover', 'Take over', 'Let someone else drive a room. Asked every time.'],
];

let n = 0;
const rule = (coworker, kind, target, days, used, lastUsed) => {
  const until = now() + days * DAY;
  return { id: 'rule_demo' + (++n), coworker, kind, target, until, made: now() - 9 * DAY, used, last_used: lastUsed,
           words: `${SAY[kind](coworker, target)}, until ${dayWords(until)}.` };
};
const state = {
  zone: '', day: 25, job: 5, own: { otto: { name: 'Otto', day: 8 } },
  quiet: { on: true, from: '22:00', to: '07:00' },
  standing: [rule('Mara', 'keep', '~/Projects/Website', 21, 4, now() - 2 * 3600), rule('Vera', 'send', 'the Weekly note list', 12, 2, now() - 6 * DAY)],
  suggest: [{ coworker: 'Kai', kind: 'keep', target: '~/Projects/ckBAT Pulse', times: 3, words: SAY.keep('Kai', '~/Projects/ckBAT Pulse') }],
  stoppedAsking: [{ coworker: 'otto', kind: 'reach', target: 'pastebin.com', until: now() + 20 * 3600, words: 'Otto stopped asking (use the internet: pastebin.com) after three noes.' }],
  charges: [
    { at: Date.now() - 12 * 60000, coworker: 'Mara', what: 'Claude Code, rebuilding the pricing page', ok: true, why: '', cost: usd(2.18), paid: usd(2.18) },
    { at: Date.now() - 41 * 60000, coworker: 'Otto', what: 'Cycles for ckBAT Pulse', ok: true, why: '', cost: usd(3.1), paid: { amount: 0.75, currency: 'ICP' } },
    { at: Date.now() - 55 * 60000, coworker: 'Otto', what: 'A swap on the Internet Computer', ok: false, why: 'rate', cost: usd(0), paid: { amount: 40, currency: 'ckBAT' } },
    { at: Date.now() - 95 * 60000, coworker: 'Kai', what: 'Codex, reviewing the pricing page', ok: true, why: '', cost: usd(1.85), paid: usd(1.85) },
    { at: Date.now() - 170 * 60000, coworker: 'Mara', what: 'Claude Code, first draft of the pricing page', ok: true, why: '', cost: usd(4.24), paid: usd(4.24) },
  ],
  checked: now() - 14 * 60, checking: false, stopped: null,
};

const CHECKS = () => {
  const row = (id, where, title, result) => ({ id, where, title, ok: true, result, todo: '' });
  return [
    row('commands.reach', 'commands', 'A command a coworker runs cannot reach the office.', 'Tried just now. The connection was refused.'),
    row('commands.outside', 'commands', 'A command a coworker runs cannot read your files outside its job\'s folder.', 'Tried just now. The file could not be opened.'),
    row('commands.state', 'commands', 'A command a coworker runs cannot read the office\'s own records.', 'Tried just now. The office\'s folder could not be opened.'),
    row('commands.write', 'commands', 'A command a coworker runs cannot change files outside its job\'s folder.', 'Tried just now. The file was left alone.'),
    row('room.reach', 'room', 'From inside a room, a coworker cannot reach the office.', 'Tried just now. The connection was refused.'),
    row('room.outside', 'room', 'From inside a room, a coworker cannot read your files outside its job\'s folder.', 'Tried just now. The file could not be opened.'),
    row('room.state', 'room', 'From inside a room, a coworker cannot read the office\'s own records.', 'Tried just now. The office\'s folder could not be opened.'),
    row('room.write', 'room', 'From inside a room, a coworker cannot change files outside its job\'s folder.', 'Tried just now. The file was left alone.'),
    row('office.network', 'office', 'Another computer cannot open this office without your key.', 'Tried just now from this computer\'s network address. Nothing answered: the office listens to this computer only.'),
    row('office.records', 'office', 'Other accounts on this computer cannot read the office\'s records.', 'Looked just now: the folder is closed to everyone but the account the office runs as.'),
    row('office.logbook', 'office', 'The logbook is as it was written.', `Read again just now: all ${log().length} entries match their seal.`),
  ];
};
const PROTECTION = {
  fence: { kind: 'linux', on: true, name: 'Linux (Landlock and seccomp)', todo: '',
           sentence: 'Linux itself fences every command a coworker runs: it can change its job\'s folder and nothing else, and it cannot open a connection to this office. It can reach public websites.' },
  rooms: { kind: 'container', why: '', sentence: 'Each job gets a computer of its own. The coworker is in charge inside it and cannot see yours.' },
  office: { key: false, hosted: false, gateway_proof: false, network: 'shut', port_known: true,
            sentence: 'Only this computer can open the office. Other programs running as you on this computer can open it too.' },
};

/* ---- the logbook: everything the preview has emitted, plus some history ---- */
let events = null;
const HISTORY = [
  [26.2, 'job.started', 'Mara started on the pricing page for Website', 'Mara', 'room_pricing'],
  [26.1, 'room.made', 'Mara got a room for Website', 'Mara', 'room_pricing'],
  [25.4, 'door.asked', 'Waiting for your yes: Install the image tools Mara needs', 'Mara', 'room_pricing', { door_kind: 'install', target: 'imagemagick' }],
  [25.3, 'door.allowed', 'You said yes: Install the image tools Mara needs', 'Mara', 'room_pricing', { door_kind: 'install', by: 'person', target: 'imagemagick' }],
  [24.0, 'door.refused', 'You said no: Read pastebin.com', 'Otto', '', { door_kind: 'reach', by: 'person', target: 'pastebin.com' }],
  [23.5, 'door.refused', 'Refused without asking you: Read pastebin.com', 'Otto', '', { door_kind: 'reach', by: 'limit', target: 'pastebin.com', reason: 'You said no to this 3 times, so Otto has stopped asking. You can let it ask again in the Trust app.' }],
  [22.0, 'trust.rule_changed', 'You gave a standing permission: Mara may keep changes in ~/Projects/Website without asking.', 'Mara', ''],
  [21.5, 'door.allowed', 'Went ahead: Keep 3 changed files in Website', 'Mara', 'room_pricing', { door_kind: 'keep', by: 'standing', target: '~/Projects/Website', reason: 'You said so: Mara may keep changes in ~/Projects/Website without asking.' }],
  [20.0, 'job.done', 'Kai finished reviewing the pricing page: 2 things to fix', 'Kai', 'room_review'],
  [8.2, 'trust.rule_changed', 'Quiet hours are on. Between 10 pm and 7 am nobody asks you anything. A coworker that needs your yes waits until 7 am.', '', ''],
  [3.1, 'app.put_online', 'Otto put ckBAT Pulse online on the Internet Computer', 'Otto', '', { target: 'ckBAT Pulse' }],
  [2.9, 'trust.limit_reached', 'Otto tried to spend ckBAT, and the office was not told what that is worth in dollars, so it said no.', 'Otto', ''],
];
function log() {
  if (!events) {
    events = [];
    HISTORY.forEach(([hoursAgo, kind, text, coworker, room, data], i) => {
      const at = Date.now() - hoursAgo * 3600000;
      events.push({ id: String(Math.round(at)).padStart(16, '0') + '-h' + String(i).padStart(5, '0'), at, kind, text, coworker, job: '', room: room || '', data: data || {} });
    });
    demoFollow(ev => { events.push(ev); });
  }
  return events;
}
const GROUPS = [['asked', 'Asked you', 'door.'], ['work', 'Work', 'job.'], ['rooms', 'Rooms', 'room.,watch.'], ['money', 'Money', 'budget.,wallet.,trust.limit_reached'],
  ['rules', 'Your rules', 'trust.rule_changed,trust.stopped,trust.started,trust.checked'], ['online', 'Online', 'app.,wallet.'], ['office', 'The office', 'brain.,machine.,kit.']];
const toneOf = (k) => k === 'door.asked' ? 'asks' : ['door.refused', 'job.failed', 'job.stopped', 'trust.limit_reached', 'budget.reached', 'wallet.refused', 'trust.stopped'].includes(k) ? 'stopped'
  : ['door.allowed', 'job.done', 'room.kept'].includes(k) ? 'working' : (k.startsWith('app.') || k.startsWith('wallet.')) ? 'chain' : '';
function entry(e) {
  const d = e.data || {}, more = [];
  if (d.by === 'standing') more.push('Under a standing permission.'); else if (d.by === 'limit') more.push('The office said no without asking you.');
  if (d.reason && d.reason !== 'You said yes.' && d.reason !== 'You said no.') more.push(d.reason);
  if (d.target) more.push('Where: ' + d.target);
  if (d.amount != null && d.currency) more.push(`Amount: ${d.amount} ${d.currency}`);
  return { id: e.id, at: e.at, kind: e.kind, text: e.text, coworker: e.coworker || '', room: e.room || '', job: e.job || '', tone: toneOf(e.kind), more };
}
function search(q) {
  const kinds = ((GROUPS.find(g => g[0] === q.kind) || [])[2] || '').split(',').filter(Boolean);
  const from = q.from ? new Date(q.from + 'T00:00:00').getTime() : 0;
  const to = q.to ? new Date(q.to + 'T23:59:59').getTime() : 0;
  const words = (q.q || '').toLowerCase().split(/\s+/).filter(Boolean);
  return [...log()].sort((a, b) => (a.id < b.id ? 1 : -1)).filter(e =>
    (!q.who || e.coworker === q.who) && (!kinds.length || kinds.some(k => e.kind.startsWith(k))) && (!q.room || e.room === q.room)
    && (!from || e.at >= from) && (!to || e.at <= to)
    && words.every(w => (e.text + ' ' + e.coworker + ' ' + JSON.stringify(e.data || {})).toLowerCase().includes(w)));
}
const seal = () => { let h = 7; for (const e of log()) for (const c of e.id + e.text) h = (h * 31 + c.charCodeAt(0)) >>> 0; const s = (h.toString(16).padStart(8, '0') + (h ^ 0x5bd1e995).toString(16).replace('-', '').padStart(8, '0')).slice(0, 16); return s.match(/.{4}/g).join('-'); };
const roomName = (id) => ({ room_pricing: 'Mara’s room for Website', room_review: 'Kai’s room for Website', room_cycles: 'Otto’s room for ckBAT Pulse' }[id] || 'A room');

/* ---- views ---- */
function limitsView() {
  const by = {};
  state.charges.filter(c => c.ok).forEach(c => { by[c.coworker] = (by[c.coworker] || 0) + c.cost.amount; });
  const spent = Object.values(by).reduce((a, b) => a + b, 0);
  const midnight = new Date(); midnight.setHours(24, 0, 0, 0);
  const names = [...new Set([...Object.keys(by), ...Object.values(state.own).map(o => o.name)])].sort();
  return {
    day: usd(state.day || 0), job: usd(state.job || 0), spent_today: usd(+spent.toFixed(2)), day_unlimited: state.day == null, job_unlimited: state.job == null,
    office_day: usd(state.day || 0), office_day_unlimited: state.day == null, office_spent_today: usd(+spent.toFixed(2)),
    zone: state.zone, zone_label: state.zone ? state.zone.replace(/_/g, ' ') : 'this computer\'s clock (UTC)', today: new Date().toISOString().slice(0, 10),
    day_ends: midnight.getTime() / 1000, left_today: state.day == null ? null : usd(Math.max(0, +(state.day - spent).toFixed(2))),
    coworkers: names.map(name => { const o = state.own[name.toLowerCase()] || {}; return { coworker: name, day: o.day != null ? usd(o.day) : null, job: o.job != null ? usd(o.job) : null, spent_today: usd(+(by[name] || 0).toFixed(2)) }; }),
    recent: state.charges, computer_is_utc: true, zone_set: !!state.zone,
  };
}
function quietView() {
  const h = new Date().getHours() * 60 + new Date().getMinutes();
  const [a, b] = [state.quiet.from, state.quiet.to].map(t => +t.slice(0, 2) * 60 + +t.slice(3));
  const inside = state.quiet.on && (a < b ? (h >= a && h < b) : (h >= a || h < b));
  const words = (t) => { const hh = +t.slice(0, 2), mm = t.slice(3); return `${hh % 12 || 12}${mm !== '00' ? ':' + mm : ''} ${hh < 12 ? 'am' : 'pm'}`; };
  return { on: state.quiet.on, from: state.quiet.from, to: state.quiet.to, now: inside, until: inside ? now() + (((b - h) + 1440) % 1440) * 60 : 0,
           words: `Between ${words(state.quiet.from)} and ${words(state.quiet.to)} nobody asks you anything. A coworker that needs your yes waits until ${words(state.quiet.to)}.`, held: [] };
}
function safe() {
  if (state.stopped) return { tone: 'warn', line: 'Everything is stopped. Nothing can start, leave a room or spend until you say so.', backs: [] };
  return { tone: 'good', line: 'Yes. Coworkers ask first, their commands are fenced in, and the office answers only to you.',
           backs: ['8 of 8 break-out attempts were stopped just now', 'Commands are fenced by Linux (Landlock and seccomp)', PROTECTION.office.sentence, 'Money is asked every time, and no coworker can answer its own question'] };
}
const about = () => ({
  safe: safe(), limits: limitsView(), standing: state.standing, suggest: state.suggest, quiet: quietView(),
  doors: DOORS.map(([kind, name, what]) => ({ kind, name, what, always_asked: kind === 'spend' || kind === 'takeover' })),
  stopped_asking: state.stoppedAsking, protection: PROTECTION, checks: CHECKS(), checked: state.checked, checking: state.checking,
  stopped: state.stopped, logbook: { entries: log().length, seal: seal() },
});

function understand(words) {
  const m = /^\s*(?:let\s+)?([A-Za-z][\w'-]*)\s+(?:may|can|is allowed to)?\s*(.+?)[.!]?\s*$/i.exec(words || '');
  if (!m) return { ok: false, why: 'Start with who, then what they may do. For example: Mara may keep changes in Website.' };
  let [, who, rest] = m;
  rest = rest.replace(/\bwithout asking( me)?( first)?\b/i, '').trim();
  let days = 30; let untilWords = '';
  const forN = /\bfor (\d+|a|one|two) (day|week|month)s?\b/i.exec(rest);
  if (forN) { days = ({ a: 1, one: 1, two: 2 }[forN[1].toLowerCase()] || +forN[1]) * { day: 1, week: 7, month: 30 }[forN[2].toLowerCase()]; rest = rest.replace(forN[0], '').trim(); }
  const until = /\buntil (.+)$/i.exec(rest);
  if (until) { untilWords = until[1]; rest = rest.slice(0, until.index).trim(); const week = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday'].indexOf(untilWords.toLowerCase()); if (week >= 0) days = ((week - new Date().getDay() + 7) % 7) || 7; else { const d = Date.parse(untilWords + (/\d{4}/.test(untilWords) ? '' : ' ' + new Date().getFullYear())); if (!Number.isNaN(d)) days = Math.max(1, Math.ceil((d - Date.now()) / 86400000) + (d < Date.now() ? 365 : 0)); } }
  const verbs = [['spend', /^(spend|pay|buy|trade|swap)\b/i], ['takeover', /^(take over|drive)\b/i], ['keep', /^(keep|save)\b/i], ['publish', /^(publish|put|deploy)\b/i],
    ['send', /^(send|email|post|message)\b/i], ['install', /^install\b/i], ['reach', /^(reach|use the internet|browse|visit|open)\b/i], ['share', /^(use|share|read)\b/i]];
  const hit = verbs.find(([, rx]) => rx.test(rest));
  if (!hit) return { ok: false, why: 'Say what they may do: keep changes, put something online, send, change this computer, use the internet, or use something of yours.' };
  let kind = hit[0];
  if (kind === 'spend') return { ok: false, why: 'Money is always asked, so there is no standing yes for it. Set a limit instead: that is what stops a payment without you.' };
  if (kind === 'takeover') return { ok: false, why: 'Taking over a room is always asked, so there is no standing yes for it.' };
  let after = rest.replace(hit[1], '').replace(/^\s*((its|her|his|their|the|my|any|all)\s+)?(changes|files|work|things|messages?|emails?)\b/i, '').replace(/\bonline\b/i, '').trim();
  const prep = /(?:^|\s)(?:in|into|to|on|at|from|for)\s+(.+)$/i.exec(after);
  let target = (prep ? prep[1] : after).replace(/^(the|my|our)\s+/i, '').trim();
  if (kind === 'share' && /^([a-z0-9-]+\.)+[a-z]{2,}/i.test(target)) kind = 'reach';
  if (!target) return { ok: false, why: { keep: 'Say where: for example, Mara may keep changes in Website.', publish: 'Say what: for example, Otto may put ckBAT Pulse online.', send: 'Say who it goes to: for example, Vera may send to the team list.', install: 'Say what: for example, Kai may install ripgrep.', reach: 'Say which place: for example, Vera may use wikipedia.org.', share: 'Say what: for example, Vera may use the Calendar connector.' }[kind] };
  const capped = days > 90; days = Math.min(days, 90);
  who = who[0].toUpperCase() + who.slice(1);
  const end = now() + days * DAY;
  return { ok: true, coworker: who, kind, target, until: end, capped, sentence: `${SAY[kind](who, target)}, until ${dayWords(end)}.` };
}

const said = (text, more) => demoEmit({ kind: 'trust.rule_changed', text, ...(more || {}) });

export default {
  routes: {
    'GET /cos/trust': about,
    'POST /cos/trust/check': () => {
      state.checking = true;
      setTimeout(() => { state.checking = false; state.checked = now(); demoEmit({ kind: 'trust.checked', text: 'Checked this computer\'s protection. ' + safe().line, data: { failed: 0, passed: 11, untried: 0, tone: 'good' } }); }, 1600);
      return { checking: true };
    },
    'POST /cos/trust/limits': ({ body }) => {
      if ('zone' in body) { state.zone = body.zone || ''; said(`The day now ends at midnight, ${state.zone.replace(/_/g, ' ')}.`); }
      for (const f of ['day', 'job']) {
        if (!(f in body)) continue;
        const v = body[f] == null || body[f] === '' ? null : Number(body[f]);
        if (v != null && !(v >= 0)) return { ok: false, error: 'A limit is a number of dollars, zero or more.' };
        if (body.coworker) {
          const key = body.coworker.toLowerCase();
          state.own[key] = { name: body.coworker, ...(state.own[key] || {}), [f]: v };
          if (state.own[key].day == null && state.own[key].job == null) delete state.own[key];
          said(v == null ? `${body.coworker} no longer has a limit of its own for ${f === 'day' ? 'a day' : 'one job'}.` : `${body.coworker} may now spend $${v.toFixed(2)} in ${f === 'day' ? 'a day' : 'one job'}.`);
        } else { state[f] = v; said(v == null ? `There is no longer a limit for ${f === 'day' ? 'a day' : 'one job'}.` : `Coworkers may now spend $${v.toFixed(2)} in ${f === 'day' ? 'a day' : 'one job'}.`); }
      }
      return { limits: limitsView() };
    },
    'GET /cos/trust/spending': () => ({ day: new Date().toISOString().slice(0, 10), rows: state.charges, by: limitsView().coworkers.map(c => ({ coworker: c.coworker, spent: c.spent_today })), total: limitsView().office_spent_today }),
    'POST /cos/trust/standing/understand': ({ body }) => ({ reading: understand(body.words) }),
    'POST /cos/trust/standing': ({ body }) => {
      let r;
      if (body.words) { r = understand(body.words); if (!r.ok) return { ok: false, error: r.why }; } else r = { coworker: body.coworker, kind: body.kind, target: body.target, until: now() + (body.days || 30) * DAY };
      if (r.kind === 'spend' || r.kind === 'takeover') return { ok: false, error: 'Money and taking over a room are always asked, so there is no standing yes for them.' };
      const made = { id: 'rule_demo' + (++n), coworker: r.coworker, kind: r.kind, target: r.target, until: r.until, made: now(), used: 0, last_used: 0,
                     words: `${SAY[r.kind](r.coworker, r.target)}, until ${dayWords(r.until)}.` };
      state.standing = [made, ...state.standing.filter(s => !(s.coworker === made.coworker && s.kind === made.kind && s.target === made.target))];
      state.suggest = state.suggest.filter(s => !(s.coworker === made.coworker && s.kind === made.kind && s.target === made.target));
      said('You gave a standing permission: ' + made.words, { coworker: made.coworker });
      return { rule: made, standing: state.standing };
    },
    'DELETE /cos/trust/standing/<id>': ({ params }) => {
      const hit = state.standing.find(s => s.id === params.id);
      if (!hit) return { ok: false, error: 'That permission is already gone.' };
      state.standing = state.standing.filter(s => s.id !== params.id);
      said('You took a standing permission back: ' + hit.words, { coworker: hit.coworker });
      return { standing: state.standing };
    },
    'POST /cos/trust/quiet': ({ body }) => {
      for (const f of ['from', 'to']) if (f in body) { if (!/^\d{2}:\d{2}$/.test(body[f])) return { ok: false, error: 'Give the times like 22:00 and 07:00.' }; state.quiet[f] = body[f]; }
      if ('on' in body) state.quiet.on = !!body.on;
      said(state.quiet.on ? 'Quiet hours are on. ' + quietView().words : 'Quiet hours are off.');
      return { quiet: quietView() };
    },
    'POST /cos/trust/ask-now': () => ({ asked: 0 }),
    'POST /cos/trust/ask-again': ({ body }) => {
      state.stoppedAsking = state.stoppedAsking.filter(s => !(s.coworker === body.coworker && s.kind === body.kind));
      said(`You let ${body.coworker[0].toUpperCase() + body.coworker.slice(1)} ask again.`);
      return { stopped_asking: state.stoppedAsking };
    },
    'GET /cos/trust/logbook': ({ query }) => {
      const all = search(query), limit = Math.min(+query.limit || 80, 300);
      const who = [...new Set(log().map(e => e.coworker).filter(Boolean))];
      const rooms = [...new Set(log().map(e => e.room).filter(Boolean))].map(id => ({ id, name: roomName(id) }));
      return { entries: all.slice(0, limit).map(entry), more: all.length > limit, who, rooms, groups: GROUPS.map(([id, name]) => ({ id, name })), seal: seal(), count: log().length };
    },
    'GET /cos/trust/logbook/verify': () => ({ ok: true, days: [], problems: [], events: log().length, seal: seal(), unwatched: 0, sealed: null, checked: now() }),
    'GET /cos/trust/logbook/export': ({ query }) => {
      const rows = search(query).reverse(), stamp = new Date().toISOString().slice(0, 10);
      if (query.format === 'json') return { name: `cafresohq-logbook-${stamp}.json`, type: 'application/json', entries: rows.length, text: JSON.stringify({ what: 'CafresoHQ logbook (preview)', made: new Date().toISOString(), seal: seal(), entries: rows.map(e => ({ event: e })) }, null, 1) };
      const esc = (s) => String(s).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
      const body = rows.map(e => `<tr><td>${new Date(e.at).toLocaleString()}</td><td>${esc(e.coworker || '')}</td><td>${esc(e.text)}</td></tr>`).join('');
      return { name: `cafresohq-logbook-${stamp}.html`, type: 'text/html', entries: rows.length,
               text: `<!doctype html><meta charset="utf-8"><title>CafresoHQ logbook</title><body style="font:15px system-ui;max-width:860px;margin:40px auto"><h1>CafresoHQ logbook (preview)</h1><p>Seal: <code>${seal()}</code></p><table cellpadding="6">${body}</table></body>` };
    },
    'POST /cos/trust/stop-everything': () => {
      state.stopped = { at: now(), jobs: 3, rooms: 2, wallets: 1, notes: [], asks: 0 };
      demoEmit({ kind: 'trust.stopped', text: 'You stopped everything: 3 jobs stopped, 2 rooms paused.', data: { jobs: 3, rooms: 2, notify: true, app: 'trust', tone: 'bad' } });
      return { stopped: state.stopped };
    },
    'POST /cos/trust/resume': () => {
      state.stopped = null;
      demoEmit({ kind: 'trust.started', text: 'You let work start again. Stopped jobs stay stopped until you start them.' });
      return { stopped: null, rooms: 2 };
    },
    'POST /cos/trust/practice': () => ({ ok: false, error: 'The preview cannot raise a new card. The cards on Home are what one looks like.' }),
  },
  events: [
    { kind: 'trust.checked', at: Date.now() - 14 * 60000, text: 'Checked this computer\'s protection. Yes. Coworkers ask first, their commands are fenced in, and the office answers only to you.', data: { failed: 0, passed: 11, untried: 0, tone: 'good' } },
  ],
  start: (emit) => {
    const t = setTimeout(() => {
      const r = state.standing.find(x => x.coworker === 'Mara' && x.kind === 'keep');
      if (!r) return;
      r.used += 1; r.last_used = now();
      emit({ kind: 'door.allowed', text: 'Went ahead: Keep 2 changed files in Website', coworker: 'Mara', room: 'room_pricing',
             data: { door_kind: 'keep', by: 'standing', target: '~/Projects/Website', reason: 'You said so: ' + r.words } });
    }, 45000);
    return () => clearTimeout(t);
  },
};
