"""The crew: many jobs at once, jobs that wait their turn, jobs that repeat, and
agents that hand work to each other.

workbench.py runs one job in one folder. This decides which job starts, and when:

    queue       jobs that could not start yet: every place was taken, another job
                was changing that folder, the job before it was still going, or it
                was asked for at a later time
    schedules   jobs that start by the clock (a cron line and a time zone)
    until       a night shift: when a job ends early, the office asks for the
                next piece of the same work, until that time
    helpers     an agent asks several questions of the folder at once. Each goes
                to a look-only job of its own, and the answers come back
    hand off    an agent passes its unfinished job on, to start when it ends

All of it is in <state>/crew.json, so it outlives the tab and the office. What a
job IS lives in its run file; its 'started' line carries `via` (who asked for
it), `helperOf`, `hops` and `commands`.

Rules that hold whoever asks:
    · an agent never gets another agent more access than it has itself;
    · an AI the person did not pick for this job joins only after their yes, as
      it would be sent what is in the folder;
    · a chain of hand-offs is at most MAX_HOPS long before a person must step in;
    · a job is taken off the list before it starts, so a crash can lose a start
      but never start the same job twice;
    · nothing starts by itself once the day's spending limit is reached.

Two offices may share one state folder (a second window, a deploy overlapping
the old one). Every change is made under a file lock, and only the process
holding crew.lead starts anything.
"""
import contextlib
import copy
import datetime
import json
import os
import pathlib
import re
import threading
import time
import uuid

from workbench import Refused

LIMIT_DEFAULT, LIMIT_MAX = 4, 12
QUEUE_MAX, SCHEDULES_MAX = 100, 50
MAX_HOPS = 3
HELPERS_AT_ONCE = 8              # in the whole office
QUESTIONS_MAX = 4                # in one ask
HELPER_S = 20 * 60
ROUNDS_MAX = 60
SHIFT_MAX_MS = 16 * 3600 * 1000
FAILS_TO_PAUSE = 3
LATE_MS = 10 * 60 * 1000         # later than this counts as missed
TICK_S = 5
MIN_GAP = 5                      # minutes between two starts of one schedule

CARRY_ON = ('Carry on with this job from where it was left. Do the next useful piece and check it. '
            'If nothing useful is left to do, change nothing and answer: NOTHING LEFT.')


def _ms():
    return int(time.time() * 1000)


# ── The clock ────────────────────────────────────────────────────────────────
class BadTime(ValueError):
    """A sentence for the person who typed it."""


class Cron(object):
    """minute hour day month weekday, as cron reads them. Sunday is 0 or 7."""
    FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))

    def __init__(self, line):
        parts = str(line or '').split()
        if len(parts) != 5:
            raise BadTime('A repeat time has five parts: minute, hour, day, month and weekday.')
        sets = [self._field(p, lo, hi) for p, (lo, hi) in zip(parts, self.FIELDS)]
        self.minutes, self.hours, self.days, self.months, week = sets
        self.week = {d % 7 for d in week}
        # cron's own rule: with both a day and a weekday given, either will do.
        self.any_day, self.any_week = parts[2].startswith('*'), parts[4].startswith('*')
        m = sorted(self.minutes)
        gaps = [b - a for a, b in zip(m, m[1:] + [m[0] + 60])]
        if min(gaps) < MIN_GAP:
            raise BadTime('That repeats too often. Leave at least %d minutes between starts.' % MIN_GAP)

    @staticmethod
    def _field(text, lo, hi):
        out = set()
        for piece in text.split(','):
            m = re.match(r'^(\*|\d+(?:-\d+)?)(?:/(\d+))?$', piece)
            if not m:
                raise BadTime('“%s” is not a repeat time this office can read.' % text)
            step = int(m.group(2) or 1)
            if m.group(1) == '*':
                a, b = lo, hi
            elif '-' in m.group(1):
                a, b = map(int, m.group(1).split('-'))
            else:
                a = int(m.group(1))
                b = hi if m.group(2) else a
            if step < 1 or a < lo or b > hi or a > b:
                raise BadTime('“%s” is not a repeat time this office can read.' % text)
            out.update(range(a, b + 1, step))
        return out

    def _on(self, day):
        if day.month not in self.months:
            return False
        d, w = day.day in self.days, day.isoweekday() % 7 in self.week
        return (d and w) if self.any_day or self.any_week else (d or w)

    def after(self, ms, tz=''):
        """The first start later than `ms`, or None when there is none in five years."""
        day = _local(ms, tz).date()
        for _n in range(366 * 5):
            if self._on(day):
                times = [_stamp(day, h, m, tz) for h in self.hours for m in self.minutes]
                later = [t for t in times if t > ms]
                if later:
                    return min(later)
            day += datetime.timedelta(days=1)
        return None


