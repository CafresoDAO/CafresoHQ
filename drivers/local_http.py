"""OpenAI-compatible HTTP drivers — LM Studio, Ollama, OpenRouter.

Third extraction step (DRIVER_CONTRACT.md §5 step 2's `local_http.py`): the
backends that speak the OpenAI chat-completions protocol over HTTP share one
streaming client here. The raw same-origin relays in serve.py's ROUTES table
(`/lmstudio/`, `/ollama/`) stay for the legacy in-browser client; these
drivers are the contract-native path (`POST /agent/stream`) and — step 4 —
what night_runner's private HTTP client folds into.

Two roads through this file. `start_task`/`events` is plain chat: no tools, no
workspace, which is why capabilities.tools stays False and an elevated chat
task is never routed here. `converse` is one turn WITH tools offered, for the
office's own agent loop (workbench.py), which owns the folder, the approvals
and the tools themselves. The model only ever asks; the office acts.
"""
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request

from .base import (Driver, DriverError, TaskHandle, ev_done, ev_error,
                   ev_status, ev_token, ev_usage)


# ---- #411: the upstream body is a diagnostic, not an answer -------------
#
# `## 407` found six vault doors relaying Obsidian's own 4xx body verbatim
# into `error`, and asked whether Obsidian was the only such upstream. It was
# not. This driver did the identical thing one file away — `e.read()[:300]`
# folded into a DriverError that /agent/stream sends as `str(e)` — and it is
# the worse instance, because `_headers()` below puts the key in an
# `Authorization: Bearer` header and OpenRouter / Groq / Gemini reach the
# boss's real paid provider credentials through it, not a local daemon's.
#
# Driven against a stand-in OpenAI-compat upstream that quotes the request it
# turned down, the fake LM Studio key came back to the browser in full at
# `POST /agent/stream` -> 502. With the stand-in serialising its echo in
# insertion order the key fell one character outside the 300-slice; adding
# `sort_keys=True` — the most ordinary thing a JSON API does — moved it back
# inside. `## 407`'s note about `/vault/open` applies exactly: a bound that
# happens to exclude the secret today is not a defence.
#
# Same split as `_log_upstream` in serve.py: the sentence goes to the boss,
# the body goes to the server log, scrubbed on the way. Same two hard
# constraints as `## 403`/`## 407`'s refusals — digit-free, because
# app/floor.jsx's `officeCause` rewrites bare numbers into a sentence about
# the wrong subject (which is why the status code cannot stay in the text),
# and inside 90 characters, because `cleanCause` truncates there
# (app/floor.jsx:720).

# A prompt that does not fit the model. LM Studio loads models with a short
# context length by default, and a coworker's instructions alone nearly fill
# it, so this is the refusal a local model gives most often. "Try a shorter
# prompt" sends the person to the wrong fix: theirs was already one line.
_NO_ROOM = re.compile(r'context (length|size|window)|n_keep|n_ctx|tokens to keep|context[^\n]{0,20}overflow'
                      r'|prompt is too long', re.I)
NO_ADDRESS = 'that brain has no address yet — add it in Settings'
NO_KEY = 'that brain has no key yet — add it in Settings'
CUT_OFF = 'the reply stopped part-way — ask again'
NO_ROOM = 'that model ran out of room — load it again with a larger context length'


def _refusal(status: int, body: str) -> str:
    """The sentence for a refusal whose body may name the one we can fix."""
    if status in (400, 413, 422, 500) and _NO_ROOM.search(body or ''):
        return NO_ROOM
    return _upstream_refusal(status)


class NoRoom(DriverError):
    """The conversation is longer than this model was loaded to hold. Asking the
    same again cannot work; asking with less can. `room` is what it can hold in
    tokens and `need` what it was sent, 0 where it did not say."""
    def __init__(self, said, sentence=NO_ROOM):
        super().__init__(sentence, status=502, upstream=400)
        n = _SIZES.search(said or '')
        self.need, self.room = (int(n.group(1)), int(n.group(2))) if n else (0, 0)


# "request (5295 tokens) exceeds the available context size (4096 tokens)"
_SIZES = re.compile(r'\((\d+) tokens\) exceeds[^\n]{0,40}\((\d+) tokens\)')


def _upstream_refusal(status: int) -> str:
    """One honest sentence per class of upstream refusal. Digit-free, <=90."""
    if status in (401, 403):
        return 'that brain turned down the key — check it in the settings panel'
    if status == 404:
        return 'that brain has no such model — pick another one in the settings panel'
    if status == 429:
        return 'that brain is rate-limiting us — wait a moment and ask again'
    if status in (400, 405, 409, 415, 422):
        return 'that brain would not accept the request — try a shorter prompt'
    if status >= 500:
        return 'that brain is having trouble at its end — try again shortly'
    return 'that brain answered with an error instead of a reply — try again'


