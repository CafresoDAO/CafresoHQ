"""Hermes driver — Nous Research's agent gateway behind the driver contract.

Final extraction step (DRIVER_CONTRACT.md §5 step 3: "Hermes last"). Hermes
was the most privileged backend in serve.py — regex rewrites of
~/.hermes/config.yaml, .env secret writes, and four separate `hermes gateway
restart` call sites. ALL of that plumbing now lives here, driver-private:
serve.py's /hermes/* routes keep their HTTP shape (and the host-policy parts —
trial metering, the local-base_url allowlist) but every config/env/gateway
operation delegates to this module. Done-criterion from the contract doc:
zero hermes config/env/gateway knowledge outside drivers/hermes.py.

The runtime path is simple by comparison: the gateway exposes an
OpenAI-compatible API server on loopback (HERMES_HOST:HERMES_PORT), so
HermesDriver subclasses OpenAICompatDriver and fronts it like any other
HTTP backend, with the Bearer key injected from env/.env server-side.
"""
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile

from .local_http import OpenAICompatDriver

# The per-container `hermes gateway` OpenAI-compatible API server (enable via
# ~/.hermes/.env: API_SERVER_ENABLED=true, API_SERVER_KEY=…).
HERMES_HOST = os.environ.get('HERMES_API_HOST', '127.0.0.1')
HERMES_PORT = int(os.environ.get('HERMES_API_PORT', '8642') or '8642')

# Curated OpenRouter free open-weights ids verified to accept Hermes' large
# prompt. The UI offers these as one-click switches.
MODEL_PRESETS = [
    {'id': 'openrouter/free',                           'label': 'Best free model available (default)'},
    {'id': 'nvidia/nemotron-3-super-120b-a12b:free',    'label': 'Nemotron 3 Super 120B'},
    {'id': 'nousresearch/hermes-3-llama-3.1-405b:free', 'label': 'Hermes 3 405B (Nous)'},
    {'id': 'meta-llama/llama-3.3-70b-instruct:free',    'label': 'Llama 3.3 70B'},
    {'id': 'qwen/qwen3-next-80b-a3b-instruct:free',     'label': 'Qwen3-Next 80B'},
]

# Backend providers the user can pick in HQ Settings. Each maps to the Hermes
# model block + the env var carrying its API key. OpenRouter is the
# zero-config default; Gemini (direct) is the most RELIABLE free tier; Groq is
# fast + free. 'local' backends are the operator's own hardware — they write
# `provider: lmstudio` either way (there is no `ollama` provider in
# hermes-agent; 'ollama' is a UI label, not a config value).
PROVIDERS = {
    'openrouter': {'env': 'OPENROUTER_API_KEY', 'model': 'openrouter/free',
                   're': r'^sk-or-[A-Za-z0-9_\-]{8,}$', 'label': 'OpenRouter'},
    'gemini':     {'env': 'GOOGLE_API_KEY',     'model': 'gemini-2.5-flash',
                   're': r'^AIza[A-Za-z0-9_\-]{30,}$', 'label': 'Google Gemini'},
    'groq':       {'env': 'GROQ_API_KEY',       'model': 'llama-3.3-70b-versatile',
                   're': r'^gsk_[A-Za-z0-9]{20,}$', 'label': 'Groq'},
    'lmstudio':   {'env': '', 'model': 'local-model', 're': None, 'local': True,
                   'label': 'LM Studio (local)', 'default_url': 'http://localhost:1234/v1'},
    'ollama':     {'env': '', 'model': 'llama3.1', 're': None, 'local': True,
                   'label': 'Ollama (local)', 'default_url': 'http://localhost:11434/v1'},
}


# ── paths ────────────────────────────────────────────────────────────────────
def home():
    return os.environ.get('HERMES_HOME', '').strip() or os.path.expanduser('~/.hermes')

def config_path():
    return os.path.join(home(), 'config.yaml')

def capability_file():
    return os.path.join(home(), 'capability_mode')


