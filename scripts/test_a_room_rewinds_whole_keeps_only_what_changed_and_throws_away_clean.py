#!/usr/bin/env python3
"""A room is only a safe place to break things if breaking them can be undone,
and only useful if the good part can be brought out, exactly.

What must hold, for every kind of room this machine can make, as root and as
an ordinary account:
  · a restore point covers the whole room: after installing a package,
    changing a setting and editing the project, rewind leaves none of it, and
    none of it ever reached the real computer
  · a second restore point costs what changed, not another copy of the room
  · changes lists what the room added, changed and removed against the
    person's real folder, with a text diff; a picture is named, not dumped;
    folders that tools rebuild (node_modules) are not changes
  · Keep from a job asks the keep door: no means nothing is written; yes
    copies exactly the changes; a file the person edited meanwhile stops the
    whole Keep and is named; nothing is ever written outside the project
  · Keep pressed in the app is the person's yes and asks nobody
  · what is kept is what was shown: a room that changes meanwhile stops it, and
    a link put in a file's place is never followed
  · Throw away leaves nothing: no folder, no process, no mount

Run: python3 scripts/test_a_room_rewinds_whole_keeps_only_what_changed_and_throws_away_clean.py
"""
import base64
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rooms_test_kit as kit_mod                        # noqa: E402
from rooms_test_kit import check, rooms                 # noqa: E402
import cos                                              # noqa: E402
from cos import rooms_files                             # noqa: E402


def wheel(folder):
    """A real Python package, built here so installing it needs no network."""
    path = os.path.join(folder, 'cosroomdemo-1.0-py3-none-any.whl')
    parts = {'cosroomdemo/__init__.py': 'WHERE = "installed in a room"\n',
             'cosroomdemo-1.0.dist-info/METADATA': 'Metadata-Version: 2.1\nName: cosroomdemo\nVersion: 1.0\n',
             'cosroomdemo-1.0.dist-info/WHEEL': 'Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n'}
    record = ''
    for name, text in parts.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b'=').decode()
        record += '%s,sha256=%s,%d\n' % (name, digest, len(text))
    parts['cosroomdemo-1.0.dist-info/RECORD'] = record + 'cosroomdemo-1.0.dist-info/RECORD,,\n'
    with zipfile.ZipFile(path, 'w') as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return os.path.basename(path)


def deb(folder):
    """A real Debian package with one program in it. '' when this machine cannot build one."""
    if not shutil.which('dpkg-deb'):
        return ''
    src = os.path.join(folder, 'deb-src')
    os.makedirs(os.path.join(src, 'DEBIAN'))
    os.makedirs(os.path.join(src, 'usr/bin'))
    with open(os.path.join(src, 'DEBIAN/control'), 'w') as f:
        f.write('Package: cos-room-demo\nVersion: 1.0\nArchitecture: all\nMaintainer: test <t@example.invalid>\n'
                'Description: a program installed in a room\n')
    with open(os.path.join(src, 'usr/bin/cos-room-demo'), 'w') as f:
        f.write('#!/bin/sh\necho "hello from a room"\n')
    os.chmod(os.path.join(src, 'usr/bin/cos-room-demo'), 0o755)
    out = subprocess.run(['dpkg-deb', '--root-owner-group', '--build', src, os.path.join(folder, 'cos-room-demo.deb')],
                         capture_output=True)
    shutil.rmtree(src)
    return 'cos-room-demo.deb' if out.returncode == 0 else ''