def _log_upstream(where: str, status: int, body: str, *secrets) -> None:
    """Keep the diagnostic, move it off the boss's screen.

    Deleting the body would cost a developer the only description of what the
    backend objected to; that split is the fix, not the deletion. Scrubbed of
    every key we hold on the way out, because the body that prompted this
    helper is one that quoted the Authorization header back at us, and a log
    file is not a place for somebody's credential either."""
    try:
        text = str(body or '')
        for s in secrets:
            s = (s or '').strip()
            if len(s) >= 8:            # see exporters._scrub: the short-key
                text = text.replace(s, '<redacted>')   # hole is deliberate
        sys.stderr.write('[driver] %s: upstream answered %s — %s\n'
                         % (where, status, ' '.join(text.split())[:300]))
    except Exception:
        pass    # a log line may never be the reason a request fails


class OpenAICompatDriver(Driver):
    """Shared base: subclasses define the manifest plus base-URL/key policy.

    Constructor overrides exist for hosts that resolve the backend from their
    own config source (night_runner reads the operator's brain choice from
    hermes config.yaml + .env): a private instance with explicit base_url /
    api_key leaves the registry singletons' env-derived state untouched."""
    DEFAULT_MODEL = ''
    NO_ROOM = NO_ROOM         # where to make more of it depends on the app
    # Hosted brains think before they answer, and count it against the ceiling
    # the office sets for the answer. This much is added so both fit.
    THINKING = 4096
    CONNECT_TIMEOUT = 300     # generous read window — local models can be slow

    def __init__(self, base_url='', api_key=''):
        self._base_override = (base_url or '').rstrip('/')
        self._key_override = api_key or ''

    REACH_TIMEOUT = 10        # but a computer that is switched off never answers at all

    def _reach(self, base):
        """For an AI on this computer or the next one: is anything there? A
        machine that is off gives no refusal, and the long read window above
        would sit out the system's own two minutes before saying so."""
        if self.MANIFEST.get('authMode') != 'local-daemon':
            return      # a cloud service, which may only be reachable through a proxy
        url = urllib.parse.urlsplit(base)
        if url.scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(url.netloc):
            return
        try:
            socket.create_connection((url.hostname, url.port or (443 if url.scheme == 'https' else 80)),
                                     timeout=self.REACH_TIMEOUT).close()
        except TimeoutError:
            raise
        except OSError:
            pass        # a refusal is quick, and the request itself hears it too

    # ── subclass surface ────────────────────────────────────────────────────
    def base_url(self):
        """OpenAI-compat API root (…/v1), no trailing slash. '' = unknown."""
        raise NotImplementedError

    def api_key(self):
        """Bearer key, '' for keyless local daemons."""
        return ''

    # ── lifecycle ───────────────────────────────────────────────────────────
    def list_models(self):
        """Every chat model this backend will name for us, [] when it will not."""
        base = self.base_url()
        if not base:
            return []
        try:
            req = urllib.request.Request(base + '/models', headers=self._headers(json_body=False))
            with urllib.request.urlopen(req, timeout=8) as r:
                rows = json.loads(r.read(8 << 20).decode('utf-8', 'replace')).get('data')
        except Exception:
            return []
        ids = [str(m.get('id')) for m in (rows or []) if isinstance(m, dict) and m.get('id')]
        # Google spells its ids "models/gemini-…" in the list and without the
        # prefix everywhere else.
        ids = [i[7:] if i.startswith('models/') else i for i in ids]
        return self._best_first([i for i in ids if not _NOT_CHAT.search(i)][:600])

    def detect(self, probe_version=False):
        base = self.base_url()
        reachable = False
        models = None   # None = not asked, or it would not say
        key = self.api_key()
        needs_key = self.MANIFEST.get('authMode') == 'api-key'
        # No key, no question: a service nobody connected hears nothing from us.
        if base and probe_version and (key or not needs_key):
            # /models is the cheapest universal liveness probe. Only on the
            # explicit probe — detect() runs on every /agent/drivers call and
            # a down daemon would otherwise add a timeout per page load.
            try:
                req = urllib.request.Request(base + '/models',
                                             headers=self._headers(json_body=False))
                with urllib.request.urlopen(req, timeout=2) as r:
                    reachable = True
                    if self.MANIFEST.get('authMode') == 'local-daemon':
                        models = self._model_ids(r)
            except Exception:
                reachable = False
            if models:
                models = self._best_first(models)
        return {'installed': bool(base), 'authenticated': bool(key) if needs_key else True,
                'auth': 'api-key' if key else ('' if needs_key else 'local-daemon'),
                'version': 'reachable' if reachable else '', 'detail': base,
                'models': models}

    @staticmethod
    def _model_ids(resp):
        """Chat models a local daemon has, so nobody is hired onto a model
        name this machine never downloaded. None when it would not say."""
        try:
            rows = json.loads(resp.read(1 << 20).decode('utf-8', 'replace')).get('data')
            ids = [str(m.get('id')) for m in (rows or []) if isinstance(m, dict) and m.get('id')]
            return [i for i in ids if 'embed' not in i.lower()][:50]
        except Exception:
            return None

    def _best_first(self, ids):
        """The order to offer models in. The first is the one a new office
        tries, so a backend that knows better than its own list says so."""
        return ids

    def configure(self, settings):
        # Base URLs and keys are env/operator-configured; nothing runtime-
        # settable yet. Accepting (and ignoring) empty settings keeps the
        # host's configure path uniform across drivers.
        if settings:
            raise DriverError('this driver has no runtime settings', status=400)
        return self.detect()

    def _model(self, model):
        """The model to ask for when nobody named one. An app on this computer
        only has what was downloaded to it, so the first of those, not a name
        written here."""
        model = (model or '').strip()
        if model:
            return model
        if self.MANIFEST.get('authMode') == 'local-daemon':
            have = self.list_models()
            if have and self.DEFAULT_MODEL not in have:
                return have[0]
        return self.DEFAULT_MODEL

    # A name that used to be DEFAULT_MODEL. Coworkers were hired on it by the
    # office, not by the person, so when the service has dropped it they move on.
    OLD_DEFAULT = ''

    def _second_try(self, code, said, body):
        """The same request, minus the one thing it was refused for, or None."""
        if code in (400, 422) and 'stream_options' in said:
            return {k: v for k, v in body.items() if k != 'stream_options'}
        if code == 400 and 'max_completion_tokens' in said and 'max_tokens' in body:
            other = dict(body)                    # OpenAI's newer models renamed it
            other['max_completion_tokens'] = other.pop('max_tokens')
            return other
        if code in (400, 404) and self.OLD_DEFAULT and body['model'] == self.OLD_DEFAULT and _GONE.search(said):
            return dict(body, model=self.DEFAULT_MODEL)
        return None

    def _headers(self, json_body=True):
        h = {'Content-Type': 'application/json'} if json_body else {}
        key = self.api_key()
        if key:
            h['Authorization'] = 'Bearer ' + key
        return h

    def start_task(self, task):
        base = self.base_url()
        if not base:
            raise DriverError(NO_ADDRESS, status=503)
        if self.MANIFEST.get('authMode') == 'api-key' and not self.api_key():
            raise DriverError(NO_KEY, status=503)

        messages = []
        system = (task.get('system') or '').strip()
        if system:
            messages.append({'role': 'system', 'content': system})
        prompt = (task.get('prompt') or '').strip()
        if prompt:
            messages.append({'role': 'user', 'content': prompt})
        else:
            for m in (task.get('messages') or []):
                content = (m.get('content') or '').strip()
                if content:
                    messages.append({'role': m.get('role') or 'user',
                                     'content': content})
        if not any(m['role'] != 'system' for m in messages):
            raise DriverError('no prompt', status=400)

        body = {
            'model': self._model(task.get('model')),
            'messages': messages,
            'stream': True,
            # Without this a stream never says what it used.
            'stream_options': {'include_usage': True},
        }
        max_tokens = (task.get('limits') or {}).get('maxTokens')
        if max_tokens:
            hosted = self.MANIFEST.get('authMode') == 'api-key'
            body['max_tokens'] = int(max_tokens) + (self.THINKING if hosted else 0)
        def ask(b):
            return urllib.request.urlopen(urllib.request.Request(
                base + '/chat/completions', data=json.dumps(b).encode('utf-8'),
                method='POST', headers=self._headers()), timeout=self.CONNECT_TIMEOUT)
        try:
            self._reach(base)
            try:
                resp = ask(body)
            except urllib.error.HTTPError as e:
                # Read once, kept for the handler below.
                e.said = e.read(4000).decode('utf-8', 'replace')
                other = self._second_try(e.code, e.said, body)
                if other is None:
                    raise
                resp = ask(other)
        except urllib.error.HTTPError as e:
            # #411: the body goes to the LOG, never to the boss. See the note
            # on _upstream_refusal — this relay handed a provider key back to
            # the browser when the upstream echoed the request it refused.
            detail = getattr(e, 'said', '')
            try:
                detail = detail or e.read(4000).decode('utf-8', 'replace')
            except Exception:
                pass
            _log_upstream(self.MANIFEST['id'], e.code, detail or e.reason,
                          self.api_key())
            retry_after = None
            try:
                ra = e.headers.get('Retry-After') if e.headers else None
                retry_after = min(float(ra), 30.0) if ra else None
            except (TypeError, ValueError):
                pass
            why = _refusal(e.code, detail)
            if why == NO_ROOM:
                why = self.NO_ROOM
            raise DriverError(why,
                              status=502, upstream=e.code,
                              retry_after=retry_after)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            # The base URL is a host:port — bare digits `officeCause` rewrites
            # — and `e` is an errno. Both belong in the log, not the toast.
            _log_upstream(self.MANIFEST['id'], 'unreachable',
                          '%s: %s' % (base, e), self.api_key())
            raise DriverError('that brain is not answering — check it is running',
                              status=502)

        handle = TaskHandle()
        handle.private['resp'] = resp
        return handle

    @staticmethod
    def _frame_error(chunk):
        """The message out of an in-band SSE error frame, '' if it isn't one.

        Three wire spellings, same as the browser reader handles (#258):
          {"error":{"message":"upstream connect error","type":"server_error"}}
          {"error":{"message":"Failed to load model","code":"model_not_found"}}
          {"error":"model requires more system memory than is available"}

        #411: the `or e` fallback used to stringify the WHOLE error dict when
        neither key was present — the same verbatim relay the pre-stream path
        had, and the branch through which a request-echoing upstream's
        Authorization header would arrive mid-stream. It is dropped: this
        helper exists to carry the backend's own SENTENCE ("Failed to load
        model", #258), and a dict with no message field has no sentence in it.
        """
        e = chunk.get('error')
        if isinstance(e, dict):
            return str(e.get('message') or e.get('code') or '')[:300]
        if isinstance(e, str) and e.strip():
            return e.strip()[:300]
        return ''

    def events(self, handle):
        resp = handle.private['resp']
        yield ev_status('starting')
        in_tok = out_tok = 0
        emitted = False
        # Every OpenAI-compatible backend opens with a 200 and then fails
        # LATER, in-band — that is what SSE is for. This loop only ever asked
        # for `choices` and `usage`, so an error frame matched nothing and was
        # dropped: a stream that died after a few tokens ended `emitted=True`
        # and terminated with ev_done(), i.e. the host filed a reply that
        # stops mid-sentence as a finished turn (night_runner's
        # run_task_text() returns the truncated text with no exception at
        # all). The socket-drop handler had the mirror of the same bug — it
        # yielded ev_error and then ev_done anyway. `err` latches the cause so
        # the terminal event below is a failure, not a certificate.
        err = ''
        # A finished reply says so: a finish_reason, [DONE], or both. A stream
        # that just ends is a brain that quit or crashed mid-sentence, and the
        # socket closes as politely as it does after a full answer.
        ended = False
        try:
            for raw in resp:
                if handle.cancelled.is_set():
                    break
                line = raw.decode('utf-8', 'replace').strip()
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if payload == '[DONE]':
                    ended = True
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk, dict):
                    err = self._frame_error(chunk)
                    if err:
                        break
                for choice in (chunk.get('choices') or []):
                    ended = ended or bool(choice.get('finish_reason'))
                    text = (choice.get('delta') or {}).get('content') or ''
                    if text:
                        emitted = True
                        yield ev_token(text)
                u = chunk.get('usage')
                if u:
                    in_tok = u.get('prompt_tokens', in_tok)
                    out_tok = u.get('completion_tokens', out_tok)
        except (TimeoutError, OSError) as e:
            # #411: `{e}` here is an errno-and-address. Log it, say the
            # sentence — same split as the pre-stream path above.
            _log_upstream(self.MANIFEST['id'], 'stream dropped', str(e),
                          self.api_key())
            err = CUT_OFF
        finally:
            try:
                resp.close()
            except Exception:
                pass
        if emitted and not (ended or err or handle.cancelled.is_set()):
            err = CUT_OFF
        if in_tok or out_tok:
            yield ev_usage(in_tok, out_tok, self.MANIFEST['costHint'])
        if err:
            # Name the backend: "provider returned no content" sent a boss
            # looking at the wrong machine when the real line was
            # "Failed to load model" or a rate limit. recoverable=True when
            # some text already reached the screen — the tokens already
            # yielded stand, this only marks where the reply stops.
            # #411: this branch RELAYS the backend's own sentence on purpose
            # (#258 — "provider returned no content" sent a boss to the wrong
            # machine), so it cannot be replaced by a refusal we compose. It
            # is the one body in this file where redaction is the right
            # instrument rather than the wrong one, and the key we hold is
            # redacted out of it before it reaches the screen.
            _k = (self.api_key() or '').strip()
            if len(_k) >= 8:
                err = err.replace(_k, '<redacted>')
            if _NO_ROOM.search(err):
                err = NO_ROOM
            yield ev_error(f"{self.MANIFEST['displayName']}: {err}",
                           recoverable=bool(emitted))
        elif emitted:
            yield ev_done()
        else:
            yield ev_error('provider returned no content')

    def cancel(self, handle):
        handle.cancelled.set()
        resp = handle.private.get('resp')
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass


    # ── one turn with tools (workbench.py) ───────────────────────────────────
    def converse(self, messages, model='', tools=None, on_text=None, hold=None):
        """Ask once, offering `tools` (OpenAI function schemas).

        → {'text', 'toolCalls': [...], 'inTokens', 'cachedTokens', 'outTokens',
           'cost', 'finish'}. cost is what the backend says it charged, or None.
        toolCalls keep every field the backend sent (Gemini signs its calls and
        wants the signature back), so the caller returns them untouched.
        `hold` is a dict the caller keeps; `hang_up(hold)` ends a turn early.

        Raises ToolsUnsupported when this model cannot take tools at all, so
        the caller can fall back to asking in plain text."""
        base = self.base_url()
        if not base:
            raise DriverError(NO_ADDRESS, status=503)
        if self.MANIFEST.get('authMode') == 'api-key' and not self.api_key():
            raise DriverError(NO_KEY, status=503)
        body = {'model': self._model(model),
                'messages': messages, 'stream': True,
                'stream_options': {'include_usage': True}}
        if tools:
            body['tools'] = tools
        try:
            resp = self._open_turn(base, body)
        except _Rejected as e:
            if _refusal(e.code, e.body) == NO_ROOM:
                raise NoRoom(e.body, self.NO_ROOM)
            if not tools:
                raise DriverError(_refusal(e.code, e.body), status=502, upstream=e.code)
            if _TOOLS_REFUSED.search(e.body):
                raise ToolsUnsupported()
            raise DriverError(_refusal(e.code, e.body), status=502, upstream=e.code)
        if hold is not None:
            hold['resp'] = resp
        try:
            return self._read_turn(resp, on_text)
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def _open_turn(self, base, body):
        for attempt in (0, 1):
            req = urllib.request.Request(base + '/chat/completions', data=json.dumps(body).encode('utf-8'),
                                         method='POST', headers=self._headers())
            try:
                self._reach(base)
                return urllib.request.urlopen(req, timeout=self.CONNECT_TIMEOUT)
            except urllib.error.HTTPError as e:
                try:
                    detail = e.read(4000).decode('utf-8', 'replace')
                except Exception:
                    detail = ''
                _log_upstream(self.MANIFEST['id'], e.code, detail or e.reason, self.api_key())
                other = self._second_try(e.code, detail, body)
                if attempt == 0 and other is not None:
                    body = other
                    continue
                if e.code in (400, 404, 422):
                    raise _Rejected(e.code, detail)
                try:
                    wait = min(float(e.headers.get('Retry-After')), 30.0)
                except (TypeError, ValueError, AttributeError):
                    wait = None
                why = _refusal(e.code, detail)
                if why == NO_ROOM:
                    raise NoRoom(detail, self.NO_ROOM)
                raise DriverError(why, status=502, upstream=e.code, retry_after=wait)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                _log_upstream(self.MANIFEST['id'], 'unreachable', '%s: %s' % (base, e), self.api_key())
                gone = DriverError('that brain is not answering — check it is running', status=502)
                gone.unreachable = True        # nothing was asked, so asking again is safe
                raise gone

    def _read_turn(self, resp, on_text):
        text, calls, order = [], {}, []
        usage = {}
        finish = ''
        ended = True       # only a stream can stop part-way; see events()

        def add_call(tc, i):
            """Tool calls arrive in pieces, matched by index. A backend that
            leaves the index out sends each call whole, matched by its id."""
            key = tc.get('index')
            if key is None:
                key = tc.get('id') or (order[-1] if order and not (tc.get('function') or {}).get('name') else 'n%d' % len(order))
            if key not in calls:
                calls[key] = {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}}
                order.append(key)
            c = calls[key]
            for k, v in tc.items():
                if k not in ('index', 'function', 'id', 'type') and v:
                    c[k] = v
            c['id'] = c['id'] or tc.get('id') or ''
            fn = tc.get('function') or {}
            if fn.get('name') and not c['function']['name']:
                c['function']['name'] = fn['name']
            args = fn.get('arguments')
            if args:
                c['function']['arguments'] += args if isinstance(args, str) else json.dumps(args)

        def take(chunk):
            nonlocal usage, finish
            if chunk.get('usage'):
                usage = chunk['usage']
            for choice in (chunk.get('choices') or []):
                d = choice.get('delta') or choice.get('message') or {}
                t = d.get('content')
                if isinstance(t, list):
                    t = ''.join(p.get('text') or '' for p in t if isinstance(p, dict))
                if t:
                    text.append(t)
                    if on_text:
                        on_text(t)
                for i, tc in enumerate(d.get('tool_calls') or []):
                    if isinstance(tc, dict):
                        add_call(tc, i)
                finish = choice.get('finish_reason') or finish

        try:
            if 'text/event-stream' not in (resp.headers.get('Content-Type') or '').lower():
                raw = resp.read(32 << 20).decode('utf-8', 'replace').strip()
                if raw.startswith('{'):
                    doc = json.loads(raw)
                    err = self._frame_error(doc)
                    if err:
                        raise DriverError(self._said(err), status=502)
                    take(doc)
                    lines = []
                else:
                    lines = raw.splitlines()
            else:
                lines, ended = resp, False
            for raw in lines:
                line = (raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else raw).strip()
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if payload == '[DONE]':
                    ended = True
                    break
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                err = self._frame_error(chunk)
                if err:
                    if _TOOLS_REFUSED.search(err):
                        raise ToolsUnsupported()
                    if _NO_ROOM.search(err):
                        raise NoRoom(err, self.NO_ROOM)
                    raise DriverError(self._said(err), status=502)
                take(chunk)
        except (TimeoutError, OSError, ValueError, AttributeError) as e:
            _log_upstream(self.MANIFEST['id'], 'stream dropped', str(e), self.api_key())
            raise DriverError(CUT_OFF, status=502, upstream=503)
        if not (ended or finish) and (text or order):
            _log_upstream(self.MANIFEST['id'], 'stream dropped', 'it ended without finishing', self.api_key())
            raise DriverError(CUT_OFF, status=502, upstream=503)
        out = [calls[k] for k in order if calls[k]['function']['name']]
        for n, c in enumerate(out):
            c['id'] = c['id'] or 'call_%d' % n
        return {'text': ''.join(text), 'toolCalls': out, 'finish': finish,
                'inTokens': int(usage.get('prompt_tokens') or 0),
                'cachedTokens': int((usage.get('prompt_tokens_details') or {}).get('cached_tokens') or 0),
                'outTokens': int(usage.get('completion_tokens') or 0), 'cost': usage.get('cost')}

    def _said(self, err):
        """The backend's own sentence, with the key we hold taken out of it."""
        if _NO_ROOM.search(err):
            return self.NO_ROOM
        k = (self.api_key() or '').strip()
        if len(k) >= 8:
            err = err.replace(k, '<redacted>')
        return "%s: %s" % (self.MANIFEST['displayName'], err)


