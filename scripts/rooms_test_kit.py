#!/usr/bin/env python3
"""What the rooms suites share: a real office, real rooms of every kind this
machine can make, and a second pass as an ordinary account.

A suite is a function `suite(kit, kind)`. `main(suite)` runs it once for each
kind of room the current account can make here ('container', 'sandbox'), and,
when the suite was started as root, once more as an account with no rights at
all (uid 65534), because namespaces behave differently for the two.

Folders are made under /home, never /tmp: the old office's sandbox treats the
temporary folder as its own.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                      # noqa: E402
from cos import rooms           # noqa: E402

FAILS = []
WHO = 'root' if hasattr(os, 'geteuid') and os.geteuid() == 0 else 'an ordinary account'


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ((' : ' + str(detail)[:300]) if detail and not cond else ''))
    if not cond:
        FAILS.append(name)


class Asks(object):
    """Stands in for the office's approval tray: the person's answers."""

    def __init__(self):
        self.entries, self.dropped, self.next = [], [], None

    def new(self, payload):
        e = dict(payload, id='ce_%d' % len(self.entries), decision=None, reason='', event=threading.Event())
        self.entries.append(e)
        if self.next is not None:
            yes, self.next = self.next, None

            def go():
                time.sleep(0.2)
                e['decision'] = 'allow' if yes else 'deny'
                e['event'].set()
            threading.Thread(target=go, daemon=True).start()
        return e

    def drop(self, aid):
        self.dropped.append(aid)


class Kit(object):
    def __init__(self, top):
        self.top = top
        self.home = os.path.join(top, 'home')
        os.makedirs(self.home, exist_ok=True)
        os.environ['HOME'] = self.home
        self.asks = Asks()
        self.kernels = []
        self.n = 0
        self.office_proc = None
        self.port = 0

    def folder(self, name):
        self.n += 1
        d = os.path.join(self.top, '%s-%d' % (name, self.n))
        os.makedirs(d)
        return d

    def project(self, name='Website'):
        d = os.path.join(self.folder('projects'), name)
        os.makedirs(os.path.join(d, 'src'))
        os.makedirs(os.path.join(d, 'node_modules', 'left-pad'))
        for rel, text in (('index.html', '<h1>Prices</h1>\n<p>Old price</p>\n'), ('src/app.py', 'print("one")\n'),
                          ('src/old.py', 'print("goes")\n'), ('README.md', '# Website\n'),
                          ('node_modules/left-pad/index.js', 'module.exports = 1\n'),
                          ('.env', 'STRIPE_SECRET_KEY=sk_live_do_not_copy\n')):
            with open(os.path.join(d, rel), 'w') as f:
                f.write(text)
        with open(os.path.join(d, 'logo.png'), 'wb') as f:
            f.write(b'\x89PNG\r\n\x1a\n\0\0\0' + bytes(range(256)) * 4)
        return d

    def kernel(self, kind, state=None, **env):
        """An office's kernel with doors and rooms, making rooms of `kind`."""
        os.environ['CAFRESO_ROOM_KIND'] = kind
        for k, v in env.items():
            os.environ[k] = str(v)
        state = state or self.folder('state')
        k = cos.Kernel(state, cos.Office(new_approval=self.asks.new, drop_approval=self.asks.drop, root=ROOT,
                                         port=lambda: self.port)).load(('doors', 'rooms'))
        for name in env:
            os.environ.pop(name, None)
        self.kernels.append(k)
        return k

    def crash(self, k):
        """The office is gone without a goodbye: nothing is tidied."""
        r = rooms._ALL.pop(id(k), None)
        if r:
            r.stop.set()
            for live in r.live.values():
                if live.get('gate'):
                    live['gate'].close()
        if k in self.kernels:
            self.kernels.remove(k)

    def office(self, port=8924, allowed=''):
        """A real office: serve.py, listening. → its port"""
        state = self.folder('office-state')
        env = dict(os.environ, PORT=str(port), CAFRESOHQ_HQ_STATE_DIR=state, CAFRESOHQ_ALLOWED_DIRS=allowed or self.top)
        env.pop('CAFRESO_ROOM_KIND', None)
        log = open(os.path.join(self.top, 'office-%d.log' % self.n), 'w')
        self.office_state = state
        self.office_env = env
        self.office_proc = subprocess.Popen([sys.executable, os.path.join(ROOT, 'serve.py')], cwd=ROOT, env=env,
                                            stdout=log, stderr=subprocess.STDOUT)
        self.port = port
        return self.wait_office()

    def wait_office(self):
        for _ in range(150):
            try:
                self.http('GET', '/cos/about')
                return self.port
            except Exception:
                if self.office_proc.poll() is not None:
                    break
                time.sleep(0.2)
        raise RuntimeError('the office did not start')

    def restart_office(self, hard=True):
        (self.office_proc.kill if hard else self.office_proc.terminate)()
        self.office_proc.wait()
        log = open(os.path.join(self.top, 'office-again.log'), 'a')
        self.office_proc = subprocess.Popen([sys.executable, os.path.join(ROOT, 'serve.py')], cwd=ROOT,
                                            env=self.office_env, stdout=log, stderr=subprocess.STDOUT)
        return self.wait_office()

    def http(self, method, path, body=None):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'content-type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read().decode() or '{}')
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or '{}')

    def close(self):
        for k in list(self.kernels):
            try:
                for r in rooms.all(k):
                    rooms.throw_away(k, r['id'])
                rooms.shutdown(k)
            except Exception as e:
                print('  (tidying: %s)' % e)
        if self.office_proc:
            try:
                for r in self.http('GET', '/cos/rooms')[1].get('rooms', []):
                    self.http('POST', '/cos/rooms/%s/throw-away' % r['id'])
            except Exception:
                pass
            self.office_proc.terminate()
            try:
                self.office_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.office_proc.kill()


