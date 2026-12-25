#!/usr/bin/env python3
"""An AI connects in one click, on a computer with nothing on it.

Stand-ins for OpenRouter, Ollama and the makers' installers; the real
serve.py, the real page, a scratch HOME. Pinned:
  * OpenRouter: PKCE is honoured, the key lands in Hermes's .env and never in
    the page, a callback without the one-time state changes nothing, a phone
    or a stranger's site cannot start one;
  * Ollama: the download is sized for the computer, reports progress, stops;
  * Claude Code and Codex install with no npm, by their makers' scripts;
  * in a browser: one press on each path ends with Home ready for a first job.

Run: python3 scripts/test_an_ai_connects_in_one_click.py
"""
import base64
import hashlib
import http.server
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import connect_routes as C  # noqa: E402

KEY = 'sk-or-v1-standin0123456789'
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)[:400]) if not cond else ''))
    if not cond:
        FAILS.append(name)


class Fake(http.server.BaseHTTPRequestHandler):
    """OpenRouter and Ollama on one port."""
    challenges, models, pull_s, exchanged = {}, [], 1.0, []

    def log_message(self, *a):
        pass

    def _json(self, code, body):
        out = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == '/auth':
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            Fake.challenges['code-1'] = q['code_challenge']
            self.send_response(302)
            self.send_header('Location', q['callback_url'] + '?' + urllib.parse.urlencode({'code': 'code-1', 'state': q['state']}))
            self.end_headers()
        elif u.path.endswith('/v1/models'):
            self._json(200, {'data': [{'id': m} for m in Fake.models]})
        else:
            self._json(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        if self.path == '/api/v1/auth/keys':
            got = base64.urlsafe_b64encode(hashlib.sha256(body['code_verifier'].encode()).digest()).rstrip(b'=').decode()
            ok = Fake.challenges.pop(body['code'], None) == got
            Fake.exchanged.append(ok)
            return self._json(200 if ok else 403, {'key': KEY} if ok else {'error': 'bad'})
        if self.path == '/api/pull':
            self.send_response(200)
            self.end_headers()
            try:
                for i in range(1, 11):
                    self.wfile.write(json.dumps({'status': 'pulling', 'digest': 'a', 'total': 100, 'completed': i * 10}).encode() + b'\n')
                    self.wfile.flush()
                    time.sleep(Fake.pull_s / 10)
                Fake.models.append(body['model'])
                self.wfile.write(b'{"status":"success"}\n')
            except OSError:
                pass
            return None
        if self.path.endswith('/chat/completions'):
            if self.path.startswith('/api/') and self.headers.get('Authorization') != 'Bearer ' + KEY:
                return self._json(401, {})
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"ready"}}]}\n\ndata: [DONE]\n\n')
            return None
        return self._json(404, {})


# The makers' scripts, standing in behind a fake `curl`: each writes a CLI to
# ~/.local/bin that can be signed in to.
FAKE_CURL = r'''#!/bin/bash
echo "$@" >> "$HOME/curl.log"
case "$*" in
  *claude.ai/install.sh) n=claude; v="2.0.0 (Claude Code)";;
  *chatgpt.com/codex/install.sh) n=codex; v="codex-cli 1.0.0";;
  *) exit 22;;
esac
cat <<EOF
mkdir -p "\$HOME/.local/bin"
cat > "\$HOME/.local/bin/$n" <<'CLI'
#!/bin/bash
case "\$1 \$2" in
  "auth status") [ -f "\$HOME/.claude/.credentials.json" ] && echo '{"loggedIn": true}' || echo '{"loggedIn": false}'; exit 0;;
  "auth login") echo "Open https://claude.ai/oauth/authorize?state=abc"; sleep 2; mkdir -p "\$HOME/.claude"; echo '{}' > "\$HOME/.claude/.credentials.json"; exit 0;;
  "login status") echo "Not logged in"; exit 1;;
  "--version ") echo "$v"; exit 0;;
esac
echo '{"type":"assistant","message":{"content":[{"type":"text","text":"ready"}]}}'
echo '{"type":"result","subtype":"success","is_error":false,"result":"ready"}'
CLI
chmod +x "\$HOME/.local/bin/$n"
EOF
'''


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Office:
    def __init__(self, fake, ollama):
        self.tmp = Path(tempfile.mkdtemp(prefix='hq-connect-'))
        self.home = self.tmp / 'home'
        bin_ = self.tmp / 'bin'
        self.home.mkdir()
        bin_.mkdir()
        (bin_ / 'curl').write_text(FAKE_CURL)
        (bin_ / 'curl').chmod(0o755)
        self.port = free_port()
        self.base = f'http://localhost:{self.port}'
        self.proc = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={
            **{k: os.environ[k] for k in ('SYSTEMROOT',) if k in os.environ},      # Windows starts nothing without it
            'HOME': str(self.home), 'USERPROFILE': str(self.home), 'PATH': f'{bin_}:/usr/bin:/bin', 'PORT': str(self.port),
            'CAFRESOHQ_HQ_STATE_DIR': str(self.tmp / 'state'), 'HERMES_HOME': str(self.home / '.hermes'),
            'HERMES_API_PORT': str(free_port()), 'CAFRESOHQ_OPENROUTER_URL': fake,
            'CAFRESOHQ_OLLAMA_URL': (fake if ollama else 'http://127.0.0.1:9') + '/v1',
            'CAFRESOHQ_LMSTUDIO_URL': 'http://127.0.0.1:9/v1'})
        for _ in range(100):
            try:
                urllib.request.urlopen(self.base + '/health', timeout=1)
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError('the office did not start')

    def call(self, path, body=None, headers=None):
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def until(self, path, want, secs=30):
        end = time.time() + secs
        while time.time() < end:
            j = json.loads(self.call(path)[1])
            if want(j):
                return j
            time.sleep(0.2)
        return j

    def env(self):
        f = self.home / '.hermes' / '.env'
        return f.read_text() if f.exists() else ''

    def close(self):
        self.proc.terminate()
        self.proc.wait(timeout=10)
        shutil.rmtree(self.tmp, ignore_errors=True)


