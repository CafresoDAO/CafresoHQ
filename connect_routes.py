"""Connect an AI in one click — the parts the office can do for the boss.

First run used to send people away with homework: make an API key and paste
it, install a program that needs Node, find a model to download. Each is a
place to give up. This module does them from the button instead:

  OpenRouter   its own sign-in page, opened from the office (OAuth with PKCE,
               https://openrouter.ai/docs/guides/overview/auth/oauth). The key
               it issues goes server to server and into Hermes's .env (0600);
               it never passes through the page or the address bar.
  Ollama       a model sized for this computer, downloaded by the running
               Ollama, with progress.
  CLIs         Anthropic's and OpenAI's own installers, for a computer with no
               Node. Unmodified, from their own addresses, and only on a click.

serve.py owns the HTTP; nothing here touches a request object.
"""
import base64
import hashlib
import html
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# ── OpenRouter sign-in ──────────────────────────────────────────────────────
OPENROUTER = 'https://openrouter.ai'
CALLBACK_PATH = '/connect/openrouter/callback'
CODE_TTL_S = 600                       # OpenRouter's codes last ten minutes
_signin = {}                           # the one sign-in in flight
_signin_lock = threading.Lock()


def _openrouter_base():
    return (os.environ.get('CAFRESOHQ_OPENROUTER_URL', '').strip() or OPENROUTER).rstrip('/')


def is_this_computer(host_header):
    """OpenRouter sends the browser back to `localhost`, so this only works
    when the browser is on the computer the office runs on."""
    host = str(host_header or '').strip().lower()
    host = host[:host.index(']') + 1] if host.startswith('[') and ']' in host else host.split(':')[0]
    return host in ('localhost', '127.0.0.1', '[::1]')


def openrouter_start(port):
    """Begin a sign-in. → the page to open."""
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    with _signin_lock:
        _signin.clear()
        _signin.update(status='waiting', state=state, verifier=verifier, started=time.time(), error='')
    return _openrouter_base() + '/auth?' + urllib.parse.urlencode({
        'callback_url': f'http://localhost:{int(port)}{CALLBACK_PATH}',
        'code_challenge': challenge, 'code_challenge_method': 'S256',
        'state': state, 'key_label': 'CafresoHQ'})


def openrouter_status():
    """{status: none|waiting|saving|done|error, error}. Never the key."""
    with _signin_lock:
        if _signin.get('status') == 'waiting' and time.time() - _signin['started'] > CODE_TTL_S:
            _signin.update(status='error', error='That sign-in ran out of time. Start it again.', state='', verifier='')
        return {'status': _signin.get('status', 'none'), 'error': _signin.get('error', '')}


def openrouter_cancel():
    with _signin_lock:
        _signin.clear()


