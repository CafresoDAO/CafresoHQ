#!/usr/bin/env python3
import sys as _sys
if hasattr(_sys.stdout, 'reconfigure'):
    _sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    _sys.stderr.reconfigure(encoding='utf-8', errors='replace')
"""Serve CafresoHQ static files and proxy local LM Studio / Ollama / Brave / Vault.

Same-origin proxy avoids browser CORS. SSE streams pass through unbuffered.
Brave proxy:  /brave/search?q=...   forwards to api.search.brave.com with the
caller's X-Brave-Key header rewritten to X-Subscription-Token.
Vault proxy:  /vault/*              read/write Markdown notes under a configured
root directory. Root set via CAFRESOHQ_VAULT env or POST /vault/configure.
"""
import base64
import bisect
import gzip
import hashlib
import http.client
import http.server
import json
import mimetypes
import os
import pathlib
import atexit
import re
import re as _re  # module-scope alias: three handler sites use `_re.…` and
                  # previously only worked in the container's concatenated
                  # build (DRIVER_CONTRACT §0/§5 — the latent NameError).
import signal
import socket
import shutil
import socketserver
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser

import on_windows
on_windows.settle()

# Load local .env if present
_env_path = pathlib.Path(__file__).resolve().parent / '.env'
if _env_path.is_file():
    try:
        with open(_env_path, 'r', encoding='utf-8') as _env_f:
            for _line in _env_f:
                _line = _line.strip()
                if _line and not _line.startswith('#') and '=' in _line:
                    _k, _v = _line.split('=', 1)
                    _k = _k.strip()
                    _v = _v.strip().strip('\'"')
                    if _k and _k not in os.environ:
                        os.environ[_k] = _v
    except Exception:
        pass

# Agent runtimes sit behind the driver contract (docs/DRIVER_CONTRACT.md);
# routes here speak only that surface. Backends migrate into drivers/ one at
# a time — claude-code first, Hermes last (§5 of the contract doc).
import drivers as _drivers
from drivers.base import DriverError as _DriverError
from drivers.base import probe_cli as _probe_cli

# Listen port. Env-configurable (the Dockerfile + entrypoint set PORT) so a
# self-hoster can avoid a clash with another local service; defaults to 8787.
# Started by hand with no PORT, the office picks a free one itself (first_run.py,
# from __main__), so a clash is not the member's to sort out.
PORT = int(os.environ.get('PORT', '8787') or '8787')

def _local_route(env_names, default):
    """Where a local backend lives — resolved from the SAME place the driver asks, so
    the office cannot hold two answers at once.
    """
    raw = ''
    for name in env_names:
        raw = os.environ.get(name, '').strip()
        if raw:
            break
    parts = urllib.parse.urlsplit(raw or default if '://' in (raw or default)
                                  else 'http://' + (raw or default))
    return (parts.hostname or 'localhost',
            parts.port or (443 if parts.scheme == 'https' else 80))


def _error_line(label, message):
    """The chat line for a driver error. A message that is already a whole
    sentence (the drivers' explain_failure ones name the coworker themselves:
    capital first, full stop last) is printed as it is; a bare fragment such
    as "exited 3: …" keeps the "<name> error:" lead-in."""
    m = str(message or '').strip()
    if m and m[0].isupper() and m.endswith('.'):
        return f"\n\n\u26a0 {m}"
    return f"\n\n\u26a0 {label} error: {message}"


ROUTES = {
    '/lmstudio/': _local_route(('CAFRESOHQ_LMSTUDIO_URL', 'LMSTUDIO_BASE_URL'),
                               'http://localhost:1234/v1'),
    '/ollama/':   _local_route(('CAFRESOHQ_OLLAMA_URL',),
                               'http://localhost:11434/v1'),
}

# Hermes Agent (Nous Research) — we proxy /hermes/* → the gateway's
# OpenAI-compatible API server, injecting the Bearer key server-side and
# metering the OpenAI `usage` object for per-principal billing. Not in ROUTES
# because it needs the dedicated _hermes_proxy (auth injection + usage tap).
# Gateway host/port, key handling, and ALL config.yaml/.env plumbing live in
# drivers/hermes.py (DRIVER_CONTRACT §5: Hermes is one driver among peers).

# What the office says when there is no brain anywhere on this machine — the
# state a beta tester's very first message lands in, since nothing ships one
# (docs/BETA_READINESS.md, "What a beta tester CANNOT self-serve").
_NO_BRAIN_MESSAGE = (
    'This office has no brain yet — nothing on this machine is answering as a '
    'model, so there is nowhere for that message to go.'
)
_NO_BRAIN_HINT = (
    'Open Settings → Connections and give the office one: paste a cloud key '
    'under CLOUD KEYS, or start LM Studio or Ollama and pick a model '
    'under ON THIS MACHINE.'
)

# `_hermes_proxy` injects `Authorization: Bearer API_SERVER_KEY` server-side and
# its docstring says why: "so the key never lives in the browser". It then
# relayed the gateway's body through untouched, and an upstream that quotes the
# request it turned down — a common debug shape, and the Authorization header
# travels with it — handed that key straight back.
_HERMES_UNREACHABLE = (
    'the agent gateway is restarting or not running — give it a moment'
)
_HERMES_RELAY_FAILED = (
    'the agent gateway stopped mid-answer — nothing more of it is coming'
)


def _hermes_refusal(status):
    """One sentence for a gateway that refused, in place of its body.

    Keyed off the status class only, because the body is the thing we have
    just decided the boss must not read. Each says what happened and what to
    do; none of them says a number."""
    if status in (401, 403):
        return 'the agent gateway would not accept the office key — check it in Settings'
    if status == 404:
        return 'the agent gateway has no such model or endpoint — pick another in Settings'
    if status == 429:
        return 'the agent gateway is being rate limited — wait a little and send it again'
    if status >= 500:
        return 'the agent gateway hit a problem answering — send it again in a moment'
    return 'the agent gateway turned that request down — try asking it differently'


def _log_hermes_upstream(status, body, secret=''):
    """Keep the gateway's own description of the refusal, move it off the boss's
    screen — `_log_upstream`'s split, applied to the second upstream that turned
    out to quote our credential back at us. Scrubbed on the way for the same
    reason: a log file is still not a place for a key.
    """
    try:
        text = body[:300].decode('utf-8', 'replace') if body else ''
        k = (secret or '').strip()
        if len(k) >= 8:
            text = text.replace(k, '<redacted>')
        sys.stderr.write('[hermes] gateway answered %s — %s\n'
                         % (status, ' '.join(text.split())))
    except Exception:
        pass    # a log line may never be the reason a request fails

# ── Idle tracking (powers fleet reap-idle → stop idle containers, free A1 pool) ─
# Single-slot list so the request handler can mutate it without `global`.
# /idle, /health, and /idle's own polls do NOT count as activity.
_LAST_ACTIVITY = [time.time()]
# /market is exempt too: the ambient ticker polls every 60s and must never be
# what keeps an idle fleet container awake/billed.
_IDLE_EXEMPT_PREFIXES = ('/idle', '/health', '/market')

def _touch_activity(path):
    if not any(path == p or path.startswith(p) for p in _IDLE_EXEMPT_PREFIXES):
        _LAST_ACTIVITY[0] = time.time()

HOP_HEADERS = {'host', 'connection', 'keep-alive', 'proxy-authenticate',
               'proxy-authorization', 'te', 'trailers', 'transfer-encoding',
               'upgrade', 'content-length'}


def _relayable(name):
    """Whether an upstream response header may be passed through to the browser.
    Every proxy loop in this file asks this.
    """
    n = name.lower()
    return not (n in HOP_HEADERS or n == 'content-encoding'
                or n.startswith('access-control-'))


class _SecretStream:
    """Straddle-safe removal of one literal secret from a byte stream, with no
    buffering delay on the bytes that are not it. `#416`.

    The proxy loops in this file relay an upstream body with a raw `read1()`
    loop, so SSE reaches the browser a token at a time. A secret the OFFICE
    injected into the REQUEST — `_hermes_proxy`'s `Authorization: Bearer
    API_SERVER_KEY` — can therefore come back split across two of those
    chunks, and a per-chunk `bytes.replace` sees neither half. Buffering the
    whole body to scan it would fix that and hand back `#399`'s 25ms first
    token, which is not a trade this file makes.

    So the loop holds back the only bytes that could still BECOME the secret:
    the longest suffix of what it is about to emit that is also a proper
    PREFIX of the secret. On real token data that suffix is empty — the last
    byte simply is not the secret's first byte — so nothing is withheld and
    nothing is delayed; one `find` answers that case before the loop runs. It
    is non-empty only on the boundary the straddle needs, and never longer
    than len(secret)-1, which is why `flush()` may emit the carry unchanged at
    EOF: a proper prefix of a secret is not the secret.

    Correctness, stated rather than assumed. Take any occurrence of the secret
    in the concatenated stream. Either it lies wholly inside one `buf`, where
    `replace` removes it, or its first i bytes are the tail of a buf — and
    then that buf ends with secret[:i], so the held suffix is at least i bytes
    long and those bytes are carried forward rather than emitted. Chunks
    smaller than the secret are covered by the same argument applied twice:
    the carry only ever grows toward a full match.

    Its limits, also stated. It removes ONE literal byte string, so it does
    nothing about a secret the upstream re-encodes (base64, \\u escapes) or
    breaks up itself, and nothing about a secret shorter than the caller's own
    minimum — callers gate at 8 bytes, as `_log_upstream` does, because a
    three-character "key" would eat content. It is a second line, not the
    first: the first is refusing to relay an upstream's error body at all.
    """
    __slots__ = ('_s', '_r', '_carry')

    def __init__(self, secret, replacement=b'<redacted>'):
        self._s = secret if isinstance(secret, bytes) else secret.encode()
        self._r = replacement
        self._carry = b''

    def feed(self, chunk):
        s = self._s
        buf = (self._carry + chunk) if self._carry else chunk
        if s in buf:
            buf = buf.replace(s, self._r)
        n = min(len(s) - 1, len(buf))
        hold = 0
        # A suffix that is a prefix of the secret must start with the secret's
        # first byte; one find over the last n bytes settles the common case
        # without slicing anything.
        if n and buf.find(s[:1], len(buf) - n) >= 0:
            for i in range(n, 0, -1):
                if buf[-i:] == s[:i]:
                    hold = i
                    break
        if hold:
            self._carry = buf[-hold:]
            return buf[:-hold]
        self._carry = b''
        return buf

    def flush(self):
        out, self._carry = self._carry, b''
        return out


# The other half of "who may read this office's answers is the OFFICE's
# decision".
_EXPOSED_HEADERS = 'Retry-After, X-File-Mtime, X-File-Hash, X-Note-Hash'
# Claude Code (Pro/Max subscription) — invoked as a subprocess so the user's
# already-authenticated CLI does the auth. Binary resolution + the
# CAFRESOHQ_CLAUDE_BIN override now live in drivers/claude_code.py.

# Codex CLI — alternative elevated agent backend (`codex exec --json`, same
# allowed-dirs sandbox). Binary resolution + the CAFRESOHQ_CODEX_BIN override
# now live in drivers/codex.py; auth stays in ~/.codex — never touched here.

# Hermes CLI (Nous Research) — binary resolution + the CAFRESOHQ_HERMES_BIN
# override live in drivers/hermes.py. Hermes is unix-only (gateway/pty_bridge
# import termios/pty/fcntl); on native Windows run the stack in WSL.

# Gemini CLI (Google) — npm `@google/gemini-cli`, native on every platform.
# Binary resolution + the CAFRESOHQ_GEMINI_BIN override now live in
# drivers/gemini_cli.py; auth stays in ~/.gemini — never touched here.

# Extra browser origins allowed to open the terminal WebSocket and fetch the PTY
# nonce. Needed when the HQ UI is served cross-origin from an ICP asset canister
# (the frontend/backend split). Comma-separated, e.g.
#   CAFRESOHQ_ALLOWED_WS_ORIGINS=https://<canister>.icp0.io,https://ai.cafreso.com
_extra_app_origins = {o.strip() for o in
                      os.environ.get('CAFRESOHQ_ALLOWED_WS_ORIGINS', '').split(',')
                      if o.strip()}

# Hostnames a client-supplied Host header may name and still be treated as
# same-origin (see _app_origins). Loopback literals only: a DNS-rebinding attack
# always arrives carrying the attacker's own hostname, never one of these.
_LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '::1', '[::1]', '0.0.0.0'}


def _request_scheme(handler):
    """The scheme the BROWSER used, which is not always the scheme this socket is
    speaking.
    """
    fwd = (handler.headers.get('X-Forwarded-Proto', '') or '').split(',')[0].strip().lower()
    if fwd in ('http', 'https'):
        return fwd
    return 'https' if isinstance(getattr(handler, 'connection', None),
                                 ssl.SSLSocket) else 'http'


# API contract version between the (canister-served) UI and this backend. Bump
# only on a BREAKING change to an endpoint the UI depends on; the UI reads it
# from /health and degrades gracefully rather than hard-failing across a
# version-skewed deploy (UI on a canister, API in a slower-to-update container).
API_VERSION = 1
_OFFICE_VERSION = '1.2.0'

# ── Client path translation (Windows path → WSL mount) ───────────────────────
# The HQ UI may run on Windows and store project paths in Windows form
# (C:\Users\me\proj). The supported Windows deployment runs the whole serve.py
# stack inside WSL, where those live under /mnt/<drive>. Translate any
# client-supplied path so the unix host can resolve it. No-op on native Windows
# (serve.py there already speaks Windows paths) and for paths that are already
# unix-style. Accepts both back- and forward-slash Windows paths.
_WINPATH_RE = re.compile(r'^([A-Za-z]):[\\/](.*)$')
_WINDRIVE_RE = re.compile(r'^([A-Za-z]):[\\/]?$')

def _client_path(p):
    if not p or sys.platform == 'win32':
        return p
    m = _WINPATH_RE.match(p)
    if m:
        return f'/mnt/{m.group(1).lower()}/' + m.group(2).replace('\\', '/')
    m2 = _WINDRIVE_RE.match(p)
    if m2:
        return f'/mnt/{m2.group(1).lower()}'
    return p

# /cafresohq/stream — elevated agent endpoint with computer access. Same
# `claude` CLI as /claudecode/stream but tools are ENABLED and constrained by a
# server-side allowlist (paths and tool names). Both lists are env- only — the
# client can't widen them by sending a bigger spec. If either allowlist is empty
# the endpoint refuses requests.
_ALLOWED_DIRS_EXPLICIT = 'CAFRESOHQ_ALLOWED_DIRS' in os.environ
_ALLOWED_DIRS_UNRESTRICTED = os.environ.get(
    'CAFRESOHQ_ALLOWED_DIRS_UNRESTRICTED', '').strip().lower() in (
        '1', 'true', 'yes', 'on')
_cafresohq_allowed_dirs = [d.strip() for d in
                          os.environ.get('CAFRESOHQ_ALLOWED_DIRS',
                              os.path.join(os.path.expanduser('~'), 'Documents')
                          ).split(os.pathsep)
                          if d.strip()]

# The standalone Terminal tab (views/misc.jsx TerminalView) needs a real cwd
# to hand pty_server.py — it falls back to '/root/Documents', the container
# image's code-agent sandbox dir, when `window._TERMINAL_CWD` is unset. That
# global was never actually injected on any self-hosted (non-container) run,
# so every Terminal tab 400'd with "directory not found: /root/Documents" —
# a path that doesn't exist, and isn't even readable, outside the Dockerfile.
# Mirrors CAFRESOHQ_ALLOWED_DIRS's own local-mode default one directory up.
# A bare Linux home has no Documents folder, so there it is the home itself.
_home_documents = os.path.join(os.path.expanduser('~'), 'Documents')
_cafresohq_terminal_cwd = os.environ.get('CAFRESOHQ_TERMINAL_CWD',
                              _home_documents if os.path.isdir(_home_documents)
                              else os.path.expanduser('~'))

def _within_allowed_dirs(p):
    """True iff resolved path `p` is inside one of _cafresohq_allowed_dirs.
    Uses Path.relative_to (NOT str.startswith, which lets '/data/proj' authorize
    the sibling '/data/proj-secret'). Enforced in EVERY runtime mode — the fs
    read/browse routes are otherwise an unauthenticated arbitrary-read hole in
    local/BYO deployments.

    An EMPTY allow-list denies everything. It used to return True — "the
    documented opt-out" — while the block above it, and the startup banner,
    both said an empty list disables the endpoints. #318: setting
    `CAFRESOHQ_ALLOWED_DIRS=` printed `DISABLED` and served /etc. The single
    opt-out is now CAFRESOHQ_ALLOWED_DIRS_UNRESTRICTED, which cannot be
    reached by leaving a variable blank."""
    if _ALLOWED_DIRS_UNRESTRICTED:
        return True
    if not _cafresohq_allowed_dirs:
        return False
    try:
        rp = pathlib.Path(p).resolve()
    except Exception:
        return False
    for d in _cafresohq_allowed_dirs:
        try:
            rp.relative_to(pathlib.Path(d).resolve())
            return True
        except (ValueError, Exception):
            continue
    return False


def _workspace_path(path, strict=False):
    """`path` as a pathlib.Path, with a RELATIVE path anchored to the workspace root
    rather than to wherever serve.py happens to be running.
    """
    p = pathlib.Path(_client_path(path))
    skip = (not strict and not _ALLOWED_DIRS_EXPLICIT
            and _RUNTIME_ENV == 'local')
    # `is_absolute()` is here to be read, not to decide: pathlib already
    # discards the left side when the right is absolute, so Path(ws) /
    # Path('/etc') is '/etc' with or without it. Deleting it changes no
    # output and the fire-test for this fix proved that by deleting it — do
    # not read it as a guard.
    if not p.is_absolute() and not skip and _cafresohq_allowed_dirs:
        p = pathlib.Path(_cafresohq_allowed_dirs[0]) / p
    return p


_cafresohq_allowed_tools = [t.strip() for t in
                           os.environ.get('CAFRESOHQ_ALLOWED_TOOLS',
                               # Default set — discovery, reading and editing,
                               # plus external research. The ROOT TodoWrite /
                               # Notebook* tools are deliberately excluded
                               # because they're meta-tools that confuse the
                               # sub-agent's own task list.
                               #
                               # Bash is NOT in the default set: /tools/exec runs
                               # it through a shell, so enabling it by default
                               # makes every unconfigured deployment one request
                               # away from arbitrary command execution. Opt in
                               # explicitly with CAFRESOHQ_ALLOWED_TOOLS when the
                               # deployment is authenticated and trusted.
                               'Read,Glob,Grep,Edit,Write,WebFetch,WebSearch'
                           ).split(',')
                           if t.strip()]

# ── Runtime environment detection ────────────────────────────────────────────
# 'container' → OCI/Docker container (no display; terminal spawn disabled)
# 'local'     → developer machine (all features enabled)
def _detect_runtime():
    if sys.platform == 'win32':
        return 'local'
    # Linux/macOS: check standard container markers
    if os.path.exists('/.dockerenv') or os.path.exists('/run/.containerenv'):
        return 'container'
    try:
        with open('/proc/1/cgroup', 'r') as _f:
            _cg = _f.read()
        if any(kw in _cg for kw in ('docker', 'kubepods', 'lxc', 'containerd')):
            return 'container'
    except Exception:
        pass
    # Our OCI fleet env vars are definitive
    if os.environ.get('OCI_TENANCY_ID') or os.environ.get('FLEET_REGISTRY'):
        return 'container'
    return 'local'

_RUNTIME_ENV = _detect_runtime()
import connect_routes
import first_run
import exporters
import fs_routes
import library
import os_root
import os_tools
import pty_server
import web_tools
pty_server._client_path = _client_path
exporters._vault_root = lambda: library._vault_root
exporters._vault_hidden_part = library._vault_hidden_part
fs_routes._client_path = _client_path
web_tools._relayable = _relayable
fs_routes._workspace_path = _workspace_path
fs_routes._RUNTIME_ENV = _RUNTIME_ENV
fs_routes._within_allowed_dirs = _within_allowed_dirs
fs_routes._cafresohq_allowed_dirs = _cafresohq_allowed_dirs
fs_routes._ALLOWED_DIRS_EXPLICIT = _ALLOWED_DIRS_EXPLICIT
pty_server._RUNTIME_ENV = _RUNTIME_ENV

# ── Bearer-key auth for local / BYO deployments ──────────────────────────────
# When CAFRESOHQ_API_KEY is set, the dangerous routes (terminal, agents, vault,
# code-agent streams, hq-state) require it via an X-API-Key header or a ?k=
# query param (WebSocket handshakes can't set custom headers). In OCI-fleet mode
# the Caddy gateway + verifier already gate access, so the key stays unset/optional
# there — this is the security floor for Local-native/WSL and any non-loopback
# exposure (the terminal PTY is effectively RCE). Static UI + /health stay open
# so the app shell can bootstrap.
CAFRESOHQ_API_KEY = os.environ.get('CAFRESOHQ_API_KEY', '').strip()
# What the hosted gateway sends in X-Hq-Gateway to prove a request came through
# it (see _from_gateway). Set by fleet-manager; never set on a member's computer.
CAFRESOHQ_GATEWAY_SECRET = os.environ.get('CAFRESOHQ_GATEWAY_SECRET', '').strip()
_KEY_PROTECTED_PREFIXES = (
    '/vault', '/hermes', '/terminal', '/cafresohq', '/codex', '/claudecode',
    '/agents', '/hq/', '/hq-state', '/spawn', '/graph/publish', '/approvals',
    '/browser', '/missions',
    # /os is a coworker's hands on this computer: files, commands, packages.
    '/os/',
    # /wrist is the whole office in one short answer for a watch: who is
    # working, on what, and what is waiting for a yes.
    '/wrist',
    # /kit is what coworkers remember, their skills and their connectors. Adding
    # a connector names a program to run.
    '/kit',
    # /runs starts a coworker on a job with the office's own brain and reads
    # back everything it did.
    '/runs',
    # /icp makes app folders and starts putting them online with the person's
    # own Internet Computer identity.
    '/icp/',
    # /crew is what starts by itself: the queue, repeating jobs, the limits.
    '/crew',
    # /cos is the OS the new HQ runs on (cos/): rooms, doors, coworkers'
    # computers, wallets. Everything in it is the person's alone.
    '/cos/',
    # /devices makes and removes the keys phones use to reach this office.
    '/devices',
    # /import reads a member's own Hermes folder: its memory and skills.
    '/import/',
    # /marketplace/worker/* switches the network coworker on and off and
    # points it at a canister — a stranger who can reach it can put this
    # office to work for other people's jobs (and stop it working for you).
    '/marketplace',
    '/brave',
    # Code-execution + filesystem routes: RCE-/write-equivalent to the routes
    # above and MUST sit behind the same key. /tools/exec runs a shell;
    # /projects,/export,/generate touch the host; the /fs mutation routes
    # write/delete. NOTE: only the /fs *mutation* prefixes are protected — the
    # preview iframe fetches /fs/site/<root>/<asset> read-only via the browser
    # with no key, so blanket-protecting bare '/fs' would break multi-file
    # previews. The allowed-dirs boundary (enforced in every mode below) caps
    # the read routes instead.
    '/tools', '/projects', '/export', '/generate',
    '/fs/upload', '/fs/mkdir', '/fs/rename', '/fs/delete',
    # The trailing slash keeps this precise: it covers /agent/stream and
    # /agent/drivers without re-matching the '/agents' entry above.
    '/agent/',
)

# Routes that hand back the HOST's own data (files, listings, office state).
# An unknown browser origin gets NO Access-Control-Allow-Origin for these, so
# a page the user happens to be visiting cannot read the response. The /fs
# read routes are the load-bearing case: they are deliberately keyless and
# _cafresohq_allowed_dirs defaults to $HOME/Documents (`## 315.` narrowed it
# from $HOME; this comment kept quoting the old default). The key-gated
# members are listed
# too — the key already stops them, and defence in depth costs nothing here.
#
# "The key-gated members are listed too" was the intent, not the code: only 11
# of the 24 key-protected prefixes were spelled out here, and the missing ones
# were exactly the routes that answer with the office's own work. The key does
# NOT stop the browser threat, because the key is normally UNSET — with no key
# configured _api_key_ok falls back to "loopback callers only", and a page the
# user is visiting IS a loopback caller: its fetch() leaves their own machine's
# 127.0.0.1. Measured against a keyless local instance, Origin: evil.example →
#   /browser/status, /agents, /approvals/external/list, /missions/runs
#   → 200, Access-Control-Allow-Origin: *, full body readable by that page.
# That is the pending-approval queue (tool, cwd, arguments), the agent roster,
# the night-shift run log, and — via /browser/fetch?url=… — an SSRF read of any
# intranet URL the office can reach, all handed to a stranger's tab. So instead
# of naming a few by hand and drifting again on the next added prefix, derive
# it: anything protected enough to want an API key is host data by definition.
# The keyless-by-design entries ('/fs' reads for the preview iframe) stay
# listed explicitly, since no key gate would ever add them.
#
# `#332` gated the ROUTES fall-through for state changes and left this list
# alone, because a proxied GET changes nothing. It still ANSWERS with the
# host's own data: GET /lmstudio/models hands back the roster of models
# installed on this machine, measured at ACAO:'*' with a readable body from
# Origin: evil.example. That is an inventory of the box, and it is host data
# by the same reading as everything else here — so ROUTES is iterated rather
# than its two keys re-typed, and a third passthrough is covered the day it
# is added. The office's own picker is unaffected: it fetches same-origin,
# which needs no ACAO, and an app origin still gets the credentialed header.
#
# `/gap/` and `/news/` join them by the same reading, found by the beta
# re-audit measuring rather than reading the list. They proxy the search
# worker's status — quota counters and the cron ledger, i.e. what this office
# has been searching for and how much of its allowance is left. Under no
# prefix list, so both `#333`'s sweep and the key gate passed over them. They
# are named literally because there is no table to iterate: they are the only
# two routes under either prefix, and no part of the UI calls them at all —
# they exist so an operator's `curl localhost:8787/gap/status` keeps working,
# and curl has never needed an ACAO header.
_HOST_DATA_PREFIXES = (
    '/fs', '/vault', '/projects', '/export', '/tools', '/terminal', '/hq/',
    '/brave', '/gap/', '/news/', '/marketplace/', '/canister/', '/desk',
) + tuple(ROUTES) + tuple(p for p in _KEY_PROTECTED_PREFIXES
          if not p.startswith(('/fs', '/vault', '/projects', '/export',
                               '/tools', '/terminal', '/hq/', '/brave')))

# Background CLI-install jobs (POST /agents/install returns 202 immediately;
# the UI polls GET /agents/install/status?agent=…). One job per agent id.
_INSTALL_JOBS = {}
_INSTALL_JOBS_LOCK = threading.Lock()

# Sign in with the subscription you already pay for (#434). POST /agents/login
# runs the CLI's OWN sign-in — `claude auth login --claudeai` for a Claude
# subscription, `codex login` for a ChatGPT subscription — in a pseudo-terminal
# so it behaves as it would in a terminal: it opens the browser where it can,
# prints the link either way (and, headless, a code to paste), and any code the
# boss types goes back in on stdin (POST /agents/login/input). The front desk
# polls GET /agents/login/status?agent=… until the CLI's credential file
# appears. No key material passes through here; the CLI writes its own file.
_LOGIN_JOBS = {}
_LOGIN_PROCS = {}
_LOGIN_JOBS_LOCK = threading.Lock()
_LOGIN_CMDS = {
    'claude-code': (['auth', 'login', '--claudeai'], ['auth', 'logout']),
    'codex':       (['login'], ['logout']),
}
_LOGIN_URL_RE = re.compile(r'https?://[^\s\x1b"\'<>\)\]]+')
_LOGIN_CODE_RE = re.compile(r'\b([A-Z0-9]{4,5}-[A-Z0-9]{4,5})\b')
_LOGIN_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r')
_LOGIN_TIMEOUT_S = 600

# ── Market quotes (Trading Floor theme ticker) ──────────────────────────────
# GET /market/quotes proxies Yahoo Finance's public chart endpoint: stock
# indices have no CORS-open free API the browser could hit directly, and
# stooq's CSV endpoints now sit behind a JS anti-bot wall. Cached 60s so a
# whole floor of open tabs costs one upstream sweep per minute; on total
# upstream failure the last good payload is served stale instead of erroring.
_MARKET_SYMBOLS = (
    ('NAS100', '^NDX'),
    ('US30',   '^DJI'),
    ('SPX',    '^GSPC'),
    ('GOLD',   'GC=F'),
)
_market_cache = {'ts': 0.0, 'quotes': []}
_market_lock = threading.Lock()
# HQ state persistence
from library import _hq_state_dir, _hq_memory_dir


# ---- Night Shift (Sprint 4 MVP-1) ------------------------------------------
# "Close the laptop, work continues": a 30s scheduler daemon runs missions
# SERVER-side via night_runner.py — a restricted read/search/fetch + vault-write
# tool subset (no WALLET/PUBLISH/BASH/FILE_WRITE; the money/publish seam stays
# in the authenticated browser shell by construction). Files:
#   hq-state/scheduled-missions.json  — the schedules (UI + hqsh manage these)
#   hq-state/mission-runs.json        — ring-capped run log (Gazette lead story)
# One mission runs at a time; shared-activity writes are deferred while a real
# browser session is live (last-writer-wins clobber guard).
_night_lock = threading.Lock()
_night_running = {}          # scheduleId -> True while a run is in flight
_night_abort = set()         # scheduleId -> requested to stop mid-run (see _missions_delete)
_night_base_url = ['']       # set in __main__ once scheme + port are known
_LAST_UI_ACTIVITY = [0.0]    # last request that came from a real browser
MAX_NIGHT_RUNS_KEPT = 100
MAX_NIGHT_SCHEDULES = 20


def _night_path(name):
    return _hq_state_dir / name


def _night_load(name, default):
    try:
        with open(_night_path(name), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except Exception:
        return default


def _night_save(name, data):
    _hq_state_dir.mkdir(parents=True, exist_ok=True)
    tmp = _night_path(name + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())   # os.replace is atomic, but only w.r.t. data
    os.replace(tmp, _night_path(name))          # already on disk


# ── Shared "trial brain" metering ──────────────────────────────────────────
# hermes-bootstrap.py writes HERMES_HOME/trial.json when a fresh HQ falls back to
# the operator's shared trial key (so a new user's agents work with no signup).
# That key draws on ONE shared upstream account, so serve.py caps each principal
# to a small number of trial completions/day and clears the trial the moment the
# user brings their own key. A user's OWN key is never metered here.
_TRIAL_DAILY_CAP = max(1, int(os.environ.get('CAFRESOHQ_TRIAL_DAILY_CAP', '25') or '25'))
_trial_usage_lock = threading.Lock()

# ── Operator control plane (network-wide switches, read from the canister) ──
# The planAdmin sets ONE JSON blob on cafresohq_state; every client + container
# reads it from the public /operator/config.json route. serve.py caches it and
# honors: trialBrain.enabled (kill the shared trial network-wide),
# trialBrain.dailyCap (live cap override), gpuNode.enabled (a worker self-pauses
# when the operator takes the node down). Never blocks on the network — a failed
# fetch keeps the last good config (or {}), so a canister blip can't break chat.
_OPERATOR_BASE = os.environ.get(
    'SEARCH_STATE_URL', 'https://ydacz-riaaa-aaaal-qxeja-cai.icp0.io').rstrip('/')
_operator_cfg = {'ts': 0.0, 'data': {}}
_operator_cfg_lock = threading.Lock()


def _operator_config():
    with _operator_cfg_lock:
        if time.time() - _operator_cfg['ts'] < 60:
            return _operator_cfg['data']
    data = None
    try:
        with urllib.request.urlopen(_OPERATOR_BASE + '/operator/config.json', timeout=6) as r:
            parsed = json.loads(r.read().decode('utf-8'))
        if isinstance(parsed, dict):
            data = parsed
    except Exception:
        pass
    with _operator_cfg_lock:
        if data is not None:
            _operator_cfg['data'] = data
        _operator_cfg['ts'] = time.time()
        return _operator_cfg['data']


def _trial_cap():
    """Operator override (trialBrain.dailyCap) wins over the env default."""
    op = _operator_config().get('trialBrain') or {}
    c = op.get('dailyCap')
    if isinstance(c, (int, float)) and c >= 1:
        return int(c)
    return _TRIAL_DAILY_CAP


# ~/.hermes path resolution lives in drivers/hermes.py; trial.json (host-side
# trial-brain policy state) shares that directory.
_hermes_home = _drivers.hermes.home


def _validate_local_base_url(u):
    """(ok, error) for a LOCAL model backend URL the operator typed.

    ALLOWLIST, not blocklist — whatever this accepts, the container will later
    POST to, and /hermes is only key-protected when CAFRESOHQ_API_KEY is set. So
    this is the whole defence, not a layer of it.

    IP-literal/localhost only is deliberate and is what closes DNS rebinding: we
    validate at write time but hermes resolves at call time, so a hostname that
    passes here can point anywhere seconds later. An IP literal has no such gap.
    Operators with a real internal DNS name can set HQ_ALLOW_REMOTE_BACKEND=1
    and accept that risk knowingly.
    """
    import ipaddress
    u = (u or '').strip()
    if not u:
        return False, 'base_url is required'
    if len(u) > 300:
        return False, 'base_url too long'
    try:
        p = urllib.parse.urlsplit(u)
    except Exception:
        return False, 'unparseable base_url'
    if p.scheme not in ('http', 'https'):
        return False, 'base_url must be http or https'
    if p.username or p.password:
        return False, 'base_url must not contain credentials'
    if p.query or p.fragment:
        return False, 'base_url must not contain a query or fragment'
    if '..' in p.path:
        return False, 'base_url path must not contain ".."'
    if not re.fullmatch(r'(/[\w\-.]+)*/?', p.path or ''):
        return False, 'base_url has an unexpected path'
    host = p.hostname
    if not host:
        return False, 'base_url has no host'
    if os.environ.get('HQ_ALLOW_REMOTE_BACKEND', '').strip() == '1':
        return True, ''
    # IP literal (or the resolver-fixed name 'localhost') ONLY — this is the line
    # that actually closes DNS rebinding, and the docstring above promises it. We
    # validate here at WRITE time, but hermes re-resolves the stored base_url at
    # CALL time, so any real DNS name that passes now can point at 169.254.169.254
    # (or an internal service) a second later. An IP literal can't drift;
    # 'localhost' is resolver-pinned to loopback. A genuine internal DNS name
    # needs HQ_ALLOW_REMOTE_BACKEND=1 (above), accepting that risk knowingly.
    # ipaddress.ip_address() is also strict, so it rejects int/octal/hex-encoded
    # hosts (e.g. http://2130706433/) that getaddrinfo would otherwise accept.
    if host != 'localhost':
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return False, ('base_url host must be an IP literal or "localhost" — a DNS '
                           'name can rebind between validation and use (set '
                           'HQ_ALLOW_REMOTE_BACKEND=1 to allow a hostname)')
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == 'https' else 80),
                                   proto=socket.IPPROTO_TCP)
    except Exception:
        return False, 'could not resolve %s' % host
    addrs = {i[4][0] for i in infos}
    if not addrs:
        return False, 'could not resolve %s' % host
    for a in addrs:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            return False, 'unexpected address for %s' % host
        # link-local (169.254/16, fe80::/10) covers the cloud metadata endpoint,
        # which some definitions call "private" — it must never be reachable.
        if ip.is_link_local:
            return False, 'link-local addresses are not allowed'
        if not (ip.is_private or ip.is_loopback):
            return False, ('%s resolves to the public address %s — a local backend must be '
                           'on private or loopback space (set HQ_ALLOW_REMOTE_BACKEND=1 to '
                           'override)' % (host, a))
    return True, ''


