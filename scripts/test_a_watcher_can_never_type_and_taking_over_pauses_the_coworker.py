#!/usr/bin/env python3
"""Watch (cos/watch.py), against a real desktop and a real coworker-shaped process.

A real Xvfb display with two xterms: one where typing lands in a file, one
counting like a coworker in its own process group. The desktop is served as
VNC and, when the Obsidian Screen binary can be built, as Obsidian Screen.
The office is the real kernel behind a real HTTP server (scripts/watch_standin.py).

What must hold:
  · watching shows the screen, and nothing a watcher sends reaches the room:
    not keys, not the pointer, not pasted text, whatever its page does
  · taking over really stops the coworker, and from then on that one page's
    keys arrive; a second page cannot also drive
  · handing back starts the coworker again and carries the person's note
  · a driver who closes the page leaves the room paused, and the office says so
  · a page from another site cannot open a room's screen
  · a recording is a real film (ffprobe reads it), small, and goes with the room
  · a room with no screen has a live feed and a replay instead
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watch_standin as standin                 # noqa: E402
from cos import watch, watch_screen             # noqa: E402

FAILS = []
SKIPPED = []


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


def until(fn, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return bool(fn())


def probe(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_name,width,height:format=duration',
                          '-of', 'json', path], capture_output=True, text=True, timeout=30)
    try:
        j = json.loads(out.stdout)
        return {'codec': j['streams'][0]['codec_name'], 'w': j['streams'][0]['width'], 'seconds': float(j['format']['duration'])}
    except (ValueError, KeyError, IndexError):
        return {}


def one_kind_of_screen(office, rooms, desk, room, kind):
    w = office.kernel
    print('\n-- a room whose screen is %s --' % kind)
    desk.resume()
    watcher = office.screen(room, 'watcher1')
    check('%s: a watcher is told the size of the screen' % kind, until(lambda: watcher.hello, 5) and watcher.hello['w'] == 800)
    check('%s: a watcher receives pictures' % kind, watcher.wait_frames(2) and watcher.tiles > 0)
    before = desk.typed_text()
    watcher.type('WATCHER\n')
    watcher.send(t='type', text='PASTED BY A WATCHER\n')
    watcher.send(t='clip', text='from a watcher')
    watcher.send(t='wheel', dx=0, dy=3)
    watcher.send(t='resize', w=640, h=480)
    time.sleep(1.0)
    check('%s: nothing a watcher types reaches the room' % kind, desk.typed_text() == before)
    check('%s: the office counted what it refused' % kind, watch._of(w).dropped[room] >= 10)
    check('%s: the watcher still gets pictures afterwards' % kind, watcher.wait_frames(watcher.frames + 1))
    check('%s: the coworker is working' % kind, desk.is_working())

    st, body = office.call('POST', '/cos/watch/%s/take-over' % room, {'viewer': 'watcher1'})
    check('%s: taking over answers that this page is driving' % kind, st == 200 and body.get('mode') == 'driving' and body['room']['paused'])
    check('%s: the coworker really stopped' % kind, not desk.is_working())
    check('%s: the page is told to open its picture again as the driver' % kind, until(lambda: watcher.bye == 'mode', 5))
    driver = office.screen(room, 'watcher1')
    check('%s: the driver receives pictures' % kind, driver.wait_frames(1))
    driver.type('i signed in\n')
    check('%s: what the driver types arrives in the room' % kind, until(lambda: 'i signed in' in desk.typed_text(), 5))

    other = office.screen(room, 'watcher2')
    other.wait_frames(1)
    other.type('SECOND PAGE\n')
    st, body = office.call('POST', '/cos/watch/%s/take-over' % room, {'viewer': 'watcher2'})
    check('%s: a second page cannot drive too, and is told why in a sentence' % kind,
          st == 409 and 'another window' in body.get('error', ''))
    time.sleep(0.6)
    check('%s: the second page\'s keys do not arrive while someone drives' % kind, 'SECOND' not in desk.typed_text())
    st, body = office.call('GET', '/cos/watch/%s?viewer=watcher2' % room)
    check('%s: the second page reads that it is watching and who drives' % kind,
          body.get('mode') == 'watching' and body.get('by') == 'You' and body['room']['elsewhere'])

    st, body = office.call('POST', '/cos/watch/%s/hand-back' % room, {'viewer': 'watcher1', 'note': 'I signed in for you; carry on'})
    check('%s: handing back answers that this page is watching again' % kind, st == 200 and body.get('mode') == 'watching' and not body['room']['paused'])
    check('%s: the coworker really carries on' % kind, desk.is_working())
    back = office.events('watch.handed_back')[-1]
    check('%s: the note travels with the hand-back' % kind, back['data']['note'] == 'I signed in for you; carry on' and 'carry on' in back['text'])
    check('%s: the old driver\'s picture is closed so it reopens as a watcher' % kind, until(lambda: driver.bye == 'mode', 5))
    again = office.screen(room, 'watcher1')
    again.wait_frames(1)
    before = desk.typed_text()
    again.type('AFTER HANDING BACK\n')
    time.sleep(0.8)
    check('%s: after handing back, the same page cannot type any more' % kind, desk.typed_text() == before)
    for p in (watcher, driver, other, again):
        p.close()


def main():
    if not standin.can_run():
        print('skipped: this needs Linux with Xvfb and xterm')
        return 0
    tmp = tempfile.mkdtemp(prefix='cos-watch-test-')
    desk = office = None
    try:
        desk = standin.Desk(tmp)
        rooms = standin.Rooms()
        rooms.add('room_aaaaaaaaaaaa', 'Mara', 'Website pricing page', desk, 'vnc', job='run_1')
        if desk.obsidian_port:
            rooms.add('room_bbbbbbbbbbbb', 'Otto', 'ckBAT Pulse', desk, 'obsidian', job='run_2')
        rooms.add('room_cccccccccccc', 'Vera', 'Weekly note', None, state='working', job='run_3', project='Weekly note')
        office = standin.Office(os.path.join(tmp, 'state'), rooms)
        k, w = office.kernel, watch._of(office.kernel)
        check('the watch piece loaded', 'watch' in k.pieces and not k.problems)

        st, wall = office.call('GET', '/cos/watch?viewer=watcher1')
        by_id = {r['id']: r for r in wall['rooms']}
        check('the wall lists every room, and says which have a screen',
              by_id['room_aaaaaaaaaaaa']['screen'] and not by_id['room_cccccccccccc']['screen'] and wall['can_record'])

        # -- asking a room for its screen starts one, so a list must not ask idly ---
        rooms.add('room_dddddddddddd', 'Kai', 'Tests', desk, 'vnc', state='asleep', job='run_4')
        rooms.rooms['room_dddddddddddd']['screen'] = False          # as the rooms piece says before a screen is started
        del rooms.asked[:]
        st, wall2 = office.call('GET', '/cos/watch?viewer=watcher1')
        office.call('GET', '/cos/watch/room_dddddddddddd?viewer=watcher1')
        kai = [r for r in wall2['rooms'] if r['id'] == 'room_dddddddddddd'][0]
        check('a sleeping room is listed without waking it for a screen', not kai['screen'] and 'room_dddddddddddd' not in rooms.asked)
        rooms.rooms['room_dddddddddddd']['state'] = 'working'
        st, wall2 = office.call('GET', '/cos/watch?viewer=watcher1')
        office.call('GET', '/cos/watch?viewer=watcher1')
        kai = [r for r in wall2['rooms'] if r['id'] == 'room_dddddddddddd'][0]
        check('once it works its screen is found, and asked for once, not on every look', kai['screen'] and rooms.asked.count('room_dddddddddddd') == 1)
        del rooms.rooms['room_dddddddddddd'], rooms.desks['room_dddddddddddd']

        # -- the rule itself, without a screen ----------------------------------
        check('a watcher may only ask for pictures', all(watch_screen.may_send(t, False) for t in ('ack', 'refresh', 'ping', 'quality'))
              and not any(watch_screen.may_send(t, False) for t in ('move', 'btn', 'wheel', 'key', 'type', 'clip', 'resize', 'take', 'give', 'caps', None, 'x')))
        check('a driver may also touch, and nothing else', all(watch_screen.may_send(t, True) for t in watch_screen.INPUT)
              and not any(watch_screen.may_send(t, True) for t in ('resize', 'take', 'give', 'audio', 'caps', '')))

        # -- who may open a screen -------------------------------------------------
        try:
            watch_screen.dial('127.0.0.1', office.port, '/cos/watch/room_aaaaaaaaaaaa/screen?viewer=watcher9', {'Origin': 'https://evil.example'})
            check('a page from another site cannot open a room\'s screen', False)
        except watch_screen.ScreenError:
            check('a page from another site cannot open a room\'s screen', True)
        ok = office.screen('room_aaaaaaaaaaaa', 'watcher9', {'Origin': office.url})
        check('the office\'s own page can', ok.wait_frames(1))
        ok.close()
        st, body = office.call('GET', '/cos/watch/room_cccccccccccc/screen?viewer=watcher1')
        check('a room with no screen says so in a sentence', st in (400, 404) and 'ok' in body and body['error'][0].isupper())
        st, body = office.call('POST', '/cos/watch/room_zzzzzzzzzzzz/take-over', {'viewer': 'watcher1'})
        check('a room that is not there cannot be taken over', st == 404 and body['error'] == 'That room has gone.')

        one_kind_of_screen(office, rooms, desk, 'room_aaaaaaaaaaaa', 'VNC')
        if desk.real_vnc_port:
            rooms.add('room_eeeeeeeeeeee', 'Kai', 'Tests', desk, 'real-vnc', job='run_5')
            one_kind_of_screen(office, rooms, desk, 'room_eeeeeeeeeeee', 'a VNC server nobody here wrote')
            del rooms.rooms['room_eeeeeeeeeeee'], rooms.desks['room_eeeeeeeeeeee']
        else:
            SKIPPED.append('a VNC server nobody here wrote (no x0vncserver on this machine)')
        if desk.obsidian_port:
            one_kind_of_screen(office, rooms, desk, 'room_bbbbbbbbbbbb', 'Obsidian Screen')
        else:
            SKIPPED.append('Obsidian Screen rooms (no binary: set OBSIDIAN_SCREEN_BIN, or put obsidian-computer beside this checkout with Go installed)')

        # -- a room that cannot be paused ---------------------------------------------
        print('\n-- when things go wrong --')
        rooms.broken = True
        st, body = office.call('POST', '/cos/watch/room_aaaaaaaaaaaa/take-over', {'viewer': 'watcher1'})
        check('if the room cannot be paused, nobody drives and the person is told', st == 500 and 'still only watching' in body['error']
              and not w.driving and 'Traceback' not in json.dumps(body))
        rooms.broken = False
        st, body = office.call('POST', '/cos/watch/room_aaaaaaaaaaaa/hand-back', {})
        check('handing back a room nobody drives is refused in a sentence', st == 409 and body['error'] == 'Nobody is driving that room.')
        st, body = office.call('POST', '/cos/watch/room_aaaaaaaaaaaa/take-over', {})
        check('taking over needs a page that is watching', st == 400)

        # -- the driver closes the page ---------------------------------------------------
        print('\n-- the driver closes the page --')
        office.call('POST', '/cos/watch/room_aaaaaaaaaaaa/take-over', {'viewer': 'watcher1'})
        driver = office.screen('room_aaaaaaaaaaaa', 'watcher1')
        driver.wait_frames(1)
        driver.close()
        check('the office notices, and says the room is still paused', until(
            lambda: any(e['data'].get('paused') and e['data'].get('notify') for e in office.events('watch.ended')), 12))
        check('the coworker is still stopped: nothing started it again', not desk.is_working())
        st, wall = office.call('GET', '/cos/watch?viewer=phone11')
        check('the wall (and Home) can say which room waits for the person',
              [p['room'] for p in wall['paused']] == ['room_aaaaaaaaaaaa'] and wall['paused'][0]['away'])
        w2 = watch.Watch(k)
        check('the room is still marked as driven after the office restarts', 'room_aaaaaaaaaaaa' in w2.driving and w2.driving['room_aaaaaaaaaaaa']['away'])
        w2.stop.set()
        st, body = office.call('POST', '/cos/watch/room_aaaaaaaaaaaa/take-over', {'viewer': 'phone11', 'by': 'You, on your phone'})
        check('the person can pick the wheel up from another device', st == 200 and body['mode'] == 'driving' and body['by'] == 'You, on your phone')
        check('and it is still the same pause', not desk.is_working())
        st, body = office.call('POST', '/cos/watch/room_aaaaaaaaaaaa/hand-back', {'viewer': 'phone11'})
        check('handing back from there starts the coworker', st == 200 and desk.is_working())

        # -- recordings -----------------------------------------------------------------------
        print('\n-- recordings --')
        if shutil.which('ffmpeg') and shutil.which('ffprobe'):
            path = watch.record(k, 'room_aaaaaaaaaaaa', seconds=3)
            info = probe(path) if path else {}
            check('watch.record gives a film ffprobe can read', bool(path) and info.get('codec') in ('h264', 'vp8') and info.get('seconds', 0) >= 2)
            check('it is small enough for a phone', bool(path) and os.path.getsize(path) < 3 * 1024 * 1024 and info.get('w', 9999) <= 960)
            check('it is kept in the watch folder, under its room', bool(path) and path.startswith(os.path.join(str(k.folder('watch')), 'room_aaaaaaaaaaaa')))
            k.emit('job.started', 'Mara started on the pricing page', coworker='Mara', job='run_1', room='room_aaaaaaaaaaaa', title='Rebuild the pricing page')
            time.sleep(5)
            k.emit('job.done', 'Mara finished the pricing page', coworker='Mara', job='run_1', room='room_aaaaaaaaaaaa')
            check('a finished job in a room with a screen gets a film by itself', until(
                lambda: len([e for e in office.events('watch.recorded') if e['room'] == 'room_aaaaaaaaaaaa']) == 2, 60))
            st, body = office.call('GET', '/cos/watch/recordings?room=room_aaaaaaaaaaaa')
            films = [r for r in body['recordings'] if r['kind'] == 'video']
            check('both films are listed, with who and what, and no file paths', len(films) == 2 and films[0]['coworker'] == 'Mara'
                  and films[0]['title'] == 'Rebuild the pricing page' and 'file' not in films[0] and tmp not in json.dumps(body))
            import urllib.request
            req = urllib.request.Request(office.url + '/cos/watch/recordings/%s/film' % films[0]['id'], headers={'Range': 'bytes=0-99'})
            with urllib.request.urlopen(req) as r:
                part = r.read()
                check('a film is served in parts, as phones ask for it', r.status == 206 and len(part) == 100
                      and r.headers['content-range'].startswith('bytes 0-99/') and r.headers['content-type'].startswith('video/'))
            job_film = os.path.join(str(k.folder('watch')), 'room_aaaaaaaaaaaa', [n for n in os.listdir(os.path.join(str(k.folder('watch')), 'room_aaaaaaaaaaaa')) if n.startswith(films[0]['id'])][0])
            check('the job\'s film plays', probe(job_film).get('seconds', 0) > 0.3)
            if desk.obsidian_port:
                path = watch.record(k, 'room_bbbbbbbbbbbb', seconds=3)
                check('an Obsidian Screen room is filmed too', bool(path) and probe(path).get('seconds', 0) >= 2)
            st, _ = office.call('DELETE', '/cos/watch/recordings/' + films[1]['id'])
            st2, body = office.call('GET', '/cos/watch/recordings?room=room_aaaaaaaaaaaa')
            check('a recording can be deleted', st == 200 and len([r for r in body['recordings'] if r['kind'] == 'video']) == 1)
        else:
            SKIPPED.append('films (no ffmpeg or ffprobe on this computer)')

        # -- a room with no screen ----------------------------------------------------------------
        print('\n-- a room with no screen --')
        got = []
        stream = w.follow()
        threading.Thread(target=lambda: [got.append(l) for l in stream if l], daemon=True).start()
        time.sleep(0.2)
        room = 'room_cccccccccccc'
        k.emit('job.started', 'Vera started the weekly note', coworker='Vera', job='run_3', room=room, title='Write the weekly note')
        k.emit('job.step', 'Vera ran a command', coworker='Vera', job='run_3', room=room, command='wc -w notes/*.md',
               output='  412 notes/monday.md\n  388 notes/tuesday.md\n  800 total')
        k.emit('job.step', 'Vera changed a file', coworker='Vera', job='run_3', files=[{'path': 'weekly.md', 'kind': 'changed'}])
        k.emit('job.step', 'The draft is ready; checking the links next.', coworker='Vera', job='run_3', room=room)
        watch.say(k, room, 'curl -sI https://example.org', 'command', 'Vera')
        check('the feed streams commands, what came back, files and words as they happen',
              until(lambda: [l['kind'] for l in got if l['room'] == room] ==
                    ['note', 'command', 'output', 'output', 'output', 'file', 'said', 'command'], 5))
        check('a step that names only its job still finds its room', any(l['text'] == 'Changed weekly.md' for l in got))
        st, body = office.call('GET', '/cos/watch/' + room)
        check('the room reads as text only, with its recent lines', body['screen'] is False and body['mode'] == 'watching'
              and [l['text'] for l in body['text']][1] == 'wc -w notes/*.md')
        st, body = office.call('POST', '/cos/watch/%s/run' % room, {'viewer': 'watcher1', 'command': 'echo typed-by-a-watcher'})
        check('a watcher cannot run a command in it', st == 409 and not rooms.ran)
        office.call('POST', '/cos/watch/%s/take-over' % room, {'viewer': 'watcher1'})
        check('taking over a text room pauses it too', room in rooms.paused)
        st, body = office.call('POST', '/cos/watch/%s/run' % room, {'viewer': 'watcher1', 'command': 'echo fixed-by-hand'})
        check('the driver\'s command runs in the room and its output joins the feed',
              st == 200 and until(lambda: any(l['text'] == 'fixed-by-hand' and l['kind'] == 'output' for l in got), 10))
        office.call('POST', '/cos/watch/%s/hand-back' % room, {'viewer': 'watcher1', 'note': 'fixed the link'})
        check('and handing back resumes it', room not in rooms.paused)
        k.emit('job.done', 'Vera finished the weekly note', coworker='Vera', job='run_3', room=room)
        check('a finished job in a text room gets a replay', until(
            lambda: any(e['room'] == room for e in office.events('watch.recorded')), 10))
        st, body = office.call('GET', '/cos/watch/recordings?room=' + room)
        rec = body['recordings'][0]
        st, body = office.call('GET', '/cos/watch/recordings/' + rec['id'])
        check('the replay has the job\'s lines in order', rec['kind'] == 'replay' and body['lines'][1]['text'] == 'wc -w notes/*.md'
              and body['lines'][-1]['text'] == 'Vera finished the weekly note')

        kinds = [e['kind'] for e in k.bus.recent(kinds='watch.')]
        check('everything is in the audit trail', all(x in kinds for x in ('watch.started', 'watch.ended', 'watch.took_over', 'watch.handed_back', 'watch.recorded')))

        # -- the room goes -------------------------------------------------------------------------
        folder = os.path.join(str(k.folder('watch')), 'room_aaaaaaaaaaaa')
        had = os.path.isdir(folder)
        k.emit('room.thrown_away', 'Mara\'s room was thrown away', coworker='Mara', room='room_aaaaaaaaaaaa')
        check('recordings and the feed go when the room is thrown away', had and until(lambda: not os.path.exists(folder), 5))
        st, body = office.call('GET', '/cos/watch/recordings?room=room_aaaaaaaaaaaa')
        check('and are no longer listed', body['recordings'] == [])
    finally:
        if office:
            office.close()
        if desk:
            desk.close()
        shutil.rmtree(tmp, ignore_errors=True)

    for s in SKIPPED:
        print('  skipped: ' + s)
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
