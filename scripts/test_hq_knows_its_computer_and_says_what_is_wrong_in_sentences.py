#!/usr/bin/env python3
"""The machine piece (cos/machine.py): HQ knows the computer it runs on.

What must hold:
  · GET /cos/machine says what kind of computer this is, its memory, disk,
    processors and GPU, and how many rooms it can hold, measured for real
  · on Cafreso Linux the health checks are `cafreso doctor --json`'s, each a
    sentence with a fix, and only the safe fixes can be pressed
  · whether the Cafreso GPU answers is asked of the GPU itself, and a change
    is told once
  · low disk is told once as machine.low, not on every look
  · a working room or job makes /cos/machine/busy say so
  · all of that from a real office started from this folder, behind its key
"""
import http.server
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                      # noqa: E402
from cos import machine         # noqa: E402

FAILS = []


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Gpu(http.server.BaseHTTPRequestHandler):
    """Stands in for the Cafreso GPU: answers /v1/models while `up`."""
    up = True

    def do_GET(self):
        if Gpu.up and self.path == '/v1/models':
            body = b'{"data": [{"id": "google/gemma-4-e4b"}]}'
            self.send_response(200)
            self.send_header('content-length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(503)

    def log_message(self, *a):
        pass


DOCTOR = r'''#!/usr/bin/env python3
import json, os, sys
log = os.environ['FAKE_CAFRESO_LOG']
if sys.argv[1:] == ['doctor', '--json']:
    print(json.dumps({'cafreso': '0.9', 'kind': 'fuse', 'rooms_max': 5, 'rooms_working': 0, 'checks': [
        {'id': 'rooms', 'title': 'Rooms', 'state': 'ok', 'text': 'Each job gets a real computer of its own here.', 'fix': '', 'fix_id': ''},
        {'id': 'memory', 'title': 'Memory', 'state': 'ok', 'text': 'stale words from the doctor', 'fix': '', 'fix_id': ''},
        {'id': 'leftovers', 'title': 'Thrown-away rooms', 'state': 'warn', 'text': '2 thrown-away rooms still take 310 MB on disk.', 'fix': 'Remove them.', 'fix_id': 'clean'},
        {'id': 'odd', 'title': 'Odd', 'state': 'warn', 'text': 'Something with a fix HQ does not know.', 'fix': 'Do it.', 'fix_id': 'rm -rf'}]}))
elif sys.argv[1:3] == ['rooms', 'fix']:
    open(log, 'a').write(' '.join(sys.argv[1:]) + '\n')
else:
    sys.exit(2)
'''


class FakeRooms(object):
    """Stands in for the rooms piece: the route the machine piece reads."""
    rooms = []

    @classmethod
    def mount(cls, kernel):
        kernel.route('GET', '/cos/rooms', lambda req: {'rooms': cls.rooms, 'can': {
            'kind': 'container', 'why': 'Every room on this computer is a separate Linux computer of its own.',
            'network': 'A room can open public web sites.', 'limits': 'Each room has 1 GB of memory.'}})


class FakeRuntime(object):
    work = []

    @classmethod
    def jobs(cls, kernel):
        return cls.work


# ── 1. the piece itself, no server ───────────────────────────────────────────
print('the piece, measured on this machine')
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    gpu = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Gpu)
    threading.Thread(target=gpu.serve_forever, daemon=True).start()
    fake = os.path.join(tmp, 'cafreso')
    with open(fake, 'w') as f:
        f.write(DOCTOR)
    os.chmod(fake, os.stat(fake).st_mode | stat.S_IXUSR)
    log = os.path.join(tmp, 'fixes.log')
    os.environ.update(CAFRESO_DOCTOR=fake, FAKE_CAFRESO_LOG=log, CAFRESO_BRAIN_URL='http://127.0.0.1:%d/v1' % gpu.server_address[1])
    os.environ.pop('CAFRESO_ROOMS_MAX', None)
    k = cos.Kernel(tmp, cos.Office()).load(('doors', 'machine'))
    check('the piece loads', 'machine' in k.pieces and not k.problems)
    st, m = k.call('GET', '/cos/machine')
    check('it says what kind of computer this is, in words', st == 200 and m['kind'] in machine.KINDS and m['kind_words'] == machine.KINDS[m['kind']] and m['name'])
    if sys.platform == 'linux':
        total = int([l for l in open('/proc/meminfo') if l.startswith('MemTotal')][0].split()[1]) // 1024
        check('memory is this machine\'s own (%d MB)' % m['memory']['total_mb'], 0 < m['memory']['total_mb'] <= total and 0 < m['memory']['used_mb'] < m['memory']['total_mb'])
    check('disk and processors are measured', m['disk']['total_mb'] > 0 and m['disk']['free_mb'] > 0 and 1 <= m['cpus'] <= (os.cpu_count() or 1))
    check('it can hold at least one room, and never more than four a processor', 1 <= m['rooms_max'] <= m['cpus'] * 4)
    check('the Cafreso GPU was asked and answers', m['gpu']['cafreso'] == 'answers' and m['gpu']['any'] is True and 'Cafreso GPU' in m['gpu']['words'])
    ids = [c['id'] for c in m['checks']]
    check('the doctor\'s checks are there, each a sentence', 'leftovers' in ids and all(c['text'].endswith('.') and c['state'] in ('ok', 'warn', 'bad') for c in m['checks']))
    check('memory is HQ\'s fresh look, not the doctor\'s older one', ids.count('memory') == 1 and 'stale' not in json.dumps(m['checks']))
    check('what needs a look comes first', [c['state'] for c in m['checks']] == sorted([c['state'] for c in m['checks']], key=['bad', 'warn', 'ok'].index))
    by = {c['id']: c for c in m['checks']}
    check('only a fix HQ knows can be pressed', by['leftovers']['fix_id'] == 'clean' and by['odd']['fix_id'] == '' and by['odd']['fix'] == 'Do it.')
    check('without rooms it says so instead of guessing', m['rooms']['kind'] == '' and 'cannot say' in m['rooms']['protection'])
    check('there is a line on what would make it stronger', len(m['stronger']) > 20 and m['stronger'].endswith('.'))
    text = json.dumps(m)
    check('no paths to our code, ports or the word agent on the way to the screen', fake not in text and '127.0.0.1' not in text and 'agent' not in text.lower())

    st, out = k.call('POST', '/cos/machine/fix', body={'id': 'clean'})
    check('a safe fix runs the desktop\'s own fix and says what it did', st == 200 and open(log).read() == 'rooms fix clean\n' and out['done'].endswith('.'))
    st, out = k.call('POST', '/cos/machine/fix', body={'id': 'rm -rf'})
    check('anything else is refused in a sentence', st == 404 and out['error'] == 'HQ does not know that fix.' and open(log).read() == 'rooms fix clean\n')
    check('the fix is on the trail', any(e['kind'] == 'machine.checked' and e['data'].get('fix') == 'clean' for e in k.bus.recent()))

    cap = machine.capacity(k)
    check('capacity has the five things other pieces plan with',
          set(cap) == {'rooms_max', 'memory_free_mb', 'cpus', 'gpu', 'kind'} and cap['gpu'] is True and cap['rooms_max'] >= 1 and cap['memory_free_mb'] > 0)
    t0 = time.time()
    for _ in range(50):
        machine.capacity(k)
    check('capacity is quick enough to ask before every room (%.1f ms)' % ((time.time() - t0) * 20), time.time() - t0 < 1)
    os.environ['CAFRESO_ROOMS_MAX'] = '3'
    check('a person\'s own ceiling on rooms wins', machine.capacity(k)['rooms_max'] == 3)
    os.environ.pop('CAFRESO_ROOMS_MAX')

    Gpu.up = False
    st, m = k.call('POST', '/cos/machine/check')
    k.call('POST', '/cos/machine/check')
    said = [e for e in k.bus.recent() if e['kind'] == 'machine.gpu']
    check('a Cafreso GPU that stops answering is told once, and shown', m['gpu']['cafreso'] == 'silent' and len(said) == 1 and said[0]['data'].get('notify') is True
          and any(c['id'] == 'cafreso-gpu' and c['state'] == 'warn' and c['fix'] for c in m['checks']))
    Gpu.up = True
    k.call('POST', '/cos/machine/check')
    said = [e for e in k.bus.recent() if e['kind'] == 'machine.gpu']
    check('and told again when it is back', len(said) == 2 and said[-1]['data'].get('answers') is True)

    # low disk, told once
    machine.LOW_DISK_MB = 10 ** 9
    machine._watch_once(k)
    machine._watch_once(k)
    low = [e for e in k.bus.recent() if e['kind'] == 'machine.low']
    st, m = k.call('GET', '/cos/machine')
    check('low disk is told once, as a note the person sees', len(low) == 1 and low[0]['data'].get('what') == 'disk' and low[0]['data'].get('notify') is True and 'disk' in low[0]['text'])
    check('and the check offers the one-press fix', m['health'] == 'bad' and m['checks'][0]['id'] == 'disk' and m['checks'][0]['fix_id'] == 'clean')
    machine.LOW_DISK_MB = 1024
    machine._watch_once(k)
    check('when there is room again that is said too', any(e['kind'] == 'machine.checked' and e['data'].get('what') == 'disk' for e in k.bus.recent()))

    # busy, with the other pieces around
    check('nothing working: not busy', k.call('GET', '/cos/machine/busy')[1]['busy'] is False)
    FakeRooms.mount(k)
    k.pieces['rooms'] = FakeRooms
    k.pieces['runtime'] = FakeRuntime
    FakeRooms.rooms = [{'id': 'room_a', 'state': 'working'}, {'id': 'room_b', 'state': 'asleep'}, {'id': 'room_c', 'state': 'thrown_away'}]
    b = k.call('GET', '/cos/machine/busy')[1]
    check('a working room is someone using this computer', b['busy'] is True and b['rooms'] == 1 and b['jobs'] == 0 and '1 room is working' in b['text'])
    FakeRuntime.work = [{'id': 'j1', 'state': 'working'}, {'id': 'j2', 'state': 'done'}, {'id': 'j3', 'state': 'waiting'}]
    b = k.call('GET', '/cos/machine/busy')[1]
    check('so is a job that is working or waiting its turn', b['jobs'] == 2 and '2 jobs and 1 room are working' in b['text'])
    FakeRooms.rooms, FakeRuntime.work = [{'id': 'room_b', 'state': 'asleep'}], [{'id': 'j2', 'state': 'done'}]
    check('an asleep room and a finished job are not', k.call('GET', '/cos/machine/busy')[1]['busy'] is False)
    m = k.call('GET', '/cos/machine')[1]
    check('with rooms around, the protection is the rooms piece\'s own words',
          m['rooms']['kind'] == 'container' and 'separate Linux computer' in m['rooms']['protection'] and m['rooms']['here'] == 1
          and [c for c in m['checks'] if c['id'] == 'rooms'][0]['state'] == 'ok')
    k.shutdown()
    check('its watcher stops with the office', not machine._state['thread'].is_alive())
    gpu.shutdown()
    for name in ('CAFRESO_DOCTOR', 'FAKE_CAFRESO_LOG', 'CAFRESO_BRAIN_URL'):
        os.environ.pop(name)