def _trial_state():
    """{'active': bool, 'provider': str} — read fresh so a BYOK clear takes effect
    without a restart. The operator can also kill the shared trial network-wide
    (trialBrain.enabled=false) — that override wins over the local marker."""
    try:
        with open(os.path.join(_hermes_home(), 'trial.json'), 'r', encoding='utf-8') as f:
            d = json.load(f)
        active = bool(d.get('active'))
        provider = str(d.get('provider') or '')
    except Exception:
        active, provider = False, ''
    if active:
        op = _operator_config().get('trialBrain') or {}
        if op.get('enabled') is False:
            active = False   # operator kill switch
    return {'active': active, 'provider': provider}


def _trial_deactivate():
    """Called when the user brings their own key — the trial (and its cap) end."""
    try:
        with open(os.path.join(_hermes_home(), 'trial.json'), 'w', encoding='utf-8') as f:
            json.dump({'active': False, 'provider': ''}, f)
    except Exception:
        pass


def _trial_usage(principal):
    """Return (used_today, cap) for a principal without mutating."""
    cap = _trial_cap()
    today = time.strftime('%Y-%m-%d')
    u = _night_load('trial-usage.json', {})
    if u.get('date') != today:
        return 0, cap
    return int((u.get('counts') or {}).get(principal, 0)), cap


def _trial_check_and_bump(principal):
    """Atomically count one trial completion. Returns (allowed, used, cap):
    allowed False (over cap) means DON'T forward — surface the upsell."""
    cap = _trial_cap()
    today = time.strftime('%Y-%m-%d')
    with _trial_usage_lock:
        u = _night_load('trial-usage.json', {})
        if u.get('date') != today:
            u = {'date': today, 'counts': {}}
        counts = u.setdefault('counts', {})
        used = int(counts.get(principal, 0))
        if used >= cap:
            return False, used, cap
        counts[principal] = used + 1
        _night_save('trial-usage.json', u)
        return True, used + 1, cap


def _night_log_run(run):
    """Upsert a run record (called progressively so a crash keeps partial log)."""
    # When this row was last touched.
    run['progressAt'] = int(time.time() * 1000)
    with _night_lock:
        runs = [r for r in _night_load('mission-runs.json', [])
                if r.get('id') != run.get('id')]
        runs.append(run)
        _night_save('mission-runs.json', runs[-MAX_NIGHT_RUNS_KEPT:])


# The sentence an interrupted night gets. §7: name the cause, say what
# survived, and leave a way forward. Nothing compares against this text —
# `interruptedByRestart` is the flag — so it stays free to be reworded.
# The first clause has to stand alone: missions.jsx renders `lastError`
# cut to 60 characters on the run row, and the hover carries the rest.
NIGHT_RESTART_NOTE = ('the office restarted before this night finished — '
                      'the rounds it had already done are on the record, '
                      'the rest of the night did not run')

# The same fact said to the SCHEDULE rather than to the run, because the two
# containers need different ways forward. The run row is history — there is
# nothing to do about a night that is over. The schedule is the thing that
# was supposed to produce the research, and for a `once` schedule the answer
# is that nobody is going to unless the boss asks again: the card's only
# button is ✕ CANCEL, and `_night_scan` has already flipped `enabled` false.
#
# One sentence, written once, for both readers (the Night Shift card and
# `hq night`). Written separately in each they came out saying the same
# thing differently, which is the office reading two authors on one fact.
NIGHT_RESTART_SCHEDULE_NOTE = (
    'the office restarted before this night finished — the rounds it did '
    'are on the record; schedule it again to pick the topic back up')


def _night_reconcile_interrupted_runs():
    """Close out runs whose process died with the last server.

    `run_mission` creates its record with `finishedAt: 0` and only stamps a real
    timestamp after the iteration loop exits, and `_night_log_run` is called
    PROGRESSIVELY (that is the point — a crash keeps the partial log). So a night
    that was underway when the box was rebooted, the laptop shut, or serve.py
    restarted leaves a row on disk that says finishedAt 0 forever.
    """
    now_ms = int(time.time() * 1000)
    with _night_lock:
        runs = _night_load('mission-runs.json', [])
        changed = False
        orphaned_scheds = set()
        for r in runs:
            if not isinstance(r, dict) or r.get('finishedAt'):
                continue
            r['finishedAt'] = int(r.get('progressAt') or r.get('startedAt') or now_ms)
            r['interruptedByRestart'] = True
            if not r.get('lastError'):
                r['lastError'] = NIGHT_RESTART_NOTE
            if r.get('scheduleId'):
                orphaned_scheds.add(str(r['scheduleId']))
            changed = True
        if changed:
            _night_save('mission-runs.json', runs)
        if orphaned_scheds:
            scheds = _night_load('scheduled-missions.json', [])
            touched = False
            for s in scheds:
                if isinstance(s, dict) and str(s.get('id', '')) in orphaned_scheds:
                    s['lastRunInterrupted'] = True
                    s['lastRunNote'] = NIGHT_RESTART_SCHEDULE_NOTE
                    touched = True
            if touched:
                _night_save('scheduled-missions.json', scheds)


def _night_browser_active():
    return (time.time() - _LAST_UI_ACTIVITY[0]) < 180


def _night_agent_tools(agent_id):
    """What the boss granted this coworker, or None if we could not tell.

    Read straight off disk rather than over _self_call: this is the same
    process that serves /hq/memory/agents, the roster is the file it would
    answer with, and an authorization check should not be able to fail
    because the office is busy answering itself.

    None is deliberate and is NOT the same as []. It means the roster is
    missing or unreadable, or nobody on it has this id — see
    night_runner.may_write_to_vault, which refuses on both and says which.
    """
    if not agent_id:
        return None
    try:
        with open(str(_hq_memory_dir / 'agents.json'), 'r', encoding='utf-8') as f:
            roster = json.load(f)
    except Exception:
        return None
    if not isinstance(roster, list):
        return None
    for a in roster:
        if isinstance(a, dict) and str(a.get('id', '')) == str(agent_id):
            tools = a.get('tools')
            return [str(t) for t in tools] if isinstance(tools, list) else []
    return None


def _night_agent_model(agent_id):
    """The brain a coworker was hired on, '' when it has none of its own."""
    try:
        with open(str(_hq_memory_dir / 'agents.json'), 'r', encoding='utf-8') as f:
            roster = json.load(f)
        return next((str(a.get('model') or '') for a in roster
                     if isinstance(a, dict) and str(a.get('id', '')) == str(agent_id)), '')
    except Exception:
        return ''


def _night_ctx(agent_tools=None, agent_id=''):
    import night_runner as _nr
    # A mission's own ctx outlives its dispatch by up to 4 hours (see
    # run_mission's duration cap). `agent_tools` is this dispatch's
    # snapshot, still passed through for the mission's opening door check
    # and for callers (e.g. _night_post_activity) that have no agentId to
    # re-ask with. `agent_tools_lookup` is what lets a write attempted an
    # hour into the mission ask the roster again instead of trusting that
    # snapshot for the whole run — see NIGHT_RUNNER's NightContext and
    # ## 370 in docs/OFFICE_AS_INTERFACE.md.
    lookup = (lambda: _night_agent_tools(agent_id)) if agent_id else None
    return _nr.NightContext(
        _night_base_url[0] or ('http://127.0.0.1:%d' % PORT),
        api_key=CAFRESOHQ_API_KEY,
        agent_tools=agent_tools,
        agent_tools_lookup=lookup,
        agent_model=_night_agent_model(agent_id) if agent_id else '')


def _night_post_activity(run):
    """Surface a finished run on the shared activity ticker. Deferred while a
    browser is live — the app's merge-by-id load makes concurrent writes mostly
    safe, but last-writer-wins can still clobber, so we only write when nobody
    is watching. The Gazette ingests mission-runs.json regardless."""
    if _night_browser_active():
        return
    try:
        import night_runner as _nr
        ctx = _night_ctx()
        s, raw = _nr._self_call(ctx, 'GET', '/hq/state/activity')
        # A read that FAILED is not a feed that is empty.
        if s != 200:
            return
        cur = json.loads(raw.decode('utf-8', 'replace'))
        # `null` is the handler's own "nothing saved yet" (see _hq_handler's
        # GET: a missing file is 200 + null on purpose), and that genuinely
        # is an empty feed. Anything else non-list is a body we do not
        # understand, and overwriting what we cannot read is the same bug.
        if cur is None:
            cur = []
        elif not isinstance(cur, list):
            return
        entry = {
            'id': 'act_night_%s' % run.get('id', ''),
            'ts': int(time.time() * 1000),
            'agentId': run.get('agentId', ''), 'agentName': run.get('agentName', ''),
            'action': 'night', 'priority': 'attention', 'unread': True,
            'text': 'night shift: %d note(s) on %s' % (
                len(run.get('writes', [])), (run.get('topic') or '')[:60]),
        }
        _nr._self_call(ctx, 'PUT', '/hq/state/activity',
                       body=json.dumps([entry] + cur[:199]))
    except Exception:
        pass


def _night_run_one(sched):
    sid = sched.get('id', '')
    try:
        import night_runner as _nr
        ctx = _night_ctx(_night_agent_tools(sched.get('agentId', '')),
                         agent_id=sched.get('agentId', ''))
        run = _nr.run_mission(ctx, sched, on_progress=_night_log_run,
                               should_abort=lambda: sid in _night_abort)
        _night_log_run(run)
        _night_post_activity(run)
    except Exception as e:
        now_ms = int(time.time() * 1000)
        _night_log_run({
            'id': 'run_%d' % now_ms, 'scheduleId': sid,
            'agentId': sched.get('agentId', ''), 'agentName': sched.get('agentName', ''),
            'topic': sched.get('topic', ''), 'vaultFolder': sched.get('vaultFolder', ''),
            'startedAt': now_ms, 'finishedAt': now_ms, 'iterations': 0, 'writes': [],
            'tokensUsed': 0, 'errors': 1, 'lastError': str(e)[:300],
            'stoppedByBoss': False, 'summary': ''})
    finally:
        _night_running.pop(sid, None)
        _night_abort.discard(sid)


_NIGHT_SCAN_LOCK_STALE_SEC = 60


def _night_scan_lock_path():
    return _night_path('night-scan.lock')


def _night_try_claim_scan():
    """Exclusive, CROSS-PROCESS claim on the scan's pick-mutate-persist step.

    O_CREAT|O_EXCL — the same shape as fs_routes.claim_name — so "is a
    schedule due?" and "I am the one advancing it" are the same syscall.
    Without this, two serve.py processes briefly alive at once (an ordinary
    deploy overlap, or two dev instances) each read scheduled-missions.json,
    each see the same row due, and each dispatch it — both fire, and only
    one of the two nextRunAt advances survives the last-writer-wins save.

    A lock older than _NIGHT_SCAN_LOCK_STALE_SEC is reclaimed rather than
    left to deadlock every scan forever: the section this guards is a few
    lines of pure Python with no I/O to an LLM (the mission itself now
    starts AFTER the lock is released — see _night_scan), so it is never
    legitimately held anywhere near that long, and a lock that old can only
    mean the process that created it is gone.
    """
    p = _night_scan_lock_path()
    for _ in range(2):   # second pass only runs after reclaiming a stale lock
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
            os.close(fd)
            return True
        except FileExistsError:
            try:
                age = time.time() - p.stat().st_mtime
            except OSError:
                return False   # someone else just released it mid-check
            if age <= _NIGHT_SCAN_LOCK_STALE_SEC:
                return False   # a live process holds it — try again next scan
            try:
                p.unlink()
            except OSError:
                pass
    return False


def _night_release_scan_lock():
    try:
        _night_scan_lock_path().unlink()
    except OSError:
        pass


def _night_scan():
    now_ms = int(time.time() * 1000)
    with _night_lock:
        if _night_running:
            return   # one mission at a time — keeps provider usage sane
        if not _night_try_claim_scan():
            return   # another process is mid-scan (or a deploy overlap) — wait it out
        try:
            scheds = _night_load('scheduled-missions.json', [])
            fire_sched = None
            for s in scheds:
                if not s.get('enabled'):
                    continue
                if int(s.get('nextRunAt', 0) or 0) > now_ms:
                    continue
                sid = str(s.get('id', ''))
                s['lastRunAt'] = now_ms
                s.pop('lastRunInterrupted', None)
                s.pop('lastRunNote', None)
                if s.get('recurrence') == 'daily':
                    nxt = int(s.get('nextRunAt', now_ms) or now_ms)
                    # Advance by one LOCAL calendar day at a FIXED local hour,
                    # not a chained fixed 86,400,000ms offset. The schedule's
                    # time-of-day (e.g. missions.jsx's default "2:00 AM") is a
                    # local wall-clock hour, and a constant ms offset does not
                    # preserve that across a DST transition — a day with a
                    # spring-forward or fall-back in it is 23 or 25 real hours
                    # long locally, not 24. Chaining +86_400_000 silently
                    # drifted the anchor by exactly one hour at every DST
                    # boundary, forever, with the Night Shift card still
                    # showing a plausible-looking (but now wrong) "next: ..."
                    # time. The intended hour/minute is captured ONCE, the
                    # first time this schedule is seen, and reused on every
                    # advance — re-deriving it from `nxt` itself each time
                    # would still drift, because `nxt` gets forced onto a
                    # different hour on whichever single calendar day the
                    # target hour doesn't exist (spring-forward) or is
                    # ambiguous (fall-back), and reading the hour back off
                    # that one shifted value would lock the schedule onto the
                    # shifted hour for good. time.mktime normalizes an
                    # overflowed tm_mday (next month/year) the same way C
                    # does, and tm_isdst=-1 lets it resolve DST correctly for
                    # the new date.
                    if 'dailyHour' not in s:
                        lt0 = time.localtime(nxt / 1000)
                        s['dailyHour'], s['dailyMinute'] = lt0.tm_hour, lt0.tm_min
                    while nxt <= now_ms:
                        lt = time.localtime(nxt / 1000)
                        nxt = int(time.mktime((
                            lt.tm_year, lt.tm_mon, lt.tm_mday + 1,
                            s['dailyHour'], s['dailyMinute'], 0, 0, 0, -1,
                        )) * 1000)
                    s['nextRunAt'] = nxt
                else:
                    s['enabled'] = False
                fire_sched = dict(s)
                break   # one mission at a time
            if fire_sched is not None:
                # Persist the advanced nextRunAt/enabled/lastRunAt BEFORE the mission actually
                # starts, not after.
                _night_save('scheduled-missions.json', scheds)
                sid = str(fire_sched.get('id', ''))
                _night_running[sid] = True
                threading.Thread(target=_night_run_one, args=(fire_sched,),
                                 daemon=True, name='night-%s' % sid).start()
        finally:
            _night_release_scan_lock()


def _night_loop():
    while True:
        time.sleep(30)
        try:
            _night_scan()
        except Exception as e:
            print('[night] scan error:', e)


# Before the scheduler thread, not after: the first scan can start a new run
# and log it, and this must only ever see rows written by a PREVIOUS process.
try:
    _night_reconcile_interrupted_runs()
except Exception as _e:      # a bad run log must never stop the server booting
    print('[night] reconcile error:', _e)

threading.Thread(target=_night_loop, daemon=True, name='night-shift').start()


# ── Server-owned runs (runs.py) ──────────────────────────────────────────────
# A job that lives here instead of in the tab that started it. The engine is
# handed the night runner's own brain, tool grammar and vault permission
# checks, so a run can read, search, fetch and file notes, and nothing else:
# no shell, no publishing, no money. Same rules as the night shift, by the
# same code.
_RUN_TOOLS_TEXT = '\n'.join([
    'You can act by writing ONE of these on its own line, then stopping to wait for the result:',
    '  [VAULT_SEARCH: <query>]   search the Library',
    '  [VAULT_READ: <path>]      read a note',
    '  [VAULT_NEW: <folder>/<name>.md]\n<the note>\n[/VAULT_NEW]      file a new note',
    '  [VAULT_APPEND: <path>]\n<text>\n[/VAULT_APPEND]      add to a note',
    '  [FILE_READ: <path>]       read a project file',
    '  [DIR_LIST: <path>]        list a folder',
    '  [BROWSER_FETCH: <url>]    read a web page',
    '%s',
    'One action per reply. When the job is done, answer in plain words with no action.',
    'Filing a note is an action, not a sentence: only say a note is saved after its result comes back.',
    'You cannot run commands, publish, or move money here. If the job needs that, say so plainly.',
])


# The coworker's skills, notes and connectors (coworker_kit.py), by the same kind
# of marker. Nobody is there to say yes, so what would ask is not done.
_KIT_MARK = _re.compile(r'\[\s*TOOLBOX\s*:\s*([^\]\n]+)\]\s*\n([\s\S]*?)\n?\[\s*/\s*TOOLBOX\s*\]', _re.I)


def _kit_brief(agent_id):
    try:
        return _kit.brief(agent_id) + '\n\n' + _kit.marker_text(agent_id)
    except Exception as e:       # a Library that is down must not stop the work
        print('[kit] no brief: %s: %s' % (type(e).__name__, e))
        return ''


def _runs_ctx(agent_id):
    return _night_ctx(_night_agent_tools(agent_id) if agent_id else None, agent_id=agent_id)


def _runs_system(agent_id, agent_name):
    import night_runner as _nr
    ctx = _runs_ctx(agent_id)
    persona = ('You are %s, a coworker in a CafresoHQ office. You work in small, checked steps '
               'and say plainly what you did and what you could not do.') % (agent_name or 'a coworker')
    search = '  [SEARCH: <query>]         search the web' if ctx.brave_key else ''
    parts = [persona, _RUN_TOOLS_TEXT % search, _kit_brief(agent_id)]
    try:
        mem = _nr.memory_summary(ctx)
    except Exception:
        mem = ''
    if mem:
        parts.append(mem)
    return '\n\n'.join(p for p in parts if p)


def _runs_busy():
    # A job with no screen attached is still the office working. Without
    # this the fleet's idle check (GET /idle) sees a quiet office and stops
    # the container in the middle of the job.
    _LAST_ACTIVITY[0] = time.time()


def _runs_ask(agent_id, messages, max_tokens, on_token=None):
    """→ (text, tokens, note). The note is '' unless a backup brain answered."""
    import night_runner as _nr
    _runs_busy()
    ctx = _runs_ctx(agent_id)
    text, used = _nr.llm_call(ctx, messages, max_tokens=max_tokens, on_token=on_token)
    return text, used, ctx.brain_note


def _runs_finished(run):
    # Stopping a job is the boss's own doing, and needs no alert.
    if run['status'] != 'cancelled':
        _alerts.tell('done' if run['status'] == 'done' else 'stuck', run['agentName'], run['id'])


def _runs_find_tool(text):
    import night_runner as _nr
    hit = _nr.find_first_tool(text)
    m = _KIT_MARK.search(_nr.mask_reasoning(text))
    return ('TOOLBOX', m.group(1), m.group(2), m.span()) if m and (hit is None or m.start() < hit[3][0]) else hit


def _runs_run_tool(agent_id, name, arg, body):
    import night_runner as _nr
    _runs_busy()
    if name == 'TOOLBOX':
        try:
            args = json.loads((body or '').strip() or '{}', strict=False)
        except ValueError:
            return 'Not done: the arguments were not valid JSON.', False, None
        text, failed = _kit.do((arg or '').strip(), args, agent_id)
        return text, not failed, None
    result = _nr.run_tool(_runs_ctx(agent_id), name, arg, body)
    if name in ('VAULT_NEW', 'VAULT_APPEND'):
        ok = _nr.vault_write_status(result) is None
        return result, ok, ((arg or '').strip() if ok else None)
    return result, True, None


def _runs_check(replies, writes):
    """What the run said that its own log does not back."""
    import night_runner as _nr
    said = _nr.mask_reasoning('\n'.join(replies))
    reached = _nr.find_unsupported_tool(said)
    if reached:
        return _nr.night_cannot_sentence(reached) or 'reached for something it cannot do here'
    if _nr._CLAIMS_A_PUBLISH_RE.search(said):
        return 'said it published, but nothing went live'
    if not writes and _nr._CLAIMS_A_WRITE_RE.search(said):
        return 'said it saved a note, nothing reached the vault'
    return ''


def _runs_error(e):
    import night_runner as _nr
    return _nr.brain_cause(e)


# Phones: who is paired, and where their alerts go. CAFRESOHQ_PUSH_URL is the
# relay that holds Apple's sending key; with none set, alerts are off.
import phone as _phone
_devices = _phone.Devices(_hq_state_dir / 'devices.json')
_alerts = _phone.Alerts(_devices, os.environ.get('CAFRESOHQ_PUSH_URL', ''))

import runs as _runs_mod
_runs = _runs_mod.Engine(_runs_mod.Store(_hq_state_dir / 'runs'), _runs_system, _runs_ask,
                         _runs_find_tool, _runs_run_tool, check=_runs_check, error_text=_runs_error,
                         ask_live=_runs_ask, on_finish=_runs_finished)
try:
    _runs.reconcile()
except Exception as _e:      # a bad run file must never stop the server booting
    print('[runs] reconcile error:', _e)


# ── Memory, skills and connectors (coworker_kit.py) ──────────────────────────
class _KitLibrary(object):
    """The Library for coworker_kit, whichever backend it is on. A folder is
    read directly, which is quicker than asking ourselves for each note."""

    def _ask(self, method, path, body=None):
        import night_runner as _nr
        return _nr._self_call(_night_ctx(), method, path, body=body)

    def _here(self):
        return library._vault_backend == 'fs' and bool(library._vault_root)

    def near(self):
        """Whether reading a lot of files is quick."""
        return self._here()

    def paths(self):
        if self._here():
            root, out = pathlib.Path(library._vault_root), {}
            for top in ('Agents', 'Skills'):
                for d, dirs, files in os.walk(str(root / top)):
                    dirs[:] = [x for x in dirs if not x.startswith('.')]
                    for f in files:
                        full = os.path.join(d, f)
                        if not f.startswith('.') and not os.path.islink(full):
                            try:
                                out[os.path.relpath(full, str(root)).replace(os.sep, '/')] = os.stat(full).st_mtime_ns
                            except OSError:
                                pass
            return out
        s, raw = self._ask('GET', '/vault/list')
        if s != 200:
            raise OSError('the Library did not answer (%s)' % s)
        return {f['path']: f.get('mtime') or 0 for f in json.loads(raw).get('files') or []
                if f['path'].startswith(('Agents/', 'Skills/'))}

    def read(self, path):
        if self._here():
            try:
                return library._vault_resolve(path).read_text('utf-8', 'replace')
            except (FileNotFoundError, IsADirectoryError, ValueError):
                return None
        s, raw = self._ask('GET', '/vault/note?path=' + urllib.parse.quote(path))
        if s == 404:
            return None
        if s != 200:
            raise OSError('the Library did not answer (%s)' % s)
        return raw.decode('utf-8', 'replace')

    def write(self, path, text):
        s, raw = self._ask('PUT', '/vault/note?mode=write&path=' + urllib.parse.quote(path), body=text)
        if s != 200:
            raise OSError('the Library did not take it (%s)' % s)

    def delete(self, path):
        s, raw = self._ask('DELETE', '/vault/note?path=' + urllib.parse.quote(path))
        if s not in (200, 204, 404):
            raise OSError('the Library did not remove it (%s)' % s)


def _kit_roster():
    try:
        with open(str(_hq_memory_dir / 'agents.json'), 'r', encoding='utf-8') as f:
            roster = json.load(f)
        return roster if isinstance(roster, list) else []
    except (OSError, ValueError):
        return []


import coworker_kit as _coworker_kit
_kit = _coworker_kit.Kit(_hq_state_dir, _KitLibrary(), _kit_roster, lambda n: _runs.list(n),
                         lambda payload: _new_approval(payload), lambda aid: _withdraw_approval(aid))
atexit.register(_kit.close)


# ── The workbench (workbench.py) ─────────────────────────────────────────────
# Jobs with a real folder, for any AI. Same run files, same /runs routes; the
# approvals land in the same list as the Claude Code hook's, so a job can be
# answered from the tray, the bell or the watch as well as from its own page.
if not _ALLOWED_DIRS_EXPLICIT:
    first_run.restore_folder(_hq_state_dir, _cafresohq_allowed_dirs)


def _work_home():
    if not _cafresohq_allowed_dirs:
        return ''
    top = _cafresohq_allowed_dirs[0]
    return top if top == first_run.other_folder() else os.path.join(top, 'CafresoHQ')


def _work_drop_approval(aid, why='the job no longer needs an answer'):
    with _approvals_lock:
        e = _approvals_pending.pop(aid, None)
        if e and e['decision'] is None:
            e['decision'], e['reason'] = 'deny', why
            _remember_resolution(e, expired=True)


import workbench as _workbench
_bench = _workbench.Bench(_runs.store, _drivers.get, _within_allowed_dirs, _work_home,
                          lambda payload: _new_approval(payload), _work_drop_approval,
                          lambda: list(_cafresohq_allowed_tools), _runs_busy,
                          lambda agent, cwd: _computer_for_cli(agent, cwd, job=True),
                          lambda rid: _mcp_line({'CAFRESOHQ_JOB': rid}),
                          lambda cwd, access, ask: _icp_apps.tools(cwd, access, ask),
                          kit=_kit, kit_for_cli=lambda agent, look: _kit_for_cli(agent, look))
_bench.machine = lambda agent='': '' if not _os_tools_live() else \
    _os_tools.about(agent) if agent else _os_tools.for_jobs()

# Many jobs at once, jobs that wait or repeat, agents that hand work on (crew.py).
import crew as _crew_mod
_crew = _crew_mod.Crew(_hq_state_dir, _bench, _runs, lambda: list(_drivers.DRIVERS.values()), _runs_busy,
                       lambda kind, name, rid: _alerts.tell(kind, name, rid))


def _job_tools(rid, job, drv, model, ask, crews=_bench.more_tools):
    """What the crew gives a job, and the web (web_tools.py). Addresses the
    person wrote open without asking; ones in a brief another agent wrote do not."""
    firsts = [evs[0] for evs in _bench._history(rid)]
    said = '\n'.join(f.get('prompt') or '' for f in firsts if not f.get('hops') and not f.get('helperOf'))
    more = crews(rid, job, drv, model, ask)
    more.update((t['function']['name'], (t, run))
                for t, run in web_tools.for_job(said, ask, _workbench.Refused, web_tools.brave_key))
    return more


_bench.more_tools = _job_tools


# ── Apps for the Internet Computer (icp_apps.py; docs/ICP_APPS.md) ───────────
def _icp_job_status(rid):
    if rid in _bench.running():
        return 'running'
    try:
        return (_runs.store.events(rid)[-1:] or [{}])[0].get('status') or ''
    except KeyError:
        return ''


import icp_apps as _icp
_icp_apps = _icp.IcpApps(_hq_state_dir, _work_home, _within_allowed_dirs, _bench.start, _icp_job_status, _bench.busy,
                         lambda payload: _new_approval(payload), _work_drop_approval, _runs_busy)


# ── Obsidian.Computer (desk.py; docs/OBSIDIAN_DESK.md) ───────────────────────
# A web page that may borrow this office's AI. Its addresses are kept apart
# from _app_origins on purpose: an address in that list may open a terminal.
import desk as _desk
_desk_origins = _desk.origins(os.environ.get('CAFRESOHQ_DESK_ORIGINS', ''))
_desk_on = os.environ.get('CAFRESOHQ_DESK', '').strip().lower() not in ('0', 'off', 'no', 'false')
_desks = _desk.Desks(_hq_state_dir / 'desks.json', lambda payload: _new_approval(payload),
                     lambda aid: _work_drop_approval(aid, 'the desktop stopped waiting for this'))
_desk_talk = _desk.Talk(_drivers.get)
_desk_apps = _desk.Apps(_work_home, _within_allowed_dirs)


# Operator status moved with it: /gap/status and /news/status on this server
# proxy the worker's status listener (WORKER_STATUS_URL, default
# http://127.0.0.1:8788).
_WORKER_STATUS_URL = os.environ.get(
    'WORKER_STATUS_URL', 'http://127.0.0.1:8788').rstrip('/')


# ---- External approvals (Claude Code PreToolUse hook bridge) ---------------
# When the local `claude` CLI is wired to call our approval hook, each tool
# invocation it wants to make blocks on a long-poll against this server. We
# park the request here, surface it in the HQ UI's ApprovalTray, and signal
# the waiting hook process when the boss clicks APPROVE / REJECT.
#
# Single-process, thread-safe. Entries auto-expire so a closed terminal
# doesn't leak forever in the tray.
_approvals_lock = threading.Lock()
_approvals_pending = {}   # id -> dict (see _new_approval)
_APPROVAL_TTL_SEC = 30 * 60

# WHY an entry left the pending list.
_approvals_resolved = {}   # id -> {'id','ts','decision','reason','expired'}
_APPROVALS_RESOLVED_CAP = 200

def _remember_resolution(entry: dict, expired: bool):
    """Record how a pending approval ended. Call with _approvals_lock held."""
    _approvals_resolved[entry['id']] = {
        'id': entry['id'],
        'ts': time.time(),
        'decision': entry['decision'] or 'deny',
        'reason': str(entry.get('reason') or '')[:400],
        'expired': bool(expired),
    }
    while len(_approvals_resolved) > _APPROVALS_RESOLVED_CAP:
        _approvals_resolved.pop(next(iter(_approvals_resolved)), None)

def _new_approval(payload: dict) -> dict:
    aid = 'ce_' + uuid.uuid4().hex[:10]
    entry = {
        'id': aid,
        'ts': time.time(),
        'tool': str(payload.get('tool') or '')[:80],
        'input': payload.get('input') or {},
        'cwd': str(payload.get('cwd') or '')[:400],
        'agent': str(payload.get('agent') or 'claude-code')[:60],
        'sessionId': str(payload.get('sessionId') or '')[:80],
        'summary': str(payload.get('summary') or '')[:400],
        'decision': None,           # 'allow' | 'deny' | None
        'reason': '',
        'event': threading.Event(),
        'ttl': payload.get('ttl') or _APPROVAL_TTL_SEC,
    }
    with _approvals_lock:
        _approvals_pending[aid] = entry
    _alerts.tell('needs_you', entry['agent'])
    return entry

def _gc_approvals():
    """Drop entries older than TTL with no decision — terminal probably went away."""
    now = time.time()
    with _approvals_lock:
        # A computer tool runs only while its coworker is still waiting for it,
        # so a request whose coworker has gone would be a stamp on nothing.
        gone = {k for k, e in _approvals_pending.items()
                if e['decision'] is None and now - e.get('lastPoll', now) > 90}
        stale = [k for k, e in _approvals_pending.items()
                 if k in gone or (e['decision'] is None and now - e['ts'] > e.get('ttl', _APPROVAL_TTL_SEC))]
        for k in stale:
            e = _approvals_pending.pop(k, None)
            if e:
                e['decision'] = 'deny'
                e['reason'] = ('the coworker stopped waiting for this' if k in gone
                               else 'expired (no human present)')
                _remember_resolution(e, expired=True)
                e['event'].set()