class ToolsUnsupported(Exception):
    """This model takes no tool list. The job can still be done in plain text."""


class _Rejected(Exception):
    def __init__(self, code, body):
        super().__init__(code)
        self.code, self.body = code, body or ''


# "registry.ollama.ai/… does not support tools", "No endpoints found that
# support tool use", "`tools` is not supported by this model" …
_TOOLS_REFUSED = re.compile(r'(tool|function.?call)[^\n]{0,80}(not|n.t|un)[ -]?(be )?(support|allow|available|enabled)'
                            r'|(not|n.t) support[^\n]{0,40}(tool|function)|no endpoints[^\n]{0,60}tool'
                            r'|enable-auto-tool-choice', re.I)
_GONE = re.compile(r'decommission|no longer (available|supported)|not[ _]found|does not exist|deprecated', re.I)
_NOT_CHAT = re.compile(r'embed|whisper|tts|dall-e|moderation|transcri|rerank|imagen|image|veo-|audio|realtime'
                       r'|guard|sora|aqa|computer-use|babbage|davinci', re.I)


def hang_up(hold):
    """End a turn that is still being read, from another thread. Closing the
    response would wait for the reader; shutting its socket makes it return."""
    resp = (hold or {}).get('resp')
    try:
        resp.fp.raw._sock.shutdown(socket.SHUT_RDWR)
    except Exception:
        pass


