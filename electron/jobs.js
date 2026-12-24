/**
 * Watches the office's jobs from outside the page, so a person hears about a
 * job that finished or needs a yes while the window is hidden or closed.
 *
 * Reads GET /runs, the same list Home shows. No Electron in here, so it can be
 * checked with plain node.
 */
'use strict';

const { EventEmitter } = require('events');

const BUSY_MS = 2000;
const QUIET_MS = 6000;
const NEXT_ROUND_MS = 30000;

const stateOf = run => (run.status === 'running' ? (run.waiting ? 'waiting' : 'running') : 'over');

/**
 * Events:
 *   'needs'  (run)               a job is waiting for a yes or no
 *   'over'   (run)               a job ended by itself (not stopped by the person)
 *                                A night shift is many jobs in a row, each going on
 *                                from the last: only the end of the row is news.
 *   'counts' ({running,waiting}) running counts the waiting ones too
 */
class JobsWatch extends EventEmitter {
  constructor({ list, now = Date.now }) {
    super();
    this.list = list;          // async () => runs, or throws when the office is away
    this.now = now;
    this.since = now();
    this.known = null;         // id -> state, null until the first look
    this.held = new Map();     // id -> {run, until}: a round that may have a next one
    this.counts = { running: 0, waiting: 0 };
    this.timer = null;
    this.stopped = false;
  }

  start() { this.stopped = false; this.tick(); }

  stop() { this.stopped = true; clearTimeout(this.timer); }

  async tick() {
    clearTimeout(this.timer);
    try { this.look(await this.list()); } catch (_) { /* away: look again */ }
    if (this.stopped) return;
    this.timer = setTimeout(() => this.tick(), this.counts.running ? BUSY_MS : QUIET_MS);
    if (this.timer.unref) this.timer.unref();
  }

  look(all) {
    // Helpers belong to the job that asked for them, which is in the list too.
    const runs = all.filter(r => !r.helperOf);
    const next = new Map(runs.map(r => [r.id, stateOf(r)]));
    if (this.known) {
      for (const run of runs) {
        const was = this.known.get(run.id), is = next.get(run.id);
        if (was === is) continue;
        // Never seen and already over: news only if it began while watching.
        if (was === undefined && is === 'over' && !(run.startedAt >= this.since)) continue;
        if (is === 'waiting') this.emit('needs', run);
        else if (is === 'over' && run.status !== 'cancelled') this.ended(run);
      }
    }
    for (const [id, { run, until }] of this.held) {
      const next = runs.some(r => r.continues === id);
      if (!next && this.now() < until) continue;
      this.held.delete(id);
      if (!next) this.emit('over', run);
    }
    this.known = next;
    const states = [...next.values()];
    const counts = { running: states.filter(s => s !== 'over').length, waiting: states.filter(s => s === 'waiting').length };
    if (counts.running !== this.counts.running || counts.waiting !== this.counts.waiting) {
      this.counts = counts;
      this.emit('counts', counts);
    }
  }

  ended(run) {
    const more = run.via && run.via.until > this.now() && ['done', 'out_of_turns'].includes(run.status);
    if (more) this.held.set(run.id, { run, until: this.now() + NEXT_ROUND_MS });
    else this.emit('over', run);
  }
}

const short = (text, max) => {
  const line = String(text || '').trim().split('\n')[0];
  return line.length > max ? `${line.slice(0, max - 1).trimEnd()}…` : line;
};

/** What the notification says: which job, then what happened to it. */
function noticeFor(kind, run) {
  const title = short(run.prompt, 60) || 'A job';
  if (kind === 'needs') return { title, body: 'Needs a yes or no from you.' };
  const n = (run.changes || []).length;
  const files = n ? ` ${n} ${n === 1 ? 'file' : 'files'} changed.` : '';
  switch (run.status) {
    case 'done': return { title, body: `Done.${files}` };
    case 'out_of_turns': return { title, body: `Ran out of steps before it finished.${files}` };
    case 'interrupted': return { title, body: `Interrupted before it finished.${files}` };
    default: return { title, body: `Stopped: ${short(run.error, 120) || 'something went wrong'}` };
  }
}

/** One line for the tray. */
function countsLine({ running, waiting }) {
  if (!running) return 'No jobs running';
  const working = running - waiting;
  return [working && `${working} ${working === 1 ? 'job' : 'jobs'} working`, waiting && `${waiting} ${waiting === 1 ? 'needs' : 'need'} you`]
    .filter(Boolean).join(', ');
}

module.exports = { JobsWatch, noticeFor, countsLine };