# ---- Computer tools (os_tools.py; docs/COMPUTER_TOOLS.md) --------------------
def _withdraw_approval(aid):
    with _approvals_lock:
        _approvals_pending.pop(aid, None)

_os_tools = os_tools.OsTools(
    _cafresohq_allowed_dirs, _hq_state_dir, os.path.dirname(os.path.abspath(__file__)),
    _new_approval, _withdraw_approval, os_root.Door(), lambda: [PORT],
    lambda: _roster()) if os_tools.switched_on() else None

def _roster():
    """The coworkers, as the office last saved them. [] when there is no list."""
    try:
        with open(str(_hq_memory_dir / 'agents.json'), 'r', encoding='utf-8') as f:
            found = json.load(f)
    except (OSError, ValueError):
        return []
    return found if isinstance(found, list) else []


# Who has access is asked on every computer, also where the computer tools are off.
_access = _os_tools or os_tools.OsTools([], _hq_state_dir, '.', None, None, roster=lambda: _roster())


def _os_tools_live():
    """The computer tools when they are on AND this machine can hold them."""
    return _os_tools if _os_tools and not _os_tools.problem() else None

_OFFICE_SCHEME = 'http'     # main() makes this https when it serves TLS

def _kit_for_cli(agent, look=False):
    """How a brain with MCP reaches this coworker's skills, notes and connectors."""
    return {'command': sys.executable,
            'args': [os.path.join(os.path.dirname(os.path.abspath(__file__)), 'os_mcp.py')],
            'env': {'CAFRESOHQ_HQ_URL': f'{_OFFICE_SCHEME}://127.0.0.1:{PORT}', 'CAFRESOHQ_TOOLS': 'kit',
                    'CAFRESOHQ_AGENT': agent, 'CAFRESOHQ_LOOK': '1' if look else ''}}


def _computer_for_cli(agent, cwd, job=False):
    """How a brain with MCP reaches the computer tools; None when they are off.
    No key in here: this ends up on a command line. os_mcp.py inherits it."""
    if not _os_tools_live():
        return None
    return _mcp_line({'CAFRESOHQ_AGENT': agent, 'CAFRESOHQ_CWD': cwd or '', **({'CAFRESOHQ_HOME_JOB': '1'} if job else {})})


def _mcp_line(env):
    return {'command': sys.executable,
            'args': [os.path.join(os.path.dirname(os.path.abspath(__file__)), 'os_mcp.py')],
            'env': {'CAFRESOHQ_HQ_URL': f'{_OFFICE_SCHEME}://127.0.0.1:{PORT}', **env}}


# ---- CafresoHQ OS (cos/, docs/os/CONTRACTS.md) ---------------------------------
# The OS pieces never import this file. What they may use is lent to them here.
import cos as _cos_mod
_cos = _cos_mod.Kernel(_hq_state_dir, _cos_mod.Office(
    bench=_bench, crew=_crew, runs=_runs, drivers=_drivers,
    new_approval=lambda payload: _new_approval(payload), drop_approval=_withdraw_approval,
    tell=lambda kind, name, rid='': _alerts.tell(kind, name, rid),
    allowed_dirs=lambda: list(_cafresohq_allowed_dirs), within_allowed=_within_allowed_dirs,
    os_tools=lambda: _os_tools_live(), port=lambda: PORT, scheme=lambda: _OFFICE_SCHEME,
    root=os.path.dirname(os.path.abspath(__file__)))).load()


def _computer_guard(agent, computer):
    """What the office tells a command-line brain about its hands, before the
    coworker's own brief."""
    if computer:
        return (f'You are {agent}, an HQ coworker with computer access. Use the cafreso-computer tools '
                'for files, commands, programs, packages and settings on this machine. The tools that '
                'need the person\'s yes ask for it themselves: call them and wait. If the answer is no, '
                'stop and say so.')
    return (f'You are {agent}, an elevated HQ agent with computer access. '
            f'You are restricted to these directories: {", ".join(_cafresohq_allowed_dirs)}. '
            'When you intend to perform an action with side effects, first emit '
            '[NEEDS_APPROVAL: <one-line description>] and stop until the boss replies.')


# A fleet container has no persistent volume: `/data/hq-state` — every task,
# receipt, workflow, chat and memory file the office PUT to /hq/* — dies with
# the container, and a fleet roll (delete + provision) IS a container death.
# Only the vault in Object Storage survives one.
_HQ_MIRROR_ROOT = '.hq-state/'
_HQ_MIRROR_DELAY = float(os.environ.get('CAFRESOHQ_HQ_MIRROR_DELAY', '2') or 2)
_hq_mirror_lock = threading.Lock()
_hq_mirror_pending: dict = {}          # (scope, name) -> bytes, latest wins
_hq_mirror_timer = None
_hq_mirror_stats = {'mirrored': 0, 'failed': 0, 'last_error': '',
                    'restored': 0, 'restore_error': ''}
_hq_restore_done = threading.Event()
_hq_restore_done.set()   # cleared by __main__ only while a restore is running


def _hq_mirror_enabled() -> bool:
    return bool(library._vault_backend == 'oci' and library._oci_vault_namespace
                and library._oci_vault_bucket)


def _hq_mirror_key(scope: str, name: str) -> str:
    return library._oci_obj_key(_HQ_MIRROR_ROOT + scope + '/' + name + '.json')


def _hq_mirror_flush() -> None:
    global _hq_mirror_timer
    with _hq_mirror_lock:
        batch = dict(_hq_mirror_pending)
        _hq_mirror_pending.clear()
        _hq_mirror_timer = None
    if not batch:
        return
    try:
        cli = library._oci_object_client()
    except Exception as e:
        with _hq_mirror_lock:
            _hq_mirror_stats['failed'] += len(batch)
            _hq_mirror_stats['last_error'] = str(e)[:200]
        print(f'[hq-mirror] client unavailable: {e}')
        return
    for (scope, name), body in batch.items():
        try:
            cli.put_object(library._oci_vault_namespace, library._oci_vault_bucket,
                           _hq_mirror_key(scope, name), body,
                           content_type='application/json')
            with _hq_mirror_lock:
                _hq_mirror_stats['mirrored'] += 1
        except Exception as e:
            with _hq_mirror_lock:
                _hq_mirror_stats['failed'] += 1
                _hq_mirror_stats['last_error'] = str(e)[:200]
            print(f'[hq-mirror] put {scope}/{name} failed: {e}')


def _hq_mirror_schedule(scope: str, name: str, body: bytes) -> None:
    """Queue one /hq write for the bucket. Debounced: a burst of saves to the
    same name (every keystroke in a note, every tick of a workflow) costs one
    put_object, carrying the newest body."""
    global _hq_mirror_timer
    if not _hq_mirror_enabled():
        return
    with _hq_mirror_lock:
        _hq_mirror_pending[(scope, name)] = body
        if _hq_mirror_timer is None:
            t = threading.Timer(_HQ_MIRROR_DELAY, _hq_mirror_flush)
            t.daemon = True
            _hq_mirror_timer = t
            t.start()


def _hq_state_restore_from_bucket() -> None:
    """Boot-time restore. For each scope whose directory holds no JSON yet,
    pull every mirrored file back. Sets _hq_restore_done whatever happens so
    a bucket outage delays the first /hq answer, never blocks it."""
    try:
        if not _hq_mirror_enabled():
            return
        for scope, base in (('state', _hq_state_dir), ('memory', _hq_memory_dir)):
            try:
                if base.exists() and any(base.glob('*.json')):
                    continue                      # disk wins
                cli = library._oci_object_client()
                prefix = library._oci_obj_key(_HQ_MIRROR_ROOT + scope + '/')
                resp = cli.list_objects(library._oci_vault_namespace, library._oci_vault_bucket,
                                        prefix=prefix, fields='name', limit=1000)
                names = [o.name for o in (resp.data.objects or [])]
                base.mkdir(parents=True, exist_ok=True)
                for key in names:
                    rel = key[len(prefix):]
                    if not _re.match(r'^[\w\-]+\.json$', rel):
                        continue
                    try:
                        body = cli.get_object(library._oci_vault_namespace,
                                              library._oci_vault_bucket, key).data.content
                        json.loads(body.decode('utf-8'))
                    except Exception as e:
                        print(f'[hq-mirror] restore skipped {rel}: {e}')
                        continue
                    import tempfile as _tf
                    tfd, tmp = _tf.mkstemp(dir=str(base), prefix='.' + rel + '.',
                                           suffix='.tmp')
                    try:
                        with os.fdopen(tfd, 'wb') as fh:
                            fh.write(body)
                            fh.flush()
                            os.fsync(fh.fileno())
                        os.replace(tmp, base / rel)
                    except Exception:
                        try: os.unlink(tmp)
                        except OSError: pass
                        raise
                    with _hq_mirror_lock:
                        _hq_mirror_stats['restored'] += 1
            except Exception as e:
                with _hq_mirror_lock:
                    _hq_mirror_stats['restore_error'] = str(e)[:200]
                print(f'[hq-mirror] restore of {scope} failed: {e}')
        if _hq_mirror_stats['restored']:
            print(f"[hq-mirror] restored {_hq_mirror_stats['restored']} office "
                  f"file(s) from the bucket")
    finally:
        _hq_restore_done.set()

# Fleet identity (set by fleet-manager when provisioning the container)
_fleet_mode      = os.environ.get('CAFRESOHQ_FLEET_MODE', 'local').strip()
_fleet_user_principal = os.environ.get('USER_PRINCIPAL', '').strip()

# Uptime tracking for /health
_server_start_time = time.time()



# The page's own files (Handler._send_static).
_HASHED_NAME = re.compile(r'-[0-9a-f]{10}\.(js|css)$')     # build_ui_bundle.mjs, writeHashed
_STATIC_TEXT = ('text/', 'application/javascript', 'application/json', 'application/manifest', 'image/svg')
_PACKED = {}         # content hash -> gzipped bytes


def _packed(digest, data):
    if digest not in _PACKED:
        if len(_PACKED) > 40:      # a few builds' worth; only --watch gets here
            _PACKED.clear()
        _PACKED[digest] = gzip.compress(data, 6, mtime=0)
    return _PACKED[digest]


