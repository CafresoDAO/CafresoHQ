#!/usr/bin/env python3
"""A room is a computer somebody else is paying for with their own machine, so
it has to behave when nobody is looking.

What must hold, for every kind of room this machine can make, as root and as
an ordinary account:
  · an office that dies without a goodbye leaves no command of its own
    running; the room, its disk and its restore points are there for the next
    office, and a real office (serve.py) killed and started again still lists it
  · an office that closes properly leaves nothing running at all
  · a quiet room goes to sleep by itself and wakes on the next command with
    everything installed in it still there
  · pause freezes everything running in the room, resume thaws it
  · a room cannot start more programs, or take more memory, than its share
  · there is a cap on rooms, said in a sentence
  · a room with its own computer has a screen, reported in the agreed shape

Run: python3 scripts/test_rooms_outlive_the_office_sleep_wake_freeze_and_stay_inside_their_limits.py
"""
import os
import signal
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rooms_test_kit as kit_mod                # noqa: E402
from rooms_test_kit import check, rooms, ROOT   # noqa: E402
import cos                                      # noqa: E402

FIRST_OFFICE = r'''
import os, sys, threading, time
sys.path.insert(0, %(root)r)
import cos
from cos import rooms
k = cos.Kernel(%(state)r, cos.Office(root=%(root)r)).load(('doors', 'rooms'))
r = rooms.make(k, %(project)r, coworker='Otto', job='job_3')
rooms.run(k, r['id'], 'echo before-the-crash > carried.txt' + %(setup)r, root=%(isroot)r)
rooms.save(k, r['id'], 'Before the crash')
threading.Thread(target=lambda: rooms.run(k, r['id'], 'sleep 31337'), daemon=True).start()
time.sleep(1.5)
print(r['id'], flush=True)
time.sleep(600)
'''


def running(words):
    out = subprocess.run(['ps', '-eo', 'pid,args'], capture_output=True, text=True).stdout
    return [ln for ln in out.splitlines() if words in ln and 'ps -eo' not in ln]


