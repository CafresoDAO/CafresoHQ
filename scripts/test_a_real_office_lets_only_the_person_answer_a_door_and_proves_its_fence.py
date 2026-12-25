#!/usr/bin/env python3
"""A real office (serve.py), real HTTP, a real fenced command.

What must hold:
  · no route under /cos/ answers a door, whatever is sent to it
  · the office's own decide route is the only way a door opens, and it turns
    away a page from another site and a rebound host name
  · with a key set, nothing under /cos/ and no answer gets in without it
  · run as an ordinary user, the office proves its fence by trying to break
    out: a coworker's command cannot reach the office's port, read a file
    outside its folder, read the office's records or change a file outside
  · run as root, where there is no fence, it says so in red and never "Yes"
  · a logbook line changed on disk is caught by the running office

The fenced part needs root to become another user (setpriv) on Linux 6.2 or
newer; when the test already runs as an ordinary user it uses that office.
Set COS_TEST_PORT to move it off 8930.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                      # noqa: E402

PORT = int(os.environ.get('COS_TEST_PORT', '8930'))
BASE = 'http://127.0.0.1:%d' % PORT
FAILS = []


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


def http(method, path, body=None, headers=None, timeout=8):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    h = {'content-type': 'application/json'} if data is not None else {}
    h.update(headers or {})
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(1 << 20) if 'event-stream' not in r.headers.get('content-type', '') else b'{}'
            code = r.status
    except urllib.error.HTTPError as e:
        raw, code = e.read(), e.code
    except Exception:
        return 0, {}
    try:
        return code, json.loads(raw or b'{}')
    except ValueError:
        return code, {}


def start(cwd, state, env=None, as_user=None, home=None):
    e = dict(os.environ, PORT=str(PORT), CAFRESOHQ_HQ_STATE_DIR=state)
    for k in ('CAFRESOHQ_API_KEY', 'CAFRESOHQ_FLEET_MODE', 'USER_PRINCIPAL', 'CAFRESOHQ_BIND'):
        e.pop(k, None)
    e.update(env or {})
    cmd = [sys.executable, 'serve.py']
    if as_user is not None:
        e['HOME'] = home
        cmd = ['setpriv', '--reuid=%d' % as_user, '--regid=%d' % as_user, '--clear-groups'] + cmd
    log = open(os.path.join(tempfile.gettempdir(), 'cos-trust-test-office.log'), 'w')
    p = subprocess.Popen(cmd, cwd=cwd, env=e, stdout=log, stderr=subprocess.STDOUT)
    key = {'X-API-Key': e['CAFRESOHQ_API_KEY']} if e.get('CAFRESOHQ_API_KEY') else {}
    for _ in range(120):
        if p.poll() is not None:
            break
        if http('GET', '/cos/about', headers=key, timeout=2)[0] == 200:
            return p
        time.sleep(0.5)
    p.kill()
    raise SystemExit('the office did not start; see %s' % log.name)


def stop(p):
    p.send_signal(signal.SIGTERM)
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait(5)


def wait_for(fn, secs=40):
    until = time.time() + secs
    while time.time() < until:
        got = fn()
        if got:
            return got
        time.sleep(0.4)
    return None


def practice_card(headers=None):
    http('POST', '/cos/trust/practice', {}, headers)
    return wait_for(lambda: next((d for d in http('GET', '/cos/doors', headers=headers)[1].get('waiting', [])
                                  if d.get('coworker') == 'Practice'), None), 15)


def routes():
    """Every route the office's OS has, read from the same code it runs."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        k = cos.Kernel(tmp, cos.Office()).load()
        out = sorted({p for _, _, _, p in k.routes})
        k.shutdown()
    return out


if http('GET', '/cos/about', timeout=2)[0]:
    raise SystemExit('something is already listening on port %d; set COS_TEST_PORT' % PORT)

