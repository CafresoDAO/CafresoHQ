#!/usr/bin/env python3
"""Windows bugs found by running the office on a real Windows 11 PC (2026-12-24).

  * every call to LM Studio or Ollama waited two seconds ("localhost" tries ::1
    first, and Windows takes two seconds to say a door is closed);
  * one of two saves that arrived together was answered 500 and lost;
  * a folder could not be renamed in Files, and neither a file nor a note could
    be given new capitals;
  * a second office could start on a port already in use, and heard nothing.

The parts that need Windows run only there. The rest runs everywhere, against
the same functions with the Windows errors handed to them.

Run: python3 scripts/test_windows_saves_moves_and_local_calls.py
"""
import http.client
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import on_windows   # noqa: E402

WIN = sys.platform == 'win32'
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (f'  — {detail}' if not cond else ''))
    if not cond:
        FAILS.append(name)


# ── Replacing a file somebody has open for a moment ──
def held(times, winerror=5):
    calls = []

    def move(src, dst):
        calls.append(1)
        if len(calls) <= times:
            e = PermissionError(13, 'Access is denied')
            e.winerror = winerror
            raise e
        return 'moved'
    return move, calls


move, calls = held(4)
check('a file held for a moment is replaced in the end', on_windows.again_if_held(move)('a', 'b') == 'moved' and len(calls) == 5)
move, calls = held(10 ** 6)
began = time.monotonic()
try:
    on_windows.again_if_held(move, patience=0.2)('a', 'b')
    gave_up = False
except PermissionError:
    gave_up = True
check('one held for good still fails, soon', gave_up and time.monotonic() - began < 1)
move, calls = held(10 ** 6, winerror=1314)
try:
    on_windows.again_if_held(move)('a', 'b')
except PermissionError:
    pass
check('any other refusal is not tried again', len(calls) == 1, len(calls))

# ── Calling a program on this computer ──
asked = []


def only_four(address, timeout=None, *a, **kw):
    asked.append((address[0], timeout))
    if address[0] == '::1':
        time.sleep(timeout)
        raise TimeoutError('timed out')
    return socket.create_connection(address, timeout, *a, **kw)


listener = socket.create_server(('127.0.0.1', 0))
port = listener.getsockname()[1]
knock = on_windows.knock_quickly(only_four, listening=lambda p: (True, False))
s = knock(('localhost', port), 30)
check('localhost asks the door with somebody behind it, with all the time given', asked == [('127.0.0.1', 30)], asked)
check('and the caller keeps the time it asked for', s.gettimeout() == 30, s.gettimeout())
s.close()
if WIN:
    check('Windows lists who is listening', on_windows._listening(port) == (True, False), on_windows._listening(port))
listener.close()
if WIN:
    check('and that nobody is', on_windows._listening(port) == (False, False), on_windows._listening(port))
asked.clear()
began = time.monotonic()
try:
    on_windows.knock_quickly(only_four, listening=lambda p: (False, False))(('localhost', port), 30)
    said = ''
except ConnectionRefusedError as e:
    said = str(e)
check('a closed door here is found closed in about a second', 'Connection refused' in said and time.monotonic() - began < 1.5, said)
check('having tried both ways in', [d for d, _ in asked] == ['127.0.0.1', '::1'], asked)
tried = []
on_windows.knock_quickly(lambda a, t: tried.append(a[0]) or socket.socket(), listening=lambda p: (False, True))(('localhost', 1), 9)
check('a program on the IPv6 door only is asked there first', tried == ['::1'], tried)


