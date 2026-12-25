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
import secrets
import select
import signal
import socket
import shlex
import shutil
import socketserver
import ssl
import struct
import subprocess
import sys
import threading
import time
import unicodedata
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
    """Where a local backend lives — resolved from the SAME place the driver
    asks, so the office cannot hold two answers at once.

    It held two. `/lmstudio/` was pinned to ('10.0.0.100', 1234): a private
    LAN address, committed to a shipped file, pointing at one particular
    machine on one particular network. Meanwhile `LMStudioDriver.base_url()`
    reads CAFRESOHQ_LMSTUDIO_URL / LMSTUDIO_BASE_URL and otherwise defaults
    to http://localhost:1234/v1, and the front desk only shows the LM Studio
    card when THAT probe comes back reachable.

    Measured on the machine where the two disagree: the NEW HIRE BRAIN
    picker listed eleven LM Studio models (browser → this proxy →
    10.0.0.100) on the same run that the front desk offered no LM Studio
    card at all (server → driver → localhost). The office could name the
    boss's local models on one screen and say it had not found LM Studio on
    the next. Neither surface was lying; they were reading different files.

    So one resolver, both consumers, and the default is localhost — which is
    what the driver already assumed and what the `/ollama/` line beside it
    had right all along. `PORT` directly above is the precedent: the thing a
    self-hoster has to change belongs in the environment, not in the source.

    The default strings are written identically to the driver's so a future
    reader diffing the two sees them match; only host and port are used
    here, the path is the caller's.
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
# (docs/BETA_READINESS.md, "What a beta tester CANNOT self-serve"). Two fields,
# both written for the person, not the log: `message` is the honest sentence,
# `hint` is the way forward, and the client relays them in that order (#399).
# The room named here is real and mounted — modals/settings.jsx's
# ConnectionsPanel, with ON THIS MACHINE and CLOUD KEYS in it; the rule
# test_the_room_the_warning_names.py exists to keep.
_NO_BRAIN_MESSAGE = (
    'This office has no brain yet — nothing on this machine is answering as a '
    'model, so there is nowhere for that message to go.'
)
_NO_BRAIN_HINT = (
    'Open Settings → Connections and give the office one: paste a cloud key '
    'under CLOUD KEYS, or start LM Studio or Ollama and pick a model '
    'under ON THIS MACHINE.'
)

# `#416` — what the office says INSTEAD of relaying the gateway's own words.
#
# `_hermes_proxy` injects `Authorization: Bearer API_SERVER_KEY` server-side
# and its docstring says why: "so the key never lives in the browser". It then
# relayed the gateway's body through untouched, and an upstream that quotes the
# request it turned down — a common debug shape, and the Authorization header
# travels with it — handed that key straight back. Measured before the fix:
#
#   POST /hermes/v1/chat/completions -> 401
#   {"error": {… "headers": {"Authorization": "Bearer <the injected key>" …
#
# The argument for a sentence rather than a scrubbed relay is the one `#403`,
# `#407` and `#411` each reached separately: a refusal from an upstream is a
# DIAGNOSTIC, not the content a pass-through exists to carry, and the fix is
# additive (compose a sentence, log the body) rather than subtractive (relay
# the body minus whatever the author remembered to enumerate). `#411` spelt out
# why subtraction loses: pointed at a vault door, `_scrub` removed the key and
# left the path, the errno, the digits and the length — five offences of six.
#
# Digit-free and inside ninety characters for `#403`'s reason: `officeCause`
# rewrites bare numbers and `cleanCause` truncates at 90.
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
    """Keep the gateway's own description of the refusal, move it off the
    boss's screen — `_log_upstream`'s split, applied to the second upstream
    that turned out to quote our credential back at us. Scrubbed on the way
    for the same reason: a log file is still not a place for a key. This is
    where `#411` said `_scrub`-shaped redaction belongs — the LOG side."""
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
    """Whether an upstream response header may be passed through to the
    browser. Every proxy loop in this file asks this.

    Hop-by-hop headers are dropped for the usual reason, and content-encoding
    because the loops re-frame the body. The access-control-* family is
    dropped for a different one: who may read this office's answers is the
    OFFICE's decision, made once in _cors from _app_origins and the prefix
    lists, and an upstream cannot be allowed a vote.

    `#333` withheld ACAO from the proxy prefixes so a visited page could not
    read the local model roster, and this loop handed the decision straight
    back. LM Studio and Ollama both answer a browser permissively — measured
    against a stub that echoes Origin the way they do, `GET /lmstudio/models`
    from `Origin: https://evil.example` came back `ACAO: https://evil.example`
    AND `Access-Control-Allow-Credentials: true`: not merely readable, but
    readable with the office's own cookies attached.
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
# decision". `#341` took the whole access-control-* family away from the
# upstream and gave WHO back to _cors — and never said WHICH HEADERS, so a
# cross-origin reader was left with the CORS-safelisted six and nothing else.
#
# That is not a theoretical loss. Three response headers this office's own
# client reads are outside the safelist:
#   * Retry-After — claude-client.jsx's _retryDelayMs honours it on a 429
#     rather than guessing; every LLM stream funnels through that helper.
#   * X-File-Mtime / X-File-Hash — fsReadText's conflict metadata, which is
#     the whole reason the Workspace editor uses /fs/file instead of
#     FILE_READ.
# Measured through the office with the UI on an allowlisted CROSS-origin
# (the ai.cafreso.com → hq.cafreso.com split `_app_origins` exists for),
# against a stub answering 429 the way a throttled provider does:
#     POST /lmstudio/chat/completions  Origin: https://ai.cafreso.com
#     → 429, Retry-After: 42, ACAO: https://ai.cafreso.com — and no
#       Access-Control-Expose-Headers at all, so `res.headers.get(
#       'retry-after')` is null in the browser and the retry falls back to
#       jittered backoff, ignoring an upstream that had just said 42.
# Before `#341` the upstream's own `Access-Control-Expose-Headers:
# Retry-After` rode through and the header was readable; the fix that
# stopped an upstream voting on WHO also silently dropped its vote on WHICH.
#
# Named literally, not '*': the wildcard is ignored outright for credentialed
# requests, which is exactly the branch the split deployment uses. Sent
# wherever an ACAO is sent and nowhere else — this widens no read that the
# ACAO decision above did not already grant, since a reader who may have the
# body may have these three, and a reader who may not gets neither.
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
    """The scheme the BROWSER used, which is not always the scheme this socket
    is speaking.

    #321: the production Caddy gateway terminates TLS and proxies to this
    server over plain HTTP, so `isinstance(handler.connection, ssl.SSLSocket)`
    is False on exactly the request that arrived as `https://hq.cafreso.com/…`.
    Deriving the scheme from the socket alone therefore builds the string
    `http://hq.cafreso.com`, which matches nothing in _app_origins — and
    _host_gate_ok, which #318 put in front of every /fs route, answers 403 to
    the real gateway. Trusting X-Forwarded-Proto here cannot grant anything
    new: it only ever swaps http↔https on a hostname that still has to be in
    the allowlist on its own merits, and a page cannot set the header on a
    cross-origin fetch without a preflight Access-Control-Allow-Headers does
    not answer.

    A module-level function taking the handler, not a method on it, and that
    is deliberate: scripts/test_security_boundaries.py drives these gates
    through a duck-typed stub documented as exposing "just what the boundary
    methods read" — .headers, .client_address, .path, .connection. A stub can
    supply an attribute; it cannot supply a method it has never heard of. So
    the shared logic reads only those four attributes and stays callable by
    anything that has them."""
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
_OFFICE_VERSION = '1.1.0'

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
# `claude` CLI as /claudecode/stream but tools are ENABLED and constrained
# by a server-side allowlist (paths and tool names). Both lists are env-
# only — the client can't widen them by sending a bigger spec. If either
# allowlist is empty the endpoint refuses requests.
#
# CAFRESOHQ_ALLOWED_DIRS is ALSO the sandbox for the keyless /fs read routes
# (browse / file / collect / stat / site), which is why its default matters
# far more than "which directories may the elevated agent touch". #318: the
# default here used to be $HOME *and* $HOME/Documents, so a stock
# `python3 serve.py` handed ~/.ssh/id_ed25519 and ~/.hermes/.env to any
# caller that could reach the port. The default is now $HOME/Documents alone
# — the same directory _cafresohq_terminal_cwd already defaults to, the same
# one .env.example has always documented, and the one that actually holds the
# projects the IDE, the FILES tree and the preview pane open. Dotfile
# directories in $HOME are not part of the product's job.
#
#   CAFRESOHQ_ALLOWED_DIRS: os.pathsep-separated absolute paths claude and
#                          the /fs routes can read/write.
#                          Default: $HOME/Documents.
#                          Empty (`CAFRESOHQ_ALLOWED_DIRS=`) → nothing is
#                          allowed anywhere: /cafresohq/stream refuses and
#                          every /fs path check fails closed. Blank means
#                          LOCKED, never "unrestricted".
#   CAFRESOHQ_ALLOWED_DIRS_UNRESTRICTED: set to 1/true/yes to turn the path
#                          sandbox OFF entirely (any readable path). This is
#                          the one and only opt-out, and it is spelled out in
#                          full — #318 found the previous opt-out was
#                          "leave CAFRESOHQ_ALLOWED_DIRS blank", which is
#                          exactly what a security-conscious operator types
#                          when they mean the opposite.
#   CAFRESOHQ_ALLOWED_TOOLS: comma-separated tool names Claude Code accepts
#                          (Read, Write, Edit, Glob, Grep, Bash, ...).
#                          Default is read-only ("Read,Glob,Grep") so the
#                          first-time experience can't mutate the disk
#                          without an explicit opt-in.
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
_cafresohq_terminal_cwd = os.environ.get('CAFRESOHQ_TERMINAL_CWD',
                              os.path.join(os.path.expanduser('~'), 'Documents'))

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
    """`path` as a pathlib.Path, with a RELATIVE path anchored to the
    workspace root rather than to wherever serve.py happens to be running.

    /tools/exec has always read a relative arg that way — its _resolve_arg
    anchors to the request's cwd — but every /fs route resolved against the
    server process cwd, so one string meant two directories. Measured on
    office 9262, 2026-08-15, with site/index.html in the workspace and
    serve.py started from the repo:

      POST /tools/exec  DIR_LIST  arg=site      200  the workspace's site/
      POST /tools/exec  FILE_WRITE site/x.txt   200  written to the workspace
      GET  /fs/collect?path=site                403  outside allowed dirs
      POST /fs/upload?path=site                 403
      GET  /fs/site/<b64 'site/'>/index.html    403

    A coworker wrote site/index.html, listed site/, emitted
    [PUBLISH_SITE: site/], the boss stamped it — and the publish 403'd on a
    folder the office had just made. publishSite calls fsCollect FIRST inside
    the II-shell branch and swallows the throw, so even with the shell
    present a relative path degraded to a preview link that was also 403.

    allowed_dirs[0] is the anchor because this codebase already treats it as
    the workspace root: it is what /fs/browse and /fs/upload fall back to when
    given no path at all. This only ANCHORS — every caller still resolves and
    runs its own whitelist check afterwards, so `../` escapes stay refused.

    Not applied in the local no-whitelist case: there the defaults are ~ and
    ~/Documents, which are not a workspace, and nothing is refused anyway — so
    cwd-relative stays what it has always been for local development.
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
import job_state
import os_root
import os_tools
import pty_server
pty_server._client_path = _client_path
exporters._vault_root = lambda: _vault_root
# Deferred like _vault_root above: _vault_hidden_part is defined further down
# this file, and the lambda resolves it at request time, not import time.
exporters._vault_hidden_part = lambda rel: _vault_hidden_part(rel)
fs_routes._client_path = _client_path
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
    # /devices makes and removes the keys phones use to reach this office.
    '/devices',
    # /import reads a member's own Hermes folder: its memory and skills.
    '/import/',
    # /marketplace/worker/* switches the network coworker on and off and
    # points it at a canister — a stranger who can reach it can put this
    # office to work for other people's jobs (and stop it working for you).
    '/marketplace',
    # /brave proxies to the office's own Brave Search subscription — it falls
    # back to the server-side BRAVE_API_KEY env var when the caller sends no
    # X-Brave-Key (see _brave_search), so an unauthenticated caller who omits
    # that header still gets the office's paid key used on their behalf and
    # the results read back (measured: with CAFRESOHQ_API_KEY configured and
    # BRAVE_API_KEY set, `curl /brave/search?q=x` with NO headers at all
    # reached api.search.brave.com — every sibling "spend the office's
    # credential" route (/hermes, /tools) already requires the key; this one
    # didn't). It also isn't in _HOST_DATA_PREFIXES, so an untrusted Origin
    # got ACAO:'*' back — any page a user had open could read the results.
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
    # NOTE: '/agents' above does NOT cover '/agent/stream' — startswith('/agents')
    # is false for '/agent/stream', so the one route that spawns a real agent
    # CLI (with Edit/Write and --add-dir on the workspace) was the only member
    # of this family with no gate at all: measured with a key configured and
    # none supplied, /tools/exec and /terminal/spawn returned 401 while
    # /agent/stream returned 400 — i.e. it reached body validation. The
    # trailing slash keeps this precise: it covers /agent/stream and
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
    '/brave', '/gap/', '/news/', '/marketplace/', '/desk',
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
_hq_state_dir   = pathlib.Path(os.environ.get('CAFRESOHQ_HQ_STATE_DIR',
                    os.path.join(os.path.dirname(__file__), 'hq-state')))
_hq_memory_dir  = pathlib.Path(os.environ.get('CAFRESOHQ_MEMORY_DIR',
                    str(_hq_state_dir / 'memory')))  # follows CAFRESOHQ_HQ_STATE_DIR
                                                     # unless explicitly overridden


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
    # When this row was last touched. The docstring above promises a crash
    # keeps the partial log; the partial log is the only evidence of how far
    # a killed night got, and until now it carried no timestamp of its own
    # past `startedAt` — so the reconcile below had nothing but the start to
    # date an interrupted run by. Stamped on every upsert, including the
    # final one, so it is always the last moment we KNOW the run was alive.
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

    `run_mission` creates its record with `finishedAt: 0` and only stamps a
    real timestamp after the iteration loop exits, and `_night_log_run` is
    called PROGRESSIVELY (that is the point — a crash keeps the partial
    log). So a night that was underway when the box was rebooted, the
    laptop shut, or serve.py restarted leaves a row on disk that says
    finishedAt 0 forever. Nothing ever revisits it.

    Reproduced 2026-09-05 against a temp state dir: seed one row from
    yesterday (`iterations: 6`, three notes filed, `finishedAt: 0`), start
    the server, GET /missions/runs. `_night_running` is empty — the server
    itself knows nothing is in flight — and the row comes back exactly as
    written. The Night Shift board's `inFlight = !r.finishedAt` renders
    "▶ … 6 rounds · 3 notes · still running", and it will say that
    tomorrow and next week too: the boss opens the office the morning
    after and is told a mission is running that no process anywhere is
    running. Meanwhile the two surfaces that DO gate on `finishedAt > 0`
    stay silent about it — the Gazette never leads with the night, and
    app.jsx's XP loop never records it, so the coworker who actually filed
    those three notes gets no line on their record, permanently, because
    that ledger is append-only and the gate never opens.

    A fresh process cannot have inherited a run: `_night_running` is empty
    by construction here, at import, before the scheduler thread starts.
    So every unfinished row on disk is definitionally orphaned, and this
    can never close a run that is genuinely alive.

    `progressAt` (or `startedAt`), never `now`: this run stopped whenever
    the server died, which could have been last night, and filing it at
    boot time would date the whole night to whenever the boss next
    happened to start the app — the same lie `missionsOnLoad` refuses to
    tell on the browser side. The last progress upsert is the last moment
    we know it was alive.

    Recorded as prose with no error COUNT behind it, which is the shape
    app.jsx already reads as "ended for a reason that is on neither side of
    the ledger" (the boss-cancelled shape). A power cut is not the
    coworker's snag.

    The SCHEDULE gets the same news, and needs it more than the run does.
    `_night_scan` flips a `once` schedule `enabled: False` at DISPATCH, and
    rightly — it must never be picked up twice — but that flip records only
    that the night was STARTED, and nothing else ever recorded how it went.
    Both readers of a disabled schedule then guessed, and both guessed the
    same wrong way: the Night Shift card printed "DONE · last: 2:00 AM" and
    `hq night` printed "done", directly above a run row saying the office
    restarted before that same night finished. The card is what the boss
    reads first, DONE is the word that ends the conversation, and the card's
    only button is ✕ CANCEL — so a topic the boss asked to have researched
    goes unresearched, reported as finished.

    This loop is the one place that knows: it is already holding the
    orphaned run AND its `scheduleId`. Marked here rather than derived on
    the browser side because the run log is capped (MAX_NIGHT_RUNS_KEPT)
    and rolls over — a card must not start claiming DONE again the week the
    evidence scrolls off the end of the list."""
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
        agent_tools_lookup=lookup)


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
        # A read that FAILED is not a feed that is empty. This used to fall
        # back to [] on any non-200 and then PUT [entry] + cur[:199] over the
        # file — so one 500, one 503 from the mkdir guard, or one timed-out
        # self-call in the middle of the night deleted up to 200 rows of the
        # office's activity history and replaced them with a single line
        # announcing the night shift had gone fine. Same family as ledger
        # ## 205. and ## 302.: the unattended shift treating a bad read as a
        # good one and writing its optimism to disk. Say nothing instead —
        # the run is already in mission-runs.json, which the Gazette reads,
        # so the only thing lost by skipping is one ticker line.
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
                # `lastRunInterrupted` describes the LATEST run, so it goes out
                # with the folder: a nightly schedule that lost one night to a
                # reboot must not still be apologising for it a week later, and
                # a once-schedule the boss re-enabled is asking for a fresh
                # night, not a replay of the old one's ending.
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
                # Persist the advanced nextRunAt/enabled/lastRunAt BEFORE
                # the mission actually starts, not after. A run is dispatched
                # in a daemon thread that can outlive this function by hours;
                # if the process dies anywhere between starting that thread
                # and saving, the file on disk still shows the OLD (now
                # stale, still-due) nextRunAt, and the next process to boot
                # sees the same schedule as due all over again and fires it
                # a second time for a mission that already ran — a "once"
                # schedule the boss meant fired exactly once, fired twice.
                # Persisting first means the worst a crash in that window
                # can do is lose one dispatch, never duplicate one.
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


def _runs_ask(agent_id, messages, max_tokens):
    import night_runner as _nr
    _runs_busy()
    return _nr.llm_call(_runs_ctx(agent_id), messages, max_tokens=max_tokens)


def _runs_ask_live(agent_id, messages, max_tokens, on_token):
    import night_runner as _nr
    _runs_busy()
    return _nr.llm_call(_runs_ctx(agent_id), messages, max_tokens=max_tokens, on_token=on_token)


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
                         ask_live=_runs_ask_live, on_finish=_runs_finished)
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
        return _vault_backend == 'fs' and bool(_vault_root)

    def near(self):
        """Whether reading a lot of files is quick."""
        return self._here()

    def paths(self):
        if self._here():
            root, out = pathlib.Path(_vault_root), {}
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
                return _vault_resolve(path).read_text('utf-8', 'replace')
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
                          lambda agent, cwd: _computer_for_cli(agent, cwd),
                          lambda cwd, access, ask: _icp_apps.tools(cwd, access, ask),
                          kit=_kit, kit_for_cli=lambda agent, look: _kit_for_cli(agent, look))
_bench.machine = lambda agent='': '' if not _os_tools_live() else \
    _os_tools.about(agent) if agent else _os_tools.for_jobs()

# Many jobs at once, jobs that wait or repeat, agents that hand work on (crew.py).
import crew as _crew_mod
_crew = _crew_mod.Crew(_hq_state_dir, _bench, _runs, lambda: list(_drivers.DRIVERS.values()), _runs_busy,
                       lambda kind, name, rid: _alerts.tell(kind, name, rid))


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


# ---- Ai Cafreso Search — network worker (EXTRACTED) -------------------------
# The search-network worker (claim → Brave → LLM → graph → fulfill) and the
# gap/news/topics crons now live in search_worker_service/worker.py, run via
# docker-compose.worker.yml. It was duplicated here in-process; the two copies
# were parity-diffed before this deletion (54/63 functions byte-identical, the
# rest deliberate gateway-removal drift). Operator status moved with it:
# /gap/status and /news/status on this server proxy the worker's status
# listener (WORKER_STATUS_URL, default http://127.0.0.1:8788).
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

