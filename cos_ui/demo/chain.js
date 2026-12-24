/* Preview answers for the chain piece: wallets and what is online.
   The same shapes as cos/chain.py and cos/chain_online.py. Nothing here reaches
   the Internet Computer; pressing things changes this page's own little world. */
import { demoEmit } from './index.js';

const MIN = 60000, now = Date.now();
const WALLET = 'w3gef-eqbai-caaaa-aaaap-qcjla-cai';
const cmd = (method, args) => `icp canister call ${WALLET} ${method} '${args}' -n ic`;
const num = (n) => String(+Number(n).toFixed(8));

const links = [
  { id: 'bankingbrave', name: 'BankingBrave', url: 'https://obsidian.computer/?open=bankingbrave', text: 'The exchange. Swap and hold tokens yourself there, with your own wallet.' },
  { id: 'desktop', name: 'Obsidian.Computer', url: 'https://obsidian.computer/', text: 'Your desktop on the Internet Computer. Apps you put online can be opened from it.' },
];
const holds = [
  { who: 'You', what: 'The wallet itself, its limits and lists, and every yes over a limit. Your key stays in your own wallet or tool and is never typed here.' },
  { who: 'The Internet Computer', what: 'The keys that sign payments. They are split across its computers, so no single computer ever holds one.' },
  { who: 'This office', what: 'One identity for each coworker. It can ask for a payment from that coworker’s account and freeze it, and nothing else.' },
  { who: 'A coworker', what: 'Nothing. It asks the office, the office asks you, and the wallet checks the limits again by itself.' },
];

let payId = 41;
const pay = (coworker, amount, symbol, to, state, minsAgo, extra = {}) => ({
  id: ++payId, at: now - minsAgo * MIN, coworker, token: symbol, symbol, amount, amount_text: num(amount), to, note: '', kind: 'transfer',
  state, why: '', reference: '', by_owner: false, ...extra });
const waitingStep = (name, id) => ({
  title: 'Let it through, or say no',
  text: `This is over ${name}’s limit, so only you can decide. Run one of these in your own terminal, signed in as the wallet’s owner.`,
  command: cmd('approve', `(${id} : nat64)`), command_no: cmd('reject', `(${id} : nat64)`) });
const unfreezeStep = (name) => ({ title: `Unfreeze ${name}`, text: 'Only you can release the brake. Run this in your own terminal, signed in as the wallet’s owner.',
  command: cmd('unfreeze', `(opt "${name}")`) });
const addStep = (name, identity) => ({ title: `Add ${name} to your wallet`,
  text: `Run this in your own terminal, signed in as the wallet’s owner. It tells your wallet which identity may ask for payments from ${name}’s account.`,
  command: cmd('add_coworker', `("${name}", principal "${identity}")`) });

const big = pay('Otto', 40, 'ckUSDC', 'BankingBrave exchange', 'waiting', 26, { note: 'Swap for cycles before the weekend', why: 'Over the limit for one payment.' });
big.step = waitingStep('Otto', big.id);