def _zone(tz):
    """None for the computer's own time: also when it has no zone table (Windows)."""
    if tz:
        try:
            import zoneinfo
            return zoneinfo.ZoneInfo(tz)
        except Exception:                                           # noqa: BLE001
            return None
    return None


def _local(ms, tz=''):
    return datetime.datetime.fromtimestamp(ms / 1000, _zone(tz))


def _stamp(day, hour, minute, tz=''):
    """That time of that day in milliseconds. A time the clocks skip in spring
    becomes the hour after it; one that comes twice in autumn is the first."""
    at = datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=_zone(tz))
    return int(at.timestamp() * 1000)


def _clock(text):
    m = re.match(r'^([01]?\d|2[0-3]):([0-5]\d)$', str(text or '').strip())
    if not m:
        raise BadTime('Write the time like 06:00.')
    return int(m.group(1)), int(m.group(2))


def shift_end(text, start_ms, tz=''):
    """'06:00' as the next six o'clock after the start; 0 for no shift."""
    if not text:
        return 0
    h, m = _clock(text)
    day = _local(start_ms, tz).date()
    end = _stamp(day, h, m, tz)
    if end <= start_ms:
        end = _stamp(day + datetime.timedelta(days=1), h, m, tz)
    return min(end, start_ms + SHIFT_MAX_MS)


# ── The book ─────────────────────────────────────────────────────────────────
def _lock_file(f, wait):
    """An operating system lock, gone when its process is. → whether it is ours"""
    try:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            for _n in range(200 if wait else 1):
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    if wait:
                        time.sleep(0.05)
            return False
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        return True
    except OSError:
        return False


