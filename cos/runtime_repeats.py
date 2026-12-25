"""Jobs that come back by themselves: every day, every week, every hour, or
once tonight. Part of the runtime piece (cos/runtime.py), which owns the book.

A start is an ordinary job, so it has the same coworker, room, limits and page
as one started by hand. With an end time ("until 06:00") a finished job goes on
with the next useful piece, in the same room, until that time or until nothing
is left to do. Repeating jobs made in the old office are listed too, and can be
paused, started or removed here.
"""
import crew
import cos
from cos import runtime_words as words

ACTIVE = ('waiting', 'working', 'asks', 'paused')
MOST = 40
EVERY = {'day': '%d %d * * *', 'weekdays': '%d %d * * 1-5', 'once': '%d %d * * *'}
DAYS = ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday')


def _when(b):
    """→ (cron line, what it says). `b` is {every, at, day}."""
    every, day = str(b.get('every') or 'day'), b.get('day')
    try:
        h, m = crew._clock(b.get('at') or '08:00')
        clock = '%02d:%02d' % (h, m)
        if every == 'hour':
            return '%d * * * *' % m, 'Every hour, at %d minutes past' % m if m else 'Every hour'
        if every == 'week':
            d = int(day if day is not None else 1)
            if not 0 <= d <= 6:
                raise ValueError(day)
            return '%d %d * * %d' % (m, h, d), 'Every %s at %s' % (DAYS[d], clock)
        if every not in EVERY:
            raise ValueError(every)
        return EVERY[every] % (m, h), {'day': 'Every day at ', 'weekdays': 'Monday to Friday at ', 'once': 'Once, at '}[every] + clock
    except crew.BadTime as e:
        raise cos.Problem(str(e))
    except (TypeError, ValueError):
        raise cos.Problem('Pick how often it should start.')


