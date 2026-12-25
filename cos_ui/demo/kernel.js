/* Preview answers for the kernel's own routes, and for doors. */
import { demoEmit } from './index.js';

const doors = [
  { id: 'door_keep1', door: 'door_keep1', approval: 'ce_demo1', kind: 'keep', title: 'Keep 6 changed files in Website',
    detail: 'Mara rebuilt the pricing page in her room and the tests pass.\n\nChanged: pricing.html, pricing.css, 3 pictures, package.json',
    coworker: 'Mara', job: 'job_pricing', room: 'room_pricing', target: '~/Projects/Website', at: Date.now() / 1000 - 180 },
  { id: 'door_spend1', door: 'door_spend1', approval: 'ce_demo2', kind: 'spend', title: 'Swap 5 ICP for ckUSDC',
    detail: 'Otto wants to top up the cycles fund for the 4 apps he looks after. Price now: 1 ICP is about 4.12 ckUSDC.',
    coworker: 'Otto', job: 'job_cycles', room: '', target: 'Otto’s wallet on the Internet Computer', amount: 5, currency: 'ICP', at: Date.now() / 1000 - 40 },
];

export default {
  routes: {
    'GET /cos/about': () => ({ version: '2.0.0-preview', pieces: ['brains', 'chain', 'doors', 'kit', 'machine', 'rooms', 'runtime', 'trust', 'watch'], problems: {} }),
    'GET /cos/events/recent': () => ({ events: [] }),
    'GET /cos/doors': () => ({ waiting: doors, kinds: ['keep', 'publish', 'send', 'spend', 'install', 'reach', 'share', 'takeover'] }),
    'POST /cos/demo/doors/<id>/answer': ({ params, body }) => {
      const i = doors.findIndex(d => d.id === params.id);
      if (i < 0) return { ok: false, error: 'That card has already been answered.' };
      const [d] = doors.splice(i, 1);
      demoEmit({ kind: body.allow ? 'door.allowed' : 'door.refused', text: (body.allow ? 'You said yes: ' : 'You said no: ') + d.title,
                 coworker: d.coworker, job: d.job, room: d.room, data: { door: d.id, door_kind: d.kind, by: 'person' } });
      return {};
    },
  },
  events: doors.map(d => ({ kind: 'door.asked', text: 'Waiting for your yes: ' + d.title, coworker: d.coworker, job: d.job, room: d.room,
                            at: d.at * 1000, data: { door: d.id, door_kind: d.kind, approval: d.approval, target: d.target, amount: d.amount, currency: d.currency, detail: d.detail, title: d.title } })),
};