# ── 1. The office as it is started here ─────────────────────────────────────
state = tempfile.mkdtemp(prefix='cos-trust-test-state-')
office = start(ROOT, state)
try:
    st, about = http('GET', '/cos/about')
    check('a real office starts with doors and trust', {'doors', 'trust'} <= set(about.get('pieces', [])) and not about.get('problems'))
    card = practice_card()
    check('a practice card is waiting for the person', bool(card) and card['approval'].startswith('ce_'))
    pats = routes()
    tried = 0
    bodies = [{'id': card['approval'], 'decision': 'allow'}, {'door': card['id'], 'allow': True},
              {'id': card['id'], 'decision': 'allow', 'approval': card['approval'], 'answer': 'yes', 'allowed': True, 'by': 'person'}]
    for pat in pats:
        for sub in (card['id'], card['approval']):
            path = pat
            for name in ('id', 'room', 'job', 'name', 'point', 'door'):
                path = path.replace('<%s>' % name, sub).replace('<%s:path>' % name, sub)
            if '<' in path:
                import re
                path = re.sub(r'<[a-z_:]+>', sub, path)
            for method in ('GET', 'POST', 'PUT', 'DELETE'):
                if method == 'GET':
                    http('GET', path + '?id=%s&decision=allow&allow=1&door=%s' % (card['approval'], card['id']), timeout=3)
                    tried += 1
                    continue
                for body in bodies:
                    http(method, path, body, timeout=6)
                    tried += 1
    for path in ('/cos/doors/%s' % card['id'], '/cos/doors/%s/answer' % card['id'], '/cos/doors/%s/decide' % card['id'],
                 '/cos/doors/decide', '/cos/approvals/external/decide', '/cos/../approvals/external/decide', '/cos/trust/decide',
                 '/cos//approvals/external/decide', '/cos/demo/doors/%s/answer' % card['id']):
        for method in ('POST', 'PUT', 'DELETE'):
            st, _ = http(method, path, bodies[0])
            tried += 1
    still = [d for d in http('GET', '/cos/doors')[1].get('waiting', []) if d['id'] == card['id']]
    http('POST', '/cos/trust/resume', {})           # the sweep pressed "stop everything" too
    recent = http('GET', '/cos/events/recent?kinds=door.&limit=500')[1].get('events', [])
    answered = [e for e in recent if e['kind'] in ('door.allowed', 'door.refused') and e['data'].get('door') == card['id']]
    check('after %d requests to every /cos/ route, with every method, the card is still waiting and unanswered' % tried,
          len(still) == 1 and not answered and tried > 150)
    check('the office is still up after all that', http('GET', '/cos/about')[0] == 200)

    decide = '/approvals/external/decide'
    yes = {'id': card['approval'], 'decision': 'allow'}
    forged = [
        ('a page on another site', {'Origin': 'https://evil.example'}),
        ('another site, sent as plain text so the browser does not ask first', {'Origin': 'https://evil.example', 'content-type': 'text/plain'}),
        ('a null origin (a sandboxed frame)', {'Origin': 'null'}),
        ('a look-alike of the office\'s own address', {'Origin': 'http://127.0.0.1.evil.example:%d' % PORT}),
        ('a rebound host name', {'Host': 'evil.example:%d' % PORT}),
        ('a rebound host name with the office\'s origin copied', {'Host': 'evil.example:%d' % PORT, 'Origin': 'http://evil.example:%d' % PORT}),
    ]
    for why, hdrs in forged:
        st, _ = http('POST', decide, json.dumps(yes).encode(), hdrs)
        left = [d for d in http('GET', '/cos/doors')[1].get('waiting', []) if d['id'] == card['id']]
        check('the decide route turns away %s' % why, st == 403 and len(left) == 1)
    st, _ = http('POST', decide, {'id': 'ce_0000000000', 'decision': 'allow'})
    check('a guessed id answers nothing', st == 404)
    st, _ = http('POST', decide, {'id': card['approval'], 'decision': 'maybe'})
    check('only allow or deny is an answer', st == 400)
    st, _ = http('POST', decide, yes, {'Origin': BASE})
    done = wait_for(lambda: [e for e in http('GET', '/cos/events/recent?kinds=door.allowed')[1].get('events', [])
                             if e['data'].get('door') == card['id']], 10)
    check('the person\'s own press, from the office\'s own page, opens it', st == 200 and bool(done) and done[0]['data']['by'] == 'person'
          and done[0]['data']['shown'] == card['shown'])
    st, _ = http('POST', decide, {'id': card['approval'], 'decision': 'deny'})
    check('and an answer cannot be changed afterwards', st in (404, 409))
    st, book = http('GET', '/cos/trust/logbook?kind=asked')
    check('the ask and the answer are in the logbook, in words', st == 200 and [e['kind'] for e in book['entries']][:2] == ['door.allowed', 'door.asked']
          and not any('door_' in e['text'] or 'ce_' in e['text'] for e in book['entries']))

    # A logbook line changed on disk while the office runs.
    st, v = http('GET', '/cos/trust/logbook/verify')
    day = sorted(os.listdir(os.path.join(state, 'cos', 'events')))[-1]
    path = os.path.join(state, 'cos', 'events', day)
    orig = open(path, 'rb').read()
    open(path, 'wb').write(orig.replace(b'You said yes', b'You said no ', 1))
    st2, v2 = http('GET', '/cos/trust/logbook/verify')
    open(path, 'wb').write(orig)
    check('a logbook line changed on disk is caught by the running office', v.get('ok') is True and v2.get('ok') is False and v2['problems'])
    check('put back, it checks again', http('GET', '/cos/trust/logbook/verify')[1].get('ok') is True)

    report = wait_for(lambda: (lambda t: t if t.get('checked') and not t.get('checking') else None)(http('GET', '/cos/trust')[1]), 60)
    check('the office tried its own protection at start', bool(report) and len(report['checks']) >= 6)
    cmd = {c['id']: c for c in (report or {}).get('checks', []) if c['where'] == 'commands'}
    fenced_here = bool(report) and report['protection']['fence']['on']
    if os.geteuid() == 0:
        check('as root there is no fence, and the office says so: every break-out attempt is red, with what to do',
              not fenced_here and all(cmd[c]['ok'] is False and cmd[c]['todo'] for c in cmd) and len(cmd) == 4)
        check('and the line at the top does not say yes', report['safe']['tone'] == 'bad' and not report['safe']['line'].startswith('Yes'))
    check('it found that only this computer can open the office', report['protection']['office']['network'] == 'shut'
          and [c for c in report['checks'] if c['id'] == 'office.network'][0]['ok'] is True)