class Busy(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(0.02)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


busy = http.server.HTTPServer(('127.0.0.1', 0), Busy)       # one at a time, five waiting
threading.Thread(target=busy.serve_forever, daemon=True).start()
if WIN:
    fast, turned_away = on_windows.knock_quickly(socket.create_connection), []

    def visit():
        try:
            with fast(('localhost', busy.server_port), 20) as c:
                c.sendall(b'GET / HTTP/1.0\r\n\r\n')
                c.recv(100)
        except OSError as e:
            turned_away.append(e)
    crowd = [threading.Thread(target=visit) for _ in range(10)]
    [t.start() for t in crowd]
    [t.join() for t in crowd]
    check('a busy program here is waited for', not turned_away, turned_away)
busy.shutdown()
seen = []
on_windows.knock_quickly(lambda *a, **kw: seen.append(a) or 'line')(('127.evil.example', 443), 9)
on_windows.knock_quickly(lambda *a, **kw: seen.append(a) or 'line')(('openrouter.ai', 443), 9)
check('any other address is left alone', seen == [(('127.evil.example', 443), 9), (('openrouter.ai', 443), 9)], seen)


# ── A command in a job ──
import workbench   # noqa: E402

check('each line is read in the alphabet it was printed in',
      on_windows.words('Ün é\none\n'.encode('cp437') + '日本 é'.encode(), alphabet='cp437') == 'Ün é\none\n日本 é'
      and on_windows.words('本 é\n'.encode()[1:], True, 'cp437') == ' é\n'
      and on_windows.words('ça'.encode('cp437'), alphabet='cp437') == 'ça')


def edited(before, old, new):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / 'a.txt'
        f.write_bytes(before)
        hands = object.__new__(workbench.Toolbox)
        hands.folder = type('F', (), {'resolve': lambda self, p, writing=False: (f, 'a.txt')})()
        hands._change = lambda name, full, rel, text: text.encode()
        try:
            return hands._edit_file({'path': 'a.txt', 'old': old, 'new': new})
        except workbench.Refused as e:
            return str(e)


check('two lines of a file with Windows line ends can be edited',
      edited(b'alpha\r\nbeta\r\ngamma\r\n', 'beta\ngamma', 'B\nB2\nG') == b'alpha\r\nB\r\nB2\r\nG\r\n')
check('and any other file is left with its own', edited(b'a\nb\n', 'a\nb', 'c\nd') == b'c\nd\n'
      and edited(b'a\r\nb\nc', 'b\nc', 'd\ne') == b'a\r\nd\ne')

if WIN:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        d = Path(d)
        (d / 'later.py').write_text("import time\ntime.sleep(3)\nopen('late.txt', 'w').close()\n")
        never = threading.Event()

        def run(cmd):
            return workbench._run_open(cmd, str(d), 30, never, dict(os.environ))
        note, code, text, _ = run('echo Ünï 日本 é')
        check('a command prints any alphabet', code == 0 and 'Ünï 日本 é' in text, text)
        note, code, text, _ = run('%s -c "print(chr(233)); raise SystemExit(7)"' % subprocess.list2cmdline([sys.executable]))
        check('its exit code and words come back', code == 7 and 'é' in text, (code, text))
        note, code, text, _ = run('echo "a & b" & echo c^&d! & echo %OS% | findstr Win> "x y.txt" & type "x y.txt" & exit /b 3')
        check('quotes, pipes and signs mean what they did',
              code == 3 and [t.strip() for t in text.split('\n')][:3] == ['"a & b"', 'c&d!', 'Windows_NT'], (code, text))
        began = time.monotonic()
        run('start /b "" %s later.py' % subprocess.list2cmdline([sys.executable]))
        time.sleep(max(0, 5 - (time.monotonic() - began)))
        check('what it left running is ended with it', not (d / 'late.txt').exists())


# ── Turning the sandbox on, on a PC where nothing runs in it ──
import os_sandbox_win as box   # noqa: E402

with tempfile.TemporaryDirectory() as d:
    was = {n: getattr(box, n) for n in ('supported', '_my_sid', '_as_admin', '_dpapi', '_config_path', 'argv')}
    box.supported, box._my_sid = lambda: True, lambda: 'S-1-5-21-1'
    box._as_admin = lambda what, request: {'done': True, 'sid': 'S-1-5-21-2', 'group': 'S-1-5-21-3'}
    box._dpapi, box._protect = lambda call, data: b'kept', getattr(box, '_protect', None)
    box._config_path = lambda: str(Path(d) / 'sandbox.json')
    said = {}
    for name, code in (('works', 0), ('refuses', box.FAILED & 0xFF)):
        box.argv = lambda path, code=code: [sys.executable, '-c', 'raise SystemExit(%d)' % code]
        try:
            box.set_up()
            said[name] = 'on'
        except box.SandboxError as e:
            said[name] = str(e)
        said[name] = (said[name], (Path(d) / 'sandbox.json').exists())
    for n, v in was.items():
        setattr(box, n, v)
check('a sandbox that runs a command is turned on', said['works'] == ('on', True), said)
check('one that runs nothing stays off, and says so', 'stays off' in said['refuses'][0] and not said['refuses'][1], said)


# ── A real office ──
def free_port():
    with socket.socket() as f:
        f.bind(('127.0.0.1', 0))
        return f.getsockname()[1]


def ask(port, method, path, body=None, timeout=30):
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        c.request(method, path, None if body is None else json.dumps(body), {'Content-Type': 'application/json'})
        r = c.getresponse()
        text = r.read().decode('utf-8', 'replace')
        try:
            return r.status, json.loads(text)
        except ValueError:
            return r.status, text
    finally:
        c.close()


def up(port, secs=30):
    until = time.time() + secs
    while time.time() < until:
        try:
            if ask(port, 'GET', '/health', timeout=2)[0] == 200:
                return True
        except OSError:
            time.sleep(0.2)
    return False


class LMStudio(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"data": [{"id": "gemma"}]}'
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp).resolve()
    work, vault = tmp / 'work', tmp / 'vault'
    work.mkdir()
    vault.mkdir()
    ai = http.server.ThreadingHTTPServer(('127.0.0.1', 0), LMStudio)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    port = free_port()
    env = dict(os.environ, PORT=str(port), CAFRESOHQ_BIND='127.0.0.1', CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'state'),
               CAFRESOHQ_VAULT=str(vault), CAFRESOHQ_ALLOWED_DIRS=str(work), CAFRESOHQ_TLS_AUTO='0',
               HERMES_HOME=str(tmp / 'hermes'), HOME=str(tmp), USERPROFILE=str(tmp),
               CAFRESOHQ_LMSTUDIO_URL='http://localhost:%d/v1' % ai.server_port)
    env.pop('CAFRESOHQ_API_KEY', None)
    log = open(tmp / 'office.log', 'w')
    office = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=log, stderr=log)
    try:
        check('the office opens', up(port), (tmp / 'office.log').read_text(errors='replace')[-800:])

        began = time.monotonic()
        code, _ = ask(port, 'GET', '/lmstudio/v1/models')
        took = time.monotonic() - began
        check('LM Studio at "localhost" answers at once', code == 200 and took < 1, (code, round(took, 2)))

        (work / 'notes').mkdir()
        (work / 'notes' / 'a.txt').write_text('a')
        code, said = ask(port, 'POST', '/fs/rename', {'from': str(work / 'notes'), 'to': str(work / 'papers')})
        check('a folder can be renamed', code == 200 and (work / 'papers' / 'a.txt').is_file(), (code, said))
        code, said = ask(port, 'POST', '/fs/rename', {'from': str(work / 'papers'), 'to': str(work / 'Papers')})
        check('and given a capital', code == 200 and os.listdir(work) == ['Papers'], (code, said, os.listdir(work)))
        (work / 'other').mkdir()
        code, said = ask(port, 'POST', '/fs/rename', {'from': str(work / 'Papers'), 'to': str(work / 'other')})
        check('but not moved onto another folder', code == 409 and (work / 'Papers' / 'a.txt').is_file(), (code, said))
        (work / 'g.txt').write_text('g')
        (work / 'h.txt').write_text('h')
        code, said = ask(port, 'POST', '/fs/rename', {'from': str(work / 'g.txt'), 'to': str(work / 'G.txt')})
        check('a file can be given a capital', code == 200 and 'G.txt' in os.listdir(work), (code, said, os.listdir(work)))
        code, said = ask(port, 'POST', '/fs/rename', {'from': str(work / 'G.txt'), 'to': str(work / 'h.txt')})
        check('but not moved onto another file', code == 409 and (work / 'h.txt').read_text() == 'h', (code, said))

        (vault / 'meeting.md').write_text('# hi')
        code, said = ask(port, 'POST', '/vault/rename', {'from': 'meeting.md', 'to': 'Meeting.md'})
        check('a note can be given a capital', code == 200 and 'Meeting.md' in os.listdir(vault), (code, said, os.listdir(vault)))

        (vault / 'drawer').mkdir()
        (vault / 'drawer' / 'n.md').write_text('n')
        code, said = ask(port, 'POST', '/vault/rename', {'from': 'drawer', 'to': 'Drawer'})
        check('and so can a drawer', code == 200 and 'Drawer' in os.listdir(vault), (code, said, os.listdir(vault)))

        codes = []

        def save(n):
            for i in range(25):
                codes.append(ask(port, 'PUT', '/hq/state/tasks', [{'id': 't%d-%d' % (n, i)}])[0])

        def look():
            for _ in range(50):
                codes.append(ask(port, 'GET', '/hq/state/tasks')[0])
        ask(port, 'PUT', '/hq/state/tasks', [])
        threads = [threading.Thread(target=save, args=(n,)) for n in range(6)] + [threading.Thread(target=look) for _ in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        lost = sum(c != 200 for c in codes)
        check('150 saves from six tabs, with two reading, are all answered', len(codes) == 250 and not lost, '%d lost of %d' % (lost, len(codes)))

        second = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT),
                                  env=dict(env, CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'state2')), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  text=True, encoding='utf-8', errors='replace')
        try:
            words = second.communicate(timeout=20)[0]
        except subprocess.TimeoutExpired:
            second.kill()
            words = second.communicate()[0] + ' (still running)'
        check('a second office on the same port stops and says why', second.returncode == 1 and 'port %d is in use' % port in words
              and 'Traceback' not in words, words[-600:])
    finally:
        office.terminate()
        office.wait(20)
        log.close()
        ai.shutdown()

if FAILS:
    print('\n%d FAILED' % len(FAILS))
    sys.exit(1)
print('\nall good')
