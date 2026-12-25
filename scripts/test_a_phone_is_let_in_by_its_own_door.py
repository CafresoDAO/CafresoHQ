#!/usr/bin/env python3
"""A phone reaches the office through its own door, and only as far as it should.

On a default install the office listens to its own computer only, so a phone on
the same Wi-Fi could not reach it at all, and letting it in through the main
door would have let it (and everybody else on the Wi-Fi) at a shell. phone.py
gives phones a second, encrypted listener that opens onto a short list of
routes, with a key per phone that is made by scanning a code.

This also covers what the phone listens to: GET /runs/<id>/stream, a job's
steps and its reply as it is written.

Run: python3 scripts/test_a_phone_is_let_in_by_its_own_door.py
"""
import hashlib
import http.client
import http.server
import json
import os
import pathlib
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import phone  # noqa: E402
import runs  # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + ('' if cond else '  -> %r' % (detail,)))
    if not cond:
        FAILS.append(name)


# ── who is let in ────────────────────────────────────────────────────────────
def devices_suite():
    print('codes and keys')
    now = [1000.0]
    path = pathlib.Path(tempfile.mkdtemp(prefix='phone-')) / 'devices.json'
    d = phone.Devices(path, clock=lambda: now[0])
    check('with no code showing, nothing can be claimed', d.claim('ABCDEFGHJK', 'x') is None)
    code, until = d.new_code()
    check('a code lasts five minutes', until == 1300 and d.waiting())
    got = d.claim(code.lower()[:5] + '-' + code[5:], '  Anthony’s\n iPhone ')
    check('a code typed in small letters with a dash still works', bool(got), got)
    check('the key opens the door', (d.check(got['key']) or {}).get('name') == 'Anthony’s iPhone', d.check(got['key']))
    check('a code works once', d.claim(code, 'second') is None)
    check('the key itself is not in the file', got['key'] not in path.read_text())
    check('only this account can read the file', os.name == 'nt' or (path.stat().st_mode & 0o77) == 0, oct(path.stat().st_mode))
    check('a wrong or empty key does not', d.check('nope') is None and d.check('') is None and d.check(None) is None)
    check('a restart remembers the phone', phone.Devices(path).check(got['key']) is not None)

    code, _ = d.new_code()
    now[0] += 301
    check('a late code is refused', d.claim(code, 'x') is None and not d.waiting())
    code, _ = d.new_code()
    for _ in range(phone.CODE_TRIES):
        d.claim('WRONGWRONG', 'x')
    check('five wrong guesses kill the code', d.claim(code, 'x') is None)
    old, _ = d.new_code()
    new, _ = d.new_code()
    check('a new code replaces the old one', d.claim(old, 'x') is None and d.claim(new, 'x') is not None)

    token = 'ab' * 32
    check('an address for alerts is kept', d.set_push(got['id'], token) and d.list()[0]['alerts'])
    check('nonsense is not', not d.set_push(got['id'], 'http://evil') and not d.set_push('', token))
    check('one phone, one address', d.set_push(got['id'], 'cd' * 32) and len(d.push_list()) == 1)
    check('a phone taken off the list is shut out', d.remove(got['id']) and d.check(got['key']) is None)
    check('...and gets no more alerts', d.push_list() == [])

    print('what a phone may ask for')
    rid = 'run_' + '0' * 16
    for m, p in [('GET', '/wrist'), ('GET', '/runs?limit=5'), ('GET', '/runs/%s?after=1' % rid), ('GET', '/runs/%s/stream' % rid),
                 ('POST', '/runs'), ('POST', '/runs/%s/cancel' % rid), ('POST', '/approvals/external/decide'),
                 ('GET', '/vault/list'), ('GET', '/vault/note?path=a.md'), ('DELETE', '/devices/me')]:
        check('yes: %s %s' % (m, p), phone.may(m, p))
    for m, p in [('POST', '/tools/exec'), ('GET', '/terminal/nonce'), ('GET', '/fs/file?path=/etc/passwd'), ('GET', '/hq/memory/agents'),
                 ('POST', '/devices/pair'), ('GET', '/devices'), ('DELETE', '/devices/dev_1'), ('DELETE', '/vault/note?path=a.md'),
                 ('PUT', '/vault/note?path=a.md'), ('POST', '/approvals/external'), ('GET', '/runs/../tools'), ('GET', '/wrist/../fs/file'),
                 ('GET', '/wrist%2f..'), ('GET', '/wrist\n'), ('GET', '//wrist'), ('GET', '/hq.html'), ('GET', '/'), ('HEAD', '/wrist'),
                 ('POST', '/vault/configure'), ('GET', '/hermes/config/export')]:
        check('no:  %s %r' % (m, p), not phone.may(m, p))