class Handler(http.server.SimpleHTTPRequestHandler):
    # HTTP/1.0 + Connection: close gives us read-until-close streaming,
    # which is exactly what SSE needs without fighting chunked encoding.
    protocol_version = 'HTTP/1.0'

    # RFC 6455 WebSocket handshake magic GUID — concatenated with the client's
    # Sec-WebSocket-Key and SHA-1'd to form Sec-WebSocket-Accept. Used by the
    # /terminal/pty upgrade handler.
    _WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

    _keep = ''       # this answer's Cache-Control, when it may be kept

    def end_headers(self):
        if _desk.is_desk(self.path):
            return self._desk_headers()
        # Nothing is kept by the browser unless _send_static said so: answers
        # here are the office's current state, and the page itself names the
        # build to load.
        if self._keep:
            self.send_header('Cache-Control', self._keep)
        else:
            self.send_header('Cache-Control', 'no-store, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
        # CORS — only ALLOWLISTED app origins (the SvelteKit frontend + canister
        # UI shell, see _app_origins) get credentialed cross-origin access. Any
        # other origin gets a credential-less '*' (a browser cannot send cookies
        # with ACAO:'*'), so a malicious site can't read this container's
        # cookie-authenticated responses cross-origin (the hq_session is
        # SameSite=None, so it WOULD otherwise ride along). Public probes like
        # /health still work for anyone.
        try:
            origin  = self.headers.get('Origin', '') if hasattr(self, 'headers') else ''
            allowed = bool(origin) and origin in self._app_origins()
        except Exception:
            origin, allowed = '', False
        if allowed:
            self.send_header('Access-Control-Allow-Origin', origin)
            self.send_header('Access-Control-Allow-Credentials', 'true')
            self.send_header('Access-Control-Expose-Headers', _EXPOSED_HEADERS)
        elif not self.path.split('?', 1)[0].startswith(_HOST_DATA_PREFIXES):
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Expose-Headers', _EXPOSED_HEADERS)
        # The reasoning above — "a browser cannot send cookies with ACAO:'*', so a
        # malicious site can't read this container's cookie-authenticated responses" —
        # is sound for routes that need credentials, and has a hole exactly where they
        # don't.
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers',
                         'Content-Type, Authorization, X-User-Principal, X-Hq-Principal, X-API-Key, '
                         'anthropic-version, x-api-key, X-Vault-Format, X-Brave-Key')
        self.send_header('Access-Control-Max-Age', '86400')
        self.send_header('Vary', 'Origin, Accept-Encoding' if self._keep else 'Origin')
        super().end_headers()

    # ---- Obsidian.Computer (desk.py) ---------------------------------------
    def _desk_known(self):
        """The desktop's own page, in a browser on this computer. A hosted
        office is reached through its gateway and has no such caller."""
        return (_fleet_mode not in ('oci-fleet', 'fleet')
                and _desk.known(self.headers, self.client_address[0], _desk_origins))

    def _desk_headers(self):
        """/desk answers one list of pages, without cookies, and nobody else."""
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Vary', 'Origin')
        if self._desk_known():
            self.send_header('Access-Control-Allow-Origin', self.headers['Origin'])
            if self.command == 'OPTIONS':
                self.send_header('Access-Control-Allow-Methods', 'GET, POST, DELETE')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type, ' + _desk.HEADER)
                self.send_header('Access-Control-Max-Age', '600')
                if self.headers.get('Access-Control-Request-Private-Network') == 'true':
                    self.send_header('Access-Control-Allow-Private-Network', 'true')
        super().end_headers()

    def _desk_route(self, method):
        """/desk/*: everything a paired Obsidian.Computer may ask this office.

        It has its own gate, not the office's key: the key is for people who
        may use a terminal here, and this caller may not."""
        path, _, query = self.path.partition('?')
        origin = self.headers.get('Origin') or ''
        if not self._desk_known():
            return self._send_json(403, {'error': 'not allowed'})
        if method == 'OPTIONS':
            self.send_response(204)
            self.send_header('Content-Length', '0')
            return self.end_headers()
        if not _desk_on:
            return self._send_json(403, {'error': 'This office is set not to lend its AI to Obsidian.Computer.', 'code': 'off'})
        try:
            body = {}
            if method == 'POST':
                size = self.headers.get('Content-Length') or ''
                most = _desk.APP_BODY if path == '/desk/apps' else _desk.CHAT_BODY
                if not size.isdigit() or int(size) > most:
                    raise _desk.DeskError(413, 'That is too long for the office.')
                self.connection.settimeout(30)
                try:
                    body = json.loads(self.rfile.read(int(size)).decode('utf-8'))
                except (ValueError, RecursionError):
                    body = None
                if not isinstance(body, dict):
                    raise _desk.DeskError(400, 'The office could not read that.')
            call = (method, path)
            if call == ('POST', '/desk/pair'):
                return self._send_json(200, {'id': _desks.ask(origin, body.get('code'))})
            ask_id = urllib.parse.parse_qs(query).get('id', [''])[0]
            if call == ('GET', '/desk/pair'):
                return self._send_json(200, _desks.answer(ask_id, origin))
            if call == ('DELETE', '/desk/pair') and ask_id:
                _desks.withdraw(ask_id, origin)
                return self._send_json(200, {'ok': True})
            me = _desks.check(self.headers.get(_desk.HEADER), origin)
            if call == ('GET', '/desk/hello'):
                return self._send_json(200, {'office': True, 'name': 'CafresoHQ', 'version': _OFFICE_VERSION,
                                             'desk': _desk.VERSION, 'paired': bool(me)})
            if not me:
                raise _desk.DeskError(401, 'This desktop is not connected to the office. Connect it again.')
            if call == ('DELETE', '/desk/pair'):
                _desks.remove(me['id'])
                return self._send_json(200, {'ok': True})
            if call == ('GET', '/desk/brains'):
                return self._send_json(200, {'brains': _desk_talk.brains()})
            if call == ('POST', '/desk/chat'):
                return self._desk_chat(_desk_talk.chat(body))
            if call == ('POST', '/desk/apps'):
                folder = _desk_apps.save(body)
                _icp_apps.take(folder, _desk._line(body.get('name'), 60), _desk.asks_for(body.get('can')))
                return self._send_json(200, {'folder': folder})
            if call == ('GET', '/desk/apps/status'):
                try:
                    return self._send_json(200, _icp_apps.for_desk(urllib.parse.parse_qs(query).get('folder', [''])[0]))
                except KeyError:
                    raise _desk.DeskError(404, 'Your office does not have that app.')
            raise _desk.DeskError(404, 'not found')
        except _desk.DeskError as e:
            return self._send_json(e.status, {'error': str(e)})
        except OSError:
            self.close_connection = True      # the page went away mid-sentence

    def _desk_chat(self, chat):
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.end_headers()
            for ev in chat:
                # The empty comment is how the office notices nobody is there.
                self.wfile.write(b': \n\n' if ev is None else b'data: ' + json.dumps(ev).encode('utf-8') + b'\n\n')
                self.wfile.flush()
        finally:
            chat.close()

    def _route(self):
        for prefix, target in ROUTES.items():
            if self.path.startswith(prefix):
                return prefix, target
        return None, None

    def _api_key_ok(self):
        """Bearer-key gate (see CAFRESOHQ_API_KEY). A request to a protected
        prefix must present the key via the X-API-Key header or a ?k= query param
        (for WebSocket handshakes). Public paths (static UI, /health, /idle) are
        exempt.

        A hosted office sits behind the gateway (Caddy), which signs the member
        in and names them in X-Hq-Principal. That header is believed only as
        _from_gateway describes; anyone can type one.

        With no key configured the protected prefixes are restricted to LOOPBACK
        callers rather than opened to everyone. These routes are RCE- and
        write-equivalent (/tools/exec runs a shell, /terminal spawns a PTY), so
        an unset key must not mean "anyone on the network may run commands" — the
        common case of binding 0.0.0.0 on a shared or café LAN would otherwise
        hand the host to any peer. Loopback stays open so local development needs
        no configuration."""
        path = self.path.split('?', 1)[0]
        if not path.startswith(_KEY_PROTECTED_PREFIXES):
            return True
            
        if self._from_gateway():
            return True

        if not CAFRESOHQ_API_KEY:
            try:
                peer = (self.client_address[0] or '').strip()
            except Exception:
                return False
            return peer in ('127.0.0.1', '::1', '::ffff:127.0.0.1')
        supplied = self.headers.get('X-API-Key', '') or ''
        if not supplied and 'websocket' in (
                self.headers.get('Upgrade', '') or '').lower():
            # Only a WebSocket handshake may pass the key in the query string —
            # the browser API can't set headers there. Everywhere else a ?k= is
            # refused, because query strings leak into access logs, proxy logs
            # and the Referer of any resource the page loads.
            try:
                supplied = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query).get('k', [''])[0]
            except Exception:
                supplied = ''
        import hmac as _hmac
        return bool(supplied) and _hmac.compare_digest(str(supplied), CAFRESOHQ_API_KEY)

    def _from_gateway(self):
        """True when the hosted gateway vouches for this request.

        Never true for an office on a member's own computer: there is no gateway
        there, so the header can only have been typed by the caller. The Docker
        image is built with the hosted mode set, so the mode alone proves
        nothing; USER_PRINCIPAL is given only to a real hosted office.

        The gateway proves itself with CAFRESOHQ_GATEWAY_SECRET in X-Hq-Gateway.
        Hosted offices made before that secret existed have none, and for those
        the header must at least name the member the office belongs to."""
        if _fleet_mode not in ('oci-fleet', 'fleet') or not _fleet_user_principal:
            return False
        import hmac as _hmac
        said = (self.headers.get('X-Hq-Principal') or '').strip()
        if not _hmac.compare_digest(said.encode(), _fleet_user_principal.encode()):
            return False
        if not CAFRESOHQ_GATEWAY_SECRET:
            return True
        proof = (self.headers.get('X-Hq-Gateway') or '').strip()
        return _hmac.compare_digest(proof.encode(), CAFRESOHQ_GATEWAY_SECRET.encode())

    def _site_sandbox_ok(self):
        """True when the keyless /fs/site preview may use the relaxed local-mode
        path rules: the caller is on loopback, so no remote party can reach it."""
        try:
            peer = (self.client_address[0] or '').strip()
        except Exception:
            return False
        return peer in ('127.0.0.1', '::1', '::ffff:127.0.0.1')

    def _read_gate(self):
        """Guard for every GET. Two pages a person may have open can reach
        this port from their browser:

          * one whose name was pointed at 127.0.0.1 (DNS rebinding). The browser
            takes it for the office itself, so it could read every answer: the
            Library, jobs, questions waiting for a yes. Its Host gives it away;
          * any other, with <img src> or a plain fetch. It cannot read the
            answer, but /terminal/spawn opens a program and /browser fetches an
            address, answer or not. The browser says the request is cross-site.

        The gateway of a hosted office has already asked who this is."""
        path = self.path.split('?', 1)[0]
        if not path.startswith(_HOST_DATA_PREFIXES) or self._from_gateway():
            return True
        if not self._rebind_host_gate():
            return False
        if path.startswith(('/terminal/', '/browser/fetch', '/browser/screenshot')):
            # The screens fetch these. Nobody opens one as a page, unless
            # something sent their browser here: a link, a redirect, a coworker.
            if (self.headers.get('Sec-Fetch-Mode') or '').lower() == 'navigate':
                self._send_json(403, {'error': 'origin not allowed'})
                return False
            if self.headers.get('Origin'):
                return self._state_change_gate()
            if (self.headers.get('Sec-Fetch-Site') or '').lower() in ('cross-site', 'same-site'):
                self._send_json(403, {'error': 'origin not allowed'})
                return False
        return True

    def do_HEAD(self):
        # The built-in one would answer for any file beside serve.py.
        if not self._static_path_allowed(self.path.split('?', 1)[0]):
            return self.send_error(404, 'Not found')
        return super().do_HEAD()

    def do_GET(self):
        if _desk.is_desk(self.path):
            return self._desk_route('GET')
        if not self._api_key_ok():
            return self._send_json(401, {'error': 'API key required'})
        if not self._read_gate():
            return
        # /idle is the signal the fleet's reap-idle uses to stop idle containers
        # (free the A1 pool + pause billing). Report seconds since the last
        # *user-facing* request. Health/idle pings themselves don't count as
        # activity (they'd keep a container "busy" forever).
        if self.path == '/idle':
            import time as _t
            # A room or an OS job at work is activity too (cos/machine.py), so a
            # desktop is not put to sleep under a coworker.
            _m = _cos.piece('machine')
            if _m is not None:
                try:
                    if (_m.busy(_cos) or {}).get('busy'):
                        return self._send_json(200, {'idle_seconds': 0})
                except Exception:
                    pass
            return self._send_json(200, {'idle_seconds': int(_t.time() - _LAST_ACTIVITY[0])})
        _touch_activity(self.path)
        # Track REAL browser traffic separately (the night runner self-calls
        # tag themselves) — _night_post_activity defers shared-file writes
        # while a session is live.
        # Only genuine browser traffic marks a live UI session. /health is
        # excluded: load-balancer probes (docker-compose curls it every 30s)
        # would otherwise keep _night_browser_active() true forever and
        # permanently suppress the night-shift ticker entry.
        if 'X-Night-Runner' not in self.headers and self.path.startswith(('/hq/', '/vault/')):
            _LAST_UI_ACTIVITY[0] = time.time()
        if self.path == '/health':
            return self._health()
        if self.path.startswith('/marketplace/'):
            return self._marketplace('GET')
        if self.path == '/market/quotes':
            return self._market_quotes()
        if self.path.startswith('/hq/'):
            return self._hq_handler('GET')
        if self.path == '/missions/scheduled':
            return self._missions_scheduled_get()
        if self.path == '/missions/runs':
            return self._missions_runs()
        if self.path == '/runs' or self.path.startswith('/runs?') or self.path.startswith('/runs/'):
            return self._runs_route('GET')
        if self.path.startswith('/icp/'):
            return self._icp_route('GET')
        if self.path.split('?')[0] == '/crew':
            return self._crew_route('GET')
        if self.path.startswith('/cos/'):
            return _cos.handle(self, 'GET')
        if self.path.split('?', 1)[0] == '/wrist':
            return self._wrist()
        if self.path == '/devices':
            return self._devices_route('GET')
        if self.path == '/import/hermes':
            return self._import_hermes()
        if self.path in ('/gap/status', '/news/status'):
            return self._cron_status_proxy()
        if self.path.startswith('/brave/'):
            return self._brave_search()
        if self.path == '/hermes/capability':
            return self._hermes_get_capability()
        if self.path == '/hermes/model':
            return self._hermes_get_model()
        if self.path == '/hermes/provider':
            return self._hermes_get_provider()
        if self.path.split('?')[0] == '/hermes/local-models':
            return self._hermes_local_models(
                self.path.split('?', 1)[1] if '?' in self.path else '')
        if self.path == '/hermes/config/export':
            return self._hermes_export_config()
        if self.path == '/hermes/trial-status':
            return self._hermes_trial_status()
        if self.path.split('?')[0] == '/hermes/why-silent':
            return self._hermes_why_silent()
        if self.path.startswith('/hermes/'):
            return self._hermes_proxy('GET')
        if self.path.startswith('/vault/'):
            return self._vault('GET')
        if self.path == '/claudecode/status':
            return self._claudecode_status()
        if self.path == '/cafresohq/status':
            return self._cafresohq_status()
        if self.path == '/codex/status':
            return self._codex_status()
        if self.path == '/agents/connect/openrouter':
            return self._send_json(200, {**connect_routes.openrouter_status(),
                                         'here': connect_routes.is_this_computer(self.headers.get('Host'))})
        if self.path == '/agents/connect/model':
            return self._send_json(200, connect_routes.model_status())
        if self.path == '/agents/setup':
            return self._send_json(200, first_run.status(
                _hq_state_dir, _work_home(), self.server.server_address[1],
                [r for r in _runs.list(200) if r.get('kind') == 'work'],
                local=_RUNTIME_ENV == 'local' and _fleet_mode not in ('oci-fleet', 'fleet'),
                desktop=os.environ.get('CAFRESOHQ_DESKTOP') == '1',
                can_move=not _ALLOWED_DIRS_EXPLICIT))
        if self.path.split('?')[0] == connect_routes.CALLBACK_PATH:
            return self._openrouter_callback()
        if self.path.split('?')[0] == '/agents/login/status':
            return self._agents_login_status()
        if self.path.startswith('/agents/install/status'):
            return self._agents_install_status()
        if self.path == '/agents':
            return self._agents_status()
        if self.path.split('?')[0] == '/agent/drivers':
            return self._agent_drivers()
        if self.path.split('?')[0] == '/agent/backup':
            return self._agent_backup()
        if self.path.split('?')[0] == '/agent/models':
            return self._agent_models()
        # `## 320.`: the whole /terminal family, gated ahead of dispatch for
        # the same reason the /fs family below it is. Only ONE of these six
        # ever looked at where the request came from — /terminal/nonce, and it
        # looked at Origin, which a rebound page simply does not send: it is
        # same-origin with this server, so its fetch carries no Origin header
        # and the check was skipped entirely. The nonce and the WebSocket that
        # consumes it have to be gated together or neither is gated: a page
        # that can reach /terminal/pty needs no nonce, and a page that can
        # read the nonce needs nothing else. /terminal/pty is a shell.
        if self.path.startswith('/terminal/'):
            if not self._rebind_host_gate():
                return
        if self.path == '/canister/status':
            return self._canister_status()
        if self.path == '/terminal/status':
            return self._terminal_status()
        if self.path.startswith('/terminal/kill'):
            return self._terminal_kill()
        if self.path == '/terminal/nonce':
            return self._terminal_nonce()
        if self.path.startswith('/terminal/spawn'):
            return self._terminal_spawn()
        if self.path.startswith('/terminal/pty'):
            return self._terminal_pty_ws()
        if self.path.startswith('/fs/'):
            if not self._rebind_host_gate():
                return
        if self.path.startswith('/fs/browse'):
            return self._fs_browse()
        if self.path.startswith('/fs/collect'):
            return self._fs_collect()
        if self.path.startswith('/fs/site/'):
            return self._fs_site()
        if self.path.startswith('/fs/stat'):
            return self._fs_stat()
        if self.path.startswith('/fs/file'):
            return self._fs_file()
        if self.path == '/browser/status':
            return self._browser_status()
        if self.path.startswith('/browser/fetch'):
            return self._browser_fetch()
        if self.path.startswith('/browser/screenshot'):
            return self._browser_screenshot()
        if self.path.startswith('/approvals/external/wait'):
            return self._approval_wait()
        if self.path == '/approvals/external/list':
            return self._approval_list()
        if self.path == '/kit' or self.path.startswith(('/kit?', '/kit/')):
            return self._kit_route('GET')
        if self.path.split('?', 1)[0] == '/os/tools':
            return self._os_list()
        if self.path.startswith('/os/result'):
            return self._os_result()
        if self.path == '/os/desk' or self.path.startswith('/os/view'):
            return self._os_look()
        if self.path.startswith('/bundle/'):
            return self._serve_bundle()
        _p0 = self.path.split('?', 1)[0]
        if _p0 == '/' and self._desktop_first():
            self.send_response(302)
            self.send_header('Location', '/os' + self.path[1:])     # a ?query goes along
            self.send_header('Content-Length', '0')
            return self.end_headers()
        if _p0 in ('/', '/hq.html', '/index.html'):
            return self._serve_hq_html()
        if _p0 == '/favicon.ico':
            # Browsers request this path unconditionally, whatever <link
            # rel=icon> declares — without a route it 404'd on every boot
            # (log noise + a console error in devtools).
            return self._serve_cwd_file(os.path.join('assets', 'favicon-32.png'), 'image/png')
        if _p0 in ('/cos.html', '/os'):
            return self._serve_cwd_file('cos.html', 'text/html; charset=utf-8')
        if _p0 in ('/cos-shell.js', '/cos-shell.css', '/cos-terminal.js', '/cos-terminal.css'):
            return self._serve_dist_file(_p0[1:], ('application/javascript' if _p0.endswith('.js') else 'text/css')
                                         + '; charset=utf-8')
        if _p0 == '/graph-viewer.html':
            return self._serve_cwd_file('graph-viewer.html', 'text/html; charset=utf-8')
        if _p0 == '/graph-viewer.js':
            return self._serve_dist_file('graph-viewer.js', 'application/javascript; charset=utf-8')
        if _p0.startswith('/graph/snapshot/'):
            return self._graph_snapshot(_p0.rsplit('/', 1)[-1])
        prefix, target = self._route()
        if target:
            return self._proxy('GET', prefix, target)
        # Static fallthrough serves legit UI assets (styles.css, sw.js,
        # manifest, assets/*, dist-ui) from cwd — but SimpleHTTPRequestHandler
        # would otherwise hand out ANYTHING under the repo root, incl. the TLS
        # private key + vault under hq-state/ and the .py source. Gate it.
        if not self._static_path_allowed(_p0):
            return self.send_error(404, 'Not found')
        full = self.translate_path(self.path)
        if os.path.isfile(full) and not _p0.endswith('/'):
            return self._send_static(full, self.guess_type(full))
        return super().do_GET()

    def _send_static(self, full, ctype, forever=False):
        """A file of the page itself, compressed, and kept by the browser.

        `forever` is for names that carry their content's hash. Every other
        file is asked about again on each load and answered with a bodyless 304
        while it is the same. "The same" is judged by content, not by date: an
        update can bring a file with an older date than the one it replaces."""
        try:
            with open(full, 'rb') as fh:
                data = fh.read()
        except OSError:
            return self.send_error(404)
        digest = hashlib.sha256(data).hexdigest()[:32]
        etag = 'W/"%s"' % digest
        keep = 'public, max-age=31536000, immutable' if forever else 'no-cache'
        if etag in [t.strip() for t in self.headers.get('If-None-Match', '').split(',')]:
            self.send_response(304)
            self.send_header('ETag', etag)
            self._keep = keep
            self.end_headers()
            return
        takes = [t.strip().lower() for t in self.headers.get('Accept-Encoding', '').split(',')]
        packed = len(data) > 1400 and 'gzip' in takes and ctype.startswith(_STATIC_TEXT)
        if packed:
            data = _packed(digest, data)
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('ETag', etag)
        if packed:
            self.send_header('Content-Encoding', 'gzip')
        self._keep = keep
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    # Static assets that legitimately live at the web root; everything else
    # under cwd (state dir, TLS key, vault, source) is off-limits to the
    # SimpleHTTPRequestHandler fallthrough regardless of the API key.
    def _static_path_allowed(self, url_path):
        try:
            rel = urllib.parse.unquote(url_path.split('?', 1)[0]).lstrip('/')
            root = os.path.realpath(os.getcwd())
            resolved = os.path.realpath(os.path.join(root, rel))
            # (a) must stay inside the web root
            if resolved != root and not resolved.startswith(root + os.sep):
                return False
            # Casefolding is the conservative direction: on a case-SENSITIVE fs it can only
            # block more (a distinct file differing solely in case — none ships), never
            # expose more.
            folded = resolved.casefold()
            if folded.endswith('.py'):
                return False
            # (c) never serve the state dir (tls/, vault/, memory/, *.json)
            state_root = os.path.realpath(str(_hq_state_dir))
            state_folded = state_root.casefold()
            if folded == state_folded or folded.startswith(state_folded + os.sep):
                return False
            # `.env` holds the keys its own header says to fill in, and `.git/` is the whole
            # repo — every blocked .py included — one object file at a time.
            if any(part.startswith('.')
                   for part in os.path.relpath(resolved, root).split(os.sep)):
                return False
            return True
        except Exception:
            return False

    # No directory listings — hq-state/ etc. must not be enumerable.
    def list_directory(self, path):
        self.send_error(404, 'Not found')
        return None

    # --- HQ UI build (no in-browser Babel) ------------------------------------
    # STALENESS. hq.html loads dist-ui/, built by scripts/build_ui_bundle.mjs,
    # and this server never rebuilds it. So editing a .jsx and reloading the
    # page exercises the LAST build, silently: the corrected file is served
    # correctly over HTTP, never from the browser's cache, and nothing loads it.
    # Measured 2026-08-14 — a fix verified in the browser reported the old
    # behaviour for eight tool calls before anyone thought to check the
    # manifest's mtime.
    #
    # The dependency set is every .jsx, not the thirteen the builder names.
    # Those thirteen (APP_FILES) are barrels; 45 of the 58 .jsx files in the
    # tree are reached only through their imports, which is why the builder's
    # own --watch mode also misses them (fixed there too).
    # The HQ app is built into dist-ui/ by scripts/build_ui_bundle.mjs: vendor
    # globals (React/ReactDOM/xterm) + content-hashed, pre-transformed JSX. hq.html
    # carries an <!--HQ_SCRIPTS--> placeholder; we substitute it from the manifest.
    # (Mirrors scripts/ui_manifest.py — inlined so the packaged/frozen build needs
    # no scripts/ dir alongside the exe.)
    def _hq_manifest_tags(self):
        import json as _json
        with open(os.path.join(os.getcwd(), 'dist-ui', 'manifest.json'), encoding='utf-8') as fh:
            m = _json.load(fh)
        # Where a project or a terminal starts when no folder is named. One
        # outside the folders the office may use would only be refused.
        home = _cafresohq_terminal_cwd
        if _cafresohq_allowed_dirs and not _within_allowed_dirs(home):
            home = _cafresohq_allowed_dirs[0]
        terminal_cwd = '<script>window._TERMINAL_CWD=%s;</script>' % _json.dumps(home)
        # One source of truth when it is there: scripts/ui_manifest.py (what the
        # asset canister build uses), which also makes xterm and the graph
        # engine on-demand. The inline copy below is only for a frozen build
        # shipped without scripts/.
        try:
            import importlib.util as _ilu
            _spec = _ilu.spec_from_file_location(
                'ui_manifest', os.path.join(os.getcwd(), 'scripts', 'ui_manifest.py'))
            _um = _ilu.module_from_spec(_spec)
            _spec.loader.exec_module(_um)
            return terminal_cwd + '\n' + _um.render_tags(m)
        except Exception:
            pass
        parts = []
        for css in m.get('vendorCss', []):
            parts.append('<link rel="stylesheet" href="%s"/>' % css)
        for js in m.get('vendor', []):
            parts.append('<script src="%s"></script>' % js)
        if m.get('analyticsWorker'):
            parts.append('<script>window.__CAFRESO_BUNDLE__=%s;</script>'
                         % _json.dumps({'analyticsWorker': m['analyticsWorker']}))
        parts.append(terminal_cwd)
        if m.get('graphEngine'):
            parts.append('<script src="%s"></script>' % m['graphEngine'])
        for js in m.get('app', []):
            parts.append('<script src="%s"></script>' % js)
        return '\n'.join(parts)

    @staticmethod
    def _desktop_first():
        """The new desktop opens at the front door of an office on the person's own
        computer, unless they chose the old one or it is not built. A hosted office
        gets its screens from elsewhere, so its door stays as it was."""
        return (_fleet_mode not in ('oci-fleet', 'fleet')
                and os.path.exists(os.path.join(os.getcwd(), 'dist-ui', 'cos-shell.js')) and _cos.front() == 'desktop')

    def _serve_hq_html(self):
        try:
            with open(os.path.join(os.getcwd(), 'hq.html'), encoding='utf-8') as fh:
                html = fh.read()
            html = html.replace('<!--HQ_SCRIPTS-->', self._hq_manifest_tags())
            if _os_tools_live():        # puts Computer on the rail (ui/primitives.jsx)
                ours = 'Cafreso Linux' if os.path.exists('/etc/cafreso-release') else '1'
                html = html.replace('</head>', f'<meta name="cafreso-computer" content="{ours}">\n</head>', 1)
            # A stale bundle is invisible from the browser and looks exactly
            # like a fix that did not work — the corrected .jsx is even
            # served correctly over HTTP, because nothing loads it. Said
            # where the confusion happens rather than only in the log.
            stale = _ui_bundle_stale()
            if stale:
                html = html.replace('</body>',
                    '<script>console.warn(%s);</script>\n</body>'
                    % json.dumps(_ui_stale_sentence(stale)))
        except Exception as e:
            # BOTH steps, in order. `npm run build` alone was the advice here
            # for a long time, and on a fresh clone it is not sufficient
            # advice: node_modules/ is gitignored too, so the build named by
            # this very page fails on its own missing dependencies. Someone
            # reading only this sentence has to be able to get to a rendered
            # page from it — which is why the sentence rides in `explain` and
            # not in the reason phrase. `send_error`'s second argument is the
            # HTTP STATUS LINE, and BaseHTTPRequestHandler encodes that line
            # latin-1; the em dash below (and any non-latin-1 character in the
            # exception text or the cwd — a home directory is the user's to
            # name) raises UnicodeEncodeError *inside* send_error, after the
            # handler has committed to replying and before a single byte is
            # written. The connection then closes with no response at all, so
            # the one page whose entire job is to teach a stranger the two
            # commands renders as ERR_EMPTY_RESPONSE. `explain` is HTML-escaped
            # into the body and encoded UTF-8, which carries any text there is.
            return self.send_error(
                500, 'HQ UI not built',
                'HQ UI not built: %s — run `npm install` then `npm run build` in %s'
                % (e, os.getcwd()))
        body = html.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _serve_bundle(self):
        rel = self.path.split('?', 1)[0].lstrip('/')          # 'bundle/app-<hash>.js'
        base = os.path.normpath(os.path.join(os.getcwd(), 'dist-ui'))
        full = os.path.normpath(os.path.join(base, rel))
        if not full.startswith(base) or not os.path.isfile(full):
            return self.send_error(404)
        ctype = ('application/javascript' if full.endswith('.js')
                 else 'text/css' if full.endswith('.css')
                 else 'application/octet-stream')
        self._send_static(full, ctype + '; charset=utf-8', forever=bool(_HASHED_NAME.search(rel)))

    # --- Public shareable graphs (Phase 2) ------------------------------------
    # Publish exports a laid-out snapshot (positions + community + betweenness) and
    # stores it under hq-state/public-graphs/<slug>.json; the static graph-viewer
    # renders it read-only via ?g=/graph/snapshot/<slug>. (Production target is an
    # ICP asset/Motoko canister — same URL contract, swappable storage.)
    def _public_graph_dir(self):
        base = os.environ.get('CAFRESOHQ_HQ_STATE_DIR') or os.path.join(os.getcwd(), 'hq-state')
        d = os.path.join(base, 'public-graphs')
        os.makedirs(d, exist_ok=True)
        return d

    def _serve_cwd_file(self, name, ctype):
        self._send_static(os.path.join(os.getcwd(), name), ctype)

    def _serve_dist_file(self, name, ctype):
        self._send_static(os.path.normpath(os.path.join(os.getcwd(), 'dist-ui', name)), ctype)

    def _graph_snapshot(self, slug):
        import re as _re
        if not _re.fullmatch(r'[A-Za-z0-9_-]{1,64}', slug or ''):
            return self.send_error(404)
        full = os.path.join(self._public_graph_dir(), slug + '.json')
        if not os.path.isfile(full):
            return self.send_error(404)
        with open(full, 'rb') as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try: self.wfile.write(data)
        except Exception: pass

    def _graph_publish(self):
        import json as _json, secrets as _secrets
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length) if length else b'{}'
            payload = _json.loads(body.decode('utf-8'))
        except Exception:
            return self._send_json(400, {'error': 'bad payload'})
        if not isinstance(payload, dict) or 'graph' not in payload:
            return self._send_json(400, {'error': 'missing graph'})
        slug = _secrets.token_hex(6)
        try:
            with open(os.path.join(self._public_graph_dir(), slug + '.json'), 'w', encoding='utf-8') as fh:
                _json.dump(payload, fh)
        except Exception as e:
            return self._send_json(500, {'error': str(e)})
        snap_url = '/graph/snapshot/' + slug
        view_url = '/graph-viewer.html?g=' + snap_url + '&background=dark&most_influential=bc&maxnodes=150&show_analytics=1&selected=highlight&demo=1'
        return self._send_json(200, {'slug': slug, 'snapshotUrl': snap_url, 'viewerUrl': view_url})

    def do_POST(self):
        if _desk.is_desk(self.path):
            return self._desk_route('POST')
        if not self._api_key_ok():
            return self._send_json(401, {'error': 'API key required'})
        # #321: the key gate above is not a gate at all on a default install —
        # see _state_change_gate. A POST is where a stranger's tab stops being
        # a reading problem and becomes a writing one.
        if not self._state_change_gate():
            return
        _touch_activity(self.path)
        if self.path == '/hermes/capability':
            return self._hermes_set_capability()
        if self.path == '/hermes/model':
            return self._hermes_set_model()
        if self.path == '/hermes/provider':
            return self._hermes_set_provider()
        if self.path == '/hermes/config/import':
            return self._hermes_import_config()
        if self.path == '/hermes/openrouter-key':
            return self._hermes_set_provider('openrouter')  # back-compat alias
        if self.path.startswith('/hermes/'):
            return self._hermes_proxy('POST')
        if self.path.startswith('/vault/'):
            return self._vault('POST')
        if self.path == '/graph/publish':
            return self._graph_publish()
        if self.path.startswith('/agents/connect/'):
            return self._agents_connect()
        if self.path == '/agents/setup/folder':
            if _ALLOWED_DIRS_EXPLICIT:
                return self._send_json(409, {'error': 'This office was told which folders to use (CAFRESOHQ_ALLOWED_DIRS). Change that and start it again.'})
            return self._send_json(*first_run.use_other_folder(_hq_state_dir, _cafresohq_allowed_dirs))
        if self.path == '/agents/login':
            return self._agents_login()
        if self.path == '/agents/login/input':
            return self._agents_login_input()
        if self.path == '/agents/login/cancel':
            return self._agents_login_cancel()
        if self.path == '/agents/logout':
            return self._agents_logout()
        if self.path == '/agents/install':
            return self._agents_install()
        if self.path == '/codex/configure':
            return self._codex_configure()
        if self.path == '/agent/stream':
            return self._agent_stream()
        if self.path == '/agent/key':
            return self._agent_key()
        if self.path == '/claudecode/stream':
            return self._claudecode_stream()
        if self.path == '/cafresohq/stream':
            return self._cafresohq_stream()
        if self.path == '/codex/stream':
            return self._codex_stream()
        # `## 320.`: the POST half of the terminal family. /terminal/stream
        # runs an agentic CLI (Edit/Write, --add-dir on the caller's chosen
        # cwd) against a directory the request body names, so it is the same
        # class of hazard as the PTY and gets the same gate.
        if self.path.startswith('/terminal/'):
            if not self._rebind_host_gate():
                return
        if self.path == '/terminal/stream':
            return self._terminal_stream()
        if self.path == '/projects/clone':
            return self._projects_clone()
        if self.path == '/missions/schedule':
            return self._missions_schedule()
        if self.path == '/runs' or self.path.startswith('/runs/'):
            return self._runs_route('POST')
        if self.path.startswith('/icp/'):
            return self._icp_route('POST')
        if self.path.startswith('/crew/'):
            return self._crew_route('POST')
        if self.path.startswith('/cos/'):
            return _cos.handle(self, 'POST')
        if self.path.startswith('/devices/'):
            return self._devices_route('POST')
        if self.path == '/tools/exec':
            return self._tool_exec()
        if self.path.startswith('/kit/'):
            return self._kit_route('POST')
        if self.path == '/os/call':
            return self._os_call()
        if self.path in ('/os/take-back', '/os/stop'):
            return self._os_person()
        if self.path.startswith('/fs/'):
            if not self._rebind_host_gate():
                return
        if self.path.startswith('/fs/upload'):
            return self._fs_upload()
        if self.path.startswith('/fs/mkdir'):
            return self._fs_mkdir()
        if self.path.startswith('/fs/rename'):
            return self._fs_rename()
        if self.path.startswith('/fs/delete'):
            return self._fs_delete()
        if self.path == '/approvals/external':
            return self._approval_submit()
        if self.path == '/approvals/external/decide':
            return self._approval_decide()
        if self.path == '/export/pptx':
            return self._export_pptx()
        if self.path == '/export/docx':
            return self._export_docx()
        if self.path == '/export/pdf':
            return self._export_pdf()
        if self.path == '/generate/image':
            return self._generate_image()
        if self.path == '/generate/video':
            return self._generate_video()
        if self.path.startswith('/marketplace/'):
            return self._marketplace('POST')
        prefix, target = self._route()
        if target:
            return self._proxy('POST', prefix, target)
        self.send_error(405)

    def do_PUT(self):
        if not self._api_key_ok():
            return self._send_json(401, {'error': 'API key required'})
        if not self._state_change_gate():
            return
        if self.path.startswith('/hq/'):
            return self._hq_handler('PUT')
        if self.path.startswith('/vault/'):
            return self._vault('PUT')
        self.send_error(405)

    def do_DELETE(self):
        if _desk.is_desk(self.path):
            return self._desk_route('DELETE')
        if not self._api_key_ok():
            return self._send_json(401, {'error': 'API key required'})
        if not self._state_change_gate():
            return
        if self.path.startswith('/vault/'):
            return self._vault('DELETE')
        if self.path.startswith('/missions/scheduled/'):
            return self._missions_delete()
        if self.path.startswith('/crew/'):
            return self._crew_route('DELETE')
        if self.path.startswith('/cos/'):
            return _cos.handle(self, 'DELETE')
        if self.path.startswith('/devices/'):
            return self._devices_route('DELETE')
        self.send_error(405)

    def do_OPTIONS(self):
        if _desk.is_desk(self.path):
            return self._desk_route('OPTIONS')
        prefix, target = self._route()
        if target:
            return self._proxy('OPTIONS', prefix, target)
        # Default: respond 204 No Content with CORS headers (added by end_headers).
        # This handles preflight requests from the SvelteKit frontend for /health,
        # /vault/*, /api/anthropic/*, etc. without needing per-route OPTIONS.
        self.send_response(204)
        self.send_header('content-length', '0')
        self.end_headers()

    # ---- Claude Code (Pro/Max subscription via local CLI) -----------------
    def _claudecode_resolve(self):
        """Find the claude binary. Returns absolute path or None."""
        return _drivers.get('claude-code').resolve() or None

    def _market_quotes(self):
        """GET /market/quotes — cached index/gold quotes for the office ticker."""
        global _market_cache
        with _market_lock:
            if time.time() - _market_cache['ts'] < 60 and _market_cache['quotes']:
                return self._send_json(200, {'quotes': _market_cache['quotes'], 'ts': _market_cache['ts']})
        quotes = []
        for sym, yq in _MARKET_SYMBOLS:
            try:
                url = ('https://query1.finance.yahoo.com/v8/finance/chart/'
                       + urllib.parse.quote(yq) + '?range=1d&interval=1d')
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=6) as r:
                    meta = json.load(r)['chart']['result'][0]['meta']
                last = float(meta['regularMarketPrice'])
                prev = float(meta.get('chartPreviousClose') or 0)
                quotes.append({'sym': sym, 'last': last,
                               'pct': ((last - prev) / prev * 100.0) if prev > 0 else None})
            except Exception:
                continue   # partial results are fine; total failure serves stale below
        with _market_lock:
            if quotes:
                _market_cache = {'ts': time.time(), 'quotes': quotes}
            return self._send_json(200, {'quotes': _market_cache['quotes'], 'ts': _market_cache['ts']})

    def _health(self):
        """GET /health — lightweight liveness probe for load balancers and companion detection."""
        import platform
        oci_ready = (
            bool(library._oci_vault_namespace and library._oci_vault_bucket)
            if library._vault_backend == 'oci' else None
        )
        # brain: advertises the managed default model when Cafreso provisioned
        # this HQ with a shared endpoint (LMSTUDIO_BASE_URL injected at fleet
        # provision time — see docker/hermes-bootstrap.py branch 0). The UI's
        # probeManagedBrain() reads {model, provider} to suppress the "add a
        # key" nag for zero-config users. null when no managed brain is wired.
        _lm_base = os.environ.get('LMSTUDIO_BASE_URL', '').strip()
        brain = None
        if _lm_base:
            # via: how a chat reaches that model. 'hermes' when the Hermes
            # gateway is up and routes to it; 'direct' when there is no
            # gateway (an office inside Cafreso Linux), so the UI talks to
            # the model itself through the /lmstudio/ proxy instead of
            # sending every message to a gateway that is not there.
            try:
                _via = 'hermes' if self._hermes_gateway_running() else 'direct'
            except Exception:
                _via = 'direct'
            brain = {
                'model': os.environ.get('LMSTUDIO_MODEL', '').strip() or 'local-model',
                'provider': 'cafreso',
                'via': _via,
            }
        return self._send_json(200, {
            'status':           'ok',
            'version':          _OFFICE_VERSION,
            # apiVersion: integer contract between the (canister-served) UI and
            # this API. Bump on a BREAKING endpoint change; the UI min-checks it
            # so a freshly-deployed UI degrades gracefully against an older
            # container (and vice-versa) instead of hard-failing. See API_VERSION.
            'apiVersion':       API_VERSION,
            'mode':             _fleet_mode,
            # managed: True when Cafreso provisioned this container (fleet
            # mode set by fleet-manager). The premium UI reads this to show
            # plan/container status; 'local' self-hosts report False.
            'managed':          _fleet_mode not in ('', 'local'),
            'vault_backend':    library._vault_backend,
            'uptime_seconds':   int(time.time() - _server_start_time),
            'platform':         platform.system(),
            'user_principal':   _fleet_user_principal,
            'claude_code':      bool(self._claudecode_resolve()),
            'codex':            bool(self._codex_resolve()),
            'hermes':           bool(self._hermes_resolve()),
            'gemini':           bool(self._gemini_resolve()),
            'runtime_env':      _RUNTIME_ENV,
            'auth_required':    bool(CAFRESOHQ_API_KEY),
            'oci_vault_ready':  oci_ready,
            'hq_state_mirror':  (dict(_hq_mirror_stats)
                                 if _hq_mirror_enabled() else None),  # #417
            'brain':            brain,
        })

    def _claudecode_status(self):
        drv = _drivers.get('claude-code')
        bin_ = drv.resolve()
        return self._send_json(200, {
            'configured': bool(bin_),
            'binary': bin_ or '',
            'override': drv.binary_override or '',
        })

    def _claudecode_stream(self):
        """Stream a chat completion through the claude-code driver (tools
        DISABLED). Legacy route: output keeps the OpenAI-compat SSE delta
        shape claude-client.jsx already parses. New clients should use
        POST /agent/stream and consume contract events directly.
        Body: {messages, system, model, cwd?}
        """
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        task = {
            'messages': body.get('messages') or [],
            'system':   (body.get('system') or '').strip(),
            'model':    (body.get('model') or '').strip(),
            'cwd':      self._agent_task_cwd(body),
        }
        return self._agent_stream_legacy('claude-code', task, 'Claude Code')

    # ---- Agent driver surface (docs/DRIVER_CONTRACT.md) -------------------
    def _agent_task_cwd(self, body):
        """Working dir for an agent task: the client-requested cwd when it
        falls inside an allowed dir and exists, else the first allowed dir.
        (Shared by every agent stream route — was duplicated per-route.)"""
        cwd = _cafresohq_allowed_dirs[0] if _cafresohq_allowed_dirs else None
        # A new computer may not have the folder yet (~/Documents), and an agent
        # started in a folder that is not there dies as "did not answer".
        if cwd and not pathlib.Path(cwd).is_dir():
            try:
                pathlib.Path(cwd).mkdir(parents=True, exist_ok=True)
            except OSError:
                cwd = None
        req_cwd = (body.get('cwd') or '').strip()
        if req_cwd:
            try:
                # Resolved against the repo, a relative `proj` either misses the allowlist or
                # fails is_dir(), and the loop below falls through leaving `cwd` at the first
                # allowed dir — so the whole task quietly ran in the workspace root instead of
                # the project the boss named.
                cwd_p = _workspace_path(req_cwd).resolve()
                for d in _cafresohq_allowed_dirs:
                    try:
                        cwd_p.relative_to(pathlib.Path(d).resolve())
                        if cwd_p.is_dir():
                            cwd = str(cwd_p)
                        break
                    except ValueError:
                        continue
            except OSError:
                pass
        return cwd

    def _agent_drivers(self):
        """GET /agent/drivers[?probe=1] — every registered driver's manifest +
        live detection, the data the front desk turns into hireable coworkers.

        probe=1 runs the deep detection (CLI --version spawns, local-daemon
        /models liveness) CONCURRENTLY — needed because http drivers report
        installed:true from their hard-coded default base URL alone; only
        detect.version ('reachable') proves a local daemon is actually up.
        Without probe the response is cheap file/PATH checks only."""
        probe = 'probe=1' in (self.path.split('?', 1)[1] if '?' in self.path else '')
        drivers = list(_drivers.DRIVERS.values())
        if probe:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=len(drivers)) as ex:
                futs = {drv.MANIFEST['id']: ex.submit(drv.detect, True)
                        for drv in drivers}
                detects = {}
                for did, f in futs.items():
                    try:
                        detects[did] = f.result(timeout=10)
                    except Exception:
                        detects[did] = {'installed': False, 'authenticated': False,
                                        'auth': '', 'version': '', 'detail': ''}
        else:
            detects = {drv.MANIFEST['id']: drv.detect(probe_version=False)
                       for drv in drivers}
        out = []
        for drv in drivers:
            d = dict(drv.MANIFEST)
            d['detect'] = detects[d['id']]
            out.append(d)
        return self._send_json(200, {'drivers': out})

    def _agent_backup(self):
        """GET /agent/backup?for=<model id>&choice=<auto|off|model id>
        → {model, name}. Who answers when that brain does not ('' = nobody).
        The rules are in drivers/brains.py."""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        model = _drivers.brains.backup_for(
            (q.get('for') or [''])[0], (q.get('choice') or ['auto'])[0],
            shared=bool(os.environ.get('LMSTUDIO_BASE_URL', '').strip()))
        return self._send_json(200, {'model': model, 'name': _drivers.brains.name_of(model) if model else ''})

    def _agent_models(self):
        """GET /agent/models?driver=<id> → {models, default}. [] means this
        backend would not say, not that it has none."""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        drv = _drivers.get((q.get('driver') or [''])[0])
        if drv is None:
            return self._send_json(400, {'error': 'unknown driver'})
        ids = drv.list_models() if hasattr(drv, 'list_models') else []
        return self._send_json(200, {'models': ids, 'default': getattr(drv, 'DEFAULT_MODEL', '')})

    # Where each cloud AI's key is kept. Not the providers' own variable names
    # for OpenAI and Anthropic: see OpenAIDriver.
    _AGENT_KEYS = {'openrouter': 'OPENROUTER_API_KEY', 'groq': 'GROQ_API_KEY', 'gemini-api': 'GOOGLE_API_KEY',
                   'openai': 'CAFRESOHQ_OPENAI_KEY', 'anthropic-api': 'CAFRESOHQ_ANTHROPIC_KEY',
                   'custom': 'CAFRESOHQ_CUSTOM_KEY', 'brave': 'BRAVE_API_KEY'}

    def _agent_key(self):
        """POST /agent/key {driver, key, baseUrl?} — save one AI's key (or, with
        an empty key, forget it). Changes nothing about any other AI, and never
        sends a key back. `reachable` says whether the AI accepted it."""
        try:
            length = int(self.headers.get('content-length', 0) or 0)
            body = json.loads(self.rfile.read(min(length, 65536)).decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            return self._send_json(400, {'error': 'bad json'})
        did = str(body.get('driver') or '')
        env = self._AGENT_KEYS.get(did)
        key = str(body.get('key') or '').strip()
        if not env:
            return self._send_json(400, {'error': 'That AI does not take a key.'})
        if key and not re.fullmatch(r'[\x21-\x7e]{8,512}', key):
            return self._send_json(400, {'error': 'That does not look like a key. Copy the whole thing and paste it again.'})
        if did == 'custom':
            url = str(body.get('baseUrl') or '').strip().rstrip('/')
            if url:
                ok = self._custom_ai_url_ok(url)
                if not ok:
                    return self._send_json(400, {'error': 'Use an https address, or an http one on this computer or network. '
                                                          'It usually ends in /v1.'})
            _drivers.hermes.save_office_key('CAFRESOHQ_CUSTOM_URL', url)
        _drivers.hermes.save_office_key(env, key)
        if not key:
            os.environ.pop(env, None)      # a key Hermes's own set-up exported
        elif os.environ.get(env):
            os.environ[env] = key
        if did == 'brave':                 # a search key, not an AI: nothing to detect
            return self._send_json(200, {'ok': True})
        d = _drivers.get(did).detect(probe_version=True)
        return self._send_json(200, {'ok': True, 'authenticated': d['authenticated'],
                                     'reachable': d['version'] == 'reachable'})

    @staticmethod
    def _custom_ai_url_ok(url):
        """https to a real host name: a rebound name cannot answer for the
        certificate, so it cannot be turned on this machine's own network. Plain
        http only where _validate_local_base_url already allows it."""
        if _validate_local_base_url(url)[0]:
            return True
        try:
            p = urllib.parse.urlsplit(url)
            port = p.port
        except ValueError:
            return False
        return bool(p.scheme == 'https' and not p.username and not p.password and not p.query and not p.fragment
                    and port in (None, 443, 8443) and len(url) <= 300
                    and re.fullmatch(r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}', (p.hostname or '').lower())
                    and re.fullmatch(r'(/[\w\-.]+)*/?', p.path or '') and '..' not in p.path)

    def _agent_stream(self):
        """POST /agent/stream — the contract-native task route.
        Body: {driver?, prompt|messages, system?, model?, cwd?, tools?,
        agentName?}. SSE where each data: frame is ONE contract event
        (schema in drivers/base.py). tools:true binds the task to the
        server-side CAFRESOHQ_ALLOWED_TOOLS/DIRS allowlists — the client
        can request tools but can never name tools or widen dirs."""
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        drv = _drivers.get(body.get('driver') or 'claude-code')
        if drv is None:
            return self._send_json(400, {'error': 'unknown driver'})
        task = {
            'prompt':    body.get('prompt') or '',
            'messages':  body.get('messages') or [],
            'system':    (body.get('system') or '').strip(),
            'model':     (body.get('model') or '').strip(),
            'cwd':       self._agent_task_cwd(body),
            'agentName': (body.get('agentName') or '').strip()[:60],
        }
        try:
            max_toks = int(body.get('maxTokens') or 0)
        except (TypeError, ValueError):
            max_toks = 0
        if max_toks > 0:
            task['limits'] = {'maxTokens': min(max_toks, 131072)}
        if body.get('tools'):
            if not (_cafresohq_allowed_dirs and _cafresohq_allowed_tools):
                return self._send_json(503, {'error':
                    'tools requested but CAFRESOHQ_ALLOWED_DIRS/TOOLS not configured'})
            if self._no_access(task['agentName']):
                return
            task['tools'] = list(_cafresohq_allowed_tools)
            task['addDirs'] = list(_cafresohq_allowed_dirs)
            task['computer'] = _computer_for_cli(task['agentName'], task['cwd'])
        try:
            handle = drv.start_task(task)
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        try:
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.send_header('cache-control', 'no-store')
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            drv.cancel(handle)
            return
        try:
            for ev in drv.events(handle):
                try:
                    self.wfile.write(b'data: ' + json.dumps(ev).encode('utf-8') + b'\n\n')
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    break
        finally:
            drv.cancel(handle)   # idempotent; reaps the subprocess

    def _agent_stream_legacy(self, driver_id, task, err_label,
                             render_tools=False, done_sentinel=False):
        """Run a task through a driver but emit the LEGACY OpenAI-compat SSE
        delta shape (/claudecode/stream, /cafresohq/stream, /codex/stream keep
        one client parser). token→delta frame, usage→final usage frame,
        error→⚠ content frame. render_tools inlines tool_call/tool_result as
        text frames (the old /codex/stream behavior); done_sentinel appends
        the data: [DONE] trailer that route's client expects."""
        drv = _drivers.get(driver_id)
        try:
            handle = drv.start_task(task)
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        try:
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.send_header('cache-control', 'no-store')
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            drv.cancel(handle)
            return

        # A failed write means the client is GONE (tab closed, Stop pressed). write_sse
        # latches that here so the loop head below can break on the very next event no
        # matter which frame type saw the dead socket.
        dead = {'pipe': False}

        def write_sse(obj):
            if dead['pipe']:
                return False
            try:
                self.wfile.write(b'data: ' + json.dumps(obj).encode('utf-8') + b'\n\n')
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                dead['pipe'] = True
                return False
            return True

        try:
            for ev in drv.events(handle):
                if dead['pipe']:
                    break
                et = ev['event']
                if et == 'token':
                    if not write_sse({'choices': [{'index': 0,
                                      'delta': {'content': ev['text']}}]}):
                        break
                elif et == 'usage' and (ev['inTokens'] or ev['outTokens']):
                    write_sse({'choices': [], 'usage': {
                        'prompt_tokens':     ev['inTokens'],
                        'completion_tokens': ev['outTokens'],
                        'total_tokens':      ev['inTokens'] + ev['outTokens']}})
                elif et == 'error':
                    # 'type': 'error' is what tells the browser this frame is a
                    # FAILURE and not output. Without it the driver's own
                    # "exited 127: env: node: No such file or directory" arrived
                    # as ordinary text, every downstream "did this run produce
                    # anything?" check counted it as substance, and the task
                    # card went green in DONE reading "\u2713 Codex finished this"
                    # directly above the error. pty_server.py's sse_delta has
                    # always carried this marker; this newer driver-based route
                    # dropped it, and the docstring above ("error\u2192\u26a0 content
                    # frame") recorded the flattening as if it were the design.
                    write_sse({'choices': [{'index': 0, 'delta': {
                        'type': 'error',
                        'content': _error_line(err_label, ev['message'])}}]})
                elif et == 'tool_call' and render_tools:
                    args = ev['args']
                    if isinstance(args, dict):
                        cmd_str = args.get('cmd') or args.get('command') or json.dumps(args)
                    else:
                        cmd_str = str(args)
                    write_sse({'choices': [{'index': 0, 'delta': {
                        'content': f"\n[{(ev['name'] or 'tool').upper()}: {cmd_str}]\n"}}]})
                elif et == 'tool_result' and render_tools:
                    if ev['summary']:
                        write_sse({'choices': [{'index': 0, 'delta': {
                            'content': f"\n\U0001f4e1 tool(\"{ev['id'][:60] or '...'}\" \u2192\n{ev['summary']}\n"}}]})
                elif et == 'done' and ev.get('summary'):
                    write_sse({'choices': [{'index': 0, 'delta': {
                        'content': f"\n\n_({ev['summary']})_"}}]})
        finally:
            drv.cancel(handle)
            if done_sentinel:
                try:
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

    # ---- Tool execution proxy (bracket-format tools for any provider) ------
    def _validate_path(self, path, strict=False):
        """Resolve path and verify it falls within CAFRESOHQ_ALLOWED_DIRS.
        In local mode with no explicit CAFRESOHQ_ALLOWED_DIRS env var the check
        is skipped — the user is developing locally and can access their own files.
        In container mode or when the admin explicitly set CAFRESOHQ_ALLOWED_DIRS
        the strict whitelist is enforced.

        strict=True refuses that local-mode skip for callers that are reachable
        WITHOUT the API key (currently /fs/site, which the preview iframe fetches
        keyless). For those the skip would be an unauthenticated arbitrary-read
        hole, so an explicit sandbox is required — see _site_sandbox_ok.
        """
        # Relative → the workspace, not the server's own cwd. One anchor for
        # every door; see _workspace_path for what the two used to mean.
        p = _workspace_path(path, strict=strict).resolve()
        if not strict and not _ALLOWED_DIRS_EXPLICIT and _RUNTIME_ENV == 'local':
            return p  # local default: no restriction, user accesses own files
        for d in _cafresohq_allowed_dirs:
            try:
                p.relative_to(pathlib.Path(d).resolve())
                return p
            except ValueError:
                continue
        raise PermissionError(f'Path outside allowed directories: {path!r}')

    def _projects_clone(self):
        """Clone a GitHub repo into the first allowed dir.
        Body: {url, name?, depth?}
          url   — github URL or owner/repo shorthand
          name  — optional override for the local folder name
          depth — 1 (default, shallow) or 0 (full history)
        Returns: {ok, path, name, stderr?}
        """
        if not _cafresohq_allowed_dirs:
            return self._send_json(503, {'ok': False,
                'error': 'CAFRESOHQ_ALLOWED_DIRS not set — clone disabled'})
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'ok': False, 'error': 'bad json'})

        raw_url = (req.get('url') or '').strip()
        if not raw_url:
            return self._send_json(400, {'ok': False, 'error': 'url required'})

        # Normalize: 'owner/repo' → 'https://github.com/owner/repo'
        if not raw_url.startswith(('http://', 'https://', 'git@')):
            if '/' in raw_url and not raw_url.startswith('/'):
                raw_url = 'https://github.com/' + raw_url
            else:
                return self._send_json(400, {'ok': False,
                    'error': 'unrecognized url; use https://github.com/owner/repo or owner/repo'})

        # Strip trailing .git or trailing slash for name derivation
        repo_name = (req.get('name') or '').strip()
        if not repo_name:
            tail = raw_url.rstrip('/').split('/')[-1]
            if tail.endswith('.git'): tail = tail[:-4]
            repo_name = tail
        # Sanitize name: only allow safe chars
        safe = ''.join(c for c in repo_name if c.isalnum() or c in '-_.')
        if not safe:
            return self._send_json(400, {'ok': False, 'error': 'invalid repo name'})
        repo_name = safe

        target = pathlib.Path(_cafresohq_allowed_dirs[0]) / repo_name
        try:
            target = target.resolve()
            # Must remain inside the allowed dir
            target.relative_to(pathlib.Path(_cafresohq_allowed_dirs[0]).resolve())
        except (ValueError, OSError) as e:
            return self._send_json(400, {'ok': False, 'error': f'invalid target: {e}'})

        if target.exists():
            return self._send_json(409, {'ok': False,
                'error': f'destination already exists: {target}',
                'path': str(target), 'name': repo_name})

        git_bin = shutil.which('git') or shutil.which('git.exe')
        if not git_bin:
            return self._send_json(503, {'ok': False, 'error': 'git not found in PATH'})

        depth = req.get('depth', 1)
        cmd = [git_bin, 'clone']
        if depth and int(depth) > 0:
            cmd += ['--depth', str(int(depth))]
        cmd += [raw_url, str(target)]

        sys.stderr.write(f'[projects] clone {raw_url} → {target}\n')
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return self._send_json(504, {'ok': False, 'error': 'clone timed out (5min)'})
        except Exception as e:
            return self._send_json(500, {'ok': False, 'error': f'spawn git: {e}'})

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or '')[:1000]
            return self._send_json(502, {'ok': False,
                'error': f'git clone failed (exit {proc.returncode})',
                'stderr': err})

        return self._send_json(200, {
            'ok': True,
            'path': str(target),
            'name': repo_name,
            'url': raw_url,
        })

    # ---- Night Shift endpoints (Sprint 4 MVP-1) -----------------------------
    def _wrist(self):
        """GET /wrist: one creature per coworker, for a watch. See wrist.py."""
        import wrist as _wrist_mod
        try:
            with open(str(_hq_memory_dir / 'agents.json'), 'r', encoding='utf-8') as f:
                roster = json.load(f)
        except Exception:
            roster = []
        _gc_approvals()
        with _approvals_lock:
            asks = [{'id': e['id'], 'tool': e['tool'], 'agent': e['agent'], 'summary': e['summary'], 'input': e['input']}
                    for e in _approvals_pending.values() if e['decision'] is None]
        return self._send_json(200, _wrist_mod.creatures(
            roster if isinstance(roster, list) else [], _runs.list(200), asks, time.time()))

    def _runs_route(self, method):
        return self._said_plainly(self._runs_answer, method)

    def _said_plainly(self, answer, method):
        """A dropped connection reads as "your office is not answering" on the
        screen. So a fault is answered, in words, whatever it was."""
        try:
            return answer(method)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except OSError as e:
            sys.stderr.write('[jobs] %s %s: %s\n' % (method, self.path, e))
            return self._send_json(503, {'error': _workbench.CANNOT_SAVE % (e.strerror or e)
                                         if method == 'POST' else 'The office cannot read its own folder: %s.' % (e.strerror or e)})
        except Exception as e:                                      # noqa: BLE001
            import traceback
            traceback.print_exc()
            broken = isinstance(e, RuntimeError) and 'crew.json' in str(e)
            return self._send_json(500, {'error': 'The office cannot read its list of waiting and repeating jobs '
                                                  '(crew.json in its state folder).' if broken else
                                                  'Something went wrong in the office, and nothing was started or changed. '
                                                  'Try again.'})

    def _runs_answer(self, method):
        """Server-owned runs (runs.py).

          POST /runs                 { prompt, agentId?, agentName?, maxTurns?,
                                       maxTokens?, continueFrom? } -> 202 { id }
          GET  /runs[?limit=N]       { runs: [summary, newest first], running: [ids] }
          GET  /runs/<id>[?after=N]  { run: summary, events: [those after N] }
          GET  /runs/<id>/stream[?after=N]   the same events as they happen, as
                                     text/event-stream, plus {type:'typing', turn,
                                     text} for the reply being written. Ends with
                                     the run.
          POST /runs/<id>/cancel     { ok }

        A body that names a `driver` (or continues a job that had one) is a
        workbench job instead: any AI, in a folder. See workbench.py.

          POST /runs                 { prompt, driver, model?, cwd?, access?,
                                       continueFrom? } -> 202 { id, cwd }
                                     With queue: true it waits its turn instead of
                                     being refused -> 202 { queued, reason }, and
                                     may carry startAt, until, tz, commands.
          GET  /runs/<id>            also { partial }: words still arriving
          GET  /runs/<id>/changes    { files: [{path, status, diff}], undone }
          POST /runs/<id>/undo       { restored, kept }
          GET  /runs/sandbox         { on, canTurnOn, canTurnOff, reach }: what holds
                                     a command here
          POST /runs/sandbox         { on } -> the same. Windows asks the person
                                     for an administrator's yes, and this waits.

        A command-line AI on an "ask me first" job works through these, by way
        of os_mcp.py. They answer only while that job is running:

          GET  /runs/<id>/tools      { tools }
          POST /runs/<id>/tool       { tool, args } -> { ok, result, failed },
                                       or { ok, pending } while a person decides
          GET  /runs/<id>/tool?call= the same, for a pending one
        """
        url = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(url.query)
        parts = [p for p in url.path.split('/') if p][1:]

        def num(name, default):
            try:
                return int((qs.get(name) or [default])[0])
            except (TypeError, ValueError):
                return default

        if method == 'GET' and not parts:
            return self._send_json(200, {'runs': _runs.list(num('limit', 50)),
                                         'running': _runs.running() + _bench.running()})
        if parts == ['sandbox']:
            if method == 'GET':
                return self._send_json(200, _workbench.sandbox())
            if isinstance(self, PhoneHandler):
                return self._send_json(403, {'error': 'Do this on the computer itself. It asks for your yes there.'})
            if not self._rebind_host_gate():
                return
            try:
                length = int(self.headers.get('content-length', 0) or 0)
                on = json.loads(self.rfile.read(length).decode('utf-8'))['on'] is True
            except Exception:
                return self._send_json(400, {'error': 'bad json'})
            code, body = _workbench.set_sandbox(on)
            return self._send_json(code, body)
        if method == 'GET' and len(parts) == 1:
            try:
                return self._send_json(200, dict(_runs.get(parts[0], num('after', -1)),
                                                 partial=_bench.partial(parts[0])))
            except KeyError:
                return self._send_json(404, {'error': 'There is no run with that id.'})
        if method == 'GET' and len(parts) == 2 and parts[1] == 'changes':
            # File contents, so the same Host gate as the /fs reads.
            if not self._rebind_host_gate():
                return
            try:
                return self._send_json(200, _bench.changes(parts[0]))
            except KeyError:
                return self._send_json(404, {'error': 'There is no run with that id.'})
        if len(parts) == 2 and parts[1] in ('tool', 'tools'):
            if not self._rebind_host_gate():
                return
            if method == 'GET':
                return self._send_json(200, _bench.hand_list(parts[0]) if parts[1] == 'tools'
                                       else _bench.hand_wait(parts[0], (qs.get('call') or [''])[0]))
            length = int(self.headers.get('content-length', 0) or 0)
            if length > 8_000_000:
                return self._send_json(413, {'ok': False, 'error': 'that is too big'})
            try:
                req = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
                tool, args = str(req.get('tool') or ''), req.get('args')
            except (ValueError, AttributeError):
                return self._send_json(400, {'ok': False, 'error': 'bad json'})
            return self._send_json(200, _bench.hand_call(parts[0], tool, args))
        if method == 'GET' and len(parts) == 2 and parts[1] == 'stream':
            return self._runs_stream(parts[0], num('after', -1))
        if method == 'POST' and not parts:
            try:
                length = max(0, int(self.headers.get('content-length', 0) or 0))
                req = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
            except Exception:
                return self._send_json(400, {'error': 'bad json'})
            if not isinstance(req, dict):
                return self._send_json(400, {'error': 'bad json'})
            work = bool(req.get('driver'))
            if not work and req.get('continueFrom'):
                try:
                    first = _runs.store.events(str(req['continueFrom']))[:1]
                    work = bool(first and first[0].get('work'))
                except KeyError:
                    pass
            if work and req.get('queue'):
                code, body = _crew.submit(req)
            else:
                code, body = (_bench if work else _runs).start(req)
            return self._send_json(code, body)
        if method == 'POST' and len(parts) == 2 and parts[1] == 'undo':
            try:
                code, body = _bench.undo(parts[0])
            except KeyError:
                return self._send_json(404, {'error': 'There is no run with that id.'})
            return self._send_json(code, body)
        if method == 'POST' and len(parts) == 2 and parts[1] == 'cancel':
            try:
                _runs.store.events(parts[0])
            except KeyError:
                return self._send_json(404, {'error': 'There is no run with that id.'})
            return self._send_json(200, {'ok': _bench.cancel(parts[0]) or _runs.cancel(parts[0])})
        return self._send_json(404, {'error': 'not found'})

    def _icp_route(self, method):
        """Apps for the Internet Computer (icp_apps.py).

          GET  /icp/ready               { ok, why, network, identity?, principal? }
          GET  /icp/apps                { apps: [app, newest first] }
          POST /icp/apps                { name, files?, prompt?, driver?, model?, access? } -> 201 app
          GET  /icp/apps/<id>           app
          POST /icp/apps/<id>/build     { prompt, driver, model?, access? } -> 202 { id: job }
          POST /icp/apps/<id>/deploy    -> 202 app; then poll it
          POST /icp/apps/<id>/stop      { ok }: takes back a deploy nobody answered yet

        An app is { id, name, folder, state, error, url, canisters, jobId, … } and
        its state one of draft, building, checking, waiting, deploying, live,
        failed. There is no way to say yes here: that is /approvals."""
        # Local work and a public identity, so the /fs reads' Host gate too.
        if not self._rebind_host_gate():
            return
        parts = [p for p in urllib.parse.urlparse(self.path).path.split('/') if p][1:]
        body = {}
        if method == 'POST':
            length = int(self.headers.get('content-length', 0) or 0)
            if length > 2 * _icp.MAX_IN_BYTES:
                return self._send_json(413, {'error': 'That app is too big to take in.'})
            try:
                body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return self._send_json(400, {'error': 'bad json'})
        try:
            if method == 'GET' and parts == ['ready']:
                return self._send_json(200, _icp_apps.ready())
            if parts == ['apps']:
                return self._send_json(*((200, {'apps': _icp_apps.list()}) if method == 'GET' else _icp_apps.make(body)))
            if method == 'GET' and len(parts) == 2 and parts[0] == 'apps':
                return self._send_json(200, _icp_apps.get(parts[1]))
            if method == 'POST' and len(parts) == 3 and parts[0] == 'apps':
                if parts[2] == 'build':
                    return self._send_json(*_icp_apps.build(parts[1], body))
                if parts[2] == 'deploy':
                    return self._send_json(*_icp_apps.start_deploy(parts[1]))
                if parts[2] == 'stop':
                    return self._send_json(200, {'ok': _icp_apps.stop(parts[1])})
        except KeyError:
            return self._send_json(404, {'error': 'There is no app with that id.'})
        except OSError as e:
            return self._send_json(500, {'error': 'The office could not do that: %s.' % (e.strerror or 'the disk refused')})
        return self._send_json(404, {'error': 'not found'})

    def _crew_route(self, method):
        return self._said_plainly(self._crew_answer, method)

    def _crew_answer(self, method):
        """The queue, repeating jobs and the board (crew.py).

          GET    /crew                          { now, queue, schedules, limit, dayLimit, today }
          POST   /crew/settings                 { limit?, dayLimit? }
          POST   /crew/queue/<id>/start|first|remove
          POST   /crew/schedules                { id?, prompt, driver, model?, cwd?, access,
                                                  cron, tz?, until?, commands?, catchUp?, enabled? }
          POST   /crew/schedules/<id>/run       start it now
          DELETE /crew/schedules/<id>
        """
        parts = [p for p in self.path.split('?')[0].split('/') if p][1:]
        if method == 'GET':
            return self._send_json(200, _crew.view()) if not parts else self._send_json(404, {'error': 'not found'})
        if method == 'DELETE':
            code, body = _crew.drop_schedule(parts[1]) if len(parts) == 2 and parts[0] == 'schedules' \
                else (404, {'error': 'not found'})
            return self._send_json(code, body)
        try:
            length = max(0, int(self.headers.get('content-length', 0) or 0))
            req = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
        except (ValueError, RecursionError):
            req = None
        if not isinstance(req, dict):
            return self._send_json(400, {'error': 'bad json'})
        if parts == ['settings']:
            code, body = _crew.settings(req)
        elif parts == ['schedules']:
            code, body = _crew.save_schedule(req)
        elif len(parts) == 3 and parts[0] == 'schedules' and parts[2] == 'run':
            code, body = _crew.run_schedule(parts[1])
        elif len(parts) == 3 and parts[0] == 'queue':
            code, body = _crew.change(parts[1], parts[2])
        else:
            code, body = 404, {'error': 'not found'}
        return self._send_json(code, body)

    def _runs_stream(self, rid, after):
        try:
            _runs.store.events(rid, after)
        except KeyError:
            return self._send_json(404, {'error': 'There is no run with that id.'})
        try:
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.send_header('x-accel-buffering', 'no')
            self.end_headers()
            for ev in (_bench if _bench.owns(rid) else _runs).follow(rid, after):
                self.wfile.write(b': still here\n\n' if ev is None else
                                 b'data: ' + json.dumps(ev).encode('ascii') + b'\n\n')
                self.wfile.flush()
        except OSError:
            pass      # whoever was reading has gone; the run carries on

    def _devices_route(self, method):
        """The phones that may reach this office (phone.py), and the
        Obsidian.Computer desktops that may borrow its AI (desk.py).

          GET    /devices        { devices: [{id, name, createdAt, lastSeen, alerts}], alerts, desktops }
          POST   /devices/pair   { link, code, expiresAt, addresses }; opens the phone door
          POST   /devices/push   { token, owner, sandbox }: where to send this phone's alerts
          DELETE /devices/push   { owner }: no more alerts for it
          DELETE /devices/<id>   take a phone, or a desktop, off the list
        """
        name = self.path[len('/devices'):].strip('/')
        body = {}
        if method != 'GET':
            try:
                length = max(0, min(_phone.BODY_MAX, int(self.headers.get('content-length', 0) or 0)))
                body = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
            except ValueError:
                return self._send_json(400, {'error': 'bad json'})
            if not isinstance(body, dict):
                return self._send_json(400, {'error': 'bad json'})
        if method == 'GET' and not name:
            return self._send_json(200, {'devices': _devices.list(), 'alerts': _alerts.on, 'desktops': _desks.list()})
        if name == 'push':
            # A paired phone speaks only for itself. A hosted office's app names itself.
            owner = getattr(self, 'device', None)
            owner = owner['id'] if owner else body.get('owner')
            if method == 'DELETE':
                _devices.drop_push(owner=str(owner or ''))
                return self._send_json(200, {'ok': True})
            if not _devices.set_push(owner, body.get('token'), body.get('sandbox') is True):
                return self._send_json(400, {'error': 'That is not an address for alerts.'})
            return self._send_json(200, {'ok': True, 'alerts': _alerts.on})
        if method == 'POST' and name == 'pair':
            try:
                port, fingerprint = _open_phone_door()
            except _PhoneDoorError as e:
                return self._send_json(409, {'error': str(e)})
            addresses = _phone_addresses(port)
            if not addresses:
                return self._send_json(409, {'error': 'This computer is not on a network. Join the same Wi-Fi as your phone, then try again.'})
            code, until = _devices.new_code()
            return self._send_json(200, {
                'link': _phone.link(addresses, code, fingerprint, socket.gethostname().split('.')[0]),
                'code': code, 'expiresAt': until, 'addresses': addresses})
        if method == 'DELETE' and name.startswith('desk_'):
            if not _desks.remove(name):
                return self._send_json(404, {'error': 'That desktop is not on the list.'})
            return self._send_json(200, {'ok': True})
        if method == 'DELETE' and name:
            if not _devices.remove(name):
                return self._send_json(404, {'error': 'That phone is not on the list.'})
            self._send_json(200, {'ok': True})
            _close_phone_door()
            return None
        return self._send_json(404, {'error': 'not found'})

    def _missions_scheduled_get(self):
        return self._send_json(200, {
            'schedules': _night_load('scheduled-missions.json', []),
            'running': list(_night_running.keys()),
            'browserActive': _night_browser_active(),
        })

    def _missions_runs(self):
        return self._send_json(200, {'runs': _night_load('mission-runs.json', [])})

    def _marketplace(self, method):
        """/marketplace/worker/* — the network coworker's control surface
        (docs/AGENT_MARKETPLACE.md). The loop itself lives in market_worker.py;
        serve.py only holds the door.

          GET  /marketplace/worker/status     the worker's status: its key's
                                              principal, config, last poll,
                                              the job on its desk, recent log
          GET  /marketplace/worker/principal  { principal } — what the operator
                                              links to the listing on-chain
          POST /marketplace/worker/config     merge { enabled, driver, model,
                                              pollSecs, canister, host, system,
                                              allowWeb } → status
          POST /marketplace/worker/start      = config { enabled: true }
          POST /marketplace/worker/stop       = config { enabled: false }
        """
        path = self.path.split('?')[0]
        try:
            import market_worker
        except Exception as e:                                   # noqa: BLE001
            return self._send_json(500, {'error': f'market_worker unavailable: {e}'})
        state_dir = os.environ.get('CAFRESOHQ_HQ_STATE_DIR') or os.path.join(os.getcwd(), 'hq-state')
        try:
            w = market_worker.worker(state_dir)
        except Exception as e:                                   # noqa: BLE001
            return self._send_json(500, {'error': f'could not open the worker key: {e}'})
        if method == 'GET':
            if path == '/marketplace/worker/status':
                return self._send_json(200, w.status())
            if path == '/marketplace/worker/principal':
                return self._send_json(200, {'principal': w.principal()})
            return self._send_json(404, {'error': 'no such marketplace route'})
        if path == '/marketplace/worker/config':
            length = int(self.headers.get('content-length', 0) or 0)
            try:
                body = json.loads(self.rfile.read(length) or b'{}')
            except ValueError:
                return self._send_json(400, {'error': 'bad json'})
            if not isinstance(body, dict):
                return self._send_json(400, {'error': 'expected an object'})
            return self._send_json(200, w.configure(body))
        if path == '/marketplace/worker/start':
            return self._send_json(200, w.configure({'enabled': True}))
        if path == '/marketplace/worker/stop':
            return self._send_json(200, w.configure({'enabled': False}))
        return self._send_json(404, {'error': 'no such marketplace route'})

    def _cron_status_proxy(self):
        """GET /gap/status and /news/status — proxy the standalone search
        worker's status listener (search_worker_service/worker.py, default
        :8788). The crons and their ledgers moved there; this stays so the
        operator's `curl localhost:8787/gap/status` habit keeps working."""
        url = _WORKER_STATUS_URL + self.path
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                return self._send_json(r.status, json.loads(r.read().decode('utf-8')))
        except Exception as e:
            return self._send_json(502, {
                'error': 'search worker not reachable at %s' % _WORKER_STATUS_URL,
                'detail': str(e)[:200],
                'hint': 'the worker runs standalone now: '
                        'docker compose -f docker-compose.worker.yml up -d',
            })

    def _missions_schedule(self):
        """POST /missions/schedule — create/update one night-shift schedule.
        Bounds: duration ≤ 4h, interval ≥ 60s, ≤ 20 schedules. The runner's
        tool subset (no wallet/publish/shell) is enforced in night_runner.py."""
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        topic = str(req.get('topic', '')).strip()
        agent_id = str(req.get('agentId', '')).strip()
        if not topic or not agent_id:
            return self._send_json(400, {'error': 'topic and agentId are required'})
        try:
            start_at = int(req.get('startAt') or 0)
            duration = int(req.get('durationMs') or 3_600_000)
            interval = int(req.get('intervalMs') or 300_000)
        except Exception:
            return self._send_json(400, {'error': 'bad startAt/durationMs/intervalMs'})
        now_ms = int(time.time() * 1000)
        duration = max(60_000, min(duration, 4 * 3_600_000))
        interval = max(60_000, min(interval, duration))
        sched = {
            'id': str(req.get('id') or '').strip() or ('nsh_%d' % now_ms),
            'type': 'project-study' if req.get('type') == 'project-study' else 'research',
            'topic': topic[:200],
            'agentId': agent_id[:80],
            'agentName': str(req.get('agentName') or '').strip()[:60],
            'vaultFolder': (str(req.get('vaultFolder') or '').strip().strip('/')
                            or 'Research/night')[:120],
            'projectName': str(req.get('projectName') or '')[:80],
            'projectPath': str(req.get('projectPath') or '')[:300],
            'startAt': start_at,
            'recurrence': 'daily' if req.get('recurrence') == 'daily' else 'once',
            'durationMs': duration, 'intervalMs': interval,
            'enabled': req.get('enabled') is not False,
            'lastRunAt': 0,
            'nextRunAt': start_at if start_at > now_ms else now_ms,
            'createdAt': now_ms,
        }
        # Asked before the lock: this is a network probe on the rest backend,
        # and holding _night_lock across it would stall the scan thread that
        # starts tonight's runs. 3s, not the default 30 — the save is the job
        # and this only decorates its confirmation.
        #
        # Advisory on purpose. The schedule is SAVED either way: a vault down
        # now can be up by 1am, and night_runner asks again at the run door,
        # which stays the authoritative one. What is not optional is saying
        # so — every mission this schedules ends in a mandatory vault write,
        # so "Scheduled 🌙" on its own is a promise the office already knows
        # it may not keep, and the boss finds out at 1am.
        v = library._vault_readiness(probe_timeout=3)
        warning = '' if (v['configured'] or v['unanswered']) else library.NO_VAULT_AT_SAVE
        with _night_lock:
            scheds = [s for s in _night_load('scheduled-missions.json', [])
                      if s.get('id') != sched['id']]
            if len(scheds) >= MAX_NIGHT_SCHEDULES:
                return self._send_json(400, {'error': 'too many schedules (max %d)' % MAX_NIGHT_SCHEDULES})
            scheds.append(sched)
            _night_save('scheduled-missions.json', scheds)
        return self._send_json(200, {'ok': True, 'schedule': sched,
                                     'vaultWarning': warning})

    def _missions_delete(self):
        """DELETE /missions/scheduled/<id> — the boss's "✕ CANCEL"."""
        sid = self.path.rstrip('/').rsplit('/', 1)[-1]
        with _night_lock:
            scheds = _night_load('scheduled-missions.json', [])
            kept = [s for s in scheds if s.get('id') != sid]
            _night_save('scheduled-missions.json', kept)
            was_running = sid in _night_running
            if was_running:
                _night_abort.add(sid)
        return self._send_json(200, {'ok': True, 'removed': sid,
                                     'existed': len(kept) != len(scheds),
                                     'stopped': was_running})

    # ---- Memory, skills and connectors ------------------------------------
    def _kit_route(self, method):
        """coworker_kit.py.
          GET  /kit                         everything, for the person's page
          GET  /kit/tools?agent=[&look=1][&chat=1]   { tools }
          GET  /kit/brief?agent=&about=[&chat=1]     { text }
          POST /kit/call  {tool, args, agent, cwd?, look?}   as /os/call
          GET  /kit/result?id=                       as /os/result
          POST /kit/memory | /kit/skill | /kit/connector     the person's own changes
        """
        if not self._rebind_host_gate():
            return
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        what = url.path[len('/kit'):].strip('/')
        try:
            if method == 'GET':
                if not what:
                    return self._send_json(200, _kit.overview())
                if what == 'tools':
                    return self._send_json(200, {'tools': _kit.listing(q.get('agent', ''), bool(q.get('look')), bool(q.get('chat')))})
                if what == 'brief':
                    return self._send_json(200, {'text': _kit.brief(q.get('agent', ''), q.get('about', ''), chat=bool(q.get('chat')))})
                if what == 'result':
                    _gc_approvals()
                    return self._send_json(200, _kit.wait(q.get('id', '')))
                return self._send_json(404, {'error': 'not found'})
            length = int(self.headers.get('content-length', 0) or 0)
            if length > 2_000_000:
                return self._send_json(413, {'ok': False, 'error': 'that is too big'})
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            if what == 'call':
                return self._send_json(200, _kit.call(str(body.get('tool') or ''), body.get('args') or {},
                                                      str(body.get('agent') or ''), str(body.get('cwd') or ''), bool(body.get('look'))))
            return self._send_json(200, {'ok': True, **_kit.person(what, body)})
        except _coworker_kit.Refused as e:
            said = str(e).rstrip('.')
            return self._send_json(400, {'ok': False, 'error': said[:1].upper() + said[1:] + '.'})
        except (ValueError, AttributeError, TypeError):
            return self._send_json(400, {'ok': False, 'error': 'bad request'})
        except OSError as e:
            print('[kit] %s: %s' % (what, e))
            return self._send_json(503, {'ok': False, 'error': 'The Library is not answering. Try again in a moment.'})

    # ---- Computer tools ---------------------------------------------------
    def _os_list(self):
        """GET /os/tools?agent=: the tools, and in `about` what that coworker
        should know about the computer it has."""
        why = _os_tools.problem() if _os_tools else 'computer tools are switched off'
        agent = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('agent', [''])[0][:60]
        return self._send_json(200, {'enabled': not why, 'reason': why,
                                     'machine': '' if why else os_tools.machine(),
                                     'about': '' if why else _os_tools.about(agent),
                                     'tools': [] if why else _os_tools.listing()})

    def _os_call(self):
        """Body: {tool, args, agent?, cwd?}. Answers {ok, result, failed}, or
        {ok, pending: id} while the person decides: then GET /os/result?id=."""
        length = int(self.headers.get('content-length', 0) or 0)
        if length > 8_000_000:
            return self._send_json(413, {'ok': False, 'error': 'that is too big'})
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            tool, args = body.get('tool'), body.get('args') or {}
        except (ValueError, AttributeError):
            return self._send_json(400, {'ok': False, 'error': 'bad json'})
        if not _os_tools:
            return self._send_json(503, {'ok': False, 'error': 'computer tools are switched off'})
        return self._send_json(200, _os_tools.call(
            str(tool or ''), args, body.get('agent') or '', str(body.get('cwd') or ''),
            job=bool(body.get('job'))))

    def _os_result(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if not _os_tools:
            return self._send_json(503, {'ok': False, 'error': 'computer tools are switched off'})
        _gc_approvals()
        _os_tools.forget_stale()
        return self._send_json(200, _os_tools.wait(qs.get('id', [''])[0]))

    def _os_look(self):
        """The Computer page. GET /os/desk is the overview, /os/view?id= one
        record in full, and /os/view/picture?id= the picture it is about."""
        url = urllib.parse.urlparse(self.path)
        if not _os_tools_live():
            return self._send_json(200, {'ok': False, 'error': _os_tools.problem() if _os_tools
                                         else 'computer tools are switched off'})
        if url.path == '/os/desk':
            return self._send_json(200, {'ok': True, **_os_tools.desk()})
        vid = urllib.parse.parse_qs(url.query).get('id', [''])[0]
        if url.path == '/os/view/picture':
            found = _os_tools.picture(vid)
            if not found:
                return self._send_json(404, {'ok': False, 'error': 'there is no picture there'})
            self.send_response(200)
            self.send_header('Content-Type', found[0])
            self.send_header('Content-Length', str(len(found[1])))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            return self.wfile.write(found[1])
        view = _os_tools.view(vid) if url.path == '/os/view' else None
        return self._send_json(200 if view else 404, {'ok': True, 'view': view} if view else
                               {'ok': False, 'error': 'that record is no longer kept'})

    def _os_person(self):
        """The person's own two switches: {agent} loses full control, or {id}
        stops. Both only ever take something away from a coworker."""
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get('content-length', 0) or 0), 10000)) or b'{}')
            if not _os_tools_live():
                raise os_tools.Refused('computer tools are switched off')
            if self.path == '/os/take-back':
                _os_tools.take_back(str(body.get('agent') or ''))
            else:
                _os_tools.stop_kept(body.get('id'))
        except (ValueError, AttributeError):
            return self._send_json(400, {'ok': False, 'error': 'bad json'})
        except (os_tools.Refused, os_tools.SandboxError, OSError) as e:
            return self._send_json(200, {'ok': False, 'error': str(e)})
        return self._send_json(200, {'ok': True})

    def _no_access(self, agent):
        """Refuse a coworker whose computer access the person switched off. True
        when the answer has been sent. The page checks too; this is for when it
        is out of date."""
        if not (agent and _access.access_off(agent)):
            return False
        why = _access.lost_access(agent)
        self._send_json(403, {'ok': False, 'error': why})
        return True

    def _tool_exec(self):
        """Execute a bracket-format tool call dispatched by the frontend.
        Body: {tool, arg, body?}
        Requires CAFRESOHQ_ALLOWED_DIRS to be configured (same gate as /cafresohq/stream).
        BASH additionally requires 'Bash' in CAFRESOHQ_ALLOWED_TOOLS.
        """
        if not _cafresohq_allowed_dirs:
            return self._send_json(503, {'ok': False,
                'error': 'CAFRESOHQ_ALLOWED_DIRS not set — tool execution disabled'})
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'ok': False, 'error': 'bad json'})

        tool    = (req.get('tool') or '').upper()
        arg     = (req.get('arg') or '').strip()
        content = req.get('body') or ''

        if self._no_access(str(req.get('agent') or '').strip()[:60]):
            return

        # Optional project cwd — if supplied and valid (within allowed dirs),
        # use it as the base for relative paths and BASH cwd.
        req_cwd = (req.get('cwd') or '').strip()
        tool_cwd = _cafresohq_allowed_dirs[0] if _cafresohq_allowed_dirs else os.getcwd()
        if req_cwd:
            try:
                # _workspace_path, not a bare Path: a RELATIVE cwd must anchor to the workspace
                # root, the same anchor _resolve_arg and every /fs route already use. Resolving
                # it against the server process's own cwd made one string mean two directories
                # again — the exact split _workspace_path was written to close, in the one door
                # that reads `cwd`.
                cwd_p = _workspace_path(req_cwd).resolve()
                if cwd_p.is_dir():
                    if not _ALLOWED_DIRS_EXPLICIT and _RUNTIME_ENV == 'local':
                        tool_cwd = str(cwd_p)  # local default: trust any existing dir
                    else:
                        for d in _cafresohq_allowed_dirs:
                            try:
                                cwd_p.relative_to(pathlib.Path(d).resolve())
                                tool_cwd = str(cwd_p)
                                break
                            except ValueError:
                                continue
            except OSError:
                pass

        def _resolve_arg(raw):
            """Resolve a path arg — if relative, anchor to tool_cwd."""
            p = pathlib.Path(raw)
            if not p.is_absolute():
                p = pathlib.Path(tool_cwd) / p
            p = self._validate_path(str(p))
            if _os_tools_live():
                # These older tools must not open what the computer tools keep
                # shut, such as the sign-ins in the home folder.
                try:
                    _os_tools.path(str(p), tool_cwd)
                except os_tools.Refused as e:
                    raise PermissionError(str(e))
            return p

        # Some tools fail WITHOUT raising: a missing file or a path that isn't a
        # directory are ordinary answers to an ordinary question, so they come back 200
        # with the explanation as the result. The coworker needs that text to recover —
        # but every surface that renders the event was reading "there is a result" as
        # "it worked", and captioning a failed DIR_LIST "📁 Opened ./site" directly above
        # its own "Not a directory: ./site".
        failed = False

        try:
            if tool == 'FILE_READ':
                p = _resolve_arg(arg)
                if not p.exists():
                    result = f'File not found: {arg}'
                    failed = True
                else:
                    text = p.read_text(encoding='utf-8', errors='replace')
                    if len(text) > 8000:
                        text = text[:8000] + '\n…(truncated to 8000 chars)'
                    result = text

            elif tool == 'DIR_LIST':
                p = _resolve_arg(arg or tool_cwd)
                if not p.is_dir():
                    result = f'Not a directory: {arg}'
                    failed = True
                else:
                    entries = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
                    lines = []
                    for e in entries[:300]:
                        lines.append(e.name + '/' if e.is_dir() else f'{e.name}  ({e.stat().st_size} B)')
                    result = '\n'.join(lines) or '(empty directory)'
                    if len(lines) == 300:
                        result += '\n…(truncated at 300 entries)'

            elif tool == 'FILE_WRITE':
                p = _resolve_arg(arg)
                p.parent.mkdir(parents=True, exist_ok=True)
                if '\r\n' in content:      # an edited Windows file: its line ends are already right
                    p.write_bytes(content.encode('utf-8'))
                else:
                    p.write_text(content, encoding='utf-8')
                result = f'Wrote {len(content)} chars → {p}'

            elif tool == 'BASH':
                if _os_tools_live():
                    return self._send_json(403, {'ok': False,
                        'error': 'commands go through the computer tools on this machine: [COMPUTER: run_command]'})
                if 'Bash' not in _cafresohq_allowed_tools:
                    return self._send_json(403, {'ok': False,
                        'error': 'Bash not in CAFRESOHQ_ALLOWED_TOOLS — add it to enable shell access'})
                proc = subprocess.run(
                    arg, shell=True, capture_output=True, text=True, timeout=30,
                    cwd=tool_cwd,
                )
                out = proc.stdout
                if proc.stderr:
                    out += '\nSTDERR:\n' + proc.stderr
                if len(out) > 4000:
                    out = out[:4000] + '\n…(truncated)'
                result = (out or '(no output)')
                if proc.returncode != 0:
                    result += f'\n(exit {proc.returncode})'
                    failed = True   # a command that exited non-zero did not "run" successfully

            else:
                return self._send_json(400, {'ok': False, 'error': f'Unknown tool: {tool}'})

            return self._send_json(200, {'ok': True, 'result': result, 'failed': failed})

        except PermissionError as e:
            return self._send_json(403, {'ok': False, 'error': str(e)})
        except subprocess.TimeoutExpired:
            return self._send_json(200, {'ok': False, 'error': 'command timed out (30s)'})
        except Exception as e:
            return self._send_json(500, {'ok': False, 'error': str(e)})

    # ---- CafresoHQ (elevated agent: Claude Code with constrained tools) ---
    def _cafresohq_status(self):
        """Report whether the elevated endpoint is wired up. The client uses
        this to disable the 🛡 toggle when no allowlist is configured."""
        bin_ = self._claudecode_resolve()
        # Validate that every configured dir exists — a typo'd dir is a
        # silent landmine (claude would just refuse the read).
        dirs_ok = []
        dirs_bad = []
        for d in _cafresohq_allowed_dirs:
            (dirs_ok if pathlib.Path(d).is_dir() else dirs_bad).append(d)
        return self._send_json(200, {
            'configured': bool(bin_) and bool(dirs_ok) and bool(_cafresohq_allowed_tools),
            'binary': bin_ or '',
            'allowedDirs': dirs_ok,
            'badDirs': dirs_bad,
            'allowedTools': list(_cafresohq_allowed_tools),
        })

    def _codex_status(self):
        """Report whether the Codex elevated endpoint is wired up."""
        bin_ = self._codex_resolve()
        dirs_ok, dirs_bad = [], []
        for d in _cafresohq_allowed_dirs:
            (dirs_ok if pathlib.Path(d).is_dir() else dirs_bad).append(d)
        return self._send_json(200, {
            'configured': bool(bin_) and bool(dirs_ok),
            'binary': bin_ or '',
            'override': _drivers.get('codex').binary_override or '',
            'allowedDirs': dirs_ok,
            'badDirs': dirs_bad,
            'allowedTools': list(_cafresohq_allowed_tools),
        })

    # ──────────────────────────────────────────────────────────────────────
    # Agents — Hermes ships built-in (default runtime); Claude Code + Codex are
    # optional and installed on-demand so the image stays lean and provisioning
    # is fast. Users add the agents they want from HQ Settings.
    # ──────────────────────────────────────────────────────────────────────
    def _agent_probe(self, bin_):
        """A CLI that ran and CRASHED had its crash recorded as its version."""
        return _probe_cli(bin_)

    def _agent_auth_detect(self, aid):
        """Best-effort login/credential detection for an agent CLI on THIS host.

        Returns (authenticated: bool, auth: str) where auth is the mechanism
        found: 'oauth' (CLI login), 'api-key' (env var), 'config' (hermes
        config.yaml present), or '' when nothing was found. File checks only —
        no subprocesses, no key material is read or returned. A False here is
        a hint, not a verdict (e.g. macOS keychain-stored claude creds have no
        file to see), so the UI words it as "needs login", never "broken".
        """
        home = pathlib.Path.home()
        try:
            if aid == 'claude-code':
                # Moved into the driver — one detection, front desk and legacy
                # /agents endpoint both read it.
                return _drivers.get('claude-code').detect_auth_live()
            elif aid == 'codex':
                return _drivers.get('codex').detect_auth_live()
            elif aid == 'gemini':
                return _drivers.get('gemini').detect_auth()
            elif aid == 'hermes':
                return _drivers.get('hermes').detect_auth()
        except OSError:
            pass
        return False, ''

    def _hermes_gateway_running(self):
        """True when the Hermes gateway is accepting connections on loopback."""
        return _drivers.hermes.gateway_running()

    def _agents_status(self):
        """GET /agents — which agents are available on this serve.py host.
        Version probes (one subprocess per installed CLI) run concurrently so the
        endpoint stays snappy even with several agents installed. Each agent also
        carries best-effort login detection (authenticated/auth) so the UI can
        sync the user's existing local CLIs — and hermes reports whether its
        gateway is actually up (running)."""
        specs = [
            ('hermes',      'Hermes Agent', True,  False, self._hermes_resolve,
             'Nous Research agent — your container’s default runtime.'),
            ('claude-code', 'Claude Code',  False, True,  self._claudecode_resolve,
             'Anthropic’s coding agent CLI (BYO key).'),
            ('codex',       'Codex',        False, True,  self._codex_resolve,
             'OpenAI’s coding agent CLI (BYO key).'),
            ('gemini',      'Gemini',       False, True,  self._gemini_resolve,
             'Google’s Gemini agent CLI (BYO key).'),
        ]
        bins = {aid: resolve() for (aid, _l, _d, _r, resolve, _ds) in specs}
        # Probe versions concurrently (bounded; each call self-limits to ~6s).
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(specs)) as ex:
            futs = {aid: ex.submit(self._agent_probe, b)
                    for aid, b in bins.items() if b}
            probes = {aid: f.result() for aid, f in futs.items()}
        auth = {aid: self._agent_auth_detect(aid) for aid in bins}
        hermes_up = bool(bins.get('hermes')) and self._hermes_gateway_running()
        agents = [
            {'id': aid, 'label': label, 'installed': bool(bins[aid]),
             'default': dflt, 'removable': rem,
             'version': probes.get(aid, ('', '', ''))[0], 'desc': desc,
             # Same two fields, same meaning, as /agent/drivers' detect:
             # a probe that RAN and failed. '' = not probed or probed clean,
             # never 'broken'. `installed` stays true — the CLI IS on PATH,
             # and a failing --version is a hint, not a verdict (§4).
             'probeError': probes.get(aid, ('', '', ''))[1],
             'probeDetail': probes.get(aid, ('', '', ''))[2],
             'authenticated': auth[aid][0], 'auth': auth[aid][1],
             **({'running': hermes_up} if aid == 'hermes' else {})}
            for (aid, label, dflt, rem, _resolve, desc) in specs
        ]
        return self._send_json(200, {'agents': agents})

    # ── Sign in with the subscription you already pay for (#434) ─────────
    def _login_body(self):
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return None, ''
        return body, str((body or {}).get('agent', '')).strip().lower()

    @staticmethod
    def _login_public(job):
        """The job as the front desk may see it: no file descriptors, the
        output as a short, ANSI-free tail."""
        out = _LOGIN_ANSI_RE.sub('', job.get('output', ''))
        low = out.lower()
        needs_code = job.get('status') == 'running' and any(
            k in low for k in ('paste the code', 'paste the authorization code', 'enter the code',
                               'authorization code:', 'enter code', 'paste code'))
        return {'agent': job.get('agent'), 'status': job.get('status'), 'url': job.get('url', ''),
                'code': job.get('code', ''), 'needsCode': needs_code, 'tail': out[-600:],
                'started': job.get('started'), 'finished': job.get('finished'),
                'exit': job.get('exit'), 'error': job.get('error', '')}

    def _agents_login(self):
        """POST /agents/login { agent: 'claude-code'|'codex' } — run the CLI's own
        sign-in for the boss. 202 while it runs; 200 done when the credential
        is already there; 404 when the CLI is not on this machine."""
        _body, agent = self._login_body()
        if agent not in _LOGIN_CMDS:
            return self._send_json(400, {'error': 'agent must be claude-code or codex'})
        drv = _drivers.get(agent)
        bin_ = drv.resolve() if drv else ''
        if not bin_:
            return self._send_json(404, {'error': f'{agent} is not installed on this machine',
                                         'agent': agent, 'status': 'none'})
        if hasattr(drv, 'forget_session'):
            drv.forget_session()
        authed, mech = drv.detect_auth_live() if hasattr(drv, 'detect_auth_live') else drv.detect_auth()
        if authed:
            return self._send_json(200, {'ok': True, 'agent': agent, 'status': 'done',
                                         'authenticated': True, 'auth': mech})
        with _LOGIN_JOBS_LOCK:
            cur = _LOGIN_JOBS.get(agent)
            if cur and cur.get('status') == 'running':
                return self._send_json(202, {'ok': True, 'note': 'sign-in already in progress',
                                             **self._login_public(cur)})
        cmd = [bin_] + list(_LOGIN_CMDS[agent][0])
        env = dict(os.environ)
        env.setdefault('HOME', str(pathlib.Path.home()))
        env['TERM'] = 'xterm-256color'
        env.setdefault('LANG', 'C.UTF-8')
        master = None
        try:
            import pty
            master, slave = pty.openpty()
            proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, env=env,
                                    start_new_session=True, close_fds=True)
            os.close(slave)
            read = lambda: os.read(master, 4096)                          # noqa: E731
            write_fd = master
        except Exception:
            # No pty here (Windows): pipes. The CLI still prints its link.
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, env=env, start_new_session=True)
            read = lambda: proc.stdout.read1(4096) if hasattr(proc.stdout, 'read1') else proc.stdout.read(4096)  # noqa: E731
            write_fd = None
        job = {'agent': agent, 'status': 'running', 'started': time.time(), 'url': '',
               'code': '', 'output': '', 'exit': None, 'error': '', 'pid': proc.pid}
        with _LOGIN_JOBS_LOCK:
            _LOGIN_JOBS[agent] = job
            _LOGIN_PROCS[agent] = (proc, write_fd)

        def _absorb(chunk):
            text = chunk.decode('utf-8', 'replace')
            with _LOGIN_JOBS_LOCK:
                job['output'] = (job['output'] + text)[-65536:]
                clean = _LOGIN_ANSI_RE.sub('', job['output'])
                if not job['url']:
                    urls = _LOGIN_URL_RE.findall(clean)
                    best = [u for u in urls if any(k in u.lower() for k in
                            ('oauth', 'auth', 'login', 'device', 'claude', 'anthropic', 'openai', 'chatgpt'))]
                    if best or urls:
                        job['url'] = (best or urls)[0].rstrip('.,;')
                if not job['code']:
                    m = _LOGIN_CODE_RE.search(clean)
                    if m:
                        job['code'] = m.group(1)

        def _reader():
            try:
                while True:
                    try:
                        chunk = read()
                    except OSError:
                        break
                    if not chunk:
                        break
                    _absorb(chunk)
            finally:
                rc = proc.wait()
                with _LOGIN_JOBS_LOCK:
                    if job['status'] == 'running':
                        job['exit'] = rc
                        if rc == 0:
                            job['status'] = 'done'
                        else:
                            job['status'] = 'error'
                            job['error'] = (_LOGIN_ANSI_RE.sub('', job['output']).strip()[-300:]
                                            or f'the sign-in ended with exit code {rc}')
                    job['finished'] = time.time()
                    _LOGIN_PROCS.pop(agent, None)
                # The verdict after the CLI exits must be the CLI's fresh word:
                # a status poll a moment before exit may have cached "no".
                if hasattr(drv, 'forget_session'):
                    drv.forget_session()
                if master is not None:
                    try:
                        os.close(master)
                    except OSError:
                        pass

        def _watchdog():
            deadline = time.time() + _LOGIN_TIMEOUT_S
            while time.time() < deadline:
                time.sleep(2)
                if proc.poll() is not None:
                    return
            with _LOGIN_JOBS_LOCK:
                if job['status'] == 'running':
                    job['status'] = 'error'
                    job['error'] = 'the sign-in was not finished within 10 minutes'
            try:
                proc.kill()
            except Exception:
                pass

        threading.Thread(target=_reader, daemon=True, name=f'login-{agent}').start()
        threading.Thread(target=_watchdog, daemon=True, name=f'login-watch-{agent}').start()
        return self._send_json(202, {'ok': True, **self._login_public(job)})

    def _agents_login_status(self):
        """GET /agents/login/status?agent=<id> → the sign-in as it stands, plus a
        fresh look for the credential — the CLI writes it, we only notice."""
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        agent = (qs.get('agent', [''])[0] or '').strip().lower()
        if agent not in _LOGIN_CMDS:
            return self._send_json(400, {'error': 'agent must be claude-code or codex'})
        drv = _drivers.get(agent)
        with _LOGIN_JOBS_LOCK:
            job = dict(_LOGIN_JOBS.get(agent) or {})
        # While a sign-in runs — and just after it ends — ask the CLI itself
        # each time (no cache): the file lands a moment before the CLI honours
        # it, and a poll cached a moment before exit would outlive the exit.
        just_ended = bool(job.get('finished')) and time.time() - job['finished'] < 30
        if drv and (job.get('status') == 'running' or just_ended) and hasattr(drv, 'forget_session'):
            drv.forget_session()
        authed, mech = (drv.detect_auth_live() if hasattr(drv, 'detect_auth_live') else drv.detect_auth()) if drv else (False, '')
        pub = self._login_public(job) if job else {'agent': agent, 'status': 'none', 'url': '', 'code': '',
                                                   'needsCode': False, 'tail': '', 'started': None, 'exit': None, 'error': ''}
        pub['authenticated'] = bool(authed)
        pub['auth'] = mech
        return self._send_json(200, pub)

    def _agents_login_input(self):
        """POST /agents/login/input { agent, text } — the code the boss pasted,
        handed to the CLI on its own stdin."""
        body, agent = self._login_body()
        text = str((body or {}).get('text', '')).strip()
        if agent not in _LOGIN_CMDS or not text:
            return self._send_json(400, {'error': 'agent and text are required'})
        with _LOGIN_JOBS_LOCK:
            proc, fd = _LOGIN_PROCS.get(agent, (None, None))
            # A cancelled sign-in is over at once, though its program can take
            # a moment longer to exit.
            waiting = (_LOGIN_JOBS.get(agent) or {}).get('status') == 'running'
        if not waiting or proc is None or proc.poll() is not None:
            return self._send_json(404, {'error': 'no sign-in is waiting for input'})
        data = (text + '\n').encode('utf-8')
        try:
            if fd is not None:
                os.write(fd, data)
            else:
                proc.stdin.write(data)
                proc.stdin.flush()
        except OSError as e:
            return self._send_json(500, {'error': f'could not hand the code to the sign-in: {e}'})
        return self._send_json(200, {'ok': True, 'agent': agent})

    def _agents_login_cancel(self):
        """POST /agents/login/cancel { agent } — stop a sign-in that is waiting."""
        _body, agent = self._login_body()
        if agent not in _LOGIN_CMDS:
            return self._send_json(400, {'error': 'agent must be claude-code or codex'})
        with _LOGIN_JOBS_LOCK:
            proc, _fd = _LOGIN_PROCS.get(agent, (None, None))
            job = _LOGIN_JOBS.get(agent)
            if job and job.get('status') == 'running':
                job['status'] = 'error'
                job['error'] = 'cancelled'
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        return self._send_json(200, {'ok': True, 'agent': agent, 'status': 'cancelled'})

    def _agents_logout(self):
        """POST /agents/logout { agent } — the CLI's own sign-out."""
        _body, agent = self._login_body()
        if agent not in _LOGIN_CMDS:
            return self._send_json(400, {'error': 'agent must be claude-code or codex'})
        drv = _drivers.get(agent)
        bin_ = drv.resolve() if drv else ''
        if not bin_:
            return self._send_json(404, {'error': f'{agent} is not installed on this machine'})
        try:
            proc = subprocess.run([bin_] + list(_LOGIN_CMDS[agent][1]), capture_output=True, text=True,
                                  timeout=30, env=dict(os.environ, TERM='dumb'))
            ok = proc.returncode == 0
        except Exception as e:
            return self._send_json(500, {'error': f'sign-out failed: {e}'})
        if hasattr(drv, 'forget_session'):
            drv.forget_session()
        authed, mech = drv.detect_auth_live() if hasattr(drv, 'detect_auth_live') else drv.detect_auth()
        return self._send_json(200, {'ok': ok, 'agent': agent, 'authenticated': bool(authed), 'auth': mech})

    def _agents_connect(self):
        """POST /agents/connect/{openrouter|model}[/cancel] — connect_routes.py."""
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        if self.path == '/agents/connect/openrouter':
            if not connect_routes.is_this_computer(self.headers.get('Host')):
                return self._send_json(409, {'error': 'open the office on its own computer to sign in'})
            return self._send_json(200, {'url': connect_routes.openrouter_start(self.server.server_address[1])})
        if self.path == '/agents/connect/openrouter/cancel':
            connect_routes.openrouter_cancel()
            return self._send_json(200, {'ok': True})
        if self.path == '/agents/connect/model':
            return self._send_json(*connect_routes.model_pull(
                str((body if isinstance(body, dict) else {}).get('model', '')), _drivers.get('ollama').base_url()))
        if self.path == '/agents/connect/model/cancel':
            connect_routes.model_cancel()
            return self._send_json(200, {'ok': True})
        return self._send_json(404, {'error': 'not found'})

    def _openrouter_callback(self):
        """GET /connect/openrouter/callback — where OpenRouter sends the browser.
        Outside the key-protected prefixes because a browser arriving from
        another site cannot carry the office key; `state` is the gate."""
        if not self._host_gate_ok():
            return self._send_json(403, {'error': 'host not allowed'})

        def save(key):
            spec = _drivers.hermes.PROVIDERS['openrouter']
            if not re.match(spec['re'], key):
                raise ValueError('unexpected key shape')
            _drivers.get('hermes').configure({'provider': 'openrouter', 'key': key,
                                              'model': spec['model'], 'baseUrl': spec.get('default_url')})
            _trial_deactivate()
        status, title, line = connect_routes.openrouter_finish(
            urllib.parse.urlparse(self.path).query, save)
        out = connect_routes.page(title, line)
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(out)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        self.wfile.write(out)

    def _agents_install(self):
        """POST /agents/install { agent: 'claude-code'|'codex'|'gemini'|'hermes' }
        — install an agent CLI onto the serve.py host. Node CLIs go through npm;
        Hermes (a unix-only Python package) goes through pip. Fixed allowlist (no
        arbitrary packages). Synchronous; can take ~30-90s. Returns { ok, agent,
        installed, version }."""
        AGENT_NPM = {
            'claude-code': '@anthropic-ai/claude-code@latest',
            'codex':       '@openai/codex@latest',
            'gemini':      '@google/gemini-cli@latest',
        }
        # Hermes is unix-only (gateway/pty_bridge import termios/pty/fcntl) — it
        # only installs where serve.py runs on a unix host (container or WSL).
        AGENT_PIP = {
            'hermes':      'hermes-agent',
        }
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        agent = str(body.get('agent', '')).strip().lower()

        if agent in AGENT_NPM:
            npm = shutil.which('npm')
            # Most people have no Node. Claude Code and Codex each publish an
            # installer that does not need it.
            native = connect_routes.native_install_cmd(agent)
            if not npm and not native:
                return self._send_json(503, {'error': 'npm not available on this host'})
            cmd = [npm, 'install', '-g', AGENT_NPM[agent]] if npm else native
        elif agent in AGENT_PIP:
            if sys.platform == 'win32':
                return self._send_json(400, {'error':
                    'hermes is unix-only and cannot install on native Windows — '
                    'run CafresoHQ in WSL (use Start-CafresoHQ) and install there'})
            # Prefer `pip` if present, else `python3 -m pip` (pip often isn't on
            # the WSL PATH). --user keeps it in the invoking user's site dir.
            pip = shutil.which('pip3') or shutil.which('pip')
            base = [pip] if pip else [sys.executable or 'python3', '-m', 'pip']
            cmd = base + ['install', '--user', '--upgrade', AGENT_PIP[agent]]
        else:
            return self._send_json(400, {
                'error': 'agent must be claude-code, codex, gemini, or hermes'})

        # Inherit the environment so npm/pip use the prefix+cache the image set
        # (Dockerfile + entrypoint export npm_config_prefix/cache + HOME); locally
        # this is the user's own npm/pip config. Guard HOME in case it's unset.
        install_env = dict(os.environ)
        install_env.setdefault('HOME', '/root' if sys.platform != 'win32'
                               else install_env.get('USERPROFILE', ''))
        install_env['CODEX_NON_INTERACTIVE'] = '1'

        # Run the install in a BACKGROUND thread and 202 immediately — the old
        # synchronous path parked a request thread for up to 600s, starving the
        # whole server while npm ran. The client polls /agents/install/status.
        with _INSTALL_JOBS_LOCK:
            cur = _INSTALL_JOBS.get(agent)
            if cur and cur.get('status') == 'running':
                return self._send_json(202, {'ok': True, 'agent': agent,
                                             'status': 'running',
                                             'note': 'install already in progress'})
            _INSTALL_JOBS[agent] = {'agent': agent, 'status': 'running',
                                    'started': time.time()}

        resolvers = {
            'claude-code': self._claudecode_resolve,
            'codex':       self._codex_resolve,
            'gemini':      self._gemini_resolve,
            'hermes':      self._hermes_resolve,
        }
        resolve = resolvers[agent]
        probe_of = self._agent_probe

        def _worker():
            result = {'status': 'error', 'error': 'unknown'}
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True,
                                      timeout=600, env=install_env)
                if (proc.returncode != 0 and agent in AGENT_NPM and cmd[0] == npm and native
                        and re.search('eacces|permission denied', (proc.stderr or '').lower())):
                    # npm's global folder belongs to the system here. The
                    # maker's installer writes to the member's own folder.
                    proc = subprocess.run(native, capture_output=True, text=True,
                                          timeout=600, env=install_env)
                if proc.returncode != 0:
                    full = ((proc.stderr or '') + '\n' + (proc.stdout or '')).strip()
                    # Persist the FULL log — truncating to 600 chars hid the real cause.
                    try:
                        _sd = os.environ.get('CAFRESOHQ_HQ_STATE_DIR', '/data/hq-state')
                        os.makedirs(_sd, exist_ok=True)
                        with open(os.path.join(_sd, 'agent-install-errors.log'), 'a') as _f:
                            _f.write('=== %s :: %s ===\n%s\n\n' % (agent, ' '.join(cmd), full))
                    except Exception:
                        pass
                    low = full.lower()
                    if 'eacces' in low or 'permission denied' in low:
                        hint = ('permission error writing the install prefix/cache — the host '
                                'must pre-create + chmod the npm/pip target dir')
                    elif any(s in low for s in ('enotfound', 'eai_again', 'etimedout',
                             'getaddrinfo', 'could not resolve', 'network', 'timed out')):
                        hint = ('network/DNS — this host cannot reach the package registry; '
                                'open egress to registry.npmjs.org:443 / pypi.org')
                    elif 'enospc' in low or 'no space' in low:
                        hint = 'no disk space left to complete the install'
                    else:
                        hint = full[-600:] or 'install failed'
                    result = {'status': 'error', 'error': hint}
                else:
                    connect_routes.local_bin_on_path()
                    bin_ = resolve()
                    version, problem, pdetail = probe_of(bin_)
                    # npm exiting 0 does not mean the thing it wrote can run.
                    # Carry the probe's verdict rather than printing its crash
                    # line in the version slot as if it were a build number.
                    result = {'status': 'done', 'ok': True,
                              'installed': bool(bin_),
                              'version': version,
                              'probeError': problem, 'probeDetail': pdetail}
            except subprocess.TimeoutExpired:
                result = {'status': 'error', 'error':
                          'install timed out (>600s) — usually blocked network egress to '
                          'the package registry (open outbound to registry.npmjs.org:443 / pypi.org)'}
            except Exception as e:
                result = {'status': 'error', 'error': str(e)}
            result['agent'] = agent
            result['finished'] = time.time()
            with _INSTALL_JOBS_LOCK:
                _INSTALL_JOBS[agent] = result

        threading.Thread(target=_worker, daemon=True, name=f'install-{agent}').start()
        return self._send_json(202, {'ok': True, 'agent': agent, 'status': 'started',
                                     'note': 'installing in background — poll '
                                             '/agents/install/status?agent=' + agent})

    def _agents_install_status(self):
        """GET /agents/install/status?agent=<id> → the background job's state:
        {status: running|done|error, …}. 404 when no install was started."""
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        agent = (qs.get('agent', [''])[0] or '').strip().lower()
        with _INSTALL_JOBS_LOCK:
            job = dict(_INSTALL_JOBS.get(agent) or {})
        if not job:
            return self._send_json(404, {'agent': agent, 'status': 'none'})
        return self._send_json(200, job)

    # Browser shim — gives agents a way to fetch URLs and grab screenshots.
    #
    # /browser/fetch?url=... Pure-stdlib HTTP GET + readable text extraction. Always
    # available; works for any agent regardless of whether a browser is running.
    # Suitable for "read this article" or "scrape this docs page" jobs that don't
    # need JS.
    def _import_hermes(self):
        """GET /import/hermes: what the member's own Hermes folder can bring here.
        Read only; see hermes_import.py. A hosted office's ~/.hermes is the
        office's own brain, not the member's, so there is nothing to offer."""
        if not self._rebind_host_gate():
            return
        if _fleet_mode not in ('', 'local'):
            return self._send_json(200, {'found': False, 'folder': '', 'agents': []})
        import hermes_import
        return self._send_json(200, hermes_import.read())

    def _cafresohq_stream(self):
        """Streaming chat for ELEVATED agents (tools ENABLED, bound to the
        server-side allowlists). Legacy route — same OpenAI-compat SSE shape
        as /claudecode/stream so the client uses one parser; the subprocess +
        parsing now live in the claude-code driver. Differences from the
        plain route:
          - tools enabled (--allowed-tools <server-side allowlist>)
          - working set bound to --add-dir <each allowed dir>
          - refuses if either allowlist is empty (safe default)
        """
        if not _cafresohq_allowed_dirs:
            return self._send_json(503, {
                'error': 'CAFRESOHQ_ALLOWED_DIRS not set — elevated endpoint disabled'
            })
        if not _cafresohq_allowed_tools:
            return self._send_json(503, {
                'error': 'CAFRESOHQ_ALLOWED_TOOLS empty — elevated endpoint disabled'
            })
        # Refuse if any configured dir is missing — easier to fix typos than
        # to debug a silent permission error.
        for d in _cafresohq_allowed_dirs:
            if not pathlib.Path(d).is_dir():
                return self._send_json(503, {
                    'error': f'CAFRESOHQ_ALLOWED_DIRS includes missing dir: {d}'
                })

        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})

        agent = (body.get('agentName') or 'elevated-agent').strip()[:60]
        system = (body.get('system') or '').strip()
        # Guard-rail system note is HOST policy (not a driver detail): the
        # elevated agent must know it runs under HQ's authority and where its
        # boundaries are. Both allowlists come from server-side env, NOT from
        # the request body.
        if self._no_access(agent):
            return
        cwd = self._agent_task_cwd(body)
        computer = _computer_for_cli(agent, cwd)
        guard = _computer_guard(agent, computer)
        model = (body.get('model') or '').strip()

        # Audit: log every elevated invocation server-side so there's a
        # tamper-resistant record outside the browser.
        sys.stderr.write(f'[cafresohq] elevated stream: agent={agent} model={model or "(default)"} '
                         f'dirs={_cafresohq_allowed_dirs} tools={_cafresohq_allowed_tools}\n')

        task = {
            'messages':  body.get('messages') or [],
            'system':    guard + ('\n\n' + system if system else ''),
            'model':     model,
            'cwd':       cwd,
            'computer':  computer,
            'tools':     list(_cafresohq_allowed_tools),
            'addDirs':   list(_cafresohq_allowed_dirs),
            'agentName': agent,
        }
        return self._agent_stream_legacy('claude-code', task, 'CafresoHQ')

    # ---- Codex CLI elevated agent ----------------------------------------
    def _codex_resolve(self):
        """Find the codex binary. Returns absolute path or ''."""
        return _drivers.get('codex').resolve()

    def _hermes_resolve(self):
        """Find the hermes binary. Returns absolute path or ''."""
        return _drivers.get('hermes').resolve()

    def _gemini_resolve(self):
        """Find the gemini binary (npm @google/gemini-cli). Returns path or ''.
        Moved into the driver — one detection, front desk, /agents/install
        and the legacy PTY /terminal/run path (pty_server.py) all read it."""
        return _drivers.get('gemini').resolve()

    def _codex_configure(self):
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        try:
            _drivers.get('codex').configure({'binary': body.get('binary')})
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        return self._codex_status()

    def _codex_stream(self):
        """Streaming elevated agent backed by the codex driver (codex exec
        --json, workspace-write sandbox). Legacy route — same SSE output shape
        as /cafresohq/stream (plus inline tool text + the [DONE] trailer this
        route's client expects); the subprocess + event-zoo parsing now live
        in drivers/codex.py. Auth comes from ~/.codex/auth.json or
        OPENAI_API_KEY — serve.py never touches key material.
        """
        if not _cafresohq_allowed_dirs:
            return self._send_json(503, {
                'error': 'CAFRESOHQ_ALLOWED_DIRS not set \u2014 codex endpoint disabled'
            })
        for d in _cafresohq_allowed_dirs:
            if not pathlib.Path(d).is_dir():
                return self._send_json(503, {
                    'error': f'CAFRESOHQ_ALLOWED_DIRS includes missing dir: {d}'
                })

        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})

        agent = (body.get('agentName') or body.get('agent') or 'elevated-agent').strip()[:60]
        system = (body.get('system') or '').strip()
        model = (body.get('model') or '').strip()
        # The same hands and the same HOST policy as /cafresohq/stream. In Cafreso
        # Linux Codex cannot build its own sandbox, so without the computer tools
        # a hired Codex could do nothing there.
        if self._no_access(agent):
            return
        cwd = self._agent_task_cwd(body)
        computer = _computer_for_cli(agent, cwd)
        guard = _computer_guard(agent, computer)

        sys.stderr.write(f'[codex] stream: agent={agent} model={model or "(default)"} '
                         f'dirs={_cafresohq_allowed_dirs}\n')

        task = {
            'messages':  body.get('messages') or [],
            'system':    guard + ('\n\n' + system if system else ''),
            'model':     model,
            'cwd':       cwd,
            'computer':  computer,
            # Extra roots beyond the -C dir (old behavior: dirs[1:]).
            'addDirs':   list(_cafresohq_allowed_dirs[1:]),
            'agentName': agent,
        }
        return self._agent_stream_legacy('codex', task, 'Codex',
                                         render_tools=True, done_sentinel=True)

    # ---- Filesystem browser (extracted to fs_routes.py) ------------------
    # Plain-function bindings — each receives this Handler as `self`.
    _fs_browse  = fs_routes._fs_browse
    _fs_collect = fs_routes._fs_collect
    _fs_file    = fs_routes._fs_file
    _fs_stat    = fs_routes._fs_stat
    _fs_site    = fs_routes._fs_site
    _fs_upload  = fs_routes._fs_upload
    _fs_mutate_ok = fs_routes._fs_mutate_ok
    _fs_json_body = fs_routes._fs_json_body
    _fs_mkdir   = fs_routes._fs_mkdir
    _fs_rename  = fs_routes._fs_rename
    _fs_rename_unclaim = fs_routes._fs_rename_unclaim
    _fs_delete  = fs_routes._fs_delete

    _vault = library._vault

    _browser_status     = web_tools._browser_status
    _browser_cdp_probe  = web_tools._browser_cdp_probe
    _browser_fetch      = web_tools._browser_fetch
    _browser_screenshot = web_tools._browser_screenshot
    _cdp_screenshot     = web_tools._cdp_screenshot
    _brave_search       = web_tools._brave_search

    # ---- Project Terminal (extracted to pty_server.py) -------------------
    # Plain-function bindings: each receives this Handler instance as `self`
    # and keeps using its helpers (_send_json, _app_origins, CLI resolvers).
    _terminal_spawn  = pty_server._terminal_spawn
    _terminal_nonce  = pty_server._terminal_nonce
    _terminal_pty_ws = pty_server._terminal_pty_ws
    _terminal_status = pty_server._terminal_status
    _terminal_kill   = pty_server._terminal_kill
    _terminal_stream = pty_server._terminal_stream

    def _canister_status(self):
        """Ping cycle balance and status using dfx."""
        import subprocess
        import json
        import pathlib
        
        # Look for canister_ids.json in workspace
        pr = pathlib.Path(_workspace_path('')).resolve()
        cid_file = pr / 'canister_ids.json'
        
        canisters = []
        if cid_file.is_file():
            try:
                data = json.loads(cid_file.read_text())
                for name, network_map in data.items():
                    for network, cid in network_map.items():
                        # We only query the active network, but let's query whatever we have
                        # Active ping logic via dfx
                        balance = "Unknown"
                        status = "Unknown"
                        
                        try:
                            # Note: --network ic is standard for mainnet, but we'll use what's in the json
                            res = subprocess.run(['dfx', 'canister', 'status', name, '--network', network], capture_output=True, text=True, timeout=5)
                            if res.returncode == 0:
                                out = res.stdout
                                if 'Balance: ' in out:
                                    balance = out.split('Balance: ')[1].split('\n')[0].strip()
                                if 'Status: ' in out:
                                    status = out.split('Status: ')[1].split('\n')[0].strip()
                            else:
                                status = "Offline / Error"
                        except Exception:
                            status = "Ping failed"

                        canisters.append({
                            'id': cid,
                            'name': name,
                            'network': network,
                            'balance': balance,
                            'status': status
                        })
            except Exception as e:
                return self._send_json(500, {'error': str(e)})
        
        return self._send_json(200, {'canisters': canisters})

    def _app_origins(self):
        """Browser origins permitted to open the terminal WebSocket and fetch the PTY
        nonce: the production gateway, localhost dev, plus any canister origins
        configured via CAFRESOHQ_ALLOWED_WS_ORIGINS (cross-origin frontend/backend
        split).
        """
        origins = {
            'https://hq.cafreso.com',        # the CafresoHQ shell (was the gateway's name)
            'https://api.cafreso.com',       # production Caddy gateway
            'https://hq-ui.cafreso.com',     # canister UI shell (cross-origin split)
            'https://ai.cafreso.com',        # the shell's old address
            'http://localhost:8787',         # local dev (same-origin)
            'http://127.0.0.1:8787',         # local dev (alt)
            'http://localhost:5173',         # vite dev server
            'http://localhost:5174',         # vite dev server (alt)
        } | _extra_app_origins
        host = self.headers.get('Host', '').strip()
        if host:
            scheme   = _request_scheme(self)
            hostname = host.rsplit(':', 1)[0] if not host.startswith('[') \
                       else host.split(']', 1)[0] + ']'
            if hostname.lower() in _LOOPBACK_HOSTS or f'{scheme}://{host}' in origins:
                origins.add(f'{scheme}://{host}')
        return origins

    def _host_gate_ok(self):
        """The DNS-rebinding gate _app_origins describes, applied to a route rather than
        to an Origin header. True iff the client-supplied Host names something a
        rebinding attack cannot produce.
        """
        host = (self.headers.get('Host', '') or '').strip()
        if not host:
            return True
        hostname = host.rsplit(':', 1)[0] if not host.startswith('[') \
                   else host.split(']', 1)[0] + ']'
        hostname = hostname.strip().lower()
        if hostname in _LOOPBACK_HOSTS:
            return True
        try:
            import ipaddress
            ipaddress.ip_address(hostname.strip('[]'))
            return True
        except Exception:
            pass
        # Match on scheme://host first, then fall back to the hostname alone. The
        # scheme-qualified form is the precise one and is what X-Forwarded-Proto exists
        # to make correct behind a TLS-terminating proxy.
        scheme = _request_scheme(self)
        origins = self._app_origins()
        if f'{scheme}://{host}' in origins:
            return True
        allowed_hostnames = set()
        for origin in origins:
            netloc = origin.split('://', 1)[-1].strip().lower()
            if not netloc:
                continue
            allowed_hostnames.add(netloc)                       # host:port
            allowed_hostnames.add(netloc.rsplit(':', 1)[0]      # bare hostname
                                  if not netloc.startswith('[')
                                  else netloc.split(']', 1)[0] + ']')
        return hostname in allowed_hostnames or host.lower() in allowed_hostnames

    def _rebind_host_gate(self):
        """Guard for every route a DNS-rebound page must not reach: the whole
        /fs family and the whole /terminal family. Returns True when the
        request may proceed; otherwise answers 403 and returns False.

        Applied to keyless routes (the /fs reads: browse/collect/site/stat/file)
        AND to key-protected ones (the /fs mutations, every /terminal route) —
        the key gate falls back to "loopback callers only" when
        CAFRESOHQ_API_KEY is unset, which is the normal local configuration,
        and a rebound page's fetch() IS a loopback caller because it leaves the
        victim's own 127.0.0.1. So the key alone never stopped this."""
        if self._host_gate_ok():
            return True
        self._send_json(403, {'error': 'host not allowed'})
        return False

    def _state_change_gate(self):
        """Guard for every state-changing request (POST/PUT/DELETE) to a key-protected
        prefix. Returns True when the request may proceed; otherwise answers 403 and
        returns False.
        """
        path = self.path.split('?', 1)[0]
        if not path.startswith(_KEY_PROTECTED_PREFIXES + tuple(ROUTES)):
            return True
        if not self._host_gate_ok():
            self._send_json(403, {'error': 'host not allowed'})
            return False
        origin = (self.headers.get('Origin', '') or '').strip()
        if not origin:
            return True
        allowed = {o.lower() for o in self._app_origins()}
        host = (self.headers.get('Host', '') or '').strip()
        if host:
            allowed.add(f'{_request_scheme(self)}://{host}'.lower())
        if origin.lower() not in allowed:
            self._send_json(403, {'error': 'origin not allowed'})
            return False
        return True


    # `_read_json_body` was missing from this list entirely. It is not a route — no
    # serve.py dispatch table sends a request to it directly — it is exporters.py's
    # own shared helper, called via `self._read_json_body()` from all five functions
    # below.
    _read_json_body = exporters._read_json_body
    _vault_binary_path = exporters._vault_binary_path
    _export_pptx    = exporters._export_pptx
    _export_docx    = exporters._export_docx
    _export_pdf     = exporters._export_pdf
    _generate_image = exporters._generate_image
    _generate_video = exporters._generate_video

    # ---- External approvals (Claude Code hook bridge) --------------------
    def _approval_submit(self):
        """Hook script POSTs a tool-use request here. Returns {id} immediately
        so the script can long-poll /approvals/external/wait until the human
        decides. Body: {tool, input, cwd, agent, sessionId, summary?}."""
        _gc_approvals()
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        entry = _new_approval(body)
        sys.stderr.write(f'[approvals] queued {entry["id"]} tool={entry["tool"]} '
                         f'agent={entry["agent"]} cwd={entry["cwd"]}\n')
        return self._send_json(200, {'id': entry['id']})

    def _approval_wait(self):
        """Hook script long-polls here. Returns when a decision is in, or after
        timeout (script should re-poll). Query: ?id=...&timeout=25."""
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        aid = qs.get('id', [''])[0]
        try:
            wait_s = max(1, min(55, int(qs.get('timeout', ['25'])[0])))
        except ValueError:
            wait_s = 25
        with _approvals_lock:
            entry = _approvals_pending.get(aid)
        if not entry:
            return self._send_json(404, {'error': 'That was already answered, or it waited too long.'})
        # Block this thread until decision or timeout. ThreadingMixIn means
        # other requests keep flowing while we wait.
        decided = entry['event'].wait(timeout=wait_s)
        if not decided:
            return self._send_json(200, {'pending': True, 'id': aid})
        # Decided — pop the entry so we don't leak.
        with _approvals_lock:
            _approvals_pending.pop(aid, None)
        return self._send_json(200, {
            'pending': False,
            'id': aid,
            'decision': entry['decision'] or 'deny',
            'reason': entry['reason'] or '',
        })

    def _approval_list(self):
        """UI polls this for pending external approvals to render in the tray."""
        _gc_approvals()
        with _approvals_lock:
            items = [{
                'id': e['id'], 'ts': e['ts'], 'tool': e['tool'],
                'input': e['input'], 'cwd': e['cwd'], 'agent': e['agent'],
                'sessionId': e['sessionId'], 'summary': e['summary'],
            } for e in _approvals_pending.values() if e['decision'] is None]
            # Recently-ended asks travel with the pending ones so a client
            # that was tracking a row can learn WHY it went away in the same
            # poll that stops listing it — see _approvals_resolved.
            resolved = list(_approvals_resolved.values())
        items.sort(key=lambda x: x['ts'])
        return self._send_json(200, {'pending': items, 'resolved': resolved})

    def _approval_decide(self):
        """UI POSTs the human decision: {id, decision: 'allow'|'deny', reason?}.
        We flip the entry's decision and signal the waiting hook thread."""
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        aid = (body.get('id') or '').strip()
        decision = (body.get('decision') or '').strip().lower()
        if decision not in ('allow', 'deny'):
            return self._send_json(400, {'error': 'decision must be allow|deny'})
        reason = (body.get('reason') or '').strip()[:400]
        with _approvals_lock:
            entry = _approvals_pending.get(aid)
            if not entry:
                return self._send_json(404, {'error': 'That was already answered, or it waited too long.'})
            if entry['decision'] is not None:
                return self._send_json(409, {'error': 'already decided'})
            entry['decision'] = decision
            entry['reason'] = reason
            # The stamp itself is the only evidence that this id left the
            # pending list for a HUMAN reason rather than a timeout. Recorded
            # here, under the same lock that flips the decision, so no poll
            # can observe the id gone with its fate not yet written.
            _remember_resolution(entry, expired=False)
        entry['event'].set()
        sys.stderr.write(f'[approvals] decided {aid} -> {decision}\n')
        return self._send_json(200, {'id': aid, 'decision': decision})

    def _hq_handler(self, method):
        """Read/write HQ state and memory files.
        GET  /hq/state/<name>    → read hq-state/<name>.json
        PUT  /hq/state/<name>    → write hq-state/<name>.json
        GET  /hq/memory/<name>   → read memory/<name>.json
        PUT  /hq/memory/<name>   → write memory/<name>.json
        """
        parts = self.path.split('/')  # ['', 'hq', 'state'|'memory', '<name>']
        if len(parts) < 4 or not parts[3]:
            return self._send_json(400, {'error': 'path must be /hq/state/<name> or /hq/memory/<name>'})

        scope, name = parts[2], parts[3]
        # Sanitize name — alphanumeric, hyphens, underscores only
        if not _re.match(r'^[\w\-]+$', name):
            return self._send_json(400, {'error': f'invalid name: {name!r}'})

        # #417: a fresh container must not answer (or seed defaults over) the
        # office before the bucket restore has had its chance.
        if not _hq_restore_done.is_set():
            _hq_restore_done.wait(20)

        if scope == 'state':
            base = _hq_state_dir
        elif scope == 'memory':
            base = _hq_memory_dir
        else:
            return self._send_json(404, {'error': f'unknown scope: {scope}'})

        try:
            base.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return self._send_json(503, {'error': f'cannot create dir: {e}'})

        filepath = base / f'{name}.json'

        if method == 'GET':
            if not filepath.exists():
                # A first run has no receipts, pins, workflows, projects or meetings, so a 404
                # here painted six red lines into the console on every single load — which is
                # exactly how a real error gets missed (it hid these from me until I went
                # looking).
                return self._send_json(200, None)
            try:
                data = on_windows.read_text(filepath)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(data.encode('utf-8'))
            except Exception as e:
                return self._send_json(500, {'error': str(e)})

        elif method == 'PUT':
            length = int(self.headers.get('content-length', 0) or 0)
            try:
                body = self.rfile.read(length)
                # Validate it's JSON
                json.loads(body.decode('utf-8'))
                # A bare write_bytes truncates the file first, so a crash, container kill or
                # full disk mid-write leaves invalid JSON on disk; the next GET then fails the
                # client's shape check and the whole collection silently resets to seed data.
                # tmp + fsync + os.replace makes the swap all-or-nothing, matching _night_save
                # above.
                import tempfile as _tf
                tfd, tmp = _tf.mkstemp(dir=str(base), prefix=f'.{name}.', suffix='.tmp')
                try:
                    with os.fdopen(tfd, 'wb') as fh:
                        fh.write(body)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.replace(tmp, filepath)
                except Exception:
                    try: os.unlink(tmp)
                    except OSError: pass
                    raise
                # For agent roster, also write a human-readable markdown summary
                if scope == 'memory' and name == 'agents':
                    self._write_agents_md(base, json.loads(body.decode('utf-8')))
                _hq_mirror_schedule(scope, name, body)   # #417
                return self._send_json(200, {'ok': True, 'path': str(filepath)})
            except json.JSONDecodeError:
                return self._send_json(400, {'error': 'body must be valid JSON'})
            except Exception as e:
                return self._send_json(500, {'error': str(e)})

    def _write_agents_md(self, base, agents):
        """Write a human-readable agent roster markdown file alongside the JSON."""
        try:
            from datetime import datetime, timezone
            lines = [
                '# CafresoHQ Agent Roster',
                f'_Updated: {datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}_',
                '',
            ]
            for a in (agents or []):
                lines.append(f"## {a.get('name', '?')} — {a.get('role', '')}")
                lines.append(f"- Model: {a.get('model', 'default')}")
                tools = a.get('tools') or []
                if tools:
                    lines.append(f"- Tools: {', '.join(tools)}")
                lines.append(f"- Elevated: {'yes' if a.get('elevated') else 'no'}")
                lines.append('')
            (base / 'hq-agents.md').write_text('\n'.join(lines), encoding='utf-8')
        except Exception:
            pass  # markdown summary is best-effort

    def _send_json(self, code, payload):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(code)
        self.send_header('content-type', 'application/json; charset=utf-8')
        self.send_header('content-length', str(len(body)))
        self.end_headers()
        try: self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass

    def _proxy(self, method, prefix, target):
        UPSTREAM_HOST, UPSTREAM_PORT = target
        upstream_path = self.path[len(prefix) - 1:]  # keep leading /
        length = int(self.headers.get('content-length', 0) or 0)
        body = self.rfile.read(length) if length else None

        # Strip Accept-Encoding so the upstream doesn't gzip/compress, which
        # would add buffering and break streaming (SSE, etc.).
        _drop = HOP_HEADERS | {'accept-encoding'}
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in _drop}
        headers['host'] = f'{UPSTREAM_HOST}:{UPSTREAM_PORT}'
        headers['Accept-Encoding'] = 'identity'

        conn = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT,
                                          timeout=600)
        try:
            conn.request(method, upstream_path, body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if not _relayable(k):
                    continue
                self.send_header(k, v)
            self.send_header('Connection', 'close')
            self.end_headers()
            # HTTPResponse.read1(n) — NOT resp.fp.read1(n). Both return as
            # soon as any data is available (so SSE still streams token by
            # token, which plain read(n) would ruin by blocking for a full n),
            # but only the HTTPResponse method understands the body framing:
            #   · chunked  → de-chunks. Reading the raw fp forwarded the chunk
            #     size lines verbatim ("e0\r\ndata: {…}") even though
            #     Transfer-Encoding was stripped as a hop header, corrupting
            #     every relayed SSE stream.
            #   · either framing → returns b'' at the true end of the body.
            #     The raw fp only ends on socket close, which a keep-alive
            #     upstream (Ollama's Go server, LM Studio) never does — so the
            #     relay blocked for its full 600s timeout while the browser,
            #     given no length of its own, waited forever for an end that
            #     never came. That hang stalled every local-model chat turn.
            reader = resp.read1 if hasattr(resp, 'read1') else None
            while True:
                try:
                    chunk = reader(8192) if reader else resp.fp.read1(8192)
                except Exception:
                    break
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    break
        except Exception as e:
            try:
                self._send_json(502, {'error': f'upstream: {e}'})
            except Exception:
                pass
        finally:
            conn.close()

    # ── Hermes capability mode (lite ↔ full) ─────────────────────────────────
    # Hermes injects its full toolset into the system prompt (~14-17k tokens),
    # which exceeds free hosted tiers' request-size caps (e.g. Groq free ~5-6k →
    # HTTP 413). 'lite' forces tool_search deferral + trims the preamble so the
    # prompt fits the free tier; 'full' restores the rich prompt for BYOK/paid
    # keys that can afford it. The HQ Settings toggle drives this.
    # ── Hermes model / capability / provider — all config surgery lives in
    # drivers/hermes.py; these handlers keep the HTTP shape + host-side
    # validation (key regexes, base_url allowlist, trial policy) only.
    # GET  /hermes/model            → {model, presets}
    # POST /hermes/model {model}    → driver configure (config rewrite + restart)
    def _hermes_get_model(self):
        # `modelProblem` is '' whenever the office could look at config.yaml — including
        # when there isn't one, which is a machine with no hermes on it and not a
        # failure.
        return self._send_json(200, {'model': _drivers.hermes.read_model(),
                                     'modelProblem': _drivers.hermes.read_model_problem(),
                                     'presets': _drivers.hermes.MODEL_PRESETS})

    def _hermes_set_model(self):
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        model = str(req.get('model', '')).strip()
        if not model or not _drivers.hermes.valid_model_id(model):
            return self._send_json(400, {'error': 'invalid model id'})
        try:
            d = _drivers.get('hermes').configure({'model': model})
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        return self._send_json(200, {'model': model, 'restarted': d['restarted'],
                                     'note': 'gateway reloading; allow ~10s'})

    def _hermes_get_capability(self):
        return self._send_json(200, {'mode': _drivers.hermes.read_capability()})

    def _hermes_set_capability(self):
        """POST {mode: 'lite'|'full'} → rewrite the capability block via the
        driver and restart the gateway so the new system-prompt size takes
        effect."""
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        mode = str(req.get('mode', '')).strip().lower()
        if mode not in ('lite', 'full'):
            return self._send_json(400, {'error': "mode must be 'lite' or 'full'"})
        try:
            d = _drivers.get('hermes').configure({'capability': mode})
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        return self._send_json(200, {'mode': mode, 'restarted': d['restarted'],
                                     'note': 'gateway reloading; allow ~10s'})

    def _hermes_local_models(self, query):
        """GET /hermes/local-models?base_url=… → {models:[{id, state, loaded}], detail}

        Which models the operator's local backend actually has, and crucially
        WHICH ARE LOADED. Asking a local backend for an unloaded model fails
        every call; showing loaded state in the picker makes that unpickable
        instead of a mystery.

        The browser can't fetch this itself: the /lmstudio/ proxy is hardcoded to
        one host, so it can't serve a URL the operator just typed. Runs the same
        allowlist as the write path — discovery must not become the SSRF hole the
        writer isn't. Always 200: a backend that's merely offline must not block
        the operator from saving a config for it.
        """
        base_url = urllib.parse.parse_qs(query or '').get('base_url', [''])[0].strip()
        ok, err = _validate_local_base_url(base_url)
        if not ok:
            return self._send_json(400, {'error': err})
        root = base_url.rstrip('/')
        # LM Studio's native REST API carries load state; the OpenAI-compatible
        # /models (which Ollama also answers) does not.
        native = re.sub(r'/v\d+$', '', root) + '/api/v0/models'
        for url, has_state in ((native, True), (root + '/models', False)):
            try:
                with urllib.request.urlopen(url, timeout=3) as r:
                    data = json.loads(r.read().decode('utf-8'))
            except Exception:
                continue
            out = []
            for m in (data.get('data') or []):
                mid = m.get('id')
                if not mid:
                    continue
                if has_state:
                    out.append({'id': mid, 'state': m.get('state'),
                                'loaded': m.get('state') == 'loaded',
                                'type': m.get('type')})
                else:
                    out.append({'id': mid, 'state': None, 'loaded': None,
                                'type': m.get('type')})
            if out:
                # Loaded first — those are the ones that answer immediately.
                out.sort(key=lambda x: (x['loaded'] is not True, x['id']))
                return self._send_json(200, {'models': out, 'source': url})
        return self._send_json(200, {'models': [], 'detail': 'no model list at %s' % root})

    def _hermes_get_provider(self):
        """GET /hermes/provider → {provider, model, configured}. The UI reads this
        on load to decide whether to re-push the user's saved key: a container
        recreate wipes the ephemeral ~/.hermes, so the key must be re-applied from
        the browser-side settings copy (that's the 'keys vanish on recreate' fix)."""
        import night_runner as _nr
        cfg = _nr.read_model_config(_drivers.hermes.home())  # scoped to the model: block
        provider = cfg['raw_provider'] or 'openrouter'
        model, base_url = cfg['model'], cfg['base_url']
        logical = {'google-openai': 'gemini'}.get(provider, provider)
        spec = _drivers.hermes.PROVIDERS.get(logical)
        if spec and spec.get('local'):
            # A local backend has no key — having a base_url IS being configured.
            configured = bool(base_url)
        elif spec:
            configured = _drivers.hermes.key_configured(spec['env'])
        else:
            configured = False
        return self._send_json(200, {'provider': logical, 'model': model,
                                     'base_url': base_url, 'configured': configured})

    def _hermes_set_provider(self, force_provider=None):
        """POST /hermes/provider {provider, key, model?} → write the provider's
        key + rewrite config.yaml's model block + restart, all via the hermes
        driver's configure(). Host-side here: request validation (key regex,
        the local-base_url allowlist) and trial policy. Key lives only in the
        container .env (0600), never persisted server-side beyond that file.
        /hermes/openrouter-key routes here with force_provider='openrouter'."""
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        provider = (force_provider or str(req.get('provider', 'openrouter'))).strip().lower()
        spec = _drivers.hermes.PROVIDERS.get(provider)
        if not spec:
            return self._send_json(400, {'error': f'unknown provider: {provider}'})
        key = str(req.get('key', '')).strip()
        local = bool(spec.get('local'))
        base_url = str(req.get('base_url', '')).strip() or spec.get('default_url')
        if local:
            # No key to validate — the gate here is the URL, which the container
            # will go on to POST to. See _validate_local_base_url: allowlist.
            ok, err = _validate_local_base_url(base_url)
            if not ok:
                return self._send_json(400, {'error': err})
        elif not key:
            # An EMPTY key for a cloud backend is a removal, not a malformed key.
            try:
                d = _drivers.get('hermes').configure({'provider': provider,
                                                      'clearKey': True})
            except _DriverError as e:
                return self._send_json(e.status, {'error': str(e)})
            return self._send_json(200, {'ok': True, 'provider': provider,
                                         'cleared': True,
                                         'restarted': d['restarted'],
                                         'note': 'key removed; gateway reloading'})
        elif not re.match(spec['re'], key):
            return self._send_json(400, {'error': f"invalid {spec['label']} key"})
        model = str(req.get('model', '')).strip() or spec['model']

        try:
            d = _drivers.get('hermes').configure({'provider': provider, 'key': key,
                                                  'model': model, 'baseUrl': base_url})
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})

        # The user just brought their OWN key (or their own hardware) — end the
        # shared-trial cap. Their key draws on their own account, so it's never
        # metered here.
        _trial_deactivate()
        return self._send_json(200, {'ok': True, 'provider': provider, 'model': model,
                                     'restarted': d['restarted'],
                                     'note': 'gateway reloading; allow ~10s'})

    def _hermes_why_silent(self):
        """GET /hermes/why-silent?within=<seconds> → {reason}. The office asks
        this when a Hermes reply came back with no text at all. Hermes closes
        its stream as "stop" even when the model call failed, so the cause is
        only in its errors.log (and the model server's own state). `within` is
        how long the reply took, so a failure older than this request is not
        blamed for it. reason is '' when nothing is known."""
        import night_runner as _nr
        q = urllib.parse.parse_qs(self.path.split('?', 1)[1] if '?' in self.path else '')
        try:
            within = float((q.get('within') or ['120'])[0])
        except ValueError:
            within = 120.0
        within = min(900.0, max(5.0, within))
        home = _drivers.hermes.home()
        cfg = _nr.read_model_config(home)
        provider = cfg['raw_provider'] or ''
        spec = _drivers.hermes.PROVIDERS.get(provider) or {}
        base_url = cfg['base_url'] if spec.get('local') else ''
        reason = _drivers.hermes.silence_reason(home, within, base_url=base_url)
        return self._send_json(200, {'reason': reason})

    def _hermes_trial_status(self):
        """GET /hermes/trial-status → whether this HQ is on the shared trial
        brain and how much of today's per-principal allowance is left. Drives the
        onboarding upsell ('you're on the free shared brain — add your own key
        for unlimited'). Returns active:false once the user brings their own key."""
        st = _trial_state()
        principal = (self.headers.get('X-User-Principal') or '').strip() or 'local'
        used, cap = _trial_usage(principal)
        return self._send_json(200, {
            'active': st.get('active', False),
            'provider': st.get('provider', ''),
            'used': used,
            'cap': cap,
            'remaining': max(0, cap - used),
        })

    # ── Hermes config import/export ──────────────────────────────────────────
    # Lets users carry a Hermes agent setup between HQs (or in from a local
    # ~/.hermes) in one click. config.yaml holds NO secrets — keys live in
    # .env, which is never exported and never accepted on import.
    def _hermes_export_config(self):
        cfg, mode = _drivers.hermes.export_config()
        return self._send_json(200, {
            'version': 1,
            'kind': 'cafresohq-hermes-config',
            'capability': mode,
            'config_yaml': cfg,
            'note': 'keys are NOT included — set them in Settings → Connections',
        })

    def _hermes_import_config(self):
        """POST {config_yaml, capability?} → replace ~/.hermes/config.yaml (via
        the driver, which keeps a .bak rollback) and restart the gateway.
        Refuses key material (keys belong in .env via Settings) and
        obviously-broken payloads."""
        length = int(self.headers.get('content-length', 0) or 0)
        if length > 64 * 1024:
            return self._send_json(413, {'error': 'config too large (64 KB max)'})
        try:
            req = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        cfg = str(req.get('config_yaml', '') or '')
        if not cfg.strip():
            return self._send_json(400, {'error': 'config_yaml is empty'})
        if 'model:' not in cfg:
            return self._send_json(400, {'error': "doesn't look like a Hermes config (no model: block)"})
        if re.search(r'(?im)^\s*[\w-]*(api[_-]?key|secret|token|password)\s*:\s*\S', cfg):
            return self._send_json(400, {
                'error': 'config contains key material — remove it; API keys are set in Settings → Connections'})
        cap = str(req.get('capability', '')).strip().lower()
        ok, restarted, rollback, err = _drivers.hermes.import_config(cfg, cap)
        if not ok:
            return self._send_json(500, {'error': err})
        return self._send_json(200, {'ok': True, 'restarted': restarted,
                                     'rollback': rollback,
                                     'note': 'gateway reloading; allow ~10s'})

    def _hermes_proxy(self, method):
        """Proxy /hermes/* → the local `hermes gateway` OpenAI-compatible API server
        (drivers.hermes.HERMES_HOST:PORT, default 127.0.0.1:8642).
        """
        upstream_path = self.path[len('/hermes'):]  # keep leading /
        if not upstream_path.startswith('/'):
            upstream_path = '/' + upstream_path

        length = int(self.headers.get('content-length', 0) or 0)
        body = self.rfile.read(length) if length else None

        # Trial-brain cap: when this HQ is running on the shared trial key, meter
        # chat completions per-principal per-day so one user can't drain the
        # shared pool. A user's OWN key clears the trial (below) and is never
        # metered. Body is already consumed, so a 429 here is a clean response.
        if method == 'POST' and upstream_path.startswith('/v1/chat/completions') \
                and _trial_state().get('active'):
            _principal = (self.headers.get('X-User-Principal') or '').strip() or 'local'
            _ok, _used, _cap = _trial_check_and_bump(_principal)
            if not _ok:
                return self._send_json(429, {
                    'error': 'trial_limit', 'used': _used, 'cap': _cap,
                    'message': (f"You've used your {_cap} free messages for today. "
                                "Add your own free key in Settings — it's quick and "
                                "gives you unlimited use."),
                })

        # Also strip browser-context headers. The in-container Hermes gateway's
        # aiohttp server REJECTS any request carrying an Origin it doesn't know
        # with 403 (CORS/CSRF) — and our cross-origin canister UI always sends
        # Origin: https://hq-ui.cafreso.com — so forwarding it broke every Hermes
        # call (chat + /models). The gateway authenticates via the Bearer we
        # inject below, not the browser cookie/origin, so drop all three.
        _drop = HOP_HEADERS | {'host', 'authorization', 'accept-encoding',
                               'origin', 'referer', 'cookie'}
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in _drop}
        headers['Host'] = f'{_drivers.hermes.HERMES_HOST}:{_drivers.hermes.HERMES_PORT}'
        headers['Accept-Encoding'] = 'identity'
        # Force the upstream (aiohttp) to close after responding. We relay the
        # body with a raw read1() loop (so SSE streams straight through) which
        # bypasses http.client's Content-Length framing — on a keep-alive
        # response read1() would block waiting for an EOF the gateway never
        # sends, hanging the request (and, since we drop Content-Length as a
        # hop header, the browser's fetch never resolves either). Connection:
        # close makes the gateway send EOF after the body, so the loop ends.
        headers['Connection'] = 'close'

        env_key = _drivers.hermes.api_server_key()
        if env_key:
            headers['Authorization'] = 'Bearer ' + env_key
        else:
            client_auth = self.headers.get('Authorization') or self.headers.get('authorization')
            if client_auth:
                headers['Authorization'] = client_auth

        principal = (self.headers.get('X-User-Principal') or '').strip() or 'local'
        # On a machine with no hermes installed the ten 1.5s retries are fifteen seconds
        # of silence in front of a refusal that cannot change — and the browser retries
        # the 5xx three times, so a beta tester's first message sits for ~47s before it
        # says anything at all.
        if not _drivers.hermes.gateway_can_appear():
            return self._send_json(501, {
                'error': 'no_brain',
                'message': _NO_BRAIN_MESSAGE,
                'hint': _NO_BRAIN_HINT,
            })
        # The gateway is briefly unavailable right after a restart (key / model /
        # capability change replaces the running singleton). Retry the upstream
        # CONNECT a few times so the user sees a short delay instead of a transient
        # 502 during that ~10-15s window. Safe to retry: nothing is written to the
        # client until getresponse() succeeds, and the request body is buffered in
        # memory. Only connection-level failures (gateway not listening / dropped)
        # are retried — a real HTTP error comes back as a status, not an exception.
        conn = None
        resp = None
        last_err = None
        for _attempt in range(10):
            conn = http.client.HTTPConnection(_drivers.hermes.HERMES_HOST,
                                              _drivers.hermes.HERMES_PORT, timeout=600)
            try:
                conn.request(method, upstream_path, body=body, headers=headers)
                resp = conn.getresponse()
                # A gateway that answered once is a gateway worth waiting for
                # next time, however it was started (#399).
                _drivers.hermes.note_gateway_alive()
                break
            except (ConnectionRefusedError, ConnectionResetError,
                    http.client.RemoteDisconnected) as e:
                last_err = e
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
                time.sleep(1.5)
            except Exception as e:
                last_err = e
                break
        if resp is None:
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            # `#416`: the connect failure is a ConnectionRefusedError, so this
            # used to be `hermes: [Errno 61] Connection refused` — `#407`'s
            # class exactly, and the old hint carried a bare `~15s` that
            # officeCause rewrites. Errno to the log, sentence to the boss.
            sys.stderr.write('[hermes] gateway connect failed: %s\n'
                             % (last_err or 'no connection'))
            try:
                self._send_json(502, {
                    'error': 'gateway_unreachable',
                    'message': _HERMES_UNREACHABLE,
                    'hint': 'wait a moment, then send it again'})
            except Exception:
                pass
            return
        # Read a bounded body for the LOG, and answer the boss with a sentence.
        if resp.status >= 400:
            try:
                refused = resp.read(4096)
            except Exception:
                refused = b''
            _log_hermes_upstream(resp.status, refused, env_key)
            try:
                self._send_json(resp.status, {
                    'error': 'gateway_refused',
                    'message': _hermes_refusal(resp.status),
                    'hint': 'the details are in the office log'})
            except Exception:
                pass
            conn.close()
            return
        try:
            # Only a value the OFFICE injected is worth removing: a key the
            # browser sent itself is already in the browser. Gated at 8 bytes
            # for `_log_upstream`'s reason — a three-character "key" would eat
            # content — and that hole is stated in _SecretStream's docstring
            # rather than inherited quietly.
            sieve = _SecretStream(env_key) if (env_key and len(env_key) >= 8) else None
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if not _relayable(k):
                    continue
                # An upstream that echoes the request in a HEADER is the same
                # leak one layer up, and the body sieve cannot see it.
                if sieve and env_key in v:
                    continue
                self.send_header(k, v)
            self.send_header('Connection', 'close')
            self.end_headers()
            tail = b''  # rolling buffer (last 16KB) for usage extraction
            broken = False
            while True:
                try:
                    chunk = resp.fp.read1(8192) if hasattr(resp.fp, 'read1') else resp.read(1024)
                except Exception:
                    break
                if not chunk:
                    break
                out = sieve.feed(chunk) if sieve else chunk
                if not out:
                    continue          # a straddle carry: nothing safe to send yet
                try:
                    self.wfile.write(out)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    broken = True
                    break
                tail = (tail + out)[-16384:]
            if sieve and not broken:
                rest = sieve.flush()          # a proper prefix, never the key
                if rest:
                    try:
                        self.wfile.write(rest)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass
                    tail = (tail + rest)[-16384:]
            self._record_hermes_usage(principal, upstream_path, tail)
        except Exception as e:
            # Headers may already be on the wire here, in which case _send_json
            # is a no-op the client never parses — but when it is not, `{e}`
            # was another uncomposed exception body (#407). Same split.
            sys.stderr.write('[hermes] relay failed: %s\n' % e)
            try:
                self._send_json(502, {
                    'error': 'gateway_relay_failed',
                    'message': _HERMES_RELAY_FAILED,
                    'hint': 'wait a moment, then send it again'})
            except Exception:
                pass
        finally:
            conn.close()

    # Deterministic, writable usage-log path: prefer an explicit override, then
    # the persistent Hermes data dir (mounted volume in the fleet), then /data,
    # then the home dir. Avoids the HOME-ambiguity that silently broke writes.
    def _hermes_usage_log_path(self):
        override = os.environ.get('HERMES_USAGE_LOG', '').strip()
        if override:
            return override
        for base in (os.environ.get('HERMES_HOME', '').strip(), '/data',
                     os.path.expanduser('~')):
            if base and os.path.isdir(base):
                return os.path.join(base, 'hermes-usage.log')
        return os.path.join(os.path.expanduser('~'), 'hermes-usage.log')

    def _record_hermes_usage(self, principal, path, tail_bytes):
        """Best-effort per-principal token accounting. Scans the response tail
        for the LAST OpenAI `usage` object (covers both non-stream JSON bodies
        and the terminal SSE chunk), then appends a JSONL record to the usage
        log. Never raises — metering must not break the proxy. Phase 5 replaces
        this flat log with the vault-backed quota store."""
        try:
            text = tail_bytes.decode('utf-8', 'replace')
            sys.stderr.write(f'[hermes] _record called tail={len(text)}B path={path}\n')
            usage = None
            # Fast path: non-streaming responses are a single JSON object whose
            # top-level `usage` we can read directly.
            try:
                obj = json.loads(text)
                if isinstance(obj, dict) and isinstance(obj.get('usage'), dict):
                    usage = obj['usage']
            except Exception:
                pass
            # SSE / partial path: find the LAST `"usage"` key and brace-match
            # the object that FOLLOWS it (the usage object's own braces).
            if not isinstance(usage, dict):
                idx = text.rfind('"usage"')
                brace = text.find('{', idx) if idx >= 0 else -1
                # Guard against `"usage": null` (intermediate stream chunks).
                if brace >= 0 and 'null' not in text[idx:brace]:
                    depth = 0
                    for j in range(brace, len(text)):
                        c = text[j]
                        if c == '{':
                            depth += 1
                        elif c == '}':
                            depth -= 1
                            if depth == 0:
                                try:
                                    cand = json.loads(text[brace:j + 1])
                                    if isinstance(cand, dict):
                                        usage = cand
                                except Exception:
                                    usage = None
                                break
            if not isinstance(usage, dict):
                sys.stderr.write('[hermes] _record: no usage object found in tail\n')
                return
            rec = {
                'ts': time.time(),
                'principal': principal,
                'path': path,
                'prompt_tokens': usage.get('prompt_tokens'),
                'completion_tokens': usage.get('completion_tokens'),
                'total_tokens': usage.get('total_tokens'),
            }
            log_path = self._hermes_usage_log_path()
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec, separators=(',', ':')) + '\n')
            sys.stderr.write(f'[hermes] usage principal={principal} total={rec["total_tokens"]} -> {log_path}\n')
        except Exception as e:
            sys.stderr.write(f'[hermes] _record error: {e!r}\n')

    # Query strings reach this line verbatim, and _api_key_ok deliberately
    # accepts CAFRESOHQ_API_KEY as `?k=…` on a WebSocket handshake (the
    # browser API cannot set a header there) — the comment on that branch
    # already names "leaks into access logs" as the hazard, and this was the
    # access log. Every PTY connection wrote the office's own key to stderr,
    # i.e. into whatever file the operator redirects the server to. Redact
    # the value, keep the parameter so the request stays recognisable.
    # `nonce` belongs on this list for the same reason as `k`, and was missed
    # because it does not read like a credential. It is one: `#323` measured a
    # forged-Host page trading this value for `101 Switching Protocols` on
    # /terminal/pty, i.e. a shell. Any handshake that fails before the upgrade
    # — a missing CLI, a `cwd` that does not exist — is logged by this very
    # method with the whole 64-hex value in the query string, so the operator's
    # redirected log file held the key to the terminal.
    _LOG_SECRET_RE = _re.compile(
        r'([?&](?:k|key|token|api_key|nonce)=)[^&\s"]+', _re.IGNORECASE)

    # Off when a person is reading the terminal: the page asks for something every
    # few seconds, and the office's address scrolled away. Failures still show.
    log_every_request = True

    def log_request(self, code='-', size='-'):
        if self.log_every_request or str(getattr(code, 'value', code))[:1] not in ('1', '2', '3'):
            super().log_request(code, size)

    def log_message(self, fmt, *args):
        line = self._LOG_SECRET_RE.sub(r'\1<redacted>', fmt % args)
        sys.stderr.write(f'{self.address_string()} - {line}\n')


