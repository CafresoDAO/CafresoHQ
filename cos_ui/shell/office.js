/* What the whole desktop knows about the office at a glance: who is working,
   what waits for the person, what was spent today. Read from the routes in
   docs/os/CONTRACTS.md; when a piece is missing the desktop still stands, and
   says less. */
import { useEffect, useMemo, useRef, useState } from 'react';
import * as api from '../kernel/api.js';

const FROM_EVENT = {
  'job.queued': 'waiting', 'job.started': 'working', 'job.step': 'working', 'job.recovered': 'working',
  'job.handed_over': 'working', 'job.needs_you': 'asks', 'job.done': 'done', 'job.failed': 'failed', 'job.stopped': 'stopped',
};
const BUSY = { working: 0, asks: 0, waiting: 1, paused: 1 };
const isMoney = (m) => m && typeof m.amount === 'number';

/* Jobs that wait on the person without a door card of their own. */
export function jobsThatAsk(work, doors) {
  const carded = new Set(doors.map(d => d.job).filter(Boolean));
  return ((work && work.jobs) || []).filter(j => j.state === 'asks' && !carded.has(j.id));
}

/* Everyone the office knows about, busiest first:
   [{ name, role, state, job, title, brain, room }] */
export function peopleOf(work, events, doors) {
  const by = new Map();
  const jobs = new Map(((work && work.jobs) || []).concat((work && work.waiting) || []).map(j => [j.id, j]));
  if (work && Array.isArray(work.coworkers)) {
    for (const c of work.coworkers) {
      const job = jobs.get(c.job) || null;
      by.set(c.name, { name: c.name, role: c.role || '', state: c.state || (job ? job.state : ''), job: c.job || '',
                       title: job ? job.title : '', brain: c.brain || (job ? job.brain : ''), room: job ? job.room || '' : '' });
    }
  } else {
    for (const ev of events) {
      if (!ev.coworker) continue;
      const p = by.get(ev.coworker) || { name: ev.coworker, role: '', state: '', job: '', title: '', brain: '', room: '' };
      const s = FROM_EVENT[ev.kind];
      if (s) { p.state = s; p.job = ev.job || p.job; p.room = ev.room || p.room; p.title = (ev.data && ev.data.title) || p.title; }
      by.set(ev.coworker, p);
    }
  }
  for (const d of doors) {
    if (!d.coworker) continue;
    const p = by.get(d.coworker) || { name: d.coworker, role: '', state: '', job: d.job || '', title: '', brain: '', room: d.room || '' };
    p.state = 'asks'; p.asks = d.title;
    by.set(d.coworker, p);
  }
  return [...by.values()].sort((a, b) => (BUSY[a.state] ?? 2) - (BUSY[b.state] ?? 2));
}

export function useOffice({ events, doors, about }) {
  const [work, setWork] = useState(null);
  const [trust, setTrust] = useState(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const pieces = (about.pieces || []).join(',');
  const last = events.length ? events[events.length - 1] : null;
  const lastWork = last && /^(job|budget|door|room)\./.test(last.kind) ? last.id : '';
  const lastMoney = last && /^(trust|budget|wallet)\.|^job\.(done|failed|stopped)$/.test(last.kind) ? last.id : '';

  useEffect(() => {
    /* Ask only an office that has the piece: a missing one is not an error. */
    if (!pieces.split(',').includes('runtime')) { setWork(null); return undefined; }
    let t = 0;
    const load = () => api.get('/cos/work').then(j => { if (alive.current) setWork(j); }, () => { if (alive.current) setWork(null); });
    t = setTimeout(load, lastWork ? 250 : 0);
    const every = setInterval(load, 20000);
    return () => { clearTimeout(t); clearInterval(every); };
  }, [pieces, lastWork]);
  useEffect(() => {
    if (!pieces.split(',').includes('trust')) { setTrust(null); return undefined; }
    const t = setTimeout(() => api.get('/cos/trust').then(j => { if (alive.current) setTrust(j); }, () => { if (alive.current) setTrust(null); }), lastMoney ? 400 : 0);
    return () => clearTimeout(t);
  }, [pieces, lastMoney]);

  return useMemo(() => {
    const people = peopleOf(work, events, doors);
    const jobs = (work && work.jobs) || [];
    const limits = (trust && trust.limits) || (work && work.limits) || null;
    return {
      work, people,
      working: work ? jobs.filter(j => j.state === 'working').length : people.filter(p => p.state === 'working').length,
      waiting: work ? ((work.waiting || []).length || jobs.filter(j => j.state === 'waiting').length) : 0,
      needs: doors.length + jobsThatAsk(work, doors).length,
      spent: limits && isMoney(limits.spent_today) ? limits.spent_today : null,
      dayLimit: limits && isMoney(limits.day) && limits.day.amount > 0 ? limits.day : null,
    };
  }, [work, trust, events, doors]);
}
