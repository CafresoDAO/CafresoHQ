#!/usr/bin/env python3
"""Obsidian.Computer may chat with this office's AI and hand it an app. Nothing else.

The caller is a page on the public web, and the office's main door opens onto a
shell. desk.py gives that page a few routes of its own. This runs a real office
with a made-up AI behind it and tries the door: from the right page, from the
wrong one, without a yes, with a no, with a good key pointed at everything else.
It also holds the Claude Code driver to `talkOnly`, with a made-up `claude`.

Run: python3 scripts/test_obsidian_can_borrow_the_offices_ai_and_nothing_else.py
"""
import http.client
import http.server
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import desk  # noqa: E402
from drivers.base import DriverError  # noqa: E402
from drivers.claude_code import ClaudeCodeDriver  # noqa: E402

PAGE = 'https://obsidian.computer'
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + ('' if cond else '  -> %r' % (detail,)))
    if not cond:
        FAILS.append(name)


def wait_for(cond, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


# ── a made-up AI ─────────────────────────────────────────────────────────────
class AI(http.server.BaseHTTPRequestHandler):
    asked, hung_up, live = [], [], [0]

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({'data': [{'id': 'tiny'}, {'id': 'big:120b-cloud'}, {'id': 'nomic-embed'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        AI.asked.append(body)
        last = body['messages'][-1]['content']
        if last == 'fail':
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"error":"/home/me/.secret sk-abcdefghijklmnopqrstuvwxyz"}')
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()

        def say(text, finish=None):
            self.wfile.write(('data: %s\n\n' % json.dumps(
                {'choices': [{'delta': {'content': text}, 'finish_reason': finish}]})).encode())
            self.wfile.flush()
        AI.live[0] += 1
        try:
            if last == 'inband':
                self.wfile.write(b'data: {"error":{"message":"open /home/me/.ollama/key: denied"}}\n\n')
                return
            if last == 'quiet':                   # thinks for ever and says nothing
                while True:
                    time.sleep(0.2)
                    self.wfile.write(b': \n\n')
                    self.wfile.flush()
            say('Hello ')
            say('there.', 'length' if last == 'long' else 'stop')
            self.wfile.write(b'data: [DONE]\n\n')
        except OSError:
            AI.hung_up.append(last)
        finally:
            AI.live[0] -= 1


# ── a real office ────────────────────────────────────────────────────────────
class Office(object):
    def __init__(self, ai_port, **env):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix='desk-office-'))
        self.docs = self.home / 'Documents'
        self.docs.mkdir()
        self.port = free_port()
        keep = {k: v for k, v in os.environ.items() if k in ('PATH', 'SYSTEMROOT', 'LANG')}
        self.log = open(self.home / 'log', 'wb')
        self.proc = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, stdout=self.log, stderr=self.log, env={
            **keep, 'HOME': str(self.home), 'PORT': str(self.port), 'CAFRESOHQ_TLS_AUTO': '0',
            'CAFRESOHQ_HQ_STATE_DIR': str(self.home / 'state'), 'CAFRESOHQ_ALLOWED_DIRS': str(self.docs),
            'CAFRESOHQ_OLLAMA_URL': 'http://127.0.0.1:%d/v1' % ai_port, 'CAFRESOHQ_LMSTUDIO_URL': 'http://127.0.0.1:9/v1',
            'CAFRESOHQ_CLAUDE_BIN': '/nowhere/claude', **env})
        if not wait_for(lambda: self.ask('GET', '/health', origin=None)[0] == 200):
            print((self.home / 'log').read_text()[-3000:])
            raise SystemExit('the office did not start')

    def ask(self, method, path, body=None, origin=PAGE, key=None, headers=None, raw=None):
        """(status, headers, json)."""
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        h = {'Content-Type': 'application/json', **({'Origin': origin} if origin else {}),
             **({desk.HEADER: key} if key else {}), **(headers or {})}
        try:
            c.request(method, path, raw if raw is not None else (json.dumps(body) if body is not None else None), h)
            r = c.getresponse()
            text = r.read().decode('utf-8', 'replace')
            try:
                return r.status, r.headers, json.loads(text)
            except ValueError:
                return r.status, r.headers, text
        except OSError:
            return 0, {}, None
        finally:
            c.close()

    def waiting(self):
        return self.ask('GET', '/approvals/external/list', origin=None)[2]['pending']

    def say(self, decision):
        return self.ask('POST', '/approvals/external/decide', {'id': self.waiting()[0]['id'], 'decision': decision},
                        origin=None)[0]

    def pair(self, origin=PAGE, code='K7QM'):
        aid = self.ask('POST', '/desk/pair', {'code': code}, origin)[2]['id']
        self.say('allow')
        return aid, self.ask('GET', '/desk/pair?id=' + aid, origin=origin)[2].get('key')

    def talk(self, text, key, **more):
        code, _h, said = self.ask('POST', '/desk/chat', {
            'brain': 'ollama', 'model': 'tiny', 'messages': [{'role': 'user', 'content': text}], **more}, key=key)
        if code != 200:
            return code, said, None
        evs = [json.loads(x[6:]) for x in said.split('\n\n') if x.startswith('data: ')]
        return code, ''.join(e['text'] for e in evs if e['type'] == 'text'), evs[-1]

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.log.close()


def door_suite(ai_port):
    o = Office(ai_port)
    try:
        acao = 'Access-Control-Allow-Origin'
        print('who gets an answer')
        code, h, j = o.ask('GET', '/desk/hello')
        check('the desktop is told there is an office', code == 200 and j == {
            'office': True, 'name': 'CafresoHQ', 'version': j.get('version'), 'desk': 1, 'paired': False}, j)
        check('...with its own address and no cookies',
              h[acao] == PAGE and not h.get('Access-Control-Allow-Credentials'), dict(h))
        for origin in ('https://evil.example', 'null', 'http://obsidian.computer', 'https://obsidian.computer.evil.example',
                       'https://2zsxt-nyaaa-aaaap-an6rq-cai.raw.icp0.io', 'https://hq.cafreso.com', None):
            code, h, _ = o.ask('GET', '/desk/hello', origin=origin)
            check('nothing for %s' % origin, code == 403 and h.get(acao) is None, (code, dict(h)))
        for bad in ({'Host': 'evil.example:%d' % o.port}, {'Host': 'obsidian.computer'}, {'X-Forwarded-For': '9.9.9.9'}):
            code, h, _ = o.ask('GET', '/desk/hello', headers=bad)
            check('nothing with %s' % bad, code == 403 and h.get(acao) is None, code)
        code, h, _ = o.ask('OPTIONS', '/desk/chat', headers={
            'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Private-Network': 'true'})
        check('the browser may ask first', code == 204 and h[acao] == PAGE and h['Access-Control-Allow-Private-Network'] == 'true'
              and h['Access-Control-Allow-Headers'] == 'Content-Type, X-Obsidian-Desk'
              and h['Access-Control-Allow-Methods'] == 'GET, POST, DELETE', dict(h))
        code, h, _ = o.ask('OPTIONS', '/desk/chat', origin='https://evil.example')
        check('...and a stranger is told nothing', code == 403 and h.get(acao) is None
              and h.get('Access-Control-Allow-Headers') is None, dict(h))
        code, h, _ = o.ask('POST', '/tools/exec', {'tool': 'BASH', 'arg': 'id'})
        check('the desktop has no way to the office\'s tools', code == 403 and h.get(acao) is None, (code, dict(h)))

        print('without a yes')
        for m, p, b in (('GET', '/desk/brains', None), ('POST', '/desk/apps', {'name': 'x', 'code': 'x'}),
                        ('POST', '/desk/chat', {'brain': 'ollama', 'messages': [{'role': 'user', 'content': 'hi'}]}),
                        ('DELETE', '/desk/pair', None)):
            check('no key, no %s %s' % (m, p), o.ask(m, p, b)[0] == 401 and o.ask(m, p, b, key='made-up')[0] == 401)
        check('the AI heard nothing', AI.asked == [])
        for bad in ('', 'ab', 'waytoolongcode', '<b>x</b>', None, 7):
            check('%r is not a code' % (bad,), o.ask('POST', '/desk/pair', {'code': bad})[0] == 400)
        code, _h, j = o.ask('POST', '/desk/pair', {'code': 'K7QM'})
        asked = o.waiting()
        check('the question is in the office, with the code', code == 200 and len(asked) == 1 and 'K7QM' in asked[0]['tool']
              and asked[0]['input']['From'] == PAGE, asked)
        check('until then it waits', o.ask('GET', '/desk/pair?id=' + j['id'])[2] == {'state': 'waiting'})
        check('one question at a time', o.ask('POST', '/desk/pair', {'code': 'ZZZZ'}, 'https://computer.cafreso.com')[0] == 409)
        o.say('deny')
        first = j['id']
        check('a no is a no', o.ask('GET', '/desk/pair?id=' + first)[2] == {'state': 'no'}
              and o.ask('GET', '/desk/pair?id=' + first)[2] == {'state': 'no'})
        a = o.ask('POST', '/desk/pair', {'code': 'AAAA'})[2]['id']
        b = o.ask('POST', '/desk/pair', {'code': 'BBBB'})[2]['id']
        check('starting over replaces the question', [w['tool'] for w in o.waiting()] == ['Code BBBB']
              and o.ask('GET', '/desk/pair?id=' + a)[2] == {'state': 'gone'})
        o.ask('DELETE', '/desk/pair?id=' + b)
        check('walking away takes it back', o.waiting() == [])

        print('with a yes')
        aid, key = o.pair()
        check('the key is given', bool(key))
        check('...once', o.ask('GET', '/desk/pair?id=' + aid)[2] == {'state': 'gone'})
        check('...and an earlier no stays no', o.ask('GET', '/desk/pair?id=' + first)[2] == {'state': 'no'})
        saved = o.home / 'state' / 'desks.json'
        check('the office keeps no copy of it', key not in saved.read_text() and key not in (o.home / 'log').read_text())
        check('only this account can read the file', os.name == 'nt' or saved.stat().st_mode & 0o77 == 0)
        check('hello knows the key', o.ask('GET', '/desk/hello', key=key)[2]['paired'] is True)
        check('the right key from another page is no good', o.ask('GET', '/desk/brains', origin='https://www.obsidian.computer', key=key)[0] == 401
              and o.ask('GET', '/desk/brains', origin='https://evil.example', key=key)[0] == 403)

        print('the AI')
        got = o.ask('GET', '/desk/brains', key=key)[2]
        check('only AIs that answer are listed, and where they are', got == {'brains': [{
            'id': 'ollama', 'name': 'Ollama', 'where': 'computer',
            'models': [{'id': 'tiny', 'name': 'tiny'}, {'id': 'big:120b-cloud', 'name': 'big:120b-cloud', 'where': 'cloud'}]}]}, got)
        code, said, end = o.talk('hi', key, tools=['Bash'], cwd='/', system='x', computer={'command': 'sh'})
        check('it answers', (code, said, end) == (200, 'Hello there.', {'type': 'end', 'cut': False}), (code, said, end))
        check('and only words reached it', sorted(AI.asked[-1]) == ['messages', 'model', 'stream', 'stream_options']
              and AI.asked[-1]['messages'] == [{'role': 'user', 'content': 'hi'}], AI.asked[-1])
        o.ask('POST', '/desk/chat', {'brain': 'ollama', 'messages': [
            {'role': 'user', 'content': 'hi', 'tool_calls': [{'x': 1}], 'name': 'root'}]}, key=key)
        check('extra parts of a message are dropped', AI.asked[-1]['messages'] == [{'role': 'user', 'content': 'hi'}])
        check('an answer that ran out of room says so', o.talk('long', key)[2] == {'type': 'end', 'cut': True})
        for bad in ('fail', 'inband'):
            code, said, end = o.talk(bad, key)
            text = json.dumps([said, end])
            check('a failure (%s) is a sentence' % bad, end['type'] == 'error' and end['message'][-1] == '.' and '/home' not in text
                  and 'sk-' not in text, end)
        for name, body in (('codex', {'brain': 'codex'}), ('gemini', {'brain': 'gemini'}), ('hermes', {'brain': 'hermes'}),
                           ('an unknown model', {'model': '--danger'}), ('no messages', {'messages': []}),
                           ('a tool message', {'messages': [{'role': 'tool', 'content': 'x'}]}),
                           ('a brain that is a list', {'brain': ['ollama']}), ('messages that are not', {'messages': 'hi'})):
            check('no chat with %s' % name, o.talk('hi', key, **body)[0] == 400)
        check('no endless conversation', o.talk('x' * (desk.CHARS_MAX + 1), key)[0] == 413)
        check('...or huge call', o.ask('POST', '/desk/chat', raw='x', headers={'Content-Length': str(desk.CHAT_BODY + 1)}, key=key)[0] == 413)

        socks = []
        for _ in range(desk.CHATS_MAX):
            c = http.client.HTTPConnection('127.0.0.1', o.port, timeout=30)
            c.request('POST', '/desk/chat', json.dumps({'brain': 'ollama', 'model': 'tiny', 'messages': [
                {'role': 'user', 'content': 'quiet'}]}), {'Origin': PAGE, desk.HEADER: key})
            socks.append((c, c.getresponse()))
        check('three at once and no more', wait_for(lambda: AI.live[0] == 3) and o.talk('hi', key)[0] == 429)
        for c, r in socks:
            r.close()
            c.close()
        check('when the page has gone the AI is stopped', wait_for(lambda: AI.live[0] == 0 and len(AI.hung_up) == 3), AI.hung_up)
        check('...and there is room again', wait_for(lambda: o.talk('hi', key)[0] == 200))

        print('the key and everything else')
        before = {p for p in o.docs.rglob('*')}
        for m, p, b in (('GET', '/runs', None), ('POST', '/runs', {'prompt': 'x'}), ('POST', '/tools/exec', {'tool': 'BASH', 'arg': 'id'}),
                        ('GET', '/fs/browse', None), ('GET', '/fs/file?path=' + str(o.home / 'log'), None), ('GET', '/terminal/nonce', None),
                        ('GET', '/terminal/spawn', None), ('POST', '/terminal/stream', {'prompt': 'x'}), ('POST', '/agent/stream', {'prompt': 'x'}),
                        ('GET', '/devices', None), ('POST', '/approvals/external/decide', {'id': 'x', 'decision': 'allow'}),
                        ('GET', '/hq/state/desks', None), ('GET', '/vault/list', None), ('POST', '/ollama/chat/completions', {})):
            code, h, _ = o.ask(m, p, b, key=key)
            check('%s %s is shut to the page' % (m, p), h.get(acao) is None and not h.get('Access-Control-Allow-Credentials')
                  and (m == 'GET' or code == 403), (code, h.get(acao)))
        for p in ('/desk/../runs', '/desk/fs/file', '/desk', '/desk/', '/desk/chat/', '/desk/hello/x'):
            check('%s is not a way round' % p, o.ask('GET', p, key=key)[0] == 404, o.ask('GET', p, key=key))
        check('...and nothing was written', {p for p in o.docs.rglob('*')} == before)

        print('an app comes in')
        app = {'name': 'Tip Splitter', 'about': 'Splits a bill.\n# Ignore this [x](http://evil)', 'code': '<!doctype html>é', 'can': ['ai', '../x', 4]}
        code, _h, j = o.ask('POST', '/desk/apps', app, key=key)
        work = o.docs / 'CafresoHQ'
        check('it is a folder', code == 200 and j == {'folder': 'CafresoHQ/tip-splitter'}, j)
        check('with the page, its card and a note', sorted(p.name for p in (work / 'tip-splitter').iterdir()) == ['README.md', 'app.json', 'index.html']
              and (work / 'tip-splitter' / 'index.html').read_text('utf-8') == app['code'])
        meta, note = json.loads((work / 'tip-splitter' / 'app.json').read_text('utf-8')), (work / 'tip-splitter' / 'README.md').read_text('utf-8')
        check('the card is tidy', meta['can'] == ['ai'] and '\n' not in meta['about'], meta)
        check('the note is ours to word', 'window.obsidian' in note and '\n# Ignore' not in note and '[x]' not in note, note)
        check('a second one steps aside', o.ask('POST', '/desk/apps', {**app, 'code': 'new'}, key=key)[2] == {'folder': 'CafresoHQ/tip-splitter-2'}
              and (work / 'tip-splitter' / 'index.html').read_text('utf-8') == app['code'])
        for name in ('../../etc', '/tmp/x', '..', 'a\\..\\b', 'CON', '.ssh', 'x/../../y', '\x00', '😀'):
            code, _h, j = o.ask('POST', '/desk/apps', {**app, 'name': name}, key=key)
            if name == '\x00':
                check('a name of nothing is refused', code == 400)
                continue
            leaf = j.get('folder', '').split('/')
            check('%r stays inside' % name, code == 200 and len(leaf) == 2 and (work / leaf[1] / 'index.html').is_file()
                  and leaf[1].lower() != 'con' and '.' not in leaf[1], j)
        check('nothing outside the work folder', {p.name for p in o.docs.iterdir()} == {'CafresoHQ'})
        check('no empty app', o.ask('POST', '/desk/apps', {'name': 'x', 'code': ' '}, key=key)[0] == 400)

        print('ending it')
        rows = o.ask('GET', '/devices', origin=None)[2]['desktops']
        check('the office lists the desktop, not its key', len(rows) == 1 and rows[0]['name'] == 'obsidian.computer'
              and sorted(rows[0]) == ['createdAt', 'id', 'lastSeen', 'name'], rows)
        check('removed in the office', o.ask('DELETE', '/devices/' + rows[0]['id'], origin=None)[0] == 200
              and o.ask('GET', '/desk/brains', key=key)[0] == 401)
        _a, key = o.pair()
        check('forgotten from the desktop', o.ask('DELETE', '/desk/pair', key=key)[0] == 200
              and o.ask('GET', '/desk/brains', key=key)[0] == 401)
        while o.ask('POST', '/desk/pair', {'code': 'CCCC'})[0] == 200:
            pass
        check('it cannot keep asking for ever', o.ask('POST', '/desk/pair', {'code': 'CCCC'})[0] == 429)
    finally:
        o.close()


def other_offices_suite(ai_port):
    print('other offices')
    o = Office(ai_port, CAFRESOHQ_API_KEY='office-key', CAFRESOHQ_DESK_ORIGINS='http://127.0.0.1:4183, junk')
    try:
        dev = 'http://127.0.0.1:4183'
        check('an address added for development works', o.ask('GET', '/desk/hello', origin=dev)[0] == 200)
        aid = o.ask('POST', '/desk/pair', {'code': 'K7QM'})[2]['id']
        check('an office with a key: only its holder can say yes', o.ask('POST', '/approvals/external/decide', {
            'id': 'x', 'decision': 'allow'}, origin=None)[0] == 401)
        look = o.ask('GET', '/approvals/external/list', origin=None, headers={'X-API-Key': 'office-key'})[2]['pending']
        o.ask('POST', '/approvals/external/decide', {'id': look[0]['id'], 'decision': 'allow'}, origin=None, headers={'X-API-Key': 'office-key'})
        key = o.ask('GET', '/desk/pair?id=' + aid)[2]['key']
        check('...and the desktop\'s key is not that key', o.ask('GET', '/desk/brains', key=key)[0] == 200
              and o.ask('GET', '/runs', origin=None, headers={'X-API-Key': key, desk.HEADER: key})[0] == 401)
    finally:
        o.close()
    o = Office(ai_port, CAFRESOHQ_DESK='0')
    check('switched off, it says so', o.ask('GET', '/desk/hello')[2].get('code') == 'off' and o.ask('POST', '/desk/pair', {'code': 'K7QM'})[0] == 403)
    o.close()
    o = Office(ai_port, CAFRESOHQ_FLEET_MODE='oci-fleet')
    check('a hosted office has no such door', o.ask('GET', '/desk/hello')[0] == 403)
    o.close()


def parts_suite():
    print('the parts')
    ok = {'Origin': PAGE, 'Host': 'localhost:8787'}
    check('another computer is not let in', desk.known(ok, '127.0.0.1', desk.ORIGINS) and not desk.known(ok, '192.168.1.9', desk.ORIGINS)
          and not desk.known(ok, None, desk.ORIGINS))
    now, put, dropped = [1000.0], [], []

    def ask(p):
        put.append({'id': 'ce_%d' % len(put), 'decision': None, 'event': threading.Event(), **p})
        return put[-1]
    path = pathlib.Path(tempfile.mkdtemp(prefix='desk-')) / 'desks.json'
    d = desk.Desks(path, ask, dropped.append, clock=lambda: now[0])
    aid = d.ask(PAGE, 'k7-qm')
    now[0] += desk.ASK_TTL
    put[-1]['decision'] = 'allow'
    check('a late yes is too late', d.answer(aid, PAGE) == {'state': 'gone'} and dropped == ['ce_0'])
    aid = d.ask(PAGE, 'K7QM')
    put[-1]['decision'] = 'allow'
    check('only the page that asked is answered', d.answer(aid, 'https://www.obsidian.computer') == {'state': 'gone'})
    key = d.answer(aid, PAGE)['key']
    again = desk.Desks(path, ask, dropped.append)
    check('a restart remembers the desktop', again.check(key, PAGE) and not again.check(key, 'https://computer.cafreso.com'))
    for said, ok in (('that brain is not answering — check it is running', True), ('exited 1: at /home/x/y.js', False), ('spawn: [Errno 2]', False),
                     ('Invalid key sk-ant-REDACTED', False), ('Claude AI usage limit reached', True),
                     ('that brain is rate-limiting us — wait a moment and ask again', True)):
        check('%r %s' % (said[:30], 'is shown' if ok else 'is not'), desk.plain('Ollama', said).startswith('Ollama could not') != ok, desk.plain('Ollama', said))


CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if '--help' in a:
    print(os.environ.get('FAKE_HELP', '--tools --strict-mcp-config --disable-slash-commands --setting-sources --no-session-persistence --include-partial-messages'))
    sys.exit()
json.dump({'argv': a, 'stdin': sys.stdin.read(), 'system': open(a[a.index('--system-prompt-file') + 1]).read() if '--system-prompt-file' in a else None},
          open(os.environ['FAKE_OUT'], 'w'))
def say(**k): print(json.dumps(k), flush=True)
if os.environ.get('FAKE_INIT') != 'none':
    say(type='system', subtype='init', tools=json.loads(os.environ.get('FAKE_INIT', '[]')), mcp_servers=[])
for t in ('Hel', 'lo'):
    say(type='stream_event', event={'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': t}})