def wait(cond, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return bool(cond())


def suite(kit, kind):
    boxed = kind == 'container'
    project = kit.project()
    state = kit.folder('state')

    # ── an office that dies without a goodbye ───────────────────────────────
    setup = '; sudo sh -c "echo installed > /etc/cos-room-installed"' if boxed else '; echo installed > ~/.installed'
    env = dict(os.environ, CAFRESO_ROOM_KIND=kind)
    first = subprocess.Popen([sys.executable, '-c', FIRST_OFFICE % {'root': ROOT, 'state': state, 'project': project,
                                                                    'setup': setup, 'isroot': False}],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=kit.top)
    rid = first.stdout.readline().strip()
    check('a first office made a room and is running a long command in it', rid.startswith('room_') and wait(lambda: running('sleep 31337'), 5),
          rid or first.stderr.read() if first.poll() is not None else rid)
    first.kill()
    first.wait()
    time.sleep(0.3)
    k = kit.kernel(kind, state=state)
    box = rooms._of(k)
    check('the next office ends the command the dead office left running', wait(lambda: not running('sleep 31337')), running('sleep 31337'))
    room = rooms.get(k, rid)
    check('and finds the room, with its restore points', room and [p['label'] for p in room['restore_points']][-1] == 'Before the crash'
          and room['coworker'] == 'Otto', room)
    if boxed:
        check('the room\'s computer was still running, and is this office\'s room again',
              room['state'] == 'ready' and rooms._alive(box.rooms[rid].get('keeper')))
    else:
        check('a room with no computer of its own is simply asleep', room['state'] == 'asleep')
    read_installed = 'cat /etc/cos-room-installed' if boxed else 'cat ~/.installed'
    out = rooms.run(k, rid, 'cat carried.txt; ' + read_installed, timeout=60)
    check('its files and what was installed in it came through', out['out'].split() == ['before-the-crash', 'installed'], out)

    # ── an office that closes properly ──────────────────────────────────────
    rooms.run(k, rid, 'setsid sleep 41414 >/dev/null 2>&1 &', timeout=30)
    keeper = (box.rooms[rid].get('keeper') or {}).get('pid')
    rooms.shutdown(k)
    kit.kernels.remove(k)
    check('an office that closes leaves nothing of the room running',
          wait(lambda: not running('sleep 41414') and not running(rid)) and not (keeper and rooms._started(keeper)),
          running('sleep 41414') + running(rid))
    if boxed and kit_mod.WHO == 'root':
        with open('/proc/mounts') as f:
            check('and no mount of it behind', rid not in f.read())
    k = kit.kernel(kind, state=state)
    box = rooms._of(k)
    check('the office after that finds the room asleep', rooms.get(k, rid)['state'] == 'asleep')
    out = rooms.run(k, rid, read_installed, timeout=60)
    check('the next command wakes it, with everything installed still there',
          out['out'].strip() == 'installed' and rooms.get(k, rid)['state'] == 'ready', out)
    check('and the list of what happened says it woke', any(e['kind'] == 'room.woke' for e in k.bus.recent(kinds='room.')) or not boxed)

    # ── a quiet room sleeps by itself ───────────────────────────────────────
    if boxed:
        keeper = box.rooms[rid]['keeper']['pid']
        was, rooms.SLEEP_AFTER = rooms.SLEEP_AFTER, 0.5
        time.sleep(0.8)
        box.tick()
        rooms.SLEEP_AFTER = was
        check('a room nobody has used for a while goes to sleep by itself',
              rooms.get(k, rid)['state'] == 'asleep' and wait(lambda: not rooms._started(keeper), 5) and not running(rid))
        check('and says so', any(e['kind'] == 'room.asleep' for e in k.bus.recent(kinds='room.')))
        check('it wakes for the next command', rooms.run(k, rid, 'cat carried.txt', timeout=60)['out'].strip() == 'before-the-crash')
    check('the person can put a room to sleep, and a busy room is left alone',
          rooms.sleep(k, rid) is True and rooms.get(k, rid)['state'] == 'asleep')

    # ── pause and resume ────────────────────────────────────────────────────
    tick = os.path.join(rooms.path(k, rid), 'tick')
    done = {}
    t = threading.Thread(target=lambda: done.update(rooms.run(
        k, rid, 'i=0; while [ $i -lt 400 ]; do i=$((i+1)); echo $i > tick; sleep 0.05; done; echo finished', timeout=120)))
    t.start()
    read = lambda: open(tick).read().strip() if os.path.exists(tick) else ''
    wait(lambda: read() not in ('', '1'), 10)
    a = read()
    time.sleep(0.4)
    check('a program in the room is running', read() != a and rooms.get(k, rid)['state'] == 'working')
    shown = rooms.pause(k, rid)
    time.sleep(0.3)
    a = read()
    time.sleep(1.2)
    check('pause freezes it: nothing moves', read() == a and shown['paused'] is True and rooms.get(k, rid)['paused'], (a, read()))
    rooms.resume(k, rid)
    check('resume thaws it: it carries on from where it was', wait(lambda: read() != a and int(read() or 0) > int(a or 0), 5)
          and rooms.get(k, rid)['paused'] is False, (a, read()))
    t.join(timeout=60)
    check('and it finishes as if nothing had happened', done.get('code') == 0 and 'finished' in done.get('out', ''), done)

    # ── limits ──────────────────────────────────────────────────────────────
    rooms.shutdown(k)
    kit.kernels.remove(k)
    k = kit.kernel(kind, state=state, CAFRESO_ROOM_PROCS=60, CAFRESO_ROOM_MEMORY_MB=200)
    box = rooms._of(k)
    words = k.call('GET', '/cos/rooms')[1]['can']['limits']
    check('the screen says what a room may use', '200 MB' in words and '60 programs' in words, words)
    if boxed:
        got = {}
        t = threading.Thread(target=lambda: got.update(rooms.run(
            k, rid, 'for i in $(seq 1 150); do sleep 5 & done; wait; echo over', timeout=60)))
        t.start()
        time.sleep(2.5)
        most = len(box.inside(box.rooms[rid]))
        t.join(timeout=60)
        wait(lambda: not box.inside(box.rooms[rid]), 10)       # what it left in the background runs out
        check('a room cannot start more programs than its share', 5 < most <= 62 and 'fork' in got.get('out', '').lower(),
              (most, got.get('out', '')[-300:]))
        out = rooms.run(k, rid, 'python3 -c "x = bytearray(900 << 20); print(\'TOOK IT\')" 2>&1 | tail -1', timeout=60)
        check('nor take more memory than its share', 'TOOK IT' not in out['out'], out['out'][-300:])
        check('and the room is fine afterwards', rooms.run(k, rid, 'echo ok', timeout=30)['out'].strip() == 'ok')
    else:
        print('  note the old office\'s command sandbox sets no per-room share of memory or programs: nothing to test here')

    # ── a cap on rooms ──────────────────────────────────────────────────────
    os.environ['CAFRESO_ROOMS_MAX'] = '2'
    try:
        second = rooms.make(k, project, coworker='Vera')
        try:
            rooms.make(k, project, coworker='Kai')
            said = ''
        except cos.Problem as e:
            said = str(e)
        check('there is a cap on rooms, said in a sentence', 'as many as this computer can hold' in said and 'room_' not in said, said)
        st, body = k.call('POST', '/cos/rooms', body={'project': project})
        check('the app is told the same way', st == 409 and 'Keep or throw one away' in body.get('error', ''), body)
        rooms.throw_away(k, second['id'])
        third = rooms.make(k, project, coworker='Kai')
        check('throwing one away makes space for the next', third['coworker'] == 'Kai' and len(rooms.all(k)) == 2)
        rooms.throw_away(k, third['id'])
    finally:
        os.environ.pop('CAFRESO_ROOMS_MAX', None)

    # ── a screen ────────────────────────────────────────────────────────────
    s = rooms.screen(k, rid)
    check('screen answers in the agreed shape', isinstance(s, dict) and s.get('kind') in ('vnc', 'none')
          and isinstance(s.get('host'), str) and isinstance(s.get('port'), int), s)
    check('a room that has gone has no screen', rooms.screen(k, 'room_nothere') is None)
    if boxed:
        inside = rooms.run(k, rid, 'ps -eo args | grep "[X]vfb"; ls /tmp/.X11-unix/', timeout=30)['out']
        check('a headless display is running inside the room', 'Xvfb' in inside and 'X1' in inside and s.get('display'), (s, inside))
        frames = s.get('frames', '')
        check('and its picture can be read by the office', frames and os.path.getsize(frames) > 100000, frames)
        out = rooms.run(k, rid, 'python3 -c "\nimport socket\ns = socket.socket(socket.AF_UNIX); s.connect(\'/tmp/.X11-unix/X1\'); print(\'DISPLAY-ANSWERS\')"', timeout=30)
        check('a program in the room can draw on it', 'DISPLAY-ANSWERS' in out['out'], out)
        if s['kind'] == 'vnc':
            c = socket.create_connection((s['host'], s['port']), timeout=5)
            hello = c.recv(4)
            c.close()
            check('the live view answers where screen said it would', hello == b'RFB ', hello)
        else:
            check('with no live-view program on this computer, screen says so in words', len(s.get('why', '')) > 20, s)
            print('  note x11vnc is not on this machine, so the live view (kind vnc) could not be tried: %s' % s.get('why'))
        check('the room says it has a screen', rooms.get(k, rid)['screen'] is True)
        again = rooms.screen(k, rid)
        check('asking again finds the same screen', again == s, again)
        rooms.throw_away(k, rid)
        check('throwing the room away takes the screen with it', wait(lambda: not running(rid), 5), running(rid))
    else:
        check('a room with no computer of its own says it has no screen, in words', s['kind'] == 'none' and len(s.get('why', '')) > 20, s)

    # ── a real office, killed and started again ─────────────────────────────
    if not getattr(kit, 'office_done', False):
        kit.office_done = True
        kit.office(port=8924)
        st, body = kit.http('POST', '/cos/rooms', {'project': project, 'coworker': 'Mara'})
        made = body.get('room', {})
        check('a real office makes a room', st == 200 and made.get('state') == 'ready', body)
        kit.http('POST', '/cos/rooms/%s/save' % made.get('id'), {'label': 'Before the restart'})
        kit.restart_office(hard=True)
        st, body = kit.http('GET', '/cos/rooms')
        back = [r for r in body.get('rooms', []) if r['id'] == made.get('id')]
        check('killed and started again, the office still has the room and its restore points (a %s room)' % made.get('kind'),
              back and back[0]['restore_points'][-1]['label'] == 'Before the restart', body)
        st, body = kit.http('POST', '/cos/rooms/%s/throw-away' % made.get('id'))
        check('and can throw it away', st == 200 and not running(made.get('id', 'room_x')))
        kit.office_proc.send_signal(signal.SIGTERM)
        kit.office_proc.wait(timeout=20)
        kit.office_proc = None


if __name__ == '__main__':
    kit_mod.main(suite, 'Rooms outlive the office, sleep, wake, freeze and stay inside their limits')
