#!/usr/bin/env python3
"""Rooms in the Cafreso Linux underneath, tried for real: downloads, builds, runs.

    python3 scripts/linux_rooms_for_real.py

For Windows, a Mac, or Linux with Podman (not as root). It takes some minutes
the first time. It makes a machine of its own name in a folder of its own, and
removes both, so an office on this computer is not touched. CI runs it on all
three systems (.github/workflows/linux-rooms.yml).
"""
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
os.environ['CAFRESOHQ_LINUX_NAME'] = 'cafreso-try'
REAL_HOME = os.path.expanduser('~')
os.environ.setdefault('CAFRESOHQ_LINUX_HOME', os.path.join(REAL_HOME, '.cafreso-try'))
import rooms_test_kit as kit_mod            # noqa: E402
from cos import linux, rooms                # noqa: E402

check = kit_mod.check
TOP = tempfile.mkdtemp(prefix='cafreso-rooms-', dir=REAL_HOME)


def step(text):
    print('\n%s  %s' % (time.strftime('%X'), text), flush=True)


def watch(lx):
    last = ''
    while not lx.done.wait(1):
        if lx.setup['step'].split(' (')[0] != last:
            last = lx.setup['step'].split(' (')[0]
            print('  %s  %s' % (time.strftime('%X'), last), flush=True)