def suite(kit, kind):
    k = kit.kernel(kind)
    project = kit.project()
    outside = kit.folder('outside')
    os.symlink(outside, os.path.join(project, 'shared'))
    whl = wheel(project)
    with open(os.path.join(project, 'photos.bin'), 'wb') as f:      # something heavy, so a second copy would show
        f.write(os.urandom(1 << 20))
    pkg = deb(project) if kind == 'container' else ''
    room = rooms.make(k, project, coworker='Mara', job='job_7')
    rid = room['id']
    box = rooms._of(k)
    here = str(box.at(rid))
    sh = lambda cmd, **kw: rooms.run(k, rid, cmd, timeout=120, **kw)
    code = lambda cmd, **kw: sh(cmd, **kw)['code']
    root = kind == 'container'

    check('a new room has one restore point: as it arrived',
          [p['label'] for p in room['restore_points']] == ['When the room was made'] and room['changes']['files'] == 0)

    # ── a restore point covers the whole room ───────────────────────────────
    before = rooms.save(k, rid, 'Before the job')
    install = 'pip install --no-index --no-deps ./%s' % whl if root else 'pip install --user --no-index --no-deps ./%s' % whl
    out = sh(install + ' 2>&1 | tail -3', root=root)
    check('a package installs inside the room', code('python3 -c "import cosroomdemo; print(cosroomdemo.WHERE)"') == 0, out['out'])
    if pkg:
        out = sh('dpkg -i ./%s 2>&1 | tail -4' % pkg, root=True)
        check('a system package installs inside the room, as its root',
              sh('cos-room-demo')['out'].strip() == 'hello from a room' and code('dpkg -s cos-room-demo') == 0, out['out'])
    setting = 'sudo sh -c "echo room-setting > /etc/cos-room-setting"' if root else 'mkdir -p ~/.config/tool && echo room-setting > ~/.config/tool/settings'
    read_setting = 'cat /etc/cos-room-setting' if root else 'cat ~/.config/tool/settings'
    check('a setting can be changed in the room', code(setting) == 0 and sh(read_setting)['out'].strip() == 'room-setting')
    sh('echo "<p>New price</p>" >> index.html; echo draft > notes.txt; rm src/old.py; mkdir -p node_modules/x && echo 1 > node_modules/x/i.js')
    check('none of it reached the real computer',
          subprocess.call([sys.executable, '-c', 'import cosroomdemo'], stderr=subprocess.DEVNULL) != 0
          and not os.path.exists('/usr/bin/cos-room-demo') and not os.path.exists('/etc/cos-room-setting')
          and not os.path.exists(os.path.join(project, 'notes.txt')) and os.path.exists(os.path.join(project, 'src/old.py')))

    store = lambda: rooms_files.tree_size(os.path.join(here, 'store'))
    whole = store()
    sh('echo small >> README.md')
    mid = rooms.save(k, rid, 'Halfway')
    grew = store() - whole
    check('a second restore point costs what changed, not another copy', whole > 1 << 20 and grew < 256 << 10, (whole, grew))
    if root:
        layers = sorted(os.listdir(os.path.join(here, 'sys/layers')))
        check('the room\'s disk is kept as layers, one more for this restore point', len(layers) >= 2 and layers[0] == '0', layers)
        check('and the layer holds the installed package', any(
            os.path.exists(os.path.join(here, 'sys/layers', n, 'usr', 'bin', 'cos-room-demo')) for n in layers) or not pkg)
    sh('echo later >> README.md; echo more > later.txt')
    points = [p['label'] for p in rooms.get(k, rid)['restore_points']]
    check('restore points are listed in order', points == ['When the room was made', 'Before the job', 'Halfway'], points)

    after = rooms.rewind(k, rid, mid['id'])
    check('rewinding to the middle keeps what was there then',
          'later' not in sh('cat README.md')['out'] and 'small' in sh('cat README.md')['out'] and code('test -e later.txt') != 0
          and code('python3 -c "import cosroomdemo"') == 0 and sh(read_setting)['out'].strip() == 'room-setting')
    after = rooms.rewind(k, rid, before['id'])
    check('rewinding further back takes the later points with it',
          [p['label'] for p in after['restore_points']] == ['When the room was made', 'Before the job'])
    check('after rewind the installed package is gone', code('python3 -c "import cosroomdemo"') != 0)
    if pkg:
        check('and the system package, with its record', code('cos-room-demo') != 0 and code('dpkg -s cos-room-demo') != 0
              and code('test -e /usr/bin/cos-room-demo') != 0)
    check('and the setting', code(read_setting.replace('cat', 'test -e')) != 0)
    out = sh('cat index.html; ls; ls src; ls node_modules')['out']
    check('and the project is exactly as it was, down to the folders tools rebuild',
          'New price' not in out and 'notes.txt' not in out and 'old.py' in out and out.split() .count('x') == 0, out)
    check('a rewind to a point that is gone is refused in words',
          k.call('POST', '/cos/rooms/%s/rewind' % rid, body={'point': mid['id']})[0] == 404)
    check('the room shows no changes again', rooms.changes(k, rid)['files'] == [])

    # ── what changed ────────────────────────────────────────────────────────
    sh('echo "<p>New price</p>" >> index.html; echo draft > notes.txt; rm src/old.py; chmod +x src/app.py; '
       'mkdir -p node_modules/x && echo 1 > node_modules/x/i.js; printf "\\211PNG\\r\\n\\032\\n\\000\\000new" > logo.png; '
       'mkdir -p deep/er && echo d > deep/er/file.txt')
    ch = rooms.changes(k, rid)
    got = {f['path']: f['kind'] for f in ch['files']}
    check('changes lists what was added, changed and removed',
          got == {'index.html': 'changed', 'notes.txt': 'added', 'src/old.py': 'removed', 'src/app.py': 'changed',
                  'logo.png': 'changed', 'deep/er/file.txt': 'added'}, got)
    check('with a diff a person can read', '+<p>New price</p>' in ch['diff'] and '-print("goes")' in ch['diff'] and '+draft' in ch['diff'])
    check('a picture is named, not dumped', 'Binary file logo.png changed' in ch['diff'] and 'PNG' not in ch['diff'].replace('logo.png', '')
          and next(f for f in ch['files'] if f['path'] == 'logo.png')['binary'])
    check('folders that tools rebuild are not changes', not any('node_modules' in p for p in got))
    listed = next(r for r in k.call('GET', '/cos/rooms')[1]['rooms'] if r['id'] == rid)
    check('the list of rooms carries the count', listed['changes']['files'] == 6 and listed['changes']['added'] >= 3)

    # ── Keep ────────────────────────────────────────────────────────────────
    asked = lambda: len([e for e in k.bus.recent(kinds='door.asked')])
    with open(os.path.join(project, 'index.html'), 'a') as f:
        f.write('<p>The person edited this too</p>\n')
    n = asked()
    d = rooms.keep(k, rid)
    check('a file the person changed meanwhile stops the whole Keep, and is named',
          not d.allowed and 'index.html' in d.reason and asked() == n, d.reason)
    check('and nothing at all was written', not os.path.exists(os.path.join(project, 'notes.txt'))
          and os.path.exists(os.path.join(project, 'src/old.py')))
    st, body = k.call('POST', '/cos/rooms/%s/keep' % rid)
    check('the Keep button is refused the same way, in a sentence', st == 409 and 'index.html' in body['error'], body)
    with open(os.path.join(project, 'index.html'), 'w') as f:
        f.write('<h1>Prices</h1>\n<p>Old price</p>\n')
    with open(os.path.join(project, 'mine.txt'), 'w') as f:
        f.write('a file only the person has\n')

    kit.asks.next = False
    d = rooms.keep(k, rid)
    check('Keep from a job asks the keep door, and a no keeps everything out',
          not d.allowed and asked() == n + 1 and not os.path.exists(os.path.join(project, 'notes.txt')))
    ask = kit.asks.entries[-1]
    check('the card says what and where', ask['tool'] == 'door:keep' and ask['summary'] == 'Keep 6 changed files in Website'
          and 'notes.txt' in ask['input']['detail'] and ask['cwd'] == os.path.realpath(project), ask)

    sh('rm shared; mkdir shared; echo escaped > shared/planted.txt')
    kit.asks.next = True
    d = rooms.keep(k, rid)
    check('a change that would land outside the project is never written',
          not d.allowed and not os.path.exists(os.path.join(outside, 'planted.txt')) and os.listdir(outside) == []
          and not os.path.exists(os.path.join(project, 'notes.txt')), d.reason)
    sh('rm -r shared; ln -s "%s" shared' % outside)

    kit.asks.next = True
    d = rooms.keep(k, rid)
    read = lambda rel: open(os.path.join(project, rel)).read()
    check('a yes keeps the changes', d.allowed and d.by == 'person', d.reason)
    check('exactly those changes: added, changed, removed, and the right to run',
          read('index.html').endswith('<p>New price</p>\n') and read('notes.txt') == 'draft\n' and read('deep/er/file.txt') == 'd\n'
          and not os.path.exists(os.path.join(project, 'src/old.py')) and os.access(os.path.join(project, 'src/app.py'), os.X_OK)
          and open(os.path.join(project, 'logo.png'), 'rb').read().endswith(b'new'))
    check('and nothing else: the person\'s own file, the .env and node_modules are as they were',
          read('mine.txt') == 'a file only the person has\n' and read('.env') == 'STRIPE_SECRET_KEY=sk_live_do_not_copy\n'
          and not os.path.exists(os.path.join(project, 'node_modules/x')) and os.listdir(outside) == []
          and os.path.islink(os.path.join(project, 'shared')))
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        st = os.stat(os.path.join(project, 'notes.txt'))
        check('files kept by an office run as root belong to the folder\'s owner, not the room\'s account',
              st.st_uid == os.stat(project).st_uid)
    kept = rooms.get(k, rid)
    check('the room says it was kept, and has nothing left to keep', kept['state'] == 'kept' and kept['changes']['files'] == 0
          and rooms.changes(k, rid)['files'] == [])
    check('Keep again says there is nothing to keep', not rooms.keep(k, rid).allowed)

    sh('echo "<p>Second round</p>" >> index.html')
    n = asked()
    st, body = k.call('POST', '/cos/rooms/%s/keep' % rid, body={})
    check('Keep that does not say what was seen keeps nothing', st == 409 and 'Second round' not in read('index.html'), body)
    st, body = k.call('POST', '/cos/rooms/%s/keep' % rid, body={'seen': k.call('GET', '/cos/rooms/' + rid)[1]['changes']['seen']})
    check('Keep pressed in the app is the person\'s yes: it asks nobody and copies the change',
          st == 200 and body['kept'] == 1 and asked() == n and read('index.html').endswith('<p>Second round</p>\n'), body)

    # ── a room that changes under the person's eyes ─────────────────────────
    secret = os.path.join(kit.folder('private'), 'id_key')
    with open(secret, 'w') as f:
        f.write('PRIVATE KEY\n')
    copy = os.path.join(here, 'project')
    sh('echo fine > swap.txt; mkdir -p way; echo fine > way/in.txt')
    st, body = k.call('GET', '/cos/rooms/' + rid)
    seen = body['changes']['seen']
    sh('echo not-shown > late.txt')
    st, body = k.call('POST', '/cos/rooms/%s/keep' % rid, body={'seen': seen})
    check('Keep is for the changes on the screen: one made since then stops it', st == 409 and 'changed after' in body['error']
          and not os.path.exists(os.path.join(project, 'late.txt')), body)
    out = []
    t = threading.Thread(target=lambda: out.append(rooms.keep(k, rid)))
    count = len(kit.asks.entries)
    t.start()
    while len(kit.asks.entries) == count:
        time.sleep(0.05)
    sh('echo other words > swap.txt')
    kit.asks.entries[-1]['decision'] = 'allow'
    kit.asks.entries[-1]['event'].set()
    t.join(20)
    check('and a yes is for what the card said', out and not out[0].allowed and 'changed after' in out[0].reason
          and not os.path.exists(os.path.join(project, 'swap.txt')), out and out[0].reason)

    def swapped(label, swap, back):
        """What a program in the room can do between the office's look and its copy."""
        with box.lock_of(rid):
            found, why = box.keep_plan(box.rooms[rid])
            swap()
            try:
                box.keep_now(box.rooms[rid], found)
                said = 'kept'
            except cos.Problem as e:
                said = str(e)
        got = ''.join(open(os.path.join(d, n), errors='replace').read() for d, _, names in os.walk(project) for n in names)
        check(label, 'changed after' in said and 'PRIVATE' not in got and not os.path.exists(os.path.join(project, 'late.txt')), why or said)
        back()
    f1, d1 = os.path.join(copy, 'swap.txt'), os.path.join(copy, 'way')

    def link(at, to):
        os.rename(at, at + '.away')
        os.symlink(to, at)

    def unlink(at):
        os.unlink(at)
        os.rename(at + '.away', at)
    swapped('a file swapped for a link to a private one is not followed', lambda: link(f1, secret), lambda: unlink(f1))
    os.rename(secret, os.path.join(os.path.dirname(secret), 'in.txt'))
    swapped('nor a folder swapped for one', lambda: link(d1, os.path.dirname(secret)), lambda: unlink(d1))
    link(d1, os.path.dirname(secret))
    check('nothing behind a link is read for a restore point', not any(
        rel.startswith('way/') for rel in rooms_files.scan(copy, store=rooms_files.Store(os.path.join(here, 'store')))))
    try:
        rooms_files.open_in(copy, 'way/in.txt').close()
        check('or for the changes on the screen', False)
    except OSError:
        check('or for the changes on the screen', True)
    unlink(d1)
    os.symlink(os.path.join(outside, 'planted'), os.path.join(project, 'swap.txt.cafreso-part'))
    n = os.path.join(copy, '.GIT')          # .git itself, on a Mac or on Windows
    os.makedirs(n + '/hooks')
    with open(n + '/hooks/post-commit', 'w') as f:
        f.write('#!/bin/sh\n')
    st, body = k.call('POST', '/cos/rooms/%s/keep' % rid, body={'seen': k.call('GET', '/cos/rooms/' + rid)[1]['changes']['seen']})
    check('what is shown is kept', st == 200 and read('swap.txt') == 'other words\n' and read('late.txt') == 'not-shown\n', body)
    check('never through a link left in the real folder', os.listdir(outside) == [])
    check('and nothing for git to run, however its folder is spelled', not os.path.exists(os.path.join(project, '.GIT')))

    # ── restore points by hand, and Throw away ──────────────────────────────
    st, body = k.call('POST', '/cos/rooms/%s/save' % rid, body={'label': 'Looks good'})
    check('the person can save a restore point from the app', st == 200 and body['room']['restore_points'][-1]['label'] == 'Looks good')
    sh('setsid sleep 300 >/dev/null 2>&1 &')
    keeper = (box.rooms[rid].get('keeper') or {}).get('pid')
    st, body = k.call('POST', '/cos/rooms/%s/throw-away' % rid)
    check('Throw away removes the room\'s folder', st == 200 and not os.path.exists(here))
    if root:
        check('and everything that ran in it', not rooms._started(keeper)
              and rid not in subprocess.run(['ps', '-eo', 'args'], capture_output=True, text=True).stdout)
        with open('/proc/mounts') as f:
            check('and leaves no mount behind', rid not in f.read())
    gone = rooms.get(k, rid)
    check('a thrown-away room is remembered only by name', gone and gone['state'] == 'thrown_away' and rooms.all(k) == [])
    check('using it afterwards is refused in a sentence', k.call('GET', '/cos/rooms/' + rid) == (404, {'ok': False, 'error': 'That room has gone.'}))
    kinds = [e['kind'] for e in k.bus.recent(kinds='room.')]
    check('every step is in the list of what happened',
          all(x in kinds for x in ('room.made', 'room.saved', 'room.rewound', 'room.kept', 'room.thrown_away')), kinds)
    texts = ' '.join(e['text'] for e in k.bus.recent(kinds='room.'))
    check('in plain words with no ids in them', 'room_' not in texts and 'point_' not in texts and 'Mara' in texts, texts)


if __name__ == '__main__':
    kit_mod.main(suite, 'A room rewinds whole, keeps only what changed, and throws away clean')