def _loopback_peer_uid(peer, table='/proc/net/tcp'):
    """The account that owns the other end of a loopback connection, or None.

    `peer` is the (address, port) accept() returned. The kernel lists every
    TCP socket with its owner; the caller's row is the one whose LOCAL end is
    our peer. A socket its owner has already closed is listed as uid 0, so 0
    never means "root is calling" here and must not be trusted as such."""
    want = '%08X:%04X' % (struct.unpack('=I', socket.inet_aton(peer[0]))[0], peer[1])
    try:
        with open(table, encoding='ascii') as f:
            next(f, None)
            for line in f:
                col = line.split()
                if col[1] == want:
                    return int(col[7])
    except (OSError, ValueError, IndexError):
        pass
    return None


# On a computer with several accounts, 127.0.0.1 is not "me": every account can
# connect to it, and the loopback rule in _api_key_ok would hand them this
# person's files and terminal. The Linux package (packaging/linux), which gives
# each account its own always-on office, sets this so an office only answers
# the account it runs as.
_SAME_USER_ONLY = (sys.platform.startswith('linux') and
                   os.environ.get('CAFRESOHQ_SAME_USER_ONLY', '').strip() == '1')


class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    def verify_request(self, request, client_address):
        if _SAME_USER_ONLY and client_address[0].startswith('127.'):
            return _loopback_peer_uid(client_address) == os.getuid()
        return True

    def handle_error(self, request, client_address):
        # A page that was reloaded or closed mid-answer is not a fault. Windows
        # calls it "aborted" where other systems say "reset".
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            super().handle_error(request, client_address)

    def server_bind(self):
        on_windows.own_the_port(self)
        super().server_bind()

    allow_reuse_address = True
    daemon_threads = True
    # Once the backlog fills, the KERNEL refuses the excess connections before
    # serve.py's accept loop ever sees them: not a 5xx, not a slow response, no code
    # here to catch it — the client's socket just fails.
    request_queue_size = 128


