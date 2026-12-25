#!/usr/bin/env python3
"""Every piece of the OS together, for real: one office, no stand-in pieces.

Each piece has its own suite, tested against stand-ins of the others. This one
runs them as they ship: the real runtime gives a job to a stand-in AI, the job
works in a real room made by the real rooms piece, trust counts its cost and
seals the logbook, the machine piece reports the computer busy, watch has the
room's feed, and the person's real folder changes only when Keep is pressed.

Run as root it drops to an ordinary user where it can (rooms and the command
fence behave differently for root).
"""
import importlib.util
import json
import os
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
spec = importlib.util.spec_from_file_location('rt', str(HERE / 'test_many_coworkers_work_at_once_and_no_job_runs_twice.py'))
rt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rt)

FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  : %s' % (detail,)) if detail and not cond else ''))
    if not cond:
        FAILS.append(name)


def real_place(user):
    p = rt.Place(('rooms', 'brains', 'trust', 'machine'), user)
    for name in ('rooms', 'brains', 'trust', 'machine'):         # put the real pieces back
        shutil.copy(str(ROOT / 'cos' / (name + '.py')), str(p.code / 'cos' / (name + '.py')))
    if user:
        import subprocess
        subprocess.run(['chown', '-R', '%d:%d' % user, str(p.code / 'cos')], check=True)
    return p


