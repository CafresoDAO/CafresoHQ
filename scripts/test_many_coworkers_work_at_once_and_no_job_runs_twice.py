#!/usr/bin/env python3
"""Many coworkers work at once, and no job runs twice (cos/runtime.py).

This starts a real office (serve.py, from a copy of this checkout under /home,
as an ordinary user when the machine allows it), points three of its AIs at
stand-ins on sockets, and runs real jobs end to end. What must hold:

  · six jobs work at the same moment across three coworkers, a seventh waits
    for a free place, each has a room of its own with a restore point saved
    first, and the real project is not touched until the person keeps a room;
  · every job is told to the bus once: queued, started, its steps, done;
  · a job that wants a yes says so, and goes on after the person's yes;
  · a plan runs its steps in order and side by side, hands each result to the
    next, and a step that did not work stops only what depends on it;
  · an office killed in the middle of a plan carries on when it is started
    again, and no step runs twice, also when it died at the very moment a
    step was starting;
  · the day's spending limit warns at 80%, stops new starts when it is
    reached, says so in words, and lets work start when it is raised;
  · a job whose AI goes down in the middle is handed to the next AI, and one
    whose AI was down from the start is too;
  · Stop everything stops every job now, and nothing starts until the person
    says so, wherever it was started from;
  · with no rooms, brains, trust or machine piece the same jobs run the old
    way, in the project folder, and Undo puts the files back.

The AIs are stand-ins that follow the job's own words, so this says nothing
about how well a real one does the work. The rooms, brains, trust and machine
pieces are small stand-ins too, written against docs/os/CONTRACTS.md: the real
ones are other workers' and are tested by them.
"""
import http.server
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, ('' if cond else '  — ' + str(detail)[:700])), flush=True)
    if not cond:
        FAILS.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def until(cond, secs=20, every=0.05):
    end = time.time() + secs
    while time.time() < end:
        got = cond()
        if got:
            return got
        time.sleep(every)
    return cond()


# ── stand-in AIs: each does what the job's own words say ─────────────────────
class Brain(object):
    def __init__(self, name, tokens=10):
        self.name, self.tokens, self.down = name, tokens, False
        self.asked, self.hang = [], threading.Event()
        self.port = free_port()
        brain = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, doc):
                b = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if brain.down:
                    return self._json(503, {'error': {'message': 'down'}})
                self._json(200, {'data': [{'id': 'big-model'}]})

            def do_POST(self):
                try:
                    self.reply()
                except OSError:
                    pass                    # the office hung up: it stopped that job

            def reply(self):
                body = json.loads(self.rfile.read(int(self.headers['content-length'])))
                if brain.down:
                    return self._json(503, {'error': {'message': 'overloaded'}})
                msgs = body.get('messages') or []
                last = max([n for n, m in enumerate(msgs) if m.get('role') == 'user'] or [0])
                task = str(msgs[last].get('content') or '') if msgs else ''
                turn = len([m for m in msgs[last:] if m.get('role') == 'tool'])
                brain.asked.append({'task': task, 'turn': turn, 'all': json.dumps(msgs)})
                step = brain.answer(task, turn)
                if step == 'FAIL':
                    return self._json(400, {'error': {'message': 'the stand-in refuses this job'}})
                if brain.down:
                    return self._json(503, {'error': {'message': 'overloaded'}})
                self.send_response(200)
                self.send_header('content-type', 'text/event-stream')
                self.end_headers()

                def frame(delta, **k):
                    self.wfile.write(b'data: ' + json.dumps({'choices': [dict({'index': 0, 'delta': delta}, **k)]}).encode() + b'\n\n')
                if isinstance(step, str):
                    frame({'content': step})
                else:
                    name, args = step
                    frame({'tool_calls': [{'index': 0, 'id': 'c%d' % turn, 'function': {'name': name, 'arguments': json.dumps(args)}}]})
                frame({}, finish_reason='stop')
                self.wfile.write(('data: {"choices":[],"usage":{"prompt_tokens":%d,"completion_tokens":5}}\n\ndata: [DONE]\n\n'
                                  % brain.tokens).encode())
                if turn == 0 and ('down:' + brain.name) in task:
                    brain.down = True

        http.server.ThreadingHTTPServer.allow_reuse_address = True
        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', self.port), Handler)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def answer(self, task, turn):
        def num(word):
            m = re.search(word + r' (\d+(?:\.\d+)?)', task)
            return float(m.group(1)) if m else 0
        wrote = None
        for wrote in re.finditer(r'write (\S+)', task):
            pass                            # the last one: what came before is a coworker's note
        if turn == 0:
            if 'fail' in task.split():
                return 'FAIL'
            time.sleep(num('slow'))
            if 'ask' in task.split():
                return ('run_command', {'command': 'echo asked > asked.txt'})
            if wrote:
                return ('write_file', {'path': wrote.group(1), 'content': 'by %s\n' % self.name})
            return 'Looked at it. All good, says %s.' % self.name
        if ('hang:' + self.name) in task:
            self.hang.wait(60)
        time.sleep(num('then'))
        return 'Wrote %s, says %s.' % (wrote.group(1), self.name) if wrote else 'Done, says %s.' % self.name

    def first_turns(self, word):
        return len([a for a in self.asked if a['turn'] == 0 and word in a['task']])

    def began(self, name):
        # How many times a job to write this file was begun. A later step is
        # told what the earlier ones did, so only its own (last) order counts.
        return len([a for a in self.asked if a['turn'] == 0 and (re.findall(r'write (\S+)', a['task']) or [''])[-1] == name])