def routes(fake):
    o = Office(fake, True)
    try:
        status = lambda: json.loads(o.call('/agents/connect/openrouter')[1])  # noqa: E731
        check('the office knows the browser is on its own computer', status()['here'])
        check('...and that a phone is not', not json.loads(
            o.call('/agents/connect/openrouter', headers={'Host': '10.0.0.5:8787'})[1])['here'])
        check('a phone cannot start one', o.call('/agents/connect/openrouter', {}, {'Host': '10.0.0.5:8787'})[0] == 409)
        check("a stranger's site cannot start one",
              o.call('/agents/connect/openrouter', {}, {'Origin': 'https://evil.example'})[0] == 403)
        url = json.loads(o.call('/agents/connect/openrouter', {})[1])['url']
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        check('it comes back to this office', q['callback_url'] == [f'http://localhost:{o.port}{C.CALLBACK_PATH}'], q)
        check('the secret half stays home', 'verifier' not in url and q['code_challenge_method'] == ['S256'])
        for bad in ('?code=x&state=guess', '?code=x', '?state=' + q['state'][0], ''):
            code, html = o.call(C.CALLBACK_PATH + bad)
            check(f'a callback like {bad[:14] or "nothing"!r} changes nothing',
                  code == 400 and status()['status'] == 'waiting' and not Fake.exchanged, (code, status()))
        check('what the callback was sent is never printed back', '<script' not in o.call(
            C.CALLBACK_PATH + '?code=%3Cscript%3E&state=%3Cscript%3E')[1])
        with urllib.request.urlopen(url, timeout=30) as r:
            html = r.read().decode()
        check('the real way back connects', status()['status'] == 'done' and 'OpenRouter is connected' in html, status())
        check('the key is in the .env', 'OPENROUTER_API_KEY=' + KEY in o.env())
        check('...and in nothing the page was sent', KEY not in html and KEY not in o.call('/agents/connect/openrouter')[1])
        check('the .env is readable by its owner only', (o.home / '.hermes' / '.env').stat().st_mode & 0o077 == 0)
        check('the same way back does not work twice', o.call(
            C.CALLBACK_PATH + f"?code=code-1&state={q['state'][0]}")[0] == 400)

        m = json.loads(o.call('/agents/connect/model')[1])
        check('a model is offered, with its size', m['pick']['model'] in C.MODELS and m['pick']['bytes'] > 1e9, m)
        check('only the models on the list can be asked for', o.call('/agents/connect/model', {'model': '../x'})[0] == 400)
        Fake.pull_s = 6
        o.call('/agents/connect/model', {'model': m['pick']['model']})
        check('the download says it is running', o.until('/agents/connect/model', lambda j: j['job'])['job']['status'] == 'running')
        o.call('/agents/connect/model/cancel', {})
        check('Stop stops it', json.loads(o.call('/agents/connect/model')[1])['job']['status'] == 'cancelled')
        time.sleep(1.5)
        check('...and nothing arrives later', not Fake.models)
        Fake.pull_s = 0.5
        o.call('/agents/connect/model', {'model': m['pick']['model']})
        j = o.until('/agents/connect/model', lambda j: j['job']['status'] != 'running')['job']
        check('a finished download says so', j['status'] == 'done' and j['percent'] == 100, j)

        for agent in ('claude-code', 'codex'):
            o.call('/agents/install', {'agent': agent})
            j = o.until('/agents/install/status?agent=' + agent, lambda j: j['status'] != 'running')
            check(f'{agent} installs with no npm', j['status'] == 'done' and j['installed'] and not j.get('probeError'), j)
        check('...by its maker\'s own script, over https', (o.home / 'curl.log').read_text().split('\n')[:2] == [
            '-fsSL https://claude.ai/install.sh', '-fsSL https://chatgpt.com/codex/install.sh'])
    finally:
        o.close()


