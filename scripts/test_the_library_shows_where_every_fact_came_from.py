#!/usr/bin/env python3
"""One fact at a time (cos/kit_facts.py), on real files.

What must hold:
  · a fact says who wrote it, in which job and when; one typed into the file
    by hand says that nobody recorded it
  · the person says it differently, forgets it, moves it on or off the
    always-in-mind list, or gives it to the team, a coworker or a project, and
    everything else in the file stays exactly as it was
  · any of that can be put back, unless it has been changed again since
  · a job's brief is kept: which facts it was told, and each fact says which
    jobs were told it
  · an AI with no tools keeps something by writing "Remember: ...", and one
    with tools uses library_save and library_find
  · a password is refused on every way in
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='facts-test-')
LIB, STATE = os.path.join(TMP, 'Library'), os.path.join(TMP, 'state')
os.makedirs(os.path.join(STATE, 'memory'))
os.environ['CAFRESOHQ_VAULT'] = LIB
os.environ.pop('CAFRESOHQ_MEMORY_DIR', None)
with open(os.path.join(STATE, 'memory', 'agents.json'), 'w') as f:
    json.dump([{'id': 'a-mara', 'name': 'Mara', 'role': 'Web builder'}, {'id': 'a-kai', 'name': 'Kai', 'role': 'Tests'}], f)

import cos                  # noqa: E402
from cos import kit         # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('  : %s' % (detail,) if detail and not cond else ''))
    if not cond:
        FAILS.append(name)


def disk(rel):
    try:
        with open(os.path.join(LIB, *rel.split('/')), encoding='utf-8') as fh:
            return fh.read()
    except OSError:
        return None


def by_hand(rel, text):
    full = os.path.join(LIB, *rel.split('/'))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, 'w', encoding='utf-8') as fh:
        fh.write(text)
    k.pieces['kit']._k(k).lib.paths(fresh=True)


asked = []


def new_approval(payload):
    e = dict(payload, id='a%d' % len(asked), decision=None, reason='', event=threading.Event())
    asked.append(e)
    return e


k = cos.Kernel(STATE, cos.Office(new_approval=new_approval, drop_approval=lambda a: None, within_allowed=lambda p: True)).load(('doors', 'kit'))


def get(route, **q):
    return k.call('GET', route, q)


def post(route, **body):
    return k.call('POST', route, body=body)


def facts(who):
    return get('/cos/kit/facts', who=who)[1]['facts']


def fact(who, part):
    return next((f for f in facts(who) if part in f['text']), None)


MARA = 'coworker:Mara'
try:
    print('\nWhere it came from')
    kit.remember(k, 'Mara', 'Prices are in whole euros.', job='job_1')
    kit.remember(k, 'Mara', 'Team moved from 19 to 24 euros.', topic='Pricing history', job='job_1')
    f = fact(MARA, 'whole euros')
    check('a fact says who wrote it, in which job, and when', f['by'] == 'Mara' and f['job'] == 'job_1' and time.time() * 1000 - f['at'] < 60000, f)
    n = fact(MARA, '19 to 24')
    check('a fact under a topic says which, and its date is not part of it', n['topic'] == 'Pricing history' and not n['always']
          and n['text'] == 'Team moved from 19 to 24 euros.' and len(n['date']) == 10, n)
    by_hand('Agents/Mara/MEMORY.md', '# Mara\n\nA line above the list.\n\n- Prices are in whole euros.\n- Two lines\n  that are one fact.\n- Typed by hand.\n')
    check('typed into the file by hand: shown, and nobody is named', fact(MARA, 'Typed by hand')['by'] == '')
    check('a fact keeps its origin when the file around it is changed by hand', fact(MARA, 'whole euros')['job'] == 'job_1')
    check('a bullet over two lines is one fact', fact(MARA, 'Two lines')['text'] == 'Two lines that are one fact.')
    check('without a name, everything in the Library is listed', len(get('/cos/kit/facts')[1]['facts']) == len(facts(MARA)))

    print('\nChanging one')
    f = fact(MARA, 'whole euros')
    st, o = post('/cos/kit/facts/change', who=MARA, id=f['id'], text='Prices are in whole euros, with no cents.')
    check('it is said differently, and only that line changed', st == 200 and disk('Agents/Mara/MEMORY.md') ==
          '# Mara\n\nA line above the list.\n\n- Prices are in whole euros, with no cents.\n- Two lines\n  that are one fact.\n- Typed by hand.\n', disk('Agents/Mara/MEMORY.md'))
    g = fact(MARA, 'no cents')
    check('who first wrote it stays with it, and that it was changed', g['id'] == o['id'] and g['by'] == 'Mara' and g['job'] == 'job_1' and g['changed'] > 0, g)
    st, o = post('/cos/kit/facts/change', who=MARA, id=f['id'], text='Again')
    check('a fact that is no longer there is refused in a sentence', st == 400 and 'any more' in o['error'])
    st, o = post('/cos/kit/facts/change', who=MARA, id=g['id'], text='the password is hunter2secret99')
    check('a password is refused', st == 400 and 'never saved' in o['error'])
    st, o = post('/cos/kit/facts/change', who=MARA, id=g['id'], text='x' * 5000)
    check('more than fits is refused, and nothing changed', st == 400 and fact(MARA, 'no cents') is not None)
    n = fact(MARA, '19 to 24')
    post('/cos/kit/facts/change', who=MARA, id=n['id'], text='Team moved from 19 to 24 euros in December.')
    check('a fact in a note keeps its date and heading', disk('Agents/Mara/notes/pricing-history.md').split('\n')[2] == n['date']
          and disk('Agents/Mara/notes/pricing-history.md').startswith('# Pricing history\n'))

    print('\nForgetting, and putting back')
    h = fact(MARA, 'Typed by hand')
    st, o = post('/cos/kit/facts/forget', who=MARA, id=h['id'])
    check('it is out of the file', st == 200 and 'Typed by hand' not in disk('Agents/Mara/MEMORY.md') and 'Two lines' in disk('Agents/Mara/MEMORY.md'))
    c = get('/cos/kit/changes')[1]['changes'][0]
    check('the change is listed with what it took away', c['what'] == 'forgotten' and c['gone'][0]['text'] == 'Typed by hand.' and c['by'] == 'person', c)
    st, o = post('/cos/kit/changes/%s/undo' % c['id'])
    check('and can be put back', st == 200 and '- Typed by hand.' in disk('Agents/Mara/MEMORY.md'))
    st, o = post('/cos/kit/changes/%s/undo' % c['id'])
    check('once', st == 400)
    changed = next(c for c in get('/cos/kit/changes')[1]['changes'] if c['what'] == 'changed' and 'no cents' in c['new'][0]['text'])
    post('/cos/kit/changes/%s/undo' % changed['id'])
    check('a rewording is put back as it was', fact(MARA, 'no cents') is None and fact(MARA, 'whole euros')['text'] == 'Prices are in whole euros.')
    post('/cos/kit/memory', who=MARA, text='- Only this.')
    whole = get('/cos/kit/changes')[1]['changes'][0]
    check('a whole list rewritten is one change', len(whole['gone']) >= 3 and len(whole['new']) == 1)
    post('/cos/kit/changes/%s/undo' % whole['id'])
    check('and comes back whole', {'Prices are in whole euros.', 'Typed by hand.'} <= {f['text'] for f in facts(MARA)} and fact(MARA, 'Only this') is None)

    print('\nWho may know it, and when')
    f = fact(MARA, 'whole euros')
    st, o = post('/cos/kit/facts/always', who=MARA, id=f['id'], on=False, topic='Money')
    f = fact(MARA, 'whole euros')
    check('off the always list, under a topic', st == 200 and not f['always'] and f['topic'] == 'Money' and 'whole euros' not in disk('Agents/Mara/MEMORY.md') and f['by'] == 'Mara', f)
    post('/cos/kit/facts/always', who=MARA, id=f['id'], on=True)
    check('and on again; the empty note is gone', fact(MARA, 'whole euros')['always'] and disk('Agents/Mara/notes/money.md') is None)
    st, o = post('/cos/kit/facts/give', who=MARA, id=f['id'], to='team')
    t = fact('team', 'whole euros')
    check('given to every coworker: in the team notes, no longer only Mara\'s', st == 200 and t and fact(MARA, 'whole euros') is None and t['id'] == o['id'])
    check('it still says Mara wrote it', t['by'] == 'Mara' and t['job'] == 'job_1')
    c = get('/cos/kit/changes')[1]['changes'][0]
    post('/cos/kit/changes/%s/undo' % c['id'])
    check('giving it can be put back', fact('team', 'whole euros') is None and fact(MARA, 'whole euros') is not None)
    f = fact(MARA, 'whole euros')
    post('/cos/kit/facts/give', who=MARA, id=f['id'], to='project:Website')
    check('or it belongs to a project', fact('project:Website', 'whole euros') is not None)
    by_hand('Team/MEMORY.md', '- ' + 'y' * 3990 + '\n')
    f = fact('project:Website', 'whole euros')
    st, o = post('/cos/kit/facts/give', who='project:Website', id=f['id'], to='team')
    check('a full list refuses, and nothing is lost', st == 400 and 'full' in o['error'] and fact('project:Website', 'whole euros') is not None)
    st, o = post('/cos/kit/facts/give', who='project:Website', id=f['id'], to='../etc')
    check('a place that is not a memory is refused', st == 400)
    by_hand('Team/MEMORY.md', '- Nothing goes online without a yes.\n')

    print('\nWhat a job was told')
    text = kit.brief(k, 'Mara', job='job_2', about='Change the pricing history on the website', project='Website')
    st, o = get('/cos/kit/jobs/job_2')
    told = {f['text']: f for f in o['told']['facts']}
    check('the job\'s own list says exactly what was in its brief', 'Prices are in whole euros.' in told and 'Nothing goes online without a yes.' in told
          and 'Team moved from 19 to 24 euros in December.' in told and all(t in ' '.join(text.split()) for t in told), list(told))
    f = fact('team', 'without a yes')
    check('and the fact says which jobs were told it', f['used'] == 1 and f['jobs'][0]['id'] == 'job_2')
    kit.brief(k, 'Mara', job='job_2', about='the same job, tried again')
    check('a job tried again is one job', fact('team', 'without a yes')['used'] == 1)
    kit.brief(k, 'Mara', about='only looking')
    check('looking at a brief counts as nothing', fact('team', 'without a yes')['used'] == 1)
    post('/cos/kit/facts/forget', who='team', id=f['id'])
    o = get('/cos/kit/jobs/job_2')[1]
    check('a fact forgotten since is still in what the job was told, and marked', any(f['text'].startswith('Nothing goes') and not f['still'] for f in o['told']['facts']))
    check('a job nobody briefed says so', get('/cos/kit/jobs/job_x')[1]['told'] is None)

    print('\nHow a coworker writes in it')
    said = ('The page is done.\n\nRemember: Pictures go through the squoosh step.\n- **Remember:** The footer is shared by every page.\n'
            'I remember: nothing.\n```\nRemember: not this, it is code\n```\nRemember: the api key is sk-ant-abcdefghijklmnopqrstuvwxyz012345\n'
            'Remember for everyone: The office is closed on Fridays.')
    n = kit.heard(k, 'Mara', said, 'job_3')
    got = {f['text'] for f in facts(MARA) if f['job'] == 'job_3'}
    check('any AI: its "Remember:" lines are kept, and nothing else', got == {'Pictures go through the squoosh step.', 'The footer is shared by every page.'}, got)
    end = time.time() + 5
    while not asked and time.time() < end:
        time.sleep(0.02)
    check('"for everyone" asks the person first', n == 3 and len(asked) == 1 and 'closed on Fridays' in asked[0]['summary'] and fact('team', 'Fridays') is None)
    check('said twice, kept once', kit.heard(k, 'Mara', said.split('```')[0], 'job_4') and len([f for f in facts(MARA) if 'squoosh' in f['text']]) == 1)
    check('the job lists what it wrote down', {f['text'] for f in get('/cos/kit/jobs/job_3')[1]['learned']} == got)
    check('no more than a handful from one answer', kit.heard(k, 'Kai', '\n'.join('Remember: fact number %d' % i for i in range(50)), 'job_5') == kit.LINES_MAX)
    tools = kit.tools_for(k, 'Mara', 'job_6', 'Website')
    check('with tools: save and look up', {'library_save', 'library_find'} <= set(tools) and all(s['function']['name'] == n for n, (s, _f) in tools.items()))
    tools['library_save'][1]({'fact': 'The launch is on 5 January.', 'topic': 'Launch', 'for': 'project'})
    f = fact('project:Website', '5 January')
    check('kept for the project, with the job', f and f['job'] == 'job_6' and f['by'] == 'Mara' and f['topic'] == 'Launch')
    check('found again', '5 January' in tools['library_find'][1]({'about': 'when is the launch'}))
    check('another coworker\'s own notes are not looked in', 'squoosh' not in kit.tools_for(k, 'Kai', 'job_7')['library_find'][1]({'about': 'pictures squoosh step'}))
    check('a key is refused there too', 'never saved' in tools['library_save'][1]({'fact': 'token: abcdefgh12345678'}))

    k2 = cos.Kernel(STATE, cos.Office(within_allowed=lambda p: True)).load(('doors', 'kit'))
    f = next(f for f in k2.call('GET', '/cos/kit/facts', {'who': 'project:Website'})[1]['facts'] if '5 January' in f['text'])
    check('all of it is there after the office restarts', f['by'] == 'Mara' and f['job'] == 'job_6' and k2.call('GET', '/cos/kit/jobs/job_2', {})[1]['told'])
finally:
    k.stop() if hasattr(k, 'stop') else None
    shutil.rmtree(TMP, ignore_errors=True)

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