def kinds_here(k_probe):
    """The kinds of room this account can really make on this machine."""
    out = []
    for kind in ('container', 'sandbox'):
        os.environ['CAFRESO_ROOM_KIND'] = kind
        r = rooms.Rooms(k_probe)
        if r.can()['kind'] == kind:
            out.append(kind)
    os.environ.pop('CAFRESO_ROOM_KIND', None)
    return out


def main(suite, title):
    inner = '--inner' in sys.argv
    base = os.environ.get('COS_ROOMS_TEST_DIR') or tempfile.mkdtemp(prefix='cos-rooms-test-', dir='/home' if os.access('/home', os.W_OK) else None)
    kit = Kit(base)
    code = 0
    try:
        probe = cos.Kernel(kit.folder('probe'), cos.Office(root=ROOT))
        kinds = kinds_here(probe)
        print('%s, as %s. Kinds of room this account can make here: %s' % (title, WHO, ', '.join(kinds) or 'none'))
        if not kinds:
            print('  (no room on this machine can run a command for this account, so there is nothing to test here)')
        for kind in kinds:
            print('\n== %s room, as %s ==' % (kind, WHO))
            suite(kit, kind)
    finally:
        kit.close()
        if not inner:
            for _ in range(3):
                shutil.rmtree(base, ignore_errors=True)
    if not inner and WHO == 'root' and shutil.which('setpriv'):
        again = tempfile.mkdtemp(prefix='cos-rooms-test-', dir='/home')
        os.chown(again, 65534, 65534)
        print('\n---- once more, as an account with no rights (uid 65534) ----')
        env = {k: v for k, v in os.environ.items() if k not in ('CAFRESO_ROOM_KIND',)}
        env.update(COS_ROOMS_TEST_DIR=again, HOME=again, PYTHONDONTWRITEBYTECODE='1')
        code = subprocess.call(['setpriv', '--reuid=65534', '--regid=65534', '--clear-groups', sys.executable,
                                os.path.abspath(sys.argv[0]), '--inner'], env=env, cwd=again)
        subprocess.call(['rm', '-rf', again])
    if FAILS or code:
        print('\n%d FAILED%s' % (len(FAILS), ' (and the second pass failed)' if code else ''))
        for f in FAILS:
            print('  - ' + f)
        sys.exit(1)
    if inner:
        print('\nall passed (as an account with no rights)')
    else:
        print('\nall passed')