const coworkers = [
  { name: 'Otto', state: 'ready', frozen: false, evm_address: '0x7a3f09c2b41de86f5c0a9b7e2d4418c3a65f12bd', account: '01', identity: 'k2fjn-…', waiting: 1, wallet_frozen: false,
    holds: [{ token: 'ICP', symbol: 'ICP', stock: false, amount: 12.4, amount_text: '12.4' }, { token: 'ckUSDC', symbol: 'ckUSDC', stock: false, amount: 86.5, amount_text: '86.5' },
            { token: 'ETH on Base', symbol: 'ETH', stock: false, amount: 0.031, amount_text: '0.031' }],
    limits: [{ token: 'ICP', symbol: 'ICP', stock: false, per_payment: 2, per_day: 5, spent_today: 1.5 },
             { token: 'ckUSDC', symbol: 'ckUSDC', stock: false, per_payment: 25, per_day: 100, spent_today: 82 },
             { token: 'ETH on Base', symbol: 'ETH', stock: false, per_payment: 0.01, per_day: 0.02, spent_today: 0 }],
    may_hold: ['ICP', 'ckUSDC', 'ETH'],
    destinations: [{ label: 'Cycles fund', where: 'the Internet Computer' }, { label: 'BankingBrave exchange', where: 'the Internet Computer' }, { label: 'Hosting bill', where: 'another chain' }],
    history: [big, pay('Otto', 1.5, 'ICP', 'Cycles fund', 'paid', 95, { note: 'Cycles for ckBAT Pulse' }), pay('Otto', 25, 'ckUSDC', 'BankingBrave exchange', 'paid', 180, { kind: 'approve' }),
              pay('Otto', 57, 'ckUSDC', 'Cycles fund', 'paid', 300, { by_owner: true }), pay('Otto', 3, 'ICP', 'An address off the list', 'refused', 1500, { why: 'That destination is not on Otto’s list.' })] },
  { name: 'Mara', state: 'ready', frozen: false, evm_address: '', account: '02', identity: 'p4wse-…', waiting: 0, wallet_frozen: false,
    holds: [{ token: 'ICP', symbol: 'ICP', stock: false, amount: 0, amount_text: '0' }, { token: 'ckUSDC', symbol: 'ckUSDC', stock: false, amount: 40, amount_text: '40' }],
    limits: [{ token: 'ckUSDC', symbol: 'ckUSDC', stock: false, per_payment: 10, per_day: 30, spent_today: 0 }],
    may_hold: ['ckUSDC'], destinations: [{ label: 'Picture library', where: 'the Internet Computer' }],
    history: [pay('Mara', 6, 'ckUSDC', 'Picture library', 'paid', 2900, { note: 'Three pictures for the pricing page' })] },
  { name: 'Vera', state: 'no_account', why: 'Vera has no account yet. The office makes an identity for Vera first; then you add it in your wallet.' },
  { name: 'Kai', state: 'frozen', frozen: true, evm_address: '', account: '04', identity: 'zt7ha-…', waiting: 0, wallet_frozen: false,
    holds: [{ token: 'ICP', symbol: 'ICP', stock: false, amount: 1, amount_text: '1' }],
    limits: [{ token: 'ICP', symbol: 'ICP', stock: false, per_payment: 0.5, per_day: 1, spent_today: 0 }],
    may_hold: ['ICP'], destinations: [{ label: 'Cycles fund', where: 'the Internet Computer' }], history: [], step: unfreezeStep('Kai') },
];
const asks = [];
const byName = (name) => coworkers.find(c => c.name.toLowerCase() === String(name).toLowerCase());

const wallets = () => ({
  state: 'ready', address: WALLET, network: 'ic', holds, links, asks: [...asks].reverse(), coworkers,
  steps: [
    { id: 'make', who: 'you', done: true, title: 'Make your wallet', text: 'The wallet is a small program of your own on the Internet Computer. You install it with your own sign-in, so you are its only owner. This office cannot make it for you, because whoever makes it owns it.' },
    { id: 'connect', who: 'you', done: true, title: 'Tell this office where it is', text: 'Paste the wallet’s address here. An address is public: it lets the office read, never spend.' },
    { id: 'accounts', who: 'both', done: true, title: 'Give each coworker an account', text: 'The office makes an identity for the coworker. You add that identity to your wallet, so the wallet knows who may ask.' },
    { id: 'limits', who: 'you', done: true, title: 'Set limits and put something in', text: 'You choose what each coworker may hold, how much it may pay at once and in a day, and where to. Then you send it what it should work with.' },
  ],
  tokens: [{ token: 'ICP', symbol: 'ICP', stock: false, where: 'the Internet Computer' }, { token: 'ckUSDC', symbol: 'ckUSDC', stock: false, where: 'the Internet Computer' },
           { token: 'ETH on Base', symbol: 'ETH', stock: false, where: 'another chain' }, { token: 'TSLA on Robinhood Chain', symbol: 'TSLA', stock: true, where: 'another chain' }],
  chains: ['Base', 'Robinhood Chain'],
  stock: { listed: ['TSLA'], on: false, open_for: [],
    text: 'Stock tokens are switched off, so no coworker can move one. Only you can switch them on, by name, and only where the law where you live allows it.',
    step: { title: 'Switch stock tokens on', text: 'Do this only if holding these is allowed where you live. Name each token; the wallet writes down that you did.',
            command: cmd('set_stock_gate', '(true, vec { "TSLA on Robinhood Chain" })') } },
  cycles: { amount: 3400000000000, trillions: 3.4, days: null, low: false, text: '3.4 trillion cycles to pay for running the wallet.' },
});