def _ui_sources(root=None):
    """Every file the UI bundle is built from.

    Deliberately a walk rather than the builder's APP_FILES list: those
    thirteen are barrels, and 45 of the tree's 58 .jsx files are reached
    only through their imports. A staleness check that trusted the named
    list would have gone on reporting "fresh" for exactly the files most
    likely to be edited.
    """
    root = root or os.getcwd()
    skip = {'node_modules', 'dist-ui', '.git', '__pycache__', '.dfx'}
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith('.')]
        for fn in filenames:
            if fn.endswith('.jsx') or fn in ('graph-engine.js', 'graph-canvas.js', 'graph-brain.js', 'analytics.worker.js'):
                out.append(os.path.join(dirpath, fn))
    return out


def _ui_bundle_stale(root=None):
    """(newest_source_path, age_seconds) if the bundle is behind, else None.

    Missing manifest is NOT reported here — that is a different failure with
    its own message (`_serve_hq_html` 500s and names the build command), and
    conflating "never built" with "out of date" would send someone to the
    wrong remedy.
    """
    root = root or os.getcwd()
    manifest = os.path.join(root, 'dist-ui', 'manifest.json')
    try:
        built = os.path.getmtime(manifest)
    except OSError:
        return None
    newest, newest_at = None, 0.0
    for src in _ui_sources(root):
        try:
            at = os.path.getmtime(src)
        except OSError:
            continue
        if at > newest_at:
            newest, newest_at = src, at
    if newest is None or newest_at <= built:
        return None
    return (os.path.relpath(newest, root), newest_at - built)