# ── stand-ins for the pieces other workers own (docs/os/CONTRACTS.md) ────────
ROOMS = r'''
"""Test stand-in for the rooms piece: a room is a real copy of the project in a folder."""
import json, os, shutil, subprocess, time, uuid
import cos
from cos import doors as _doors


def _base(kernel, rid):
    return os.path.join(str(kernel.folder('rooms')), os.path.basename(rid))


def _read(kernel, rid):
    try:
        with open(os.path.join(_base(kernel, rid), 'room.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write(kernel, room):
    with open(os.path.join(_base(kernel, room['id']), 'room.json'), 'w') as f:
        json.dump(room, f)


def make(kernel, project, job='', coworker='', name=''):
    rid = 'room_' + uuid.uuid4().hex[:12]
    os.makedirs(_base(kernel, rid))
    shutil.copytree(project, os.path.join(_base(kernel, rid), 'project'), symlinks=True)
    room = {'id': rid, 'name': name or os.path.basename(project), 'job': job, 'coworker': coworker, 'state': 'ready',
            'kind': 'folder', 'project': project, 'made': time.time(), 'size': 0, 'restore_points': [],
            'changes': {'files': 0, 'added': 0, 'removed': 0}, 'screen': False}
    _write(kernel, room)
    kernel.emit('room.made', '%s got a room for %s' % (coworker or 'A coworker', room['name']), coworker=coworker, job=job, room=rid)
    return room


def path(kernel, rid):
    if _read(kernel, rid) is None:
        raise cos.Problem('That room has gone.', 404)
    return os.path.join(_base(kernel, rid), 'project')


def save(kernel, rid, label):
    room = _read(kernel, rid)
    point = {'id': 'point_' + uuid.uuid4().hex[:8], 'at': time.time(), 'label': label}
    shutil.copytree(path(kernel, rid), os.path.join(_base(kernel, rid), point['id']), symlinks=True)
    room['restore_points'].append(point)
    _write(kernel, room)
    kernel.emit('room.saved', 'Saved a restore point: %s' % label, room=rid, job=room['job'], coworker=room['coworker'])
    return point


def run(kernel, rid, command, timeout=600, stop=None, root=False):
    p = subprocess.run(command, shell=True, cwd=path(kernel, rid), capture_output=True, text=True, timeout=timeout)
    return {'code': p.returncode, 'out': p.stdout + p.stderr}


def get(kernel, rid):
    return _read(kernel, rid)


def all(kernel):
    return [r for r in (_read(kernel, n) for n in os.listdir(str(kernel.folder('rooms')))) if r]


def keep(kernel, rid, stop=None):
    room = _read(kernel, rid)
    shutil.copytree(path(kernel, rid), room['project'], dirs_exist_ok=True)
    room['state'] = 'kept'
    _write(kernel, room)
    kernel.emit('room.kept', 'Kept the changes from %s' % room['name'], room=rid, job=room['job'], coworker=room['coworker'])
    return _doors.Decision(True, 'You said yes.')


def throw_away(kernel, rid):
    room = _read(kernel, rid)
    shutil.rmtree(os.path.join(_base(kernel, rid), 'project'), ignore_errors=True)
    room['state'] = 'thrown_away'
    _write(kernel, room)
    kernel.emit('room.thrown_away', 'Threw %s away' % room['name'], room=rid, job=room['job'], coworker=room['coworker'])


def mount(kernel):
    kernel.route('GET', '/cos/rooms', lambda req: {'rooms': all(kernel), 'can': {'kind': 'folder', 'why': 'a test'}})
    kernel.route('POST', '/cos/rooms/<id>/keep', lambda req: {'kept': bool(keep(kernel, req.params['id']))})
    kernel.route('POST', '/cos/rooms/<id>/throw-away', lambda req: throw_away(kernel, req.params['id']) or {})
'''

BRAINS = r'''
"""Test stand-in for the brains piece: the person's order is in order.json."""
import json, os


def _order(kernel):
    try:
        with open(os.path.join(str(kernel.folder('brains')), 'order.json')) as f:
            return json.load(f)
    except (OSError, ValueError):
        return ['ollama', 'lmstudio', 'openai']


def _brain(kernel, did):
    drv = kernel.office.drivers.get(did)
    return {'id': did, 'driver': did, 'model': 'gpt-4o' if did == 'openai' else 'big-model', 'label': drv.MANIFEST['displayName']}


def _up(kernel, did):
    drv = kernel.office.drivers.get(did)
    return bool(drv) and drv.detect(probe_version=True).get('version') == 'reachable'


def healthy(kernel):
    return [_brain(kernel, d) for d in _order(kernel) if _up(kernel, d)]


def pick(kernel, coworker='', want=None):
    return (healthy(kernel) or [None])[0]


def next_after(kernel, brain):
    order = _order(kernel)
    did = (brain or {}).get('driver')
    rest = order[order.index(did) + 1:] if did in order else order
    return next((_brain(kernel, d) for d in rest if _up(kernel, d)), None)


def mount(kernel):
    pass
'''

TRUST = r'''
"""Test stand-in for the trust piece: limits in limits.json, every charge written down."""
import json, os, threading

_lock = threading.Lock()


def _file(kernel, name):
    return os.path.join(str(kernel.folder('trust')), name)


def _load(kernel, name, empty):
    try:
        with open(_file(kernel, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return empty


def limits(kernel, coworker=''):
    lim, spent = _load(kernel, 'limits.json', {}), _load(kernel, 'charges.json', [])
    return {'day': {'amount': lim.get('day', 0), 'currency': 'USD'}, 'job': {'amount': lim.get('job', 0), 'currency': 'USD'},
            'spent_today': {'amount': round(sum(c['amount'] for c in spent), 6), 'currency': 'USD'}}


def charge(kernel, coworker, job, amount, currency, what):
    with _lock:
        lim, spent = _load(kernel, 'limits.json', {}), _load(kernel, 'charges.json', [])
        spent.append({'coworker': coworker, 'job': job, 'amount': amount, 'what': what})
        with open(_file(kernel, 'charges.json'), 'w') as f:
            json.dump(spent, f)
        on_job = sum(c['amount'] for c in spent if c['job'] == job)
        return not (lim.get('job') and on_job > lim['job'])


def can(kernel, coworker, what):
    return False


def mount(kernel):
    pass
'''