def _exchange(code, verifier):
    body = json.dumps({'code': code, 'code_verifier': verifier, 'code_challenge_method': 'S256'}).encode()
    req = urllib.request.Request(_openrouter_base() + '/api/v1/auth/keys', data=body, method='POST',
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return str(json.loads(r.read(1 << 16)).get('key') or '')


def openrouter_finish(query, save):
    """The browser came back. Swap the code for a key and hand it to `save`.
    → (http status, title, line) for the page the boss is looking at.

    This is a GET anything could open, so the one-time `state` is the gate: a
    request that does not carry it changes nothing, not even the status."""
    q = urllib.parse.parse_qs(query or '')
    code, state = (q.get('code') or [''])[0], (q.get('state') or [''])[0]
    with _signin_lock:
        mine = _signin.get('state') or ''
        ok = (_signin.get('status') == 'waiting' and code and mine
              and secrets.compare_digest(mine.encode(), state.encode())
              and time.time() - _signin['started'] <= CODE_TTL_S)
        if not ok:
            return 400, 'Nothing was connected', 'Go back to CafresoHQ and press Connect again.'
        verifier = _signin['verifier']
        _signin.update(status='saving', state='', verifier='')
    error = ''
    try:
        key = _exchange(code, verifier)
        if not key:
            error = 'OpenRouter did not send a key. Try again.'
        else:
            save(key)
    except urllib.error.HTTPError as e:
        sys.stderr.write(f'[connect] openrouter exchange answered {e.code}\n')
        error = 'OpenRouter did not accept that sign-in. Try again.'
    except Exception as e:
        sys.stderr.write(f'[connect] openrouter: {type(e).__name__}\n')
        error = 'The office could not finish that sign-in. Try again.'
    with _signin_lock:
        if _signin.get('status') == 'saving':
            _signin.update(status='error' if error else 'done', error=error)
    if error:
        return 502, 'Nothing was connected', error
    return 200, 'OpenRouter is connected', 'You can close this tab and go back to CafresoHQ.'


def page(title, line):
    t, l = html.escape(title), html.escape(line)
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{t} · CafresoHQ</title>
<style>:root{{color-scheme:light dark}}body{{margin:0;min-height:100vh;display:grid;place-items:center;
font:16px/1.5 system-ui,sans-serif;background:#fff8ef;color:#3b2a1a;text-align:center}}
main{{padding:24px}}img{{width:72px;height:72px;border-radius:16px}}h1{{font-size:22px;margin:16px 0 4px}}p{{margin:0}}
@media(prefers-color-scheme:dark){{body{{background:#1e1812;color:#f6ead9}}}}</style>
<main><img src="/assets/icon-192.png" alt=""><h1>{t}</h1><p>{l}</p></main></html>'''.encode()


# ── A local model, sized for this computer ──────────────────────────────────
# Both answer plainly, with no long "thinking" pass first. Sizes are Ollama's.
MODELS = {
    'llama3.1:8b': {'label': 'Llama 3.1', 'bytes': 4_920_000_000, 'memGB': 15},
    'llama3.2:3b': {'label': 'Llama 3.2 small', 'bytes': 2_020_000_000, 'memGB': 0},
}
_pull = {}
_pull_lock = threading.Lock()


def memory_gb():
    """This computer's memory in GB, 0 when it will not say."""
    try:
        if sys.platform == 'darwin':
            return int(subprocess.run(['/usr/sbin/sysctl', '-n', 'hw.memsize'], capture_output=True,
                                      text=True, timeout=5).stdout) / 2**30
        if sys.platform == 'win32':
            import ctypes
            kb = ctypes.c_ulonglong(0)
            ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb))
            return kb.value / 2**20
        return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2**30
    except Exception:
        return 0


def best_model(mem):
    return next(m for m, d in MODELS.items() if mem >= d['memGB'])


def model_status():
    mem = memory_gb()
    pick = best_model(mem)
    try:
        free = shutil.disk_usage(os.path.expanduser('~')).free
    except OSError:
        free = 0
    with _pull_lock:
        job = {k: v for k, v in _pull.items() if k != 'stop'}
    return {'pick': {'model': pick, 'label': MODELS[pick]['label'], 'bytes': MODELS[pick]['bytes']},
            'memGB': round(mem), 'enoughDisk': not free or free > MODELS[pick]['bytes'] * 1.2,
            'job': job or None}


def model_pull(model, base_url):
    """Ask the running Ollama to download `model`. → (http status, body)."""
    if model not in MODELS:
        return 400, {'error': 'unknown model'}
    root = base_url[:-3] if base_url.endswith('/v1') else base_url
    with _pull_lock:
        if _pull.get('status') == 'running':
            return 202, {'ok': True, 'status': 'running'}
        stop = threading.Event()
        _pull.clear()
        _pull.update(model=model, status='running', percent=0, error='', stop=stop)
    threading.Thread(target=_pull_worker, args=(model, root, stop), daemon=True, name='model-pull').start()
    return 202, {'ok': True, 'status': 'running'}


def model_cancel():
    with _pull_lock:
        if _pull.get('status') == 'running':
            _pull['stop'].set()
            _pull['status'] = 'cancelled'


def _pull_worker(model, root, stop):
    layers, finished, error = {}, False, ''
    try:
        req = urllib.request.Request(root + '/api/pull', method='POST',
                                     data=json.dumps({'model': model, 'stream': True}).encode(),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=120) as r:
            for line in r:
                if stop.is_set():
                    return              # closing the stream makes Ollama stop
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get('error'):
                    sys.stderr.write('[connect] ollama pull: %s\n' % str(ev['error'])[:300])
                    error = 'no-space' if 'space' in str(ev['error']).lower() else 'failed'
                    break
                if ev.get('total'):
                    layers[ev.get('digest')] = (ev.get('completed') or 0, ev['total'])
                    # Layers are announced one by one, so measure against the
                    # whole download or the bar runs backwards.
                    whole = max(MODELS[model]['bytes'], sum(t for _c, t in layers.values()))
                    with _pull_lock:
                        if _pull.get('stop') is stop:
                            _pull['percent'] = min(99, int(100 * sum(c for c, _t in layers.values()) / whole))
                finished = ev.get('status') == 'success'
    except Exception as e:
        sys.stderr.write(f'[connect] ollama pull: {type(e).__name__}\n')
        error = 'failed'
    with _pull_lock:
        if _pull.get('stop') is stop and _pull.get('status') == 'running':
            if finished and not error:
                _pull.update(status='done', percent=100)
            else:
                _pull.update(status='error', error={
                    'no-space': 'There is not enough free space for that model.'}.get(
                        error, 'That download stopped. Try again and it carries on from where it was.'))


# ── The vendors' own installers ─────────────────────────────────────────────
_NATIVE = {
    'claude-code': ('https://claude.ai/install', 'bash'),
    'codex': ('https://chatgpt.com/codex/install', 'sh'),
}


def native_install_cmd(agent, platform=None):
    """The maker's published install command, or None."""
    if agent not in _NATIVE:
        return None
    url, shell = _NATIVE[agent]
    if (platform or sys.platform) == 'win32':
        return ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command',
                f"$ErrorActionPreference='Stop'; irm {url}.ps1 | iex"]
    # Fetched whole first: a dropped connection must not run half a script.
    return ['/bin/sh', '-c', f's=$(curl -fsSL {url}.sh) && printf "%s\\n" "$s" | {shell}']


def local_bin_on_path(env=None):
    """Both installers write to ~/.local/bin, which a desktop app's PATH may
    not have. Without this a good install still reads as missing."""
    env = os.environ if env is None else env
    d = os.path.join(os.path.expanduser('~'), '.local', 'bin')
    parts = env.get('PATH', '').split(os.pathsep)
    if d not in parts:
        env['PATH'] = os.pathsep.join([*[p for p in parts if p], d])