def rules():
    check('16 GB gets the larger model, 8 GB the small one',
          C.best_model(16) == 'llama3.1:8b' and C.best_model(8) == 'llama3.2:3b' and C.best_model(0) == 'llama3.2:3b')
    check('this computer says how much memory it has', C.memory_gb() > 1, C.memory_gb())
    check('Windows uses the makers\' PowerShell scripts',
          'https://claude.ai/install.ps1' in C.native_install_cmd('claude-code', 'win32')[-1])
    check('nothing else can be installed this way', C.native_install_cmd('gemini') is None)
    cut = subprocess.run(['/bin/sh', '-c', C.native_install_cmd('codex', 'linux')[2].replace(
        'curl -fsSL https://chatgpt.com/codex/install.sh', '{ echo "touch /nonexistent/x"; exit 18; }')], capture_output=True)
    check('a download cut short runs nothing and fails', cut.returncode == 18 and not cut.stderr, cut)
    docker = (ROOT / 'docker' / 'Dockerfile').read_text()
    check('the hosted image carries the module', 'COPY connect_routes.py' in docker)


def browser(fake):
    spec = importlib.util.spec_from_file_location('signin_suite', ROOT / 'scripts' / 'test_a_coworker_signs_in_with_the_subscription_you_already_pay_for.py')
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    H = S.H
    if H.find_chrome() is None or not (ROOT / 'dist-ui' / 'manifest.json').exists():
        print('  SKIPPED — no headless browser, or the UI is not built')
        return

    def press(ws, text):
        H.wait_for(ws, "[...document.querySelectorAll('.connect-ai button')].some(b => b.offsetParent && !b.disabled && ((b.getAttribute('aria-label') || '') + ' ' + b.textContent).includes(%s))" % json.dumps(text), 25, f'the "{text}" button')
        H.evaluate(ws, "(() => { [...document.querySelectorAll('.connect-ai button')].find(b => b.offsetParent && !b.disabled && ((b.getAttribute('aria-label') || '') + ' ' + b.textContent).includes(%s)).click(); return 1; })()" % json.dumps(text))

    def walk(name, steps, ollama, secs=70):
        Fake.models.clear()
        Fake.pull_s = 3
        o = Office(fake, ollama)
        proc = ws = None
        try:
            # The suite's opener steps out of the welcome; this one stays in it.
            real, H.press_escape = H.press_escape, lambda _ws: None
            try:
                proc, ws = S.open_office(o.base)
            finally:
                H.press_escape = real
            H.wait_for(ws, "!!document.querySelector('.connect-ai')", 30, 'the connect step')
            for s in steps:
                press(ws, s)
            # Home puts the step away and has an AI, and its model, picked for the first job.
            door = "!document.querySelector('.connect-ai') && !!document.querySelector('.hm-box') && !document.querySelector('.hm-pick.warn')"
            again = "(([...document.querySelectorAll('.connect-ai a')].find(a => a.textContent.includes('Open it again')) || {}).href) || ''"
            if name == 'Start free':
                # A headless browser may refuse the new window, since this press is not a person's.
                # The page keeps a link to the same sign-in for exactly that case: follow it.
                try:
                    H.wait_for(ws, door, 10, 'Home ready for a first job')
                except Exception:  # noqa: BLE001
                    link = H.evaluate(ws, again)
                    if link:
                        print('  note  the new window did not open; followed "Open it again"')
                        urllib.request.urlopen(link, timeout=20).read()
            H.wait_for(ws, door, secs, 'Home ready for a first job')
            check(f'{name}: ends with Home ready for a first job', True)
            kept = H.evaluate(ws, 'JSON.stringify(localStorage)')
            check(f'{name}: no key in the browser', KEY not in kept)
        except Exception as e:  # noqa: BLE001
            said = H.evaluate(ws, "(document.querySelector('.connect-ai')||{}).innerText||''") if ws else ''
            check(f'{name}: ends with Home ready for a first job', False, f'{e} · {said}')
        finally:
            if proc:
                proc.kill()
            o.close()

    walk('Start free', ['Connect with OpenRouter'], False)
    walk('Claude plan', ['Use my Claude', 'Set up Claude Code'], False)
    walk('This computer', ['Download'], True)


def main():
    print('an AI connects in one click')
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake = f'http://127.0.0.1:{srv.server_address[1]}'
    rules()
    routes(fake)
    browser(fake)
    print()
    print(f'{len(FAILS)} FAILED — ' + ', '.join(FAILS) if FAILS else 'all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