MACHINE = r'''
"""Test stand-in for the machine piece."""
def capacity(kernel):
    return {'rooms_max': 8, 'memory_free_mb': 4096, 'cpus': 4, 'gpu': False, 'kind': 'a test'}


def mount(kernel):
    pass
'''

# serve.py as it is, with three AIs pointed at the stand-ins.
OFFICE = r'''
import json, os, runpy, sys
sys.path.insert(0, os.getcwd())
import drivers
for did, url in json.loads(sys.argv[1]).items():
    drivers.DRIVERS[did]._base_override = url
    drivers.DRIVERS[did]._key_override = 'stand-in-key'
sys.argv = ['serve.py']
runpy.run_path('serve.py', run_name='__main__')
'''
SKIP = ('node_modules', '.git', 'docs', 'scripts', 'assets', 'apple', 'electron', 'dist-ui', 'src', 'packaging',
        '__pycache__', 'hq-state')


def ordinary_user():
    """(uid, gid) to run the office as, or None when this machine cannot."""
    if os.name != 'posix' or os.geteuid() != 0 or not shutil.which('setpriv'):
        return None
    try:
        import pwd
        for name in ('ubuntu', 'claude', 'nobody'):
            try:
                u = pwd.getpwnam(name)
                return u.pw_uid, u.pw_gid
            except KeyError:
                continue
    except ImportError:
        pass
    return None


class Place(object):
    """One person's computer: a project, an office that can die, three stand-in AIs."""

    def __init__(self, pieces, user):
        base = '/home' if os.path.isdir('/home') and os.access('/home', os.W_OK) else None
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='cos-runtime-', dir=base)).resolve()
        self.code, self.work, self.home, self.state = (self.tmp / n for n in ('office', 'Projects', 'home', 'state'))
        shutil.copytree(str(ROOT), str(self.code), ignore=shutil.ignore_patterns(*SKIP), symlinks=True)
        for name, text in (('rooms', ROOMS), ('brains', BRAINS), ('trust', TRUST), ('machine', MACHINE)):
            target = self.code / 'cos' / (name + '.py')
            if name in pieces:
                target.write_text(text)
            elif target.exists():
                target.unlink()             # this run is about the office without it
        for d in (self.work, self.home, self.state):
            d.mkdir()
        self.site = self.work / 'Website'
        self.site.mkdir()
        (self.site / 'index.html').write_text('<h1>Hello</h1>\n')
        self.user = user
        if user:
            subprocess.run(['chown', '-R', '%d:%d' % user, str(self.tmp)], check=True)
            os.chmod(str(self.tmp), 0o755)
        self.brains = {'A': Brain('A'), 'B': Brain('B'), 'C': Brain('C', tokens=1000000)}
        self.urls = {'ollama': 'http://127.0.0.1:%d/v1' % self.brains['A'].port,
                     'lmstudio': 'http://127.0.0.1:%d/v1' % self.brains['B'].port,
                     'openai': 'http://127.0.0.1:%d/v1' % self.brains['C'].port}
        self.env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
        self.env.update(HOME=str(self.home), HERMES_HOME=str(self.home / '.hermes'), CAFRESOHQ_HQ_STATE_DIR=str(self.state),
                        CAFRESOHQ_ALLOWED_DIRS=str(self.work), PYTHONDONTWRITEBYTECODE='1',
                        # No real AI is ever reached from here, also when one is installed.
                        CAFRESOHQ_CLAUDE_BIN='no-such-claude', CAFRESOHQ_CODEX_BIN='no-such-codex',
                        CAFRESOHQ_GEMINI_BIN='no-such-gemini')
        self.srv = None

    def open(self):
        self.port = free_port()
        log = open(str(self.tmp / 'log'), 'a')
        cmd = [sys.executable, '-c', OFFICE, json.dumps(self.urls)]
        if self.user:
            cmd = ['setpriv', '--reuid=%d' % self.user[0], '--regid=%d' % self.user[1], '--clear-groups'] + cmd
            os.chown(str(self.tmp / 'log'), *self.user)
        self.srv = subprocess.Popen(cmd, cwd=str(self.code), env=dict(self.env, PORT=str(self.port)), stdout=log, stderr=log)
        if not until(lambda: self.alive(), 30):
            raise RuntimeError('the office did not start:\n' + (self.tmp / 'log').read_text()[-3000:])
        if not until(lambda: self.get('/cos/work').get('ready'), 20):
            raise RuntimeError('the runtime did not get ready:\n' + (self.tmp / 'log').read_text()[-3000:])

    def alive(self):
        try:
            urllib.request.urlopen('http://127.0.0.1:%d/health' % self.port, timeout=2).read()
            return True
        except OSError:
            return False

    def kill(self):
        self.srv.send_signal(signal.SIGKILL)
        self.srv.wait()

    def close(self):
        if self.srv and self.srv.poll() is None:
            self.kill()
        for b in self.brains.values():
            b.hang.set()
            b.srv.shutdown()
            b.srv.server_close()
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def call(self, path, body=None):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path),
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'content-type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def get(self, path):
        return self.call(path)[1]

    def post(self, path, body=None):
        return self.call(path, body or {})[1]

    def job(self, prompt, **more):
        code, r = self.call('/cos/work/jobs', dict({'prompt': prompt, 'project': 'Website'}, **more))
        if code != 202:
            raise RuntimeError('the job would not start: %s' % r)
        return r['job']['id']

    def see(self, jid):
        return self.get('/cos/work/jobs/' + jid)

    def wait(self, jid, states=('done', 'failed', 'stopped', 'interrupted'), secs=40):
        return until(lambda: (lambda j: j if j.get('job', {}).get('state') in states else None)(self.see(jid)), secs) or self.see(jid)

    def heard(self, kind='job.'):
        """The audit trail on disk: every event the bus was ever told, across restarts."""
        out = []
        for f in sorted((self.state / 'cos' / 'events').glob('*.jsonl')):
            for line in f.read_text().splitlines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e['kind'].startswith(kind):
                    out.append(e)
        return out

    def told(self, jid, kind):
        return [e for e in self.heard(kind) if e['job'] == jid]

    def room_file(self, jid, name):
        room = self.see(jid)['job']['room']
        return self.state / 'cos' / 'rooms' / room / 'project' / name if room else None

    def book(self):
        return json.loads((self.state / 'cos' / 'runtime' / 'state.json').read_text())