function finish(ask, allow) {
  const c = byName(ask.coworker);
  const what = `Pay ${ask.amount_text} ${ask.symbol} from ${c.name}’s wallet to ${ask.to}`;
  const say = (kind, text, tone) => demoEmit({ kind, text, coworker: c.name, data: { amount: ask.amount, currency: ask.symbol, to: ask.to, notify: true, app: 'wallets', tone } });
  if (!allow) {
    Object.assign(ask, { state: 'refused', why: 'You said no, so nothing was paid.' });
    return say('wallet.refused', `Not paid: ${what}. You said no.`, 'warn');
  }
  const lim = c.limits.find(l => l.symbol === ask.symbol);
  const row = pay(c.name, ask.amount, ask.symbol, ask.to, 'paid', 0, { note: ask.note });
  if (!lim) {
    Object.assign(row, { state: 'refused', why: `${c.name} has no allowance for ${ask.symbol}.` });
    Object.assign(ask, { state: 'refused', why: row.why });
    c.history.unshift(row);
    return say('wallet.refused', `Not paid: ${what}. ${row.why}`, 'warn');
  }
  if (ask.amount > lim.per_payment || lim.spent_today + ask.amount > lim.per_day) {
    Object.assign(row, { state: 'waiting', why: 'Over the limit.', step: waitingStep(c.name, row.id) });
    c.history.unshift(row); c.waiting += 1;
    Object.assign(ask, { state: 'waiting', why: `This is over ${c.name}’s limit, so it waits in your wallet. Only you can let it through there.` });
    return say('wallet.waiting', `${c.name} wants to pay ${ask.amount_text} ${ask.symbol} to ${ask.to}, which is over its limit. It waits for you in your wallet.`, 'warn');
  }
  lim.spent_today = +(lim.spent_today + ask.amount).toFixed(8);
  const held = c.holds.find(h => h.symbol === ask.symbol);
  if (held) { held.amount = Math.max(0, +(held.amount - ask.amount).toFixed(8)); held.amount_text = num(held.amount); }
  c.history.unshift(row);
  Object.assign(ask, { state: 'paid', why: 'Paid.' });
  return say('wallet.paid', `${c.name} paid ${ask.amount_text} ${ask.symbol} to ${ask.to}.`, 'good');
}

/* ── Online ─────────────────────────────────────────────────────────────── */
const T = 1e12;
const cyc = (trillions, days, name) => ({ amount: trillions * T, trillions, days, low: days < 30,
  text: days < 30 ? `${trillions.toFixed(1)} trillion cycles left: about ${days} days before ${name} stops. Cycles pay for keeping it online, so add some soon.`
    : days > 730 ? `${trillions.toFixed(1)} trillion cycles, enough to stay online for years.`
      : `${trillions.toFixed(1)} trillion cycles, enough to stay online for about ${days} days.` });
const apps = [
  { id: 'app_ckbat', name: 'ckBAT Pulse', where: 'In your folder Projects', room: '', parts: ['backend', 'web'], address: 'https://x2ojg-ciaaa-aaaab-qadba-cai.icp0.io',
    at: now - 3 * 86400000, error: '', state: 'online', cycles: cyc(4.8, 412, 'ckBAT Pulse'), can: true, why: '' },
  { id: 'app_cycles', name: 'Cycles calculator', where: 'In your folder Projects', room: '', parts: ['web'], address: 'https://qsgjb-riaaa-aaaaa-aaaga-cai.icp0.io',
    at: now - 41 * 86400000, error: '', state: 'online', cycles: cyc(0.6, 9, 'Cycles calculator'), can: true, why: '' },
  { id: 'app_board', name: 'Agent board', where: 'In your folder Projects', room: '', parts: ['backend', 'web'], address: 'https://fl5mh-daaaa-aaaap-qkmea-cai.icp0.io',
    at: now - 12 * 86400000, error: '', state: 'online', cycles: cyc(2.1, 188, 'Agent board'), can: true, why: '' },
  { id: 'app_ckuni', name: 'ckUNI tracker', where: 'In your folder Projects', room: '', parts: [], address: '', at: 0, error: '', state: 'not_online', cycles: null, can: true, why: '' },
  { id: 'app_website', name: 'Website', where: 'In a coworker’s room', room: 'room_pricing', parts: [], address: '', at: 0, error: '', state: 'in_a_room', cycles: null, can: false,
    why: 'This is still in a coworker’s room. Keep the room’s changes first; then it can go online from your own folder.' },
];
const online = () => ({ tool: { ok: true, who: 'me', why: '', steps: [] }, through: 'folders', network: 'ic', apps, links });