def _cloud_key(env_var):
    """A cloud provider's key: this process's env, else the one the boss saved
    (~/.hermes/.env). Without the second half a coworker on a saved key worked
    until the office restarted and then had "no API key configured"."""
    key = os.environ.get(env_var, '').strip()
    if key:
        return key
    from . import hermes   # late: hermes.py imports this module
    return hermes.saved_key(env_var)


class LMStudioDriver(OpenAICompatDriver):
    MANIFEST = {
        'id': 'lmstudio',
        'displayName': 'LM Studio',
        'sprite': 'coworker-local',
        'kind': 'http',
        'authMode': 'local-daemon',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'free-local',
    }
    DEFAULT_MODEL = 'local-model'

    def base_url(self):
        # LMSTUDIO_BASE_URL is what fleet provisioning injects for the managed
        # brain (see /health's `brain` field); localhost is the self-host norm.
        base = (self._base_override
                or os.environ.get('CAFRESOHQ_LMSTUDIO_URL', '').strip()
                or os.environ.get('LMSTUDIO_BASE_URL', '').strip()
                or 'http://localhost:1234/v1')
        return base.rstrip('/')

    def api_key(self):
        return self._key_override or os.environ.get('LMSTUDIO_API_KEY', '').strip()

    def _best_first(self, ids):
        """/v1/models names every model on the disk, in no useful order, so the
        first could be one this computer cannot even load. LM Studio's own list
        says which are in memory: those lead, and the ones that cannot chat go.
        Ahead of them all is the model whoever set up this office chose
        (LMSTUDIO_MODEL, as on Cafreso Linux): what happens to be in memory
        changes, and Home would start a job on whichever came first."""
        chosen = os.environ.get('LMSTUDIO_MODEL', '').strip()
        url = re.sub(r'/v\d+$', '', self.base_url()) + '/api/v0/models'
        try:
            req = urllib.request.Request(url, headers=self._headers(json_body=False))
            with urllib.request.urlopen(req, timeout=2) as r:
                rows = json.loads(r.read(1 << 20).decode('utf-8', 'replace')).get('data')
            info = {m['id']: m for m in (rows or []) if isinstance(m, dict) and m.get('id')}
        except Exception:
            info = {}       # an older LM Studio, or something else on that port
        ids = [i for i in ids if (info.get(i) or {}).get('type') not in ('embeddings', 'embedding')]
        return sorted(ids, key=lambda i: (i != chosen, (info.get(i) or {}).get('state') != 'loaded'))