def cast(p):
    for name, role, brain in (('Mara', 'Web builder', 'ollama'), ('Kai', 'Tests and reviews', 'lmstudio'),
                              ('Vera', 'Research and writing', 'ollama'), ('Otto', 'Looks after apps', 'lmstudio')):
        p.post('/cos/work/coworkers', {'name': name, 'role': role, 'brain': brain})


# ── the scenes ───────────────────────────────────────────────────────────────
def six_at_once(p):
    print('six jobs at once across three coworkers')
    check('the office can be told how many work at once', p.post('/cos/work/limits', {'at_once': 6})['limits']['at_once'] == 6)
    who = ['Mara', 'Kai', 'Vera'] * 2
    ids = [p.job('write out-%d.txt slow 2 then 2' % n, coworker=who[n]) for n in range(6)]
    extra = p.job('write out-6.txt', coworker='Mara')

    def all_six():
        w = p.get('/cos/work')
        return w if len([j for j in w['jobs'] if j['state'] == 'working']) == 6 else None
    w = until(all_six, 20)
    check('six work at the same moment', bool(w), p.get('/cos/work')['jobs'])
    w = w or p.get('/cos/work')
    check('a seventh waits its turn, and says why',
          [j['id'] for j in w['waiting']] == [extra] and 'free place' in w['waiting'][0]['why'], w['waiting'])
    busy = {c['name']: c for c in w['coworkers']}
    check('each of three coworkers has two jobs going', all(busy[n]['working'] == 2 and busy[n]['state'] == 'working'
                                                             for n in ('Mara', 'Kai', 'Vera')), busy)
    check('every job has a room of its own', len({j['room'] for j in w['jobs']}) == 6 and all(j['room'] for j in w['jobs']))
    ends = [p.wait(j) for j in ids + [extra]]
    check('all seven finish', [e['job']['state'] for e in ends] == ['done'] * 7, [(e['job']['state'], e['job']['error']) for e in ends])
    check('each used the AI of its coworker', [e['job']['brain'] for e in ends[:6]] == ['Ollama', 'LM Studio', 'Ollama'] * 2,
          [e['job']['brain'] for e in ends])
    check('the work is in the rooms', all(p.room_file(j, 'out-%d.txt' % n).exists() for n, j in enumerate(ids)))
    check('and the real project is untouched', sorted(os.listdir(str(p.site))) == ['index.html'], os.listdir(str(p.site)))
    saved = [e for e in p.heard('room.saved') if e['job'] in ids]
    check('a restore point was saved before each began', len(saved) == 6 and all('Before' in e['text'] for e in saved), len(saved))
    for kind in ('job.queued', 'job.started', 'job.done'):
        counts = [len(p.told(j, kind)) for j in ids + [extra]]
        check('every job is told once as %s' % kind, counts == [1] * 7, counts)
    steps = p.told(ids[0], 'job.step')
    check('its steps are told in words', len(steps) == 1 and steps[0]['text'] == 'Mara is writing out-0.txt', steps)
    words = json.dumps([e['text'] for e in p.heard('job.')] + [json.dumps(p.see(j)) for j in ids[:2]])
    check('nothing a person reads names an id', not re.search(r'run_[0-9a-f]{16}', json.dumps([e['text'] for e in p.heard('job.')])), words[:300])
    page = p.see(ids[0])
    check('a job\'s page tells its steps as they happened',
          [f['kind'] for f in page['feed']] == ['start', 'did', 'said', 'end'] and page['feed'][1]['ok'] is True, page['feed'])
    check('and what it cost, in words', page['job']['cost_says'].startswith('Free'), page['job']['cost_says'])
    code, r = p.call('/cos/rooms/%s/keep' % page['job']['room'], {})
    check('keeping its room brings the file into the project', code == 200 and (p.site / 'out-0.txt').exists())
    check('and the job knows its room was kept', until(lambda: p.see(ids[0])['job']['room_state'] == 'kept', 5))
    return ids


def needs_a_yes(p):
    print('a job that needs a yes')
    jid = p.job('ask', coworker='Kai')
    r = p.wait(jid, ('asks',))
    check('it says what it wants', r['job']['state'] == 'asks' and 'run a command' in r['job']['needs'] and r['ask'], r['job'])
    check('the person is told once', len(p.told(jid, 'job.needs_you')) == 1 and p.told(jid, 'job.needs_you')[0]['data'].get('notify'))
    lane = next(c for c in p.get('/cos/work')['coworkers'] if c['name'] == 'Kai')
    check('the coworker shows as waiting for you', lane['state'] == 'asks', lane)
    code, _ = p.call('/approvals/external/decide', {'id': r['ask']['id'], 'decision': 'allow'})
    r = p.wait(jid)
    check('after the yes it finishes', code == 200 and r['job']['state'] == 'done', r['job'])
    check('and the command really ran in its room', p.room_file(jid, 'asked.txt').exists())


def an_old_office_job(p):
    print('a job started the old way')
    code, r = p.call('/runs', {'driver': 'ollama', 'cwd': str(p.site), 'access': 'auto', 'prompt': 'write old.txt', 'agentName': 'Mara'})
    rid = r['id']
    end = p.wait(rid)
    check('it is in the same list, under its own id', end['job']['id'] == rid and end['job']['state'] == 'done', end.get('job'))
    check('and told to the bus once', [len(p.told(rid, k)) for k in ('job.started', 'job.done')] == [1, 1])
    code, r = p.call('/cos/work/jobs/%s/undo' % rid, {})
    check('with no room, its changes are put back with Undo', code == 200 and not (p.site / 'old.txt').exists(), r)


