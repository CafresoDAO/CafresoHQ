"""Stand-in AIs for the brains tests: real HTTP servers on this machine that
speak the same protocol as LM Studio, Ollama and OpenRouter, each with one way
of behaving. Used by scripts/test_*ai*.py; not a test by itself.

    s = StandIn('healthy', native='lmstudio').start()
    s.url            'http://127.0.0.1:<port>/v1'
    s.mode = 'dies'  change how it behaves while it runs
    s.stop(); s.start()      gone, then back on the same port

Modes:
    healthy     answers, asks for a tool properly, and uses the result
    mute        lists what it has, fails every question
    slow        healthy, a few words a second
    stuck       starts an answer and never finishes it
    dies        hangs up half-way through an answer
    text_tools  answers, but writes its tool request out as plain words
    no_tools    answers, and refuses any request that offers a tool
    ignores     asks for the tool, then ignores what came back
    thinks      spends the whole answer thinking
    empty       is there, with nothing to run
"""
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request


class StandIn(object):
    def __init__(self, mode='healthy', models=('qwen3-8b-tools',), key='', native='', prefix='/v1', gap=0.012,
                 prices=None, holds=8192):
        self.mode, self.models, self.key, self.native, self.prefix = mode, list(models), key, native, prefix
        self.gap, self.prices, self.holds = gap, prices or {}, holds
        self.loaded = list(models)
        self.seen = []              # (method, path) of everything asked
        self.keys_seen = set()      # every Authorization header received
        self.questions = 0          # chat requests
        self.port = 0
        self.server = None

    @property
    def url(self):
        return 'http://127.0.0.1:%d%s' % (self.port, self.prefix)

    @property
    def root(self):
        return 'http://127.0.0.1:%d' % self.port

    def start(self):
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def log_message(self, *_):
                pass

            def _json(self, status, doc):
                data = json.dumps(doc).encode()
                self.send_response(status)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _key_ok(self):
                got = self.headers.get('authorization') or ''
                if got:
                    me.keys_seen.add(got)
                if me.key and got != 'Bearer ' + me.key:
                    # The worst kind of upstream: it quotes the request it refused.
                    self._json(401, {'error': {'message': 'No auth credentials found', 'you_sent': {'authorization': got}}})
                    return False
                return True

            def do_GET(self):
                me.seen.append(('GET', self.path))
                p = self.path.split('?')[0]
                if p == '/api/v0/models' and me.native == 'lmstudio':
                    return self._json(200, {'data': [{'id': m, 'type': 'llm', 'state': 'loaded' if m in me.loaded else 'not-loaded',
                                                      'loaded_context_length': me.holds, 'max_context_length': me.holds * 4}
                                                     for m in me.models if me.mode != 'empty']})
                if p == '/api/ps' and me.native == 'ollama':
                    return self._json(200, {'models': [{'name': m, 'context_length': me.holds} for m in me.loaded if me.mode != 'empty']})
                if p == me.prefix + '/key':
                    return self._key_ok() and self._json(200, {'data': {'label': 'stand-in', 'is_free_tier': False}})
                if p == me.prefix + '/models':
                    if not self._key_ok():
                        return None
                    rows = []
                    for m in ([] if me.mode == 'empty' else me.models):
                        row = {'id': m, 'object': 'model', 'context_length': me.holds}
                        if m in me.prices:
                            row['pricing'] = {'prompt': str(me.prices[m][0]), 'completion': str(me.prices[m][1])}
                        rows.append(row)
                    return self._json(200, {'object': 'list', 'data': rows})
                return self._json(404, {'error': 'not found'})

            def do_POST(self):
                me.seen.append(('POST', self.path))
                n = int(self.headers.get('content-length') or 0)
                body = json.loads(self.rfile.read(n) or b'{}')
                if not self._key_ok():
                    return None
                if self.path.split('?')[0] != me.prefix + '/chat/completions':
                    return self._json(404, {'error': 'not found'})
                me.questions += 1
                mode = me.mode
                if mode == 'mute':
                    return self._json(500, {'error': {'message': 'The model has crashed without additional information.'}})
                tools = body.get('tools')
                results = [m for m in body.get('messages', []) if m.get('role') == 'tool']
                if tools and mode == 'no_tools':
                    return self._json(400, {'error': {'message': '%s does not support tools' % body.get('model')}})
                self.send_response(200)
                self.send_header('content-type', 'text/event-stream')
                self.end_headers()

                def send(delta, finish=None, usage=None):
                    doc = {'id': 'c', 'object': 'chat.completion.chunk', 'model': body.get('model'),
                           'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
                    if usage:
                        doc['usage'] = usage
                    self.wfile.write(('data: %s\n\n' % json.dumps(doc)).encode())
                    self.wfile.flush()

                def finish(reason, tokens):
                    send({}, reason, {'prompt_tokens': 30, 'completion_tokens': tokens, 'total_tokens': 30 + tokens})
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()

                try:
                    gap = 0.2 if mode == 'slow' else me.gap
                    if mode == 'thinks':
                        for w in ('The', ' user', ' wants', ' numbers', '.'):
                            send({'reasoning_content': w})
                            time.sleep(gap)
                        return finish('length', 5)
                    if tools and not results and mode not in ('text_tools',):
                        word = 'kettle'
                        for cand in ('kettle', 'lantern', 'harbour', 'orchard'):
                            if cand in json.dumps(body.get('messages')):
                                word = cand
                        args = json.dumps({'word': word})
                        send({'role': 'assistant', 'content': None, 'tool_calls': [
                            {'index': 0, 'id': 'call_standin', 'type': 'function', 'function': {'name': 'office_lookup', 'arguments': args[:6]}}]})
                        time.sleep(gap)
                        send({'tool_calls': [{'index': 0, 'function': {'arguments': args[6:]}}]})
                        return finish('tool_calls', 12)
                    if tools and mode == 'text_tools':
                        words = ['<tool_call>', '{"name": "office_lookup", ', '"arguments": {"word": "kettle"}}', '</tool_call>']
                    elif results and mode == 'ignores':
                        words = ['I ', 'looked ', 'it ', 'up ', 'for ', 'you.']
                    elif results:
                        number = json.loads(results[-1].get('content') or '{}').get('number')
                        words = ['The ', 'number ', 'filed ', 'under ', 'that ', 'word ', 'is ', '%s' % number, '.']
                    else:
                        words = ['%d ' % i for i in range(1, 21)]
                    for i, w in enumerate(words):
                        send({'content': w} if i else {'role': 'assistant', 'content': w})
                        time.sleep(gap)
                        if mode == 'stuck' and i == 1:
                            time.sleep(600)
                        if mode == 'dies' and i == 4:
                            # Gone without a goodbye, like an app that ran out of memory.
                            self.connection.shutdown(socket.SHUT_RDWR)
                            return None
                    return finish('stop', len(words))
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return None

        class Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(('127.0.0.1', self.port), H)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        return self


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def clean_env(**extra):
    """The environment for an office under test: nobody's real keys or sign-ins."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('CLAUDE', 'ANTHROPIC', 'OPENAI', 'OPENROUTER', 'GEMINI', 'GOOGLE', 'GROQ', 'LMSTUDIO', 'CAFRESO', 'CODEX', 'HERMES'))
           and k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')}
    env['NO_PROXY'] = env['no_proxy'] = '127.0.0.1,localhost'
    env.update({k: str(v) for k, v in extra.items()})
    return env


# A real office: serve.py from `root`, with its own home, keys and state under `tmp`.
class Office(object):
    def __init__(self, root, tmp, **env):
        self.root, self.tmp, self.port = root, tmp, free_port()
        self.base = 'http://127.0.0.1:%d' % self.port
        self.env = clean_env(HOME=tmp / 'home', HERMES_HOME=tmp / 'hermes', CAFRESOHQ_HQ_STATE_DIR=tmp / 'state',
                             PORT=self.port, **env)
        self.log = open(str(tmp / 'office.log'), 'ab')
        self.proc = None

    def start(self):
        (self.tmp / 'home').mkdir(exist_ok=True)
        self.proc = subprocess.Popen([sys.executable, 'serve.py'], cwd=str(self.root), env=self.env, stdout=self.log, stderr=self.log)
        for _ in range(100):
            try:
                self.get('/cos/about')
                return self
            except Exception:
                time.sleep(0.2)
        raise RuntimeError('the office did not start: ' + (self.tmp / 'office.log').read_text()[-1500:])

    def stop(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None

    def call(self, method, path, body=None, timeout=120):
        req = urllib.request.Request(self.base + path, method=method, headers={'content-type': 'application/json'},
                                     data=json.dumps(body).encode() if body is not None else None)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def get(self, path):
        return self.call('GET', path)[1]

    def post(self, path, body=None):
        return self.call('POST', path, body or {})[1]

    def brain(self, bid):
        d = self.get('/cos/brains')
        return next(b for b in d['brains'] + d['more'] if b['id'] == bid)

    def wait(self, what, fn, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            got = fn()
            if got:
                return got
            time.sleep(0.25)
        return None

    def events(self, kind='brain.'):
        return self.get('/cos/events/recent?limit=2000&kinds=' + kind)['events']