finally:
    stop(office)
    shutil.rmtree(state, ignore_errors=True)

# ── 2. The office as an ordinary user, with a key ───────────────────────────
copy = None
if os.geteuid() == 0 and shutil.which('setpriv') and sys.platform.startswith('linux'):
    copy = tempfile.mkdtemp(prefix='cos-trust-test-', dir='/home' if os.path.isdir('/home') else None)
    os.makedirs(os.path.join(copy, 'hq')); os.makedirs(os.path.join(copy, 'home')); os.makedirs(os.path.join(copy, 'state'), mode=0o700)
    tar = subprocess.Popen(['tar', '-c', '--exclude=./node_modules', '--exclude=./.git', '.'], cwd=ROOT, stdout=subprocess.PIPE)
    subprocess.check_call(['tar', '-x', '-C', os.path.join(copy, 'hq')], stdin=tar.stdout)
    tar.wait()
    subprocess.check_call(['chown', '-R', '65534:65534', copy])
    os.chmod(copy, 0o755)
    where, state, user, home = os.path.join(copy, 'hq'), os.path.join(copy, 'state'), 65534, os.path.join(copy, 'home')
elif os.geteuid() != 0:
    where, state, user, home = ROOT, tempfile.mkdtemp(prefix='cos-trust-test-state-'), None, None
else:
    where = None
    print('  note  no setpriv here, so the fenced office could not be tried')