def a_plan_with_a_failing_branch(p):
    print('a plan in five steps, one of which does not work')
    code, r = p.call('/cos/work/plans', {'title': 'New pricing page', 'project': 'Website', 'steps': [
        {'key': 'build', 'title': 'Build it', 'prompt': 'write pricing.html', 'coworker': 'Mara'},
        {'key': 'review', 'title': 'Review it', 'prompt': 'slow 2 look at pricing.html', 'coworker': 'Kai', 'after': ['build'], 'changes': False},
        {'key': 'shots', 'title': 'Take pictures', 'prompt': 'fail', 'coworker': 'Otto', 'after': ['build'], 'changes': False},
        {'key': 'post', 'title': 'Post the pictures', 'prompt': 'write post.txt', 'coworker': 'Otto', 'after': ['shots']},
        {'key': 'note', 'title': 'Write the note', 'prompt': 'write note.md', 'coworker': 'Vera', 'after': ['review']}]})
    check('the plan is taken', code == 202 and len(r['plan']['steps']) == 5, r)
    pid = r['plan']['id']
    over = until(lambda: (lambda pl: pl if pl['state'] in ('done', 'failed', 'stopped') else None)(p.get('/cos/work/plans/' + pid)['plan']), 60)
    plan = over or p.get('/cos/work/plans/' + pid)['plan']
    s = {x['key']: x for x in plan['steps']}
    check('the steps that could, finished', [s[k]['state'] for k in ('build', 'review', 'note')] == ['done'] * 3, plan['steps'])
    check('the step that did not work says so', s['shots']['state'] == 'failed' and s['shots']['error'], s['shots'])
    check('only what depended on it was stopped', s['post']['state'] == 'stopped' and 'Take pictures' in s['post']['error'], s['post'])
    check('the plan says how it ended', plan['state'] == 'failed' and plan['says'] == '3 of 5 steps done', plan['says'])
    check('review and pictures ran side by side', s['shots']['started'] < s['review']['ended'] and s['review']['started'] < s['shots']['ended'],
          (s['review']['started'], s['review']['ended'], s['shots']['started'], s['shots']['ended']))
    check('each step waited for the one before it', s['build']['ended'] <= s['review']['started'] and s['review']['ended'] <= s['note']['started'])
    rooms = {p.see(x['job'])['job']['room'] for x in plan['steps'] if x['state'] != 'stopped'}
    check('the plan worked in one room', len(rooms) == 1 and plan['room'] in rooms, rooms)
    kai = [a for a in p.brains['B'].asked if 'look at pricing.html' in a['task']]
    check('each result was handed to the next step', kai and 'Mara (Build it) said' in kai[0]['task'] and 'Wrote pricing.html' in kai[0]['task'],
          kai[:1])
    check('the failing step was tried twice, and no more', p.brains['B'].first_turns('fail') == 2 and p.see(s['shots']['job'])['job']['tries'] == 2,
          p.brains['B'].first_turns('fail'))
    check('the step that never started asked no AI', p.brains['B'].first_turns('write post.txt') == 0)
    told = [e for e in p.heard('job.') if e['data'].get('plan') == pid and e['data'].get('whole')]
    check('the end of the plan is told once', len(told) == 1 and '3 of 5' in told[0]['text'], told)
    # Carry on with the step that failed: what waited for it gets its chance.
    p.brains['B'].answer_was = p.brains['B'].answer
    p.brains['B'].answer = lambda task, turn: p.brains['B'].answer_was(task.replace('fail', 'fixed'), turn)
    code, r = p.call('/cos/work/jobs/%s/again' % s['shots']['job'], {})
    plan = until(lambda: (lambda pl: pl if pl['state'] == 'done' else None)(p.get('/cos/work/plans/' + pid)['plan']), 40) or plan
    p.brains['B'].answer = p.brains['B'].answer_was
    check('trying the failed step again finishes the plan', code == 200 and plan['state'] == 'done' and plan['says'] == '5 of 5 steps done', plan)
    return pid


