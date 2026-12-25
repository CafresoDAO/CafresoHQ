#!/usr/bin/env python3
"""Repeating and night jobs (cos/runtime_repeats.py), with the clock in our hands.

One start for each time, never two at once, none while everything is stopped, a
pause after three failures, and a night job that goes on in the same room until
the time is up or nothing is left. No office, no AI, no browser.

Run: python3 scripts/test_a_repeating_job_starts_on_time_and_a_night_job_goes_on.py
"""
import datetime
import os
import pathlib
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cos                                              # noqa: E402
from cos.runtime_repeats import Repeats                 # noqa: E402

fails = []


def check(name, ok, got=''):
    print('  %s %s%s' % ('ok  ' if ok else 'FAIL', name, '' if ok else '  : %r' % (got,)))
    if not ok:
        fails.append(name)


class Book(object):
    """As much of the runtime as repeating jobs use."""
    crew = None

    def __init__(self, folder):
        self.lock, self.n, self.said, self.folder = threading.RLock(), 0, [], folder
        self.doc = {'jobs': {}, 'repeats': [], 'hold': False}

    def new_id(self, kind):
        self.n += 1
        return '%s_%d' % (kind, self.n)

    def a_project(self, p):
        if p and not os.path.isdir(p):
            raise cos.Problem('The office cannot work in that project. Open its folder to the office first.')
        return p

    def _fresh_folder(self, title):
        return tempfile.mkdtemp(dir=self.folder)

    def _project_name(self, p):
        return os.path.basename(p or '')

    def _save(self):
        pass

    _touch = _save

    def new_job(self, prompt, **k):
        job = dict(k, id=self.new_id('job'), prompt=prompt, state='waiting', at=0, summary='', changes=0, room='', cwd='')
        self.doc['jobs'][job['id']] = job
        return job

    def queue(self, job, quiet=False):
        pass

    def emit(self, kind, text, job=None, **d):
        self.said.append(text)


def at(day, h, m=0):
    return int(datetime.datetime(2026, 12, day, h, m, tzinfo=datetime.timezone.utc).timestamp() * 1000)


def refused(fn):
    try:
        fn()
    except cos.Problem as e:
        return str(e)
    return ''


with tempfile.TemporaryDirectory() as tmp:
    rt = Book(tmp)
    reps = Repeats(rt)
    jobs = rt.doc['jobs']
    end = lambda j, state='done', **k: j.update(state=state, ended=1, **k)      # noqa: E731
    base = {'prompt': 'Look at the site', 'project': tmp, 'tz': 'UTC'}

    r = reps.save(dict(base, every='weekdays', at='08:00'), at(25, 7))          # a Friday
    check('the first start is today at eight', r['next'] == at(25, 8), r['next'])
    reps.tick(at(25, 7, 59))
    check('nothing starts early', not jobs)
    reps.tick(at(25, 8))
    reps.tick(at(25, 8, 1))
    check('one start, not two', len(jobs) == 1, jobs)
    check('the next one skips the weekend', r['next'] == at(28, 8), r['next'])
    check('looking only, in no room', [(j['access'], j['use_room']) for j in jobs.values()] == [('look', False)])
    reps.tick(at(28, 8))
    check('it does not start again while the last one is going', len(jobs) == 1 and 'still going' in r['note'], r)
    end(list(jobs.values())[0])
    rt.doc['hold'] = True
    reps.tick(at(29, 8))
    check('nor while everything is stopped', len(jobs) == 1 and 'stopped' in r['note'], r)
    rt.doc['hold'] = False
    reps.tick(at(30, 11))
    check('a start the office slept through happens late, and says so', len(jobs) == 2 and 'late' in r['note'], r)
    for n in range(3):
        reps.tick(at(30, 12))
        end([j for j in jobs.values()][-1], 'failed')
        reps.tick(at(30, 12, 1))
        if n < 2:
            reps.start(r['id'], at(30, 12, 2))
    check('three failures in a row pause it, and the person is told', not r['on'] and any('paused' in s for s in rt.said), r)
    reps.switch(r['id'], True, at(30, 13))
    check('switched on again, it has a next start', r['on'] and r['next'] == at(31, 8), r)

    changed = reps.save({'id': r['id'], 'every': 'week', 'day': 0, 'at': '09:30'}, at(25, 7))
    check('changing when keeps the job', changed['prompt'] == base['prompt'] and changed['says'] == 'Every Sunday at 09:30' and changed['next'] == at(27, 9, 30), changed)
    reps.drop(r['id'])
    check('and it can be removed', rt.doc['repeats'] == [])

    # The night.
    jobs.clear()
    r = reps.save(dict(base, prompt='Fix the small things', every='once', at='22:00', until='06:00', changes=True), at(25, 18))
    reps.tick(at(25, 22))
    first = list(jobs.values())[0]
    check('a night job ends at six', first['until'] == at(26, 6) and first['use_room'], first)
    check('once means once', not r['on'] and not r['next'], r)
    first.update(room='room_1', cwd='/room')
    end(first, summary='Fixed two.', changes=2)
    check('it goes on after the first piece', reps.goes_on(first, 'done', at(25, 23)))
    second = list(jobs.values())[-1]
    check('in the same room, knowing the whole job', second['room'] == 'room_1' and 'Fix the small things' in second['prompt'] and second['after'] == [first['id']], second)
    end(second, summary='Fixed one more.', changes=1)
    check('out of steps is not the end of it', reps.goes_on(second, 'out_of_turns', at(26, 1)))
    third = list(jobs.values())[-1]
    check('the job is not told twice over', third['prompt'].count('Fix the small things') == 1 and third['prompt'].count('Carry on') == 1, third['prompt'])
    end(third, summary='NOTHING LEFT', changes=1)
    check('nothing left ends it', not reps.goes_on(third, 'done', at(26, 2)))
    third.update(summary='Looked again.', changes=0)
    check('so does a piece that changed nothing', not reps.goes_on(third, 'done', at(26, 2)))
    third.update(changes=1)
    check('so does the time', not reps.goes_on(third, 'done', at(26, 6)))
    check('and a failure', not reps.goes_on(third, 'failed', at(26, 2)))

    # What cannot be.
    check('a time that is no time is refused', 'like 06:00' in refused(lambda: reps.save(dict(base, at='25:00'), 0)))
    check('a job with no words is refused', bool(refused(lambda: reps.save({'prompt': ' '}, 0))))
    check('a folder that is not ours is refused', bool(refused(lambda: reps.save(dict(base, project='/nowhere/at/all'), 0))))
    check('every hour until a time makes no sense', bool(refused(lambda: reps.save(dict(base, every='hour', until='06:00'), 0))))
    own = reps.save({'prompt': 'Read the news', 'every': 'day', 'at': '07:00', 'changes': True}, at(25, 1))
    job = reps.start(own['id'], at(25, 2))
    check('with no project it has one folder of its own, and works there freely', job['project'] == own['project'] and job['access'] == 'auto' and not job['use_room'], job)
    check('the screen does not call that folder a project', reps.view()[-1]['project'] == '' or reps.view()[0]['project'] == '', reps.view())

print('\n%s' % ('%d FAILED' % len(fails) if fails else 'all good'))
sys.exit(1 if fails else 0)