class OllamaDriver(OpenAICompatDriver):
    MANIFEST = {
        'id': 'ollama',
        'displayName': 'Ollama',
        'sprite': 'coworker-local',
        'kind': 'http',
        'authMode': 'local-daemon',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'free-local',
    }
    DEFAULT_MODEL = 'llama3.1'
    # Ollama loads with 4,096 tokens on most computers, whatever the model can do.
    NO_ROOM = 'that model ran out of room — raise the context length in Ollama\'s settings'

    def base_url(self):
        # Ollama serves the OpenAI-compat surface under /v1.
        base = (self._base_override
                or os.environ.get('CAFRESOHQ_OLLAMA_URL', '').strip()
                or 'http://localhost:11434/v1')
        return base.rstrip('/')


class OpenRouterDriver(OpenAICompatDriver):
    MANIFEST = {
        'id': 'openrouter',
        'displayName': 'OpenRouter',
        'sprite': 'coworker-cloud',
        'kind': 'http',
        'authMode': 'api-key',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }
    # night_runner's zero-config default — keep the two in step.
    DEFAULT_MODEL = 'openrouter/free'

    def base_url(self):
        root = os.environ.get('CAFRESOHQ_OPENROUTER_URL', '').strip().rstrip('/')
        return self._base_override or (root or 'https://openrouter.ai') + '/api/v1'

    def api_key(self):
        return self._key_override or _cloud_key('OPENROUTER_API_KEY')


