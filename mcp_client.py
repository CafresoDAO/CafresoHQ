"""Talking to a connector: a small MCP client. Standard library and on_windows.py only.

A connector is a program on this computer (`command`, over its own input and
output) or an address (`url`, over HTTP). Both speak MCP, in one of two eras:
up to 2025-11-25 a session starts with an `initialize` handshake; from
2026-07-28 there is none and every request says its version. A server is tried
with the handshake first, and one that refuses it is spoken to the new way.

    c = connect({'command': 'npx', 'args': [...], 'env': {...}}, cwd)
    c.tools                    [{name, description, inputSchema, annotations}]
    c.call(name, arguments)    (text, failed)
    c.close()

Nothing here decides what a coworker may do; that is coworker_kit.py.
"""
import base64
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import on_windows

LEGACY, MODERN = '2025-11-25', '2026-07-28'
ME = {'name': 'CafresoHQ', 'version': '1.0.0'}
START_S, CALL_S = 120, 180          # a first `npx` downloads the program
RESULT_MAX = 24000                  # characters of an answer handed to a brain
BODY_MAX = 8 << 20
TOOLS_MAX = 400
_SECRET_ENV = re.compile(r'KEY|TOKEN|SECRET|PASSW|CREDENTIAL|PRIVATE|OCI_|_AUTH|^CAFRESOHQ_', re.I)
_TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


class ConnectorError(Exception):
    """A sentence for the person: why this connector could not be used."""


