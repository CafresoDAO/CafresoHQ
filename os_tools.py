"""Computer tools: what a coworker may do on the machine the office runs on.

One set of tools for every brain. A brain that only writes text reaches them
through the office's [COMPUTER: ...] marker, and one that speaks MCP through
os_mcp.py. Both arrive at OsTools.call(), so the rules cannot differ by brain.

Every call lands in one of three places:

    does it now     looking around, and work inside the coworker's own folder,
                    with no internet
    asks first      anything that leaves that folder, goes online, installs,
                    stops a program, changes a setting, or deletes. The person
                    sees what will run, not the coworker's account of it.
    never           hidden folders in the home folder (sign-ins, keys, browser
                    profiles, start-up files), the office's own files, and
                    anything needing root without the person's own password

The kernel enforces the folders and the network; see os_sandbox.py.

An owner can tighten this in <state>/os-policy.json, for example
    {"commands": "ask", "packages": "off"}
Groups are files, commands, programs, packages and settings. There is no value
that loosens anything. Every call is written to <state>/os-audit.jsonl.

Standard library only.
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

import os_sandbox
from os_sandbox import SandboxError

GROUPS = ('files', 'commands', 'programs', 'packages', 'settings')
_AUDIT_CAP = 5_000_000
_NPM_NAME = re.compile(r'(@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*(@[\w.^~-]+)?', re.A)
_PIP_NAME = re.compile(r'[A-Za-z0-9][\w.-]*(\[[\w,-]+\])?(==[\w.]+)?', re.A)
# apt reads a trailing minus as "remove this instead".
_APT_NAME = re.compile(r'[a-z0-9][a-z0-9+.-]*[a-z0-9+]', re.A)
_INSTALL_HOSTS = {'npm': ('registry.npmjs.org',),
                  'pip': ('pypi.org', 'files.pythonhosted.org')}

# A pause before the obvious ways to lose work inside the folder. This is a
# courtesy and easy to get around; the cage is what holds.
_DESTRUCTIVE = re.compile(
    r'\brm\s+(-\w+\s+)*-\w*[rR]|\bgit\s+(reset\s+--hard|clean\b|checkout\s+--\s)|'
    r'\bfind\b.*-delete\b|\bshred\b|\bdd\b.*\bof=|\btruncate\b|\brsync\b.*--delete')

# Stopping one of these ends the person's session or the office itself.
_KEEP_RUNNING = frozenset((
    'systemd', 'Xvfb', 'Xorg', 'Xwayland', 'obsidian-screen', 'xfce4-session',
    'xfwm4', 'xfsettingsd', 'dbus-daemon', 'dbus-run-session', 'pulseaudio',
    'pipewire', 'start.sh', 'cafreso-office'))


class Refused(Exception):
    """A plain sentence for the coworker: this will not be done."""


class Plan:
    """One checked call. `ask` is why the person must say yes, or ''."""

    def __init__(self, run, ask='', summary='', shown=None):
        self.run, self.ask = run, ask
        self.summary, self.shown = summary, shown


def _obj(required=(), **props):
    return {'type': 'object', 'properties': props, 'required': list(required),
            'additionalProperties': False}


def _s(description, **kw):
    return {'type': 'string', 'description': description, **kw}


_PATH = 'Relative to your working folder, or absolute, or starting with ~/.'

# name -> (group, only looks?, description, schema)
TOOLS = {
    'system_info': ('programs', True,
        'The machine: system version, processor, memory, disk space, and which computer tools work here.',
        _obj()),
    'list_folder': ('files', True, 'What is in a folder.',
        _obj(path=_s(_PATH + ' Leave out for your working folder.'))),
    'read_file': ('files', True, 'Read a text file, up to 2,000 lines at a time.',
        _obj(('path',), path=_s(_PATH),
             start_line={'type': 'integer', 'minimum': 1},
             line_count={'type': 'integer', 'minimum': 1, 'maximum': 2000})),
    'search_files': ('files', True,
        'Find files by name, by the text inside them, or both. Ignores capitals.',
        _obj(path=_s('Folder to look in. ' + _PATH), name=_s('File name pattern, such as *.pdf'),
             text=_s('Text to find inside files'))),
    'write_file': ('files', False,
        'Create a file or replace all of it. Asks the person first outside your working folder.',
        _obj(('path', 'content'), path=_s(_PATH), content=_s('The whole file'))),
    'edit_file': ('files', False,
        'Replace exact text in a file. Asks the person first outside your working folder.',
        _obj(('path', 'old_text', 'new_text'), path=_s(_PATH), old_text=_s('Exact text to replace', minLength=1),
             new_text=_s('What to put there'), replace_all={'type': 'boolean'})),
    'move_files': ('files', False,
        'Move or rename files and folders, up to 200 in one go. Never replaces anything. Asks the '
        'person first unless everything stays in your working folder, so send a whole tidy-up as one call.',
        _obj(('moves',), moves={'type': 'array', 'minItems': 1, 'maxItems': 200, 'items': _obj(
            ('from', 'to'), **{'from': _s(_PATH), 'to': _s('The full new path, including the name')})})),
    'delete_files': ('files', False, 'Move files or folders to the Trash. Always asks the person first.',
        _obj(('paths',), paths={'type': 'array', 'minItems': 1, 'maxItems': 200, 'items': _s(_PATH)})),
    'run_command': ('commands', False,
        'Run a bash command in your working folder. It can write only there and in $TMPDIR (not /tmp), '
        'cannot open the rest of the home folder, and has no network, not even localhost. Set online to '
        'reach public websites; that always asks the person first. Everything it starts is stopped when it ends.',
        _obj(('command',), command=_s('The command', minLength=1),
             online={'type': 'boolean', 'description': 'Allow public websites. Asks the person first.'},
             timeout_seconds={'type': 'integer', 'minimum': 1, 'maximum': 600})),
    'list_programs': ('programs', True, 'Programs running in this account, busiest in memory first.', _obj()),
    'stop_program': ('programs', False, 'Ask a running program to quit. Always asks the person first.',
        _obj(('pid',), pid={'type': 'integer', 'minimum': 2})),
    'install_package': ('packages', False,
        'Install a package. npm and pip packages go in a private place that only your run_command sees. '
        'apt installs for the whole computer and needs the person\'s password. Always asks the person first.',
        _obj(('manager', 'name'), manager=_s('Which kind', enum=['npm', 'pip', 'apt']),
             name=_s('Package name, optionally with a version: left-pad@1.3.0, requests==2.32.0'))),
    'change_setting': ('settings', False,
        'Change a desktop setting. Always asks the person first. wallpaper: an image path. '
        'text_size: 8 to 16. dock_icon_size: 32 to 64. volume: 0 to 100. do_not_disturb: on or off.',
        _obj(('setting', 'value'),
             setting=_s('Which', enum=['wallpaper', 'text_size', 'dock_icon_size', 'volume', 'do_not_disturb']),
             value=_s('The new value'))),
}


def _check(schema, value, where='the request'):
    """The small part of JSON Schema that TOOLS uses."""
    kind = schema['type']
    ok = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'integer': int}[kind]
    if not isinstance(value, ok) or (kind == 'integer' and isinstance(value, bool)):
        raise Refused(f'{where} should be {"an" if kind[0] in "aio" else "a"} {kind}')
    if kind == 'object':
        for k in schema['required']:
            if k not in value:
                raise Refused(f'{k} is missing')
        for k, v in value.items():
            if k not in schema['properties']:
                raise Refused(f'{k[:40]!r} is not something this tool takes')
            _check(schema['properties'][k], v, k)
    elif kind == 'array':
        if not schema['minItems'] <= len(value) <= schema['maxItems']:
            raise Refused(f'{where} takes {schema["minItems"]} to {schema["maxItems"]} items')
        for v in value:
            _check(schema['items'], v, f'each of {where}')
    elif kind == 'integer':
        if value < schema.get('minimum', value) or value > schema.get('maximum', value):
            raise Refused(f'{where} is out of range')
    elif kind == 'string':
        if '\0' in value or len(value) < schema.get('minLength', 0):
            raise Refused(f'{where} is empty or has a character that is not allowed')
        if 'enum' in schema and value not in schema['enum']:
            raise Refused(f'{where} should be one of: {", ".join(schema["enum"])}')


def switched_on(environ=os.environ):
    """On by default on Cafreso Linux, off elsewhere; the variable decides."""
    raw = environ.get('CAFRESOHQ_OS_TOOLS', '').strip().lower()
    if raw:
        return raw in ('1', 'true', 'yes', 'on')
    return sys.platform == 'linux' and os.path.exists('/etc/cafreso-release')


def _size(n):
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if n < 1000 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'bytes' else f'{n:.1f} {unit}'
        n /= 1000


def _quiet(argv, timeout=20):
    """Run one of our own fixed commands. (worked, first line of output)."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False, ''
    return p.returncode == 0, ((p.stdout if p.returncode == 0 else p.stderr or p.stdout).strip())