# ── why a reply came back empty ──────────────────────────────────────────────
# Hermes's chat-completions stream drops the agent's error on the floor: when
# the model call fails it still closes the stream with finish_reason "stop"
# and no text, so the office could only guess "offline or busy". Seen live
# 2026-11-18: the shared Gemma had been reloaded with an 8,192-token context,
# every CEO turn (13–45K tokens) was refused with exceed_context_size_error,
# and the boss saw the same guess for hours. The error IS written to
# HERMES_HOME/logs/errors.log; this reads it back, plus the model server's own
# state, and says what happened in one sentence.
#
# Only `agent.conversation_loop` lines count: the auxiliary client logs
# "payment / credit error" for OpenRouter/Nous fallbacks on every compression
# attempt, and those are not why the main reply failed.
_LOG_LINE = re.compile(
    r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (?:ERROR|WARNING) .*?agent\.conversation_loop: (.*)$')

SILENCE_CONTEXT = ("The brain's model is loaded with room for only {ctx} tokens, "
                   "and this conversation needs about {need}. Reload the model "
                   "with a larger context length (131,072 is safe) and ask again.")
SILENCE_CONTEXT_SMALL = ("The brain's model is loaded with room for only {ctx} tokens, "
                         "which is too little for this office. Reload the model with "
                         "a larger context length (131,072 is safe) and ask again.")
SILENCE_NO_MODEL = ("The brain is running but has no model loaded. Load one in "
                    "LM Studio and ask again.")
SILENCE_TIMEOUT = ("The brain took too long to answer and gave up. It may be busy "
                   "or still loading its model, so ask again in a minute.")
SILENCE_UNREACHABLE = ("This office could not reach its brain. Check that the "
                       "machine running it is on, then ask again.")
SILENCE_KEY = ("The brain refused this office's key. Enter it again in "
               "Settings → Connections, and ask again.")
SILENCE_CREDIT = ("The brain's provider account is out of credit. Top it up, or "
                  "pick another brain in Settings → Connections.")

# Below this the office cannot fit its own system prompt (Hermes alone sends
# about 14K tokens before the boss has said a word).
MIN_USEFUL_CONTEXT = 16384


def _fmt(n):
    return f'{int(n):,}'


def classify_brain_error(text):
    """One conversation-loop log message → a sentence for the boss, or ''."""
    t = text or ''
    m = re.search(r'request \((\d+) tokens\) exceeds the available context size \((\d+) tokens\)', t)
    if m:
        return SILENCE_CONTEXT.format(ctx=_fmt(m.group(2)), need=_fmt(m.group(1)))
    if 'exceed_context_size' in t or 'exceeds the available context size' in t:
        m = re.search(r'context size \((\d+) tokens\)', t)
        return SILENCE_CONTEXT_SMALL.format(ctx=_fmt(m.group(1)) if m else 'a few thousand')
    if 'No models loaded' in t:
        return SILENCE_NO_MODEL
    if re.search(r'invalid_api_key|AuthenticationError|HTTP 401|Error code: 401|Unauthorized', t):
        return SILENCE_KEY
    if re.search(r'HTTP 402|Error code: 402|insufficient[_ ]credits|Insufficient credits', t):
        return SILENCE_CREDIT
    if re.search(r'APITimeoutError|Request timed out', t):
        return SILENCE_TIMEOUT
    if re.search(r'APIConnectionError|Connection error|Connection refused|Name or service not known', t):
        return SILENCE_UNREACHABLE
    return ''


def recent_brain_error(hermes_home, within_s, now=None, tail_bytes=65536):
    """The newest classifiable conversation-loop failure logged in the last
    `within_s` seconds, as a sentence, or ''. Never raises."""
    import datetime as _dt
    path = os.path.join(hermes_home, 'logs', 'errors.log')
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            lines = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return ''
    now = now or _dt.datetime.now()
    oldest = now - _dt.timedelta(seconds=max(1, within_s))
    for line in reversed(lines):
        m = _LOG_LINE.match(line)
        if not m:
            continue
        try:
            when = _dt.datetime.strptime(m.group(1), '%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
        if when > now + _dt.timedelta(seconds=5):
            continue   # written after the moment asked about
        if when < oldest:
            break
        why = classify_brain_error(m.group(2))
        if why:
            return why
    return ''


def model_server_state(base_url, opener=None, timeout=3):
    """Ask an LM Studio-style server what it has loaded → a sentence or ''.
    Only LM Studio answers /api/v0/models; anything else returns '' rather
    than a guess. An address that does not answer at all IS a finding."""
    import json as _json
    import urllib.error
    import urllib.request
    root = re.sub(r'/v1/?$', '', (base_url or '').rstrip('/'))
    if not root.startswith(('http://', 'https://')):
        return ''
    opener = opener or urllib.request.urlopen
    try:
        with opener(root + '/api/v0/models', timeout=timeout) as r:
            data = _json.loads(r.read().decode('utf-8', 'replace') or '{}')
    except urllib.error.HTTPError:
        return ''
    except (urllib.error.URLError, OSError, socket.timeout):
        return SILENCE_UNREACHABLE
    except ValueError:
        return ''
    models = [m for m in (data.get('data') or []) if isinstance(m, dict)
              and m.get('type', 'llm') != 'embeddings']
    loaded = [m for m in models if m.get('state') == 'loaded']
    if models and not loaded:
        return SILENCE_NO_MODEL
    ctxs = [m.get('loaded_context_length') for m in loaded
            if isinstance(m.get('loaded_context_length'), int)]
    if ctxs and max(ctxs) < MIN_USEFUL_CONTEXT:
        return SILENCE_CONTEXT_SMALL.format(ctx=_fmt(max(ctxs)))
    return ''


def silence_reason(hermes_home, within_s, base_url='', opener=None, now=None):
    """Why did Hermes just answer with nothing? Its own log first (it saw the
    actual refusal), then the model server's state. '' when neither knows —
    the caller keeps its generic line rather than inventing a cause."""
    return (recent_brain_error(hermes_home, within_s, now=now)
            or (model_server_state(base_url, opener=opener) if base_url else ''))

def _atomic_write(path, text):
    """Write `text` to `path` without a reader ever observing a truncated or
    half-written file. write_model/write_capability/write_provider/
    clear_provider_key/import_config all READ config.yaml (or .env), derive a
    new full-file body from it in Python, and used to write that body back
    with a bare `open(path, 'w')` — which truncates the instant it opens, not
    at close. Four HTTP endpoints (`/hermes/model`, `/hermes/capability`,
    `/hermes/provider`, `/hermes/config/import`) can all land on config.yaml
    at the same moment (serve.py is a ThreadingMixIn server), so one caller's
    `open(path, 'r')` can land in the middle of another caller's truncate-then-
    write and read a partial file — e.g. `write_capability`'s
    `cfg.find('\\ntoolsets:')` missing the marker because the read caught
    config.yaml mid-truncation, falling into its "no toolsets: line" branch
    and APPENDING a second toolsets/agent/tools block onto the file instead of
    replacing the one that (a moment later, fully written) actually is there.
    Same family as `_vault_write_local`'s fix in serve.py: tmp file unique to
    this call (mkstemp, same dir so os.replace stays same-filesystem), fsync,
    then os.replace — so any reader of `path` always sees either the whole
    old file or one writer's whole new one, never a file mid-truncation."""
    d = os.path.dirname(path) or '.'
    os.makedirs(d, exist_ok=True)
    tfd, tmp = tempfile.mkstemp(dir=d, prefix=f'.{os.path.basename(path)}.', suffix='.tmp')
    try:
        with os.fdopen(tfd, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


# ── binary / gateway lifecycle ───────────────────────────────────────────────
def resolve(binary_override=''):
    """Find the hermes binary. Returns absolute path or ''. Hermes is
    unix-only (gateway/pty_bridge import termios/pty/fcntl) so this never
    resolves on native Windows — run the stack in WSL instead."""
    override = binary_override or os.environ.get('CAFRESOHQ_HERMES_BIN', '').strip()
    if override and pathlib.Path(override).is_file():
        return override
    return shutil.which(override or 'hermes') or ''

def gateway_running():
    """True when the Hermes gateway is accepting connections on loopback."""
    try:
        with socket.create_connection((HERMES_HOST, HERMES_PORT), timeout=0.8):
            return True
    except OSError:
        return False

# Latched True the first time this process gets an answer out of the gateway.
# The proxy's connect-RETRY budget (serve.py _hermes_proxy) exists for the
# ~10-15s window after gateway_restart() replaces the running singleton — it is
# only ever worth paying when a gateway exists to come back to. See #399.
_gateway_seen_alive = False

def note_gateway_alive():
    """Record that the gateway answered us. THE latch for gateway_can_appear();
    the proxy calls it the moment getresponse() returns."""
    global _gateway_seen_alive
    _gateway_seen_alive = True

def gateway_can_appear(binary_override=''):
    """Could a gateway plausibly answer within the proxy's retry budget?

    True when the CLI is on this machine (a `hermes gateway` can be running,
    starting, or mid-restart — the fleet container installs the `hermes-agent`
    wheel, so its console script always resolves there) or when one has already
    answered us in this process. False is the fresh-machine answer: there is no
    hermes here and there never has been, so a connection refusal is a settled
    fact rather than a passing one, and sitting through ten retries only buys
    silence. See #399."""
    return _gateway_seen_alive or bool(resolve(binary_override))

def _config_failure(verb, exc, what='settings'):
    """One sentence for a config file the office could not read or write, and
    the errno in the SERVER LOG where it belongs (#407).

    Every one of these used to be `f'write .env: {e}'`. `configure()` wraps it
    in a DriverError and `_hermes_set_provider` sends `str(e)` as the body, so
    what the boss actually met — measured on a real serve.py against an
    unwritable HERMES_HOME — was:

        500 {"error": "write .env: [Errno 13] Permission denied:
             '/Users/…/.hermes/..env.25a018b7.tmp'"}

    Three things wrong with that in one line. The errno is not something a
    boss can act on. The absolute path is the developer's own machine leaking
    into a browser toast. And it names a TEMPORARY file (`_atomic_write`
    writes through `.name.hex.tmp`) which does not exist by the time anyone
    reads the message — so the one concrete-looking detail is also the false
    one, pointing at a file the boss can never go and look at.

    The sentences below are digit-free and inside 90 characters for the same
    reason #403's are: `officeCause` rewrites bare numbers and `cleanCause`
    truncates at 90. Each says what went wrong and what to do about it, and
    each is still true on a machine that simply has no hermes installed."""
    sys.stderr.write('[hermes] %s failed: %s\n' % (verb, exc))
    return ('the office could not save your %s — check it can write to the '
            'Hermes folder' % what) if verb.startswith('write') else (
           'the office could not read your %s — check that file, then reopen '
           'this panel' % what)


def gateway_restart(reason=''):
    """Best-effort `hermes gateway restart` (replaces the running singleton;
    the proxy keeps serving until the new gateway binds, ~10s). Returns
    whether the restart was launched. THE one restart call site."""
    try:
        subprocess.Popen(['hermes', 'gateway', 'restart'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        sys.stderr.write(f'[hermes] {reason or "gateway"} restart failed: {e}\n')
        return False

def api_server_key():
    """The gateway's Bearer key: API_SERVER_KEY env var, falling back to
    ~/.hermes/.env so the proxy works even when the var wasn't injected at
    container start."""
    key = os.environ.get('API_SERVER_KEY', '').strip()
    if key:
        return key
    try:
        with open(os.path.join(home(), '.env'), 'r', encoding='utf-8') as f:
            m = re.search(r'^API_SERVER_KEY\s*=\s*([^\r\n]+)', f.read(), re.MULTILINE)
        if m:
            return m.group(1).strip().strip('"\'')
    except Exception:
        pass
    return ''


# ── config.yaml: model ───────────────────────────────────────────────────────
# read_model() answered '' for three different situations and the front desk
# drew the same empty Model dropdown over all of them (#403, measured on a real
# GET /hermes/model):
#
#   no config.yaml at all              -> 200 model=''   ← honest: no hermes here
#   config.yaml with no model.default  -> 200 model=''   ← honest: nothing is set
#   config.yaml the office CANNOT READ -> 200 model=''   ← a lie
#
# The third is the office saying "no model is set" about a file that may well
# set one — a config owned by another user, a mode that locks this process out,
# bytes that are not utf-8. #401 named it EXPOSED; this splits the "we could not
# look" case out of the "nothing is there" case, which is the distinction the
# office already draws everywhere else (`## 395`'s officeCause, `## 397`'s night
# card, `## 399`'s _NO_BRAIN_MESSAGE/_NO_BRAIN_HINT pair, /vault/status's
# `restDetail` + `unanswered` fields one file over).
#
# NOT an exception and NOT a non-2xx: the browser's `hermesGetModel` answers
# `{model:'', presets:[]}` on any !r.ok, so a 502 here would empty the preset
# list as well and take away the boss's only way to SET a model. The problem
# rides alongside the answer instead, the way /vault/status's does.
def _read_config_text():
    """(text, problem). `problem` is '' when the office could look — INCLUDING
    the case where there simply is no config.yaml, which is what a machine with
    no hermes installed looks like and is not a failure to report. Anything
    else is the office admitting it could not read the file."""
    try:
        with open(config_path(), 'r', encoding='utf-8') as f:
            return f.read(), ''
    except (FileNotFoundError, NotADirectoryError):
        # Nothing there. Nothing to say — and "check the permissions on a file
        # that does not exist" is advice that is false on a fresh machine,
        # which is the ordinary first-run state (docs/BETA_READINESS.md).
        return '', ''
    except UnicodeDecodeError:
        return '', 'isn’t readable text'
    except PermissionError:
        return '', 'is one this office isn’t allowed to open'
    except OSError:
        return '', 'could not be read'


def read_model():
    """Current model.default from config.yaml, '' if unset or unreadable.
    Pairs with read_model_problem(), which says WHICH '' this is."""
    text, _problem = _read_config_text()
    m = re.search(r'^\s*default:\s*(.+)\s*$', text, re.MULTILINE)
    return m.group(1).strip() if m else ''


def read_model_problem():
    """'' when the office could look at config.yaml, or the one sentence to
    show the boss when it could not: what went wrong, then what to do."""
    _text, problem = _read_config_text()
    if not problem:
        return ''
    # "then reopen this panel", NOT "pick one below anyway": write_model()
    # opens the very same file first and returns `read config: …`, so telling
    # the boss to set a model here would be advice that cannot work. The way
    # forward has to be the file itself, and the file is named because the
    # office knows where it is and the boss otherwise has to guess.
    return ('This office can’t tell which model Hermes is on — %s %s. Setting '
            'one here will fail for the same reason: repair that file, then '
            'reopen this panel.' % (config_path(), problem))

def valid_model_id(model):
    """Presets OR any plausible model id. The vendor slash is OPTIONAL: cloud
    ids look like "vendor/model[:tag]" but local ones often don't — Ollama's
    are bare ("llama3.3:70b"), and requiring the slash 400'd every local
    backend."""
    return any(p['id'] == model for p in MODEL_PRESETS) or \
        bool(re.match(r'^[\w.\-]+(/[\w.\-]+)*(:[\w.\-]+)?$', model))

def write_model(model):
    """Rewrite config.yaml model.default (provider/base_url preserved) and
    restart the gateway. Returns (ok, restarted, error)."""
    try:
        with open(config_path(), 'r', encoding='utf-8') as f:
            cfg = f.read()
    except Exception as e:
        return False, False, _config_failure('read config', e, 'model settings')
    new_cfg, n = re.subn(r'(^\s*default:\s*).+$',
                         lambda m: m.group(1) + model, cfg,
                         count=1, flags=re.MULTILINE)
    if n == 0:
        return False, False, 'no model.default line in config'
    try:
        _atomic_write(config_path(), new_cfg)
    except Exception as e:
        return False, False, _config_failure('write config', e, 'model settings')
    return True, gateway_restart('model'), ''


# ── config.yaml: capability (lite/full system-prompt size) ──────────────────
def read_capability():
    try:
        with open(capability_file(), 'r', encoding='utf-8') as f:
            mode = (f.read().strip() or 'lite')
    except Exception:
        mode = 'lite'
    return mode if mode in ('lite', 'full') else 'lite'

def write_capability(mode):
    """Rewrite config.yaml's capability tail (everything from the first
    'toolsets:' line) + the mode file, then restart. The block layout matches
    docker/hermes-bootstrap.py:_capability_block so the two stay in sync.
    Returns (ok, restarted, error)."""
    if mode == 'full':
        block = ('toolsets:\n  - hermes-cli\n'
                 'agent:\n  environment_probe: true\n  task_completion_guidance: true\n'
                 'tools:\n  tool_search:\n    enabled: auto\n')
    else:
        block = ('toolsets:\n  - hermes-cli\n'
                 'agent:\n  environment_probe: false\n  task_completion_guidance: false\n'
                 'tools:\n  tool_search:\n    enabled: true\n    threshold_pct: 0\n')
    try:
        with open(config_path(), 'r', encoding='utf-8') as f:
            cfg = f.read()
    except Exception as e:
        return False, False, _config_failure('read config', e, 'settings')
    idx = cfg.find('\ntoolsets:')
    new_cfg = (cfg[:idx + 1] if idx >= 0 else cfg.rstrip() + '\n') + block
    try:
        _atomic_write(config_path(), new_cfg)
        _atomic_write(capability_file(), mode)
    except Exception as e:
        return False, False, _config_failure('write config', e, 'settings')
    return True, gateway_restart('capability'), ''


# ── config.yaml + .env: provider switch ──────────────────────────────────────
def model_block(provider, model, base_url=None):
    """The config.yaml model block (+ custom_providers) for a provider."""
    if provider in ('lmstudio', 'ollama'):
        # Mirrors docker/hermes-bootstrap.py's lmstudio block exactly:
        # no key_env, no custom_providers. Both UI labels write `lmstudio`.
        return (f'model:\n  default: {model}\n  provider: lmstudio\n'
                f'  base_url: {base_url}\n')
    if provider == 'gemini':
        return (f'model:\n  default: {model}\n  provider: google-openai\n'
                '  base_url: https://generativelanguage.googleapis.com/v1beta/openai\n'
                'custom_providers:\n'
                '  - name: google-openai\n'
                '    base_url: https://generativelanguage.googleapis.com/v1beta/openai\n'
                '    key_env: GOOGLE_API_KEY\n'
                '    api_mode: chat_completions\n')
    if provider == 'groq':
        return (f'model:\n  default: {model}\n  provider: groq\n'
                '  base_url: https://api.groq.com/openai/v1\n'
                'custom_providers:\n'
                '  - name: groq\n'
                '    base_url: https://api.groq.com/openai/v1\n'
                '    key_env: GROQ_API_KEY\n'
                '    api_mode: chat_completions\n')
    # openrouter — Hermes' native default provider (no custom_providers)
    return (f'model:\n  default: {model}\n  provider: openrouter\n'
            '  base_url: https://openrouter.ai/api/v1\n')

def key_configured(env_var):
    """Whether env_var carries a key — process env first, then ~/.hermes/.env."""
    if os.environ.get(env_var, '').strip():
        return True
    try:
        with open(os.path.join(home(), '.env'), 'r', encoding='utf-8') as f:
            return bool(re.search(r'(?m)^%s\s*=\s*\S' % re.escape(env_var), f.read()))
    except Exception:
        return False

def saved_key(env_var):
    """The provider key saved in ~/.hermes/.env, '' when there is none. The
    process env only holds a key until the office restarts; the file is where
    write_provider put it for good."""
    try:
        with open(os.path.join(home(), '.env'), 'r', encoding='utf-8') as f:
            m = re.search(r'(?m)^%s[ \t]*=[ \t]*(\S+)' % re.escape(env_var), f.read())
        return m.group(1).strip('"\'') if m else ''
    except Exception:
        return ''

def save_office_key(env_var, value):
    """Keep one key (or '' to forget it) in ~/.hermes/.env, and nothing else:
    no config rewrite, no restart, no change to which brain Hermes uses, and
    not in this process's environment, where every program the office starts
    would inherit it."""
    path = os.path.join(home(), '.env')
    os.makedirs(home(), exist_ok=True)
    lines = []
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            lines = [l for l in f.read().splitlines() if not l.startswith(env_var + '=')]
    if value:
        lines.append('%s=%s' % (env_var, value))
    _atomic_write(path, ('\n'.join(lines) + '\n') if lines else '')
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass

# Spellings of the cloud backends as they appear in config.yaml.
_CONFIG_PROVIDER = {'google-openai': 'gemini', 'google': 'gemini'}

def needs_brain():
    """True when Hermes is certain to fail for want of an AI model: no config
    at all, or a config naming a cloud provider this office writes with no key
    for it anywhere. The gateway starts and answers its port either way, so
    "gateway up" alone called a Hermes ready that answers every message with
    "No LLM provider configured". A provider we do not know (set up with
    `hermes model`) gets the benefit of the doubt."""
    import night_runner as _nr
    cfg = _nr.read_model_config(home())
    raw = cfg['raw_provider']
    if not raw and not cfg['base_url']:
        raw = 'openrouter'
    provider = _CONFIG_PROVIDER.get(raw, raw)
    spec = PROVIDERS.get(provider)
    if not spec:
        return False
    if spec.get('local'):
        return not cfg['base_url']
    if key_configured(spec['env']) or (provider == 'gemini' and key_configured('GEMINI_API_KEY')):
        return False
    try:   # Hermes's own credential store, written by `hermes login`
        with open(os.path.join(home(), 'auth.json'), 'r', encoding='utf-8') as f:
            return provider not in f.read()
    except Exception:
        return True

def write_provider(provider, key, model, base_url):
    """Write the provider's key into ~/.hermes/.env (0600, replacing any prior
    line for THIS env var; skipped for local backends), REWRITE config.yaml's
    model block preserving the capability tail, export the key into THIS
    process env (the restarted gateway inherits it), and restart. The caller
    has already validated provider/key/base_url — this is pure plumbing.
    Returns (ok, restarted, error)."""
    spec = PROVIDERS[provider]
    local = bool(spec.get('local'))
    env_path = os.path.join(home(), '.env')
    try:
        os.makedirs(home(), exist_ok=True)
        if not local:
            lines = []
            if os.path.exists(env_path):
                with open(env_path, 'r', encoding='utf-8') as f:
                    lines = [l for l in f.read().splitlines()
                             if not l.startswith(spec['env'] + '=')]
            lines.append(f"{spec['env']}={key}")
            _atomic_write(env_path, '\n'.join(lines) + '\n')
            try:
                os.chmod(env_path, 0o600)
            except Exception:
                pass
    except Exception as e:
        return False, False, _config_failure('write .env', e, 'key')

    try:
        cfg = ''
        if os.path.exists(config_path()):
            with open(config_path(), 'r', encoding='utf-8') as f:
                cfg = f.read()
        header = ('# CafresoHQ — Hermes config (provider set via HQ Settings).\n'
                  '# capability_mode controls system-prompt size (lite=free-tier-safe).\n')
        block = model_block(provider, model, base_url)
        m = re.search(r'^approvals:', cfg, re.MULTILINE)
        if m:
            new_cfg = header + block + cfg[m.start():]
        else:
            # fresh/unknown config — write a complete minimal one (lite caps)
            new_cfg = (header + block +
                       'approvals:\n  mode: manual\n'
                       'toolsets:\n  - hermes-cli\n'
                       'agent:\n  environment_probe: false\n  task_completion_guidance: false\n'
                       'tools:\n  tool_search:\n    enabled: true\n    threshold_pct: 0\n')
        _atomic_write(config_path(), new_cfg)
    except Exception as e:
        return False, False, _config_failure('write config', e, 'brain settings')

    if not local:
        os.environ[spec['env']] = key
    return True, gateway_restart('provider'), ''


def clear_provider_key(provider):
    """Take a cloud provider's key back OUT of the office: drop its line from
    ~/.hermes/.env, drop it from THIS process's env (the gateway inherits
    ours, so a file-only removal leaves the key live in the process that
    already read it), and restart so the running gateway stops holding it.

    config.yaml is deliberately left alone. It names the provider, not the
    key, and rewriting it here would silently move the office onto some other
    backend the boss never picked — removal means "no key", not "different
    brain". `key_configured` reads exactly what this writes, so
    GET /hermes/provider answers `configured: false` straight after.

    Local backends have no key to remove; their config IS the base_url.
    Returns (ok, restarted, error)."""
    spec = PROVIDERS.get(provider)
    if not spec or spec.get('local') or not spec.get('env'):
        return False, False, 'no key to remove for %s' % provider
    env_path = os.path.join(home(), '.env')
    try:
        if os.path.exists(env_path):
            with open(env_path, 'r', encoding='utf-8') as f:
                lines = [l for l in f.read().splitlines()
                         if not l.startswith(spec['env'] + '=')]
            _atomic_write(env_path, ('\n'.join(lines) + '\n') if lines else '')
            try:
                os.chmod(env_path, 0o600)
            except Exception:
                pass
    except Exception as e:
        return False, False, _config_failure('write .env', e, 'key')
    os.environ.pop(spec['env'], None)
    return True, gateway_restart('provider-key-removed'), ''


# ── config import/export (config.yaml holds NO secrets) ─────────────────────
def export_config():
    """(config_yaml, capability) — keys live in .env and are never exported."""
    cfg = ''
    try:
        with open(config_path(), 'r', encoding='utf-8') as f:
            cfg = f.read()
    except Exception:
        pass
    return cfg, read_capability()

def import_config(cfg, capability=''):
    """Replace config.yaml (keeping a .bak rollback copy), optionally set the
    capability mode file, restart. The caller has already refused key
    material and non-configs. Returns (ok, restarted, rollback_path, error)."""
    cfg_p = config_path()
    try:
        os.makedirs(home(), exist_ok=True)
        if os.path.exists(cfg_p):
            try:
                with open(cfg_p, 'r', encoding='utf-8') as f:
                    prev = f.read()
                _atomic_write(cfg_p + '.bak', prev)
            except Exception:
                pass
        _atomic_write(cfg_p, cfg)
    except Exception as e:
        return False, False, cfg_p + '.bak', _config_failure('write config', e, 'settings')
    if capability in ('lite', 'full'):
        try:
            _atomic_write(capability_file(), capability)
        except Exception:
            pass
    return True, gateway_restart('import'), cfg_p + '.bak', ''


# ── the driver ───────────────────────────────────────────────────────────────
class HermesDriver(OpenAICompatDriver):
    """Hermes as one driver among peers. The agent gateway IS an
    OpenAI-compatible HTTP backend from the contract's point of view; all the
    config surgery above is what configure() fronts."""
    MANIFEST = {
        'id': 'hermes',
        'displayName': 'Hermes',
        'sprite': 'coworker-hermes',
        'kind': 'http',
        'authMode': 'local-daemon',
        'models': [dict(p) for p in MODEL_PRESETS],
        'capabilities': {'streaming': True, 'tools': True,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }

    def __init__(self):
        super().__init__()
        self.binary_override = os.environ.get('CAFRESOHQ_HERMES_BIN', '').strip()

    def resolve(self):
        return resolve(self.binary_override)

    @staticmethod
    def detect_auth():
        """config.yaml present = configured (hermes has no login of its own —
        provider keys live in .env, written by configure)."""
        try:
            if os.path.isfile(config_path()):
                return True, 'config'
        except OSError:
            pass
        return False, ''

    def detect(self, probe_version=False):
        d = super().detect(probe_version=False)
        bin_ = self.resolve()
        authed, mech = self.detect_auth()
        d.update({'installed': bool(bin_), 'authenticated': authed,
                  'auth': mech, 'detail': bin_ or d['detail'],
                  'needsBrain': bool(bin_) and needs_brain()})
        if probe_version:
            up = gateway_running()
            d['version'] = 'gateway up' if up else ''
            # Report a stopped gateway the same way a CLI reports a failed
            # --version, so the surfaces need no hermes-shaped special case
            # to say so. They had one, and it said the opposite: the front
            # desk gated this runtime on the binary alone and printed
            # "Already set up in your container — ready to work" over a
            # gateway that was measurably down. §3.1's rule that no runtime
            # gets special treatment cuts both ways — being exempt from the
            # liveness check is special treatment.
            d['probeError'] = '' if up else 'is not running'
            d['probeDetail'] = ('' if up else
                                f'nothing is listening on '
                                f'{HERMES_HOST}:{HERMES_PORT}')
        return d

    def configure(self, settings):
        """The consolidation of serve.py's four privileged paths:
          {'model': id}                          → write_model
          {'capability': 'lite'|'full'}          → write_capability
          {'provider', 'key', 'model'?, 'baseUrl'?} → write_provider
          {'provider', 'clearKey': True}          → clear_provider_key
        Validation (key regexes, the local-base_url allowlist, trial policy)
        stays with the HOST — this applies pre-validated changes."""
        from .base import DriverError
        settings = settings or {}
        if 'provider' in settings and settings.get('clearKey'):
            ok, restarted, err = clear_provider_key(settings['provider'])
        elif 'provider' in settings:
            ok, restarted, err = write_provider(
                settings['provider'], settings.get('key', ''),
                settings.get('model', ''), settings.get('baseUrl'))
        elif 'capability' in settings:
            ok, restarted, err = write_capability(settings['capability'])
        elif 'model' in settings:
            ok, restarted, err = write_model(settings['model'])
        else:
            raise DriverError('nothing to configure', status=400)
        if not ok:
            raise DriverError(err, status=500)
        d = self.detect()
        d['restarted'] = restarted
        return d

    def base_url(self):
        return self._base_override or f'http://{HERMES_HOST}:{HERMES_PORT}/v1'

    def api_key(self):
        return self._key_override or api_server_key()