class Book(object):
    """crew.json, read and changed whole."""

    def __init__(self, folder):
        self.dir = pathlib.Path(folder)
        self.path = self.dir / 'crew.json'
        self._mine = threading.RLock()
        self._lead = None

    def read(self):
        try:
            with open(str(self.path), 'r', encoding='utf-8') as f:
                doc = json.load(f)
        except FileNotFoundError:
            doc = {}
        except (OSError, ValueError) as e:
            # Never saved over: what is in it may still be saved by hand.
            raise RuntimeError('crew.json cannot be read: %s' % e)
        if not isinstance(doc, dict):
            raise RuntimeError('crew.json cannot be read: it is not a list of jobs')
        for k, v in (('limit', LIMIT_DEFAULT), ('dayLimit', 0), ('queue', []), ('schedules', [])):
            doc.setdefault(k, v)
        return doc

    @contextlib.contextmanager
    def edit(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._mine, open(str(self.dir / 'crew.lock'), 'a+') as f:
            if not _lock_file(f, wait=True):
                raise RuntimeError('crew.json is busy')
            doc = self.read()
            before = copy.deepcopy(doc)
            yield doc
            if doc != before:
                tmp = str(self.path) + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as out:
                    json.dump(doc, out, ensure_ascii=False, indent=1)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(tmp, str(self.path))

    def leads(self):
        """Whether this process is the one that starts things."""
        if self._lead:
            return True
        self.dir.mkdir(parents=True, exist_ok=True)
        f = open(str(self.dir / 'crew.lead'), 'a+')
        if _lock_file(f, wait=False):
            self._lead = f
            return True
        f.close()
        return False


# ── The tools an agent gets ──────────────────────────────────────────────────
def _tool(name, description, props, required):
    return {'type': 'function', 'function': {'name': name, 'description': description, 'parameters': {
        'type': 'object', 'properties': props, 'required': required}}}


_AI = {'type': 'string', 'description': 'Another AI in this office, by name. Leave out to use the same one as you. '
                                        'The person is asked first when you name another.'}
ASK_HELPERS = _tool(
    'ask_helpers', 'Put up to %d separate questions about this folder to helpers who work at the same time. They can '
    'read and search but change nothing, and see only the question, so make each one complete. Use it when reading '
    'a lot of files would slow you down, or for a second opinion.' % QUESTIONS_MAX,
    {'questions': {'type': 'array', 'items': {'type': 'string'}}, 'ai': _AI}, ['questions'])
HAND_OFF = _tool(
    'hand_off', 'Pass what is left of this job to a colleague. They start in this folder when you finish, and see '
    'what was asked and your final answer. Use it when another AI suits the rest better, or a fresh look is needed.',
    {'task': {'type': 'string', 'description': 'What they should do.'}, 'ai': _AI}, ['task'])


class Crew(object):
    """`alert(kind, name, run id)` tells the person's phone. `touch()` keeps a
    hosted office awake. `all_drivers()` lists every AI the office knows."""

    def __init__(self, folder, bench, engine, all_drivers, touch=lambda: None, alert=lambda kind, name, rid: None):
        self.book, self.bench, self.engine, self.store = Book(folder), bench, engine, bench.store
        self.all_drivers, self.touch, self.alert = all_drivers, touch, alert
        self._news = threading.Event()
        self._helping = threading.Semaphore(HELPERS_AT_ONCE)
        try:
            bench.max_live = self._limit(self.book.read()['limit'])
        except RuntimeError as e:                 # the office opens all the same
            print('[crew] %s' % e, flush=True)
        bench.on_finish, bench.more_tools = self.on_finish, self.tools

    @staticmethod
    def _limit(n):
        try:
            return max(1, min(LIMIT_MAX, int(n)))
        except (TypeError, ValueError, OverflowError):
            return LIMIT_DEFAULT

    # ── the loop ─────────────────────────────────────────────────────────────
    def begin(self):
        """Call once the office has picked up the jobs a crash left behind."""
        threading.Thread(target=self._loop, name='crew', daemon=True).start()

    def _loop(self):
        fresh = True
        while True:
            try:
                if not self.bench.closing and self.book.leads():
                    if fresh:
                        self._after_restart()
                        fresh = False
                    self.tick()
            except Exception as e:                                  # noqa: BLE001
                print('[crew] %s: %s' % (type(e).__name__, e), flush=True)
            self._news.wait(TICK_S)
            self._news.clear()

    def _after_restart(self):
        with self.book.edit() as doc:
            for it in doc['queue']:
                if it.pop('starting', 0):
                    it['held'] = 'The office stopped just as this was starting, so it may have run already.'

    def tick(self, now=None):
        now = now or _ms()
        self._due(now)
        doc = self.book.read()
        self.bench.max_live = self._limit(doc['limit'])
        if any(self._soon(it, now) for it in doc['queue']) or \
                any(s['enabled'] and s['nextAt'] and s['nextAt'] - now < 15 * 60 * 1000 for s in doc['schedules']):
            self.touch()
        for qid in [it['id'] for it in doc['queue']]:
            if self.bench.full():
                break
            self._start(qid, now)

    @staticmethod
    def _soon(it, now):
        return not it.get('held') and it.get('notBefore', 0) - now < 15 * 60 * 1000

    # ── schedules ────────────────────────────────────────────────────────────
    def _due(self, now):
        doc = self.book.read()
        if not any(s['enabled'] and s['nextAt'] and s['nextAt'] <= now for s in doc['schedules']):
            return
        busy = self._busy_schedules()
        with self.book.edit() as doc:
            for s in doc['schedules']:
                if not s['enabled'] or not s['nextAt'] or s['nextAt'] > now:
                    continue
                late = now - s['nextAt'] > LATE_MS
                # Moved on in the same write that queues the job: one start, or none.
                self._advance(s, now)
                if late and not s['catchUp']:
                    s['note'] = 'Missed once while the office was off.'
                elif s['id'] in busy or any(self._from(it, s['id']) and not it.get('held') for it in doc['queue']):
                    s['note'] = 'Skipped once: the one before it was still going.'
                elif len(doc['queue']) >= QUEUE_MAX:
                    s['note'] = 'Skipped once: too many jobs were waiting.'
                else:
                    s['note'] = 'Started late, when the office came back.' if late else ''
                    # A start that got stuck (its folder was away, say) makes way for this
                    # one. Left in the list it would hold back every start after it.
                    doc['queue'] = [it for it in doc['queue'] if not self._from(it, s['id'])]
                    doc['queue'].append(self._from_schedule(s, now))

    @staticmethod
    def _from(it, sid):
        return (it['extra'].get('via') or {}).get('id') == sid

    def _busy_schedules(self):
        return {(self.store.summary(r).get('via') or {}).get('id') for r in self.bench.running()} - {None}

    @staticmethod
    def _advance(s, now):
        s['nextAt'] = Cron(s['cron']).after(now, s['tz']) or 0

    def _from_schedule(self, s, now):
        via = {'kind': 'schedule', 'id': s['id'], 'name': s['name']}
        end = shift_end(s['until'], now, s['tz'])
        if end:
            via['until'] = end
        return self._item({k: s.get(k, '') for k in ('prompt', 'driver', 'model', 'cwd', 'access', 'agentId', 'agentName')},
                          {'via': via, 'commands': s['commands']})

    def save_schedule(self, req):
        """Make one, or change the one whose id is given. → (status code, body)"""
        now, sid = _ms(), str(req.get('id') or '')
        old = next((s for s in self.book.read()['schedules'] if s['id'] == sid), None)
        if sid and not old:
            return 404, {'error': 'That repeating job is not there any more.'}
        if old and set(req) <= {'id', 'enabled'} and not req.get('enabled'):
            return self._pause(sid)          # always possible, whatever has happened to its folder or its AI
        want = dict(old or {'access': 'look', 'model': '', 'until': '', 'tz': '', 'commands': [], 'catchUp': True,
                            'enabled': True, 'cwd': ''})
        want.update({k: req[k] for k in ('prompt', 'driver', 'model', 'cwd', 'access', 'cron', 'tz', 'until', 'commands',
                                         'catchUp', 'enabled', 'agentId', 'agentName') if k in req})
        try:
            nxt = Cron(want.get('cron')).after(now, str(want['tz'] or ''))
            if not nxt:
                raise BadTime('That time never comes. Check the day and the month.')
            if want['until']:
                _clock(want['until'])
        except BadTime as e:
            return 400, {'error': str(e)}
        # Its folder is made now, once, not a new one for every start.
        err, p = self.bench.plan({k: want.get(k) for k in ('prompt', 'driver', 'model', 'cwd', 'access')})
        if err:
            return err
        s = {'id': sid or 's_' + uuid.uuid4().hex[:10], 'name': p['prompt'].split('\n')[0][:80], 'prompt': p['prompt'],
             'driver': p['did'], 'model': p['model'], 'cwd': p['cwd'], 'access': p['access'],
             'cron': ' '.join(want['cron'].split()), 'tz': str(want['tz'] or '')[:60], 'until': str(want['until'] or ''),
             'commands': _commands(want['commands']), 'catchUp': bool(want['catchUp']), 'enabled': bool(want['enabled']),
             'agentId': str(want.get('agentId') or '')[:80], 'agentName': str(want.get('agentName') or '').strip()[:80],
             'nextAt': nxt, 'madeAt': (old or {}).get('madeAt') or now, 'fails': 0, 'note': '',
             'lastRun': (old or {}).get('lastRun', '')}
        with self.book.edit() as doc:
            rest = doc['schedules']
            at = next((n for n, x in enumerate(rest) if x['id'] == s['id']), None)
            if at is not None:
                rest[at] = s
            elif sid:
                return 404, {'error': 'That repeating job is not there any more.'}
            elif len(rest) >= SCHEDULES_MAX:
                return 400, {'error': 'There are already %d repeating jobs. Remove one first.' % SCHEDULES_MAX}
            else:
                rest.append(s)
        self._news.set()
        return 200, {'schedule': s}

    def _pause(self, sid):
        with self.book.edit() as doc:
            s = next((x for x in doc['schedules'] if x['id'] == sid), None)
            if not s:
                return 404, {'error': 'That repeating job is not there any more.'}
            s.update(enabled=False, note='')
            doc['queue'] = [it for it in doc['queue'] if not self._from(it, sid) or it.get('starting')]
            out = dict(s)
        return 200, {'schedule': out}

    def drop_schedule(self, sid):
        with self.book.edit() as doc:
            kept = [s for s in doc['schedules'] if s['id'] != sid]
            if len(kept) == len(doc['schedules']):
                return 404, {'error': 'That repeating job is not there any more.'}
            doc['schedules'] = kept
            doc['queue'] = [it for it in doc['queue'] if not self._from(it, sid)]
        return 200, {'ok': True}

    def run_schedule(self, sid):
        """Now, whatever the clock says."""
        if sid in self._busy_schedules():
            return 409, {'error': 'It is already working.'}
        with self.book.edit() as doc:
            s = next((s for s in doc['schedules'] if s['id'] == sid), None)
            if not s:
                return 404, {'error': 'That repeating job is not there any more.'}
            if any(self._from(it, sid) for it in doc['queue']):
                return 409, {'error': 'It is already waiting to start.'}
            it = self._from_schedule(s, _ms())
            it['anyway'] = True
            doc['queue'].insert(0, it)
        self._news.set()
        return 202, {'queued': it['id']}

    # ── the queue ────────────────────────────────────────────────────────────
    @staticmethod
    def _item(req, extra, **more):
        return dict({'id': 'q_' + uuid.uuid4().hex[:10], 'at': _ms(), 'req': req, 'extra': extra,
                     'notBefore': 0, 'after': '', 'held': ''}, **more)

    def submit(self, req):
        """A job the person sent. It starts now if it can and waits if it cannot.
        On top of what workbench takes: startAt (ms), until ('06:00'), tz, commands."""
        now = _ms()
        try:
            start_at = int(req.get('startAt') or 0)
        except (TypeError, ValueError, OverflowError):
            return 400, {'error': 'That start time cannot be read.'}
        if start_at > now + 366 * 86400000:
            return 400, {'error': 'Pick a time within a year.'}
        extra = {'commands': _commands(req.get('commands'))}
        try:
            end = shift_end(req.get('until'), max(now, start_at), str(req.get('tz') or ''))
        except BadTime as e:
            return 400, {'error': str(e)}
        if end:
            extra['via'] = {'kind': 'shift', 'until': end}
        job = {k: req[k] for k in ('prompt', 'driver', 'model', 'cwd', 'access', 'continueFrom', 'agentId', 'agentName')
               if req.get(k) is not None}
        prior = str(job.get('continueFrom') or '')
        doc = self.book.read()
        line = [it for it in doc['queue'] if prior and it['req'].get('continueFrom') == prior]
        why = 'It starts at the time you picked.'
        if start_at <= now and not line:
            code, body = self.bench.start(job, extra)
            if code not in (409, 429):
                return code, body
            why = body['error']
            if body.get('cwd'):
                job['cwd'] = body['cwd']          # the folder made for it, not a second one
        err, p = self.bench.plan(job, later=True)
        if err:
            return err
        job.update(prompt=p['prompt'], driver=p['did'], model=p['model'], access=p['access'], cwd=p['cwd'])
        it = self._item(job, extra, notBefore=start_at if start_at > now else 0, after=line[-1]['id'] if line else '')
        with self.book.edit() as doc:
            if len(doc['queue']) >= QUEUE_MAX:
                return 429, {'error': 'There are already %d jobs waiting. Remove some first.' % QUEUE_MAX}
            doc['queue'].append(it)
        self._news.set()
        return 202, {'queued': it['id'], 'reason': why}

    def _waits(self, it, doc, now):
        """→ (why it does not start yet, whether only a person can move it)"""
        if it.get('held'):
            return it['held'], True
        if it.get('starting'):
            return 'Starting', False
        if it['notBefore'] > now:
            return 'Waiting for its time', False
        if any(o['id'] == it.get('after') for o in doc['queue']):
            return 'After the follow-up before it', False
        prior = it['req'].get('continueFrom')
        if prior:
            try:
                r = self.store.summary(prior)
            except KeyError:
                return 'The job it follows is gone.', True
            if r['status'] == 'running':
                return 'After the job before it', False
            if r['status'] != 'done' and not it.get('anyway'):
                return 'The job before it did not finish, so this waited for you.', True
        if doc['dayLimit'] and not it.get('anyway') and self.spent(now)['cost'] >= doc['dayLimit']:
            return 'Today\'s spending limit is reached', False
        if it['req'].get('access') != 'look' and it['req'].get('cwd') and self.bench.busy(it['req']['cwd']):
            return 'Another job is changing files in that folder', False
        return '', False

    def _start(self, qid, now):
        with self.book.edit() as doc:
            it = next((x for x in doc['queue'] if x['id'] == qid), None)
            if not it:
                return
            why, stuck = self._waits(it, doc, now)
            if stuck and not it['held']:
                it['held'] = why
                self.alert('needs_you', self._name(it), '')
            if why:
                return
            it['starting'] = now
            it = copy.deepcopy(it)
        code, body = 500, {'error': 'The office could not start this. Try again.'}
        try:
            code, body = self.bench.start(it['req'], it['extra'])
        finally:
            with self.book.edit() as doc:
                mine = next((x for x in doc['queue'] if x['id'] == qid), None)
                if code == 202:
                    doc['queue'] = [x for x in doc['queue'] if x['id'] != qid]
                    for x in doc['queue']:
                        if x.get('after') == qid:          # follows the job this became
                            x['after'], x['req']['continueFrom'] = '', body['id']
                    for s in doc['schedules']:
                        if self._from(it, s['id']):
                            s['lastRun'] = body['id']
                elif mine:
                    mine.pop('starting', None)
                    if body.get('cwd'):
                        mine['req']['cwd'] = body['cwd']
                    if code not in (409, 429, 503):        # 503: the next office starts it
                        mine['held'] = body['error']
                        self.alert('stuck', self._name(it), '')

    @staticmethod
    def _name(it):
        return it['req'].get('agentName') or it['req'].get('driver') or ''

    def change(self, qid, what):
        """The person moves a waiting job: start it now, put it first, or drop it."""
        with self.book.edit() as doc:
            it = next((x for x in doc['queue'] if x['id'] == qid), None)
            if not it or it.get('starting'):
                return 404, {'error': 'That job is not waiting any more.'}
            rest = [x for x in doc['queue'] if x['id'] != qid]
            if what == 'start':
                it.update(held='', notBefore=0, anyway=True)
            if what in ('start', 'first'):
                rest.insert(0, it)
            elif what == 'remove':
                for x in rest:
                    if x.get('after') == qid:
                        x['after'] = it.get('after') or ''
            else:
                return 404, {'error': 'not found'}
            doc['queue'] = rest
        self._news.set()
        return 200, {'ok': True}

    def settings(self, req):
        with self.book.edit() as doc:
            try:
                if 'limit' in req:
                    doc['limit'] = self._limit(int(req['limit']))
                if 'dayLimit' in req:
                    dollars = float(req['dayLimit'] or 0)
                    if not 0 <= dollars <= 100000:
                        raise ValueError
                    doc['dayLimit'] = round(dollars, 2)
            except (TypeError, ValueError, OverflowError):
                return 400, {'error': 'That is not a number this office can use.'}
            self.bench.max_live = doc['limit']
            out = {'limit': doc['limit'], 'dayLimit': doc['dayLimit']}
        self._news.set()
        return 200, out

    # ── when a job ends ──────────────────────────────────────────────────────
    def on_finish(self, run):
        via = run.get('via') or {}
        more = self._next_round(run, via)
        good = run['status'] == 'done'
        with self.book.edit() as doc:
            for s in doc['schedules']:
                if s['id'] != via.get('id') or run['status'] == 'cancelled':
                    continue
                s['fails'] = 0 if good else s['fails'] + 1
                if s['fails'] >= FAILS_TO_PAUSE and s['enabled']:
                    s['enabled'] = False
                    s['note'] = 'Paused: it stopped early %d times in a row. Last time: %s' % (s['fails'], run['error'][:200])
            if more:
                doc['queue'].insert(0, more)
        if via and not run.get('helperOf') and not more and run['status'] != 'cancelled':
            self.alert('done' if good else 'stuck', run['agentName'], run['id'])
        self._news.set()

    def _next_round(self, run, via):
        """The next piece of a night shift, or None when the shift is over."""
        n = int(via.get('round') or 1)
        if not via.get('until') or _ms() >= via['until'] or n >= ROUNDS_MAX or run.get('helperOf'):
            return None
        if run['status'] not in ('done', 'out_of_turns') or 'NOTHING LEFT' in run['summary']:
            return None
        if n > 1 and not run['changes']:
            return None                       # a round that changed nothing: it is done, or going in circles
        if self._handed(run['id']):
            return None                       # a colleague has it now
        first = self.store.events(run['id'])[0]
        # Out of steps is not a failure here: the next round is the rest of them.
        return self._item({'prompt': CARRY_ON, 'continueFrom': run['id'], 'driver': run['driver'], 'model': run['model'],
                           'access': run['access'], 'cwd': run['cwd'], 'agentName': run['agentName']},
                          {'via': dict(via, round=n + 1), 'commands': first.get('commands') or []},
                          anyway=run['status'] == 'out_of_turns')

    # ── agents and each other ────────────────────────────────────────────────
    def tools(self, rid, job, drv, model, ask):
        """workbench's `more_tools`. A helper gets none: it answers, it does not delegate."""
        extra = job['extra']
        if extra.get('helperOf'):
            return {}
        agreed = set()

        def colleague(name):
            """→ (driver, model). Another AI is sent what is in this folder, so the person says yes first."""
            wanted = re.sub(r'[^a-z0-9]', '', str(name or '').lower())
            here = {re.sub(r'[^a-z0-9]', '', n.lower()): d for d in self.all_drivers() if d.MANIFEST['id'] != 'hermes'
                    for n in (d.MANIFEST['id'], d.MANIFEST['displayName'])}
            other = here.get(wanted)
            if not wanted or other is drv:
                return drv, model
            ready = other.detect(probe_version=True) if other else {}
            if not other or not ready.get('authenticated') or not ready.get('installed') or \
                    (other.MANIFEST['kind'] != 'cli' and ready.get('version') != 'reachable'):
                raise Refused('%s is not connected in this office. Leave ai out to use the same AI as you.' % name)
            named = (ready.get('models') or [getattr(other, 'DEFAULT_MODEL', '')])[0] if other.MANIFEST['kind'] != 'cli' else ''
            if other.MANIFEST['id'] not in agreed:
                title = other.MANIFEST['displayName']
                ask('bring_in', title, '%s would work in %s and be sent what it reads there.' % (title, job['cwd']))
                agreed.add(other.MANIFEST['id'])
            return other, named

        def ask_helpers(args):
            asked = [str(q).strip() for q in (args.get('questions') if isinstance(args.get('questions'), list) else []) if str(q).strip()]
            if not asked:
                raise Refused('ask_helpers needs questions: a list of complete questions.')
            if len(asked) > QUESTIONS_MAX:
                raise Refused('Ask at most %d questions at once.' % QUESTIONS_MAX)
            who, its_model = colleague(args.get('ai'))
            return self._help(rid, job, who, its_model, asked)

        def hand_off(args):
            task = str(args.get('task') or '').strip()
            if not task:
                raise Refused('hand_off needs task: what they should do.')
            hops = int(extra.get('hops') or 0)
            if hops >= MAX_HOPS:
                raise Refused('This job has already been handed on %d times. Finish, and say what is left for the person.' % hops)
            if self._handed(rid):
                raise Refused('You already handed this on. Finish with a short note for them.')
            who, its_model = colleague(args.get('ai'))
            req = {'prompt': task, 'continueFrom': rid, 'driver': who.MANIFEST['id'], 'model': its_model,
                   'access': job['access'], 'cwd': job['cwd']}
            if who is not drv:
                req['agentId'] = ''       # the yes was for this folder, not for the coworker's memory and connectors
            err, _p = self.bench.plan(req, later=True)
            if err:
                raise Refused(err[1]['error'])
            with self.book.edit() as doc:
                if len(doc['queue']) >= QUEUE_MAX:
                    raise Refused('Too many jobs are waiting already. Finish, and say what is left for the person.')
                doc['queue'].append(self._item(req, {'via': {'kind': 'agent', 'from': rid, 'name': drv.MANIFEST['displayName']},
                                                     'hops': hops + 1}))
            return ('Handed to %s. They start when you finish. Finish now with a short note: what is done, and what is left.'
                    % who.MANIFEST['displayName'])
        return {'ask_helpers': (ASK_HELPERS, ask_helpers), 'hand_off': (HAND_OFF, hand_off)}

    def _handed(self, rid):
        return any((it['extra'].get('via') or {}).get('from') == rid for it in self.book.read()['queue']) or \
            any(self.store.summary(r).get('continues') == rid for r in self.bench.running())

    def _help(self, rid, job, who, model, asked):
        """Each question is a look-only job of its own. → every answer, in order"""
        out = [''] * len(asked)

        def one(n, question):
            while not self._helping.acquire(timeout=0.5):
                if job['stop'].is_set():
                    return
            try:
                code, body = self.bench.start(
                    {'prompt': question, 'driver': who.MANIFEST['id'], 'model': model, 'cwd': job['cwd'], 'access': 'look'},
                    {'helperOf': rid})
                if code != 202:
                    out[n] = 'No answer: %s' % body['error']
                    return
                until = time.time() + HELPER_S
                while self.bench.owns(body['id']):
                    if job['stop'].wait(0.2) or time.time() > until:
                        self.bench.cancel(body['id'])
                        if job['stop'].is_set():
                            return
                        out[n] = 'No answer: it took too long.'
                        return
                evs = self.store.events(body['id'])
                said = [e['text'] for e in evs if e.get('type') == 'reply' and (e.get('text') or '').strip()]
                end = evs[-1]
                out[n] = (said[-1] if said else '(no answer)')[:12000 // len(asked)]
                if end.get('status') != 'done':
                    out[n] += '\n(It did not finish. %s)' % (end.get('error') or '')
            except Exception as e:                                  # noqa: BLE001
                print('[crew] helper: %s: %s' % (type(e).__name__, e), flush=True)
                out[n] = out[n] or 'No answer: something went wrong in the office.'
            finally:
                self._helping.release()
        crew = [threading.Thread(target=one, args=(n, q), name='helper', daemon=True) for n, q in enumerate(asked)]
        for t in crew:
            t.start()
        for t in crew:
            t.join()
        if job['stop'].is_set():
            raise Refused('stopped')
        return '\n\n'.join('ANSWER %d (%s)\n%s' % (n + 1, asked[n][:120], a) for n, a in enumerate(out))

    # ── the board ────────────────────────────────────────────────────────────
    def _runs(self):
        for rid in self.store.ids():
            try:
                yield self.store.summary(rid)
            except KeyError:
                continue

    def spent(self, now=None, all_runs=None):
        """Since midnight here: what each AI did and what it cost."""
        now = now or _ms()
        start = _stamp(_local(now).date(), 0, 0)
        by = {}
        for r in (self._runs() if all_runs is None else all_runs):
            if not r['startedAt'] or r['startedAt'] < start:
                continue
            row = by.setdefault((r.get('driver') or '', r.get('billing') or 'unknown'),
                                {'jobs': 0, 'tokens': 0, 'cost': 0.0, 'known': True})
            row['jobs'] += 1
            row['tokens'] += r['tokens'] or 0
            row['cost'] += r.get('cost') or 0
            row['known'] = row['known'] and bool(r.get('costKnown', not r['tokens']))
        rows = [dict(v, driver=d, billing=b, cost=round(v['cost'], 4)) for (d, b), v in by.items()]
        rows.sort(key=lambda r: (-r['cost'], -r['tokens']))
        return {'cost': round(sum(r['cost'] for r in rows), 4), 'known': all(r['known'] for r in rows),
                'tokens': sum(r['tokens'] for r in rows), 'jobs': sum(r['jobs'] for r in rows), 'by': rows}

    def view(self):
        now, doc = _ms(), self.book.read()
        every = list(self._runs())
        by_id = {r['id']: r for r in every}
        queue = []
        for it in doc['queue']:
            why, stuck = self._waits(it, doc, now)
            queue.append({'id': it['id'], 'at': it['at'], 'startAt': it['notBefore'], 'why': why or 'Waiting for a free place',
                          'needsYou': stuck, 'via': it['extra'].get('via') or {},
                          **{k: it['req'].get(k) or '' for k in ('prompt', 'driver', 'model', 'cwd', 'access', 'continueFrom', 'agentName')}})
        plans = []
        for s in doc['schedules']:
            last = by_id.get(s['lastRun'])
            plans.append(dict(s, last={k: last[k] for k in ('id', 'status', 'startedAt', 'waiting')} if last else None))
        return {'now': sorted((r for r in every if r['status'] == 'running'), key=lambda r: r['startedAt']),
                'queue': queue, 'schedules': plans, 'limit': self._limit(doc['limit']), 'limitMax': LIMIT_MAX,
                'dayLimit': doc['dayLimit'], 'today': self.spent(now, every)}


def _commands(rows):
    """Exact commands the person said yes to beforehand."""
    if isinstance(rows, str):
        rows = rows.splitlines()
    return [str(c).strip()[:500] for c in (rows if isinstance(rows, list) else []) if str(c).strip()][:20]