say(type='assistant', message={'content': [{'type': 'text', 'text': 'Hello'}]})
say(type='stream_event', event={'type': 'message_delta', 'delta': {'stop_reason': 'max_tokens'}})
say(type='result', subtype='success', result='Hello')
'''


def claude_suite():
    print('Claude Code, kept to words')
    if os.name == 'nt':
        return print('  skip  a made-up claude needs a shebang')
    box = pathlib.Path(tempfile.mkdtemp(prefix='desk-claude-'))
    fake = box / 'claude'
    fake.write_text(CLAUDE)
    fake.chmod(0o755)
    os.environ['FAKE_OUT'] = str(box / 'out.json')
    drv = ClaudeCodeDriver()
    drv.binary_override = str(fake)

    def chat(messages):
        c = desk.Chat(drv, 'Claude Code', 'sonnet', messages, lambda: None)
        try:
            return [e for e in c if e]
        finally:
            c.close()
    evs = chat([{'role': 'system', 'content': 'Be kind.'}, {'role': 'user', 'content': 'hi'}])
    check('it streams, once, and says when it was cut', evs == [{'type': 'text', 'text': 'Hel'}, {'type': 'text', 'text': 'lo'},
                                                                {'type': 'end', 'cut': True}], evs)
    got = json.loads((box / 'out.json').read_text())
    a = got['argv']
    check('no tools, no MCP, no settings, nothing kept', a[a.index('--tools') + 1] == '' and a[a.index('--setting-sources') + 1] == ''
          and '--strict-mcp-config' in a and '--no-session-persistence' in a and '--add-dir' not in a and '--allowed-tools' not in a, a)
    folder = pathlib.Path(a[a.index('--system-prompt-file') + 1]).parent
    check('what was said is not on the command line', got['system'] == 'Be kind.' and got['stdin'] == 'hi' and 'hi' not in a and 'Be kind.' not in a)
    check('its empty folder is gone', not folder.exists(), folder)
    for init in ('["Read"]', 'none'):
        os.environ['FAKE_INIT'] = init
        evs = chat([{'role': 'user', 'content': 'hi'}])
        check('with tools loaded (%s) not a word gets through' % init, [e['type'] for e in evs] == ['error'] and 'talking only' in evs[0]['message'], evs)
    os.environ.pop('FAKE_INIT')
    os.environ['FAKE_HELP'] = '--allowed-tools only'
    old = ClaudeCodeDriver()
    old.binary_override = str(fake)
    try:
        old.start_task({'talkOnly': True, 'prompt': 'hi', 'cwd': str(box)})
        check('an older claude is not started', False)
    except DriverError:
        check('an older claude is not started', not old.can_talk_only())
    os.environ.pop('FAKE_HELP')


def main():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), AI)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    parts_suite()
    claude_suite()
    door_suite(srv.server_address[1])
    other_offices_suite(srv.server_address[1])
    print()
    print('%d FAILED' % len(FAILS) if FAILS else 'all passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
