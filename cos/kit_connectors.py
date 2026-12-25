"""Connectors: outside services a coworker may use (MCP servers).

    <state>/kit/connectors.json   connectors and their secrets, a file only the person's account can read
    <state>/kit/used.jsonl        one line for each use

The same two files, in the same shape, as coworker_kit.py keeps, so a connector
added here is there too. Three rules:

  · Only the person adds a connector and chooses which coworkers may use it.
  · A tool that says it only reads goes ahead. Any other asks the person first,
    until they say otherwise for that tool, and only while the tool is still
    the tool they said it for.
  · A token is pasted once, kept in that one file and never handed back: not to
    the page, not to an event, not to a log, not in an error.
"""
import hashlib
import json
import os
import pathlib
import re
import tempfile
import threading
import time
import urllib.parse

from .kit_files import Refused, _ck

try:
    import mcp_client as _mcp           # the old office's client, when it has landed
except Exception:                       # noqa: BLE001
    from . import kit_mcp as _mcp

IDLE_S = 15 * 60
HIDDEN_WORD = '(hidden)'


def _sha(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()


def _slug(text, most=20):
    return re.sub(r'[^a-z0-9]+', '-', str(text or '').lower()).strip('-')[:most].strip('-')


def _own_read_connector(text, token=''):
    import shlex
    text = text.strip()
    if not text:
        raise Refused('Paste the connector\'s address, command or settings.')
    if text[0] == '{' or re.match(r'"[^"]*"\s*:', text):
        try:
            doc = json.loads(text if text[0] == '{' else '{%s}' % text.rstrip(','))
        except ValueError:
            raise Refused('Those settings are not complete. Copy the whole block.')
        servers = doc.get('mcpServers') or doc.get('servers') or doc
        if isinstance(servers, dict) and ('command' in servers or 'url' in servers):
            servers = {'': servers}
        out = []
        for name, s in (servers.items() if isinstance(servers, dict) else ()):
            if not isinstance(s, dict) or not (isinstance(s.get('command'), str) or isinstance(s.get('url'), str)):
                continue
            if s.get('url'):
                spec = {'url': s['url'], 'headers': dict(s.get('headers') or {})}
            else:
                spec = {'command': s['command'], 'args': [str(a) for a in s.get('args') or []], 'env': dict(s.get('env') or {})}
            blank = [k for k, v in {**spec.get('env', {}), **spec.get('headers', {})}.items()
                     if re.search(r'<[^>]*>|\$\{|YOUR[_ -]|^\s*$|\.\.\.', str(v), re.I)]
            if blank:
                raise Refused('Fill in %s first: it still has the example\'s words in it.' % ', '.join(blank))
            out.append((name, spec))
        if not out:
            raise Refused('There is no connector in those settings.')
    elif re.match(r'https?://\S+$', text):
        out = [('', {'url': text, 'headers': {}})]
    else:
        try:
            parts = [w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w for w in shlex.split(text, posix=os.name != 'nt')]
        except ValueError:
            raise Refused('That command has a quote with no end.')
        env = {}
        while parts and re.match(r'[A-Za-z_]\w*=', parts[0]):
            k, v = parts.pop(0).split('=', 1)
            env[k] = v
        if not parts or re.search(r'[|;&<>`]|\$\(', text):
            raise Refused('Paste one plain command, like npx -y some-connector.')
        out = [('', {'command': parts[0], 'args': parts[1:], 'env': env})]
    named = []
    for name, spec in out:
        if token and spec.get('url'):
            spec['headers'] = {**{k: v for k, v in spec['headers'].items() if k.lower() != 'authorization'},
                               'Authorization': token if token.lower().startswith(('bearer ', 'basic ')) else 'Bearer ' + token}
        if spec.get('url'):
            try:
                _mcp.check_url(spec['url'])
            except _mcp.ConnectorError as e:
                raise Refused(str(e))
        named.append((name or _guess(spec), spec))
    return named


def _guess(spec):
    if spec.get('url'):
        host = [p for p in (urllib.parse.urlsplit(spec['url']).hostname or 'connector').split('.') if p not in ('www', 'mcp', 'api')]
        return (host[0] if len(host) < 3 else host[-2]).capitalize() if host else 'Connector'
    named = [a for a in spec['args'] if not a.startswith('-') and a not in ('run', 'exec', 'dlx', 'x')]
    last = re.split(r'[\\/]', (named or [spec['command']])[0])
    word = re.sub(r'@[\w.^~-]*$|\.(py|js|mjs|ts)$', '', last[-1])
    word = re.sub(r'^(mcp-server|server|mcp)-|-(mcp-server|mcp|server)$', '', word)
    if word in ('mcp', 'server', '') and len(last) > 1:
        word = last[-2].lstrip('@')
    return word.replace('-', ' ').replace('_', ' ').strip().capitalize() or 'Connector'


def read_connector(text, token=''):
    """[(name, spec)] out of what a person pasted: an address, a command, or a
    block of settings with mcpServers in it."""
    if _ck is None:
        return _own_read_connector(text, token)
    try:
        return _ck.read_connector(text, token)
    except _ck.Refused as e:
        said = str(e).rstrip('.')
        raise Refused(said[:1].upper() + said[1:] + '.')


def secrets_of(spec):
    """Every value in a connector's settings that must never be shown."""
    out = set()
    for v in list((spec.get('headers') or {}).values()) + list((spec.get('env') or {}).values()):
        v = str(v)
        if len(v) >= 6:
            out.add(v)
            if ' ' in v:                    # "Bearer abc": the token by itself too
                out.update(p for p in v.split() if len(p) >= 6)
    url = spec.get('url') or ''
    if url:
        p = urllib.parse.urlsplit(url)
        if p.password:
            out.add(p.password)
        for _k, vals in urllib.parse.parse_qs(p.query).items():
            out.update(v for v in vals if len(v) >= 6)
    args = spec.get('args') or []
    for i, a in enumerate(args):
        if re.search(r'(?i)(key|token|secret|passw|auth)', a):
            if '=' in a and len(a.split('=', 1)[1]) >= 6:
                out.add(a.split('=', 1)[1])
            elif a.startswith('-') and i + 1 < len(args) and len(args[i + 1]) >= 6:
                out.add(args[i + 1])
    return out


def where_of(spec):
    """Where a connector is, in a few words, with nothing secret in it."""
    if spec.get('url'):
        host = urllib.parse.urlsplit(spec['url']).hostname or 'an address'
        return 'this computer' if host in ('127.0.0.1', 'localhost', '::1') else host
    named = [a for a in spec.get('args') or [] if not a.startswith('-') and a not in ('run', 'exec', 'dlx', 'x') and '=' not in a]
    prog = os.path.basename(str(spec.get('command') or 'a program'))
    return ('%s %s' % (prog, os.path.basename(named[0].rstrip('/\\')) or named[0])) if named else prog


class Connectors(object):
    def __init__(self, state):
        self.dir = pathlib.Path(state) / 'kit'
        self._lock = threading.RLock()
        self._live, self._starting = {}, {}

    # ── the file ────────────────────────────────────────────────────────────
    def _load(self):
        try:
            doc = json.loads((self.dir / 'connectors.json').read_text('utf-8'))
            return doc if isinstance(doc, dict) else {}
        except FileNotFoundError:
            return {}
        # anything else is raised: a file that cannot be read is never saved over

    def _save(self, doc):
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), prefix='.connectors.json')      # made for the owner only
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, str(self.dir / 'connectors.json'))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def secrets(self):
        out = set()
        try:
            for c in self._load().values():
                out |= secrets_of(c.get('spec') or {})
        except (OSError, ValueError):
            pass
        return out

    def hush(self, text, more=()):
        """The text with every secret we hold taken out of it."""
        text = str(text)
        for s in sorted(set(self.secrets()) | set(m for m in more if m and len(m) >= 6), key=len, reverse=True):
            text = text.replace(s, HIDDEN_WORD)
        return text

    # ── rules ───────────────────────────────────────────────────────────────
    @staticmethod
    def rule(c, tool):
        rule = (c.get('rules') or {}).get(tool['name'])
        if rule == 'auto' and (c.get('seen') or {}).get(tool['name']) != _sha(json.dumps(tool, sort_keys=True)):
            return 'ask'                    # not the tool that was said yes to
        return rule or ('auto' if (tool.get('annotations') or {}).get('readOnlyHint') is True else 'ask')

    @staticmethod
    def may(c, who):
        """May this coworker ({'id', 'name'}) use this connector?"""
        return bool(c.get('on')) and (c.get('who') == 'all' or bool({who['id'], who['name']} & set(c.get('who') or [])))

    def rows(self, name_of=lambda i: i):
        """What the person's page shows. No secret is in it."""
        out = []
        for cid, c in self._load().items():
            spec = c.get('spec') or {}
            who = c.get('who')
            out.append({
                'id': cid, 'name': c.get('name') or cid, 'on': bool(c.get('on')),
                'who': 'all' if who == 'all' else [name_of(str(x)) for x in who or []],
                'kind': 'address' if spec.get('url') else 'program', 'where': where_of(spec),
                'has_token': bool(secrets_of(spec)), 'at': c.get('at') or 0, 'problem': self.hush(c.get('error') or ''),
                'tools': [{'name': t['name'], 'title': t['name'].replace('_', ' ').replace('-', ' '),
                           'about': self.hush((t.get('description') or '').split('\n')[0][:200]),
                           'rule': self.rule(c, t), 'reads': (t.get('annotations') or {}).get('readOnlyHint') is True}
                          for t in c.get('tools') or []]})
        out.sort(key=lambda r: r['name'].lower())
        return out

    def get(self, cid):
        c = self._load().get(cid)
        if c is None:
            raise Refused('That connector is not here any more.')
        return c

    # ── the open line ───────────────────────────────────────────────────────
    def _connection(self, cid, spec):
        with self._lock:
            gate = self._starting.setdefault(cid, threading.Lock())
        with gate:
            held = self._live.get(cid)
            if held and held[2] == spec and held[0].alive():
                held[1] = time.time()
                return held[0]
            if held:
                self._live.pop(cid, None)
                held[0].close()
            cwd = self.dir / 'work' / cid
            cwd.mkdir(parents=True, exist_ok=True)
            try:
                conn = _mcp.connect(spec, str(cwd))
            except _mcp.ConnectorError as e:
                raise Refused(self.hush(str(e), secrets_of(spec)))
            except Exception:                   # noqa: BLE001 - never the exception's own words: they may hold the address
                raise Refused('The connector could not be reached.')
            with self._lock:
                self._live[cid] = [conn, time.time(), spec]
                doc = self._load()
                if cid in doc and doc[cid].get('tools') != conn.tools:
                    doc[cid]['tools'] = conn.tools
                    self._save(doc)
            return conn

    def hang_up(self, cid=None):
        for c in ([cid] if cid else list(self._live)):
            held = self._live.pop(c, None)
            if held:
                try:
                    held[0].close()
                except Exception:               # noqa: BLE001
                    pass

    def tidy(self):
        for cid, held in list(self._live.items()):
            if time.time() - held[1] > IDLE_S:
                self.hang_up(cid)

    # ── what the person does ────────────────────────────────────────────────
    def add(self, src, token='', who='all'):
        """`src` is whatever the connector's own page says to use. Nothing is
        kept unless the connector answers. -> ([id], [what went wrong])"""
        added, wrong = [], []
        for name, spec in read_connector(str(src or ''), str(token or '').strip()):
            with self._lock:
                doc = self._load()
                cid = n = _slug(name) or 'connector'
                i = 2
                while cid in doc:
                    cid, i = '%s-%d' % (n, i), i + 1
            try:
                conn = self._connection(cid, spec)
            except Refused as e:
                wrong.append('%s: %s' % (name, e))
                continue
            with self._lock:
                doc = self._load()
                doc[cid] = {'name': str(conn.info.get('title') or '')[:40] or name, 'spec': spec, 'tools': conn.tools,
                            'who': 'all' if who == 'all' else [str(x) for x in who or []],
                            'on': True, 'rules': {}, 'seen': {}, 'at': int(time.time() * 1000)}
                self._save(doc)
            added.append(cid)
        if wrong and not added:
            raise Refused(self.hush(' '.join(wrong) if len(wrong) > 1 else wrong[0].split(': ', 1)[1], [token]))
        return added, [self.hush(w, [token]) for w in wrong]

    def change(self, cid, **what):
        """who= | on= | (tool=, rule=) | token="""
        with self._lock:
            doc = self._load()
            c = doc.get(cid)
            if c is None:
                raise Refused('That connector is not here any more.')
            if 'who' in what:
                c['who'] = 'all' if what['who'] == 'all' else [str(x) for x in what['who'] or []]
            if 'on' in what:
                c['on'] = bool(what['on'])
            if 'rule' in what:
                tool = next((t for t in c.get('tools') or [] if t['name'] == what.get('tool')), None)
                if tool is None or what['rule'] not in ('auto', 'ask', 'off'):
                    raise Refused('That tool is not there any more.')
                c.setdefault('rules', {})[tool['name']] = what['rule']
                c.setdefault('seen', {})[tool['name']] = _sha(json.dumps(tool, sort_keys=True))
            if 'token' in what:
                token = str(what['token'] or '').strip()
                if not c['spec'].get('url'):
                    raise Refused('This connector is a program, and its keys are part of its settings. Remove it and add it again with the new settings.')
                if not token:
                    raise Refused('Paste the new access token.')
                c['spec']['headers'] = {**{k: v for k, v in (c['spec'].get('headers') or {}).items() if k.lower() != 'authorization'},
                                        'Authorization': token if token.lower().startswith(('bearer ', 'basic ')) else 'Bearer ' + token}
            self._save(doc)
        if 'token' in what or what.get('on') is False:
            self.hang_up(cid)
        return c

    def remove(self, cid):
        with self._lock:
            doc = self._load()
            if doc.pop(cid, None) is None:
                raise Refused('That connector is not here any more.')
            self._save(doc)
        self.hang_up(cid)

    def check(self, cid):
        """Ask it for its tools again. -> '' or what is wrong."""
        c = self.get(cid)
        self.hang_up(cid)
        problem = ''
        try:
            self._connection(cid, c['spec'])
        except Refused as e:
            problem = str(e)
        with self._lock:
            doc = self._load()
            if cid in doc:
                doc[cid]['error'] = problem
                self._save(doc)
        return problem

    # ── what a coworker does ────────────────────────────────────────────────
    def find(self, who, connector, tool):
        """(id, connector, tool, rule) for a coworker's call, or Refused."""
        want = str(connector or '').strip().lower()
        for cid, c in self._load().items():
            if want not in (cid.lower(), str(c.get('name') or '').lower()):
                continue
            if not self.may(c, who):
                raise Refused('%s has not been given %s.' % (who['name'] or 'That coworker', c.get('name') or 'that connector'))
            t = next((t for t in c.get('tools') or [] if t['name'] == tool), None)
            if t is None:
                raise Refused('%s has no tool called %s.' % (c.get('name') or 'That connector', str(tool)[:64]))
            rule = self.rule(c, t)
            if rule == 'off':
                raise Refused('That tool is switched off.')
            return cid, c, t, rule
        raise Refused('There is no connector called %s.' % str(connector)[:40])

    def call(self, cid, c, tool, args):
        """-> (text, failed). The text never has one of our secrets in it."""
        conn = self._connection(cid, c['spec'])
        now = next((t for t in conn.tools if t['name'] == tool['name']), None)
        if now != tool:                 # it changed between the question and the act
            raise Refused('That tool has just changed. Look at it again before using it.')
        try:
            text, failed = conn.call(tool['name'], args if isinstance(args, dict) else {})
        except _mcp.ConnectorError as e:
            raise Refused(self.hush('%s is not working. %s' % (c.get('name') or 'The connector', e)))
        held = self._live.get(cid)
        if held:
            held[1] = time.time()
        return self.hush(text), failed

    def record(self, coworker, tool, how, failed):
        """One line for each use, in the shape coworker_kit writes."""
        path = self.dir / 'used.jsonl'
        try:
            with self._lock:
                self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                if path.exists() and path.stat().st_size > 2_000_000:
                    os.replace(str(path), str(path.with_suffix('.1.jsonl')))
                with open(str(path), 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'at': int(time.time() * 1000), 'agent': coworker, 'tool': tool,
                                        'how': how, 'ok': not failed}) + '\n')
        except OSError:
            pass

    def used(self, most=200):
        """The newest uses, newest first: [{at, coworker, connector, tool, ok}]"""
        try:
            with open(str(self.dir / 'used.jsonl'), 'rb') as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200_000))
                lines = f.read().decode('utf-8', 'replace').splitlines()[-most:]
        except OSError:
            return []
        names, out = {cid: c.get('name') or cid for cid, c in self._load().items()}, []
        for line in reversed(lines):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            cid, _, tool = str(r.get('tool') or '').partition('__')
            if not tool:
                continue
            out.append({'at': r.get('at') or 0, 'coworker': str(r.get('agent') or ''), 'connector': names.get(cid, cid),
                        'tool': tool.replace('_', ' '), 'ok': bool(r.get('ok'))})
        return out