function goOnline(app, allow) {
  if (!allow) {
    Object.assign(app, { state: app.address ? 'online' : 'not_online', asking: '', can: true });
    return demoEmit({ kind: 'app.not_online', text: `${app.name} did not go online. You said no, so nothing went online.`, data: { app: 'online', name: app.name } });
  }
  Object.assign(app, { state: 'going_online', asking: '' });
  demoEmit({ kind: 'app.going_online', text: `${app.name} is on its way to the Internet Computer.`, data: { app: 'online', name: app.name } });
  setTimeout(() => {
    const fresh = !app.address;
    Object.assign(app, { state: 'online', can: true, at: Date.now(), parts: app.parts.length ? app.parts : ['web'],
      address: app.address || 'https://oa7fk-maaaa-aaaam-abgka-cai.icp0.io', cycles: fresh ? cyc(2.0, 365, app.name) : app.cycles });
    demoEmit({ kind: 'app.put_online', text: `${app.name} is online.`, data: { app: 'online', name: app.name, address: app.address, notify: true, tone: 'good' } });
  }, 3500);
  return null;
}

export default {
  routes: {
    'GET /cos/chain': () => ({ wallet: { connected: true, can_read: true, network: 'ic' }, online: { through: 'folders', tool: online().tool }, desk: true, links, holds }),
    'GET /cos/chain/wallets': wallets,
    'POST /cos/chain/wallets/connect': wallets,
    'POST /cos/chain/wallets/<coworker>/account': ({ params }) => {
      const c = byName(params.coworker);
      if (!c) return { ok: false, error: 'That is not a coworker’s name.' };
      const identity = 'h5aet-waaaa-aaaab-qaamq-cai'.replace(/a/g, () => 'abcdefghijkmnp'[Math.floor(Math.random() * 14)]);
      Object.assign(c, { state: 'waiting_for_you', identity, why: `Your wallet does not know ${c.name} yet. Only you can add a coworker to it.`, step: addStep(c.name, identity) });
      setTimeout(() => {      // in the preview the owner's step is taken for you a little later
        Object.assign(c, { state: 'ready', frozen: false, evm_address: '', account: '03', waiting: 0, wallet_frozen: false, step: undefined, why: undefined,
          holds: [{ token: 'ckUSDC', symbol: 'ckUSDC', stock: false, amount: 0, amount_text: '0' }], limits: [], may_hold: [], destinations: [], history: [] });
        demoEmit({ kind: 'wallet.made', text: `${c.name} has a wallet of its own now.`, coworker: c.name, data: { notify: true, app: 'wallets', tone: 'good' } });
      }, 9000);
      return { coworker: c };
    },
    'POST /cos/chain/wallets/<coworker>/pay': ({ params, body }) => {
      const c = byName(params.coworker);
      if (!c || !c.limits) return { ok: false, error: `${params.coworker} has no wallet yet.` };
      const amount = Number(body.amount);
      if (!(amount > 0)) return { ok: false, error: 'An amount is more than nothing.' };
      if (c.frozen) return { ok: false, error: `${c.name}’s wallet is frozen, so nothing can leave it. Only you can unfreeze it.` };
      const dest = c.destinations.find(d => d.label === body.to);
      if (!dest) return { ok: false, error: `"${body.to}" is not on ${c.name}’s list of places it may pay. Only you can add one, in your own wallet.` };
      const ask = { id: 'ask_' + Math.random().toString(16).slice(2, 10), at: Date.now(), state: 'asking', why: '', coworker: c.name, symbol: body.token, to: dest.label,
        amount, amount_text: num(amount), note: body.note || '', title: `Pay ${num(amount)} ${body.token} from ${c.name}’s wallet to ${dest.label}` };
      asks.push(ask);
      demoEmit({ kind: 'door.asked', text: 'Waiting for your yes: ' + ask.title, coworker: c.name, data: { door_kind: 'spend', amount, currency: body.token, target: dest.label } });
      return { ask };
    },
    'POST /cos/chain/wallets/<coworker>/answer': ({ body }) => {       // preview only: the yes that the office's door would carry
      const ask = asks.find(a => a.id === body.ask && a.state === 'asking');
      if (!ask) return { ok: false, error: 'That has already been answered.' };
      finish(ask, !!body.allow);
      return { ask };
    },
    'POST /cos/chain/wallets/<coworker>/limits': ({ params, body }) => {
      const c = byName(params.coworker);
      const each = Number(body.per_payment), day = Number(body.per_day);
      if (!(each > 0) || !(day > 0)) return { ok: false, error: 'An amount is more than nothing.' };
      if (each > day) return { ok: false, error: 'One payment cannot be more than the whole day’s limit.' };
      return { step: { title: `Change ${c.name}’s limit for ${body.token}`,
        text: `Limits live in your wallet, and only its owner can change them. This office cannot, and neither can ${c.name}. Run this in your own terminal, signed in as the wallet’s owner. It sets ${body.token} to ${num(each)} a payment and ${num(day)} a day, and keeps ${c.name}’s other limits as they are.`,
        command: cmd('set_limits', `("${c.name}", vec { record { token = "${body.token}"; per_payment = ${Math.round(each * 1e8)} : nat; per_day = ${Math.round(day * 1e8)} : nat } })`),
        after: 'The new limit shows here as soon as your wallet has it.' } };
    },
    'POST /cos/chain/wallets/<coworker>/freeze': ({ params }) => {
      const c = byName(params.coworker);
      Object.assign(c, { state: 'frozen', frozen: true, step: unfreezeStep(c.name) });
      demoEmit({ kind: 'wallet.frozen', text: `${c.name}’s wallet is frozen. Nothing can leave it until you unfreeze it.`, coworker: c.name, data: { notify: true, app: 'wallets', tone: 'warn' } });
      return { coworker: c };
    },
    'GET /cos/chain/online': online,
    'POST /cos/chain/online/<id>/put-online': ({ params }) => {
      const app = apps.find(a => a.id === params.id);
      if (!app) return { ok: false, error: 'That app has gone.' };
      if (!app.can) return { ok: false, error: app.why || `${app.name} cannot go online from here yet.` };
      Object.assign(app, { state: 'waiting', can: false, asking: app.address ? `Put the new version of ${app.name} online` : `Put ${app.name} online` });
      demoEmit({ kind: 'door.asked', text: 'Waiting for your yes: ' + app.asking, data: { door_kind: 'publish' } });
      return { app };
    },
    'POST /cos/chain/online/<id>/answer': ({ params, body }) => {     // preview only
      const app = apps.find(a => a.id === params.id && a.state === 'waiting');
      if (!app) return { ok: false, error: 'That has already been answered.' };
      goOnline(app, !!body.allow);
      return { app };
    },
  },
  events: [
    { kind: 'wallet.paid', text: 'Otto paid 1.5 ICP to Cycles fund.', coworker: 'Otto', at: now - 95 * MIN, data: { amount: 1.5, currency: 'ICP', to: 'Cycles fund' } },
    { kind: 'wallet.waiting', text: 'Otto wants to pay 40 ckUSDC to BankingBrave exchange, which is over its limit. It waits for you in your wallet.', coworker: 'Otto', at: now - 26 * MIN, data: { amount: 40, currency: 'ckUSDC' } },
    { kind: 'app.cycles_low', text: 'Cycles calculator is running low. About 9 days before it stops.', at: now - 12 * MIN, data: { app: 'online', name: 'Cycles calculator' } },
    { kind: 'app.put_online', text: 'ckBAT Pulse is online.', at: now - 3 * 86400000, data: { app: 'online', name: 'ckBAT Pulse' } },
  ],
  start: (emit) => {
    const t = setTimeout(() => {          // a while after the page opens, Mara needs pictures and asks
      const mara = byName('Mara');
      if (mara.frozen || asks.some(a => a.coworker === 'Mara' && a.state === 'asking')) return;
      const ask = { id: 'ask_mara', at: Date.now(), state: 'asking', why: '', coworker: 'Mara', symbol: 'ckUSDC', to: 'Picture library', amount: 4, amount_text: '4',
        note: 'Two pictures for the pricing page', title: 'Pay 4 ckUSDC from Mara’s wallet to Picture library' };
      asks.push(ask);
      emit({ kind: 'door.asked', text: 'Waiting for your yes: ' + ask.title, coworker: 'Mara', data: { door_kind: 'spend', amount: 4, currency: 'ckUSDC', target: 'Picture library', notify: true, app: 'wallets' } });
    }, 30000);
    return () => clearTimeout(t);
  },
};