# ── 2. a real office, started from this folder ───────────────────────────────
print('a real office from this folder')
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    port = free_port()
    env = dict(os.environ, PORT=str(port), CAFRESOHQ_HQ_STATE_DIR=os.path.join(tmp, 'state'), CAFRESOHQ_API_KEY='test-key-for-the-machine-piece',
               CAFRESO_MACHINE_TICK_S='0.5', CAFRESO_MACHINE_LOW_DISK_MB=str(10 ** 9), HOME=os.path.join(tmp, 'home'))
    os.makedirs(env['HOME'])
    office = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def ask(path, key=True, method='GET'):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (port, path), method=method, data=b'{}' if method == 'POST' else None,
                                     headers=dict({'X-API-Key': env['CAFRESOHQ_API_KEY']} if key else {}, **({'content-type': 'application/json'} if method == 'POST' else {})))
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, {}
    try:
        up = False
        for _ in range(120):
            try:
                up = ask('/cos/about')[0] == 200
            except OSError:
                up = False
            if up or office.poll() is not None:
                break
            time.sleep(0.5)
        check('the office starts', up)
        st, about = ask('/cos/about')
        check('the machine piece is running in it', 'machine' in about.get('pieces', []) and 'machine' not in about.get('problems', {}))
        st, m = ask('/cos/machine')
        check('GET /cos/machine answers with the contract\'s fields',
              st == 200 and all(f in m for f in ('kind', 'name', 'memory', 'disk', 'cpus', 'gpu', 'rooms_max', 'checks')) and m['ok'] is True)
        check('and the numbers are real', m.get('memory', {}).get('total_mb', 0) > 0 and m.get('cpus', 0) >= 1 and m.get('rooms_max', 0) >= 1)
        check('a stranger without the key gets nothing', ask('/cos/machine', key=False)[0] in (401, 403))
        st, b = ask('/cos/machine/busy')
        check('GET /cos/machine/busy answers', st == 200 and b['busy'] is False and b['text'])
        low = []
        for _ in range(30):
            st, ev = ask('/cos/events/recent?kinds=machine.low')
            low = ev.get('events', [])
            if low:
                break
            time.sleep(0.5)
        time.sleep(1.5)
        low = ask('/cos/events/recent?kinds=machine.low')[1].get('events', [])
        check('its watcher told the office once that disk is low', len(low) == 1 and low[0]['data'].get('what') == 'disk')
        st, m = ask('/cos/machine/check', method='POST')
        check('Look again answers and is on the trail', st == 200 and ask('/cos/events/recent?kinds=machine.checked')[1]['events'])
    finally:
        office.terminate()
        try:
            office.wait(timeout=15)
        except subprocess.TimeoutExpired:
            office.kill()

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