class Repeats(object):
    def __init__(self, rt):
        self.rt = rt

    def _need(self, rid):
        r = next((r for r in self.rt.doc['repeats'] if r['id'] == rid), None)
        if r is None:
            raise cos.Problem('That repeating job is not here any more.', 404)
        return r

    def save(self, b, now):
        """Make one, or change the one whose id is given."""
        rt = self.rt
        with rt.lock:
            old = dict(self._need(b['id'])) if b.get('id') else None
            if old is None and len(rt.doc['repeats']) >= MOST:
                raise cos.Problem('There are already %d repeating jobs. Remove one first.' % MOST)
        want = dict(old or {'every': 'day', 'at': '08:00', 'day': 1, 'until': '', 'tz': '', 'coworker': '', 'project': '', 'changes': False})
        want.update({k: b[k] for k in ('prompt', 'coworker', 'project', 'changes', 'every', 'at', 'day', 'until', 'tz') if k in b})
        prompt = str(want.get('prompt') or '').strip()
        if not prompt:
            raise cos.Problem('Say what the job is.')
        cron, says = _when(want)
        until = str(want['until'] or '').strip()
        if until:
            try:
                crew._clock(until)
            except crew.BadTime as e:
                raise cos.Problem(str(e))
            if want['every'] == 'hour':
                raise cos.Problem('A job that starts every hour cannot also keep going until a time.')
            says += ', and keeps going until ' + until
        tz = str(want['tz'] or '')[:60]
        project = rt.a_project(want['project'])
        title = words.title_of(prompt)[:80]
        # A folder of its own, made once, not a new one for every start.
        own = bool(old and old.get('own') and project == old['project'])
        if not project:
            project, own = rt._fresh_folder(title), True
        r = {'id': old['id'] if old else rt.new_id('rep'), 'title': title, 'prompt': prompt[:20000], 'coworker': str(want['coworker'] or '')[:60],
             'project': project, 'own': own, 'changes': bool(want['changes']), 'every': want['every'], 'at': want['at'], 'day': want['day'],
             'until': until, 'tz': tz, 'cron': cron, 'says': says, 'on': True, 'next': crew.Cron(cron).after(now, tz) or 0,
             'made': old['made'] if old else now, 'last': old['last'] if old else '', 'counted': old['counted'] if old else '', 'fails': 0, 'note': ''}
        with rt.lock:
            rows = rt.doc['repeats']
            at = next((n for n, x in enumerate(rows) if x['id'] == r['id']), None)
            if at is None:
                rows.append(r)
            else:
                rows[at] = r
            rt._save()
        return r

    def switch(self, rid, on, now):
        rt = self.rt
        with rt.lock:
            r = self._need(rid)
            r.update(on=bool(on), note='', fails=0, next=(crew.Cron(r['cron']).after(now, r['tz']) or 0) if on else 0)
            rt._save()

    def drop(self, rid):
        rt = self.rt
        with rt.lock:
            rt.doc['repeats'].remove(self._need(rid))
            rt._save()

    def _going(self, r):
        return next((j for j in self.rt.doc['jobs'].values() if j.get('repeat') == r['id'] and j['state'] in ACTIVE), None)

    def start(self, rid, now):
        """One start. Refuses while the one before it is still going."""
        rt = self.rt
        with rt.lock:
            r = self._need(rid)
            if self._going(r):
                raise cos.Problem('It is already going.')
        # In a project it works in a room. In a folder of its own there is nothing to protect.
        job = rt.new_job(r['prompt'], coworker=r['coworker'], project=r['project'], title=r['title'], use_room=r['changes'] and not r['own'],
                         access='look' if not r['changes'] else 'auto' if r['own'] else '', repeat=r['id'],
                         until=crew.shift_end(r['until'], now, r['tz']))
        with rt.lock:
            r['last'] = job['id']
            rt._save()
        rt.queue(job)
        return job

    def tick(self, now):
        rt = self.rt
        with rt.lock:
            rows = list(rt.doc['repeats'])
            hold = rt.doc['hold']
        for r in rows:
            with rt.lock:
                last = rt.doc['jobs'].get(r['last'])
                if last and last['state'] in ('done', 'failed') and r['counted'] != last['id']:
                    r['counted'] = last['id']
                    r['fails'] = r['fails'] + 1 if last['state'] == 'failed' else 0
                    if r['fails'] >= crew.FAILS_TO_PAUSE and r['on']:
                        r.update(on=False, next=0, note='Paused: it did not work %d times in a row.' % r['fails'])
                        rt.emit('job.step', '“%s” is paused, because it did not work %d times in a row.' % (r['title'], r['fails']),
                                notify=True, app='work', place='repeats', tone='bad')
                    rt._touch()
                if not r['on'] or not r['next'] or r['next'] > now:
                    continue
                late = now - r['next'] > crew.LATE_MS
                # Moved on before the job is made: one start, or none.
                r['next'] = 0 if r['every'] == 'once' else crew.Cron(r['cron']).after(now, r['tz']) or 0
                r['on'] = r['every'] != 'once'
                r['note'] = 'Started late, when the office came back.' if late else ''
                if hold:
                    r['note'] = 'Did not start, because everything was stopped.'
                elif self._going(r):
                    r['note'] = 'Skipped once: the one before it was still going.'
                rt._save()
                if hold or self._going(r):
                    continue
            try:
                self.start(r['id'], now)
            except cos.Problem as e:
                with rt.lock:
                    r['note'] = 'Did not start: %s' % e
                    rt._save()

    def goes_on(self, job, status, now):
        """The next piece of a job that has until a time. → whether there is one"""
        rt = self.rt
        n = int(job.get('round') or 1)
        if not job.get('until') or now >= job['until'] or n >= crew.ROUNDS_MAX or status not in ('done', 'out_of_turns'):
            return False
        if 'NOTHING LEFT' in job['summary'] or (n > 1 and not job['changes']):
            return False                      # finished, or going in circles
        nxt = rt.new_job('%s\n\nThe job is:\n%s' % (crew.CARRY_ON, job.get('whole') or job['prompt']), coworker=job['coworker'],
                         project=job['project'], use_room=job['use_room'], after=[job['id']], access=job['access'], title=job['title'],
                         repeat=job.get('repeat', ''), until=job['until'])
        with rt.lock:
            nxt.update(round=n + 1, whole=job.get('whole') or job['prompt'], room=job.get('room', ''),
                       cwd=job.get('cwd', '') if job.get('room') else '')
            r = next((r for r in rt.doc['repeats'] if r['id'] == nxt['repeat']), None)
            if r:
                r['last'] = nxt['id']
            rt._save()
        rt.queue(nxt, quiet=True)
        return True

    # ── what a screen is given ───────────────────────────────────────────────
    def view(self):
        rt = self.rt
        out = []
        with rt.lock:
            for r in rt.doc['repeats']:
                last = rt.doc['jobs'].get(r['last'])
                out.append({k: r[k] for k in ('id', 'title', 'prompt', 'coworker', 'changes', 'every', 'at', 'day', 'until', 'says', 'on', 'next', 'note')})
                out[-1].update(project='' if r['own'] else r['project'], project_name=rt._project_name(r['project']), from_office=False,
                               last={'id': last['id'], 'state': last['state'], 'at': last.get('ended') or last.get('started') or last['at'],
                                     'says': last.get('error') or last.get('summary') or ''} if last else None)
        try:
            theirs = rt.crew.view()['schedules'] if rt.crew is not None else []
        except Exception:                                           # noqa: BLE001
            theirs = []
        for s in theirs:
            out.append({'id': s['id'], 'title': words.title_of(s['prompt'])[:80], 'prompt': s['prompt'], 'coworker': '', 'changes': s['access'] != 'look',
                        'says': 'Made in the old office', 'on': s['enabled'], 'next': s['nextAt'] if s['enabled'] else 0, 'note': words.plain(s.get('note')),
                        'project': s['cwd'], 'project_name': rt._project_name(s['cwd']), 'from_office': True, 'last': None})
        out.sort(key=lambda r: (not r['on'], r['next'] or 0))
        return out

    def _theirs(self, rid):
        c = self.rt.crew
        return c is not None and rid.startswith('s_') and any(s['id'] == rid for s in c.view()['schedules'])

    def act(self, rid, what, now):
        if self._theirs(rid):
            c = self.rt.crew
            code, body = c.drop_schedule(rid) if what == 'remove' else c.run_schedule(rid) if what == 'start' else \
                c.save_schedule({'id': rid, 'enabled': what == 'on'})
            if code >= 400:
                raise cos.Problem(words.plain(body.get('error')), code)
        elif what == 'remove':
            self.drop(rid)
        elif what == 'start':
            self.start(rid, now)
        elif what in ('on', 'off'):
            self.switch(rid, what == 'on', now)
        else:
            raise cos.Problem('That is not something a repeating job can do.', 404)