def killed_in_the_middle(p):
    print('an office killed in the middle of a plan')
    A = p.brains['A']
    A.hang.clear()
    code, r = p.call('/cos/work/plans', {'title': 'Weekly note', 'project': 'Website', 'steps': [
        {'key': 'a', 'title': 'Gather', 'prompt': 'write gathered.txt', 'coworker': 'Mara'},
        {'key': 'b', 'title': 'Draft', 'prompt': 'write draft.txt hang:A', 'coworker': 'Vera', 'after': ['a']},
        {'key': 'c', 'title': 'Polish', 'prompt': 'write polished.txt', 'coworker': 'Mara', 'after': ['b']}]})
    pid = r['plan']['id']
    jobs = {s['key']: s['job'] for s in r['plan']['steps']}
    check('the second step is in the middle of its work', until(lambda: p.room_file(jobs['b'], 'draft.txt') and
                                                                 p.room_file(jobs['b'], 'draft.txt').exists(), 30))
    until(lambda: len([a for a in A.asked if 'draft.txt' in a['task']]) == 2, 10)
    p.kill()
    A.hang.set()
    time.sleep(0.5)
    p.open()
    plan = until(lambda: (lambda pl: pl if pl['state'] in ('done', 'failed', 'stopped') else None)(p.get('/cos/work/plans/' + pid)['plan']), 60)
    plan = plan or p.get('/cos/work/plans/' + pid)['plan']
    check('the plan carries on and finishes', plan['state'] == 'done', plan)
    check('the step that was cut off says it carried on', len(p.told(jobs['b'], 'job.recovered')) == 1, p.told(jobs['b'], 'job.'))
    for key, word in (('a', 'gathered.txt'), ('b', 'draft.txt'), ('c', 'polished.txt')):
        check('step %s started once, in both offices together' % key,
              len(p.told(jobs[key], 'job.started')) == 1 and len(p.told(jobs[key], 'job.done')) == 1 and A.began(word) == 1,
              (len(p.told(jobs[key], 'job.started')), len(p.told(jobs[key], 'job.done')), A.began(word)))
    check('and each step is one run', all(len(p.book()['jobs'][j]['runs']) == 1 for j in jobs.values()))

    print('an office killed at the moment a job was starting')
    A.hang.clear()
    jid = p.job('write moment.txt hang:A', coworker='Mara')
    until(lambda: p.room_file(jid, 'moment.txt') and p.room_file(jid, 'moment.txt').exists(), 30)
    p.kill()
    # As it would be had the office died after the bench began the job and
    # before the runtime wrote down which run it became.
    book = p.book()
    job = book['jobs'][jid]
    rid = job['runs'].pop()
    del book['runs'][rid]
    job.update(state='waiting', starting={'try': job['attempt'], 'at': 0}, tries=0)
    (p.state / 'cos' / 'runtime' / 'state.json').write_text(json.dumps(book))
    if p.user:
        os.chown(str(p.state / 'cos' / 'runtime' / 'state.json'), *p.user)
    A.hang.set()
    p.open()
    end = p.wait(jid)
    check('it is found again, not started a second time',
          end['job']['state'] == 'done' and p.book()['jobs'][jid]['runs'] == [rid] and A.first_turns('moment.txt') == 1,
          (end['job'], p.book()['jobs'][jid]['runs'], A.first_turns('moment.txt')))
    check('its start is not told twice', len(p.told(jid, 'job.started')) == 1 and len(p.told(jid, 'job.done')) == 1,
          [e['kind'] for e in p.told(jid, 'job.')])

    print('an office closed for a long time')
    A.hang.clear()
    jid = p.job('write late.txt hang:A', coworker='Mara')
    until(lambda: p.room_file(jid, 'late.txt') and p.room_file(jid, 'late.txt').exists(), 30)
    rid = p.book()['jobs'][jid]['runs'][-1]
    p.kill()
    record = p.state / 'runs' / (rid + '.files') / 'job.json'
    os.utime(str(record), (time.time() - 3600, time.time() - 3600))       # its last pulse was an hour ago
    lines = (p.state / 'runs' / (rid + '.jsonl')).read_text().splitlines()
    (p.state / 'runs' / (rid + '.jsonl')).write_text(
        '\n'.join(json.dumps(dict(json.loads(l), at=json.loads(l)['at'] - 3600000)) for l in lines) + '\n')
    A.hang.set()
    p.open()
    end = p.wait(jid, ('interrupted', 'done', 'failed'))
    check('the job shows as interrupted, with Carry on', end['job']['state'] == 'interrupted' and end['job']['can']['again'], end['job'])
    code, r = p.call('/cos/work/jobs/%s/again' % jid, {})
    end = p.wait(jid, ('done', 'failed', 'stopped'))
    check('Carry on finishes it in the same room', code == 200 and end['job']['state'] == 'done' and len(p.book()['jobs'][jid]['runs']) == 2
          and [f['text'] for f in end['feed'] if f['kind'] == 'start'][-1].startswith('Mara carried on'), end['job'])


def the_days_limit(p, trust):
    print('the day\'s spending limit' + ('' if trust else ', kept by the office itself'))
    gpt = {'driver': 'openai', 'model': 'gpt-4o'}
    how = {} if trust else {'access': 'auto'}       # with no room, a change would wait for a yes
    if trust:
        (p.state / 'cos' / 'trust').mkdir(parents=True, exist_ok=True)
        (p.state / 'cos' / 'trust' / 'limits.json').write_text(json.dumps({'day': 6}))
        os.system('chmod -R a+rwX %s' % (p.state / 'cos' / 'trust'))
    else:
        check('the limit is set here when there is no trust piece', p.post('/cos/work/limits', {'day': 6})['limits']['day']['amount'] == 6)
    one = p.job('write paid-1.txt', coworker='Mara', brain=gpt, **how)
    end = p.wait(one)
    check('a paid job says what it cost', end['job']['state'] == 'done' and abs(end['job']['cost']['amount'] - 5.0001) < 0.001
          and end['job']['cost_says'].startswith('About $5.00'), end['job'])
    warned = until(lambda: p.heard('budget.warned'), 5)
    check('at 80% the person is warned, in words', len(warned) == 1 and '$5.00 of today\'s $6.00 is spent' in warned[0]['text'], warned)
    check('and nothing is said to be reached yet', not p.heard('budget.reached'))
    two = p.job('write paid-2.txt slow 1 then 1', coworker='Mara', brain=gpt, **how)
    check('under the limit a job still starts', p.wait(two, ('working', 'done'))['job']['state'] in ('working', 'done'))
    reached = until(lambda: p.heard('budget.reached'), 15)
    check('when the limit is reached the person is told once', len(reached) == 1 and 'no new job starts' in reached[0]['text'], reached)
    three = p.job('write paid-3.txt', coworker='Kai', brain=gpt, **how)
    end2 = p.wait(two)
    check('the job already working carries on to its end', end2['job']['state'] == 'done', end2['job'])
    time.sleep(1.5)
    w = p.get('/cos/work')
    mine = [j for j in w['waiting'] if j['id'] == three]
    check('a new job does not start, and says why', mine and 'spending limit' in mine[0]['why'] and w['limits']['reached']
          and 'no new job starts' in w['limits']['says'], (mine, w['limits']))
    check('it never reached an AI', p.brains['C'].first_turns('paid-3.txt') == 0)
    if trust:
        charges = json.loads((p.state / 'cos' / 'trust' / 'charges.json').read_text())
        check('every cost was charged to the trust piece once', abs(sum(c['amount'] for c in charges) - 10.0002) < 0.001
              and {c['coworker'] for c in charges} == {'Mara'}, charges)
        (p.state / 'cos' / 'trust' / 'limits.json').write_text(json.dumps({'day': 100}))
    else:
        p.post('/cos/work/limits', {'day': 100})
    end3 = p.wait(three)
    check('raising the limit lets it start', end3['job']['state'] == 'done', end3['job'])
    check('the warning and the limit were each said once', len(p.heard('budget.warned')) + len(p.heard('budget.reached')) <= 3)
    if trust:
        (p.state / 'cos' / 'trust' / 'limits.json').write_text(json.dumps({'day': 0}))
    else:
        p.post('/cos/work/limits', {'day': 0})