def main():
    user = rt.ordinary_user()
    print('office runs as %s' % ('uid %d' % user[0] if user else 'this user'))
    p = real_place(user)
    try:
        p.open()
        about = p.get('/cos/about')
        check('all ten pieces start in one office, with no problems',
              sorted(about.get('pieces', [])) == ['brains', 'build', 'chain', 'doors', 'kit', 'machine', 'rooms', 'runtime', 'trust', 'watch']
              and not about.get('problems'), about)
        rt.cast(p)

        rooms = p.get('/cos/rooms')
        kind = (rooms.get('can') or {}).get('kind')
        print('rooms on this machine: %s' % kind)
        check('rooms says what kind this machine gives', kind in ('container', 'sandbox', 'folder'), rooms.get('can'))
        machine = p.get('/cos/machine')
        check('the computer is described', bool(machine.get('kind')) and machine.get('rooms_max', 0) >= 1, machine.get('kind'))

        jid = p.job('write made.txt', coworker='Mara')
        done = p.wait(jid, secs=90)
        job = done.get('job', {})
        check('the job finished', job.get('state') == 'done', job.get('state'))
        room = job.get('room')
        check('it worked in a room of its own', bool(room), job)
        one = p.get('/cos/rooms/' + room) if room else {}
        files = [f.get('path') for f in (one.get('changes') or {}).get('files', [])]
        check('the room shows the file it made', 'made.txt' in files, files)
        check('the real folder is untouched before Keep', not (p.site / 'made.txt').exists())
        check('the room had a restore point before the job', len((one.get('room') or {}).get('restore_points', [])) >= 1)

        kinds = [e['kind'] for e in p.heard('')]
        for want in ('room.made', 'room.saved', 'job.started', 'job.done'):
            check('the trail has %s' % want, want in kinds, sorted(set(kinds)))

        w = p.get('/cos/watch/' + room) if room else {}
        check('watch knows the room', w.get('ok') is True and 'mode' in w, w)
        trust = p.get('/cos/trust')
        check('trust answers with limits and its checks', 'limits' in trust and isinstance(trust.get('checks'), list), list(trust)[:8])
        brains = p.get('/cos/brains')
        check('the AIs are listed', len(brains.get('brains', [])) >= 1)
        kit = p.call('/cos/kit')[0]
        chain = p.call('/cos/chain/wallets')[0]
        check('library and wallets answer', kit in (200, 404) and chain == 200, (kit, chain))

        code, kept = p.call('/cos/rooms/%s/keep' % room, {'seen': p.get('/cos/rooms/' + room)['changes']['seen']})
        check('Keep, pressed by the person, is accepted', code in (200, 202), (code, kept))
        ok = rt.until(lambda: (p.site / 'made.txt').exists(), 20)
        check('and only then the file is in the real folder', bool(ok))
        check('the trail has room.kept', 'room.kept' in [e['kind'] for e in p.heard('room.')])

        jid2 = p.job('write scrap.txt', coworker='Kai')
        j2 = p.wait(jid2, secs=90).get('job', {})
        room2 = j2.get('room')
        code, _ = p.call('/cos/rooms/%s/throw-away' % room2, {}) if room2 else (0, {})
        check('a second room can be thrown away', code in (200, 202), code)
        rt.until(lambda: 'room.thrown_away' in [e['kind'] for e in p.heard('room.')], 15)
        check('and nothing of it reaches the real folder', not (p.site / 'scrap.txt').exists())

        # The Library: one coworker writes a fact for everyone, another is told it.
        for ai in p.brains.values():
            ai.answer = lambda task, turn, was=ai.answer: (
                ('library_save', {'fact': 'Prices are in whole euros.', 'for': 'everyone'}) if 'note the prices' in task and turn == 0
                else 'Noted.\n\nRemember: Anthony reads the short version first.' if 'note the prices' in task else was(task, turn))
        jid3 = p.job('note the prices', coworker='Mara')
        p.wait(jid3, secs=90)
        wait = p.get('/cos/kit').get('waiting') or []
        check('a fact for everyone waits for the person, by name',
              [(w['coworker'], 'whole euros' in w['text']) for w in wait] == [('Mara', True)]
              and not p.get('/cos/kit/facts?who=team').get('facts'), wait)
        for door in p.get('/cos/doors')['waiting']:
            p.call('/approvals/external/decide', {'id': door['approval'], 'decision': 'allow'})
        rt.until(lambda: p.get('/cos/kit/facts?who=team').get('facts'), 15)
        knows = p.get('/cos/kit/jobs/' + jid3)
        learned = {f['text']: (f['who'], f['by']) for f in knows.get('learned', [])}
        check('what a coworker saved while it worked is in the Library, for everyone, with its name on it',
              learned.get('Prices are in whole euros.') == ('team', 'Mara'), knows)
        check('and what it said to remember at the end is in its own memory',
              learned.get('Anthony reads the short version first.') == ('coworker:Mara', 'Mara'), knows)
        jid4 = p.job('write euros.txt', coworker='Kai')
        p.wait(jid4, secs=90)
        asked = [a['all'] for ai in p.brains.values() for a in ai.asked if 'euros.txt' in a['task']]
        check('the next coworker is really told the fact for everyone, and not what is only in Mara\'s memory',
              bool(asked) and 'Prices are in whole euros.' in asked[0] and 'short version first' not in asked[0], asked[:1])
        told = [f['text'] for f in ((p.get('/cos/kit/jobs/' + jid4).get('told') or {}).get('facts') or [])]
        check('and the Library says that job was told it', told == ['Prices are in whole euros.'], told)

        # Hiring: a name, a role and a way of working, told before every job.
        code, r = p.call('/cos/work/coworkers', {'name': 'Nora', 'role': 'Reviewer', 'how': 'List the most serious problem first.', 'new': True})
        check('someone is hired', code == 200 and 'Nora' in [c['name'] for c in r['coworkers']], r)
        check('and is in the Library at once', 'Nora' in [c['name'] for c in p.get('/cos/kit')['coworkers']])
        code, r = p.call('/cos/work/coworkers', {'name': 'nora', 'new': True})
        check('two people cannot have one name', code == 400 and 'already works here' in r['error'], r)
        jid5 = p.job('write nora.txt', coworker='Nora')
        p.wait(jid5, secs=90)
        asked = [a['all'] for ai in p.brains.values() for a in ai.asked if 'nora.txt' in a['task']]
        check('its AI is told who it is and how to work', bool(asked) and 'You are Nora, Reviewer.' in asked[0] and 'most serious problem first' in asked[0], asked[:1])
        p.call('/cos/work/coworkers', {'name': 'Nora', 'role': 'Editor', 'how': 'Short sentences.'})
        check('a change is kept', [(c['role'], c['how']) for c in p.get('/cos/work')['coworkers'] if c['name'] == 'Nora'] == [('Editor', 'Short sentences.')])
        code, r = p.call('/cos/work/coworkers/Nora/remove', {})
        check('letting someone go works, and their old jobs do not bring them back',
              code == 200 and 'Nora' not in [c['name'] for c in p.get('/cos/work')['coworkers']], r)

        # Talking: an answer, nothing changed, and a job only when the person starts it.
        for ai in p.brains.values():
            ai.answer = lambda task, turn, was=ai.answer: (
                'You asked about the page.' if 'did I ask' in task else 'The page is index.html.\nJob: write talked.txt' if 'which page' in task else was(task, turn))
        before = sorted(f.name for f in p.site.iterdir())

        def settled(name='Mara'):
            return rt.until(lambda: (lambda t: t if not t['answering'] and t['messages'] and t['messages'][-1]['by'] == 'them' else None)(p.get('/cos/work/talk/' + name)), 60) or p.get('/cos/work/talk/' + name)
        code, r = p.call('/cos/work/talk/Mara', {'text': 'which page is it', 'project': 'Website'})
        check('a message is taken', code == 202 and r['messages'][-1]['text'] == 'which page is it', r)
        t = settled()
        check('it is answered, and what should be done is offered as a job', [(m['by'], m['text'], m.get('suggests', '')) for m in t['messages']]
              == [('you', 'which page is it', ''), ('them', 'The page is index.html.', 'write talked.txt')], t)
        work = p.get('/cos/work')
        check('a conversation is not listed as a job, and changes nothing',
              not any('which page' in j['title'] for j in work['jobs'] + work['waiting']) and sorted(f.name for f in p.site.iterdir()) == before)
        p.call('/cos/work/talk/Mara', {'text': 'what did I ask'})
        t = settled()
        asked = [a['all'] for ai in p.brains.values() for a in ai.asked if 'did I ask' in a['task']]
        check('the coworker is reminded of what was said', t['messages'][-1]['text'] == 'You asked about the page.' and bool(asked) and 'which page is it' in asked[0], t)
        code, r = p.call('/cos/work/talk/Nobody', {'text': 'hello'})
        check('nobody answers for a coworker who is not here', code == 404, r)
        code, r = p.call('/cos/work/talk/Mara/forget', {})
        check('a conversation can be started over', code == 200 and r['messages'] == [], r)

        # A repeating job: set up, started now, and its result is kept with it.
        code, r = p.call('/cos/work/repeats', {'prompt': 'what is on the page', 'coworker': 'Mara', 'project': 'Website', 'every': 'weekdays', 'at': '08:00'})
        rep = (r.get('repeats') or [{}])[0]
        check('a repeating job says when it starts', code == 200 and rep.get('says') == 'Monday to Friday at 08:00' and rep['next'] > 0, r)
        p.call('/cos/work/repeats/%s/start' % rep['id'], {})
        rep = rt.until(lambda: next((x for x in p.get('/cos/work')['repeats'] if x['last'] and x['last']['state'] == 'done'), None), 60)
        check('it can be started now, and shows what it found', bool(rep), p.get('/cos/work')['repeats'])
        code, r = p.call('/cos/work/repeats/%s/off' % rep['id'], {})
        check('and paused', code == 200 and not r['repeats'][0]['on'] and not r['repeats'][0]['next'], r)

        code, r = p.call('/cos/work/stop-everything', {})
        check('stop everything answers', code in (200, 202), (code, r))
    finally:
        try:
            log = (p.tmp / 'log').read_text()
            bad = [l for l in log.splitlines() if 'Traceback' in l]
            check('nothing crashed in the office', not bad, log[-1500:] if bad else '')
        except OSError:
            pass
        p.close()
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