class _Refused(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code, self.data = code, data


def connect(spec, cwd=None):
    c = (_Http(spec) if spec.get('url') else _Program(spec, cwd))
    try:
        c.open()
    except BaseException:
        c.close()
        raise
    return c


class _Connection(object):
    modern = False

    def __init__(self):
        self.tools, self.info = [], {}
        self._n, self._lock = 0, threading.Lock()

    def _next(self):
        with self._lock:
            self._n += 1
            return self._n

    def open(self):
        try:
            r = self._ask('initialize', {'protocolVersion': LEGACY, 'capabilities': {}, 'clientInfo': ME}, START_S)
            self.info = r.get('serverInfo') or {}
            self._agreed(str(r.get('protocolVersion') or LEGACY))
            self._tell('notifications/initialized')
        except _Refused:
            self.modern = True
            try:
                r = self._ask('server/discover', {}, START_S)
                self.info = (r.get('_meta') or {}).get('io.modelcontextprotocol/serverInfo') or {}
            except _Refused as e:
                raise ConnectorError('It answered, but not in a way this office understands: %s' % str(e)[:200])
        self.refresh()

    def _agreed(self, version):
        pass

    def refresh(self):
        out, cursor, seen = [], None, set()
        while len(out) < TOOLS_MAX:
            try:
                r = self._ask('tools/list', {'cursor': cursor} if cursor else {}, 60)
            except _Refused as e:
                if e.code == -32601:            # a connector with no tools at all
                    break
                raise ConnectorError('It would not list its tools: %s' % str(e)[:200])
            for t in r.get('tools') or []:
                if isinstance(t, dict) and isinstance(t.get('name'), str) and self._usable(t):
                    schema = t.get('inputSchema')
                    if not isinstance(schema, dict):
                        schema = {}
                    if not isinstance(schema.get('properties'), dict):
                        schema = dict(schema, properties={})
                    out.append({'name': t['name'], 'description': str(t.get('description') or t.get('title') or ''),
                                'inputSchema': dict(schema, type='object'),
                                'annotations': t.get('annotations') if isinstance(t.get('annotations'), dict) else {}})
            cursor = r.get('nextCursor')
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
        self.tools = out[:TOOLS_MAX]

    def _usable(self, tool):
        return True

    def call(self, name, arguments, timeout=CALL_S):
        try:
            r = self._ask('tools/call', {'name': name, 'arguments': arguments}, timeout)
        except _Refused as e:
            return 'It refused: %s' % str(e)[:2000], True
        if r.get('resultType') == 'input_required':
            return 'This tool wants to ask the person something while it works, which this office cannot show yet.', True
        parts = []
        for c in r.get('content') or []:
            if not isinstance(c, dict):
                continue
            if c.get('type') == 'text':
                parts.append(str(c.get('text') or ''))
            elif c.get('type') == 'resource' and isinstance(c.get('resource'), dict) and c['resource'].get('text'):
                parts.append(str(c['resource']['text']))
            elif c.get('type') == 'resource_link':
                parts.append('%s %s' % (c.get('name') or 'link', c.get('uri') or ''))
            else:
                parts.append('[%s, not shown]' % (c.get('type') or 'something else'))
        text = '\n'.join(p for p in parts if p)
        if not text and r.get('structuredContent') is not None:
            text = json.dumps(r['structuredContent'], ensure_ascii=False)
        if len(text) > RESULT_MAX:
            text = text[:RESULT_MAX] + '\n… %d more characters left out. Ask for less at a time.' % (len(text) - RESULT_MAX)
        return text or '(no answer text)', bool(r.get('isError'))

    def _message(self, method, params, mid=None):
        params = dict(params or {})
        if self.modern:
            params['_meta'] = {'io.modelcontextprotocol/protocolVersion': MODERN,
                               'io.modelcontextprotocol/clientInfo': ME,
                               'io.modelcontextprotocol/clientCapabilities': {}}
        m = {'jsonrpc': '2.0', 'method': method}
        if mid is not None:
            m['id'] = mid
        if params or mid is not None:
            m['params'] = params
        return m

    @staticmethod
    def _result(msg):
        if isinstance(msg.get('error'), dict):
            e = msg['error']
            raise _Refused(e.get('code'), str(e.get('message') or 'no reason given'), e.get('data'))
        return msg['result'] if isinstance(msg.get('result'), dict) else {}


# ── A program on this computer ───────────────────────────────────────────────
class _Program(_Connection):
    def __init__(self, spec, cwd):
        super().__init__()
        cmd = os.path.expanduser(str(spec.get('command') or ''))
        found = shutil.which(cmd)
        if not found:
            need = {'npx': ' It comes with Node.js, from nodejs.org.', 'uvx': ' It comes with uv, from docs.astral.sh/uv.',
                    'docker': ' It comes with Docker.'}.get(os.path.basename(cmd), '')
            raise ConnectorError('This connector needs %s, which is not on this computer.%s' % (cmd or 'a command', need))
        env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
        env.update({str(k): str(v) for k, v in (spec.get('env') or {}).items()})
        extra = on_windows.TOGETHER if os.name == 'nt' else {'start_new_session': True}
        self._waiting, self._words, self._write = {}, [], threading.Lock()
        try:
            self.p = subprocess.Popen([found, *map(str, spec.get('args') or [])], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra)
        except OSError as e:
            raise ConnectorError('%s could not start: %s' % (cmd, e.strerror or e))
        self._family = on_windows.keep_together(self.p) if os.name == 'nt' else None
        threading.Thread(target=self._read, daemon=True, name='connector').start()
        threading.Thread(target=self._hear, daemon=True, name='connector-log').start()

    def alive(self):
        return self.p.poll() is None

    def _hear(self):
        for line in self.p.stderr:
            self._words.append(line.decode('utf-8', 'replace').strip()[:300])
            del self._words[:-20]

    def _read(self):
        for line in self.p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if not isinstance(m, dict):
                continue
            if 'method' in m:
                if m.get('id') is not None:     # it asks us something; only a ping has an answer
                    self._send({'jsonrpc': '2.0', 'id': m['id'], **({'result': {}} if m['method'] == 'ping' else {
                        'error': {'code': -32601, 'message': 'not supported'}})})
                continue
            slot = self._waiting.pop(m.get('id'), None)
            if slot:
                slot['msg'] = m
                slot['done'].set()
        for slot in list(self._waiting.values()):
            slot['done'].set()

    def _send(self, msg):
        try:
            with self._write:
                self.p.stdin.write(json.dumps(msg).encode() + b'\n')
                self.p.stdin.flush()
        except (OSError, ValueError):
            pass                                # its end is noticed by whoever waits

    def _tell(self, method, params=None):
        self._send(self._message(method, params))

    def _ask(self, method, params, timeout):
        mid, slot = self._next(), {'done': threading.Event()}
        self._waiting[mid] = slot
        self._send(self._message(method, params, mid))
        until = time.time() + timeout
        while not slot['done'].wait(0.25):
            if not self.alive() and not slot['done'].wait(0.5):
                break
            if time.time() > until:
                self._waiting.pop(mid, None)
                self._tell('notifications/cancelled', {'requestId': mid, 'reason': 'timed out'})
                raise ConnectorError('It did not answer within %d seconds.' % timeout)
        if 'msg' not in slot:
            self._waiting.pop(mid, None)
            time.sleep(0.1)
            why = next((w for w in reversed(self._words) if re.search(r'error|not found|cannot|denied|missing|required', w, re.I)),
                       self._words[-1] if self._words else '')
            raise ConnectorError('It stopped by itself.' + (' It said: %s' % why if why else ''))
        return self._result(slot['msg'])

    def close(self):
        p = getattr(self, 'p', None)
        if p is None:
            return
        try:
            p.stdin.close()                     # the polite way to end one
            p.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            if os.name == 'nt':
                if p.poll() is None:
                    subprocess.run(['taskkill', '/F', '/T', '/PID', str(p.pid)], capture_output=True)
                family, self._family = self._family, None
                on_windows.end_family(family)           # also what outlived the program itself
            else:
                os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# ── An address ───────────────────────────────────────────────────────────────
class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the person's token to wherever it points."""

    def redirect_request(self, *a):
        return None


def _nearby(host):
    """On this computer or this network, where plain http is ordinary."""
    if host == 'localhost' or host.endswith('.localhost') or host.endswith('.local'):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def check_url(url):
    p = urllib.parse.urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise ConnectorError('That is not an address a connector can live at.')
    if p.scheme == 'http' and not _nearby(p.hostname):
        raise ConnectorError('Use an https address, so what your coworkers send cannot be read on the way.')
    return url


class _Http(_Connection):
    def __init__(self, spec):
        super().__init__()
        self.url = check_url(str(spec['url']))
        self.headers = {str(k): str(v) for k, v in (spec.get('headers') or {}).items()}
        self.session, self.version = '', ''
        handlers = [_NoRedirects()]
        if urllib.parse.urlsplit(self.url).hostname in ('127.0.0.1', 'localhost', '::1'):
            handlers.append(urllib.request.ProxyHandler({}))
        self._open = urllib.request.build_opener(*handlers).open

    def alive(self):
        return True

    def close(self):
        if self.session:
            try:
                self._open(urllib.request.Request(self.url, method='DELETE', headers={
                    **self.headers, 'Mcp-Session-Id': self.session}), timeout=5).close()
            except (OSError, ValueError):
                pass
            self.session = ''

    def _agreed(self, version):
        self.version = version

    def _usable(self, tool):
        try:
            _mirrored(tool.get('inputSchema'))
            return True
        except ValueError:
            return not self.modern

    def _tell(self, method, params=None):
        try:
            self._post(self._message(method, params), 30).close()
        except (_Refused, ConnectorError):
            pass

    def _ask(self, method, params, timeout, again=True):
        mid = self._next()
        msg = self._message(method, params, mid)
        try:
            r = self._post(msg, timeout)
        except _Refused as e:
            # The server forgot us, as it may. Say hello again, once.
            if e.code == 404 and self.session and again:
                self.session = ''
                self.open()
                return self._ask(method, params, timeout, False)
            raise
        with r:
            if method == 'initialize':
                self.session = r.headers.get('Mcp-Session-Id') or ''
            until = time.time() + timeout
            try:
                if 'text/event-stream' in (r.headers.get('content-type') or ''):
                    for m in _events(r, until):
                        if m.get('id') == mid and 'method' not in m:
                            return self._result(m)
                    raise ConnectorError('It hung up before it had answered.')
                raw = r.read(BODY_MAX + 1)
                if len(raw) > BODY_MAX:
                    raise ConnectorError('Its answer was too big.')
                m = json.loads(raw)
            except (socket.timeout, TimeoutError):
                raise ConnectorError('It did not answer within %d seconds.' % timeout)
            except OSError:
                raise ConnectorError('The connection dropped before it had answered.')
            except ValueError:
                raise ConnectorError('There is no connector at that address: it answered with something else.')
            if not isinstance(m, dict):
                raise ConnectorError('There is no connector at that address: it answered with something else.')
            return self._result(m)

    def _post(self, msg, timeout):
        h = {**self.headers, 'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
             'User-Agent': 'CafresoHQ'}
        if self.modern:
            h['MCP-Protocol-Version'], h['Mcp-Method'] = MODERN, msg['method']
            if msg['method'] == 'tools/call':
                h['Mcp-Name'] = _header(msg['params']['name'])
                schema = next((t['inputSchema'] for t in self.tools if t['name'] == msg['params']['name']), {})
                for path, name in _mirrored(schema):
                    v = msg['params'].get('arguments')
                    for step in path:
                        v = v.get(step) if isinstance(v, dict) else None
                    if v is not None:
                        h['Mcp-Param-' + name] = _header(v)
        elif self.version:
            h['MCP-Protocol-Version'] = self.version
        if self.session:
            h['Mcp-Session-Id'] = self.session
        try:
            return self._open(urllib.request.Request(self.url, data=json.dumps(msg).encode(), headers=h), timeout=timeout)
        except urllib.error.HTTPError as e:
            with e:
                body = e.read(20000)
            if e.code in (401, 403):
                raise ConnectorError('It wants to know who you are. Add an access token for it, from that service\'s own settings.'
                                     if not any(k.lower() == 'authorization' for k in self.headers)
                                     else 'It did not accept the access token.')
            if e.code in (301, 302, 303, 307, 308):
                raise ConnectorError('It has moved to another address. Add it again with the new one.')
            try:
                said = json.loads(body)
                if isinstance(said, dict) and isinstance(said.get('error'), dict):
                    self._result(said)
            except ValueError:
                pass
            if e.code == 429 or e.code >= 500:
                raise ConnectorError('It is not working right now (%d). Try again in a while.' % e.code)
            raise _Refused(e.code, 'it answered %d' % e.code)
        except (socket.timeout, TimeoutError):
            raise ConnectorError('It did not answer within %d seconds.' % timeout)
        except (OSError, ValueError):
            raise ConnectorError('Nothing answered at %s.' % urllib.parse.urlsplit(self.url).netloc)


def _events(r, until):
    """JSON-RPC messages out of a text/event-stream."""
    data, size = [], 0
    for line in r:
        size += len(line)
        if size > BODY_MAX:
            raise ConnectorError('Its answer was too big.')
        if time.time() > until:
            raise socket.timeout()
        line = line.decode('utf-8', 'replace').rstrip('\r\n')
        if line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
        elif not line and data:
            try:
                m = json.loads('\n'.join(data))
                for one in m if isinstance(m, list) else [m]:
                    if isinstance(one, dict):
                        yield one
            except ValueError:
                pass
            data = []


def _header(v):
    """A value as the 2026-07-28 transport wants it in a header."""
    v = ('true' if v else 'false') if isinstance(v, bool) else str(v)
    if re.fullmatch(r'[\x20-\x7e\t]*', v) and v == v.strip() and not (v.startswith('=?base64?') and v.endswith('?=')):
        return v
    return '=?base64?%s?=' % base64.b64encode(v.encode()).decode()


def _mirrored(schema, path=(), seen=None):
    """[(path, header)] for arguments a server wants copied into headers.
    ValueError when it asks for something the transport forbids."""
    out, seen = [], set() if seen is None else seen
    props = schema.get('properties') if isinstance(schema, dict) else None
    for k, s in (props.items() if isinstance(props, dict) else ()):
        if not isinstance(s, dict):
            continue
        if 'x-mcp-header' in s:
            name = s['x-mcp-header']
            if not isinstance(name, str) or not _TOKEN.match(name) or name.lower() in seen \
                    or s.get('type') not in ('string', 'integer', 'boolean'):
                raise ValueError(k)
            seen.add(name.lower())
            out.append((path + (k,), name))
        out += _mirrored(s, path + (k,), seen)
    return out