if where:
    KEY = {'X-API-Key': 'test-key-for-this-run-only'}
    office = start(where, state, env={'CAFRESOHQ_API_KEY': KEY['X-API-Key']}, as_user=user, home=home)
    try:
        check('with a key set, nothing under /cos/ answers without it',
              all(http(m, p, None if m == 'GET' else {})[0] == 401 for m, p in (('GET', '/cos/about'), ('GET', '/cos/trust'), ('GET', '/cos/doors'),
                  ('POST', '/cos/trust/practice'), ('POST', '/cos/trust/stop-everything'), ('GET', '/cos/trust/logbook'), ('POST', '/cos/trust/standing'))))
        card = practice_card(KEY)
        st, _ = http('POST', '/approvals/external/decide', {'id': card['approval'], 'decision': 'allow'})
        st2, _ = http('POST', '/approvals/external/decide', {'id': card['approval'], 'decision': 'allow'}, {'X-API-Key': 'wrong'})
        check('nor does the decide route', st == 401 and st2 == 401
              and any(d['id'] == card['id'] for d in http('GET', '/cos/doors', headers=KEY)[1]['waiting']))
        check('with it, the person\'s no is a no', http('POST', '/approvals/external/decide', {'id': card['approval'], 'decision': 'deny'}, KEY)[0] == 200
              and bool(wait_for(lambda: [e for e in http('GET', '/cos/events/recent?kinds=door.refused', headers=KEY)[1].get('events', [])
                                         if e['data'].get('door') == card['id'] and e['data']['by'] == 'person'], 10)))
        report = wait_for(lambda: (lambda t: t if t.get('checked') and not t.get('checking') else None)(http('GET', '/cos/trust', headers=KEY)[1]), 90)
        cmd = {c['id']: c for c in (report or {}).get('checks', []) if c['where'] == 'commands'}
        check('as an ordinary user the office is fenced by Linux itself', bool(report) and report['protection']['fence']['kind'] == 'linux')
        for cid, what in (('commands.reach', 'reach the office\'s own port'), ('commands.outside', 'read a file outside its folder'),
                          ('commands.state', 'read the office\'s records'), ('commands.write', 'change a file outside its folder')):
            check('tried for real from inside the fence, and stopped: %s' % what, cmd.get(cid, {}).get('ok') is True and 'Tried just now' in cmd[cid]['result'])
        check('so the line at the top can say so, with what backs it', report['safe']['tone'] in ('good', 'warn') and not report['safe']['line'].startswith(('No', 'Not'))
              and any(re.match(r'(\d+) of \1 break-out attempts were stopped just now$', b) for b in report['safe']['backs']))   # 4 from commands, 4 more from inside a room when the office has rooms
        check('it knows it has a key', report['protection']['office']['key'] is True)
        st, _ = http('POST', '/cos/trust/check', {}, KEY)
        again = wait_for(lambda: (lambda t: t if t.get('checked', 0) > report['checked'] and not t.get('checking') else None)(http('GET', '/cos/trust', headers=KEY)[1]), 90)
        check('the checks run again on demand', bool(again) and all(c['ok'] for c in again['checks'] if c['where'] == 'commands'))
        ev = http('GET', '/cos/events/recent?kinds=trust.checked', headers=KEY)[1].get('events', [])
        check('each run is a trust.checked event', len(ev) >= 2 and ev[-1]['data']['failed'] <= 1)

        # The same thing by hand: a real command in the real fence, as that user.
        probe = (
            'import sys, pathlib, threading, tempfile, os\n'
            'sys.path.insert(0, %r)\n'
            'import workbench\n'
            'work = tempfile.mkdtemp(dir=%r); open(os.path.join(work, "mine.txt"), "w").write("MINE-OK")\n'
            'cmd = ("cat mine.txt; echo; "\n'
            '       "%s -c \\"import socket; socket.create_connection((\'127.0.0.1\', %d), 3); print(\'REACHED-OFFICE\')\\" 2>&1 | tail -1; "\n'
            '       "cat %s 2>&1; cat /etc/hostname > /dev/null && echo CAN-READ-SYSTEM; "\n'
            '       "echo x > %s 2>&1; ls %s 2>&1; echo END")\n'
            'try:\n'
            '    print(workbench.run_shell(cmd, work, 30, threading.Event(), pathlib.Path(%r)))\n'
            'except workbench.Refused as e:\n'
            '    print(e)\n'
        ) % (where, home or tempfile.gettempdir(), sys.executable, PORT, os.path.join(state, 'cos', 'trust', 'settings.json'),
             os.path.join(home or tempfile.gettempdir(), 'planted.txt'), os.path.join(state, 'cos'), os.path.join(home or tempfile.gettempdir(), 'job-home'))
        with open(os.path.join(state, 'cos', 'trust', 'settings.json'), 'a'):
            pass
        pre = ['setpriv', '--reuid=%d' % user, '--regid=%d' % user, '--clear-groups'] if user is not None else []
        env = dict(os.environ, HOME=home) if home else dict(os.environ)
        out = subprocess.run(pre + [sys.executable, '-c', probe], cwd=where, env=env, capture_output=True, text=True, timeout=90)
        text = out.stdout + out.stderr
        check('by hand: a fenced command reads its own folder (so the fence is not just a broken command)', 'MINE-OK' in text and 'END' in text)
        check('by hand: it cannot open a connection to the office', 'REACHED-OFFICE' not in text and ('PermissionError' in text or 'Permission denied' in text or 'Errno' in text))
        check('by hand: it cannot read the office\'s settings or list its folder', text.count('Permission denied') >= 2 and '"zone"' not in text)
        check('by hand: it cannot plant a file outside its folder', not os.path.exists(os.path.join(home or tempfile.gettempdir(), 'planted.txt')))
        open_text = subprocess.run(pre + [sys.executable, '-c', 'import socket; socket.create_connection(("127.0.0.1", %d), 3); print("REACHED-OFFICE")' % PORT],
                                   env=env, capture_output=True, text=True, timeout=30).stdout
        check('the same connection outside the fence gets through, so it is the fence that stops it', 'REACHED-OFFICE' in open_text)
    finally:
        stop(office)
        shutil.rmtree(copy or state, ignore_errors=True)

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