def _ui_stale_sentence(stale):
    """§7 shape: what is wrong, in one sentence, plus the way forward."""
    path, age = stale
    mins = int(age // 60)
    when = ('%dh %dm' % (mins // 60, mins % 60)) if mins >= 60 else (
        '%dm' % mins if mins else 'less than a minute')
    return ('This page is running a UI bundle built %s before the newest '
            'change to %s — what you are looking at is the previous build. '
            'Run `node scripts/build_ui_bundle.mjs` and reload.' % (when, path))


def _local_ip():
    """Best-effort LAN IP (not loopback) for sharing with mobile devices."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


class PhoneHandler(Handler):
    """The phone door: the same office through a much smaller opening. Every
    call needs a paired phone's key, and only the routes in phone.may exist."""
    timeout = 40        # a phone that goes quiet mid-call does not hold a thread

    def _refuse(self, status, body):
        """Answer, then take in what is still being sent. Hanging up on a body
        half way shows the phone a broken connection instead of the answer."""
        self._send_json(status, body)
        try:
            left = int(self.headers.get('content-length', 0) or 0)
            until = time.monotonic() + 5
            self.connection.settimeout(2)
            while 0 < left <= 4 * _phone.BODY_MAX and time.monotonic() < until:
                got = self.rfile.read1(min(left, 65536))
                if not got:
                    break
                left -= len(got)
        except (ValueError, OSError):
            pass                # the phone has gone, or had nothing more to say

    def _enter(self, method):
        self.device = None
        path = self.path.split('?', 1)[0]
        if self.headers.get('Origin'):
            # The app sends none; a web page always does, and none belongs here.
            self._refuse(403, {'error': 'not allowed'})
            return False
        try:
            # Below zero would mean "read until I hang up", from someone with no key.
            too_big = not 0 <= int(self.headers.get('content-length', 0) or 0) <= _phone.BODY_MAX
        except ValueError:
            too_big = True
        if too_big:
            self._refuse(413, {'error': 'That is too long.'})
            return False
        if method == 'GET' and path == '/health':
            self._send_json(200, {'status': 'ok', 'apiVersion': API_VERSION})
            return False
        if method == 'POST' and path == '/devices/claim':
            self._claim()
            return False
        self.device = _devices.check(self.headers.get(_phone.HEADER, ''))
        if not self.device:
            self._refuse(401, {'error': 'This phone is not paired with the office.'})
            return False
        if not _phone.may(method, self.path):
            self._refuse(404, {'error': 'not found'})
            return False
        return True

    def _claim(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get('content-length', 0) or 0)).decode('utf-8'))
            got = _devices.claim(body.get('code'), body.get('name'))
        except (ValueError, AttributeError):
            return self._send_json(400, {'error': 'bad json'})
        if not got:
            return self._send_json(403, {'error': 'That code has expired or was already used.'})
        return self._send_json(200, got)

    # `_enter` has already asked for more than these do.
    def _api_key_ok(self):
        return True

    def _host_gate_ok(self):
        return True

    def _state_change_gate(self):
        return True

    def do_GET(self):
        if self._enter('GET'):
            super().do_GET()

    def do_POST(self):
        if self._enter('POST'):
            super().do_POST()

    def do_DELETE(self):
        if self._enter('DELETE'):
            if self.path == '/devices/me':
                self.path = '/devices/' + self.device['id']
            super().do_DELETE()

    def _shut(self):
        self._refuse(404, {'error': 'not found'})

    do_HEAD = do_PUT = do_OPTIONS = _shut