def main():
    kit = kit_mod.Kit(TOP)
    os.environ['HOME'] = REAL_HOME          # the machine's own programs keep things there
    k = kit.kernel('')
    rs = rooms._of(k)
    lx = rs.linux
    if not lx.host:
        sys.exit('This computer cannot run them: Windows, a Mac, or Linux as an ordinary user is needed.')
    lx.remove()
    os.environ['CAFRESO_ROOM_KIND'] = 'folder'
    project = kit.project()
    room = rooms.make(k, project, coworker='Mara')
    os.environ['CAFRESO_ROOM_KIND'] = 'linux'
    rid = room['id']

    def sh(cmd, rid=rid, **kw):
        return rooms.run(k, rid, cmd, **kw)

    step('A coworker asks, and the person decides')
    check('a room before the set-up is only a copy', room['kind'] == 'folder', room)
    kit.asks.next = False
    why = rooms.give_linux(k, rid)
    check('a no is a no, and nothing was set up', why and not lx.ready() and rooms.get(k, rid)['kind'] == 'folder', why)
    kit.asks.next = True
    threading.Thread(target=watch, args=(lx,), daemon=True).start()
    began = time.time()
    why = rooms.give_linux(k, rid)
    print('  set up in %d seconds' % (time.time() - began))
    check('a yes sets it up, and the same room has a Linux now', why == '' and rooms.get(k, rid)['kind'] == 'linux', why)
    if kit_mod.FAILS:
        return kit
    check('the question said what it is', 'your other files' in kit.asks.entries[-1].get('detail', str(kit.asks.entries[-1])),
          kit.asks.entries[-1])

    step('Work in it')
    got = sh('id -u; . /etc/cafreso-release; echo $NAME; pwd; cat index.html; ls -a; python3 --version; node --version; git --version')
    check('it is a Cafreso Linux, as root, in the project', got['code'] == 0 and got['out'].startswith('0\nCafreso Linux\n/work\n<h1>Prices'), got)
    check('files that look like keys were not brought', '.env' not in got['out'], got)
    sh('echo "<h1>New</h1>" > index.html; mkdir -p new; echo hi > new/a.txt; chmod +x src/app.py; ln -s a.txt new/link')
    here = pathlib.Path(rooms.path(k, rid))
    check('what it writes is on this computer, in the room\'s copy', (here / 'index.html').read_text().strip() == '<h1>New</h1>')
    (here / 'from-outside.txt').write_bytes(b'to you\n')
    check('and the other way round', sh('cat from-outside.txt')['out'] == 'to you\n')
    check('the real project did not change', 'Old price' in (pathlib.Path(project) / 'index.html').read_text())
    got = sh('git init -q . && git add -A && git commit -qm one && git log --oneline | wc -l')
    check('git works there', got['out'].strip().endswith('1'), got)
    sh('rm -rf .git')
    got = sh('printf "a%.0s" $(seq 100000); echo; echo "quotes \' \\" $HOME \\\\ ünï"; exit 7')
    check('long output, quotes and exit codes come back as they are',
          got['code'] == 7 and got['out'].startswith('… earlier') and got['out'].endswith('quotes \' " /root \\ ünï\n'), got['out'][-80:])
    os.environ['CAFRESOHQ_API_KEY'] = 'sk-do-not-tell'
    check('no key of the office is in there', 'do-not-tell' not in sh('env; cat /proc/1/environ | tr "\\0" "\\n"')['out'])

    step('The network')
    got = sh('apt-get update -q 2>&1 | tail -3 && apt-get install -yq hello 2>&1 | tail -3 && hello', timeout=300)
    check('it can install from the internet', 'Hello, world!' in got['out'], got)
    import http.server
    office = http.server.ThreadingHTTPServer(('0.0.0.0' if sys.platform == 'linux' else '127.0.0.1', 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=office.serve_forever, daemon=True).start()
    port = str(office.server_address[1])
    (here / 'knock.py').write_text(linux._KNOCK)
    got = sh('python3 knock.py %s %s' % (port, linux._my_address()))
    check('it cannot reach this computer', got['out'].strip() == 'shut', got)
    if lx.host.system == 'linux':           # is the knocking any good? Without the wall it must get in.
        out = lx.podman('run', '--rm', '--network', 'slirp4netns:allow_host_loopback=true', linux.IMAGE, 'python3', '-c',
                        linux._KNOCK, port, check=False)
        check('(without the wall the same knocking gets in)', 'open at' in out[1], out)
    got = sh('nft flush ruleset; ip link set lo down; ip addr add 10.9.9.9/8 dev lo; unshare -n true; python3 knock.py %s %s'
             % (port, linux._my_address()))
    check('and cannot open the wall itself', got['out'].strip().endswith('shut') and 'open at' not in got['out'], got)
    got = sh('timeout 8 bash -c "exec 3<>/dev/tcp/1.1.1.1/22" && echo in; '
             'timeout 8 bash -c "exec 3<>/dev/tcp/192.168.1.1/80" && echo in; echo end')
    check('only web sites, nothing at home', 'in\n' not in got['out'], got)
    os.unlink(str(here / 'knock.py'))
    office.shutdown()

    step('Stop, time limits, pause')
    t = time.time()
    got = sh('echo before; sleep 300 & sleep 300', timeout=3)
    check('a command that takes too long is ended', got['code'] == 124 and 'before' in got['out'] and time.time() - t < 30, got)
    stop = threading.Event()
    threading.Timer(3, stop.set).start()
    got = sh('trap "" TERM; while :; do sleep 1; done', stop=stop)
    check('Stop ends one that will not listen', got['code'] == 130, got)
    check('and nothing of them is left', rs.programs(rs.need(rid)) == 0 and 'sleep 300' not in sh('ps ax')['out'], sh('ps ax'))
    try:
        rooms.pause(k, rid)
        out = {}
        th = threading.Thread(target=lambda: out.update(sh('echo woke')))
        th.start()
        th.join(4)
        frozen = th.is_alive()
        rooms.resume(k, rid)
        th.join(30)
        check('a paused room stands still, and goes on', frozen and out.get('out') == 'woke\n', (frozen, out))
    except Exception as e:                                          # noqa: BLE001
        print('  (this system cannot pause a room: %s)' % e)

    step('Restore points')
    a = rooms.save(k, rid, 'With hello')
    sh('apt-get remove -yq hello >/dev/null 2>&1; echo bad > index.html; echo bad > /etc/motd; rm -rf /usr/share/doc')
    check('it was broken', sh('hello')['code'] == 127)
    rooms.save(k, rid, 'Broken')
    rooms.rewind(k, rid, a['id'])
    got = sh('hello; cat index.html; ls /usr/share/doc | wc -l; cat /etc/motd')
    check('rewind brings back what was installed, the files and the settings',
          'Hello, world!' in got['out'] and '<h1>New</h1>' in got['out'] and 'bad' not in got['out'], got)
    first = rooms.get(k, rid)['restore_points'][0]['id']
    rooms.rewind(k, rid, first)
    got = sh('hello; cat index.html')
    check('back to the start: nothing installed, the project as it came', got['code'] == 0 and 'Old price' in got['out']
          and 'not found' in got['out'], got)

    step('Two rooms')
    two = rooms.make(k, project, coworker='Otto')
    check('new rooms are Linux computers from the start', two['kind'] == 'linux', two)
    sh('echo for Otto > $CAFRESO_SHARED/note.txt; echo mine > /root/mine')
    got = sh('cat /shared/note.txt; ls /root/mine; ls /work/..', rid=two['id'])
    check('they share one folder and nothing else', got['out'].startswith('for Otto') and 'No such file' in got['out'], got)
    res = {}
    ths = [threading.Thread(target=lambda i=i: res.update({i: sh('sleep 1; echo %d' % i, rid=(rid, two['id'])[i % 2])['out']})) for i in range(6)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    check('many commands at once', res == {i: '%d\n' % i for i in range(6)}, res)

    step('Sleep, a crash, and keeping the work')
    sh('echo kept > /root/disk; echo "<h1>Final</h1>" > index.html')
    check('it sleeps', rooms.sleep(k, rid) and rooms.get(k, rid)['state'] == 'asleep')
    got = sh('cat /root/disk')
    check('and wakes with its disk as it was', got['out'] == 'kept\n' and rooms.get(k, rid)['state'] == 'ready', got)
    state = str(k.state.parent)
    kit.crash(k)
    k2 = kit.kernel('linux', state=state)
    check('after a crash the room is there, asleep', rooms.get(k2, rid)['state'] == 'asleep', rooms.get(k2, rid))
    got = rooms.run(k2, rid, 'cat /root/disk')
    check('and works', got['out'] == 'kept\n', got)
    kit.asks.next = True
    d = rooms.keep(k2, rid)
    check('Keep puts the work in the real folder', d.allowed and 'Final' in (pathlib.Path(project) / 'index.html').read_text(), d.reason)
    lx2 = rooms._of(k2).linux
    for r in (rid, two['id']):
        rooms.throw_away(k2, r)
    left = lx2.podman('ps', '-aq')[1], [n for n in lx2.podman('images', '--format', '{{.Repository}}')[1].split() if 'room_' in n]
    check('thrown away, nothing of them is left', left == ('', []) and not os.path.exists(str(here)), left)

    step('Removing it')
    third = rooms.make(k2, project, coworker='Kai')
    status, body = k2.call('POST', '/cos/rooms/linux/remove')
    check('it can be removed', status == 200 and not body['linux']['ready'] and not os.path.exists(os.environ['CAFRESOHQ_LINUX_HOME'] + '/ready'), body)
    check('and a room that used it is a copy again', rooms.get(k2, third['id'])['kind'] != 'linux')
    return kit


if __name__ == '__main__':
    kit = None
    try:
        kit = main()
    finally:
        if kit:
            kit.close()
        shutil.rmtree(TOP, ignore_errors=True)
    print('\n%s' % ('%d FAILED: %s' % (len(kit_mod.FAILS), '; '.join(kit_mod.FAILS)) if kit_mod.FAILS else 'all passed'))
    sys.exit(1 if kit_mod.FAILS else 0)