# ── alerts ───────────────────────────────────────────────────────────────────
class Relay(http.server.BaseHTTPRequestHandler):
    got, answer = [], [200]

    def log_message(self, *a):
        pass

    def do_POST(self):
        Relay.got.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
        self.send_response(Relay.answer[0])
        self.end_headers()


def wait_for(cond, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def alerts_suite(relay):
    print('alerts')
    d = phone.Devices(pathlib.Path(tempfile.mkdtemp(prefix='phone-')) / 'devices.json')
    d.set_push('dev_0000000000', 'ab' * 32)
    off = phone.Alerts(d, '')
    off.tell('done', 'Vera')
    a = phone.Alerts(d, relay)
    a.tell('advert', 'Vera')
    a.tell('done', 'Vera', 'run_1')
    check('the relay hears what kind of thing happened and who', wait_for(lambda: Relay.got), Relay.got)
    check('...and nothing else', Relay.got == [{'token': 'ab' * 32, 'sandbox': False, 'kind': 'done', 'name': 'Vera', 'run': 'run_1'}], Relay.got)
    Relay.answer[0] = 410
    a.tell('stuck', 'Vera')
    check('a phone that deleted the app is forgotten', wait_for(lambda: not d.push_list()), d.push_list())
    Relay.answer[0] = 200


# ── following a run ──────────────────────────────────────────────────────────
def follow_suite():
    print('following a job')
    steps = {'go': threading.Semaphore(0)}

    def ask_live(agent_id, messages, max_tokens, on_token):
        reply = script.pop(0)
        for piece in reply:
            steps['go'].acquire(timeout=10)
            on_token(piece)
        steps['go'].acquire(timeout=10)
        return ''.join(reply), 3

    def find(text):
        return ('READ', 'a.md', None) if '[READ' in text else None

    done = []
    script = [['Let me look. ', '[READ: a.md]'], ['It ', 'is ', 'Friday.']]
    eng = runs.Engine(runs.Store(tempfile.mkdtemp(prefix='runs-')), lambda i, n: '', None, find,
                      lambda *a: ('contents', True, None), ask_live=ask_live, on_finish=done.append)
    rid = eng.start({'prompt': 'when?', 'agentName': 'Vera'})[1]['id']
    heard, late = [], []

    def listen(into, after=-1):
        for e in eng.follow(rid, after, beat=0.05):
            into.append(e)
    t = threading.Thread(target=listen, args=(heard,), daemon=True)
    t.start()
    typed = lambda into: [e['text'] for e in into if e and e['type'] == 'typing']   # noqa: E731
    steps['go'].release()
    check('a piece of the reply arrives before the reply is done', wait_for(lambda: typed(heard) == ['Let me look. ']), heard)
    check('quiet moments are marked, so a dead line is noticed', wait_for(lambda: None in heard))
    for _ in range(4):
        steps['go'].release()
    check('the second reply starts', wait_for(lambda: 'It ' in ''.join(typed(heard))), heard)
    t2 = threading.Thread(target=listen, args=(late,), daemon=True)
    t2.start()
    check('someone joining late gets the reply so far', wait_for(lambda: typed(late) and ''.join(typed(late)).startswith('It is')), late)
    first = next(e for e in late if e and e['type'] == 'typing')
    check('...marked as a fresh start', first.get('reset') is True and first['turn'] == 2, first)
    for _ in range(4):
        steps['go'].release()
    t.join(5), t2.join(5)
    check('it ends when the job ends', not t.is_alive() and not t2.is_alive())
    logged = [e for e in heard if e and e['type'] != 'typing']
    check('every step is told once, in order', [e['n'] for e in logged] == list(range(6)), logged)
    for turn in (1, 2):
        said = ''.join(e['text'] for e in heard if e and e['type'] == 'typing' and e['turn'] == turn)
        reply = next(e['text'] for e in logged if e['type'] == 'reply' and e['turn'] == turn)
        # The last pieces may come and be logged between two looks. Never wrong, only short.
        check('what was typed in reply %d is how it reads' % turn, reply.startswith(said), (said, reply))
    seen_reply = 0
    for e in heard:
        if e and e['type'] == 'reply':
            seen_reply = e['turn']
        if e and e['type'] == 'typing' and e['turn'] <= seen_reply:
            check('nothing is typed after its reply is in', False, heard)
    check('the end is told to whoever sends alerts', [r['status'] for r in done] == ['done'] and done[0]['agentName'] == 'Vera', done)
    check('a finished job can be followed too', [e['n'] for e in eng.follow(rid, 3)] == [4, 5])
    check('...and ends at once with nothing new', list(eng.follow(rid, 99)) == [])
    fresh = runs.Engine(runs.Store(eng.store.root), None, None, None, None)
    check('...also after a restart', list(fresh.follow(rid, 99)) == [])
    try:
        next(eng.follow('run_' + 'f' * 16))
        check('a missing job is said to be missing', False)
    except KeyError:
        check('a missing job is said to be missing', True)


# ── the real server ──────────────────────────────────────────────────────────
class Brain(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for piece in ('The launch ', 'is on ', 'Friday.'):
            self.wfile.write(('data: ' + json.dumps({'choices': [{'delta': {'content': piece}}]}) + '\n\n').encode())
            self.wfile.flush()
            time.sleep(0.3)
        self.wfile.write(b'data: [DONE]\n\n')


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def ask(port, method, path, body=None, key='', tls=None, headers=None, raw=False):
    c = (http.client.HTTPSConnection('127.0.0.1', port, timeout=15, context=tls) if tls
         else http.client.HTTPConnection('127.0.0.1', port, timeout=15))
    h = dict(headers or {})
    if key:
        h['X-Cafreso-Device'] = key
    data = json.dumps(body) if body is not None else None
    if data:
        h['Content-Type'] = 'application/json'
    c.request(method, path, data, h)
    r = c.getresponse()
    if raw:
        return r.status, r
    text = r.read()
    try:
        return r.status, json.loads(text or b'{}')
    except ValueError:
        return r.status, {}


def start(tmp, port, door, brain_port, relay):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('OCI_', 'CAFRESOHQ_')) and k not in ('BRAVE_API_KEY', 'OBSIDIAN_API_KEY')}
    home = tmp / 'hermes'
    home.mkdir(exist_ok=True)
    (home / 'config.yaml').write_text('model:\n  provider: lmstudio\n  default: stand-in\n  base_url: http://127.0.0.1:%d/v1\n' % brain_port)
    env.update(PORT=str(port), CAFRESOHQ_PHONE_PORT=str(door), CAFRESOHQ_VAULT=str(tmp / 'vault'), HERMES_HOME=str(home),
               CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'hq'), CAFRESOHQ_ALLOWED_DIRS=str(tmp), CAFRESOHQ_PUSH_URL=relay)
    srv = subprocess.Popen([sys.executable, 'serve.py'], cwd=str(ROOT), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def up():
        try:
            return ask(port, 'GET', '/health')[0] == 200
        except OSError:
            return False
    return srv, wait_for(up, 30)


def is_open(port):
    try:
        socket.create_connection(('127.0.0.1', port), 1).close()
        return True
    except OSError:
        return False


def server_suite(relay):
    print('a real office')
    brain = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Brain)
    threading.Thread(target=brain.serve_forever, daemon=True).start()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='phone-office-'))
    for p in ('vault', 'hq/memory'):
        (tmp / p).mkdir(parents=True)
    (tmp / 'vault' / 'Brief.md').write_text('# Brief\n')
    (tmp / 'hq/memory/agents.json').write_text(json.dumps([{'id': 'a1', 'name': 'Vera'}]))
    port, door = free_port(), free_port()
    srv, up = start(tmp, port, door, brain.server_address[1], relay)
    any_cert = ssl._create_unverified_context()
    try:
        check('the office came up', up)
        if not up:
            return
        # Whether the office can be reached this way depends on the machine the test runs on.
        code, pair = ask(port, 'POST', '/devices/pair', {})
        if code == 409:
            check('an office that cannot pair says why', bool(pair.get('error')), pair)
            print('  (this machine cannot pair: %s)' % pair.get('error'))
            return
        check('the office page gets a code to show', code == 200 and pair['link'].startswith('cafresohq://pair?'), pair)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(pair['link']).query)
        cert = ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate(('127.0.0.1', door)))
        check('the code carries the certificate the door really shows', q['f'] == [hashlib.sha256(cert).hexdigest()], q)
        check('every address in it is encrypted', all(a.startswith('https://') for a in q['a']), q)
        check('another website cannot ask for a code',
              ask(port, 'POST', '/devices/pair', {}, headers={'Origin': 'https://evil.example'})[0] == 403)

        def knock(method, path, body=None, key='', **kw):
            return ask(door, method, path, body, key, tls=any_cert, **kw)
        check('without a key the door stays shut', knock('GET', '/wrist')[0] == 401)
        check('claiming to be the hosted gateway does not open it',
              knock('GET', '/wrist', headers={'X-Hq-Principal': 'abc', 'X-User-Principal': 'abc'})[0] == 401)
        check('a wrong code gets no key', knock('POST', '/devices/claim', {'code': 'WRONGWRONG'})[0] == 403)
        check('a body that is not a claim is refused', knock('POST', '/devices/claim', ['x'])[0] == 400)
        code, got = knock('POST', '/devices/claim', {'code': q['c'][0], 'name': 'Test phone'})
        check('the code is traded for a key', code == 200 and got.get('key'), got)
        key = got.get('key', '')
        code, floor = knock('GET', '/wrist', key=key)
        check('the phone sees the office', code == 200 and floor['creatures'][0]['name'] == 'Vera', floor)
        check('the phone reads the Library', [f['path'] for f in knock('GET', '/vault/list', key=key)[1]['files']] == ['Brief.md'])
        for m, p in [('POST', '/tools/exec'), ('GET', '/terminal/nonce'), ('GET', '/hq/memory/agents'), ('GET', '/devices'),
                     ('POST', '/devices/pair'), ('GET', '/hq.html'), ('GET', '/fs/browse'), ('PUT', '/vault/note?path=x.md'),
                     ('DELETE', '/vault/note?path=Brief.md'), ('HEAD', '/hq.html'), ('OPTIONS', '/lmstudio/x')]:
            check('its key does not open %s %s' % (m, p), knock(m, p, {} if m in ('POST', 'PUT') else None, key)[0] == 404)
        check('a web page with the key is refused', knock('GET', '/wrist', key=key, headers={'Origin': 'https://evil.example'})[0] == 403)
        check('a huge body is refused', knock('POST', '/runs', {'prompt': 'x' * 300000}, key)[0] == 413)
        # Sent slowly, as a phone does: the answer still arrives, not a dropped connection.
        slow = any_cert.wrap_socket(socket.create_connection(('127.0.0.1', door), 15))
        try:
            slow.sendall(b'POST /runs HTTP/1.1\r\nHost: x\r\nContent-Length: 300000\r\n\r\n')
            for _ in range(10):
                time.sleep(0.05)
                slow.sendall(b'x' * 30000)
            said = slow.recv(64)
        except OSError as e:
            said = repr(e).encode()
        slow.close()
        check('a huge body sent slowly is told so', b' 413 ' in said, said)
        # What is read after the answer has a limit, for someone with no key.
        for size, within in ((1000000, 9), (50000000, 2)):
            drip, began = any_cert.wrap_socket(socket.create_connection(('127.0.0.1', door), 15)), time.monotonic()
            try:
                drip.sendall(b'POST /runs HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n' % size)
                drip.settimeout(0.5)
                while time.monotonic() - began < 15:
                    try:
                        if not drip.recv(4096):
                            break
                    except socket.timeout:
                        drip.sendall(b'x')
            except OSError:
                pass
            drip.close()
            check('one that keeps dribbling %d bytes is let go' % size, time.monotonic() - began < within, time.monotonic() - began)
        # A length below zero used to mean "read until I hang up", key or no key.
        check('a length below zero is refused', knock('POST', '/devices/claim', headers={'Content-Length': '-1'})[0] == 413)

        silent = socket.create_connection(('127.0.0.1', door))    # connects and never says a word
        check('one silent visitor does not hold up the rest', knock('GET', '/wrist', key=key)[0] == 200)
        silent.close()

        code, _ = knock('POST', '/devices/push', {'token': 'ab' * 32, 'owner': 'somebody-else'}, key)
        code2, lst = ask(port, 'GET', '/devices')
        check('the phone signs up for alerts, for itself only', code == 200 and lst['devices'][0]['alerts'] and lst['alerts'], lst)
        check('the list shows no key or hash', 'hash' not in json.dumps(lst) and key not in json.dumps(lst))

        Relay.got.clear()
        code, job = knock('POST', '/runs', {'prompt': 'When is the launch?', 'agentId': 'a1', 'agentName': 'Vera'}, key)
        check('the phone gives a job', code == 202, job)
        began = time.time()
        status, r = knock('GET', '/runs/%s/stream' % job['id'], key=key, raw=True)
        events, when = [], []
        for line in r:
            if line.startswith(b'data: '):
                events.append(json.loads(line[6:]))
                when.append(time.time() - began)
        typed = ''.join(e['text'] for e in events if e['type'] == 'typing')
        check('it watches the reply being written', status == 200 and typed.startswith('The launch '), events)
        check('...as it happens, not all at the end', when and when[-1] - next(w for w, e in zip(when, events) if e['type'] == 'typing') > 0.4, when)
        check('...through to the end', [e['type'] for e in events if e['type'] != 'typing'] == ['started', 'reply', 'finished'], events)
        check('an alert goes out with no word of the job',
              wait_for(lambda: Relay.got) and Relay.got[0]['kind'] == 'done' and 'launch' not in json.dumps(Relay.got).lower(), Relay.got)
        check('following a missing job is a 404', knock('GET', '/runs/run_%s/stream' % ('0' * 16), key=key)[0] == 404)

        Relay.got.clear()
        aid = ask(port, 'POST', '/approvals/external', {'tool': 'Bash', 'agent': 'Vera', 'summary': 'rm the secret file'})[1]['id']
        check('a question for the boss is an alert too', wait_for(lambda: Relay.got) and Relay.got[0]['kind'] == 'needs_you'
              and 'secret' not in json.dumps(Relay.got), Relay.got)
        check('the phone answers it', knock('POST', '/approvals/external/decide', {'id': aid, 'decision': 'deny'}, key)[0] == 200)

        srv.terminate()
        srv.wait(15)
        srv, up = start(tmp, port, door, brain.server_address[1], relay)
        check('after a restart the phone still gets in', up and wait_for(lambda: is_open(door)) and knock('GET', '/wrist', key=key)[0] == 200)
        check('the certificate is the same one', ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate(('127.0.0.1', door))) == cert)
        check('the phone can sign itself out', knock('DELETE', '/devices/me', key=key)[0] == 200)
        check('...and with the last one gone the door closes', wait_for(lambda: not is_open(door)))
        q2 = ask(port, 'POST', '/devices/pair', {})
        check('...and opens again for the next one, with the same certificate', q2[0] == 200 and wait_for(lambda: is_open(door))
              and ssl.PEM_cert_to_DER_cert(ssl.get_server_certificate(('127.0.0.1', door))) == cert, q2)
        srv.terminate()
        srv.wait(15)
        srv, up = start(tmp, port, door, brain.server_address[1], relay)
        time.sleep(0.5)
        check('with no phone paired there is no door at all', up and not is_open(door))
    finally:
        srv.terminate()
        brain.shutdown()


if __name__ == '__main__':
    relay = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Relay)
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/push' % relay.server_address[1]
    devices_suite()
    alerts_suite(url)
    follow_suite()
    server_suite(url)
    print()
    if FAILS:
        print('%d FAILED' % len(FAILS))
        sys.exit(1)
    print('all checks passed')