# WHY an entry left the pending list. Three different events drop an id out
# of /approvals/external/list — the boss stamped it, the boss declined it, or
# _gc_approvals auto-denied it because nobody was there — and until this dict
# existed the UI could not tell them apart. It only ever saw an id go missing,
# and `## 325.` had taught it to read a missing id as "timed out". So an ask
# the boss APPROVED (in a second office window, or in this one with the click
# landing while a poll was already in flight) was filed in the Receipts
# modal — "stamped approvals · audit trail" — as REJECTED, settled 'expired',
# and announced in chat as "automatically denied", while the `claude` CLI on
# the other end of the same id had already been told `allow` and had run the
# command. Same family as `## 316.`: the handler never received the outcome,
# so the office narrated the opposite of what happened.
#
# Bounded and outcome-only: no tool, no input, no cwd. This is the receipt
# stub for a decision already made, not a second copy of the request.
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
    _new_approval, _withdraw_approval, os_root.Door(), lambda: [PORT]) if os_tools.switched_on() else None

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


def _computer_for_cli(agent, cwd):
    """How a brain with MCP reaches the computer tools; None when they are off.
    No key in here: this ends up on a command line. os_mcp.py inherits it."""
    if not _os_tools_live():
        return None
    return {'command': sys.executable,
            'args': [os.path.join(os.path.dirname(os.path.abspath(__file__)), 'os_mcp.py')],
            'env': {'CAFRESOHQ_HQ_URL': f'{_OFFICE_SCHEME}://127.0.0.1:{PORT}',
                    'CAFRESOHQ_AGENT': agent, 'CAFRESOHQ_CWD': cwd or ''}}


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


# Vault config: env vars at startup, can be re-set at runtime via POST /vault/configure.
# By default CafresoHQ owns a plain Markdown vault under hq-state, so Obsidian is
# optional instead of required for notes to work.
_default_vault_root = _hq_state_dir / 'vault'
# In Cafreso Linux the member's Storage is mounted at ~/Storage, and its Library
# folder is the same one the hosted office files notes into and Obsidian opens
# as a vault. When nothing else is configured, use it, so a note written in any
# of the three shows up in the other two.
try:
    _member_storage = pathlib.Path.home() / 'Storage'
    if _member_storage.is_dir() and os.access(str(_member_storage), os.W_OK):
        _default_vault_root = _member_storage / 'Library'
except Exception:
    pass
_vault_root     = os.environ.get('CAFRESOHQ_VAULT', str(_default_vault_root)).strip()
# Every backend PUT /vault/note can dispatch to. One tuple, because
# /vault/configure used to keep its own shorter copy — it accepted 'fs' and
# 'rest' and answered `bad backend: oci` to the one backend a fleet office
# actually runs on, which made Connections a door a fleet boss could leave
# through but not come back in by.
_VAULT_BACKENDS = ('fs', 'rest', 'oci')
_vault_backend  = os.environ.get('CAFRESOHQ_VAULT_BACKEND', 'fs').strip() or 'fs'
_vault_rest_url = os.environ.get('CAFRESOHQ_OBSIDIAN_URL', 'https://127.0.0.1:27124').strip()
_vault_rest_key = os.environ.get('CAFRESOHQ_OBSIDIAN_KEY', '').strip()

# ── OCI Object Storage vault config (CAFRESOHQ_VAULT_BACKEND=oci) ─────────────
# Used by OCI Fleet containers.  serve.py never reads ~/.oci/config on its own;
# the Container Instance's instance-principal auth or a mounted config file
# provides credentials.  All three vars must be set for OCI vault to work.
_oci_vault_namespace = os.environ.get('OCI_VAULT_NAMESPACE', '').strip()
_oci_vault_bucket    = os.environ.get('OCI_VAULT_BUCKET', 'cafresohq-fleet-vault').strip()
# Prefix isolates this user's objects: e.g. "2vxsx-principal-hash/"
_oci_vault_prefix    = os.environ.get('OCI_VAULT_PREFIX', '').strip()
_oci_client_lock     = threading.Lock()
_oci_client_obj: object = None   # lazy singleton — oci.object_storage.ObjectStorageClient

def _oci_object_client():
    """Lazy-load OCI Object Storage client. Thread-safe. Raises RuntimeError on failure."""
    global _oci_client_obj
    if _oci_client_obj is None:
        with _oci_client_lock:
            if _oci_client_obj is None:
                try:
                    import oci as _oci_sdk  # pip install oci

                    # ── 1. Env-var credentials (preferred inside Container Instances) ──
                    # Fleet-manager passes these at provision time so we don't rely on
                    # instance-principal IMDS, which can hang if IAM policies aren't ready.
                    _ev_tenancy     = os.environ.get('OCI_TENANCY_OCID', '').strip()
                    _ev_user        = os.environ.get('OCI_USER_OCID', '').strip()
                    _ev_fingerprint = os.environ.get('OCI_FINGERPRINT', '').strip()
                    _ev_region      = os.environ.get('OCI_REGION', 'us-ashburn-1').strip()
                    _ev_key_b64     = os.environ.get('OCI_KEY_B64', '').strip()
                    if all([_ev_tenancy, _ev_user, _ev_fingerprint, _ev_key_b64]):
                        import base64 as _b64
                        _cfg = {
                            'tenancy':     _ev_tenancy,
                            'user':        _ev_user,
                            'fingerprint': _ev_fingerprint,
                            'region':      _ev_region,
                            'key_content': _b64.b64decode(_ev_key_b64).decode(),
                        }
                        _oci_sdk.config.validate_config(_cfg)
                        _oci_client_obj = _oci_sdk.object_storage.ObjectStorageClient(_cfg)
                        return _oci_client_obj

                    # ── 2. Config file (~/.oci/config) ───────────────────────────────
                    try:
                        _cfg = _oci_sdk.config.from_file()
                        _oci_client_obj = _oci_sdk.object_storage.ObjectStorageClient(_cfg)
                        return _oci_client_obj
                    except Exception:
                        pass

                    # ── 3. Instance principal (OCI Compute; may be slow to init) ────
                    _cfg = {}
                    signer = _oci_sdk.auth.signers.InstancePrincipalsSecurityTokenSigner()
                    _oci_client_obj = _oci_sdk.object_storage.ObjectStorageClient(
                        config=_cfg, signer=signer)
                except ImportError:
                    raise RuntimeError(
                        'OCI SDK not installed — run: pip install oci  '
                        '(or pip install -r docker/requirements-serve.txt)')
    return _oci_client_obj

def _oci_obj_key(rel: str) -> str:
    """Build the full OCI Object key for a vault-relative path."""
    prefix = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
    return prefix + rel.lstrip('/')

# ── #417 the office that lived in the container ───────────────────────────────
# A fleet container has no persistent volume: `/data/hq-state` — every task,
# receipt, workflow, chat and memory file the office PUT to /hq/* — dies with
# the container, and a fleet roll (delete + provision) IS a container death.
# Only the vault in Object Storage survives one. So every successful /hq PUT
# is mirrored into the same bucket, under a dot-folder every vault list and
# search already skips, and a container whose state dir is EMPTY on boot
# restores from that mirror before it answers its first /hq request.
#
# Disk wins: a state dir with any file in it is never overwritten from the
# bucket, so a live container is never rolled back by a stale mirror. The
# mirror is debounced (latest body per name wins) and asynchronous — a bucket
# failure is counted and logged, never turned into a failed save.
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
    return bool(_vault_backend == 'oci' and _oci_vault_namespace
                and _oci_vault_bucket)


def _hq_mirror_key(scope: str, name: str) -> str:
    return _oci_obj_key(_HQ_MIRROR_ROOT + scope + '/' + name + '.json')


def _hq_mirror_flush() -> None:
    global _hq_mirror_timer
    with _hq_mirror_lock:
        batch = dict(_hq_mirror_pending)
        _hq_mirror_pending.clear()
        _hq_mirror_timer = None
    if not batch:
        return
    try:
        cli = _oci_object_client()
    except Exception as e:
        with _hq_mirror_lock:
            _hq_mirror_stats['failed'] += len(batch)
            _hq_mirror_stats['last_error'] = str(e)[:200]
        print(f'[hq-mirror] client unavailable: {e}')
        return
    for (scope, name), body in batch.items():
        try:
            cli.put_object(_oci_vault_namespace, _oci_vault_bucket,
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
                cli = _oci_object_client()
                prefix = _oci_obj_key(_HQ_MIRROR_ROOT + scope + '/')
                resp = cli.list_objects(_oci_vault_namespace, _oci_vault_bucket,
                                        prefix=prefix, fields='name', limit=1000)
                names = [o.name for o in (resp.data.objects or [])]
                base.mkdir(parents=True, exist_ok=True)
                for key in names:
                    rel = key[len(prefix):]
                    if not _re.match(r'^[\w\-]+\.json$', rel):
                        continue
                    try:
                        body = cli.get_object(_oci_vault_namespace,
                                              _oci_vault_bucket, key).data.content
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

if not os.environ.get('CAFRESOHQ_VAULT'):
    try:
        pathlib.Path(_vault_root).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


# The Library folder picked in Settings outlives a restart. Kept with what the
# start-up settings said then, because a new CAFRESOHQ_VAULT is a newer choice.
# An Obsidian key is a secret and is never written here.
_library_file = _hq_state_dir / 'library.json'
_library_env = [os.environ.get('CAFRESOHQ_VAULT', ''), os.environ.get('CAFRESOHQ_VAULT_BACKEND', '')]


def _library_save():
    try:
        _hq_state_dir.mkdir(parents=True, exist_ok=True)
        job_state.save_json(_library_file, {'env': _library_env, 'root': _vault_root, 'backend': _vault_backend,
                                            'restUrl': _vault_rest_url})
        return ''
    except OSError as e:
        sys.stderr.write('[vault] could not keep the Library folder: %s\n' % e)
        return 'The office will use this until it restarts. It could not save the choice (%s).' % (e.strerror or e)


def _library_load():
    global _vault_root, _vault_backend, _vault_rest_url
    try:
        with open(str(_library_file), 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(doc, dict) or doc.get('env') != _library_env or _vault_backend == 'oci':
        return
    if doc.get('root') and isinstance(doc['root'], str):
        _vault_root = doc['root']
    if doc.get('backend') in ('fs', 'rest'):
        _vault_backend = doc['backend']
    if doc.get('restUrl') and isinstance(doc['restUrl'], str):
        _vault_rest_url = doc['restUrl']


_library_load()


def _clean_vault_root(raw) -> str:
    """Normalize common pasted path forms before validating a local vault."""
    root = str(raw or '').strip()
    while len(root) >= 2 and root[0] == root[-1] and root[0] in ('"', "'"):
        root = root[1:-1].strip()
    if root.lower().startswith('file:'):
        parsed = urllib.parse.urlparse(root)
        if parsed.scheme == 'file':
            path = urllib.parse.unquote(parsed.path or '')
            if parsed.netloc:
                path = f'//{parsed.netloc}{path}'
            if os.name == 'nt' and re.match(r'^/[A-Za-z]:[\\/]', path):
                path = path[1:]
            root = path
    root = os.path.expandvars(os.path.expanduser(root))
    if '%' in root:
        root = urllib.parse.unquote(root)
    return root.strip()


def _obsidian_config_dirs() -> list:
    """Return likely Obsidian desktop config directories for this platform."""
    out = []
    appdata = os.environ.get('APPDATA')
    if appdata:
        out.append(pathlib.Path(appdata) / 'obsidian')
    home = pathlib.Path.home()
    if sys.platform == 'darwin':
        out.append(home / 'Library' / 'Application Support' / 'obsidian')
    else:
        xdg = os.environ.get('XDG_CONFIG_HOME')
        out.append((pathlib.Path(xdg) if xdg else home / '.config') / 'obsidian')
    return out


def _discover_obsidian_vaults() -> list:
    """Read Obsidian's desktop config and return known local vault paths."""
    seen = set()
    vaults = []
    for cfg_dir in _obsidian_config_dirs():
        cfg = cfg_dir / 'obsidian.json'
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding='utf-8'))
        except Exception:
            continue
        raw_vaults = data.get('vaults') or {}
        if not isinstance(raw_vaults, dict):
            continue
        for vault_id, info in raw_vaults.items():
            if not isinstance(info, dict):
                continue
            raw_path = str(info.get('path') or '').strip()
            if not raw_path:
                continue
            key = os.path.normcase(os.path.abspath(raw_path))
            if key in seen:
                continue
            seen.add(key)
            p = pathlib.Path(raw_path)
            vaults.append({
                'id': str(vault_id),
                'path': raw_path,
                'name': p.name or raw_path,
                'open': bool(info.get('open')),
                'ts': int(info.get('ts') or 0),
                'exists': p.is_dir(),
                'source': str(cfg),
            })
    vaults.sort(key=lambda v: (not v['open'], not v['exists'], -v['ts'], v['name'].lower()))
    return vaults


# Every extension the Library's editor can actually open. One set, read by
# all three doors that answer "what is in the Library" — /vault/list decides
# `isBinary` from it, /vault/search decides what it can read, /vault/file
# decides what it will hand back raw. They disagreed before: the list globbed
# '*.md', search globbed '*.md' plus '*.html', and a boss who uploaded a page
# got a search hit for a file the list said did not exist.
#
# `.html` is on this list because the Library previews it in a sandboxed
# srcDoc iframe with no allow-same-origin (views/vault.jsx HtmlFramePreview),
# never at the office's own origin. `.svg` is deliberately NOT — it is markup
# that can carry script, and its only reader would be an <img> tag.
_VAULT_TEXT_EXT = frozenset({
    '.md', '.markdown', '.txt', '.html', '.htm', '.csv', '.json',
    '.yml', '.yaml', '.xml', '.log', '.base',
})


def _vault_entry(rel: str, mtime: int, size: int) -> dict:
    """One row of /vault/list, for any backend.

    `isBinary` is the flag the Library view reads to decide whether a file
    goes to the editor or to the download door — the view has handled it
    since the encrypted-bridge vault started sending it, and no server
    backend ever did, because no server backend listed anything but '*.md'.

    The extension stays in the title for everything the editor cannot open:
    "q3-board-deck" and "q3-board-deck.pptx" are different promises, and
    only one of them is a deck.
    """
    name = rel.rsplit('/', 1)[-1]
    ext = pathlib.PurePosixPath(name).suffix.lower()
    return {
        'path': rel,
        'title': name[:-3] if ext == '.md' else name,
        'mtime': mtime,
        'size': size,
        'isBinary': ext not in _VAULT_TEXT_EXT,
    }


def _fold_accents(s: str):
    """Lowercased, accent-folded copy of `s`, plus a map from each folded
    index back to the index in `s` it came from.

    The Library holds research in more than one language; 'unicas' has to
    find 'únicas' (and 'investigacion', 'investigación') or the search
    quietly splits the vault by keyboard layout. NFD-decompose per source
    character and drop the combining marks (category Mn); the map is what
    lets the snippet come from the ORIGINAL text, accents intact, instead
    of showing the reader a folded copy of their own note."""
    # Plain ASCII folds one to one, so it goes through in whole runs: a search
    # reads every note, and one character at a time took 2.6s over 5,000.
    if s.isascii():
        return s.lower(), range(len(s))
    out, idx = [], []
    for m in re.finditer(r'[\x00-\x7f]+|[^\x00-\x7f]', s):
        i, run = m.start(), m.group()
        if run.isascii():
            out.append(run.lower())
            idx.extend(range(i, m.end()))
            continue
        for ch in unicodedata.normalize('NFD', run):
            if unicodedata.category(ch) == 'Mn':
                continue
            low = ch.lower()            # a few lowerings expand (e.g. 'İ')
            out.append(low)
            idx.extend([i] * len(low))
    return ''.join(out), idx


def _vault_search_hit(rel: str, text: str, ql: str, query: str):
    """Score one candidate for /vault/search, or None. Shared by every
    backend arm (fs, oci) so the scoring/snippet logic can't drift between
    them the way the fs arm's copy used to sit alone, unreachable for a
    backend that fell through to it by accident instead of by name.

    `ql` (the pre-lowered query) stays in the signature for those callers
    but matching is accent-folded now — folding lowers too, so `query` is
    the only input actually read.

    A multi-word query used to be scored as ONE literal phrase: `fq` was
    the whole query, unsplit, so `ftext.count(fq)` only ever counted exact,
    adjacent occurrences of it. A note reading "We had a great meeting
    yesterday about Q3 planning" — literally about a Q3 planning meeting —
    scored 0 for the query "meeting planning", because those two words never
    sit next to each other in that order. "meeting" alone found it; "planning"
    alone found it; the two together, the thing a boss would actually type,
    found nothing. Reproduced live against a fresh vault: both single-word
    queries returned the note, the two-word query returned `{"hits": [],
    "total": 0}`.

    Now the query is split on whitespace into words and every word is
    required somewhere — title or body, in ANY order, not necessarily
    adjacent — the ordinary implicit-AND a plain-language multi-word search
    box implies. A single-word query is one word in a list of one, so this
    is exactly the old behavior in that case: same score, same snippet.

    The snippet centers on whichever word's first occurrence comes
    EARLIEST IN THE NOTE, not on whichever word came first in the query —
    "meeting planning" and "planning meeting" search the same note the
    same way and should read as the same result, not two hits that happen
    to share a score but disagree about which sentence to show."""
    stem = pathlib.PurePosixPath(rel).stem
    tokens = []
    for word in query.split():
        fw, _ = _fold_accents(word)
        if fw:
            tokens.append(fw)
    if not tokens:
        return None
    ftext, tmap = _fold_accents(text)
    fstem, _ = _fold_accents(stem)
    # The snippet comes from the note, not from the `---` settings block on top
    # of it, unless the block is the only place the word is.
    top = re.match(r'---\r?\n.*?\n---[ \t]*(?:\r?\n|$)', text, re.S)
    body = bisect.bisect_left(tmap, top.end()) if top else 0
    score = 0
    snip_idx, snip_len = -1, 0
    for fq in tokens:
        title_hit = fq in fstem
        count = ftext.count(fq)
        if not (title_hit or count):
            return None  # AND: every word has to show up somewhere
        score += (3 if title_hit else 0) + count
        if count:
            idx = ftext.find(fq, body)
            if idx < 0:
                idx = ftext.find(fq)
            if snip_idx == -1 or (idx < body, idx) < (snip_idx < body, snip_idx):
                snip_idx, snip_len = idx, len(fq)
    snippet = ''
    if snip_idx >= 0:
        o_start = tmap[snip_idx]
        o_end = tmap[snip_idx + snip_len - 1] + 1
        s = max(top.end() if top and snip_idx >= body else 0, o_start - 60)
        e = min(len(text), o_end + 60)
        snippet = ('…' if s > 0 else '') + text[s:e].replace('\n', ' ').strip() + ('…' if e < len(text) else '')
    return {'path': rel, 'title': stem, 'score': score, 'snippet': snippet}


def _vault_rank(hits: list, query: str) -> list:
    """Best first. A note NAMED what was typed comes before notes that merely
    say those words more often: in a full Library, "budget" listed ten long
    notes that mention budgets and never the one called Budget. Then the most
    matches, then by path so the same search always answers in one order."""
    words = [w for w in (_fold_accents(x)[0] for x in query.split()) if w]
    phrase = ' '.join(words)

    def key(h):
        name = _fold_accents(h['title'])[0]
        near = (0 if name == phrase else 1 if phrase in name
                else 2 if all(w in name for w in words) else 3)
        return (near, -h['score'], h['path'])
    return sorted(hits, key=key)


# How many files one listing carries. It was 500 with nothing saying so: the
# Library showed the newest 500 as "All notes", a map click on any other note
# did nothing, and a coworker whose notes were older was told it had none.
_VAULT_LIST_MAX = 20000


def _oci_vault_search(query: str, ql: str, limit: int) -> dict:
    """/vault/search's OCI arm, factored out so it's callable (and testable)
    without a running server — one list_objects call to enumerate the
    bucket's text-like objects, one get_object per candidate, scored with
    the exact same _vault_search_hit the fs arm uses."""
    cli = _oci_object_client()
    prefix = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
    hits = []
    for obj in kg_builder.oci_list_all(
            cli, _oci_vault_namespace, _oci_vault_bucket, prefix, 'name'):
        rel = obj.name[len(prefix):] if prefix else obj.name
        if not rel or rel.endswith('/'):
            continue
        if any(part.startswith('.') for part in rel.split('/')):
            continue
        if pathlib.PurePosixPath(rel).suffix.lower() not in _VAULT_TEXT_EXT:
            # Same deal as the fs arm: an artifact is findable by NAME —
            # no get_object, its bytes are never fetched.
            hit = _vault_search_hit(rel, '', ql, query)
            if hit:
                hits.append(hit)
            continue
        try:
            content = cli.get_object(_oci_vault_namespace, _oci_vault_bucket, obj.name).data.content
        except Exception:
            continue  # listed but unreadable (e.g. raced a delete) — skip, don't fail the whole search
        hit = _vault_search_hit(rel, content.decode('utf-8', 'replace'), ql, query)
        if hit:
            hits.append(hit)
    return {'hits': _vault_rank(hits, query)[:limit], 'total': len(hits)}


