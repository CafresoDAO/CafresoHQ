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
        check('all nine pieces start in one office, with no problems',
              sorted(about.get('pieces', [])) == ['brains', 'chain', 'doors', 'kit', 'machine', 'rooms', 'runtime', 'trust', 'watch']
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

        code, kept = p.call('/cos/rooms/%s/keep' % room, {})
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