class GroqDriver(OpenAICompatDriver):
    MANIFEST = {
        'id': 'groq',
        'displayName': 'Groq',
        'sprite': 'coworker-cloud',
        'kind': 'http',
        'authMode': 'api-key',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }

    DEFAULT_MODEL = 'openai/gpt-oss-120b'         # same as hermes.PROVIDERS
    OLD_DEFAULT = 'llama-3.3-70b-versatile'       # shut down 2026-08-16, enterprise accounts aside

    def base_url(self):
        return self._base_override or 'https://api.groq.com/openai/v1'

    def api_key(self):
        return self._key_override or _cloud_key('GROQ_API_KEY')


class GeminiDriver(OpenAICompatDriver):
    """Gemini through Google's OpenAI-compat surface (API-key path). The id is
    'gemini-api' — 'gemini' stays reserved for the future gemini_cli driver,
    which is a different runtime (CLI agent vs plain chat API)."""
    MANIFEST = {
        'id': 'gemini-api',
        'displayName': 'Gemini (API)',
        'sprite': 'coworker-cloud',
        'kind': 'http',
        'authMode': 'api-key',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }

    DEFAULT_MODEL = 'gemini-3.8-flash'            # same as hermes.PROVIDERS
    OLD_DEFAULT = 'gemini-2.5-flash'              # Google keeps it for people who already used it

    def base_url(self):
        # The exact URL night_runner's _PROVIDER_ENDPOINTS uses — bootstrap
        # writers disagree on /v1beta vs /v1beta/openai, so this is pinned
        # here, never taken from a config file's base_url.
        return self._base_override or 'https://generativelanguage.googleapis.com/v1beta/openai'

    def api_key(self):
        return (self._key_override
                or _cloud_key('GOOGLE_API_KEY')
                or os.environ.get('GEMINI_API_KEY', '').strip())


