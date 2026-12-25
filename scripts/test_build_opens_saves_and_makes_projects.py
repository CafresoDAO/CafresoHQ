#!/usr/bin/env python3
"""The Build place (cos/build.py), on real folders and with the office's real
app records (icp_apps.py).

What must hold:
  · it lists the projects in the folders the person opened, and says what each is
  · files are read and saved in the person's own folder; one a coworker changed
    since it was opened is not written over, and a new one does not replace another
  · nothing outside the project can be read or written, not by .. and not by a link
  · a new app has a page that works, is the same app under Online, and says so
  · apps the office made and projects with an icp.yaml are both listed online
"""
import base64
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = os.path.realpath(tempfile.mkdtemp(prefix='build-test-'))
WORK, STATE = os.path.join(TMP, 'Projects'), os.path.join(TMP, 'state')
os.makedirs(WORK)
os.makedirs(STATE)

import cos          # noqa: E402
import icp_apps     # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('  : %s' % (detail,) if detail and not cond else ''))
    if not cond:
        FAILS.append(name)


def put(rel, text='x'):
    full = os.path.join(WORK, *rel.split('/'))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, 'wb') as f:
        f.write(text if isinstance(text, bytes) else text.encode())
    return full


def inside(p):
    p = os.path.realpath(p)
    return p == WORK or p.startswith(WORK + os.sep)


put('Website/index.html', '<h1>Hi</h1>')
put('Website/css/site.css', 'h1 { color: red }')
put('Website/node_modules/x/index.js')
put('Website/.git/config')
put('Website/photo.png', b'\x89PNG\0\0')
put('Tracker/icp.yaml', 'canisters: []')
put('Tracker/web/index.html', '<h1>T</h1>')
with open(os.path.join(TMP, 'secret.txt'), 'w') as f:
    f.write('outside')
os.symlink(os.path.join(TMP, 'secret.txt'), os.path.join(WORK, 'Website', 'link.txt'))
os.symlink(TMP, os.path.join(WORK, 'Website', 'out'))
no = lambda *a, **kw: None      # noqa: E731
apps = icp_apps.IcpApps(STATE, lambda: WORK, inside, no, no, lambda p: False, no, no)
office = cos.Office(allowed_dirs=lambda: [WORK], within_allowed=inside)
office.icp_apps = apps
os.environ['PATH'] = '/usr/bin:/bin'
k = cos.Kernel(STATE, office).load(('doors', 'chain', 'build'))


def get(route, **q):
    return k.call('GET', route, q)


def post(route, **body):
    return k.call('POST', route, body=body)


try:
    check('the pieces start', {'chain', 'build'} <= set(k.pieces) and not k.problems, k.problems)
    ps = {p['name']: p for p in get('/cos/build')[1]['projects']}
    check('both projects are listed, with what they are', set(ps) == {'Website', 'Tracker'} and ps['Website']['kind'] == 'A web page'
          and not ps['Website']['icp'] and ps['Tracker']['icp'], ps)
    w = '/cos/build/' + ps['Website']['id']
    st, one = get(w)
    names = [f['path'] for f in one['files']]
    check('its files, without packages, history or links', names == ['index.html', 'photo.png', 'css/site.css'] or sorted(names) == ['css/site.css', 'index.html', 'photo.png'], names)
    check('and where its page is previewed', base64.urlsafe_b64decode(one['preview'].split('/')[3] + '==').decode() == os.path.join(WORK, 'Website'), one['preview'])
    f = get(w + '/file', path='index.html')[1]
    check('a file opens', f['text'] == '<h1>Hi</h1>' and f['hash'])
    st, o = post(w + '/file', path='index.html', text='<h1>Hello</h1>', hash=f['hash'])
    check('and is saved in the real folder', st == 200 and open(os.path.join(WORK, 'Website', 'index.html')).read() == '<h1>Hello</h1>')
    put('Website/index.html', '<h1>By Mara</h1>')
    st, o2 = post(w + '/file', path='index.html', text='mine', hash=o['hash'])
    check('a file changed since is not written over', st == 409 and 'someone else' in o2['error'] and 'By Mara' in open(os.path.join(WORK, 'Website', 'index.html')).read())
    check('a new file in a new folder', post(w + '/file', path='js/app.js', text='1', hash='')[0] == 200 and os.path.isfile(os.path.join(WORK, 'Website', 'js', 'app.js')))
    st, o = post(w + '/file', path='index.html', text='x', hash='')
    check('a new file never replaces one', st == 409 and 'already' in o['error'])
    check('a picture is not opened as text', get(w + '/file', path='photo.png')[1]['text'] is None)
    for bad in ('../../secret.txt', 'link.txt', 'out/secret.txt', '/etc/passwd', '.git/config', '', 'css/../../Tracker/icp.yaml'):
        a, b = get(w + '/file', path=bad)[0], post(w + '/file', path=bad, text='x', hash='')[0]
        check('neither read nor written: %r' % bad, a >= 400 and b >= 400, (a, b))
    check('what was outside is untouched', open(os.path.join(TMP, 'secret.txt')).read() == 'outside')
    check('a project that is not there says so', get('/cos/build/000000000000')[0] == 404)

    st, o = post('/cos/build', name='My <first> app')
    p = o.get('project') or {}
    page = os.path.join(p.get('path', ''), 'web', 'index.html')
    check('a new app is made, with a page that works', st == 201 and p['icp'] and '&lt;first&gt;' in open(page).read(), o)
    online = {a['id']: a for a in get('/cos/chain/online')[1]['apps']}
    check('it is the same app under Online', p.get('app') in online and online[p['app']]['state'] == 'not_online', list(online))
    check('a project with an icp.yaml is listed beside it', ps['Tracker']['app'] in online, (ps['Tracker'], list(online)))
    check('each says why it cannot go online yet, as this computer has no icp tool', all(not a['can'] and a['why'] for a in online.values()))
    check('an app without a name is refused', post('/cos/build', name='  ')[0] == 400)
finally:
    k.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