class _PhoneDoorError(Exception):
    """Why a phone cannot be paired here, as a sentence."""


_phone_door = {'server': None, 'fingerprint': ''}
_phone_door_lock = threading.Lock()


def _phone_addresses(port):
    """Where a phone can find this computer. On a Mac its .local name comes
    first, because that still works after the router hands out a new address."""
    hosts = []
    name = socket.gethostname()
    if name.endswith('.local') and _re.match(r'^[A-Za-z0-9.-]+$', name):
        hosts.append(name)
    ip = _local_ip()
    if ip and not ip.startswith('127.'):
        hosts.append(ip)
    return ['https://%s:%d' % (h, port) for h in hosts]


def _open_phone_door():
    """Open the phone door if it is not open. Returns (port, fingerprint)."""
    if _fleet_mode in ('oci-fleet', 'fleet'):
        raise _PhoneDoorError('This office is hosted. Open the app and choose Sign in instead.')
    if _RUNTIME_ENV != 'local':
        raise _PhoneDoorError('Pairing works when the office runs directly on your computer, not in a container.')
    with _phone_door_lock:
        if _phone_door['server']:
            return _phone_door['server'].server_address[1], _phone_door['fingerprint']
        tls = _hq_state_dir / 'tls'
        cert, key = tls / 'phone.pem', tls / 'phone-key.pem'
        # Never replaced once made: paired phones know this one certificate.
        if not (cert.is_file() and key.is_file()):
            tls.mkdir(parents=True, exist_ok=True)
            if not _self_signed_pair(cert, key, ['cafresohq.local'], days=3650):
                raise _PhoneDoorError('This computer has no tool to make a secure connection. '
                                      'Install openssl, then try again.')
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(cert), str(key))
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest()
        first = _devices.port or int(os.environ.get('CAFRESOHQ_PHONE_PORT') or 8790)
        httpd = None
        for port in range(first, min(first + 10, 65536)):
            try:
                httpd = ThreadedServer(('', port), PhoneHandler)
                break
            except OSError:
                continue
        if httpd is None:
            raise _PhoneDoorError('Ports %d to %d are all in use on this computer. '
                                  'Close another program, then try again.' % (first, first + 9))
        # The handshake waits for the call's own thread. Done here it would let
        # one silent visitor hold up everybody.
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=httpd.serve_forever, name='phone-door', daemon=True).start()
        _phone_door.update(server=httpd, fingerprint=fingerprint)
        _devices.port = httpd.server_address[1]
        print('  📱 Phone door open on port %d' % httpd.server_address[1], flush=True)
        return httpd.server_address[1], fingerprint


def _close_phone_door():
    """Close it again once no phone is paired and none is about to be. A door
    nobody uses is only something for the rest of the network to knock on."""
    with _phone_door_lock:
        httpd = _phone_door['server']
        if not httpd or _devices.list() or _devices.waiting():
            return
        _phone_door['server'] = None
    # Not on this thread: it may be the one still answering the phone that left.
    def close():
        httpd.shutdown()
        httpd.server_close()
        print('  📱 Phone door closed: no phone is paired', flush=True)
    threading.Thread(target=close, name='phone-door-close', daemon=True).start()


def _ensure_local_tls(state_dir, lan_ip='', allow_selfsigned=True):
    """Provision a localhost TLS cert+key so a LOCAL run can serve HTTPS.

    A browser-TRUSTED https://localhost is what lets the SvelteKit shell at
    https://ai.cafreso.com embed this app in an <iframe> in every browser
    (Safari has no localhost mixed-content exemption). Returns
    (cert_path, key_path, trusted) or (None, None, False).

    Trust tiers, best first:
      1. mkcert — issues a cert signed by a CA installed in the OS/browser trust
         store, so the embed works with NO warning. Used if `mkcert` is on PATH.
      2. self-signed (openssl, then the `cryptography` lib) — only when
         allow_selfsigned=True (CAFRESOHQ_TLS_AUTO=1). HTTPS works after the user
         manually trusts the cert; NOT used by default because a TLS-only server
         with an untrusted cert is unreachable (worse than plain HTTP).

    Certs are cached under <state_dir>/tls and reused on later starts. A sibling
    `.mkcert` marker records whether the cached pair is browser-trusted.
    """
    try:
        tls_dir = pathlib.Path(state_dir) / 'tls'
        tls_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        sys.stderr.write(f'[tls] cannot create cert dir: {e}\n')
        return None, None, False

    cert = tls_dir / 'localhost.pem'
    key  = tls_dir / 'localhost-key.pem'
    marker = tls_dir / '.mkcert'

    # Reuse a previously generated pair — but never hand a cached SELF-SIGNED
    # pair to a caller that only wants trusted certs (it would flip the server
    # to TLS-only with a cert the browser rejects).
    if cert.is_file() and key.is_file() and cert.stat().st_size and key.stat().st_size:
        if marker.exists() or allow_selfsigned:
            return str(cert), str(key), marker.exists()

    hosts = ['localhost', '127.0.0.1', '::1']
    if lan_ip and lan_ip not in hosts:
        hosts.append(lan_ip)

    # ── Tier 1: mkcert (trusted) ──────────────────────────────────────────────
    mkcert = shutil.which('mkcert')
    if mkcert:
        try:
            # -install is idempotent; it may prompt for admin the very first time
            # (to add the local CA). Non-fatal if it fails — the cert still works
            # for direct use, just not the trusted embed.
            #
            # Say so BEFORE shelling out, and get it out of the buffer: the
            # prompt is raised by mkcert (a macOS keychain dialog, or sudo on
            # Linux) with this process producing no output of its own, so an
            # unannounced -install looks like a hang for up to the 60s timeout.
            sys.stderr.write('[tls] installing the mkcert local CA (one-time; '
                             'may ask for your admin password)…\n')
            sys.stderr.flush()
            subprocess.run([mkcert, '-install'], capture_output=True, text=True, timeout=60)
            r = subprocess.run(
                [mkcert, '-cert-file', str(cert), '-key-file', str(key), *hosts],
                capture_output=True, text=True, timeout=60,
            )
            if r.returncode == 0 and cert.is_file() and key.is_file():
                marker.write_text('mkcert\n', encoding='utf-8')
                sys.stderr.write('[tls] generated a browser-trusted cert via mkcert\n')
                return str(cert), str(key), True
            sys.stderr.write(f'[tls] mkcert failed: {(r.stderr or r.stdout)[:200]}\n')
        except (subprocess.SubprocessError, OSError) as e:
            sys.stderr.write(f'[tls] mkcert error: {e}\n')

    if not allow_selfsigned:
        # Trusted-only mode (the auto default): no mkcert → stay on HTTP rather
        # than degrade to an unreachable self-signed TLS-only server.
        return None, None, False

    # ── Tier 2: self-signed ───────────────────────────────────────────────────
    if _self_signed_pair(cert, key, hosts):
        return str(cert), str(key), False

    sys.stderr.write('[tls] no cert tool available (mkcert/openssl/cryptography) '
                     '— staying on HTTP\n')
    return None, None, False


def _self_signed_pair(cert, key, hosts, days=825):
    """Write a self-signed cert and key for `hosts`. False when no tool here can."""
    # ── openssl ───────────────────────────────────────────────────────────────
    openssl = shutil.which('openssl')
    if openssl:
        try:
            san = 'subjectAltName=' + ','.join(
                (f'IP:{h}' if (h.replace('.', '').isdigit() or ':' in h) else f'DNS:{h}')
                for h in hosts)
            r = subprocess.run(
                [openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                 '-keyout', str(key), '-out', str(cert), '-days', str(days),
                 '-subj', '/CN=localhost', '-addext', san],
                capture_output=True, text=True, timeout=60,
            )
            if r.returncode == 0 and cert.is_file() and key.is_file():
                sys.stderr.write('[tls] generated a self-signed cert via openssl '
                                 '(browser will warn until trusted)\n')
                os.chmod(key, 0o600)
                return True
            sys.stderr.write(f'[tls] openssl failed: {(r.stderr or r.stdout)[:200]}\n')
        except (subprocess.SubprocessError, OSError) as e:
            sys.stderr.write(f'[tls] openssl error: {e}\n')

    # ── the cryptography library ──────────────────────────────────────────────
    try:
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        import datetime as _dt, ipaddress as _ip

        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        san_list = []
        for h in hosts:
            try:
                san_list.append(x509.IPAddress(_ip.ip_address(h)))
            except ValueError:
                san_list.append(x509.DNSName(h))
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
        # epoch-based dates — Date.now()/utcnow are fine here (real wall clock at
        # startup), but use a fixed past start to dodge clock-skew rejections.
        not_before = _dt.datetime(2020, 1, 1)
        not_after  = _dt.datetime(2035, 1, 1)
        cert_obj = (
            x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(k.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(not_before).not_valid_after(not_after)
            .add_extension(x509.SubjectAlternativeName(san_list), critical=False)
            .sign(k, hashes.SHA256())
        )
        cert.write_bytes(cert_obj.public_bytes(serialization.Encoding.PEM))
        key.write_bytes(k.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption()))
        sys.stderr.write('[tls] generated a self-signed cert via cryptography '
                         '(browser will warn until trusted)\n')
        os.chmod(key, 0o600)
        return True
    except ImportError:
        pass
    except Exception as e:
        sys.stderr.write(f'[tls] cryptography generation failed: {e}\n')
    return False


if __name__ == '__main__':
    # Line-buffer stdout for the whole run. Python block-buffers stdout in 8 KiB
    # chunks whenever it is not a tty — `sh Start-CafresoHQ.sh > hq.log`, nohup,
    # Electron capturing the pipe — so the startup banner (the ONE line that
    # tells a human which scheme and port to open) sat in a buffer until enough
    # later output pushed it out, which for an idle server is never. The request
    # log comes from BaseHTTPRequestHandler on stderr, so a redirected log showed
    # traffic and no banner at all. Doing it once here beats sprinkling
    # flush=True on each print: it covers the banner, the TLS/stale/bind
    # warnings, the route table, and anything printed later, including prints
    # nobody has written yet.
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, OSError, ValueError):
        pass   # stdout replaced by a stream without reconfigure() — not fatal.

    # When packaged as a PyInstaller exe, static files live next to the exe.
    if getattr(sys, 'frozen', False):
        os.chdir(os.path.dirname(sys.executable))
    else:
        os.chdir(os.path.dirname(os.path.abspath(__file__)))

    # Is this a genuine local desktop run (vs. an OCI Fleet container)? Computed
    # here because both the TLS-auto and bind-host decisions below depend on it.
    _is_local_run = _RUNTIME_ENV == 'local' and _fleet_mode not in ('oci-fleet', 'fleet')

    # CAFRESOHQ_OPEN=1 (the start script): show the office in the browser.
    _open_page = os.environ.pop('CAFRESOHQ_OPEN', '') == '1'
    if _is_local_run and not os.environ.get('PORT', '').strip():
        PORT, _already = first_run.choose_port(_hq_state_dir)
        if _already:
            print(f'Your office is already running -> {_already}')
            if _open_page:
                webbrowser.open(_already)
            sys.exit(0)
        if PORT != first_run.PORTS[0]:
            print(f'  Port {first_run.PORTS[0]} is in use by another program, so your office uses {PORT}.')
    if _is_local_run:
        first_run.lend_python()

    # TLS — explicit cert/key (mkcert or any trusted pair) win. Otherwise, for a
    # local deployment (anything NOT behind the OCI Fleet gateway — native run OR
    # `docker run -e CAFRESOHQ_FLEET_MODE=local`), auto-provision a localhost cert
    # so the app serves HTTPS and embeds in https://ai.cafreso.com.
    _local_deploy = _fleet_mode not in ('oci-fleet', 'fleet')
    _tls_cert = os.environ.get('CAFRESOHQ_TLS_CERT', '').strip()
    _tls_key  = os.environ.get('CAFRESOHQ_TLS_KEY',  '').strip()
    _tls_trusted = bool(_tls_cert and _tls_key)   # operator-supplied → assume managed
    if not (_tls_cert and _tls_key):
        _auto = os.environ.get('CAFRESOHQ_TLS_AUTO', '').strip().lower()
        _tls_forced   = _auto in ('1', 'true', 'yes', 'on')
        _tls_disabled = _auto in ('0', 'false', 'no', 'off')
        if not _tls_disabled and (_tls_forced or _local_deploy):
            _gc, _gk, _trusted = _ensure_local_tls(
                _hq_state_dir, _local_ip() or '', allow_selfsigned=_tls_forced)
            if _gc and (_trusted or _tls_forced):
                _tls_cert, _tls_key, _tls_trusted = _gc, _gk, _trusted
    _tls_on   = bool(_tls_cert and _tls_key and
                     pathlib.Path(_tls_cert).is_file() and
                     pathlib.Path(_tls_key).is_file())
    _scheme   = 'https' if _tls_on else 'http'
    _OFFICE_SCHEME = _scheme
    # Night-shift runner self-calls loop back over the live scheme/port.
    _night_base_url[0] = '%s://127.0.0.1:%d' % (_scheme, PORT)

    # Bind host: containers/fleet listen on all interfaces (the gateway reaches
    # them by private IP); genuine LOCAL runs default to loopback so an accidental
    # port map doesn't expose the (RCE-capable) terminal. NOTE: OCI Container
    # Instances detect as runtime_env='local' (none of the docker markers exist),
    # so gate the loopback default on the FLEET MODE too — a fleet/container
    # deploy (CAFRESOHQ_FLEET_MODE=oci-fleet) MUST bind all interfaces or the
    # gateway gets 502. Override with CAFRESOHQ_BIND.
    _bind_host = os.environ.get('CAFRESOHQ_BIND', '').strip()
    if not _bind_host:
        _bind_host = '127.0.0.1' if _is_local_run else ''
    if _is_local_run and _bind_host not in ('127.0.0.1', 'localhost') \
            and not CAFRESOHQ_API_KEY:
        print('  ⚠  bound to a non-loopback interface with NO CAFRESOHQ_API_KEY — '
              'the terminal, agent, vault and /tools routes are refused for '
              'non-loopback callers. Set CAFRESOHQ_API_KEY to use them from the LAN.')
    # #417: pull the office back from the bucket on an empty state dir.
    # Daemon thread so a slow bucket never delays the bind; /hq waits
    # on it (bounded) instead.
    if _hq_mirror_enabled():
        _hq_restore_done.clear()
        threading.Thread(target=_hq_state_restore_from_bucket,
                         name='hq-restore', daemon=True).start()
    else:
        _hq_restore_done.set()
    try:
        _httpd = ThreadedServer((_bind_host, PORT), Handler)
    except (OSError, OverflowError) as _e:
        sys.exit(first_run.port_taken_line(PORT, _e))
    if _is_local_run:
        first_run.remember_port(_hq_state_dir, PORT)
    with _httpd as httpd:
        if _tls_on:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(_tls_cert, _tls_key)
            # The handshake waits for the call's own thread, as at the phone door:
            # done here, one silent visitor would hold up everybody.
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True, do_handshake_on_connect=False)
            print(f'  🔒 TLS enabled  cert={_tls_cert}'
                  + ('  (browser-trusted)' if _tls_trusted else '  (self-signed)'))

        if _devices.list():
            try:
                _open_phone_door()
            except _PhoneDoorError as e:
                print('  ⚠  paired phones cannot connect: %s' % e)
        lan = _local_ip()
        print(f'CafresoHQ -> {_scheme}://localhost:{PORT}/')
        if _open_page:
            # The door is open but nobody answers until serve_forever below,
            # and some systems wait for the browser: so from a thread.
            threading.Thread(target=webbrowser.open, daemon=True,
                             args=(f'{_scheme}://localhost:{PORT}/',)).start()
        _stale = _ui_bundle_stale()
        if _stale:
            # flush: stdout is BLOCK-buffered whenever it is not a terminal —
            # nohup, a redirect to a log file, Electron capturing the pipe. The
            # request log lines come from BaseHTTPRequestHandler, which writes
            # to stderr, so a log read back that way shows the traffic and not
            # the banner. Measured on port 9252: the warning was correct, in
            # the code, and sitting in an unflushed buffer. A warning that only
            # appears on a tty is not a warning.
            print('  ⚠  ' + _ui_stale_sentence(_stale), flush=True)
        if lan and _bind_host not in ('127.0.0.1', 'localhost', '::1'):
            print(f'  📱 Mobile / LAN  -> {_scheme}://{lan}:{PORT}/')
        # A person who started the office in a terminal needs its address, not its
        # wiring: "DISABLED" on a healthy first run reads as a fault. The wiring
        # goes to logs and pipes as before, or here with CAFRESOHQ_DETAILS=1.
        _show_details = (not _is_local_run or not sys.stdout.isatty()
                         or os.environ.get('CAFRESOHQ_DETAILS') == '1')
        _detail = print if _show_details else (lambda *_a, **_k: None)
        Handler.log_every_request = _show_details
        if not _show_details:
            print('  Leave this window open while you use it. Ctrl+C stops the office.')
        if _tls_on and _local_deploy:
            if _tls_trusted:
                _detail('  ✅ Trusted HTTPS — this HQ can load embedded inside '
                        'https://hq.cafreso.com')
            else:
                _detail('  ⚠  Self-signed HTTPS. For the seamless embed in '
                        'hq.cafreso.com, install mkcert (https://github.com/FiloSottile/mkcert) '
                        'and restart — or open https://localhost:%d/hq.html once and '
                        'trust the cert.' % PORT)
        elif not _tls_on:
            _detail('  💡 Set CAFRESOHQ_TLS_CERT + CAFRESOHQ_TLS_KEY (or install mkcert) '
                    'for HTTPS — enables the hq.cafreso.com embed + iOS service worker')
        for prefix, (h, p) in ROUTES.items():
            _detail(f'  proxy {prefix}* -> {h}:{p}/*')
        if _cafresohq_allowed_dirs:
            _detail(f'  /cafresohq/stream  ELEVATED · tools={",".join(_cafresohq_allowed_tools)}'
                    f' · dirs={_cafresohq_allowed_dirs}')
        else:
            _detail('  /cafresohq/stream  DISABLED (set CAFRESOHQ_ALLOWED_DIRS to enable)')
        # #318: the banner used to describe only /cafresohq/stream, so an
        # operator who emptied CAFRESOHQ_ALLOWED_DIRS read "DISABLED" and
        # believed the whole filesystem surface was shut — while the /fs
        # routes were reading the same variable with the opposite polarity
        # and serving /etc. Print what the file routes will actually do.
        if _ALLOWED_DIRS_UNRESTRICTED:
            print('  /fs/* reads        ⚠  UNRESTRICTED — '
                  'CAFRESOHQ_ALLOWED_DIRS_UNRESTRICTED is set; any readable '
                  'path on this host is served')
        elif _cafresohq_allowed_dirs:
            _detail(f'  /fs/* reads        sandboxed to {_cafresohq_allowed_dirs}')
        else:
            _detail('  /fs/* reads        DISABLED (CAFRESOHQ_ALLOWED_DIRS is '
                    'empty — every path is refused)')
        _codex_found = _drivers.get('codex').resolve()
        if _codex_found and _cafresohq_allowed_dirs:
            _detail(f'  /codex/stream     CODEX · dirs={_cafresohq_allowed_dirs}')
        else:
            _detail('  /codex/stream     DISABLED (codex not found or CAFRESOHQ_ALLOWED_DIRS not set)')
        _detail('  /approvals/external  Claude Code PreToolUse hook bridge')
        if _os_tools:
            _detail('  /os/*              COMPUTER TOOLS · '
                    + (_os_tools.problem() and f'off: {_os_tools.problem()}' or 'on, in the sandbox'))
        # Quitting is not the end of a Home job: its programs are ended here, and
        # the next office picks it up. A signal lands on this thread, inside
        # serve_forever.
        # Started in the background by a script (the Linux package does), a program
        # ignores Ctrl+C, and so would every terminal opened from here.
        for name in ('SIGINT', 'SIGQUIT'):
            if hasattr(signal, name) and signal.getsignal(getattr(signal, name)) == signal.SIG_IGN:
                signal.signal(getattr(signal, name), signal.default_int_handler if name == 'SIGINT' else signal.SIG_DFL)

        def _asked_to_leave(*_a):
            raise SystemExit(0)
        signal.signal(signal.SIGTERM, _asked_to_leave)
        try:
            _bench.recover()
        except Exception as e:                                      # noqa: BLE001
            print('  ⚠  could not look for unfinished jobs: %s: %s' % (type(e).__name__, e), flush=True)
        _crew.begin()          # after recover: those jobs have their places back first
        try:
            httpd.serve_forever()
        except (SystemExit, KeyboardInterrupt):
            _bench.shutdown()
            _kit.close()         # os._exit runs no atexit
            # The new desktop's pieces end what they started (rooms, a check
            # half way), so nothing of theirs is left writing after the office.
            _leaving = threading.Thread(target=_cos.shutdown, daemon=True)
            _leaving.start()
            _leaving.join(5)
            sys.stdout.flush()
            os._exit(0)      # as before: no waiting on whatever else was going