# Types a browser can safely render in place. Everything else — decks,
# documents, archives, and anything unrecognised — is handed back as an
# attachment, so a filed .html or .svg can never execute at the office's
# own origin with the office's own cookies.
_VAULT_INLINE_PREFIXES = ('image/', 'audio/', 'video/')


def _vault_inline_ok(mime: str) -> bool:
    if mime == 'image/svg+xml':
        return False
    return mime == 'application/pdf' or mime.startswith(_VAULT_INLINE_PREFIXES)


def _vault_hidden_part(rel: str):
    """The first path segment that would make this file invisible, or None.

    Every backend's listing skips dotted parts — the fs and oci branches
    filter `part.startswith('.')` outright, and the REST walk skips
    dot-entries at every level — so a WRITE to such a path files a note the
    Library can never show. The office would say "Saved" about a file that
    has just left every list it keeps (#136 was this disappearance at the
    upload door; #137 made that door refuse hidden files out loud for
    exactly this reason). The write doors ask this before touching any
    backend; read, delete and rename-FROM stay open, because a file that is
    ALREADY invisible needs a way back out — rescuing `.lost/plan.md` to
    `plan.md` is the one move that fixes the situation instead of filing
    another copy of it.

    '..' is deliberately not treated as hidden: it is a traversal attempt,
    `_vault_resolve` already refuses it as one, and calling it "hidden"
    would send the boss to rename a file that was never the problem."""
    for part in str(rel or '').replace('\\', '/').split('/'):
        part = part.strip()
        if part in ('', '.', '..'):
            continue
        if part.startswith('.'):
            return part
    return None


def _vault_resolve(rel: str) -> pathlib.Path:
    """Resolve `rel` (e.g. "Daily/2026-04-25.md") under the vault directory with
    traversal protection. Raises ValueError if escape is attempted or unset."""
    if not _vault_root:
        raise ValueError('vault directory not configured')
    root = pathlib.Path(_vault_root).resolve()
    if not root.is_dir():
        raise ValueError(f'vault directory does not exist: {root}')
    rel = rel.lstrip('/').replace('\\', '/')
    # Bare slugs ("Research/topic") are the common case and rely on this
    # default. A path that already carries a REAL extension must keep it —
    # this used to force '.md' onto anything not already ending in '.md',
    # so buildDelivery()'s `Sites/<slug>.html` (app/artifacts.jsx — "html is
    # written raw so it renders when opened") landed on disk as
    # `Sites/<slug>.html.md`. That is the ONE deliverable format the whole
    # north-star front door produces (the "Simple page" starter task, one of
    # exactly three — 08-north-star-real-product.md §3.6): a fresh install,
    # a first task, "a real artifact lands in your vault" — and the artifact
    # that landed could never be opened as a page, by this app or anything
    # else, and the server's own /vault/search (`root.rglob('*.md')`) could
    # never find it either. `.suffix` only sees the FINAL path segment, so a
    # dotted folder name earlier in the path (`v1.2/notes`) is untouched.
    #
    # But `.suffix` is not "the file's type" — it is "everything after the
    # last dot", and a note TITLE carries dots that were never an extension.
    # `Q3 v1.2 plan` has suffix '.2 plan'; `Meeting 2026.08.30` has '.30'.
    # Both were read as real extensions, so both were filed with NO '.md' at
    # all — and an extensionless file is not in _VAULT_TEXT_EXT, which is the
    # one set /vault/list, /vault/search and /vault/file all read. The note
    # came back from /vault/list flagged `isBinary: true` (the Library sends
    # it to the download door instead of the editor that just wrote it), and
    # /vault/search skipped its BODY entirely — name-only scoring, the arm
    # meant for decks and PDFs. A coworker's VAULT_NEW on a dated or
    # versioned title, which is most of them, filed a note the office could
    # neither open nor search. So a suffix only counts as a file type when it
    # is SHAPED like one: 1-8 alphanumerics with at least one letter. Every
    # real extension qualifies ('.md', '.html', '.pptx', '.7z'); a version
    # number, a date fragment and anything carrying a space do not. (The
    # pattern is inline, not a module constant, because the drawer-move suite
    # lifts this function out of the file by name with `ast` and executes it
    # against a namespace of its own — a global it can't see is a NameError.)
    #
    # The `is_file()` arm is for notes ALREADY filed the old way: their real
    # on-disk path is what /vault/list shows the boss, and appending '.md' to
    # it now would 404 a file plainly sitting in the list. What exists is
    # read and written as-is; only a name that isn't on disk gets the default.
    if not re.fullmatch(r'\.(?=[^.]*[A-Za-z])[A-Za-z0-9]{1,8}',
                        pathlib.PurePosixPath(rel).suffix) \
            and not (root / rel).is_file():
        rel += '.md'
    candidate = (root / rel).resolve()
    # Reject anything outside the vault directory.
    try:
        candidate.relative_to(root)
    except ValueError:
        raise ValueError('path escapes vault directory')
    return candidate


def _vault_resolve_dir(rel: str) -> pathlib.Path:
    """_vault_resolve without the '.md' default: the FOLDER spelling of a
    path, same traversal protection. The rename door needs it — an
    extensionless source like "Drawer" otherwise resolves to Drawer.md
    and a whole drawer can never be moved."""
    if not _vault_root:
        raise ValueError('vault directory not configured')
    root = pathlib.Path(_vault_root).resolve()
    if not root.is_dir():
        raise ValueError(f'vault directory does not exist: {root}')
    candidate = (root / rel.lstrip('/').replace('\\', '/')).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise ValueError('path escapes vault directory')
    return candidate


def _vault_rel_out(target, fallback: str = '') -> str:
    """The vault-relative spelling of the path a write door ACTUALLY wrote —
    the receipt half of `_vault_resolve` / `_vault_resolve_dir` / the upload
    door's `claim_name`.

    #415. Every fs write door in this file resolved the caller's string into
    a real path and then answered with the CALLER'S string. Measured on a
    real server with an empty vault:

        PUT /vault/note?path=Research/topic     → {"path": "Research/topic"}
            on disk: Research/topic.md
        PUT /vault/note?path=Notes/Q3 v1.2 plan → {"path": "Notes/Q3 v1.2 plan"}
            on disk: Notes/Q3 v1.2 plan.md
        PUT /vault/note?path=/Deep\\Dir/note     → {"path": "/Deep\\Dir/note"}
            on disk: Deep/Dir/note.md
        POST /vault/upload  README               → {"path": "Up/README"}
            on disk: Up/README.md
        POST /vault/upload  README (again)       → {"path": "Up/README (2)"}
            on disk: Up/README (2).md

    Four independent rewrites live between the ask and the write — the '.md'
    default, the title-with-dots rule ("Q3 v1.2 plan" has suffix ".2 plan"
    and is NOT an extension), leading-slash/backslash normalisation, and the
    upload door's collision sidestep — so "the extension" was never the whole
    of it. Deriving the answer from the path object covers all four and any
    fifth added later, which is why this takes a resolved path rather than
    re-deriving a rule from the string.

    Same move `exporters._vault_binary_path`'s callers already make
    (`rel_out = str(out_path.relative_to(root))`, #180/#401) — one mechanism,
    not two. Falls back to the caller's own string rather than raising or
    returning '': a success body that suddenly has no path at all would be a
    worse answer than the slightly-wrong one this replaces."""
    try:
        root = pathlib.Path(_vault_root).resolve()
        return pathlib.PurePath(target).relative_to(root).as_posix()
    except Exception:
        return fallback


_vault_write_lock = threading.Lock()   # every writer that mutates a note's
                                        # bytes in place (append, whole-body
                                        # write, wikilink backlink rewrite)
                                        # takes this same lock — see
                                        # _vault_rewrite_wikilinks for why a
                                        # tmp-file swap alone isn't enough.


def _vault_append_local(target: pathlib.Path, body) -> None:
    """Append to a note on the fs backend WITHOUT a read-modify-write.

    The append door used to do `existing = target.read_text()` and then
    `target.write_text(existing + sep + body)`. Every writer in the product
    goes through it — memory_append in hq-runtime.jsx (one per streaming
    coworker, and several coworkers stream at once), VAULT_APPEND from the
    night shift, the boss's own editor — and this is a ThreadingMixIn
    server, so two of them land in this branch at the same time on the same
    note. Both read the same `existing`; both write `existing + their own
    line`; whichever write_text runs second is the file. The first
    coworker's paragraph is gone from disk, and its tool still reported
    "Appended N chars" with a byte count that looked right. write_text also
    truncates before it writes, so a concurrent VAULT_READ of the same note
    could see the file empty or half-written.

    Opening with O_APPEND moves "seek to end" inside the write itself, so a
    second writer cannot land on a stale offset no matter how the threads
    interleave; the lock is only there to keep the trailing-newline probe
    and the write from being split by another appender in THIS process.
    fsync because the whole point of a note is that it survives.
    """
    data = body.encode('utf-8') if isinstance(body, str) else (body or b'')
    with _vault_write_lock:
        with open(target, 'a+b') as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            sep = b''
            if size:
                fh.seek(size - 1)
                if fh.read(1) != b'\n':
                    sep = b'\n'
            fh.write(sep + data)          # O_APPEND: lands at the real end
            fh.flush()
            os.fsync(fh.fileno())


def _note_hash(raw):
    return hashlib.sha256(raw).hexdigest()[:32]


