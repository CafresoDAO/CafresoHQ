"""A small MCP client, for an office that does not have mcp_client.py yet.

Connectors speak MCP (modelcontextprotocol.io), as a program on this computer
or at an address. This asks one for its tools and calls them. cos/kit_connectors.py
uses the old office's fuller mcp_client.py when it is there and this when it
is not; both have the same shape:

    c = connect(spec, cwd)     spec: {'command', 'args', 'env'} or {'url', 'headers'}
    c.tools                    [{name, description, inputSchema, annotations}]
    c.info                     what the connector calls itself
    c.call(name, arguments)    -> (text, failed)
    c.alive(); c.close()

A connector program is started without the office's own keys in its
environment. Standard library only.
"""
import ipaddress
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request

ME = {'name': 'CafresoHQ', 'version': '2.0.0'}
VERSION = '2025-06-18'
START_S, CALL_S = 45, 300
RESULT_MAX = 24000
TOOLS_MAX = 400
_SECRET_ENV = re.compile(r'KEY|TOKEN|SECRET|PASSW|CREDENTIAL|PRIVATE|OCI_|_AUTH|^CAFRESOHQ_', re.I)


class ConnectorError(Exception):
    """Why a connector could not be used, as a sentence."""


class _Refused(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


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


def connect(spec, cwd=None):
    c = _Http(spec) if spec.get('url') else _Program(spec, cwd)
    try:
        c.open()
    except BaseException:
        c.close()
        raise
    return c


class _Connection(object):
    def __init__(self):
        self.tools, self.info = [], {}
        self._n, self._lock = 0, threading.Lock()

    def _next(self):
        with self._lock:
            self._n += 1
            return self._n

    def open(self):
        try:
            r = self._ask('initialize', {'protocolVersion': VERSION, 'capabilities': {}, 'clientInfo': ME}, START_S)
        except _Refused as e:
            raise ConnectorError('It answered, but not in a way this office understands: %s' % str(e)[:200])
        self.info = r.get('serverInfo') or {}
        self._tell('notifications/initialized')
        self.refresh()

    def refresh(self):
        out, cursor, seen = [], None, set()
        while len(out) < TOOLS_MAX:
            try:
                r = self._ask('tools/list', {'cursor': cursor} if cursor else {}, 60)
            except _Refused as e:
                if e.code == -32601:
                    break
                raise ConnectorError('It would not list its tools: %s' % str(e)[:200])
            for t in r.get('tools') or []:
                if isinstance(t, dict) and isinstance(t.get('name'), str):
                    schema = t.get('inputSchema') if isinstance(t.get('inputSchema'), dict) else {}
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

    def call(self, name, arguments, timeout=CALL_S):
        try:
            r = self._ask('tools/call', {'name': name, 'arguments': arguments}, timeout)
        except _Refused as e:
            return 'It refused: %s' % str(e)[:2000], True
        parts = []
        for c in r.get('content') or []:
            if not isinstance(c, dict):
                continue
            if c.get('type') == 'text':
                parts.append(str(c.get('text') or ''))
            elif c.get('type') == 'resource' and isinstance(c.get('resource'), dict) and c['resource'].get('text'):
                parts.append(str(c['resource']['text']))
            else:
                parts.append('[%s, not shown]' % (c.get('type') or 'something else'))
        text = '\n'.join(p for p in parts if p)
        if not text and r.get('structuredContent') is not None:
            text = json.dumps(r['structuredContent'], ensure_ascii=False)
        if len(text) > RESULT_MAX:
            text = text[:RESULT_MAX] + '\n… %d more characters left out. Ask for less at a time.' % (len(text) - RESULT_MAX)
        return text or '(no answer text)', bool(r.get('isError'))

    @staticmethod
    def _message(method, params, mid=None):
        m = {'jsonrpc': '2.0', 'method': method}
        if mid is not None:
            m['id'] = mid
        if params or mid is not None:
            m['params'] = params or {}
        return m

    @staticmethod
    def _result(msg):
        if isinstance(msg.get('error'), dict):
            e = msg['error']
            raise _Refused(e.get('code'), str(e.get('message') or 'no reason given'))
        return msg['result'] if isinstance(msg.get('result'), dict) else {}


class _Program(_Connection):
    def __init__(self, spec, cwd):
        _Connection.__init__(self)
        self._spec, self._cwd, self._p = spec, cwd, None
        self._answers, self._wlock = {}, threading.Lock()

    def open(self):
        command = shutil.which(self._spec['command']) or self._spec['command']
        env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
        env.update({str(k): str(v) for k, v in (self._spec.get('env') or {}).items()})
        try:
            self._p = subprocess.Popen([command] + [str(a) for a in self._spec.get('args') or []], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=self._cwd or None)
        except OSError:
            raise ConnectorError('The program %s could not be started. Is it installed on this computer?'
                                 % os.path.basename(str(self._spec['command'])))
        threading.Thread(target=self._hear, daemon=True, name='connector').start()
        _Connection.open(self)

    def alive(self):
        return self._p is not None and self._p.poll() is None

    def _hear(self):
        p = self._p
        try:
            for line in p.stdout:
                try:
                    msg = json.loads(line.decode('utf-8', 'replace'))
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if 'method' in msg and 'id' in msg:        # it asks us something: we offer nothing
                    self._send({'jsonrpc': '2.0', 'id': msg['id'], 'error': {'code': -32601, 'message': 'not offered'}})
                elif 'id' in msg:
                    q = self._answers.get(msg['id'])
                    if q is not None:
                        q.put(msg)
        except (OSError, ValueError):
            pass
        for q in list(self._answers.values()):
            q.put(None)

    def _send(self, msg):
        with self._wlock:
            try:
                self._p.stdin.write((json.dumps(msg) + '\n').encode('utf-8'))
                self._p.stdin.flush()
            except (OSError, ValueError):
                raise ConnectorError('The connector\'s program stopped.')

    def _tell(self, method, params=None):
        self._send(self._message(method, params))

    def _ask(self, method, params, timeout):
        mid = self._next()
        q = self._answers[mid] = queue.Queue()
        try:
            self._send(self._message(method, params, mid))
            try:
                msg = q.get(timeout=timeout)
            except queue.Empty:
                raise ConnectorError('The connector did not answer in time.')
            if msg is None:
                raise ConnectorError('The connector\'s program stopped before it answered.')
            return self._result(msg)
        finally:
            self._answers.pop(mid, None)

    def close(self):
        p, self._p = self._p, None
        if p is None:
            return
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass
        try:
            p.terminate()
            p.wait(3)
        except Exception:                           # noqa: BLE001
            try:
                p.kill()
            except OSError:
                pass


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class _Http(_Connection):
    def __init__(self, spec):
        _Connection.__init__(self)
        check_url(spec['url'])
        self._url, self._headers = spec['url'], dict(spec.get('headers') or {})
        self._session, self._open = None, True
        host = urllib.parse.urlsplit(self._url).hostname
        handlers = [_NoRedirects()] + ([urllib.request.ProxyHandler({})] if host in ('127.0.0.1', 'localhost', '::1') else [])
        self._opener = urllib.request.build_opener(*handlers)

    def alive(self):
        return self._open

    def close(self):
        self._open = False

    def _post(self, msg, timeout):
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream',
                   'MCP-Protocol-Version': VERSION, 'User-Agent': 'CafresoHQ'}
        headers.update(self._headers)
        if self._session:
            headers['Mcp-Session-Id'] = self._session
        req = urllib.request.Request(self._url, data=json.dumps(msg).encode('utf-8'), headers=headers, method='POST')
        try:
            with self._opener.open(req, timeout=timeout) as r:
                self._session = r.headers.get('Mcp-Session-Id') or self._session
                kind = (r.headers.get('Content-Type') or '').lower()
                if 'id' not in msg:
                    return None
                if 'text/event-stream' in kind:
                    data = []
                    for line in r:
                        line = line.decode('utf-8', 'replace').rstrip('\r\n')
                        if line.startswith('data:'):
                            data.append(line[5:].lstrip())
                        elif not line and data:
                            try:
                                got = json.loads('\n'.join(data))
                            except ValueError:
                                got = None
                            data = []
                            if isinstance(got, dict) and got.get('id') == msg['id']:
                                return got
                    raise ConnectorError('The connector stopped before it answered.')
                body = r.read(8 << 20)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise ConnectorError('The connector would not let us in. Check the access token.')
            if 300 <= e.code < 400:
                raise ConnectorError('The connector sent us to another address. Use the address it really lives at.')
            raise ConnectorError('The connector answered with a problem (%d).' % e.code)
        except (OSError, ValueError):
            raise ConnectorError('The connector could not be reached.')
        try:
            got = json.loads(body.decode('utf-8', 'replace'))
        except ValueError:
            raise ConnectorError('What answered at that address is not a connector.')
        if not isinstance(got, dict):
            raise ConnectorError('What answered at that address is not a connector.')
        return got

    def _tell(self, method, params=None):
        try:
            self._post(self._message(method, params), 30)
        except ConnectorError:
            pass

    def _ask(self, method, params, timeout):
        return self._result(self._post(self._message(method, params, self._next()), timeout) or {})