class OsTools:
    """allowed_dirs  folders the owner opened to the office
    state_dir     the office's own records; never readable by a coworker
    app_dir       the office's code; same
    submit(payload) -> entry with 'id', 'event', 'decision', 'reason'
    withdraw(id)    forget a decided request"""

    def __init__(self, allowed_dirs, state_dir, app_dir, submit, withdraw):
        self.home = pathlib.Path(os.path.realpath(os.path.expanduser('~')))
        self.allowed = [pathlib.Path(d).resolve() for d in allowed_dirs]
        self.state = pathlib.Path(state_dir).resolve()
        self.off_limits = [self.state, pathlib.Path(app_dir).resolve()]
        self._submit, self._withdraw = submit, withdraw
        self._waiting = {}
        self._lock = threading.Lock()
        self._audit_lock = threading.Lock()
        self._running = threading.BoundedSemaphore(4)

    # ── Status and rules ────────────────────────────────────────────────────
    def problem(self):
        return os_sandbox.problem() or (
            '' if self.allowed else 'no folder has been opened to coworkers')

    def _rule(self, group):
        """'normal', 'ask' or 'off'. A policy that cannot be read asks."""
        try:
            policy = json.loads((self.state / 'os-policy.json').read_text('utf-8'))
            rule = policy.get(group, 'normal')
        except FileNotFoundError:
            return 'normal'
        except (OSError, ValueError, AttributeError):
            return 'ask'
        return rule if rule in ('normal', 'off') else 'ask'

    def listing(self):
        """The tools, in MCP's shape, which is also plain JSON Schema."""
        out = []
        for name, (group, looks, text, schema) in TOOLS.items():
            if self._rule(group) != 'off':
                out.append({'name': name, 'description': text, 'inputSchema': schema,
                            'annotations': {'readOnlyHint': looks,
                                            'destructiveHint': not looks}})
        return out

    # ── Paths ───────────────────────────────────────────────────────────────
    def _private(self, p):
        if any(p == d or d in p.parents for d in self.off_limits):
            return True
        try:
            rel = p.relative_to(self.home)
        except ValueError:
            return False
        return bool(rel.parts) and rel.parts[0].startswith('.')

    def _open_to_us(self, p):
        return any(p == d or d in p.parents for d in self.allowed)

    def path(self, raw, base):
        """Where `raw` really leads, links followed, or Refused."""
        raw = raw.strip()
        if not raw:
            raise Refused('the path is empty')
        p = pathlib.Path(self.home, raw[2:]) if raw.startswith('~/') else \
            self.home if raw == '~' else pathlib.Path(base, raw)
        try:
            p = p.resolve()
        except (OSError, RuntimeError):
            raise Refused('that path does not lead anywhere')
        if self._private(p):
            raise Refused('that is private: hidden folders in the home folder and the '
                          'office\'s own files are closed to coworkers')
        if not self._open_to_us(p):
            raise Refused('that is outside the folders the person opened to this office')
        return p

    def _entry(self, raw, base):
        """Like path(), for moving or deleting: a link means the link itself."""
        raw = raw.strip()
        name = os.path.basename(raw.rstrip('/'))
        if name in ('', '.', '..', '~'):
            raise Refused('name the file or folder itself')
        p = self.path(os.path.dirname(raw.rstrip('/')) or '.', base) / name
        if self._private(p) or not self._open_to_us(p) or p in self.allowed:
            raise Refused('that is not open to coworkers')
        # Moving a parent of something private would move the private thing.
        if any(p in d.parents for d in [*self.off_limits, *self.allowed]):
            raise Refused('that folder holds something coworkers may not touch')
        return p

    def workspace(self, cwd=''):
        """The coworker's folder. Never the whole home folder, nor one that has
        the office's own files somewhere inside it."""
        if cwd:
            try:
                p = self.path(cwd, self.allowed[0])
                if p.is_dir() and not any(self._inside(d, p) for d in [self.home, *self.off_limits]):
                    return p
            except Refused:
                pass
        p = self.allowed[0] / 'Workspace'
        p.mkdir(exist_ok=True)
        p = p.resolve()
        if self._private(p) or not self._open_to_us(p) \
                or any(self._inside(d, p) for d in [self.home, *self.off_limits]):
            raise Refused('the Workspace folder leads somewhere coworkers may not go')
        return p

    @staticmethod
    def _inside(p, folder):
        return p == folder or folder in p.parents

    @staticmethod
    def _existing(p):
        """The nearest folder on the way to p that is already there."""
        while not p.is_dir():
            p = p.parent
        return p

    def _tilde(self, p):
        try:
            rel = pathlib.Path(p).relative_to(self.home)
            return '~/' + str(rel) if rel.parts else '~'
        except ValueError:
            return str(p)

    # ── Calling ─────────────────────────────────────────────────────────────
    def call(self, name, args, agent='', cwd=''):
        """{'ok', 'result', 'failed'} now, or {'pending': id} while the person
        decides; then wait(id)."""
        agent = str(agent or 'a coworker')[:60]
        try:
            if self.problem():
                raise Refused(self.problem())
            if name not in TOOLS:
                raise Refused(f'there is no tool called {str(name)[:40]!r}. There are: {", ".join(TOOLS)}')
            group, looks, _, schema = TOOLS[name]
            rule = self._rule(group)
            if rule == 'off':
                raise Refused(f'the person has switched {group} off for coworkers')
            _check(schema, args)
            ws = self.workspace(cwd)
            plan = getattr(self, '_do_' + name)(ws, **{
                ('source' if k == 'from' else k): v for k, v in args.items()})
        except (Refused, SandboxError) as e:
            self._audit(agent, name, args, 'refused', str(e))
            return {'ok': True, 'failed': True, 'result': f'Not done: {e}.'}
        if rule == 'ask' and not plan.ask:
            plan.ask = 'you asked to approve this kind of thing'
            plan.summary = plan.summary or name.replace('_', ' ')
        if not plan.ask:
            return self._finish(agent, name, args, plan, 'automatic')
        entry = self._submit({
            'tool': 'This computer', 'agent': agent, 'cwd': str(ws),
            'summary': f'{plan.summary} ({plan.ask})',
            'input': plan.shown if plan.shown is not None else args})
        entry['lastPoll'] = time.time()
        with self._lock:
            self._waiting[entry['id']] = (entry, agent, name, args, plan)
        return {'ok': True, 'pending': entry['id']}

    def wait(self, wid, timeout=25):
        """The outcome of a pending call. What runs is what was checked and
        shown when it was asked, and only while the coworker is still here."""
        with self._lock:
            held = self._waiting.get(wid)
        if held is None:
            return {'ok': False, 'error': 'nothing is waiting under that id'}
        entry, agent, name, args, plan = held
        entry['lastPoll'] = time.time()
        if not entry['event'].wait(timeout):
            entry['lastPoll'] = time.time()
            return {'ok': True, 'pending': wid}
        with self._lock:
            if self._waiting.pop(wid, None) is None:
                return {'ok': False, 'error': 'that was already answered'}
        self._withdraw(wid)
        if entry['decision'] != 'allow':
            why = entry['reason'] or 'the person said no'
            self._audit(agent, name, args, 'declined', why)
            return {'ok': True, 'failed': True,
                    'result': f'Not done: {why}. Do not try to get the same result another way.'}
        return self._finish(agent, name, args, plan, 'approved')

    def forget_stale(self):
        """Drop requests whose coworker has gone. The tray entry is the caller's."""
        with self._lock:
            for wid in [w for w, h in self._waiting.items()
                        if h[0]['event'].is_set() and time.time() - h[0]['lastPoll'] > 90]:
                del self._waiting[wid]

    def _finish(self, agent, name, args, plan, how):
        if not self._running.acquire(timeout=30):
            self._audit(agent, name, args, how, 'busy')
            return {'ok': True, 'failed': True,
                    'result': 'Not done: four other computer tasks are running. Try again shortly.'}
        try:
            out = plan.run()
            text, failed = out if isinstance(out, tuple) else (out, False)
        except (Refused, SandboxError) as e:
            text, failed = f'Not done: {e}.', True
        except Exception as e:      # noqa: BLE001 - the log has the detail
            sys.stderr.write(f'[os] {name}: {type(e).__name__}: {e}\n')
            text, failed = 'Not done: something went wrong. The office log says what.', True
        finally:
            self._running.release()
        self._audit(agent, name, args, how, text if failed else 'done')
        return {'ok': True, 'failed': failed, 'result': text}

    def _audit(self, agent, name, args, how, outcome):
        def short(v):
            if isinstance(v, str) and len(v) > 500:
                return {'length': len(v), 'sha256': hashlib.sha256(v.encode('utf-8', 'replace')).hexdigest()}
            if isinstance(v, dict):
                return {k: short(x) for k, x in v.items()}
            return [short(x) for x in v] if isinstance(v, list) else v
        line = json.dumps({'at': round(time.time(), 3), 'agent': agent, 'tool': str(name)[:40],
                           'args': short(args), 'how': how, 'outcome': str(outcome)[:300]})
        path = self.state / 'os-audit.jsonl'
        try:
            with self._audit_lock:
                self.state.mkdir(parents=True, exist_ok=True)
                if path.exists() and path.stat().st_size > _AUDIT_CAP:
                    os.replace(path, path.with_suffix('.1.jsonl'))
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
        except OSError as e:
            sys.stderr.write(f'[os] could not write the record: {e}\n')

    @staticmethod
    def _op(op, **kw):
        out = os_sandbox.file_op(op, **kw)
        if 'error' in out and not out.get('moved'):
            raise Refused(out['error'])
        return out

    # ── Files ───────────────────────────────────────────────────────────────
    def _do_list_folder(self, ws, path='.'):
        p = self.path(path, ws)

        def run():
            out = self._op('list', ro=[p], path=str(p), hidden=p != self.home)
            rows = [f'{e["name"]}{"/" if e["type"] == "folder" else ""}'
                    + ('' if e['type'] == 'folder' else f'  {_size(e["size"])}')
                    + f'  {time.strftime("%Y-%m-%d %H:%M", time.localtime(e["modified"]))}'
                    + ('  (link)' if e['type'] == 'link' else '') for e in out['entries']]
            if out['more']:
                rows.append(f'…and {out["more"]} more')
            return f'{self._tilde(p)}:\n' + ('\n'.join(rows) or '(empty)')
        return Plan(run)

    def _do_read_file(self, ws, path, start_line=1, line_count=2000):
        p = self.path(path, ws)

        def run():
            out = self._op('read', ro=[p], path=str(p), start=start_line, count=line_count)
            tail = f'\n…(lines {out["from"]} to {out["to"]} of {out["lines"]})' if out['more'] else ''
            return (out['text'] or '(empty file)') + tail
        return Plan(run)

    def _do_search_files(self, ws, path='.', name='', text=''):
        if not (name or text):
            raise Refused('give a name or some text to look for')
        p = self.path(path, ws)

        def run():
            # The home folder itself is searched one visible folder at a time,
            # so the hidden ones are never opened to the search at all.
            roots = [p]
            if any(self._inside(d, p) for d in [self.home, *self.off_limits]):
                roots = [c for c in sorted(p.iterdir()) if not c.is_symlink() and c.is_dir()
                         and not self._private(c) and not any(self._inside(d, c) for d in self.off_limits)
                         and c not in (self.home, *self.home.parents)]
            out = self._op('search', ro=roots, roots=[str(r) for r in roots], name=name, text=text)
            rows = [self._tilde(h['path']) + (f':{h["line"]}: {h["text"]}' if 'line' in h else '')
                    for h in out['hits']]
            if not out['complete']:
                rows.append('…(stopped early; there may be more, so narrow the search)')
            return '\n'.join(rows) or 'Nothing found.'
        return Plan(run)

    def _change(self, ws, p, verb, run, shown):
        """A change to file p: free inside the working folder, asked outside."""
        if self._inside(p, ws):
            return Plan(lambda: run([ws]))
        folder = self._existing(p.parent)

        def later():
            # Same question as before, asked again now that time has passed.
            if self.path(str(p), ws) != p:
                raise Refused('that path leads somewhere else now')
            return run([folder])
        return Plan(later, 'outside its working folder', f'{verb} {self._tilde(p)}', shown)

    def _do_write_file(self, ws, path, content):
        p = self.path(path, ws)
        exists = p.exists()

        def run(rw):
            out = self._op('write', rw=rw, path=str(p), content=content)
            return f'{"Replaced" if out["replaced"] else "Created"} {self._tilde(p)} ({_size(out["bytes"])}).'
        return self._change(ws, p, 'Replace' if exists else 'Create', run,
                            {'path': str(p), 'replaces a file': exists, 'content': content})

    def _do_edit_file(self, ws, path, old_text, new_text, replace_all=False):
        p = self.path(path, ws)

        def run(rw):
            out = self._op('edit', rw=rw, path=str(p), old=old_text, new=new_text, every=replace_all)
            n = out['changed']
            return f'Changed {n} place{"" if n == 1 else "s"} in {self._tilde(p)}.'
        return self._change(ws, p, 'Edit', run, {'path': str(p), 'replace': old_text, 'with': new_text,
                                                 'every match': replace_all})

    def _do_move_files(self, ws, moves):
        def resolve():
            return [(self._entry(m['from'], ws), self._entry(m['to'], ws)) for m in moves]
        pairs = resolve()
        for src, _ in pairs:
            if not os.path.lexists(src):
                raise Refused(f'there is nothing at {self._tilde(src)}')

        def run():
            if resolve() != pairs:
                raise Refused('one of those paths leads somewhere else now')
            rw = {src.parent for src, _ in pairs} | {self._existing(dst.parent) for _, dst in pairs}
            out = self._op('move', rw=rw, moves=[[str(a), str(b)] for a, b in pairs])
            n = len(out['moved'])
            if 'error' in out:
                return f'Moved {n} of {len(pairs)}, then stopped. {out["error"]}.', True
            return f'Moved {n} item{"" if n == 1 else "s"}.'
        if all(self._inside(p, ws) for pair in pairs for p in pair):
            return Plan(run)
        n = len(pairs)
        return Plan(run, 'outside its working folder', f'Move {n} item{"" if n == 1 else "s"}',
                    {'moves': '\n' + '\n'.join(f'{self._tilde(a)}  ->  {self._tilde(b)}' for a, b in pairs)})

    def _do_delete_files(self, ws, paths):
        found = [self._entry(p, ws) for p in paths]
        for p in found:
            if not os.path.lexists(p):
                raise Refused(f'there is nothing at {self._tilde(p)}')
        if not shutil.which('gio'):
            raise Refused('this computer has no Trash, and coworkers never delete for good')

        def run():
            if [self._entry(p, ws) for p in paths] != found:
                raise Refused('one of those paths leads somewhere else now')
            for i, p in enumerate(found):
                ok, said = _quiet(['gio', 'trash', '--', str(p)], 60)
                if not ok:
                    sys.stderr.write(f'[os] gio trash: {said[:300]}\n')
                    return f'Moved {i} of {len(found)} to the Trash, then stopped at {self._tilde(p)}.', True
            return f'Moved {len(found)} item{"" if len(found) == 1 else "s"} to the Trash.'
        n = len(found)
        return Plan(run, 'deletes', f'Move {n} item{"" if n == 1 else "s"} to the Trash',
                    {'items': '\n' + '\n'.join(self._tilde(p) for p in found)})

    # ── Commands and packages ───────────────────────────────────────────────
    def _own_home(self):
        """HOME for commands: kept between them, and nobody else's."""
        p = self.state / 'os-home'
        p.mkdir(parents=True, exist_ok=True, mode=0o700)
        return p

    def _run_caged(self, ws, command, timeout, hosts=None, online=False, env=None):
        own = self._own_home()
        system = [d for d in os.environ.get('PATH', '').split(':')
                  if d.startswith(('/usr/', '/bin', '/sbin', '/opt/'))]
        full = {'HOME': str(own), 'LANG': 'C.UTF-8', 'TERM': 'dumb', 'USER': 'coworker',
                'PATH': ':'.join([f'{own}/.npm-global/bin', f'{own}/.local/bin',
                                  *(system or ['/usr/bin', '/bin'])]),
                'GIT_AUTHOR_NAME': 'CafresoHQ coworker', 'GIT_AUTHOR_EMAIL': 'coworker@localhost',
                'GIT_COMMITTER_NAME': 'CafresoHQ coworker', 'GIT_COMMITTER_EMAIL': 'coworker@localhost',
                **{k: os.environ[k] for k in ('TZ', 'RUSTUP_HOME', 'JAVA_HOME') if k in os.environ},
                **(env or {})}
        argv = ['/bin/bash', '-c', command]
        if not online:
            return os_sandbox.run(argv, ws, rw=[ws, own], env=full, timeout=timeout), set()
        if not os_sandbox.can_go_online():
            raise Refused('this Linux kernel cannot limit where a command connects, so none may go online')
        with os_sandbox.EgressProxy(hosts) as proxy:
            url = f'http://127.0.0.1:{proxy.port}'
            for k in ('http_proxy', 'https_proxy', 'all_proxy'):
                full[k] = full[k.upper()] = url
            full['NODE_USE_ENV_PROXY'] = '1'
            return os_sandbox.run(argv, ws, rw=[ws, own], env=full, timeout=timeout,
                                  port=proxy.port), proxy.refused

    @staticmethod
    def _report(r, refused, timeout):
        text = r['out'].rstrip() or '(no output)'
        if r['timedOut']:
            text += f'\n(stopped after {timeout} seconds)'
        elif r['rc']:
            text += f'\n(exit {r["rc"]})'
        if refused:
            text += '\n(not allowed to reach: ' + ', '.join(sorted(refused)[:10]) + ')'
        return text, bool(r['timedOut'] or r['rc'])

    def _do_run_command(self, ws, command, online=False, timeout_seconds=60):
        def run():
            r, refused = self._run_caged(ws, command, timeout_seconds, online=online)
            return self._report(r, refused, timeout_seconds)
        one_line = ' '.join(command.split())
        summary = f'Run {one_line[:120]}{"…" if len(one_line) > 120 else ""}'
        if online:
            return Plan(run, 'uses the internet', summary, {'command': command, 'internet': 'public websites'})
        if _DESTRUCTIVE.search(command):
            return Plan(run, 'may delete work in its folder', summary, {'command': command})
        return Plan(run, summary=summary)

    def _do_install_package(self, ws, manager, name):
        good = {'npm': _NPM_NAME, 'pip': _PIP_NAME, 'apt': _APT_NAME}[manager]
        if not good.fullmatch(name):
            raise Refused(f'that is not a plain {manager} package name')
        if manager == 'apt':
            return self._apt(name)
        command = (f'npm install --global --prefix "$HOME/.npm-global" --no-audit --no-fund "{name}"'
                   if manager == 'npm' else
                   f'python3 -m pip install --user --disable-pip-version-check "{name}"')

        def run():
            r, refused = self._run_caged(ws, command, 600, hosts=_INSTALL_HOSTS[manager], online=True,
                                         env={'PIP_BREAK_SYSTEM_PACKAGES': '1'})
            return self._report(r, refused, 600)
        return Plan(run, 'downloads and installs', f'Install {name} from {manager} for coworkers only',
                    {'package': name, 'from': manager, 'who can use it': 'coworkers on this computer, not your own apps'})

    def _apt(self, name):
        with open('/proc/self/status') as f:
            locked = 'NoNewPrivs:\t1' in f.read()
        if locked or not shutil.which('pkexec') or not shutil.which('apt-get'):
            raise Refused('system packages cannot be installed from here on this computer. '
                          'npm and pip packages can')

        def run():
            # pkexec asks the person for their own password. We never see it.
            ok, said = _quiet(['pkexec', 'apt-get', 'install', '--yes', '--no-remove', '--', name], 900)
            return (f'Installed {name}.', False) if ok else (f'Not installed. {said[-1500:]}', True)
        return Plan(run, 'needs your password', f'Install {name} for the whole computer',
                    {'package': name, 'from': 'apt', 'who can use it': 'everyone on this computer'})

    # ── Programs ────────────────────────────────────────────────────────────
    @staticmethod
    def _program(pid):
        """(name, parent, start time, memory) of one of our own programs."""
        try:
            if os.stat(f'/proc/{pid}').st_uid != os.geteuid():
                return None
            with open(f'/proc/{pid}/stat') as f:
                left, right = f.read().rsplit(')', 1)
            rest = right.split()
            return (left.split('(', 1)[1], int(rest[1]), int(rest[19]),
                    int(rest[21]) * os.sysconf('SC_PAGE_SIZE'))
        except (OSError, ValueError, IndexError):
            return None

    def _do_list_programs(self, ws):
        def run():
            # Names only. A command line can carry someone's key.
            rows = [(p[3], int(d), p[0]) for d in os.listdir('/proc') if d.isdigit()
                    for p in [self._program(d)] if p]
            rows.sort(reverse=True)
            return '\n'.join(f'{pid:>7}  {_size(mem):>9}  {name}' for mem, pid, name in rows[:100])
        return Plan(run)

    def _do_stop_program(self, ws, pid):
        found = self._program(pid)
        if not found:
            raise Refused('no program of this account has that number')
        name, _, started, mem = found
        office, up = set(), os.getpid()
        while up and up not in office:
            office.add(up)
            up = (self._program(up) or ('', 0))[1]
        if pid in office or name in _KEEP_RUNNING:
            raise Refused(f'{name} keeps the desktop or this office running')

        def run():
            try:
                fd = os.pidfd_open(pid)     # holds this exact program, not the number
            except OSError:
                return f'{name} had already stopped.'
            try:
                now = self._program(pid)
                if not now or now[2] != started:
                    return f'{name} had already stopped.'
                signal.pidfd_send_signal(fd, signal.SIGTERM)
            finally:
                os.close(fd)
            return f'Asked {name} to quit.'
        return Plan(run, 'may lose unsaved work', f'Quit {name}',
                    {'program': name, 'number': pid, 'memory': _size(mem)})

    def _do_system_info(self, ws):
        def run():
            info = {}
            try:
                with open('/etc/os-release') as f:
                    info['System'] = dict(ln.rstrip().split('=', 1) for ln in f if '=' in ln)['PRETTY_NAME'].strip('"')
            except (OSError, KeyError):
                pass
            try:
                with open('/etc/cafreso-release') as f:
                    info['Cafreso Linux'] = ' '.join(f.read().split())
            except OSError:
                pass
            with open('/proc/meminfo') as f:
                mem = {k: int(v.split()[0]) * 1024 for k, v in (ln.split(':') for ln in f)}
            disk = shutil.disk_usage(ws)
            info.update({
                'Kernel': os.uname().release, 'Processor': f'{os.uname().machine}, {os.cpu_count()} cores',
                'Memory': f'{_size(mem["MemAvailable"])} free of {_size(mem["MemTotal"])}',
                'Disk': f'{_size(disk.free)} free of {_size(disk.total)}',
                'Account': os.environ.get('USER') or str(os.geteuid()),
                'Working folder': self._tilde(ws),
                'Commands online': 'yes, when the person agrees' if os_sandbox.can_go_online() else 'no',
            })
            return '\n'.join(f'{k}: {v}' for k, v in info.items())
        return Plan(run)

    # ── Settings: the same ones, set the same way, as Cafreso Settings ──────
    def _do_change_setting(self, ws, setting, value):
        xf = lambda ch, prop, kind, v: ['xfconf-query', '-c', ch, '-p', prop, '-n', '-t', kind, '-s', v]
        value = value.strip()
        before = ''

        def number(low, high):
            if not value.isdecimal() or not low <= int(value) <= high:
                raise Refused(f'{setting} takes a number from {low} to {high}')
            return int(value)

        if setting == 'wallpaper':
            p = self.path(value, ws)
            if not p.is_file() or p.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp', '.svg'):
                raise Refused('the wallpaper has to be a picture file')
            ok, props = _quiet(['xfconf-query', '-c', 'xfce4-desktop', '-l'])
            props = [x for x in props.split() if x.endswith('/last-image')] if ok else []
            steps = [xf('xfce4-desktop', x, 'string', str(p)) for x in props]
            before = _quiet(['xfconf-query', '-c', 'xfce4-desktop', '-p', props[0]])[1] if props else ''
            value = self._tilde(p)
        elif setting == 'text_size':
            n = number(8, 16)
            before = _quiet(['xfconf-query', '-c', 'xsettings', '-p', '/Gtk/FontName'])[1].rpartition(' ')[2]
            steps = [xf('xsettings', '/Gtk/FontName', 'string', f'Inter {n}'),
                     xf('xsettings', '/Gtk/MonospaceFontName', 'string', f'JetBrains Mono {n}'),
                     xf('xfwm4', '/general/title_font', 'string', f'Inter Semi-Bold {n}')]
        elif setting == 'dock_icon_size':
            key = '/net/launchpad/plank/docks/dock1/icon-size'
            steps = [['dconf', 'write', key, str(number(32, 64))]]
            before = _quiet(['dconf', 'read', key])[1]
        elif setting == 'volume':
            steps = [['pactl', 'set-sink-volume', '@DEFAULT_SINK@', f'{number(0, 100)}%']]
            m = re.search(r'(\d+)%', _quiet(['pactl', 'get-sink-volume', '@DEFAULT_SINK@'])[1])
            before = m.group(1) if m else ''
        else:
            if value.lower() not in ('on', 'off'):
                raise Refused('do_not_disturb is on or off')
            value = value.lower()
            steps = [xf('xfce4-notifyd', '/do-not-disturb', 'bool', 'true' if value == 'on' else 'false')]
            before = {'true': 'on', 'false': 'off'}.get(
                _quiet(['xfconf-query', '-c', 'xfce4-notifyd', '-p', '/do-not-disturb'])[1], '')
        if not steps or not shutil.which(steps[0][0]):
            raise Refused('this computer does not have that setting')
        label = setting.replace('_', ' ')

        def run():
            for step in steps:
                ok, said = _quiet(step)
                if not ok:
                    sys.stderr.write(f'[os] {step[0]}: {said[:300]}\n')
                    return f'The {label} did not change.', True
            return f'Changed the {label} to {value}.' + (f' It was {before}.' if before else '')
        return Plan(run, 'changes your desktop', f'Change the {label} to {value}',
                    {'setting': label, 'now': before or 'not known', 'new': value})