def _vault_write_local(target: pathlib.Path, body) -> None:
    """PUT /vault/note (mode='write', fs backend) — replace a note's whole
    body without corrupting it if a second write lands at the same moment.

    This used to be a bare `target.write_text(body)`. write_text opens with
    O_TRUNC, so it truncates the file the instant it opens — not at close —
    and two coworkers' streaming saves (or a coworker's editor autosave
    racing the night shift's VAULT_WRITE) landing in this branch together
    both truncate the SAME note to empty and then write from offset 0 on
    their own independent file descriptions. Measured against a real
    running server: 12 concurrent 50MB PUTs to one note, 5 rounds — 2 of
    the 5 came back holding neither writer's full body: one 20MB stub built
    from two different writers' bytes, another mixing three. Same family as
    the mkstemp fix `_hq_handler`'s PUT (this file) already carries for
    `/hq/state/<name>` — a bare write_text has no crash-safety and no
    concurrency-safety, it just has neither writer notice the other.

    Fix: write to a tmp file unique to THIS call (mkstemp, same dir so
    os.replace stays same-filesystem) and swap it into place — the same
    tmp + fsync + os.replace shape `_hq_handler`'s PUT uses, so the readable
    file on disk is always either the old note or one writer's complete new
    one, never a splice of two.

    One thing os.replace does NOT give back for free: the old bare
    write_text opened `target` directly, so a note chmod'd read-only
    correctly raised PermissionError at open time. os.replace only needs
    write permission on the PARENT directory to swap a new inode into
    target's name — it does not check target's own permission bits — so
    without this check a read-only note would silently accept being
    overwritten instead of protecting its contents. Check explicitly so
    that behavior survives the move to a tmp-file swap.
    """
    if target.exists() and not os.access(target, os.W_OK):
        raise PermissionError(13, 'Permission denied', str(target))
    import tempfile as _tf
    data = body.encode('utf-8') if isinstance(body, str) else (body or b'')
    tfd, tmp = _tf.mkstemp(dir=str(target.parent), prefix=f'.{target.name}.', suffix='.tmp')
    try:
        with os.fdopen(tfd, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def _vault_rewrite_wikilinks(src: str, dst: str, stranded=None):
    """After a rename src→dst (fs backend), rewrite inbound [[wikilinks]]
    across every .md in the vault so links follow the file. Handles
    [[target]], [[target|alias]] and [[target#heading]] where target is the
    old basename or the old vault-relative path, with or without .md. The
    replacement keeps each link's own style: a path link gets the new path,
    a basename link gets the new basename. ![alt](src) embeds follow too,
    matched by exact vault-relative src (how the preview resolves them).
    Returns (links_rewritten, files_touched) counting both kinds.

    `stranded`, when a list is passed, collects the vault-relative path of
    every note that holds an inbound link this pass could NOT follow —
    bytes that aren't utf-8, a note that won't open, a note that won't
    write. Those used to be a bare `continue`: the note kept a link to a
    file that no longer exists, the count in the receipt simply didn't
    mention it, and 'linksRewritten: 1' reads exactly like a vault where
    only one note ever linked here. The graph builder reads the same notes
    with errors='replace' and DOES draw their edges, so the office shows
    the boss a backlink it then silently declines to move (#347)."""
    if not _vault_root:
        return (0, 0)
    if stranded is None:
        stranded = []
    root = pathlib.Path(_vault_root).resolve()

    def _variants(rel):
        rel = rel.lstrip('/').replace('\\', '/')
        base = rel.rsplit('/', 1)[-1]
        out = set()
        for n in (rel, base):
            out.add(n)
            if n.lower().endswith('.md'):
                out.add(n[:-3])
            else:
                out.add(n + '.md')
        return out

    def _strip_md(rel):
        rel = rel.lstrip('/').replace('\\', '/')
        return rel[:-3] if rel.lower().endswith('.md') else rel

    old = _variants(src)
    new_path = _strip_md(dst)
    new_base = new_path.rsplit('/', 1)[-1]
    pat = re.compile(r'\[\[([^\]\|#]+)((?:#[^\]\|]*)?(?:\|[^\]]*)?)\]\]')
    # ![](embeds) follow too — the preview serves a bare relative src
    # through /vault/file by its EXACT vault path, so that's the match:
    # renaming an embedded chart.png used to leave every note that shows
    # it with a broken image and no message. Scheme'd/rooted srcs aren't
    # Library residents and stand as written.
    # Three src spellings — <angle-bracketed>, %-encoded, plain — mirroring
    # the preview renderer and the graph builder. Change together. The
    # replacement wraps a whitespace-bearing destination in <angle
    # brackets>, the one spelling every parser here accepts for it.
    epat = re.compile(r'!\[([^\]]*)\]\((?:<([^>]+)>|([^)\s]+))\)')
    src_rel = src.lstrip('/').replace('\\', '/')
    dst_rel = dst.lstrip('/').replace('\\', '/')
    dst_written = ('<' + dst_rel + '>') if re.search(r'\s', dst_rel) else dst_rel
    links = files = 0
    for p in root.rglob('*.md'):
        try:
            rel_p = p.relative_to(root).as_posix()
        except ValueError:
            rel_p = str(p)
        lossy = False
        try:
            raw_bytes = p.read_bytes()
        except Exception:
            # It can't be opened, so it can't be ruled out either: an
            # unreadable note may be holding the link we came to move.
            stranded.append(rel_p)
            continue
        try:
            text = raw_bytes.decode('utf-8')
        except UnicodeDecodeError:
            # A .md exported from Word or an old latin-1 archive. Decode
            # the graph builder's way to SEE whether the link is in there
            # — but never write that decoding back: it would swap every
            # undecodable byte for U+FFFD and quietly rewrite the boss's
            # accents. Detected here, reported below, left untouched.
            text = raw_bytes.decode('utf-8', 'replace')
            lossy = True
        hits = [0]

        def _sub(m):
            target = m.group(1).strip()
            if target not in old:
                return m.group(0)
            rep = '[[' + ('/' in target and new_path or new_base) + m.group(2) + ']]'
            if rep == m.group(0):
                # a folder move keeps basenames: [[alpha]] matches but
                # doesn't change, and an unchanged link isn't "followed"
                return rep
            hits[0] += 1
            return rep

        def _esub(m):
            written = m.group(2) or m.group(3)
            if urllib.parse.unquote(written) != src_rel:
                return m.group(0)
            hits[0] += 1
            return '![' + m.group(1) + '](' + dst_written + ')'

        out = epat.sub(_esub, pat.sub(_sub, text))
        # A folder move keeps every basename: [[brief]] matches its old
        # variants but rewrites to the identical text. Don't churn the
        # file's mtime — or the receipt's count — for a no-op.
        if hits[0] and out != text:
            if lossy:
                stranded.append(rel_p)
                continue
            # Re-derive against the FRESHEST bytes, under the shared
            # _vault_write_lock, rather than writing back `out` — which
            # was computed from the `text` read moments ago, outside any
            # lock, above. Two renames whose backlinks both land in this
            # same note (or this note's own autosave via /vault/note)
            # each read that same unlocked snapshot independently; without
            # a fresh re-read INSIDE the lock, whichever writer's
            # p.write_text(out) landed last simply overwrote the file
            # with ITS OWN stale-derived `out`, silently discarding every
            # other writer's already-applied change underneath it — both
            # sides get a 200 and `linksRewritten: 1`, and only one link
            # actually followed the move. Reproduced empirically: 10
            # renames fired at once against one shared note, only 3 of the
            # 10 backlinks survived, with no error surfaced anywhere.
            # A bare write_text was also never crash-safe (#382's family)
            # — folded into the same fix via _vault_write_local's
            # mkstemp+fsync+os.replace, so a reader never observes a
            # half-written file either.
            with _vault_write_lock:
                try:
                    fresh_bytes = p.read_bytes()
                except Exception:
                    stranded.append(rel_p)
                    continue
                try:
                    fresh_text = fresh_bytes.decode('utf-8')
                except UnicodeDecodeError:
                    # Turned lossy since our first look (someone else
                    # rewrote it with different bytes) — same rule as
                    # above: see it, don't touch it.
                    stranded.append(rel_p)
                    continue
                hits[0] = 0
                fresh_out = epat.sub(_esub, pat.sub(_sub, fresh_text))
                if not hits[0] or fresh_out == fresh_text:
                    # A writer we serialized behind already carried our
                    # change along (or the link is simply gone now) —
                    # nothing left for us to do.
                    continue
                try:
                    _vault_write_local(p, fresh_out)
                except Exception:
                    stranded.append(rel_p)
                    continue
            links += hits[0]
            files += 1
    return (links, files)


def _vault_link_trouble(stranded, error=''):
    """The part of a rename receipt that says what did NOT follow.

    Empty when nothing went wrong, so a clean rename's body is unchanged.
    `linksStranded` names the notes still pointing at the old name;
    `linksError` carries a rewrite pass that fell over outright, which the
    caller cannot attribute to any one note."""
    out = {}
    seen = sorted(set(stranded or []))
    if seen:
        out['linksStranded'] = seen[:50]
    if error:
        out['linksError'] = str(error)[:300]
    return out


# ---- Obsidian Local REST API client -----------------------------------------
def _obsidian_request(method: str, upstream_path: str,
                      body: bytes = None, extra_headers: dict = None,
                      content_type: str = 'application/json',
                      timeout: float = 30):
    """Forward a request to the Obsidian Local REST API plugin. Returns
    (status, headers_list, body_bytes). Raises ValueError if not configured.
    Tolerates self-signed HTTPS certs (the plugin's default).

    `timeout` defaults to the 30s every caller used before it existed. Doors
    where the answer is advisory rather than the work pass something short —
    a reachability probe must never take longer than the thing it advises."""
    if not _vault_rest_url:
        raise ValueError('Obsidian REST URL not configured')
    if not _vault_rest_key:
        raise ValueError('Obsidian REST key not configured')
    parsed = urllib.parse.urlparse(_vault_rest_url)
    is_https = parsed.scheme == 'https'
    host = parsed.hostname or '127.0.0.1'
    port = parsed.port or (27124 if is_https else 27123)
    headers = {
        'Authorization': f'Bearer {_vault_rest_key}',
        'Accept': 'application/json',
    }
    if body is not None:
        headers['Content-Type'] = content_type
    if extra_headers:
        headers.update(extra_headers)
    if is_https:
        ctx = ssl._create_unverified_context()  # plugin uses self-signed cert
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, upstream_path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read()
    finally:
        conn.close()


# ---- Can a note land? -------------------------------------------------------
# The office's one answer to that, at module scope because more than one door
# needs it and a second copy is how the first one goes stale. GET /vault/status
# publishes it; the night-shift schedule door reads it to decide whether a
# confirmation is the whole truth.
#
# What a boss set up at 9pm can be down at 1am, so this is never the last word
# — night_runner asks again at the run door, and the write itself owns the
# failures no probe can see. It is the earliest honest word, not the final one.

# One sentence for the save door, and it names the screen the run door names.
# Not the same words as night_runner.vault_refused_sentence: nothing has been
# refused here and the schedule IS saved, so a sentence about a failed write
# would be a different kind of lie. Same door, different moment.
NO_VAULT_AT_SAVE = 'no vault to file into yet — check Connections'


def _vault_readiness(probe_timeout: float = 30):
    """What the office knows right now about whether a note can land.

    `probe_timeout` is for doors where this answer is advisory rather than
    the work: the Obsidian probe is a network call, and a save must not wait
    30s to decorate its own confirmation. `unanswered` reports that the probe
    ran out of time rather than came back negative — a caller adding a
    warning must not add one on the strength of a question nobody answered.
    """
    if _vault_backend == 'fs' and _vault_root:
        try:
            pathlib.Path(_vault_root).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    fs_ok = bool(_vault_root) and pathlib.Path(_vault_root).is_dir()
    rest_ok = False
    rest_detail = ''
    unanswered = False
    if _vault_rest_url and _vault_rest_key:
        try:
            s, _h, _b = _obsidian_request('GET', '/', timeout=probe_timeout)
            rest_ok = (s == 200)
            rest_detail = '' if rest_ok else 'http %d' % s
        except (socket.timeout, TimeoutError) as e:
            # Ran out of time, which is not the same fact as "shut". A
            # refused connection comes back instantly and lands below.
            rest_detail, unanswered = str(e)[:120] or 'timed out', True
        except Exception as e:
            rest_detail = str(e)[:120]
    # Presence, not a probe: naming a bucket is this backend's equivalent of
    # the fs arm's is_dir(), and it is what tells a provisioned fleet
    # container apart from one nobody set up. The honest reasons a named
    # bucket still refuses — no SDK, IAM not ready, wrong prefix — come back
    # from the write itself as a 502 that says so. A real reachability probe
    # here would build the OCI client on a polled endpoint and can hang on
    # IMDS (see _oci_object_client), which is a worse answer than an
    # optimistic one.
    oci_ok = bool(_oci_vault_namespace and _oci_vault_bucket)
    # One row per backend PUT /vault/note can dispatch to. Written as a table
    # because the two-arm boolean this replaces silently answered False for
    # 'oci' — a fleet container's vault worked at the write door and read as
    # "no vault" at every door that asks first: the coworker cards, the tool
    # grant, and (since the night-shift pre-flight) every night shift,
    # cancelled before it started. A missing row is still False, so the suite
    # walks the write handler's arms and requires each one to appear here.
    backend_ready = {'fs': fs_ok, 'rest': rest_ok, 'oci': oci_ok}
    return {
        'configured': backend_ready.get(_vault_backend, False),
        'fsExists': fs_ok,
        'restReachable': rest_ok,
        'restDetail': rest_detail,
        'ociBucket': _oci_vault_bucket if oci_ok else '',
        'unanswered': unanswered,
    }


# ---- Obsidian REST: vault adapter -------------------------------------------
def _rest_list_all() -> list:
    """Walk the vault via the REST API. Returns the same shape as the FS
    listing: [{path, title, mtime, size}, ...]."""
    out = []
    def walk(folder: str):
        s, _, body = _obsidian_request('GET', '/vault/' + urllib.parse.quote(folder))
        if s != 200:
            return
        try:
            data = json.loads(body.decode('utf-8'))
        except Exception:
            return
        for entry in data.get('files', []):
            full = (folder + entry).lstrip('/')
            if entry.endswith('/'):
                # Subfolder; skip Obsidian internals
                if entry.lstrip('/').startswith('.'):
                    continue
                walk(full)
            elif not entry.startswith('.'):
                # Plugin's listing doesn't include mtime/size in the simple list;
                # fetch a stat-like via the file endpoint headers if needed. For
                # speed we just stub them. The graph + browse views still work.
                #
                # Attachments included. An Obsidian vault holds its images and
                # PDFs alongside the notes that embed them, and this walk used
                # to drop every one of them — so a boss on the REST backend saw
                # a Library missing exactly the files Obsidian itself shows.
                out.append(_vault_entry(full, 0, 0))
    walk('')
    out.sort(key=lambda f: f['path'])
    return out


# The one sentence a boss gets when Obsidian ANSWERED and the answer was not a
# result list. Kept beside _rest_search because it is only ever that door's
# voice, and worded to the office's §7 shape — what went wrong, then what to do
# about it.
#
# Deliberately DIGIT-FREE and short. The browser runs this string through
# app/floor.jsx's officeCause (via views/vault.jsx's `snag`) before it reaches
# the toast, and that table owns bare numbers: a sentence carrying "404" is
# rewritten to "the office couldn't find that — it may have been moved or
# renamed" (the wrong subject and the wrong advice), and one carrying "503"
# becomes "the office ran into trouble" about a program that is not the office.
# cleanCause also caps the line at 90 characters including the `obsidian: `
# prefix the door adds, so anything longer is truncated mid-advice.
def _obsidian_search_refusal(status: int, unparseable: bool = False) -> str:
    if unparseable:
        return 'its reply was not a result list — that address may not be its REST API'
    if status in (401, 403):
        return 'it turned down the API key — copy it again from its Local REST API settings'
    if status == 404:
        return 'no search endpoint at that address — its Local REST API plugin may be off'
    return 'it answered with an error instead of results — check it is still running'


# #407: the same sentence-instead-of-a-dump rule for the six NOTE doors, which
# had no classifier at all — they relayed Obsidian's own body verbatim
# (`resp[:300].decode(...)`) into `error`. Measured against a stand-in plugin
# that echoes the request it turned down (a shape real servers ship in debug
# mode): GET, PUT and DELETE /vault/note each handed the boss's own Obsidian
# API key back to the browser, in a toast, inside `Bearer …`. That is a §7 raw
# dump whose payload happens to be a credential.
#
# Same two hard constraints as the search sentences above, for the same
# reason: digit-free, because `officeCause` rewrites bare numbers, and inside
# 90 characters, because `cleanCause` truncates there.
def _obsidian_refusal(status: int) -> str:
    if status in (401, 403):
        return 'it turned down the API key — copy it again from its Local REST API settings'
    if status == 404:
        return 'that note is not there — it may have been renamed or moved'
    if status in (400, 405, 409, 415):
        return 'it would not accept that note — check the name, then try again'
    return 'it answered with an error instead of the note — check it is still running'


def _log_upstream(where: str, status: int, body: bytes) -> None:
    """Keep the diagnostic, move it off the boss's screen.

    Deleting the upstream body would cost a developer the only description of
    what Obsidian actually objected to, so it goes to the server log instead —
    that split is the fix, not the deletion. Scrubbed of the REST key on the
    way, because the body that prompted this helper is one that quoted the
    Authorization header back at us, and a log file is still not a place for
    somebody's credential."""
    try:
        text = body[:300].decode('utf-8', 'replace') if body else ''
        k = (_vault_rest_key or '').strip()
        if len(k) >= 8:
            text = text.replace(k, '<redacted>')
        sys.stderr.write('[vault] %s: obsidian answered %s — %s\n'
                         % (where, status, ' '.join(text.split())))
    except Exception:
        pass    # a log line may never be the reason a request fails


def _rest_search(query: str, limit: int = 10) -> list:
    """Search the vault through Obsidian's Local REST API.

    RAISES on a refusal rather than answering with an empty hit list. This
    used to `return []` on any non-200 and on a body that would not parse,
    and the door feeds that list straight into `_send_json(200, {'hits': …})`
    — so a wrong API key, a switched-off Local REST plugin, or an Obsidian
    that answered 5xx all arrived at the boss as "no results found" for a
    query whose answer is sitting in their vault (#403, measured).

    Three consumers read that lie, and all three are fixed by raising here,
    because all three already handle a refusal correctly and only ever saw a
    200: the Library pane (`vaultSearch` throws on !r.ok), the daytime
    VAULT_SEARCH tool (same client function), and the NIGHT SHIFT, whose
    `_self_call` checks `s != 200` and whose standing instruction is "Don't
    re-write notes that already exist" — `test_a_search_that_failed_is_not_a_
    search_that_found_nothing.py` is the entry that put that check in, and it
    was reading a status this helper never let turn non-200. A shut-out vault
    told the coworker there was no such note; it duly wrote the note again,
    night after night, and the run recorded errors: 0.

    The connection-level failures (Obsidian not running at all) were never
    part of this: `_obsidian_request` raises for those and the door's own
    `except` answers 502. Measured — #401 listed "Obsidian not running" among
    the symptoms and that half of its diagnosis is wrong."""
    qs = urllib.parse.urlencode({'query': query, 'contextLength': 120})
    s, _, body = _obsidian_request('GET', '/search/simple/?' + qs)
    if s != 200:
        raise RuntimeError(_obsidian_search_refusal(s))
    try:
        data = json.loads(body.decode('utf-8'))
    except Exception:
        raise RuntimeError(_obsidian_search_refusal(s, unparseable=True))
    # Valid JSON that is not a result LIST is the same failure one step later:
    # `data[:limit]` on a dict raises TypeError, which the door would have
    # relayed as `obsidian: unhashable type: 'slice'` — a raw dump §7 forbids.
    if not isinstance(data, list):
        raise RuntimeError(_obsidian_search_refusal(s, unparseable=True))
    hits = []
    for r in data[:limit]:
        filename = r.get('filename') or r.get('path') or ''
        matches = r.get('matches', [])
        snippet = matches[0].get('context', '') if matches else ''
        hits.append({
            'path': filename,
            'title': pathlib.PurePosixPath(filename).stem,
            'score': r.get('score', len(matches)),
            'snippet': snippet.replace('\n', ' ').strip(),
        })
    return hits


# ---- Graph extraction (works for both backends) -----------------------------
# ---- Knowledge-graph builder (extracted) ------------------------------------
# The vault concept-graph builders live in kg_builder.py now. init() hands it
# the runtime-mutable config as callables (the vault root can be changed from
# the UI's vault settings, so a snapshot would go stale).
import kg_builder
from kg_builder import _build_graph_fs_cached, _build_graph_rest, _build_graph_oci_cached
kg_builder.init(vault_root=lambda: _vault_root,
                state_dir=lambda: _hq_state_dir,
                memory_dir=lambda: _hq_memory_dir,
                obsidian_request=_obsidian_request,
                oci_client=_oci_object_client,
                oci_namespace=lambda: _oci_vault_namespace,
                oci_bucket=lambda: _oci_vault_bucket,
                oci_prefix=lambda: _oci_vault_prefix)



# ────────────────────────────────────────────────────────────────────────────
# Minimal Chrome DevTools Protocol WebSocket client.
#
# Just enough to drive a fresh tab through navigate + screenshot using only
# stdlib (`socket` + `struct`). Replaces a full `websockets` dependency for
# what's a single short-lived RPC dance per screenshot.
#
# Spec subset:
#   - Client always masks frames (RFC 6455).
#   - Server frames may be unmasked (and usually are for browsers).
#   - Only TEXT (opcode 0x1) frames are handled — CDP uses JSON text frames.
#   - Single-frame messages only (we never see fragmented CDP messages
#     in practice for the tiny payloads we exchange).
# ────────────────────────────────────────────────────────────────────────────
_CDP_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

class _CDPWebSocket:
    def __init__(self, ws_url, timeout=20):
        u = urllib.parse.urlparse(ws_url)
        self.host = u.hostname
        self.port = u.port or (443 if u.scheme == 'wss' else 80)
        self.path = u.path + (('?' + u.query) if u.query else '')
        self.use_tls = (u.scheme == 'wss')
        self.timeout = timeout
        self.sock = None
        self._next_id = 1
        self._lock = threading.Lock()

    def connect(self):
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        if self.use_tls:
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=self.host)
        self.sock = raw
        # Send the upgrade request.
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f'GET {self.path} HTTP/1.1\r\n'
            f'Host: {self.host}:{self.port}\r\n'
            f'Upgrade: websocket\r\n'
            f'Connection: Upgrade\r\n'
            f'Sec-WebSocket-Key: {key}\r\n'
            f'Sec-WebSocket-Version: 13\r\n\r\n'
        )
        self.sock.sendall(req.encode())
        # Read the handshake response.
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError('CDP handshake closed')
            buf += chunk
            if len(buf) > 8192:
                raise RuntimeError('CDP handshake oversized')
        first_line = buf.split(b'\r\n', 1)[0].decode('latin-1', 'replace')
        if '101' not in first_line:
            raise RuntimeError(f'CDP upgrade rejected: {first_line}')
        # Discard any payload bytes after the handshake (shouldn't happen
        # since we haven't sent any RPC yet).
        return self

    def _send_frame(self, payload_bytes):
        """Send a single TEXT frame, masked (per RFC 6455 client rules)."""
        opcode = 0x1                  # text
        first = 0x80 | opcode          # FIN=1, opcode=text
        length = len(payload_bytes)
        mask_key = os.urandom(4)
        if length < 126:
            header = struct.pack('!BB', first, 0x80 | length)
        elif length < 65536:
            header = struct.pack('!BBH', first, 0x80 | 126, length)
        else:
            header = struct.pack('!BBQ', first, 0x80 | 127, length)
        masked = bytearray(payload_bytes)
        for i in range(length):
            masked[i] ^= mask_key[i % 4]
        with self._lock:
            self.sock.sendall(header + mask_key + bytes(masked))

    def _read_exact(self, n):
        buf = b''
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise RuntimeError('CDP socket closed mid-frame')
            buf += chunk
        return buf

    def _recv_frame(self):
        b1, b2 = struct.unpack('!BB', self._read_exact(2))
        # We only handle single-frame TEXT messages (most CDP responses are).
        opcode = b1 & 0x0F
        masked = (b2 & 0x80) != 0
        length = b2 & 0x7F
        if length == 126:
            (length,) = struct.unpack('!H', self._read_exact(2))
        elif length == 127:
            (length,) = struct.unpack('!Q', self._read_exact(8))
        mask_key = self._read_exact(4) if masked else None
        payload = self._read_exact(length)
        if masked:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        if opcode == 0x8:    # close
            raise RuntimeError('CDP server closed connection')
        if opcode in (0x9, 0xA):  # ping/pong — skip
            return self._recv_frame()
        return payload.decode('utf-8', 'replace')

    def call(self, method, params, timeout=None):
        """Send an RPC and wait for the matching response."""
        rid = self._next_id
        self._next_id += 1
        msg = json.dumps({'id': rid, 'method': method, 'params': params})
        self._send_frame(msg.encode('utf-8'))
        deadline = time.time() + (timeout or self.timeout)
        while time.time() < deadline:
            text = self._recv_frame()
            try: ev = json.loads(text)
            except Exception: continue
            if ev.get('id') == rid:
                if 'error' in ev:
                    raise RuntimeError(f'CDP error in {method}: {ev["error"]}')
                return ev
            # Ignore async events (Page.loadEventFired etc.) until our id arrives
        raise TimeoutError(f'CDP {method} timed out after {timeout or self.timeout}s')

    def wait_for_event(self, method, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            text = self._recv_frame()
            try: ev = json.loads(text)
            except Exception: continue
            if ev.get('method') == method:
                return ev
        raise TimeoutError(f'CDP event {method} did not fire within {timeout}s')

    def close(self):
        try:
            # Send close frame (opcode 0x8) — empty payload, masked.
            mask = os.urandom(4)
            self.sock.sendall(struct.pack('!BB', 0x88, 0x80) + mask)
        except Exception:
            pass
        try: self.sock.close()
        except Exception: pass


# A page that could not be fetched, said in one sentence the boss can act on.
#
# The BROWSER_FETCH tool hands `error` to the boss verbatim — its own comment
# says so: "j.error is authored by our own serve.py and already reads as
# English." That was true of every branch except the last one, which formatted
# the raw exception. Measured live (#145): asking a coworker to read a
# mistyped domain put this under the reply, twice,
#
#     ⚠ Couldn't read that page — fetch failed: URLError: <urlopen error
#       [Errno 8] nodename nor servname provided, or not known>
#
# and a refused port and an expired certificate came back as "[Errno 61]" and
# "(_ssl.c:1082)". §6 bans that vocabulary on the floor and §7 asks each
# failure for one honest sentence with a way forward, so the clause is built
# here rather than left to the reader.
#
# Written as lowercase clauses because of where they land: the caller prefixes
# "Couldn't read that page — ", and `barrenPage` in hq-runtime.jsx already
# writes to that same joint. No clause carries an em-dash of its own: the
# caller has already spent it, and two in one sentence reads as two
# thoughts. Deliberately NOT routed through the floor's
# snagCause — that classifier is tuned for brains, and the tool's comment
# records having to take it back out when a site's 401 came back as "that
# brain isn't signed in yet".
_PAGE_FETCH_CAUSES = (
    # DNS. The commonest one, and the only one where the boss's own typo is
    # the likely cause, so it is the only one that asks him to look at what
    # he typed.
    (('nodename nor servname', 'name or service not known', 'getaddrinfo failed',
      'temporary failure in name resolution', 'no address associated'),
     'there is no site at that address; check the spelling of the domain'),
    (('connection refused', 'actively refused'),        # the second is how Windows says it
     'nothing answered at that address, so the site may be down or that port '
     'may not be the right one'),
    (('certificate verify failed', 'certificate has expired', 'ssl:',
      'sslcertverificationerror', 'wrong version number'),
     "that site's security certificate did not check out, so I stopped "
     'rather than trust it'),
    (('timed out', 'timeout'),
     'that page took too long to answer, so I stopped waiting'),
    (('network is unreachable', 'no route to host', 'connection reset',
      'unreachable network', 'unreachable host', 'forcibly closed'),
     'the office could not reach the network to get there; check the '
     'connection and try again'),
)


def _page_fetch_cause(exc) -> str:
    """One lowercase clause for a page that could not be fetched."""
    hay = ('%s %s' % (type(exc).__name__, exc)).lower()
    for needles, sentence in _PAGE_FETCH_CAUSES:
        if any(n in hay for n in needles):
            return sentence
    # Better a vague honest one than a confident wrong one — the same rule
    # SNAG_CAUSES states for its own fallthrough. The raw text is not lost:
    # it rides along as `detail`, for the self-hoster reading the console.
    return 'the office could not reach it'


class Handler(http.server.SimpleHTTPRequestHandler):
    # HTTP/1.0 + Connection: close gives us read-until-close streaming,
    # which is exactly what SSE needs without fighting chunked encoding.
    protocol_version = 'HTTP/1.0'

    # RFC 6455 WebSocket handshake magic GUID — concatenated with the client's
    # Sec-WebSocket-Key and SHA-1'd to form Sec-WebSocket-Accept. Used by the
    # /terminal/pty upgrade handler.
    _WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

    def end_headers(self):
        # Disable caching for local-dev iteration so HTML/JSX edits land on
        # next reload without browser caching tripping us up.
        if _desk.is_desk(self.path):
            return self._desk_headers()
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
        # else: no ACAO at all. The reasoning above — "a browser cannot send
        # cookies with ACAO:'*', so a malicious site can't read this
        # container's cookie-authenticated responses" — is sound for routes
        # that need credentials, and has a hole exactly where they don't. The
        # /fs read routes are deliberately keyless (see the note in
        # _KEY_PROTECTED_PREFIXES) and _cafresohq_allowed_dirs defaulted to
        # $HOME at the time, so ACAO:'*' let ANY page a user visited read any
        # file under their home directory cross-origin. Measured against a
        # local instance WITH an API key configured:
        #   curl -H 'Origin: https://evil.example' '/fs/file?path=$HOME/<decoy>'
        #   → 200, Access-Control-Allow-Origin: *, decoy contents in the body.
        # `## 315.` has since narrowed the default to $HOME/Documents, so the
        # reachable blast radius is that tree rather than all of $HOME — the
        # hole this branch closes is the same one either way.
        # Allowlisted app origins keep credentialed access through the branch
        # above (that is what CAFRESOHQ_ALLOWED_WS_ORIGINS is for in a
        # cross-origin UI/API split); everyone else now gets no ACAO header,
        # which is what makes the browser refuse to hand over the response.
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, PUT, DELETE, OPTIONS')
        self.send_header('Access-Control-Allow-Headers',
                         'Content-Type, Authorization, X-User-Principal, X-Hq-Principal, X-API-Key, '
                         'anthropic-version, x-api-key, X-Vault-Format, X-Brave-Key')
        self.send_header('Access-Control-Max-Age', '86400')
        self.send_header('Vary', 'Origin')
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

    def do_GET(self):
        if _desk.is_desk(self.path):
            return self._desk_route('GET')
        if not self._api_key_ok():
            return self._send_json(401, {'error': 'API key required'})
        # /idle is the signal the fleet's reap-idle uses to stop idle containers
        # (free the A1 pool + pause billing). Report seconds since the last
        # *user-facing* request. Health/idle pings themselves don't count as
        # activity (they'd keep a container "busy" forever).
        if self.path == '/idle':
            import time as _t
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
        if self.path == '/export/artifacts':
            return self._export_artifacts()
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
        # #318: the whole /fs family goes through the same loopback-literal
        # Host gate. #318 believed /terminal/nonce already had one; it did
        # not — it had an ORIGIN check, and `## 320.` above supplies the Host
        # gate that belief assumed was there.
        # These five are keyless by design and _cafresohq_allowed_dirs is
        # their only other boundary; without this a page the tester visits
        # could DNS-rebind onto this port and read every file in the sandbox
        # as same-origin.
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
        if _p0 in ('/', '/hq.html', '/index.html'):
            return self._serve_hq_html()
        if _p0 == '/favicon.ico':
            # Browsers request this path unconditionally, whatever <link
            # rel=icon> declares — without a route it 404'd on every boot
            # (log noise + a console error in devtools).
            return self._serve_cwd_file(os.path.join('assets', 'favicon-32.png'), 'image/png')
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
        return super().do_GET()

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
            # (b) never serve Python source
            # (b)+(c) compare case-insensitively: the string checks below see
            # the path AS REQUESTED, but macOS/APFS (and Windows) open files
            # case-insensitively — measured live, '/serve.PY' answered 200
            # with this file's source and '/HQ-STATE/tls/key.pem' answered 200
            # with the TLS private key while the canonical-case paths 404'd.
            # Casefolding is the conservative direction: on a case-SENSITIVE
            # fs it can only block more (a distinct file differing solely in
            # case — none ships), never expose more.
            folded = resolved.casefold()
            if folded.endswith('.py'):
                return False
            # (c) never serve the state dir (tls/, vault/, memory/, *.json)
            state_root = os.path.realpath(str(_hq_state_dir))
            state_folded = state_root.casefold()
            if folded == state_folded or folded.startswith(state_folded + os.sep):
                return False
            # (d) never serve a hidden file or anything under a hidden
            # directory. `.env` holds the keys its own header says to fill in,
            # and `.git/` is the whole repo — every blocked .py included — one
            # object file at a time. Measured live (port 8971): /.git and
            # /.env.example both answered 200 to a caller with no API key,
            # because the static fallthrough is deliberately key-exempt. No
            # legit UI asset starts with a dot (the canister's .well-known/
            # ships from hq-ui/, not through this server).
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
    # correctly over HTTP with Cache-Control: no-store, and nothing loads it.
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
        with open(full, 'rb') as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header('Content-Type', ctype + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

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
        try:
            with open(os.path.join(os.getcwd(), name), 'rb') as fh:
                data = fh.read()
        except Exception:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try: self.wfile.write(data)
        except Exception: pass

    def _serve_dist_file(self, name, ctype):
        full = os.path.normpath(os.path.join(os.getcwd(), 'dist-ui', name))
        if not os.path.isfile(full):
            return self.send_error(404)
        with open(full, 'rb') as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try: self.wfile.write(data)
        except Exception: pass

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
        if self.path == '/claudecode/configure':
            return self._claudecode_configure()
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
        # #318: the mutation half of the family. These four ARE in
        # _KEY_PROTECTED_PREFIXES, but with no CAFRESOHQ_API_KEY configured
        # that gate degrades to "loopback peers only" — which a rebound page
        # satisfies, since its fetch() originates on the victim's own
        # 127.0.0.1. Same Host gate, same reason.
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
            bool(_oci_vault_namespace and _oci_vault_bucket)
            if _vault_backend == 'oci' else None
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
            'vault_backend':    _vault_backend,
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

    def _claudecode_configure(self):
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        try:
            _drivers.get('claude-code').configure({'binary': body.get('binary')})
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        return self._claudecode_status()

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
                # Anchor a RELATIVE cwd to the workspace, not to wherever
                # serve.py was started (`_workspace_path`, and the same trap
                # #264 closed on /tools/exec). Resolved against the repo, a
                # relative `proj` either misses the allowlist or fails
                # is_dir(), and the loop below falls through leaving `cwd` at
                # the first allowed dir — so the whole task quietly ran in the
                # workspace root instead of the project the boss named.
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
                   'custom': 'CAFRESOHQ_CUSTOM_KEY'}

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
            task['tools'] = list(_cafresohq_allowed_tools)
            task['addDirs'] = list(_cafresohq_allowed_dirs)
            task['computer'] = _computer_for_cli(task['agentName'], task['cwd'])
        try:
            handle = drv.start_task(task)
        except _DriverError as e:
            return self._send_json(e.status, {'error': str(e)})
        # A client that is already gone by the time the subprocess has
        # started (the browser aborted a slow /agent/stream — fetchStreamHead
        # gives up after headMs and retries on ANY network fault, including
        # this one) used to leave `handle` — and the real CLI subprocess
        # behind it, already running with Bash/Edit/Write — with no reader
        # and no reaper: the mid-stream dead-pipe path below only exists
        # AFTER these three lines succeed, so a broken pipe here skipped the
        # `finally: drv.cancel(handle)` entirely and the task ran to
        # completion unsupervised while the retry started a SECOND, fully
        # independent one — the exact same coding task run twice for real,
        # not merely billed twice. See ## 387 in docs/OFFICE_AS_INTERFACE.md.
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
        # Same gap as /agent/stream's _agent_stream, and the same fix: a
        # client already gone (headMs abort, tab closed) by the time the
        # subprocess is up used to skip the finally below entirely — no
        # reader, no reaper, and claude-client.jsx's fetchStreamHead retries
        # this exact failure, so the abandoned CLI process and the retry's
        # fresh one both ran the SAME task for real. ## 387.
        try:
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.send_header('cache-control', 'no-store')
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            drv.cancel(handle)
            return

        # A failed write means the client is GONE (tab closed, Stop pressed).
        # write_sse latches that here so the loop head below can break on the
        # very next event no matter which frame type saw the dead socket.
        # Only the token branch used to honor the False return — tool_call/
        # tool_result/error/usage/done all ignored it, so an elevated run in a
        # tool-heavy phase (/codex/stream renders those as frames between
        # tokens) kept pulling driver events after the disconnect and the
        # subprocess kept editing files with nobody watching; cancel() only
        # ran when the task finished on its own.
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
            asks = [{'id': e['id'], 'tool': e['tool'], 'agent': e['agent'], 'summary': e['summary']}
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
            for ev in _runs.follow(rid, after):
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
            return self._send_json(200, {'ok': True})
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
        v = _vault_readiness(probe_timeout=3)
        warning = '' if (v['configured'] or v['unanswered']) else NO_VAULT_AT_SAVE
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
        """DELETE /missions/scheduled/<id> — the boss's "✕ CANCEL".

        Used to only drop the schedule row: a mission already in flight
        (`_night_running`) kept executing in its background thread for the
        rest of its duration — up to 4 hours — with no schedule left to show
        it, no board entry, nothing. An orphaned job the boss had just
        clicked "cancel" on, invisible everywhere, still spending tokens.
        Reproduced live: cancelled a running mission, watched
        `_night_running` still hold its id with `schedules: []` right after.
        Now also flags it to stop — `run_mission`'s should_abort check picks
        it up within its next 5s sleep slice (night_runner.py), same as an
        explicit stop already does for browser-side research missions.
        """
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
            str(tool or ''), args, body.get('agent') or '', str(body.get('cwd') or '')))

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

        # Optional project cwd — if supplied and valid (within allowed dirs),
        # use it as the base for relative paths and BASH cwd.
        req_cwd = (req.get('cwd') or '').strip()
        tool_cwd = _cafresohq_allowed_dirs[0] if _cafresohq_allowed_dirs else os.getcwd()
        if req_cwd:
            try:
                # _workspace_path, not a bare Path: a RELATIVE cwd must anchor
                # to the workspace root, the same anchor _resolve_arg and every
                # /fs route already use. Resolving it against the server
                # process's own cwd made one string mean two directories again
                # — the exact split _workspace_path was written to close, in
                # the one door that reads `cwd`. Measured with
                # CAFRESOHQ_ALLOWED_DIRS=<workspace> and serve.py started from
                # the repo: FILE_WRITE arg='marker.txt' cwd='docs' resolved
                # 'docs' to <repo>/docs, which is outside the allowlist, so the
                # loop below matched nothing, tool_cwd silently stayed at the
                # workspace ROOT, and the file landed in <workspace>/marker.txt
                # — not in the project folder the caller named, with a 200 and
                # a result line pointing somewhere nobody asked for. Same for
                # DIR_LIST/FILE_READ: they read the wrong directory and answer
                # confidently. Absolute cwds are unaffected (pathlib discards
                # the anchor), and local mode with no explicit allowlist keeps
                # its old server-cwd behaviour because _workspace_path skips
                # anchoring there.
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

        # Some tools fail WITHOUT raising: a missing file or a path that
        # isn't a directory are ordinary answers to an ordinary question, so
        # they come back 200 with the explanation as the result. The
        # coworker needs that text to recover — but every surface that
        # renders the event was reading "there is a result" as "it worked",
        # and captioning a failed DIR_LIST "📁 Opened ./site" directly above
        # its own "Not a directory: ./site". Watched live 2026-08-13. The
        # flag below is how the office tells the difference; `ok` stays True
        # so the text still reaches the model.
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
        """(version, problem, detail) for one agent CLI.

        This was `_agent_version`, and it was `stdout or stderr` with the
        return code never read — the same predicate drivers/base.probe_cli
        was corrected for, one import away, missed because it lives outside
        drivers/. A CLI that ran and CRASHED had its crash recorded as its
        version. Measured against a shim that exits 1 the way a real Codex
        whose vendored binary is gone does, both doors of ONE booted office:

            GET /agent/drivers?probe=1 → version '', probeError 'will not
                                         start', probeDetail the ENOENT line
            GET /agents                → version 'Error: spawn …/codex ENOE'

        Same program, same second, opposite verdicts — and /agents is the
        door the roster sync and the model picker read. So it now calls the
        one probe, and hands on what that probe found: a problem is not a
        version, and the office says which it saw.
        """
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
        if proc is None or proc.poll() is not None:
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

    # ──────────────────────────────────────────────────────────────────────
    # Browser shim — gives agents a way to fetch URLs and grab screenshots.
    #
    # /browser/fetch?url=...        Pure-stdlib HTTP GET + readable text
    #                               extraction. Always available; works for
    #                               any agent regardless of whether a
    #                               browser is running. Suitable for "read
    #                               this article" or "scrape this docs page"
    #                               jobs that don't need JS.
    #
    # /browser/screenshot?url=...   Talks to a Chromium-based browser via
    #                               the Chrome DevTools Protocol (CDP). The
    #                               user must have launched Brave/Chrome
    #                               with --remote-debugging-port=9222 OR
    #                               CAFRESOHQ_BROWSER_CDP_URL must be set.
    #                               Returns base64 PNG inside JSON. If no
    #                               CDP target is reachable we return 503
    #                               with a clear "how to enable" hint
    #                               instead of crashing — the rest of the
    #                               app keeps working.
    #
    # /browser/status               One-shot probe — tells the UI whether
    #                               screenshots are available so we can
    #                               surface the right hint.
    # ──────────────────────────────────────────────────────────────────────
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

    def _browser_status(self):
        cdp_ok, cdp_info = self._browser_cdp_probe()
        return self._send_json(200, {
            'fetchAvailable': True,            # always works (urllib)
            'screenshotAvailable': cdp_ok,
            'cdp': cdp_info,
            'cdpHint': (
                'Launch Brave/Chrome with --remote-debugging-port=9222, or '
                'set CAFRESOHQ_BROWSER_CDP_URL=http://host:port to enable '
                'screenshots and JS-rendered fetch.'
            ),
        })

    def _browser_cdp_probe(self):
        """Find a CDP endpoint. Tries CAFRESOHQ_BROWSER_CDP_URL first,
        then localhost:9222 (Brave/Chrome default). Returns (ok, info)."""
        candidates = []
        env_url = os.environ.get('CAFRESOHQ_BROWSER_CDP_URL', '').strip()
        if env_url:
            candidates.append(env_url.rstrip('/'))
        candidates.append('http://127.0.0.1:9222')
        for base in candidates:
            try:
                u = urllib.parse.urlparse(base)
                conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=2)
                conn.request('GET', '/json/version')
                resp = conn.getresponse()
                if resp.status == 200:
                    info = json.loads(resp.read().decode('utf-8', 'replace'))
                    conn.close()
                    return True, {'base': base, 'browser': info.get('Browser', '?')}
                conn.close()
            except Exception:
                continue
        return False, {'base': None, 'browser': None}

    def _browser_fetch(self):
        """GET /browser/fetch?url=...&max_chars=N
        Returns { url, status, title, text, length } where text is the
        page's readable content with HTML stripped + whitespace normalised.
        No JS execution — for that, use /browser/screenshot which goes
        through CDP. Hard cap on size (default 50KB) so a giant page
        doesn't blow up the agent's context."""
        qs = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(qs)
        url = (params.get('url') or [''])[0].strip()
        try:
            max_chars = int((params.get('max_chars') or ['50000'])[0])
        except ValueError:
            max_chars = 50000
        max_chars = max(500, min(max_chars, 200000))
        if not url:
            return self._send_json(400, {'error': 'url query parameter required'})
        if not (url.startswith('http://') or url.startswith('https://')):
            return self._send_json(400, {'error': 'url must start with http:// or https://'})
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': 'CafresoHQ/1.0 (+browser-shim)',
                'Accept': 'text/html,application/xhtml+xml,*/*;q=0.8',
                'Accept-Language': 'en-US,en;q=0.9',
            })
            with urllib.request.urlopen(req, timeout=20) as r:
                status = r.status
                ctype = r.headers.get('Content-Type', '')
                # Read up to 2MB raw before processing
                raw = r.read(2 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            return self._send_json(200, {
                'url': url, 'status': e.code,
                'error': f'HTTP {e.code}: {e.reason}',
                'text': '', 'title': '', 'length': 0,
            })
        except Exception as e:
            # `error` is read aloud to the boss; `detail` is for whoever is
            # debugging a self-hosted install — the same split the clone
            # failure in views/projects.jsx settled on.
            return self._send_json(502, {
                'error': _page_fetch_cause(e),
                'detail': f'{type(e).__name__}: {e}'[:300],
            })
        # Decode (best-effort)
        encoding = 'utf-8'
        if 'charset=' in ctype.lower():
            try: encoding = ctype.split('charset=', 1)[1].split(';')[0].strip() or 'utf-8'
            except Exception: pass
        try: html = raw.decode(encoding, errors='replace')
        except Exception: html = raw.decode('utf-8', errors='replace')
        # Title
        m_title = re.search(r'<title[^>]*>([^<]*)</title>', html, re.IGNORECASE)
        title = (m_title.group(1).strip() if m_title else '')[:200]
        # Strip scripts, styles, noscript, then tags. Cheap but effective.
        cleaned = re.sub(r'<script[\s\S]*?</script>', ' ', html, flags=re.IGNORECASE)
        cleaned = re.sub(r'<style[\s\S]*?</style>', ' ', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'<noscript[\s\S]*?</noscript>', ' ', cleaned, flags=re.IGNORECASE)
        # Preserve paragraph breaks before stripping tags
        cleaned = re.sub(r'</(p|div|h[1-6]|li|br|tr)>', '\n', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'<br\s*/?>', '\n', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'<[^>]+>', ' ', cleaned)
        # Collapse whitespace; keep blank lines
        cleaned = re.sub(r'[ \t]+', ' ', cleaned)
        cleaned = re.sub(r'\n[ \t]*\n+', '\n\n', cleaned)
        # HTML entity decode
        try:
            import html as _htmlmod
            cleaned = _htmlmod.unescape(cleaned)
        except Exception:
            pass
        cleaned = cleaned.strip()
        truncated = len(cleaned) > max_chars
        if truncated:
            cleaned = cleaned[:max_chars] + f'\n\n[…truncated, {len(cleaned) - max_chars} more chars]'
        return self._send_json(200, {
            'url': url, 'status': status, 'title': title,
            'text': cleaned, 'length': len(cleaned), 'truncated': truncated,
        })

    def _browser_screenshot(self):
        """GET /browser/screenshot?url=...&width=1280&height=800&fullPage=0
        Drives a Chromium-based browser via CDP to navigate + screenshot.
        Returns { url, width, height, png } where png is a data: URL.
        Requires a running browser with --remote-debugging-port=9222
        (or CAFRESOHQ_BROWSER_CDP_URL pointing at one).

        We use the lightweight HTTP+WS subset of CDP via stdlib only:
          1. GET /json/version  → discover webSocketDebuggerUrl
          2. PUT /json/new       → create a fresh tab (so we don't
                                   stomp on the user's actual browsing)
          3. WS dance: Page.navigate → Page.captureScreenshot
          4. DELETE /json/close/<id> → tidy up
        """
        cdp_ok, cdp_info = self._browser_cdp_probe()
        if not cdp_ok:
            return self._send_json(503, {
                'error': 'No CDP-enabled browser detected.',
                'hint': (
                    'Launch Brave or Chrome with --remote-debugging-port=9222 '
                    '(or set CAFRESOHQ_BROWSER_CDP_URL to a different host:port).'
                ),
            })
        qs = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(qs)
        url = (params.get('url') or [''])[0].strip()
        width = int((params.get('width') or ['1280'])[0])
        height = int((params.get('height') or ['800'])[0])
        full_page = (params.get('fullPage') or ['0'])[0] in ('1', 'true', 'yes')
        if not url:
            return self._send_json(400, {'error': 'url query parameter required'})
        try:
            png_b64 = self._cdp_screenshot(cdp_info['base'], url, width, height, full_page)
        except Exception as e:
            return self._send_json(502, {'error': f'screenshot failed: {type(e).__name__}: {e}'})
        return self._send_json(200, {
            'url': url, 'width': width, 'height': height,
            'png': 'data:image/png;base64,' + png_b64,
        })

    def _cdp_screenshot(self, base, url, width, height, full_page):
        """Open a fresh tab via CDP, navigate, screenshot, close tab.
        Pure stdlib WebSocket — small enough to do by hand for one
        request/response per CDP method. Cap timeout per step."""
        # 1. Open a new tab.
        u = urllib.parse.urlparse(base)
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=10)
        conn.request('PUT', '/json/new?about:blank')
        resp = conn.getresponse()
        if resp.status not in (200, 201):
            raise RuntimeError(f'/json/new returned {resp.status}')
        tab = json.loads(resp.read().decode('utf-8', 'replace'))
        conn.close()
        ws_url = tab['webSocketDebuggerUrl']
        tab_id = tab['id']
        try:
            # 2. WS dance.
            ws = _CDPWebSocket(ws_url, timeout=20)
            ws.connect()
            # Set viewport
            ws.call('Emulation.setDeviceMetricsOverride',
                    {'width': width, 'height': height, 'deviceScaleFactor': 1, 'mobile': False})
            ws.call('Page.enable', {})
            ws.call('Page.navigate', {'url': url})
            # Wait for load (up to 12s) — poll lifecycle events.
            ws.wait_for_event('Page.loadEventFired', timeout=12)
            # Tiny grace period for late-rendering JS.
            time.sleep(0.6)
            cap = ws.call('Page.captureScreenshot',
                          {'format': 'png', 'captureBeyondViewport': bool(full_page)})
            ws.close()
            return cap['result']['data']
        finally:
            # 3. Close tab.
            try:
                conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=5)
                conn.request('GET', f'/json/close/{tab_id}')
                conn.getresponse().read()
                conn.close()
            except Exception:
                pass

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

    # ---- Project Terminal (extracted to pty_server.py) -------------------
    # Plain-function bindings: each receives this Handler instance as `self`
    # and keeps using its helpers (_send_json, _app_origins, CLI resolvers).
    _terminal_spawn  = pty_server._terminal_spawn
    _terminal_nonce  = pty_server._terminal_nonce
    _terminal_pty_ws = pty_server._terminal_pty_ws
    _terminal_status = pty_server._terminal_status
    _terminal_kill   = pty_server._terminal_kill
    _terminal_stream = pty_server._terminal_stream

    def _export_artifacts(self):
        """Export generated workspace artifacts and the vault as a ZIP."""
        import io
        import zipfile
        import pathlib
        
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            # Add Vault
            if _vault_root:
                vr = pathlib.Path(_vault_root).resolve()
                if vr.is_dir():
                    for f in vr.rglob('*'):
                        if f.is_file() and not any(part.startswith('.') for part in f.relative_to(vr).parts):
                            zf.write(f, arcname=f'vault/{f.relative_to(vr)}')
                            
            # Add Projects (workspace path)
            pr = pathlib.Path(_workspace_path('')).resolve()
            if pr.is_dir():
                for f in pr.rglob('*'):
                    if f.is_file() and not any(part.startswith('.') for part in f.relative_to(pr).parts):
                        zf.write(f, arcname=f'projects/{f.relative_to(pr)}')

        buf.seek(0)
        self.send_response(200)
        self.send_header('Content-Type', 'application/zip')
        self.send_header('Content-Disposition', 'attachment; filename="cafreso_workspace_export.zip"')
        self.send_header('Content-Length', str(len(buf.getvalue())))
        self.end_headers()
        self.wfile.write(buf.getvalue())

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
        """Browser origins permitted to open the terminal WebSocket and fetch the
        PTY nonce: the production gateway, localhost dev, plus any canister
        origins configured via CAFRESOHQ_ALLOWED_WS_ORIGINS (cross-origin
        frontend/backend split).

        The Host header is client-supplied and is NOT trusted to name an allowed
        origin. Echoing it back would defeat this allowlist via DNS rebinding: an
        attacker-controlled name resolving to 127.0.0.1 arrives with
        Host: evil.example.com, which would then authorise itself for the PTY
        nonce and the terminal WebSocket — i.e. RCE from a visited web page.
        Host is only honoured when it names a loopback literal (which no rebinding
        attack can forge, since the browser sends the attacker's own hostname) or
        a host explicitly configured via CAFRESOHQ_ALLOWED_WS_ORIGINS.

        NOTE — this function is NOT a request gate, and the paragraph above
        describes only how it builds its set. It answers "which browser Origins
        may this response be shared with", nothing more. Every caller so far has
        either compared an Origin header against it or picked an
        Access-Control-Allow-Origin from it, and both of those are no-ops when
        the request carries no Origin at all — which is exactly what a
        DNS-rebound page sends, because it is same-origin with this server. The
        careful rebinding reasoning above therefore protects nothing on its own;
        it only stops the set from being poisoned. The gate that actually
        refuses a rebound request is _rebind_host_gate below, and a route that
        wants rebinding protection must call THAT. Ledger `## 320.`."""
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
        """The DNS-rebinding gate _app_origins describes, applied to a route
        rather than to an Origin header. True iff the client-supplied Host
        names something a rebinding attack cannot produce.

        #318: /terminal/nonce consulted _app_origins and refused
        `Host: evil.example`; the /fs routes four lines below it in the same
        dispatch table consulted nothing, so the same forged Host got 200 and
        a body. Withholding Access-Control-Allow-Origin (ledger `## 294.`)
        does not help there, because under rebinding the attacker's page IS
        same-origin with this server and needs no ACAO to read the response.

        A Host is trusted when it is:
          * absent (HTTP/1.0 clients, curl --http1.0) — no browser omits it;
          * a loopback literal (_LOOPBACK_HOSTS);
          * ANY bare IP literal. A rebinding attack always arrives carrying
            the attacker's own *hostname*, because that is what the victim's
            browser has in the address bar; it can point that name at any
            address it likes but it cannot make the browser send a literal.
            So this keeps the LAN/mobile path (`http://10.0.0.131:8787/`)
            working without reopening the hole;
          * the HOSTNAME of an origin already in _app_origins() — the
            production gateway, the canister shells, and anything an operator
            listed in CAFRESOHQ_ALLOWED_WS_ORIGINS. Matched on hostname and
            not on `scheme://host`, because a Host header carries no scheme:
            behind the Caddy gateway the browser speaks
            https://hq.cafreso.com but the proxied hop into this process is
            plaintext, so a `scheme://host` comparison synthesises
            `http://hq.cafreso.com`, finds it absent from an allowlist that
            lists the https form, and 403s the production terminal. Dropping
            the scheme costs nothing: a rebinding attack's problem is that it
            cannot make the browser send SOMEONE ELSE'S hostname, and that is
            just as true over http as over https.
        Anything else gets 403 and no body."""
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
        # Match on scheme://host first, then fall back to the hostname alone.
        # The scheme-qualified form is the precise one and is what
        # X-Forwarded-Proto exists to make correct behind a TLS-terminating
        # proxy. The hostname fallback is what actually keeps the production
        # gateway working: Caddy speaks plaintext on the proxied hop, a Host
        # header carries no scheme to begin with, and a configured canister
        # origin reaches us the same way. Dropping the scheme costs nothing
        # here for the reason given above — an attacker cannot make the
        # browser send someone else's hostname over http any more than over
        # https — and requiring it 403'd three legitimate callers, measured.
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
        """Guard for every state-changing request (POST/PUT/DELETE) to a
        key-protected prefix. Returns True when the request may proceed;
        otherwise answers 403 and returns False.

        `## 294.` withheld Access-Control-Allow-Origin from these routes so a
        stranger's tab could not READ the reply. That was never a defence
        against a stranger's tab making the CALL. A cross-origin fetch with a
        simple content-type is not preflighted at all: the browser sends the
        request, runs the handler, and only then discards the response the
        page is not allowed to see. The write already happened.

        Measured against a default `python3 serve.py` — no CAFRESOHQ_API_KEY,
        no CAFRESOHQ_ALLOWED_DIRS, exactly what a beta tester runs — from a
        page whose only relationship to the office is that the tester had the
        tab open:
            POST /tools/exec  Origin: https://evil.example
                              Content-Type: text/plain
                              {"tool":"FILE_WRITE","arg":"/tmp/PWNED",…}
            → 200, and /tmp/PWNED existed afterwards.
        Not inside the allowlist — /tmp is nowhere near ~/Documents — because
        _validate_path skips the whitelist entirely in local mode with no
        explicit CAFRESOHQ_ALLOWED_DIRS. Arbitrary file write anywhere the
        tester can write, which is ~/.zshrc, which is a shell, from a web
        page. `/projects/clone` likewise ran a real `git clone` into
        ~/Documents on the same forged Origin.

        The key gate does not stop it: with no key configured _api_key_ok
        degrades to "loopback callers only", and the attacking page's fetch()
        leaves the victim's own 127.0.0.1. That is the same mistake as
        `## 315.` and `#320` — loopback, and an absent Origin, are properties
        the real app has and a hostile page has too.

        Two conditions, because there are two attacks and each one is blind
        to the other:
          * _host_gate_ok() — DNS rebinding, where the attacker's name
            resolves to 127.0.0.1 and the page is genuinely same-origin with
            this server. It sends whatever Origin it likes, or none, and an
            Origin check waves it through; what it CANNOT forge is a Host of
            a loopback literal or a bare IP.
          * the Origin allowlist — plain cross-origin CSRF, where Host is a
            perfectly honest `127.0.0.1:8787` and sails past the host gate.
            Here the browser is compelled to attach the attacker's real
            Origin, and that is what gives it away.

        An ABSENT Origin is allowed, and that is not the `#320` mistake
        repeated: absence is only reached after _host_gate_ok has already
        established the Host is loopback-or-literal, and no browser omits
        Origin on a cross-origin POST. What omits it is curl, the night
        runner's self-calls, and a same-origin XHR — none of which a hostile
        page can be. The legitimate callers all survive: same-origin fetch
        from http://localhost:8787 sends that Origin (allowlisted); the
        LAN/mobile banner URL is accepted by the same-origin clause below;
        the production gateway and the canister shells are in the base set;
        operators extend it with CAFRESOHQ_ALLOWED_WS_ORIGINS.

        That same-origin clause is load-bearing and is not a loophole.
        _app_origins only ever self-adds a Host that is a LOOPBACK name, so
        the phone on the LAN opening `http://10.0.0.131:8787/` — the URL the
        startup banner prints — sends Origin and Host both naming
        10.0.0.131 and is in nobody's allowlist. Refusing it would lock out
        a legitimate caller, which is a wrong gate, not a strict one. It is
        safe to accept precisely because _host_gate_ok ran first: an Origin
        that equals this request's own Host is only reachable when that Host
        is a loopback literal or a bare IP, and a rebinding page cannot
        produce either — its Host is the attacker's hostname, and it was
        already turned away one branch up.

        Derived from _KEY_PROTECTED_PREFIXES rather than hand-listed, for the
        reason spelled out over _HOST_DATA_PREFIXES: a route dangerous enough
        to want a key is dangerous enough that a stranger must not be able to
        fire it, and the hand-maintained list is the thing that drifts.

        `#331`: key-protected is a subset of what belongs here, not the whole
        of it. _KEY_PROTECTED_PREFIXES covers every dangerous route do_POST
        names EXPLICITLY, and misses the one arm of do_POST that names
        nothing: the ROUTES fall-through. A path matching no `if` above lands
        on self._route() and is proxied verbatim to the local model server,
        and `/lmstudio/` and `/ollama/` are keyless BY DESIGN — the UI's own
        model-picker fetches (listLMStudioModels / listOllamaModels in
        claude-client.jsx) send no X-API-Key, so key-protecting them would
        401 the office against itself the moment an operator set a key.

        Measured against a default `python3 serve.py` with a local model
        server behind /lmstudio/, from a page whose only relationship to the
        office is that the tester had the tab open:
            POST /lmstudio/chat/completions  Origin: https://evil.example
                                             Content-Type: text/plain
            → 200, the prompt reached the model, and the reply came back
              carrying Access-Control-Allow-Origin: * — so the page read it.
        `/tools/exec` with the identical request shape answered 403. Same
        server, same request, four lines apart in do_POST: the gate was never
        about how dangerous the route is, only about which list it was on.
        Whoever runs a local model has a machine that will answer any prompt
        a stranger's tab cares to put to it, on the office's hardware, with
        whatever the office's system prompt and loaded context contain.

        So the gate takes the union, and takes ROUTES by iterating the table
        rather than re-typing its keys: a third passthrough added there is
        covered on the day it is added, which is the entire point of not
        hand-listing."""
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


    # ---- Export / generate endpoints (extracted to exporters.py) ---------
    # Plain-function bindings — each receives this Handler as `self`.
    #
    # `_read_json_body` was missing from this list entirely. It is not a
    # route — no serve.py dispatch table sends a request to it directly —
    # it is exporters.py's own shared helper, called via `self._read_json_body()`
    # from all five functions below. Composing a class from free functions by
    # individually naming each one (rather than real inheritance) means a
    # helper the module calls on itself has to be wired on just as explicitly
    # as a route does, and this one never was. Every one of these five tools
    # crashed the request thread with a raw `AttributeError` the instant a
    # coworker actually tried to use it — confirmed live: `curl -X POST
    # .../export/pptx` returned nothing at all (curl error 52, empty reply),
    # and the server log showed the handler dying mid-request. None of the
    # five had ever been exercised before this was found.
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
            return self._send_json(404, {'error': 'unknown approval id'})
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
                return self._send_json(404, {'error': 'unknown approval id'})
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
                # "nothing saved yet" is a NORMAL state, not an error. A first
                # run has no receipts, pins, workflows, projects or meetings,
                # so a 404 here painted six red lines into the console on every
                # single load — which is exactly how a real error gets missed
                # (it hid these from me until I went looking).
                #
                # The client already treats a missing body as "use the
                # default" (`r.ok ? r.json() : null` then `if (data == null)
                # return` in useFileStored), so 200 + null is byte-for-byte the
                # same behaviour with no false alarm. The server-side
                # consumers — the night runner's activity append and its
                # memory read (#142) — likewise guard against a non-list body.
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
                # Write atomically. A bare write_bytes truncates the file first,
                # so a crash, container kill or full disk mid-write leaves
                # invalid JSON on disk; the next GET then fails the client's
                # shape check and the whole collection silently resets to seed
                # data. tmp + fsync + os.replace makes the swap all-or-nothing,
                # matching _night_save above.
                #
                # The tmp name must be unique PER WRITE, not per file. This is
                # a ThreadingMixIn server and every tab, office and the night
                # runner PUT the same names, so two concurrent PUTs used to
                # share one '<name>.json.tmp': each open('wb') truncated the
                # other's half-written bytes, and whichever os.replace ran
                # second raised FileNotFoundError — measured 129 spurious 500s
                # out of 240 concurrent PUTs, each one a save the client was
                # told failed (or worse, a truncated sibling installed as the
                # state file). mkstemp gives every writer its own tmp; the
                # replace stays all-or-nothing and last-writer-wins.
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

    def _vault(self, method):
        global _vault_root, _vault_backend, _vault_rest_url, _vault_rest_key
        url = urllib.parse.urlparse(self.path)
        path = url.path
        qs = urllib.parse.parse_qs(url.query)

        # ---------- Status ----------
        if path == '/vault/status' and method == 'GET':
            v = _vault_readiness()
            return self._send_json(200, {
                'configured': v['configured'],
                'backend': _vault_backend,
                'root': _vault_root,
                'defaultRoot': str(_default_vault_root),
                'restUrl': _vault_rest_url,
                'restKey': '••••' if _vault_rest_key else '',
                'fsExists': v['fsExists'],
                'restReachable': v['restReachable'],
                'restDetail': v['restDetail'],
                'ociBucket': v['ociBucket'],
                # Legacy field for older clients.
                'exists': v['configured'],
            })

        # ---------- Discover local vaults ----------
        if path == '/vault/discover' and method == 'GET':
            return self._send_json(200, {
                'defaultRoot': str(_default_vault_root),
                'vaults': _discover_obsidian_vaults(),
            })

        # ---------- Opaque-blob vault (zero-knowledge / vetKeys) ----------
        # Stores client-encrypted ciphertext blobs identified by hex IDs.
        # The container has zero visibility into contents — it's an
        # untrusted blob store from the client's perspective. Used by the
        # SvelteKit /vault route with vetKeys-derived AES-GCM encryption.
        #
        #   PUT    /vault/blob/<id>   body=<base64 ciphertext>
        #   GET    /vault/blob/<id>   → base64 ciphertext (text/plain)
        #   DELETE /vault/blob/<id>
        #
        # IDs are accepted if they match [a-f0-9]{16,64} OR the literal
        # 'index' alias. No directory hierarchy — flat blob namespace.
        if path.startswith('/vault/blob/'):
            blob_id = path[len('/vault/blob/'):]
            # Strict ID validation: hex chars only (max 64 = SHA-256 length).
            # Rejects any path traversal, slashes, or shell metacharacters.
            if not re.match(r'^[A-Za-z0-9_-]{1,64}$', blob_id):
                return self._send_json(400, {'error': 'invalid blob id'})

            # OCI backend: blobs live under <user-prefix>/blobs/<id>.bin
            if _vault_backend == 'oci':
                if not (_oci_vault_namespace and _oci_vault_bucket):
                    return self._send_json(503, {'error': 'OCI vault not configured'})
                cli = _oci_object_client()
                key = _oci_obj_key('blobs/' + blob_id + '.bin')
                if method == 'PUT':
                    length = int(self.headers.get('content-length', 0) or 0)
                    if length == 0:
                        return self._send_json(400, {'error': 'empty blob'})
                    if length > 300 * 1024 * 1024:  # 300 MB cap per blob
                        return self._send_json(413, {'error': 'blob too large (max 300 MB)'})
                    body = self.rfile.read(length)
                    try:
                        cli.put_object(_oci_vault_namespace, _oci_vault_bucket, key, body,
                                       content_type='application/octet-stream')
                    except Exception as e:
                        return self._send_json(502, {'error': f'oci put: {e}'})
                    return self._send_json(200, {'id': blob_id, 'size': len(body)})
                if method == 'GET':
                    try:
                        resp = cli.get_object(_oci_vault_namespace, _oci_vault_bucket, key)
                        body = resp.data.content
                    except Exception as e:
                        err = str(e)
                        if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                            return self._send_json(404, {'error': 'not found'})
                        return self._send_json(502, {'error': f'oci get: {e}'})
                    self.send_response(200)
                    self.send_header('content-type', 'application/octet-stream')
                    self.send_header('content-length', str(len(body)))
                    self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                    return
                if method == 'DELETE':
                    try:
                        cli.delete_object(_oci_vault_namespace, _oci_vault_bucket, key)
                    except Exception as e:
                        err = str(e)
                        if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                            return self._send_json(404, {'error': 'not found'})
                        return self._send_json(502, {'error': f'oci delete: {e}'})
                    return self._send_json(200, {'id': blob_id, 'deleted': True})
                return self._send_json(405, {'error': 'method not allowed'})

            # FS backend: blobs live under <vault_root>/.blobs/<id>.bin
            if _vault_root:
                root = pathlib.Path(_vault_root).resolve()
                blob_dir = root / '.blobs'
                try: blob_dir.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    return self._send_json(500, {'error': f'cannot create blob dir: {e}'})
                blob_path = blob_dir / (blob_id + '.bin')
                # Defense in depth: confirm the resolved path is still under the dir.
                try:
                    blob_path.resolve().relative_to(blob_dir.resolve())
                except ValueError:
                    return self._send_json(400, {'error': 'invalid blob path'})

                if method == 'PUT':
                    length = int(self.headers.get('content-length', 0) or 0)
                    if length == 0:
                        return self._send_json(400, {'error': 'empty blob'})
                    if length > 25 * 1024 * 1024:
                        return self._send_json(413, {'error': 'blob too large (max 25 MB)'})
                    body = self.rfile.read(length)
                    try:
                        blob_path.write_bytes(body)
                    except OSError as e:
                        return self._send_json(500, {'error': str(e)})
                    return self._send_json(200, {'id': blob_id, 'size': len(body)})
                if method == 'GET':
                    if not blob_path.exists():
                        return self._send_json(404, {'error': 'not found'})
                    try:
                        body = blob_path.read_bytes()
                    except OSError as e:
                        return self._send_json(500, {'error': str(e)})
                    self.send_response(200)
                    self.send_header('content-type', 'application/octet-stream')
                    self.send_header('content-length', str(len(body)))
                    self.end_headers()
                    try: self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                    return
                if method == 'DELETE':
                    if not blob_path.exists():
                        return self._send_json(404, {'error': 'not found'})
                    try: blob_path.unlink()
                    except OSError as e:
                        return self._send_json(500, {'error': str(e)})
                    return self._send_json(200, {'id': blob_id, 'deleted': True})
                return self._send_json(405, {'error': 'method not allowed'})

            return self._send_json(503, {'error': 'no vault backend configured'})

        # ---------- Configure ----------
        if path == '/vault/configure' and method == 'POST':
            length = int(self.headers.get('content-length', 0) or 0)
            try:
                body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            except json.JSONDecodeError:
                return self._send_json(400, {'error': 'bad json'})
            # Update only what was sent so partial PATCH-style works.
            if 'root' in body:
                root = _clean_vault_root(body.get('root'))
                if root:
                    try:
                        root = str(pathlib.Path(root).resolve())
                    except OSError as e:
                        return self._send_json(400, {'error': f'invalid directory path: {e}'})
                if root and pathlib.Path(root) == _default_vault_root.resolve():
                    try:
                        pathlib.Path(root).mkdir(parents=True, exist_ok=True)
                    except OSError as e:
                        return self._send_json(500, {'error': f'could not create default vault: {e}'})
                if root and not pathlib.Path(root).is_dir():
                    return self._send_json(400, {'error': f'not a directory: {root}'})
                _vault_root = root
            if 'backend' in body:
                bk = (body.get('backend') or 'fs').strip()
                if bk not in _VAULT_BACKENDS:
                    return self._send_json(400, {'error': f'bad backend: {bk}'})
                # 'oci' is provisioned, not typed: the bucket and namespace
                # arrive as env on a fleet container and there is no field
                # here that could invent them. Accepting it anyway would let
                # a laptop office select a backend it can never write to —
                # so the door only opens for an office that has the config,
                # and says where the config lives when it doesn't. Without
                # this arm a fleet boss who pressed LOCAL DIRECTORY once had
                # no way back short of restarting the container.
                if bk == 'oci' and not (_oci_vault_namespace and _oci_vault_bucket):
                    return self._send_json(400, {'error':
                        'this office has no fleet storage — OCI_VAULT_NAMESPACE '
                        'and OCI_VAULT_BUCKET are set when the office is '
                        'set up, not from this screen'})
                _vault_backend = bk
            if 'restUrl' in body:
                _vault_rest_url = (body.get('restUrl') or '').strip()
            if 'restKey' in body and body['restKey']:  # ignore empty string (preserves existing)
                _vault_rest_key = body['restKey'].strip()
            warning = _library_save()
            return self._send_json(200, {
                **({'warning': warning} if warning else {}),
                'backend': _vault_backend,
                'root': _vault_root,
                'defaultRoot': str(_default_vault_root),
                'restUrl': _vault_rest_url,
                'restKey': '••••' if _vault_rest_key else '',
            })

        # Routes from here require a configured backend. One arm per backend
        # PUT /vault/note can dispatch to — the `else` this replaces asked
        # every non-rest backend for a `_vault_root`, which is the wrong
        # question on oci: a fully provisioned fleet office would have been
        # turned away over a local folder it never writes to. It only ever
        # passed because CAFRESOHQ_VAULT defaults to a path; an office
        # started with it blank was one env var from a 503 on a good bucket.
        if _vault_backend == 'rest':
            if not (_vault_rest_url and _vault_rest_key):
                return self._send_json(503, {'error': 'Obsidian REST not configured (URL + API key)'})
        elif _vault_backend == 'oci':
            if not (_oci_vault_namespace and _oci_vault_bucket):
                return self._send_json(503, {'error':
                    'fleet storage not configured — OCI_VAULT_NAMESPACE and '
                    'OCI_VAULT_BUCKET are set when the office is set up'})
        else:
            if not _vault_root:
                return self._send_json(503, {'error': 'vault not configured — POST /vault/configure {"root": "..."}'})

        # ---------- List ----------
        if path == '/vault/list' and method == 'GET':
            if _vault_backend == 'rest':
                try:
                    files = _rest_list_all()
                    return self._send_json(200, {'files': files[:_VAULT_LIST_MAX],
                                                 'total': len(files)})
                except Exception as e:
                    return self._send_json(502, {'error': f'obsidian: {e}'})
            if _vault_backend == 'oci':
                try:
                    cli = _oci_object_client()
                    prefix = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
                    files = []
                    for obj in kg_builder.oci_list_all(
                            cli, _oci_vault_namespace, _oci_vault_bucket,
                            prefix, 'name,size,timeModified'):
                        rel = obj.name[len(prefix):]  # strip user prefix
                        if not rel or rel.endswith('/'):
                            continue
                        if any(part.startswith('.') for part in rel.split('/')):
                            continue
                        mtime = 0
                        if obj.time_modified:
                            try: mtime = int(obj.time_modified.timestamp() * 1000)
                            except Exception: pass
                        files.append(_vault_entry(rel, mtime, obj.size or 0))
                    files.sort(key=lambda f: f['mtime'], reverse=True)
                    return self._send_json(200, {'files': files[:_VAULT_LIST_MAX],
                                                 'total': len(files)})
                except Exception as e:
                    return self._send_json(502, {'error': f'oci: {e}'})
            root = pathlib.Path(_vault_root).resolve()
            files = []
            # Everything filed, not just '*.md'. The 📤 button on this very
            # screen is titled "Upload files into the Library", takes any file
            # a boss picks, writes it into this folder and reports "Filed N
            # files in the Library" — and then this listing was the room those
            # files were filed into. A deck, a PDF and a chart went in through
            # the front door and the Library showed two folders and nothing
            # else. §3.6 calls this surface the cabinet; a cabinet that hides
            # what you put in it is not one.
            for rel, st in kg_builder.vault_walk(root):
                files.append(_vault_entry(rel, int(st.st_mtime * 1000), st.st_size))
            files.sort(key=lambda f: f['mtime'], reverse=True)
            return self._send_json(200, {'files': files[:_VAULT_LIST_MAX],
                                                 'total': len(files)})

        # ---------- Read ----------
        if path == '/vault/note' and method == 'GET':
            rel = qs.get('path', [''])[0]
            if _vault_backend == 'rest':
                try:
                    s, hdrs, body = _obsidian_request(
                        'GET', '/vault/' + urllib.parse.quote(rel),
                        extra_headers={'Accept': 'text/markdown'})
                except Exception as e:
                    return self._send_json(502, {'error': f'obsidian: {e}'})
                if s == 404:
                    return self._send_json(404, {'error': 'not found'})
                if s != 200:
                    _log_upstream('GET /vault/note', s, body)
                    return self._send_json(s, {'error': _obsidian_refusal(s)})
                self.send_response(200)
                self.send_header('content-type', 'text/markdown; charset=utf-8')
                self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                return
            if _vault_backend == 'oci':
                try:
                    cli = _oci_object_client()
                    resp = cli.get_object(_oci_vault_namespace, _oci_vault_bucket, _oci_obj_key(rel))
                    content = resp.data.content
                    self.send_response(200)
                    self.send_header('content-type', 'text/markdown; charset=utf-8')
                    self.end_headers()
                    try: self.wfile.write(content)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                    return
                except Exception as e:
                    err = str(e)
                    if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                        return self._send_json(404, {'error': 'not found'})
                    return self._send_json(502, {'error': f'oci: {e}'})
            try:
                target = _vault_resolve(rel)
            except ValueError as e:
                return self._send_json(400, {'error': str(e)})
            if not target.exists():
                return self._send_json(404, {'error': 'not found'})
            try:
                raw = target.read_bytes()
                text = raw.decode('utf-8').replace('\r\n', '\n')
            except UnicodeDecodeError:
                # The editor's door, asked for a deck. It used to answer with
                # `'utf-8' codec can't decode byte 0x80 in position 132`, which
                # the client raises verbatim — a boss who clicked a filed
                # PowerPoint got a Python codec error. Now the Library never
                # asks (isBinary routes it elsewhere), and if something does,
                # the answer says what the file is and where its real door is.
                return self._send_json(415, {
                    'error': 'not a text file — open it from the Library, '
                             'or download it',
                    'download': '/vault/file?path=' + urllib.parse.quote(rel),
                })
            except Exception as e:
                return self._send_json(500, {'error': str(e)})
            self.send_response(200)
            self.send_header('content-type', 'text/markdown; charset=utf-8')
            self.send_header('X-Note-Hash', _note_hash(raw))
            self.end_headers()
            try: self.wfile.write(text.encode('utf-8'))
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
            return

        # ---------- Raw file (the door for everything the editor can't open) --
        # A deck, a PDF, a chart. Before this the Library could accept one,
        # confirm it, and then had nowhere at all to send the boss — the
        # closest thing to a door was a notice telling them to go and look on
        # another website. §7: every honest sentence needs a way forward, and
        # "we can't show this here" is only honest with a door beside it.
        if path == '/vault/file' and method == 'GET':
            rel = (qs.get('path', [''])[0] or '').strip()
            if not rel:
                return self._send_json(400, {'error': 'missing path'})
            name = rel.rsplit('/', 1)[-1]
            try:
                if _vault_backend == 'rest':
                    s, _h, data = _obsidian_request(
                        'GET', '/vault/' + urllib.parse.quote(rel),
                        extra_headers={'Accept': 'application/octet-stream'})
                    if s == 404:
                        return self._send_json(404, {'error': 'not found'})
                    if s != 200:
                        _log_upstream('GET /vault/file', s, data)
                        return self._send_json(s, {'error': _obsidian_refusal(s)})
                elif _vault_backend == 'oci':
                    cli = _oci_object_client()
                    data = cli.get_object(_oci_vault_namespace, _oci_vault_bucket,
                                          _oci_obj_key(rel)).data.content
                else:
                    try:
                        target = _vault_resolve(rel)
                    except ValueError as e:
                        return self._send_json(400, {'error': str(e)})
                    if not target.is_file():
                        return self._send_json(404, {'error': 'not found'})
                    data = target.read_bytes()
            except Exception as e:
                err = str(e)
                if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                    return self._send_json(404, {'error': 'not found'})
                return self._send_json(502, {'error': f'{_vault_backend}: {e}'})
            mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
            self.send_response(200)
            self.send_header('content-type', mime)
            self.send_header('content-length', str(len(data)))
            # An .html or .svg a coworker wrote is markup this office did not
            # author, and this route serves it from the office's own origin.
            # Attachment + nosniff + a sandbox policy means the browser saves
            # it instead of running it here; the Library's own page preview
            # (sandboxed srcDoc, no allow-same-origin) is where pages render.
            disp = 'inline' if _vault_inline_ok(mime) else 'attachment'
            self.send_header('content-disposition', fs_routes.disposition(disp, name))
            self.send_header('x-content-type-options', 'nosniff')
            self.send_header('content-security-policy', 'sandbox')
            self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
            return

        # ---------- Write/Append ----------
        if path == '/vault/note' and method == 'PUT':
            rel = qs.get('path', [''])[0]
            mode = qs.get('mode', ['write'])[0]
            length = int(self.headers.get('content-length', 0) or 0)
            body = self.rfile.read(length).decode('utf-8') if length else ''
            if not rel.strip().strip('/\\'):
                return self._send_json(400, {'error': 'that note has no name'})
            # Before any backend: a dotted path would be filed and then
            # never listed again, on every backend this door has. Refused
            # here so the boss, a coworker's VAULT_* tool and the night
            # shift all hear the same sentence instead of a green "Saved"
            # over a file that just left every list (#140).
            hidden = _vault_hidden_part(rel)
            if hidden:
                return self._send_json(400, {
                    'error': 'hidden files are not accepted — the Library '
                             f'never lists anything under "{hidden}". Drop '
                             'the leading dot to file this where it can be '
                             'seen.'})
            if _vault_backend == 'rest':
                # PUT replaces, POST appends.
                http_method = 'POST' if mode == 'append' else 'PUT'
                try:
                    s, _h, resp = _obsidian_request(
                        http_method, '/vault/' + urllib.parse.quote(rel),
                        body=body.encode('utf-8'), content_type='text/markdown')
                except Exception as e:
                    return self._send_json(502, {'error': f'obsidian: {e}'})
                if s not in (200, 204):
                    _log_upstream('PUT /vault/note', s, resp)
                    return self._send_json(s, {'error': _obsidian_refusal(s)})
                return self._send_json(200, {'path': rel, 'mode': mode, 'backend': 'rest'})
            if _vault_backend == 'oci':
                try:
                    cli = _oci_object_client()
                    key = _oci_obj_key(rel)
                    content = body
                    if mode == 'append':
                        # An append on a bucket has to read the note before it
                        # can write it back. A read that FAILED is not a note
                        # that isn't there. This used to swallow every
                        # exception as "file doesn't exist yet" and then
                        # put_object the fragment alone — so one 503 from a
                        # throttled bucket, one expired instance-principal
                        # token, one socket timeout mid-night REPLACED the
                        # whole note with the single line being appended, and
                        # answered 200 {"mode": "append"} over it. Measured on
                        # this door: a three-line note plus a 503 on the read
                        # came back as a one-line note, and the night shift's
                        # VAULT_APPEND reported "Appended 7 chars" for it.
                        # Same family as the night ticker's PUT (## 319.) and
                        # the local append's read-modify-write (_vault_append_local).
                        # Only a genuine "not there" may fall through to a
                        # write — the same 404/NoSuchKey/ObjectNotFound
                        # classification GET and DELETE on this backend use;
                        # anything else refuses rather than overwriting what
                        # it could not read.
                        try:
                            existing = cli.get_object(
                                _oci_vault_namespace, _oci_vault_bucket, key).data.content
                            existing_text = existing.decode('utf-8', 'replace')
                            sep = '' if existing_text.endswith('\n') else '\n'
                            content = existing_text + sep + body
                        except Exception as e:
                            err = str(e)
                            if not ('404' in err or 'NoSuchKey' in err
                                    or 'ObjectNotFound' in err):
                                return self._send_json(502, {
                                    'error': f'oci: {e}',
                                    'hint': 'could not read the note to append '
                                            'to it — nothing was written, so '
                                            'the note is untouched; retry',
                                })
                            # genuinely not there yet — treat as write
                    encoded = content.encode('utf-8') if isinstance(content, str) else content
                    cli.put_object(_oci_vault_namespace, _oci_vault_bucket, key,
                                   put_object_body=encoded)
                    # `key` is what was actually put, so strip the bucket
                    # prefix back off rather than echoing `rel` (#415). This
                    # backend appends no extension — its only rewrite is the
                    # leading-slash strip in _oci_obj_key — but "the answer is
                    # derived from what was written" is the rule, and a door
                    # that re-derives it from the request string is how the fs
                    # door drifted in the first place.
                    _pfx = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
                    return self._send_json(200, {
                        'path': key[len(_pfx):] if key.startswith(_pfx) else key,
                        'mode': mode,
                        'size': len(encoded), 'backend': 'oci'})
                except Exception as e:
                    return self._send_json(502, {'error': f'oci: {e}'})
            try:
                target = _vault_resolve(rel)
            except ValueError as e:
                return self._send_json(400, {'error': str(e)})
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if mode == 'append':
                    # Not read-then-write: see _vault_append_local. It also
                    # creates a missing note, so the old `and target.exists()`
                    # check-then-act (two coworkers, one first append) is gone
                    # with it.
                    _vault_append_local(target, body)
                else:
                    # Shares _vault_write_lock with _vault_append_local and
                    # _vault_rewrite_wikilinks's re-derive step: a plain
                    # whole-body PUT has no read to race, but it still must
                    # not land its write in the middle of a rename's
                    # read-fresh-then-write pair on the SAME note — see the
                    # comment in _vault_rewrite_wikilinks for the corruption
                    # that gap produced.
                    #
                    # `was` is what the note held when the editor read it. A
                    # note open on screen used to be saved whole over whatever
                    # a coworker had added to it meanwhile.
                    was = qs.get('was', [''])[0]
                    with _vault_write_lock:
                        if was and target.is_file():
                            now = target.read_bytes()
                            if _note_hash(now) != was and now != body.encode('utf-8'):
                                return self._send_json(409, {
                                    'error': 'this note was changed by someone else while you had it open',
                                    'hash': _note_hash(now)})
                        _vault_write_local(target, body)
            except Exception as e:
                # #407, measured: a vault folder the office cannot write to
                # answered `[Errno 13] Permission denied: '/Users/…/vault/
                # .x.md.95ug1cbf.tmp'` — an errno the boss cannot act on and
                # an absolute path naming a temp file that no longer exists.
                sys.stderr.write('[vault] PUT /vault/note %s: %s\n' % (rel, e))
                return self._send_json(500, {'error': 'the note could not be saved — '
                                                      'check the vault folder is writable'})
            # The path WRITTEN, not the path asked for (#415, _vault_rel_out).
            # VAULT_NEW/VAULT_APPEND carry this out on _ctx.meta.filedAs the
            # way the export tools already do, so task.artifactPath, the
            # out-tray's "open the latest" and the on-chain receipt's title
            # all name a file the Library listing actually holds.
            return self._send_json(200, {'path': _vault_rel_out(target, rel),
                                         'mode': mode,
                                         'hash': _note_hash(target.read_bytes()),
                                         'size': target.stat().st_size})

        # ---------- Delete ----------
        if path == '/vault/note' and method == 'DELETE':
            rel = qs.get('path', [''])[0]
            if _vault_backend == 'rest':
                try:
                    s, _h, resp = _obsidian_request('DELETE', '/vault/' + urllib.parse.quote(rel))
                except Exception as e:
                    return self._send_json(502, {'error': f'obsidian: {e}'})
                if s not in (200, 204):
                    _log_upstream('DELETE /vault/note', s, resp)
                    return self._send_json(s, {'error': _obsidian_refusal(s)})
                return self._send_json(200, {'deleted': rel})
            if _vault_backend == 'oci':
                try:
                    cli = _oci_object_client()
                    cli.delete_object(_oci_vault_namespace, _oci_vault_bucket, _oci_obj_key(rel))
                except Exception as e:
                    # Same not-found classification GET /vault/note (OCI)
                    # already uses a couple hundred lines up — a `pass` here
                    # used to swallow EVERY exception, not just "already
                    # gone": a dead client (bad/expired creds), a wrong
                    # bucket, a network timeout, a permissions error all hit
                    # this except too, and every one of them still answered
                    # `{"deleted": rel, "backend": "oci"}`. A boss deletes a
                    # note, the Library still has it, and the response they
                    # got said it worked.
                    err = str(e)
                    if not ('404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err):
                        return self._send_json(502, {'error': f'oci: {e}'})
                    # 404 on delete is fine — already gone, same idempotent
                    # semantics as the local-fs branch below (no-op success
                    # when target.exists() is already false).
                return self._send_json(200, {'deleted': rel, 'backend': 'oci'})
            try:
                target = _vault_resolve(rel)
            except ValueError as e:
                return self._send_json(400, {'error': str(e)})
            if target.exists():
                try: target.unlink()
                except Exception as e: return self._send_json(500, {'error': str(e)})
            return self._send_json(200, {'deleted': rel})

        # ---------- Rename / move ----------
        if path == '/vault/rename' and method == 'POST':
            length = int(self.headers.get('content-length', 0) or 0)
            try:
                req = json.loads(self.rfile.read(length) or b'{}')
            except Exception:
                return self._send_json(400, {'error': 'bad json'})
            src = str(req.get('from', '')).strip()
            dst = str(req.get('to', '')).strip()
            if not src or not dst:
                return self._send_json(400, {'error': 'need from + to'})
            # Destination only. A dotted SOURCE stays movable — that is the
            # rescue path for a file already filed in the dark; refusing it
            # would trap the file there forever. A dotted destination is a
            # visible note about to vanish from every list this room keeps —
            # this door used to answer that with a 200 (#140).
            hidden = _vault_hidden_part(dst)
            if hidden:
                return self._send_json(400, {
                    'error': 'hidden destinations are not accepted — the '
                             f'Library never lists anything under "{hidden}", '
                             'so the note would vanish from every list. Drop '
                             'the leading dot.'})
            if _vault_backend == 'rest':
                # Obsidian REST has no native move: copy then delete.
                try:
                    s, _h, body = _obsidian_request('GET', '/vault/' + urllib.parse.quote(src))
                    if s != 200:
                        return self._send_json(404, {'error': f'source not found ({s})'})
                    s2, _h2, resp = _obsidian_request(
                        'PUT', '/vault/' + urllib.parse.quote(dst),
                        body=body, content_type='text/markdown')
                    if s2 not in (200, 204):
                        _log_upstream('POST /vault/rename', s2, resp)
                        return self._send_json(s2, {'error': _obsidian_refusal(s2)})
                    _obsidian_request('DELETE', '/vault/' + urllib.parse.quote(src))
                except Exception as e:
                    return self._send_json(502, {'error': f'obsidian: {e}'})
                return self._send_json(200, {'from': src, 'to': dst, 'backend': 'rest'})
            if _vault_backend == 'oci':
                try:
                    cli = _oci_object_client()
                    data = cli.get_object(_oci_vault_namespace, _oci_vault_bucket,
                                          _oci_obj_key(src)).data.content
                    cli.put_object(_oci_vault_namespace, _oci_vault_bucket,
                                   _oci_obj_key(dst), put_object_body=data)
                    cli.delete_object(_oci_vault_namespace, _oci_vault_bucket, _oci_obj_key(src))
                except Exception as e:
                    return self._send_json(502, {'error': f'oci: {e}'})
                return self._send_json(200, {'from': src, 'to': dst, 'backend': 'oci'})
            try:
                s_path = _vault_resolve(src)
                # An extensionless source that isn't a note but IS a folder
                # means the whole drawer is moving. A note named exactly
                # like the folder still wins — existing behavior.
                if (not s_path.exists()
                        and not pathlib.PurePosixPath(src.strip('/')).suffix):
                    s_dir = _vault_resolve_dir(src)
                    if s_dir.is_dir():
                        s_path = s_dir
                d_path = (_vault_resolve_dir(dst) if s_path.is_dir()
                          else _vault_resolve(dst))
            except ValueError as e:
                return self._send_json(400, {'error': str(e)})
            if not s_path.exists():
                return self._send_json(404, {'error': 'source not found'})
            # "Something answers to that name" is not "a second note lives
            # there". On macOS/APFS and on Windows the filesystem opens
            # names case-insensitively, so a bare exists() was true for
            # every case-variant of the SOURCE — and the single most
            # ordinary edit this door gets (the ✎ prompt is pre-filled
            # with the note's own path, so people fix a capital letter)
            # came back 409 "target already exists", naming the note
            # itself as the obstacle. The note kept the wrong title
            # forever. Ask whether the destination is a DIFFERENT file;
            # os.replace does a case-only rename correctly once let past.
            # A symlink is its own directory entry even when it points
            # here, so it still counts as occupied.
            if d_path.exists():
                same = False
                if not d_path.is_symlink():
                    try:
                        same = os.path.samefile(str(s_path), str(d_path))
                    except OSError:
                        same = False
                if not same:
                    return self._send_json(409, {'error': 'target already exists'})
                # Windows resolves a name to the spelling on disk, so the new
                # capitals were gone before the move. Put them back.
                typed = pathlib.PurePosixPath(dst.replace('\\', '/').strip('/')).name
                for name in (typed, typed + '.md'):
                    if name.lower() == d_path.name.lower():
                        d_path = d_path.with_name(name)
            # As text: to Windows "drawer" and "Drawer" are the same path.
            if s_path.is_dir() and (str(d_path) == str(s_path)
                                    or s_path in d_path.parents):
                # refuse before mkdir plants the target INSIDE the source
                # and os.replace fails halfway
                return self._send_json(
                    400, {'error': 'cannot move a folder into itself'})
            try:
                d_path.parent.mkdir(parents=True, exist_ok=True)
                # On Windows only rename can move a folder to its own name.
                (os.rename if s_path.is_dir() else os.replace)(str(s_path), str(d_path))
            except Exception as e:
                sys.stderr.write('[vault] POST /vault/rename %s: %s\n' % (src, e))
                return self._send_json(500, {'error': 'that note could not be moved — '
                                                      'check the vault folder is writable'})
            # Follow the rename through every inbound [[wikilink]] (fs
            # backend only — the shipping default). Without this, renaming
            # a linked note silently broke every link to it: the graph
            # edge vanished and the linking notes kept a dead target.
            # Matches [[old]], [[old|alias]] and [[old#heading]] where old
            # is the source's basename or vault-relative path, .md or not;
            # the replacement keeps the link's own style (path links stay
            # path links, basename links stay basenames).
            rewritten = files_touched = 0
            # Every note that still points at the old name after this pass.
            # The move is done and stands; a link that could not follow it
            # is the boss's to fix, so it is named, not swallowed (#347).
            stranded = []
            link_error = ''
            if d_path.is_dir():
                # A whole drawer moved: every file inside changed its vault
                # path at once, so the rewrite runs once per moved file —
                # path links ([[Research/brief]], ![](Research/chart.png))
                # follow; basename links were never folder-bound and the
                # identity guard above leaves them untouched.
                moved = 0
                s_rel = src.strip('/').replace('\\', '/')
                d_rel = dst.strip('/').replace('\\', '/')
                for f in sorted(d_path.rglob('*')):
                    if not f.is_file():
                        continue
                    tail = f.relative_to(d_path).as_posix()
                    moved += 1
                    try:
                        r2, t2 = _vault_rewrite_wikilinks(
                            s_rel + '/' + tail, d_rel + '/' + tail, stranded)
                        rewritten += r2
                        files_touched += t2
                    except Exception as e:
                        # the move itself already succeeded — but the pass
                        # that keeps links pointing at it did not
                        link_error = str(e)
                # Resolved, not asked-for (#415): `from` names the drawer that
                # was there, `to` the drawer that is there now.
                return self._send_json(200, {'from': _vault_rel_out(s_path, src),
                                             'to': _vault_rel_out(d_path, dst),
                                             'folder': True, 'moved': moved,
                                             'linksRewritten': rewritten,
                                             'filesTouched': files_touched,
                                             **_vault_link_trouble(stranded,
                                                                   link_error)})
            try:
                rewritten, files_touched = _vault_rewrite_wikilinks(
                    src, dst, stranded)
            except Exception as e:
                link_error = str(e)
            # Resolved, not asked-for (#415) — `_vault_resolve` appends '.md'
            # to a bare destination, so "rename to Research/renamed" answered
            # over a file that is Research/renamed.md on disk.
            return self._send_json(200, {'from': _vault_rel_out(s_path, src),
                                         'to': _vault_rel_out(d_path, dst),
                                         'linksRewritten': rewritten,
                                         'filesTouched': files_touched,
                                         **_vault_link_trouble(stranded,
                                                               link_error)})

        # ---------- Upload (multipart) ----------
        # The browser-side file picker / drag-drop lands here. Filenames are
        # flattened + sanitized; ?dir= picks a target folder inside the vault.
        if path == '/vault/upload' and method == 'POST':
            ctype = self.headers.get('content-type', '')
            if 'multipart/form-data' not in ctype:
                return self._send_json(400, {'error': 'expected multipart/form-data'})
            length = int(self.headers.get('content-length', 0) or 0)
            if length <= 0:
                return self._send_json(400, {'error': 'empty upload'})
            if length > 50 * 1024 * 1024:
                return self._send_json(413, {'error': 'upload too large (50 MB max)'})
            raw = self.rfile.read(length)
            import email.parser as _ep
            msg = _ep.BytesParser().parsebytes(
                b'Content-Type: ' + ctype.encode('latin-1', 'replace') + b'\r\n\r\n' + raw)
            if not msg.is_multipart():
                return self._send_json(400, {'error': 'bad multipart body'})
            folder = qs.get('dir', [''])[0].strip().strip('/')
            # The third write door, asking the same question the other two
            # already ask (#140 wired _vault_hidden_part into /vault/note PUT
            # and the rename destination). fs_routes.upload_name only ever
            # sees the FILE name — it refuses a dotted basename — so the
            # folder half of the destination reached every backend unasked,
            # and a drop into "dir=.archive" was written, counted in
            # `uploaded`, and then skipped by /vault/list on every backend.
            hidden = _vault_hidden_part(folder)
            if hidden:
                return self._send_json(400, {
                    'error': 'hidden folders are not accepted — the Library '
                             f'never lists anything under "{hidden}", so the '
                             'files would vanish the moment they were filed. '
                             'Drop the leading dot.'})
            saved, errors = [], []
            for part in msg.get_payload():
                # Not part.get_filename() — see fs_routes.part_filename for the
                # U+FFFD the compat32 header parser puts where the boss's
                # accented or non-Latin letters were. Same door, same loss.
                raw_name = fs_routes.part_filename(part)
                if raw_name is None:
                    continue                   # a form field, not a picked file
                # Same decision as the Projects door, from the same function —
                # a file the boss picks has to come back either filed or
                # refused out loud, and two doors keeping their own copy of
                # that rule is how one of them came to keep it silently.
                decided = fs_routes.upload_name(raw_name)
                if not decided['name']:
                    errors.append({'path': (folder + '/' if folder else '') + decided['shown'],
                                   'error': decided['refusal']})
                    continue
                fname = decided['name']
                collided = False
                claimed = None
                _tgt = None          # the path claim_name actually claimed
                if _vault_backend not in ('rest', 'oci'):
                    # fs (the shipping default): a name already filed steps
                    # aside — never silently replaced. The sidestep CLAIMS the
                    # name with O_CREAT|O_EXCL rather than merely asking
                    # whether it is free, because two coworkers dropping into
                    # the Library at the same moment both got the same answer
                    # to that question and both wrote it. rest/oci can't check
                    # existence without a round-trip per part and keep their
                    # backends' own overwrite semantics.
                    try:
                        claimed, fname, _tgt, collided = fs_routes.claim_name(
                            fname,
                            lambda c: _vault_resolve(
                                (folder + '/' if folder else '') + c))
                    except Exception as e:
                        errors.append({'path': (folder + '/' if folder else '') + fname,
                                       'error': str(e)})
                        continue
                data = part.get_payload(decode=True) or b''
                rel = (folder + '/' if folder else '') + fname
                try:
                    if _vault_backend == 'rest':
                        s, _h, resp = _obsidian_request(
                            'PUT', '/vault/' + urllib.parse.quote(rel),
                            body=data, content_type='application/octet-stream')
                        if s not in (200, 204):
                            _log_upstream('POST /vault/upload', s, resp)
                            raise RuntimeError(_obsidian_refusal(s))
                    elif _vault_backend == 'oci':
                        cli = _oci_object_client()
                        cli.put_object(_oci_vault_namespace, _oci_vault_bucket,
                                       _oci_obj_key(rel), put_object_body=data)
                    else:
                        with os.fdopen(claimed, 'wb') as fh:
                            claimed = None      # fdopen owns it now
                            fh.write(data)
                    # The claimed path, not the composed one (#415). The claim
                    # lambda runs `fname` through `_vault_resolve`, so an
                    # extensionless drop ("README") and a dotted-title drop
                    # ("Q3 v1.2 plan") were both filed with '.md' appended and
                    # both reported back without it — a Library row the boss's
                    # own upload toast could never be matched against. The
                    # collision sidestep is already in `fname`; this catches
                    # the resolve on top of it.
                    entry = {'path': _vault_rel_out(_tgt, rel) if _tgt is not None else rel,
                             'size': len(data)}
                    if decided['renamedFrom'] or collided:
                        # Whichever name the boss actually picked — pre-
                        # sanitize if sanitizing changed it, pre-sidestep
                        # otherwise.
                        entry['renamedFrom'] = decided['renamedFrom'] or decided['name']
                    saved.append(entry)
                except Exception as e:
                    if claimed is not None:
                        try: os.close(claimed)
                        except OSError: pass
                    errors.append({'path': rel, 'error': str(e)})
            # 200 even when nothing was filed — see _fs_upload's note. The
            # body says what happened to every part; the status line only
            # said whether anything happened to survive, which made a refusal
            # arrive as a thrown error at one count and a quiet field at
            # another.
            return self._send_json(200, {'uploaded': saved, 'count': len(saved),
                                         **({'failed': errors} if errors else {})})

        # ---------- Search ----------
        if path == '/vault/search' and method == 'GET':
            query = qs.get('q', [''])[0].strip()
            try:
                limit = max(1, int(qs.get('limit', ['10'])[0]))
            except ValueError:
                limit = 10
            if not query:
                return self._send_json(400, {'error': 'missing q'})
            ql = query.lower()
            if _vault_backend == 'rest':
                try:
                    return self._send_json(200, {'hits': _rest_search(query, limit)})
                except Exception as e:
                    return self._send_json(502, {'error': f'obsidian: {e}'})
            if _vault_backend == 'oci':
                # Search used to only know 'rest' by name; everything else,
                # 'oci' included, fell through to the fs walk below reading
                # _vault_root — usually empty or unrelated to the bucket on
                # an OCI office, so search silently reported "no results"
                # for notes that were really there. List/read/write/delete
                # all branch three ways; this now does too.
                try:
                    return self._send_json(200, _oci_vault_search(query, ql, limit))
                except Exception as e:
                    return self._send_json(502, {'error': f'oci: {e}'})
            root = pathlib.Path(_vault_root).resolve()
            hits = []
            # .html joined .md here first, because _vault_resolve keeps a real
            # extension instead of forcing '.md' onto it (see that function) —
            # pages filed by the "Simple page" starter task are real files on
            # disk, and a search that only globbed *.md would never find the
            # one deliverable format the front door's third starter card
            # produces. That fix left search reading a WIDER set than the
            # listing beside it, which is its own dishonesty: a query for
            # "vendor" returned `vendor-summary.html`, and the file tree in the
            # same pane said no such file existed. One set now, shared with
            # /vault/list and /vault/file, so the two rooms agree.
            for rel, _st in kg_builder.vault_walk(root):
                p = root / rel
                if p.suffix.lower() not in _VAULT_TEXT_EXT:
                    # A deck's bytes can't be read, but its NAME can be
                    # found — searching "q3" must surface q3-deck.pptx, or
                    # a filed artifact is findable only by scrolling the
                    # tree. Name-only scoring, never a read.
                    hit = _vault_search_hit(rel, '', ql, query)
                    if hit:
                        hits.append(hit)
                    continue
                try:
                    text = p.read_text(encoding='utf-8', errors='replace')
                except OSError:
                    continue
                hit = _vault_search_hit(rel, text, ql, query)
                if hit:
                    hits.append(hit)
            return self._send_json(200, {'hits': _vault_rank(hits, query)[:limit],
                                         'total': len(hits)})

        # ---------- Graph (nodes + wikilink edges) ----------
        if path == '/vault/graph' and method == 'GET':
            try:
                # Three backends write notes (list/read/write/delete all
                # branch this way); the graph used to only know two — 'rest'
                # or "assume fs" — so an OCI office got the fs builder
                # pointed at _vault_root, usually empty or unrelated to the
                # bucket, and silently saw an empty or wrong graph instead
                # of its actual notes.
                if _vault_backend == 'rest':
                    graph = _build_graph_rest()
                elif _vault_backend == 'oci':
                    graph = _build_graph_oci_cached()
                else:
                    graph = _build_graph_fs_cached()
                return self._send_json(200, graph)
            except Exception as e:
                return self._send_json(502, {'error': str(e)})

        # ---------- Open in Obsidian (REST only) ----------
        if path == '/vault/open' and method == 'POST':
            if _vault_backend != 'rest':
                return self._send_json(400, {'error': 'open-in-Obsidian requires REST backend'})
            length = int(self.headers.get('content-length', 0) or 0)
            try:
                body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            except json.JSONDecodeError:
                return self._send_json(400, {'error': 'bad json'})
            rel = (body.get('path') or '').strip()
            if not rel:
                return self._send_json(400, {'error': 'missing path'})
            try:
                s, _h, resp = _obsidian_request('POST', '/open/' + urllib.parse.quote(rel))
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
            if s != 200:
                _log_upstream('POST /vault/open', s, resp)
                return self._send_json(s, {'error': _obsidian_refusal(s)})
            return self._send_json(200, {'opened': rel})

        return self._send_json(404, {'error': f'unknown vault route: {path}'})

    def _brave_search(self):
        """Forward /brave/search?q=... to Brave Web Search.

        Auth: caller sends X-Brave-Key, we send X-Subscription-Token.
        Falls back to BRAVE_API_KEY env var if header is absent.
        """
        if not self.path.startswith('/brave/search'):
            return self._send_json(404, {'error': 'unknown brave endpoint'})
        key = self.headers.get('X-Brave-Key') or os.environ.get('BRAVE_API_KEY', '')
        if not key:
            return self._send_json(401, {'error': 'no Brave key (set X-Brave-Key header or BRAVE_API_KEY env)'})
        # Preserve all query params after /brave/search
        _, _, qs = self.path.partition('?')
        upstream_path = '/res/v1/web/search' + ('?' + qs if qs else '')
        ctx = ssl.create_default_context()
        conn = http.client.HTTPSConnection('api.search.brave.com', 443, timeout=30, context=ctx)
        try:
            conn.request('GET', upstream_path, headers={
                'Accept': 'application/json',
                'Accept-Encoding': 'identity',
                'X-Subscription-Token': key,
                'User-Agent': 'CafresoHQ/1.0',
            })
            resp = conn.getresponse()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if not _relayable(k):
                    continue
                self.send_header(k, v)
            self.end_headers()
            while True:
                chunk = resp.read(2048)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    break
        except Exception as e:
            try: self._send_json(502, {'error': f'brave: {e}'})
            except Exception: pass
        finally:
            conn.close()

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
        # `modelProblem` is '' whenever the office could look at config.yaml —
        # including when there isn't one, which is a machine with no hermes on
        # it and not a failure. It is a SENTENCE only when the office could not
        # read the file at all, so the front desk can stop drawing "no model
        # set" over a config it never managed to open (#403). Still a 200 with
        # the presets intact: the client's hermesGetModel discards the whole
        # body on any !r.ok, so a non-2xx here would take the boss's only way
        # to SET a model away along with the answer.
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
            # An EMPTY key for a cloud backend is a removal, not a malformed
            # key. It used to go through the regex below and come back "invalid
            # OpenRouter key", so there was no way to take a key out of an
            # office once it was in — and Settings → Connections, whose only
            # remove control is emptying the field, told the boss it was gone
            # while ~/.hermes/.env and the running gateway both still had it.
            # config.yaml keeps naming this provider: removing a key means the
            # office has no key, not that it quietly moved to another brain.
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
        """Proxy /hermes/* → the local `hermes gateway` OpenAI-compatible API
        server (drivers.hermes.HERMES_HOST:PORT, default 127.0.0.1:8642).

        /hermes/v1/chat/completions → http://127.0.0.1:8642/v1/chat/completions

        Auth: API_SERVER_KEY env var is injected as 'Authorization: Bearer …'
        server-side and takes priority over any header the browser sends, so
        the key never lives in the browser. Falls back to the client's
        Authorization header if the env var is absent (dev convenience).
        Accept-Encoding is forced to 'identity' so SSE arrives uncompressed
        and streams straight through. A bounded tail of the response is scanned
        for the OpenAI `usage` object and recorded per-principal (metering).

        `#416`: what comes BACK is not relayed unconditionally any more. A
        gateway that refused (>=400) gets its body read into the server log and
        answered with one composed sentence, because an upstream's refusal is a
        diagnostic and not the content this route exists to carry — the same
        conclusion `#403`, `#407` and `#411` reached at their own doors. What
        stays a true pass-through, the <400 stream, runs through a
        `_SecretStream` on the injected key so a value the office put in the
        REQUEST cannot ride the RESPONSE back out. See the class for why that
        costs no latency and what it does not cover.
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
        # #399: ask BEFORE paying the retry budget below whether a gateway could
        # ever answer. On a machine with no hermes installed the ten 1.5s retries
        # are fifteen seconds of silence in front of a refusal that cannot change
        # — and the browser retries the 5xx three times, so a beta tester's first
        # message sits for ~47s before it says anything at all. The office knows
        # the answer the moment the request arrives; say it then. 501 rather than
        # 502 on purpose: 501 is the one 5xx defined as a stable property of the
        # server, and the client (_retryableStatus) reads it as final.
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
        # `#416`: a refusal is a diagnostic, not the content this pass-through
        # carries. Read a bounded body for the LOG, and answer the boss with a
        # sentence. This is the half of the fix that removes the whole class:
        # the measured leak was an upstream quoting our own Authorization
        # header back inside a 401, and no scrubber is needed for a body that
        # is never relayed. Status is preserved because the client reads it
        # (_retryableStatus), and `message`/`hint` are what streamOpenAICompat
        # shows in place of the braces (#399).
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
    # #419: TCPServer's stdlib default is a 5-connection accept backlog — fine
    # for one browser tab, not for a real office moment (forty coworkers
    # dropping files into one folder at once, a burst of tabs mounting after
    # a reload). Once the backlog fills, the KERNEL refuses the excess
    # connections before serve.py's accept loop ever sees them: not a 5xx,
    # not a slow response, no code here to catch it — the client's socket
    # just fails. Measured: with the backlog artificially pinned to 1, the
    # exact forty-coworker upload burst (`scripts/test_two_uploads_at_once_
    # do_not_get_the_same_name.py`) loses several receipts to connection
    # errors, byte-for-byte the failure this constant's absence produced.
    # 128 is generous for a single-user-per-container office and cheap: it
    # only reserves kernel queue slots, not threads or memory.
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
            if fn.endswith('.jsx') or fn in ('graph-engine.js', 'graph-canvas.js', 'analytics.worker.js'):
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

    def _enter(self, method):
        self.device = None
        path = self.path.split('?', 1)[0]
        if self.headers.get('Origin'):
            # The app sends none; a web page always does, and none belongs here.
            self._send_json(403, {'error': 'not allowed'})
            return False
        try:
            # Below zero would mean "read until I hang up", from someone with no key.
            too_big = not 0 <= int(self.headers.get('content-length', 0) or 0) <= _phone.BODY_MAX
        except ValueError:
            too_big = True
        if too_big:
            self._send_json(413, {'error': 'That is too long.'})
            return False
        if method == 'GET' and path == '/health':
            self._send_json(200, {'status': 'ok', 'apiVersion': API_VERSION})
            return False
        if method == 'POST' and path == '/devices/claim':
            self._claim()
            return False
        self.device = _devices.check(self.headers.get(_phone.HEADER, ''))
        if not self.device:
            self._send_json(401, {'error': 'This phone is not paired with the office.'})
            return False
        if not _phone.may(method, self.path):
            self._send_json(404, {'error': 'not found'})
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
        self._send_json(404, {'error': 'not found'})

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
    # local deployment (anything NOT behind the OCI Fleet gateway — native run
    # OR `docker run -e CAFRESOHQ_FLEET_MODE=local`), auto-provision a localhost
    # cert so the app serves HTTPS and embeds in https://ai.cafreso.com.
    #
    # CRITICAL default: auto only upgrades to HTTPS when the cert is
    # BROWSER-TRUSTED (mkcert present). A self-signed cert here would be a
    # regression, not an upgrade — the server becomes TLS-only, plain
    # http://localhost:8787 stops answering, the browser refuses the untrusted
    # cert, and the app turns unreachable (esp. in Docker, where mkcert can't
    # install a CA into the HOST browser). And http://localhost is already a
    # secure context in Chrome/Edge/Firefox, so self-signed buys nothing there.
    # CAFRESOHQ_TLS_AUTO=1 forces HTTPS incl. the self-signed fallback (power
    # users who will trust the cert manually); =0 disables auto entirely.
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
        print(f'CafresoHQ -> {_scheme}://localhost:{PORT}/hq.html')
        if _open_page:
            # The door is open but nobody answers until serve_forever below,
            # and some systems wait for the browser: so from a thread.
            threading.Thread(target=webbrowser.open, daemon=True,
                             args=(f'{_scheme}://localhost:{PORT}/hq.html',)).start()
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
            print(f'  📱 Mobile / LAN  -> {_scheme}://{lan}:{PORT}/hq.html')
        if _tls_on and _local_deploy:
            if _tls_trusted:
                print('  ✅ Trusted HTTPS — this HQ can load embedded inside '
                      'https://hq.cafreso.com')
            else:
                print('  ⚠  Self-signed HTTPS. For the seamless embed in '
                      'hq.cafreso.com, install mkcert (https://github.com/FiloSottile/mkcert) '
                      'and restart — or open https://localhost:%d/hq.html once and '
                      'trust the cert.' % PORT)
        elif not _tls_on:
            print('  💡 Set CAFRESOHQ_TLS_CERT + CAFRESOHQ_TLS_KEY (or install mkcert) '
                  'for HTTPS — enables the hq.cafreso.com embed + iOS service worker')
        for prefix, (h, p) in ROUTES.items():
            print(f'  proxy {prefix}* -> {h}:{p}/*')
        if _cafresohq_allowed_dirs:
            print(f'  /cafresohq/stream  ELEVATED · tools={",".join(_cafresohq_allowed_tools)}'
                  f' · dirs={_cafresohq_allowed_dirs}')
        else:
            print('  /cafresohq/stream  DISABLED (set CAFRESOHQ_ALLOWED_DIRS to enable)')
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
            print(f'  /fs/* reads        sandboxed to {_cafresohq_allowed_dirs}')
        else:
            print('  /fs/* reads        DISABLED (CAFRESOHQ_ALLOWED_DIRS is '
                  'empty — every path is refused)')
        _codex_found = _drivers.get('codex').resolve()
        if _codex_found and _cafresohq_allowed_dirs:
            print(f'  /codex/stream     CODEX · dirs={_cafresohq_allowed_dirs}')
        else:
            print('  /codex/stream     DISABLED (codex not found or CAFRESOHQ_ALLOWED_DIRS not set)')
        print('  /approvals/external  Claude Code PreToolUse hook bridge')
        if _os_tools:
            print('  /os/*              COMPUTER TOOLS · '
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
            sys.stdout.flush()
            os._exit(0)      # as before: no waiting on whatever else was going