def an_ai_goes_down(p):
    print('an AI goes down in the middle of a job (this waits about half a minute for the old office to give up on it)')
    A, B = p.brains['A'], p.brains['B']
    mid = p.job('write survived.txt down:A', coworker='Mara')
    check('the job began on its own AI', until(lambda: A.down, 20) and p.see(mid)['job']['brain'] == 'Ollama')
    cold = p.job('write cold.txt', coworker='Vera')            # its AI is down before it begins
    end = p.wait(mid, secs=90)
    check('it finished on the next AI', end['job']['state'] == 'done' and end['job']['brain'] == 'LM Studio', end['job'])
    moved = p.told(mid, 'job.handed_over')
    check('the person was told, once, and why', len(moved) == 1 and 'Ollama stopped answering' in moved[0]['text']
          and 'LM Studio' in moved[0]['text'], moved)
    check('the next AI was told to carry on, with what was done', any('Carry on with this job' in a['task'] for a in B.asked))
    check('the work is whole', p.room_file(mid, 'survived.txt').read_text() == 'by B\n')
    check('its page shows the move', any(f['kind'] == 'note' and 'Moved from Ollama to LM Studio' in f['text'] for f in end['feed']), end['feed'])
    end = p.wait(cold, secs=90)
    check('a job whose AI was down from the start is handed over too', end['job']['state'] == 'done' and end['job']['brain'] == 'LM Studio'
          and len(p.told(cold, 'job.handed_over')) == 1, end['job'])
    check('neither was told as failed', not p.told(mid, 'job.failed') and not p.told(cold, 'job.failed'))
    A.down = False


def stop_try_again_hand_over(p):
    print('stop, try again, hand over')
    jid = p.job('write stopped.txt slow 30', coworker='Mara')
    p.wait(jid, ('working',))
    code, r = p.call('/cos/work/jobs/%s/stop' % jid, {})
    end = p.wait(jid, ('stopped', 'done', 'failed'), 15)
    check('a job stops when told to', code == 200 and end['job']['state'] == 'stopped' and len(p.told(jid, 'job.stopped')) == 1, end['job'])
    p.brains['A'].answer_was = p.brains['A'].answer
    p.brains['A'].answer = lambda task, turn: p.brains['A'].answer_was(task.replace('slow 30', ''), turn)
    code, r = p.call('/cos/work/jobs/%s/again' % jid, {})
    end = p.wait(jid, ('done', 'failed'))
    p.brains['A'].answer = p.brains['A'].answer_was
    check('Try again goes on in the same room and finishes', code == 200 and end['job']['state'] == 'done'
          and p.room_file(jid, 'stopped.txt').exists(), end['job'])
    check('a finished job cannot be tried again', p.call('/cos/work/jobs/%s/again' % jid, {})[0] == 400)
    jid = p.job('write handed.txt slow 30', coworker='Mara')
    p.wait(jid, ('working',))
    code, r = p.call('/cos/work/jobs/%s/hand-over' % jid, {'to': 'Kai'})
    end = p.wait(jid, ('done', 'failed', 'stopped'), 40)
    check('a working job handed to another coworker is finished by them', code == 200 and end['job']['state'] == 'done'
          and end['job']['coworker'] == 'Kai' and end['job']['brain'] == 'LM Studio', end['job'])
    told = p.told(jid, 'job.handed_over')
    check('and the hand-over is told once', len(told) == 1 and told[0]['text'].startswith('Mara handed'), told)
    code, r = p.call('/cos/work/jobs/%s/hand-over' % jid, {'to': 'Nobody'})
    check('handing a finished job on is refused in a sentence', code == 400 and 'over' in r['error'], r)
    check('a job that is not there is said so', p.call('/cos/work/jobs/job_000000000000/stop', {})[0] == 404)


def stop_everything(p):
    print('stop everything')
    p.post('/cos/work/limits', {'at_once': 3})
    ids = [p.job('write panic-%d.txt slow 30' % n, coworker=['Mara', 'Kai', 'Vera'][n % 3]) for n in range(5)]
    until(lambda: len([j for j in p.get('/cos/work')['jobs'] if j['state'] == 'working']) == 3, 20)
    t = time.time()
    code, r = p.call('/cos/work/stop-everything', {})
    check('the button answers', code == 200 and r['stopped'] == 5 and r['hold'], r)
    done = until(lambda: all(p.see(j)['job']['state'] == 'stopped' for j in ids), 15)
    check('every job is stopped, working or waiting, within seconds', done and time.time() - t < 15, [p.see(j)['job']['state'] for j in ids])
    check('the old office has nothing running either', p.get('/runs')['running'] == [])
    check('and the person is told what happened', any(e['data'].get('everything') for e in p.heard('job.stopped')))
    late = p.job('write after-panic.txt', coworker='Mara')
    code, r = p.call('/runs', {'driver': 'ollama', 'cwd': str(p.site), 'access': 'look', 'prompt': 'slow 20 look around'})
    time.sleep(3)
    check('nothing new starts while everything is stopped', p.see(late)['job']['state'] == 'waiting' and p.get('/cos/work')['limits']['hold'])
    check('not even a job started the old way', p.get('/runs/' + r['id'])['run']['status'] == 'cancelled', p.get('/runs/' + r['id'])['run'])
    p.post('/cos/work/start-again')
    check('work starts again when the person says so', p.wait(late)['job']['state'] == 'done' and not p.get('/cos/work')['limits']['hold'])
    p.post('/cos/work/limits', {'at_once': 6})