class OpenAIDriver(OpenAICompatDriver):
    """OpenAI by API key. (A ChatGPT plan goes through the Codex driver.)

    The office's own key is kept under a CAFRESOHQ_ name, never OPENAI_API_KEY:
    exporting that one would quietly move a signed-in Codex off the member's
    plan and onto metered billing. An operator who set it themselves is read."""
    MANIFEST = {
        'id': 'openai',
        'displayName': 'OpenAI',
        'sprite': 'coworker-cloud',
        'kind': 'http',
        'authMode': 'api-key',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }

    def base_url(self):
        return self._base_override or 'https://api.openai.com/v1'

    def api_key(self):
        return (self._key_override or _cloud_key('CAFRESOHQ_OPENAI_KEY')
                or os.environ.get('OPENAI_API_KEY', '').strip())


class AnthropicDriver(OpenAICompatDriver):
    """Claude by API key, through Anthropic's OpenAI-compatible surface
    (platform.claude.com/docs → OpenAI SDK compatibility). Tools, streaming and
    usage are all supported there; prompt caching is not. A Claude plan goes
    through the claude-code driver, and for the same reason as OpenAIDriver the
    office's key is not kept as ANTHROPIC_API_KEY."""
    MANIFEST = {
        'id': 'anthropic-api',
        'displayName': 'Claude (API)',
        'sprite': 'coworker-cloud',
        'kind': 'http',
        'authMode': 'api-key',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }
    DEFAULT_MODEL = 'claude-sonnet-5-6'

    def base_url(self):
        return self._base_override or 'https://api.anthropic.com/v1'

    def api_key(self):
        return (self._key_override or _cloud_key('CAFRESOHQ_ANTHROPIC_KEY')
                or os.environ.get('ANTHROPIC_API_KEY', '').strip())

    def _headers(self, json_body=True):
        h = super()._headers(json_body)
        # The model list is the native endpoint, which reads these instead.
        if not json_body and self.api_key():
            h.pop('Authorization', None)
            h['x-api-key'] = self.api_key()
            h['anthropic-version'] = '2023-06-01'
        return h


class CustomDriver(OpenAICompatDriver):
    """Any other OpenAI-compatible address: vLLM, llama.cpp, Mistral, DeepSeek,
    Together, a company gateway. The host validates the address before saving."""
    MANIFEST = {
        'id': 'custom',
        'displayName': 'Another AI',
        'sprite': 'coworker-cloud',
        'kind': 'http',
        'authMode': 'custom',
        'models': [],
        'capabilities': {'streaming': True, 'tools': False,
                         'artifacts': False, 'workspaces': False},
        'costHint': 'metered',
    }

    def base_url(self):
        return (self._base_override or _cloud_key('CAFRESOHQ_CUSTOM_URL')).rstrip('/')

    def api_key(self):
        return self._key_override or _cloud_key('CAFRESOHQ_CUSTOM_KEY')

    def detect(self, probe_version=False):
        d = super().detect(probe_version)
        d['authenticated'] = bool(self.base_url())
        return d
