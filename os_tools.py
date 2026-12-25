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
                    profiles, start-up files) and the office's own files

The kernel enforces the folders and the network; see os_sandbox.py.

On Cafreso Linux there is also full control: run_as_root and apt, run by a small
helper on the desktop (os_root.py). The person says yes once for each coworker,
and that lasts until they take it back. Hidden folders and the office's records stay closed even then.

Every use leaves a record the person can open from CafresoHQ; see os_views.py.

An owner can tighten this in <state>/os-policy.json, for example
    {"commands": "ask", "packages": "off"}
Groups are files, commands, programs, packages, settings, root and chain. There is no value
that loosens anything. Every call is written to <state>/os-audit.jsonl.

Standard library only.
"""
import configparser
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

import os_chain
import os_sandbox
import os_views
from os_sandbox import SandboxError

GROUPS = ('files', 'commands', 'programs', 'packages', 'settings', 'root', 'chain')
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
    """One checked call. `ask` is why the person must say yes, or ''. `root`
    means it needs full control, which the person gives once per coworker."""

    def __init__(self, run, ask='', summary='', shown=None, root=False):
        self.run, self.ask, self.root = run, ask, root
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
    'run_as_root': ('root', False,
        'Run a bash command as root on the person\'s Cafreso Linux desktop: install anything with apt, build and '
        'serve applications, change the system. Open internet and localhost. The person says yes once, then you '
        'may keep using it. Hidden folders in the home folder stay closed, and new things cannot be made directly '
        'in / or in the home folder itself, so work in your working folder, /opt or /srv. Set keep_running for a '
        'server or anything else that should go on after the command returns; background lists and stops those.',
        _obj(('command',), command=_s('The command', minLength=1),
             keep_running={'type': 'boolean', 'description': 'Leave it running and return after a few seconds.'},
             name=_s('What to call it, when it is kept running'),
             timeout_seconds={'type': 'integer', 'minimum': 1, 'maximum': 900})),
    'background': ('root', True, 'Programs left running with keep_running: list them, read what one printed, or stop one.',
        _obj(('action',), action=_s('Which', enum=['list', 'log', 'stop']), id=_s('Which program, for log and stop'))),
    'open_on_desktop': ('programs', False,
        'Open something on the person\'s own Linux desktop, on their screen: an installed app by name, a document or '
        'picture by path, a folder, or a web page by url. Give one of the three. Always asks the person first.',
        _obj(app=_s('The app\'s name, such as Files'), path=_s(_PATH), url=_s('Starts with http:// or https://'))),
    'show_person': ('files', True,
        'Put a file, a picture or a web page (such as http://localhost:3000 that you are serving) in front of the '
        'person in CafresoHQ, so they can see what you are talking about. Give a path or a url.',
        _obj(path=_s(_PATH), url=_s('Starts with http:// or https://'), note=_s('One line on what it is'))),
    'blockchain_lookup': ('chain', True,
        'Look something up on a public blockchain. balance: what an address holds. transaction: bitcoin and the '
        'Ethereum networks. canister: its code and controllers, icp only. Looking only; it cannot send or sign.',
        _obj(('network', 'what', 'address'), network=_s('Which', enum=list(os_chain.SERVERS)),
             what=_s('Which', enum=list(os_chain.KINDS)),
             address=_s('The address, principal, canister id or transaction hash', minLength=1),
             token=_s('For balance. icp: a name such as CF or ckBTC, or a ledger id. Ethereum networks: the '
                      'token contract. Leave out for the network\'s own coin.'))),
}
NO_ACCESS = 'the person has switched off computer access for you. Do not try another way; say you need it'
_WEB_PAGE = re.compile(r'https?://[^\s/@\\]+(/\S*)?', re.I)
_NEEDS_DESKTOP = ('run_as_root', 'background')
# Opened by the person's own apps, so nothing a program could hide in: no web
# pages, scripts, launchers or archives.
_OPENABLE = frozenset(('.txt', '.md', '.csv', '.log', '.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp',
                       '.docx', '.xlsx', '.pptx', '.odt', '.ods', '.odp', '.mp3', '.wav', '.ogg', '.mp4', '.webm'))
_APP_FOLDERS = ('/usr/local/share/applications', '/usr/share/applications')
# What an app needs from the office's surroundings. The office's keys are not on it.
_FOR_APPS = re.compile(r'(HOME|USER|LOGNAME|PATH|SHELL|LANG|LC_\w+|TZ|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|'
                       r'DBUS_SESSION_BUS_ADDRESS|XDG_\w+|PULSE_\w+|DESKTOP_SESSION|RUSTUP_HOME)')
# Worth telling a coworker about when they are here.
_KITS = (('Languages and build tools', ('python3', 'uv', 'node', 'npm', 'rustc', 'cargo', 'gcc', 'make', 'cmake',
                                       'go', 'java', 'mvn', 'mise', 'gdb', 'shellcheck')),
         ('Everyday tools', ('git', 'gh', 'jq', 'rg', 'fd', 'curl', 'ffmpeg', 'sqlite3', 'psql', 'zip', '7z',
                            'pandoc')),
         ('Internet Computer', ('cafreso', 'dfx', 'icp', 'mops', 'ic-wasm')),
         ('Ethereum and Bitcoin', ('forge', 'cast', 'anvil', 'bitcoind')))
_RUST = '/opt/rust/rustup'      # where Cafreso Linux keeps the compiler every account shares
_PICTURES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp'}
_CHAIN_KITS = {'dfx': 'Internet Computer', 'forge': 'Ethereum contracts', 'anvil': 'a local Ethereum chain',
               'bitcoind': 'a local Bitcoin chain'}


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


def _words(path):
    """A KEY="value" file, as a dict. {} when it is not there."""
    try:
        with open(path, encoding='utf-8') as f:
            return {k: v.strip('"') for k, v in (ln.strip().split('=', 1) for ln in f if '=' in ln)}
    except (OSError, ValueError):
        return {}


def machine():
    """What this computer is, in a few words: 'Cafreso Linux 0.0.3 (Ubuntu 24.04.1 LTS)'."""
    system = _words('/etc/os-release').get('PRETTY_NAME') or 'Linux'
    ours = _words('/etc/cafreso-release')
    return f'Cafreso Linux {ours.get("VERSION", "")}'.strip() + f' ({system})' if ours else system


def _command_path():
    """The system folders on the office's PATH: all a coworker's command gets."""
    return [d for d in os.environ.get('PATH', '').split(':')
            if d.startswith(('/usr/', '/bin', '/sbin', '/opt/'))] or ['/usr/bin', '/bin']


def installed():
    """One line for each kind of tool that is on this computer."""
    where = ':'.join(_command_path())
    rows = [(what, [n for n in names if shutil.which(n, path=where)]) for what, names in _KITS]
    return [f'{what}: {", ".join(names)}' for what, names in rows if names]


def desktop_apps(folders=_APP_FOLDERS):
    """{name: launcher file} of the apps in the person's menu. The first folder wins,
    as it does on the desktop, also when it hides an app."""
    seen, out = set(), {}
    for folder in folders:
        for f in sorted(pathlib.Path(folder).glob('*.desktop')):
            if f.name in seen:
                continue
            seen.add(f.name)
            read = configparser.RawConfigParser(strict=False, delimiters=('=',))
            read.optionxform = str
            try:
                read.read_string(f.read_text('utf-8'))
                e = read['Desktop Entry']
            except (OSError, ValueError, KeyError, configparser.Error):
                continue
            # Settings pages, and the desktop's own entries such as Log Out, are not apps to work in.
            hidden = any(e.get(k, '').lower() == 'true' for k in ('NoDisplay', 'Hidden', 'Terminal')) or \
                {'settings', 'x-xfce-toplevel'} & set(e.get('Categories', '').lower().split(';'))
            if e.get('Type') == 'Application' and e.get('Name') and not hidden:
                out.setdefault(e['Name'], str(f))
    return out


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
    withdraw(id)    forget a decided request
    root            an os_root.Door, or None where there is no full control
    office_ports()  what a root command may not connect to
    roster()        the office's coworkers, each with 'name' and 'elevated'"""

    def __init__(self, allowed_dirs, state_dir, app_dir, submit, withdraw, root=None, office_ports=lambda: [],
                 roster=lambda: []):
        self.home = pathlib.Path(os.path.realpath(os.path.expanduser('~')))
        self.allowed = [pathlib.Path(d).resolve() for d in allowed_dirs]
        self.state = pathlib.Path(state_dir).resolve()
        self.off_limits = [self.state, pathlib.Path(app_dir).resolve()]
        self._submit, self._withdraw = submit, withdraw
        self._root, self._office_ports, self._roster = root, office_ports, roster
        self.views = os_views.Views(self.state)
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

    def access_off(self, agent, patience=5):
        """Is this someone on the roster whose computer access is switched off?
        Whoever is not on it, such as a program using the MCP server, is not
        judged here. The page saves the roster a moment after the switch is
        pressed, so a no is looked at again before it is believed."""
        until = time.time() + patience
        while True:
            same = [a for a in self._roster() if isinstance(a, dict) and str(a.get('name') or '').strip()[:60] == agent]
            if not same or any(a.get('elevated') for a in same):
                return False
            if time.time() >= until:
                return True
            time.sleep(0.1)

    def lost_access(self, agent):
        """The refusal, after taking back what the coworker still held."""
        if agent in self._trusted():
            try:
                self.take_back(agent)
            except (SandboxError, OSError) as e:
                sys.stderr.write(f'[os] could not take back full control: {e}\n')
        return NO_ACCESS

    def listing(self):
        """The tools, in MCP's shape, which is also plain JSON Schema."""
        out = []
        desktop = self._full_control()
        for name, (group, looks, text, schema) in TOOLS.items():
            if self._rule(group) != 'off' and (desktop or name not in _NEEDS_DESKTOP) \
                    and (name != 'open_on_desktop' or self._screen()):
                out.append({'name': name, 'description': text, 'inputSchema': schema,
                            'annotations': {'readOnlyHint': looks,
                                            'destructiveHint': not looks}})
        return out

    @staticmethod
    def _screen():
        """Is the office on the person's own desktop, where it can open things?"""
        return bool(os.environ.get('DISPLAY') and shutil.which('gio'))

    def about(self, agent=''):
        """What a coworker with these tools is told about the computer it has. Only
        what is true of this machine now; the tools' own descriptions say the rest."""
        have = {t['name'] for t in self.listing()}
        ours = os.path.exists('/etc/cafreso-release')
        out = [f'YOUR COMPUTER: the person gave you the use of a real computer, {machine()}'
               + (', a whole Linux desktop of their own.' if ours else '.')
               + ' When a job needs a file, a calculation, a script, a build or a test, do it here and report what '
                 'really happened. Do not say you have no computer, and do not hand the person commands to run '
                 'that you can run yourself.']
        kits = installed() if 'run_command' in have else []
        if kits:
            out.append('- Already installed. ' + '. '.join(kits) + '.')
        if 'run_command' in have:
            out.append('- run_command works in your folder at once, in a sandbox: no internet unless you set online, '
                       'no localhost, no sudo, and nothing keeps running after it ends.')
        if 'install_package' in have:
            out.append('- Something missing? install_package adds npm and pip packages for you.')
        if 'run_as_root' in have:
            out.append('- FULL CONTROL: ' + (
                'the person has said yes to you, so run_as_root works without asking.'
                if agent and agent in self._trusted() and self._rule('root') == 'normal' else
                'run_as_root is there when a job needs it. The person is asked first, so just call it and wait.')
                + ' Use it for apt, for localhost, and for servers and local chains that must keep running.'
                + (' What apt installs is lost when the desktop is rebuilt; the home folder stays.' if ours else ''))
        elif 'run_command' in have:
            out.append('- There is no root for you here, so sudo, apt and servers that keep running will not work. '
                       'If a job cannot be done without them, say so.')
        if 'open_on_desktop' in have:
            names = list(desktop_apps())
            out.append('- open_on_desktop opens an app, a document or a page on the person\'s screen.'
                       + (f' Apps: {", ".join(names[:20])}.' if names else ''))
        if 'show_person' in have:
            out.append('- show_person puts your result in front of the person in CafresoHQ. A web page you built shows '
                       'there as a working page: give the path of its .html file. It needs no server for that.')
        out.append('- Hidden folders in the home folder are closed to you: they hold sign-ins and keys. '
                   'system_info tells you the memory, the disk space and your working folder.')
        return '\n'.join(out)

    def for_jobs(self):
        """The same for a job on Home, which has its own tools (workbench.py)."""
        return f'\nThis computer is {machine()}. Already installed, for your commands: ' \
               + ('; '.join(installed()) or 'the usual Linux tools') + '.'

    # ── Full control ────────────────────────────────────────────────────────
    def _full_control(self):
        """Is there a Cafreso Linux desktop open that can run things as root?"""
        return bool(self._root and self._root.open())

    def _trusted(self):
        """{coworker: when}: who the person has given full control."""
        try:
            held = json.loads((self.state / 'os-root.json').read_text('utf-8'))
            return held if isinstance(held, dict) else {}
        except (OSError, ValueError):
            return {}

    def _trust(self, agent, yes):
        with self._lock:
            held = self._trusted()
            if yes:
                held[agent] = time.time()
            else:
                held.pop(agent, None)
            path = self.state / 'os-root.json'
            fd = os.open(f'{path}.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(held, f)
            os.replace(f'{path}.new', path)

    def take_back(self, agent):
        """No more full control for this coworker, and what it left running stops."""
        self._trust(agent, False)
        self._audit('the person', 'run_as_root', {'agent': agent}, 'taken back', 'done')
        if self._full_control():
            for k in self._root.ask('list')['kept']:
                if k['agent'] == agent and k['running']:
                    self._root.ask('stop', id=k['id'])

    def desk(self):
        """For the Computer page: who may do what, what is running, what was done."""
        desktop, kept = self._full_control(), []
        if desktop:
            try:
                kept = [k for k in self._root.ask('list')['kept'] if k['running']]
            except SandboxError:
                pass
        return {'desktop': desktop, 'trusted': self._trusted(), 'kept': kept, 'views': self.views.recent()}

    def stop_kept(self, kid):
        return self._root.ask('stop', id=str(kid)) if self._root else {}

    def view(self, vid):
        """One record, with the file as it is now, or a kept program's latest words."""
        v = self.views.get(vid)
        if not v:
            return None
        if v.get('path') and v['kind'] == 'file':
            try:
                p = self.path(v['path'], self.home)
                if p.suffix.lower() in _PICTURES:
                    v['picture'] = p.is_file()
                else:
                    out = self._op('read', ro=[p], path=str(p), start=1, count=5000)
                    v.update(now=out['text'], partial=bool(out['more']))
            except (Refused, SandboxError) as e:
                v['gone'] = str(e)
        if v.get('kept') and self._full_control():
            try:
                k = self._root.ask('log', id=v['kept'])
                v.update(text=k['out'], alive=k['running'])
            except SandboxError:
                pass
        return v

    def picture(self, vid):
        """(type, bytes) of the picture a record is about, or None."""
        v = self.views.get(vid)
        try:
            p = self.path(v['path'], self.home) if v and v.get('path') else None
            kind = _PICTURES.get(p.suffix.lower()) if p else None
            if not kind or p.stat().st_size > 25_000_000:
                return None
            return kind, p.read_bytes()
        except (Refused, OSError):
            return None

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
    def call(self, name, args, agent='', cwd='', job=False):
        """{'ok', 'result', 'failed'} now, or {'pending': id} while the person
        decides; then wait(id). A `job` is one the person started on Home, under
        the AI's own name, so the roster has no say in it."""
        named = bool(agent)
        agent = str(agent or 'a coworker')[:60]
        try:
            if self.problem():
                raise Refused(self.problem())
            if not job and self.access_off(agent):
                raise Refused(self.lost_access(agent))
            if name not in TOOLS:
                raise Refused(f'there is no tool called {str(name)[:40]!r}. There are: {", ".join(TOOLS)}')
            group, looks, _, schema = TOOLS[name]
            rule = self._rule(group)
            if rule == 'off':
                raise Refused(f'the person has switched {group} off for coworkers')
            _check(schema, args)
            ws = self.workspace(cwd)
            if name in _NEEDS_DESKTOP and not self._full_control():
                raise Refused('full control needs a Cafreso Linux desktop, and none is open')
            plan = getattr(self, '_do_' + name)(*((ws, agent) if name == 'run_as_root' else (ws,)), **args)
        except (Refused, SandboxError) as e:
            self._audit(agent, name, args, 'refused', str(e))
            return {'ok': True, 'failed': True, 'result': f'Not done: {e}.'}
        if rule == 'ask' and not plan.ask:
            plan.ask = 'you asked to approve this kind of thing'
            plan.summary = plan.summary or name.replace('_', ' ')
        elif plan.root and not (named and agent in self._trusted()):
            plan = self._first_yes(plan, agent, named)
        if not plan.ask:
            return self._finish(agent, name, args, ws, plan, 'automatic')
        entry = self._submit({
            'tool': 'This computer', 'agent': agent, 'cwd': str(ws),
            'summary': f'{plan.summary} ({plan.ask})',
            'input': plan.shown if plan.shown is not None else args})
        entry['lastPoll'] = time.time()
        with self._lock:
            self._waiting[entry['id']] = (entry, agent, name, args, ws, plan, job)
        return {'ok': True, 'pending': entry['id']}

    def wait(self, wid, timeout=25):
        """The outcome of a pending call. What runs is what was checked and
        shown when it was asked, and only while the coworker is still here."""
        with self._lock:
            held = self._waiting.get(wid)
        if held is None:
            return {'ok': False, 'error': 'nothing is waiting under that id'}
        entry, agent, name, args, ws, plan, job = held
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
        if not job and self.access_off(agent):
            why = self.lost_access(agent)
            self._audit(agent, name, args, 'refused', why)
            return {'ok': True, 'failed': True, 'result': f'Not done: {why}.'}
        return self._finish(agent, name, args, ws, plan, 'approved')

    def _first_yes(self, plan, agent, named):
        first = plan.run

        def run():
            if named:
                self._trust(agent, True)
            return first()
        return Plan(run, 'asked once' if named else 'an unnamed coworker, so asked every time',
                    f'Give {agent} full control of this Linux desktop', {
            'first': plan.shown or plan.summary,
            'what this allows': 'Installing, building, running and changing anything on the desktop, and using the '
                                'internet, without asking again. You can take it back on the Computer page.',
            'what stays closed': 'Hidden folders in your home folder, where sign-ins and wallets are kept. A coworker '
                                 'with full control could still work round that, so say yes only to one you trust.'})

    def _about(self, name, args, ws, plan):
        """What a record of this call is about: its kind, a title, and where."""
        if name in ('run_command', 'run_as_root'):
            return {'kind': 'command', 'title': ' '.join(args['command'].split()), 'command': args['command'],
                    'cwd': self._tilde(ws)}
        if name == 'show_person' and args.get('url'):
            return {'kind': 'page', 'title': args.get('note') or args['url'], 'url': args['url'].strip()}
        if isinstance(args.get('path'), str):
            try:
                p = self.path(args['path'], ws)
                kind = 'folder' if name in ('list_folder', 'search_files') else 'file'
                return {'kind': kind, 'title': args.get('note') or self._tilde(p), 'path': str(p), 'where': self._tilde(p)}
            except Refused:
                pass
        if name == 'blockchain_lookup':
            return {'kind': 'chain', 'title': f'{args["what"]} on {args["network"]}: {args["address"]}'}
        return {'kind': 'other', 'title': plan.summary or name.replace('_', ' ')}

    def forget_stale(self):
        """Drop requests whose coworker has gone. The tray entry is the caller's."""
        with self._lock:
            for wid in [w for w, h in self._waiting.items()
                        if h[0]['event'].is_set() and time.time() - h[0]['lastPoll'] > 90]:
                del self._waiting[wid]

    def _finish(self, agent, name, args, ws, plan, how):
        if not self._running.acquire(timeout=30):
            self._audit(agent, name, args, how, 'busy')
            return {'ok': True, 'failed': True,
                    'result': 'Not done: four other computer tasks are running. Try again shortly.'}
        vid, more = self.views.start(agent, name, **self._about(name, args, ws, plan)), {}
        try:
            out = plan.run()
            text, failed, *extra = out if isinstance(out, tuple) else (out, False)
            more = extra[0] if extra else {}
        except (Refused, SandboxError) as e:
            text, failed = f'Not done: {e}.', True
        except Exception as e:      # noqa: BLE001 - the log has the detail
            sys.stderr.write(f'[os] {name}: {type(e).__name__}: {e}\n')
            text, failed = 'Not done: something went wrong. The office log says what.', True
        finally:
            self._running.release()
        self._audit(agent, name, args, how, text if failed else 'done')
        self.views.finish(vid, text, failed, **more)
        return {'ok': True, 'failed': failed, 'result': text, 'view': vid}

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
        full = {'HOME': str(own), 'LANG': 'C.UTF-8', 'TERM': 'dumb', 'USER': 'coworker',
                'PATH': ':'.join([f'{own}/.npm-global/bin', f'{own}/.local/bin', f'{own}/go/bin', f'{own}/.cargo/bin',
                                  *_command_path()]),
                'GIT_AUTHOR_NAME': 'CafresoHQ coworker', 'GIT_AUTHOR_EMAIL': 'coworker@localhost',
                'GIT_COMMITTER_NAME': 'CafresoHQ coworker', 'GIT_COMMITTER_EMAIL': 'coworker@localhost',
                # An office started as a service has not read the desktop's profile.
                **({'RUSTUP_HOME': _RUST} if os.path.isdir(_RUST) else {}),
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
            return self._apt_as_root(ws, name) if self._full_control() and self._rule('root') != 'off' else self._apt(name)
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

    # ── Full control, through the helper on the desktop ─────────────────────
    def _ask_root(self, op, ws, command, timeout, **kw):
        return self._root.ask(op, wait=timeout + 30, command=command, cwd=str(ws), timeout=timeout,
                              ports=self._office_ports(), closed=[str(self.state)], **kw)

    def _do_run_as_root(self, ws, agent, command, keep_running=False, name='', timeout_seconds=300):
        one_line = ' '.join(command.split())
        summary = f'Run as root: {one_line[:120]}{"…" if len(one_line) > 120 else ""}'

        def run():
            if not keep_running:
                r = self._ask_root('run', ws, command, timeout_seconds)
                if 'error' in r:
                    raise Refused(r['error'])
                return self._report(r, (), timeout_seconds)
            k = self._ask_root('keep', ws, command, 30, agent=agent, name=name)
            if not k['running']:
                return f'It stopped straight away (exit {k.get("rc")}).\n{k["out"].strip()}', True
            return f'Running, as {k["id"]}.\n{k["out"].strip()}', False, {'kept': k['id']}
        return Plan(run, summary=summary, shown=command, root=True)

    def _apt_as_root(self, ws, name):
        def run():
            r = self._ask_root('run', ws, 'apt-get update -qq; apt-get install --yes --no-remove '
                               f'--no-install-recommends -- {name}', 900)
            if 'error' in r:
                raise Refused(r['error'])
            return (f'Installed {name}.', False) if not r['rc'] else (f'Not installed. {r["out"][-1500:]}', True)
        return Plan(run, summary=f'Install {name} for the whole computer', shown=f'apt-get install {name}', root=True)

    def _do_background(self, ws, action, id=''):
        def run():
            if action == 'list':
                rows = [f'{k["id"]}  {"running" if k["running"] else "stopped"}  {k["name"]}  ({k["agent"]})'
                        for k in self._root.ask('list')['kept']]
                return '\n'.join(rows) or 'Nothing is being kept running.'
            k = self._root.ask(action, id=id)
            if action == 'stop':
                return f'Stopped {k["name"]}.'
            return f'{"Running" if k["running"] else "Stopped"}.\n{k["out"] or "(it has printed nothing)"}'
        return Plan(run)

    # ── Showing and looking up ──────────────────────────────────────────────
    def _do_show_person(self, ws, path='', url='', note=''):
        if bool(path) == bool(url):
            raise Refused('give a path or a url, one of the two')
        if url and not _WEB_PAGE.fullmatch(url.strip()):
            raise Refused('the url should be a plain web address')
        if path and not self.path(path, ws).is_file():
            raise Refused('there is no file there')
        return Plan(lambda: 'The person can open it now, on the Computer page in CafresoHQ.')

    def _do_open_on_desktop(self, ws, app='', path='', url=''):
        if sum(map(bool, (app, path, url))) != 1:
            raise Refused('give an app, a path or a url, one of the three')
        if not self._screen():
            raise Refused('this office cannot reach a desktop to open things on. show_person works')
        if app:
            apps = desktop_apps()
            found = next((n for n in apps if n.lower() == app.strip().lower()), None)
            if not found:
                raise Refused(f'there is no app called {app[:60]!r}. There are: {", ".join(apps) or "none"}')
            what, argv = found, ['gio', 'launch', apps[found]]
        elif url:
            what = url.strip()
            if not _WEB_PAGE.fullmatch(what):
                raise Refused('the url should be a plain web address')
            argv = ['gio', 'open', what]
        else:
            p = self.path(path, ws)
            if not p.is_dir() and not (p.is_file() and p.suffix.lower() in _OPENABLE):
                raise Refused('only folders, documents, pictures, sound and video that exist can be opened that way')
            what, argv = self._tilde(p), ['gio', 'open', str(p)]

        def run():
            if path and self.path(path, ws) != p:
                raise Refused('that path leads somewhere else now')
            try:
                r = subprocess.run(argv, env={k: v for k, v in os.environ.items() if _FOR_APPS.fullmatch(k)},
                                   cwd=self.home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=20, start_new_session=True)
            except subprocess.TimeoutExpired:
                return f'{what} is still opening.'
            except OSError:
                raise Refused('the desktop did not answer')
            return (f'Opened {what} on the person\'s desktop.', False) if not r.returncode \
                else (f'The desktop could not open {what}.', True)
        return Plan(run, 'opens on your screen', f'Open {what[:120]}', {'open': what})

    def _do_blockchain_lookup(self, ws, network, what, address, token=''):
        def run():
            try:
                return os_chain.lookup(network, what, address, token)
            except os_chain.Unknown as e:
                raise Refused(str(e))
        return Plan(run)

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

    @staticmethod
    def _share(root='/sys/fs/cgroup'):
        """What this desktop may use of the machine under it: (cores, memory, in
        use), None where there is no limit. /proc shows the whole machine, so a
        coworker planned builds for 16 cores and 8 GB on a desktop with 2 and 3."""
        def read(name):
            try:
                return pathlib.Path(root, name).read_text('ascii').split()
            except (OSError, ValueError):
                return []
        cpu, top, used = read('cpu.max'), read('memory.max'), read('memory.current')
        cores = int(cpu[0]) / int(cpu[1]) if len(cpu) == 2 and cpu[0].isdigit() else None
        if not (top and top[0].isdigit() and used):
            return cores, None, None
        # Files kept in memory are given back when something needs the room.
        stat = read('memory.stat')
        kept = int(stat[stat.index('inactive_file') + 1]) if 'inactive_file' in stat else 0
        return cores, int(top[0]), max(0, int(used[0]) - kept)

    def _do_system_info(self, ws):
        def run():
            info = {'System': machine()}
            with open('/proc/meminfo') as f:
                mem = {k: int(v.split()[0]) * 1024 for k, v in (ln.split(':') for ln in f)}
            disk = shutil.disk_usage(ws)
            total, free, cores = mem['MemTotal'], mem['MemAvailable'], os.cpu_count()
            share, top, used = self._share()
            if share:
                cores = min(cores, max(1, round(share)))
            if top and top < total:
                total, free = top, min(free, max(0, top - used))
            info.update({
                'Kernel': os.uname().release, 'Processor': f'{os.uname().machine}, {cores} cores',
                'Memory': f'{_size(free)} free of {_size(total)}',
                'Disk': f'{_size(disk.free)} free of {_size(disk.total)}',
                'Account': os.environ.get('USER') or str(os.geteuid()),
                'Working folder': self._tilde(ws),
                'Commands online': 'yes, when the person agrees' if os_sandbox.can_go_online() else 'no',
                'Full control': 'yes, with run_as_root' if self._full_control() else 'no',
                'Blockchain kits': ', '.join(f'{k} ({v})' for k, v in _CHAIN_KITS.items() if shutil.which(k)) or 'none',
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