def what_is_refused(p):
    print('what is refused, in sentences')
    for body, word in (({'prompt': ''}, 'Say what the job is'), ({'prompt': 'x', 'project': '/etc'}, 'cannot work in that project'),
                       ({'prompt': 'x', 'brain': 'skynet'}, 'not one of yours')):
        code, r = p.call('/cos/work/jobs', body)
        check('a job is refused: %s' % word, code == 400 and word in r['error'], r)
    for steps, word in (([], 'at least one step'), ([{'prompt': 'a', 'key': 'a', 'after': ['b']}, {'prompt': 'b', 'key': 'b', 'after': ['a']}], 'circle'),
                        ([{'prompt': 'a', 'after': ['nope']}], 'not in this plan')):
        code, r = p.call('/cos/work/plans', {'steps': steps, 'project': 'Website'})
        check('a plan is refused: %s' % word, code == 400 and word in r['error'], r)
    check('no job was left behind by a refused plan', not [j for j in p.get('/cos/work')['waiting']])
    check('more at once than the computer holds is refused', p.call('/cos/work/limits', {'at_once': 99})[0] == 400)


def without_the_other_pieces(p):
    print('with no rooms, brains, trust or machine piece')
    about = p.get('/cos/about')
    check('the office runs with only the runtime', 'runtime' in about['pieces'] and 'rooms' not in about['pieces'] and not about['problems'], about)
    w = p.get('/cos/work')
    check('how many at once is the old office\'s own number', w['limits']['at_once'] == 4 and not w['rooms'], w['limits'])
    check('it finds the AIs that answer by itself', until(lambda: {a['id'] for a in p.get('/cos/work')['ais'] if a['ready']} == {'ollama', 'lmstudio', 'openai'}, 40),
          p.get('/cos/work')['ais'])
    check('and the projects the office may work in', [x['name'] for x in w['projects']] == ['Website'], w['projects'])
    jid = p.job('write plain.txt', coworker='Mara', access='auto')
    end = p.wait(jid)
    check('a job works in the project folder itself', end['job']['state'] == 'done' and end['job']['room'] == '' and (p.site / 'plain.txt').exists(), end['job'])
    check('what it changed is listed', end['changed'] == [{'path': 'plain.txt', 'kind': 'added'}] and end['job']['can']['undo'], end['changed'])
    code, r = p.call('/cos/work/jobs/%s/undo' % jid, {})
    check('and Undo puts it back', code == 200 and not (p.site / 'plain.txt').exists(), r)
    jid = p.job('write careful.txt', coworker='Mara')
    r = p.wait(jid, ('asks', 'done'))
    check('without a room a change waits for a yes', r['job']['state'] == 'asks' and 'write a file' in r['job']['needs'], r['job'])
    p.call('/approvals/external/decide', {'id': r['ask']['id'], 'decision': 'deny'})
    check('and a no is a no', p.wait(jid)['job']['state'] == 'done' and not (p.site / 'careful.txt').exists())
    code, r = p.call('/cos/work/plans', {'title': 'Tidy up', 'project': 'Website', 'steps': [
        {'key': 'a', 'prompt': 'write first.txt', 'coworker': 'Mara', 'access': 'auto'},
        {'key': 'b', 'prompt': 'write second.txt', 'coworker': 'Kai', 'after': ['a'], 'access': 'auto'}]})
    plan = until(lambda: (lambda pl: pl if pl['state'] in ('done', 'failed', 'stopped') else None)(p.get('/cos/work/plans/' + r['plan']['id'])['plan']), 40)
    check('a plan still runs, step after step, in the folder', plan and plan['state'] == 'done' and (p.site / 'second.txt').exists(), (os.listdir(str(p.site)), [p.see(x['job']) for x in plan['steps']]))
    down = p.job('write fallback.txt down:A', coworker='Mara', access='auto')
    end = p.wait(down, secs=90)
    check('an AI that goes down hands over to the next one that answers', end['job']['state'] == 'done' and end['job']['brain'] in ('LM Studio', 'OpenAI')
          and len(p.told(down, 'job.handed_over')) == 1, end['job'])
    p.brains['A'].down = False


def alone(user):
    p = Place((), user)
    try:
        p.open()
        cast(p)
        without_the_other_pieces(p)
        the_days_limit(p, trust=False)
        log = (p.tmp / 'log').read_text()
        check('the office\'s log has no crash in it, here either', 'Traceback' not in log, log[log.find('Traceback'):][:1500])
    finally:
        p.close()
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    sys.exit(1 if FAILS else 0)


def main():
    user = ordinary_user()
    only = sys.argv[1] if len(sys.argv) > 1 else ''
    if only == 'alone':
        return alone(user)
    print('The office runs as %s.' % ('an ordinary user' if user else 'the user running this test'))
    p = Place(('rooms', 'brains', 'trust', 'machine'), user)
    try:
        p.open()
        about = p.get('/cos/about')
        check('the runtime loaded beside the other pieces', {'runtime', 'rooms', 'brains', 'trust', 'machine'} <= set(about['pieces'])
              and not about['problems'], about)
        cast(p)
        w = p.get('/cos/work')
        check('the coworkers are listed with their AIs', [(c['name'], c['brain'], c['state']) for c in w['coworkers']] ==
              [('Mara', 'Ollama', 'free'), ('Kai', 'LM Studio', 'free'), ('Vera', 'Ollama', 'free'), ('Otto', 'LM Studio', 'free')], w['coworkers'])
        check('how many at once comes from the machine', w['limits']['at_once_most'] == 8, w['limits'])
        six_at_once(p)
        needs_a_yes(p)
        an_old_office_job(p)
        a_plan_with_a_failing_branch(p)
        killed_in_the_middle(p)
        the_days_limit(p, trust=True)
        stop_try_again_hand_over(p)
        stop_everything(p)
        what_is_refused(p)
        an_ai_goes_down(p)
        log = (p.tmp / 'log').read_text()
        check('the office\'s log has no crash in it', 'Traceback' not in log, log[log.find('Traceback'):][:1500])
    finally:
        p.close()
    alone(user)


if __name__ == '__main__':
    main()
