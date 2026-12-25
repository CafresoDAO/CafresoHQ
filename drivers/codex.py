"""Codex driver — OpenAI's `codex exec --json` CLI behind the driver contract.

Second driver extracted from serve.py (DRIVER_CONTRACT.md §5 step 2). Codex is
tools-always-on by design: `exec` runs in Codex's own sandbox (sandbox_args
below), so hosts must only pass cwd/addDirs they have already validated.
Auth comes from ~/.codex/auth.json or OPENAI_API_KEY — never from us.
"""
import json
import os
import pathlib
import time
import re
import shutil
import subprocess
import sys
import threading

from .base import (HANDS, HANDS_WAIT_MS, Driver, DriverError, TaskHandle, ev_done, ev_error, explain_failure,
                   ev_status, ev_token, ev_tool_call, ev_tool_result, ev_usage,
                   home_tools, probe_cli, secret_names, said_on_stderr)

_GIT_BASH_DIRS = (r'C:\Program Files\Git\usr\bin',
                  r'C:\Program Files\Git\bin',
                  r'C:\Program Files\Git\mingw64\bin')


# The first version whose permission profiles we have seen hold. Older ones
# refuse the profile or, older still, ignore it.
MIN_VERSION = (0, 139, 0)
TOO_OLD = ('Codex on this computer is too old to keep a coworker inside its folder. '
           'Update it with `npm install -g @openai/codex@latest`, then try again.')

# Program folders a coworker's commands may read, outside what Codex calls
# ':minimal'. base.home_tools adds the ones in the home folder. Read only, and
# only the ones that exist.
_SHARED_TOOLS = ('/opt', '/usr/local', '/nix', '/snap', '/Applications', '/Library/Developer')

_versions = {}


def _version(bin_):
    """(major, minor, patch) of this codex, or None when it will not say."""
    try:
        key = (bin_, os.stat(bin_).st_mtime_ns)
    except OSError:
        return None
    if key not in _versions:
        m = re.search(r'(\d+)\.(\d+)\.(\d+)', probe_cli(bin_)[0])
        _versions[key] = tuple(map(int, m.groups())) if m else None
    return _versions[key]


def _program_folder(bin_):
    """The folder codex runs from: it starts itself again inside the sandbox."""
    real = pathlib.Path(bin_).resolve()
    return next((d for d in real.parents if d.name == '@openai'), real.parent)


# For a machine where Codex cannot build its sandbox: a locked-down container,
# or Windows before its one-time setup. It can still talk; it has no shell and
# cannot change or open a file.
NO_HANDS = ['--sandbox', 'read-only', '-c', 'features.shell_tool=false',
            '-c', 'features.unified_exec=false', '-c', 'features.view_image=false']
NO_HANDS_NOTE = 'You cannot run commands or open or change files on this machine: Codex could not ' \
    'start its sandbox here. If the job needs that, say so plainly.'
if sys.platform == 'win32':
    NO_HANDS_NOTE += (' The usual reasons, to pass on: its one-time setup may not have been run: '
                      '`codex sandbox setup --elevated --current-user`, in a terminal opened as administrator; '
                      'or the job\'s folder is their whole home folder, and a smaller one would work; '
                      'or their own Codex has already given its commands everything in the home folder, and '
                      'this office does not run commands that way, so another AI can do the job.')


def sandbox_args(bin_, cwd, add_dirs=(), read_only=False):
    """The arguments that hold one `codex exec` to its job's folder.

    `--sandbox workspace-write` limits writes but lets a command read the
    whole disk, sign-ins and keys included. This is a permission profile of our
    own instead: nothing can be read except the job's folders and the programs
    a command needs. With read_only it can look at those folders and change
    nothing but the temp folder. Where Codex cannot hold a command to that,
    NO_HANDS.

    Raises DriverError when this codex is too old for either.
    """
    version = _version(bin_)
    if version and version < MIN_VERSION:
        raise DriverError(TOO_OLD, status=503)
    args = _profile(bin_, cwd, add_dirs, read_only)
    # Asking is the only sure way to know: the kernel, a container's rules and
    # Windows' setup all have a say. It takes under a tenth of a second.
    nothing = ['cmd', '/c', 'exit'] if sys.platform == 'win32' else ['true']
    try:
        ok = not (sys.platform == 'win32' and _windows_left_open(cwd, *add_dirs)) and \
            subprocess.run([bin_, 'sandbox', *args, '--', *nothing], cwd=cwd, timeout=30,
                           stdin=subprocess.DEVNULL, capture_output=True).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    return args if ok else list(NO_HANDS)


def computer_args(computer):
    """The office's computer tools (os_mcp.py) in place of Codex's own hands:
    the same machine, in the office's sandbox and behind the office's questions."""
    return [*NO_HANDS, *server_args('cafreso-computer', computer)]


def server_args(name, computer, required=True):
    """One of the office's own MCP servers, for one run."""
    def q(text):        # cmd.exe mangles double quotes; see _profile
        return f"'{text}'" if sys.platform == 'win32' and "'" not in text else json.dumps(text)
    table = ', '.join([f'command = {q(computer["command"])}',
                       'args = [%s]' % ', '.join(map(q, computer['args'])),
                       'env = {%s}' % ', '.join(f'{k} = {q(v)}' for k, v in computer['env'].items()),
                       # Named, not written out: a command line can be read by others.
                       'env_vars = [%s]' % q('CAFRESOHQ_API_KEY'),
                       'required = true' if required else 'required = false', 'startup_timeout_sec = 30',
                       'tool_timeout_sec = 2400',       # a person may take half an hour to answer
                       'default_tools_approval_mode = %s' % q('approve')])
    return ['-c', 'mcp_servers.%s = {%s}' % (name, table)]


# What else a Codex can act through besides its shell: the person's connected
# apps and plugins, a browser, their screen, their hooks, agents of its own.
_MORE_HANDS = ('apps', 'plugins', 'browser_use', 'computer_use', 'in_app_browser', 'image_generation',
               'hooks', 'multi_agent', 'code_mode', 'js_repl')

# From here on Codex takes the two settings below; an older one will not start
# with them.
_NEW_SETTINGS = (0, 145, 0)


def hands_args(bin_, hands):
    """For a job where a person approves every change and command: the office's
    tools for that job, and nothing else. The person's config.toml is left out,
    because the tool servers in it would act without asking."""
    version = _version(bin_)
    if version and version < MIN_VERSION:
        raise DriverError(TOO_OLD, status=503)

    def q(text):        # see _profile
        return f"'{text}'" if sys.platform == 'win32' and "'" not in text else json.dumps(text)
    table = ', '.join([f'command = {q(hands["command"])}',
                       'args = [%s]' % ', '.join(map(q, hands['args'])),
                       'env = {%s}' % ', '.join(f'{k} = {q(v)}' for k, v in hands['env'].items()),
                       'env_vars = [%s]' % q('CAFRESOHQ_API_KEY'),      # named, not written out
                       'required = true', 'startup_timeout_sec = 30',
                       'tool_timeout_sec = %d' % (HANDS_WAIT_MS // 1000),
                       'default_tools_approval_mode = %s' % q('approve')])
    off = {'features.' + f: 'false' for f in _MORE_HANDS}
    if version and version >= _NEW_SETTINGS:
        # OpenAI's list of models decides over the switches above, and its newer
        # models get agents of their own, and call tools from a script that comes
        # back every few seconds while a tool runs. Each time costs a turn, and
        # here a tool can wait hours for a person, so ours are called directly.
        off['agents.enabled'] = 'false'
        off['features.code_mode'] = '{enabled = false, direct_only_tool_namespaces = [%s]}' % q(
            'mcp__' + HANDS.replace('-', '_'))
    return ['--ignore-user-config', '--ignore-rules', *_sign_in_place(q), *NO_HANDS,
            *[x for k, v in off.items() for x in ('-c', f'{k}={v}')],
            '-c', 'mcp_servers.%s = {%s}' % (HANDS, table)]


def _sign_in_place(q):
    """Where the person's Codex keeps its sign-in, when they changed that: the
    one line of their config.toml a job cannot start without. The setting only,
    never the sign-in itself."""
    home = os.environ.get('CODEX_HOME', '').strip() or pathlib.Path.home() / '.codex'
    try:
        text = (pathlib.Path(home) / 'config.toml').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    m = re.search(r'^\s*cli_auth_credentials_store\s*=\s*["\'](\w+)["\']', text, re.M)
    return ['-c', 'cli_auth_credentials_store=%s' % q(m.group(1))] if m else []


def _windows_left_open(*folders):
    """Whether Windows would let Codex's commands read the person's folders
    whatever we ask. Codex's own way in is a standing permission on the folder
    itself, which Windows puts before a refusal further up. The person's own
    Codex takes one for each folder in the home folder the first time it runs a
    command in this sandbox; a job on the whole home folder would take it too."""
    home = pathlib.Path.home()
    if any(f == home or f in home.parents for f in (pathlib.Path(d).resolve() for d in folders)):
        return True
    for where, given in ((home, 'RX|R|M|F'), (home / '*', 'RX|R|F')):
        try:
            out = subprocess.run(['icacls', str(where), '/C'], timeout=30, stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, errors='replace').stdout
        except (OSError, subprocess.SubprocessError):
            return True
        if not out or re.search(r'CodexSandboxUsers:(?:\(OI\)|\(CI\))*\((?:%s)\)' % given, out):
            return True
    return False


def _profile(bin_, cwd, add_dirs, read_only):
    home = pathlib.Path.home()
    folders = [pathlib.Path(d).resolve() for d in (cwd, *add_dirs)]
    fs = {':root': 'deny', ':minimal': 'read', ':tmpdir': 'write', ':slash_tmp': 'write'}
    reads = [pathlib.Path(d) for d in _SHARED_TOOLS] + [home / '.cargo/registry', *home_tools(home)]
    reads.append(_program_folder(bin_))
    for d in os.environ.get('PATH', '').split(os.pathsep):
        # Tools somewhere unusual in the home folder: that folder and the lib
        # beside it, never the home folder itself.
        d = pathlib.Path(d) if d else home
        if d.is_absolute() and home in d.parents:
            reads += [d] + ([d.parent / 'lib'] if d.name == 'bin' and d.parent != home else [])
    for d in reads:
        if d.exists() and d != home and d not in home.parents:
            fs[str(d)] = 'read'
    if sys.platform == 'win32':
        # Windows' sandbox cannot refuse the whole disk and hand parts of it
        # back, so there the home folder is what is shut. Tools kept inside it
        # do not run, and files outside it (another drive, say) can be read.
        fs = {':root': 'read', ':tmpdir': 'write', str(home): 'deny'}
    # A job given the whole home folder still does not get what is hidden in
    # it: sign-ins, keys and browser profiles.
    if any(f == home.resolve() or f in home.resolve().parents for f in folders):
        for d in home.iterdir():
            if (d.name.startswith('.') or d.name == 'Library') and str(d) not in fs:
                fs[str(d)] = 'deny'
    work = 'read' if read_only else 'write'
    for f in folders[1:]:
        fs[str(f)] = work

    def q(text):
        # A JSON string is a TOML string. On Windows codex is a .cmd file, and
        # cmd.exe mangles double quotes, so there TOML's other quote is used.
        return f"'{text}'" if sys.platform == 'win32' and "'" not in text else json.dumps(text)
    rules = ', '.join([f'{q(k)} = {q(v)}' for k, v in fs.items()]
                      + ['%s = {%s = %s}' % (q(':workspace_roots'), q('.'), q(work))])
    # Of Windows' own kinds of sandbox, only this one can refuse a read.
    windows = ['-c', "windows.sandbox = 'elevated'"] if sys.platform == 'win32' else []
    # A folder can carry its own .codex settings, whose tool servers and hooks run
    # outside the sandbox when the person's own Codex trusts it. Not in a job.
    here = folders[0]
    top = next((d for d in (here, *here.parents) if (d / '.git').exists()), here)
    trust = ', '.join('%s = {trust_level = %s}' % (q(str(d)), q('untrusted')) for d in dict.fromkeys((here, top)))
    return ['-c', 'permissions.cafresohq = {filesystem = {%s}}' % rules,
            '-c', 'default_permissions = %s' % q('cafresohq'), *windows,
            '-c', 'projects = {%s}' % trust,
            # Codex starts each command by reading a file it keeps in ~/.codex,
            # which is shut, and then the command ends before it begins.
            '-c', 'features.shell_snapshot=false',
            '-c', 'shell_environment_policy.exclude = [%s]' % ', '.join(map(q, secret_names()))]


# Names this office used to offer. OpenAI has dropped them from Codex, and the
# first was the office's own choice for every Codex it hired, so a coworker still
# on one gets what Codex picks instead of a refusal.
_OLD_MODELS = ('gpt-4.1', 'gpt-4.1-mini', 'gpt-4o', 'gpt-4o-mini', 'o3', 'o4-mini')


def model_args(model):
    """`--model` only for a model somebody chose. Which ones a person may use
    depends on their plan and changes every few weeks; Codex knows, and uses the
    one in their own settings if they set one."""
    model = (model or '').strip()
    return [] if model in ('', 'default', *_OLD_MODELS) else ['--model', model]


# Codex saying it is trying again. If that fails too, a real error follows.
_RETRYING = re.compile(r'^(Reconnecting\.\.\.|Falling back from WebSockets)')


def _content_text(value):
    """Codex message content arrives as str, block-list, or nested dict —
    flatten whatever shape shows up into plain text."""
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for block in value:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                parts.append(block.get('text') or block.get('content')
                             or block.get('output_text') or '')
        return ''.join(parts)
    if isinstance(value, dict):
        return (value.get('text') or value.get('content')
                or value.get('message') or _content_text(value.get('content_parts')))
    return ''


def _summarize_stderr(s):
    """Codex sometimes dumps an entire upstream HTTP body into stderr. Trim to
    the actual error summary so the chat surface doesn't get blasted with HTML."""
    if not s:
        return ''
    m = re.search(r'failed to refresh available models:[^\n]+', s)
    refresh_hint = ''
    if m:
        refresh_hint = ('\n\nNote: the model-list refresh failed. Check that '
                        'OPENAI_API_KEY is set and the selected model is valid.')
    _BENIGN = ('Reading prompt from stdin', 'codex_models_manager',
               'failed to refresh available models')
    cleaned = []
    for line in s.splitlines():
        if line.startswith((' ', '"', '}', '{')):
            continue
        if '<!DOCTYPE' in line or '<html' in line:
            continue
        if any(p in line for p in _BENIGN):
            continue
        cleaned.append(line)
    return '\n'.join(cleaned)[:600].rstrip() + refresh_hint


class CodexDriver(Driver):
    MANIFEST = {
        'id': 'codex',
        'displayName': 'Codex',
        'sprite': 'coworker-codex',
        'kind': 'cli',
        'authMode': 'oauth-cli',
        'models': [],   # runtime-managed; default wire model below
        'capabilities': {'streaming': True, 'tools': True,
                         'artifacts': True, 'workspaces': True, 'mcp': True},
        'costHint': 'subscription',
    }
    DEFAULT_MODEL = ''   # Codex picks: see model_args

    def __init__(self):
        self.binary_override = os.environ.get('CAFRESOHQ_CODEX_BIN', '').strip()

    def resolve(self):
        """Absolute path to the codex binary, or ''. On Windows prefer
        codex.cmd — the extensionless npm wrapper is a shell script Windows
        can't exec (OSError 193 used to kill the HTTP connection)."""
        if self.binary_override and pathlib.Path(self.binary_override).is_file():
            return self.binary_override
        if sys.platform == 'win32':
            return (shutil.which('codex.cmd')
                    or shutil.which(self.binary_override or 'codex')
                    or shutil.which('codex') or '')
        return (shutil.which(self.binary_override or 'codex')
                or shutil.which('codex.cmd') or '')

    @staticmethod
    def detect_auth():
        try:
            if (pathlib.Path(os.environ.get('CODEX_HOME', '').strip() or (pathlib.Path.home() / '.codex')) / 'auth.json').is_file():
                return True, 'oauth'
            if os.environ.get('OPENAI_API_KEY', '').strip():
                return True, 'api-key'
        except OSError:
            pass
        return False, ''

    _LIVE_TTL = 20.0

    def session_live(self):
        """`codex login status` exits 0 when signed in. None when the CLI
        cannot run (a broken shim) — then the file is all there is."""
        bin_ = self.resolve()
        if not bin_:
            return None
        now = time.time()
        cached = getattr(self, '_live_cache', None)
        if cached and now - cached[0] < self._LIVE_TTL:
            return cached[1]
        value = None
        try:
            proc = subprocess.run([bin_, 'login', 'status'], capture_output=True, text=True,
                                  timeout=8, env=dict(os.environ, TERM='dumb'))
            out = ((proc.stdout or '') + (proc.stderr or '')).lower()
            if proc.returncode == 0 and 'not logged in' not in out:
                value = True
            elif proc.returncode != 0 and ('not logged in' in out or 'logged out' in out):
                value = False
        except Exception:
            value = None
        self._live_cache = (now, value)
        return value

    def forget_session(self):
        self._live_cache = None

    def detect_auth_live(self):
        authed, mech = self.detect_auth()
        if authed and mech == 'oauth' and self.session_live() is False:
            return False, 'expired'
        return authed, mech

    def detect(self, probe_version=False):
        bin_ = self.resolve()
        # A deep probe is the boss asking "check now": a sign-in finished in
        # a terminal, or on a page that had stopped looking, must not be
        # outlived by the twenty-second verdict cache (#436).
        if probe_version:
            self.forget_session()
        authed, mech = self.detect_auth_live() if probe_version else self.detect_auth()
        version, problem, pdetail = (probe_cli(bin_) if (bin_ and probe_version)
                                     else ('', '', ''))
        return {'installed': bool(bin_), 'authenticated': authed,
                'auth': mech, 'version': version, 'detail': bin_,
                # A probe that RAN and failed. Absent/'' means either
                # not probed or probed clean -- never 'broken'.
                'probeError': problem, 'probeDetail': pdetail}

    def list_models(self):
        """What this Codex offers, from its own catalog. [] when it will not say."""
        bin_ = self.resolve()
        if not bin_:
            return []
        try:
            out = subprocess.run([bin_, 'debug', 'models'], capture_output=True, timeout=15,
                                 stdin=subprocess.DEVNULL).stdout
            rows = json.loads(out.decode('utf-8', 'replace')).get('models') or []
            return [m['slug'] for m in rows if m.get('slug') and m.get('visibility') == 'list']
        except Exception:
            return []

    def configure(self, settings):
        path = str((settings or {}).get('binary') or '').strip()
        if path and not pathlib.Path(path).is_file():
            raise DriverError(f'not a file: {path}', status=400)
        self.binary_override = path
        return self.detect()

    def start_task(self, task):
        bin_ = self.resolve()
        if not bin_:
            raise DriverError('codex CLI not found — install via '
                              'npm i -g @openai/codex or set CAFRESOHQ_CODEX_BIN',
                              status=503)
        cwd = (task.get('cwd') or '').strip()
        if not cwd:
            raise DriverError('codex requires a working directory', status=503)

        prompt = (task.get('prompt') or '').strip()
        if not prompt:
            lines = []
            for m in (task.get('messages') or []):
                role = (m.get('role') or 'user').upper()
                content = (m.get('content') or '').strip()
                if content:
                    lines.append(f'{role}: {content}')
            prompt = '\n\n'.join(lines)
        if not prompt:
            raise DriverError('no prompt', status=400)
        # codex exec has no --append-system-prompt; the system text rides in
        # front of the prompt.
        system = (task.get('system') or '').strip()
        computer = task.get('computer')
        # addDirs are passed verbatim — the host sends the extra dirs beyond
        # the cwd's own root (matching the old /codex/stream behavior).
        hands = task.get('hands')
        held = (hands_args(bin_, hands) if hands else computer_args(computer) if computer else
                sandbox_args(bin_, cwd, task.get('addDirs') or [], bool(task.get('readOnly'))))
        if held == NO_HANDS:
            system = (system + '\n\n' + NO_HANDS_NOTE).strip()
        if task.get('room') and not computer and not hands and not task.get('readOnly'):
            held = [*held, *server_args('cafreso-room', task['room'])]
        if task.get('kit'):
            held = [*held, *server_args('cafreso-office', task['kit'], required=False)]
        if system:
            prompt = system + '\n\n' + prompt

        cmd = [bin_, 'exec',
               '--json',
               '--skip-git-repo-check',
               '-C', cwd, *held]
        # Codex talks directly to OpenAI (default provider).
        cmd += ['-c', 'model_provider="openai"']
        cmd += model_args(task.get('model'))
        # Nobody is there to answer, so a refused command goes back to Codex.
        # "untrusted" stood here; Codex 0.179 will not start with it.
        cmd += ['-c', 'approval_policy="never"']

        # Env fixups: Git Bash on PATH for Windows shell tools, drop the
        # \.codex\tmp\arg0 self-referential PATH entries codex leaves behind,
        # normalize the PATH key casing, and clear OPENAI_BASE_URL (codex uses
        # OpenAI directly; a leftover override breaks it).
        env = dict(os.environ)
        path_key = next((k for k in env if k.lower() == 'path'),
                        'Path' if sys.platform == 'win32' else 'PATH')
        path_value = env.get(path_key, '')
        for d in _GIT_BASH_DIRS:
            if os.path.isdir(d) and d not in path_value:
                path_value = d + os.pathsep + path_value
        path_value = os.pathsep.join(
            p for p in path_value.split(os.pathsep)
            if p and r'\.codex\tmp\arg0' not in p.lower())
        for k in [k for k in list(env) if k.lower() == 'path']:
            env.pop(k, None)
        # Write the key back under the name the parent actually used. Windows
        # env vars are case-insensitive so hardcoding 'Path' was harmless
        # there, but POSIX env vars are NOT: on macOS/Linux that deleted PATH
        # and handed codex a child env with only 'Path' set, so every shell
        # tool call it made ("git status", "npm test") died with
        # "command not found" while the run still reported success.
        env[path_key] = path_value
        env.pop('OPENAI_BASE_URL', None)

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True, bufsize=1, encoding='utf-8',
                cwd=cwd,
                env=env,
            )
        except (FileNotFoundError, OSError) as e:
            raise DriverError(f'spawn codex: {e}', status=500)

        handle = TaskHandle()
        handle.proc = proc
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
        except Exception as e:
            # Codex died before the prompt could be sent — surface the real
            # failure (bad profile, bad config, …) instead of a broken pipe.
            stderr_text = ''
            try:
                stderr_text = proc.stderr.read()[:1500]
            except Exception:
                pass
            self.cancel(handle)
            raise DriverError(
                f'codex exited before prompt could be sent: {e}'
                + (f' — {stderr_text}' if stderr_text else ''), status=500)

        stderr_buf = []
        def _drain():
            try:
                for line in proc.stderr:
                    stderr_buf.append(line)
            except Exception:
                pass
        reader = threading.Thread(target=_drain, daemon=True)
        reader.start()
        handle.private['stderrReader'] = reader
        handle.private['stderr'] = stderr_buf
        return handle

    def events(self, handle):
        proc = handle.proc
        yield ev_status('starting')
        # item.updated/item.completed re-send the full text of an item; track
        # what we already emitted per item id and forward only the delta.
        item_text_seen = {}
        events_seen = 0
        emitted = False
        try:
            for line in proc.stdout:
                if handle.cancelled.is_set():
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                events_seen += 1
                t = ev.get('type', '')

                if t in ('agent_message', 'message'):
                    text = _content_text(ev.get('content') or ev.get('message') or '')
                    if text:
                        emitted = True
                        yield ev_token(text)

                elif t in ('agent_message_delta', 'message_delta',
                           'response.output_text.delta'):
                    text = ev.get('delta') or ev.get('text') or ev.get('content') or ''
                    if text:
                        emitted = True
                        yield ev_token(str(text))

                elif t in ('item.updated', 'item.completed'):
                    item = ev.get('item') or {}
                    item_type = item.get('type', '')
                    if item_type == 'mcp_tool_call' and t == 'item.completed':
                        emitted = True
                        call = str(item.get('id') or '')
                        yield ev_tool_call(call, item.get('tool') or 'tool', item.get('arguments') or {})
                        yield ev_tool_result(call, item.get('status') != 'failed', _content_text(
                            (item.get('result') or {}).get('content') or (item.get('error') or {}).get('message'))[:2000])
                    elif item_type == 'error':
                        msg = item.get('message') or item.get('text') or json.dumps(item)
                        # The cloud-requirements approval_policy downgrade
                        # notice always fires for `codex exec` and the run
                        # still completes — pure noise, don't surface it.
                        if not (_RETRYING.search(msg) or 'disallowed by requirements' in msg
                                or 'falling back to required value' in msg):
                            emitted = True
                            yield ev_error(msg, recoverable=True)
                    elif (item.get('role') == 'assistant'
                          or item_type in ('message', 'agent_message')):
                        text = (item.get('text')
                                or _content_text(item.get('content') or item.get('message')))
                        item_id = item.get('id') or ev.get('item_id') or 'assistant'
                        prior = item_text_seen.get(item_id, '')
                        if text and text.startswith(prior):
                            delta = text[len(prior):]
                        elif text and text != prior:
                            delta = text
                        else:
                            delta = ''
                        item_text_seen[item_id] = text or prior
                        if delta:
                            emitted = True
                            yield ev_token(delta)

                elif t in ('turn.completed', 'response.completed'):
                    u = ev.get('usage') or {}
                    if u:
                        yield ev_usage(u.get('input_tokens'), u.get('output_tokens'), self.MANIFEST['costHint'])
                    text = _content_text(ev.get('last_agent_message')
                                         or ev.get('message') or '')
                    if text:
                        emitted = True
                        yield ev_token(text)

                elif t == 'function_call':
                    emitted = True
                    yield ev_tool_call(str(ev.get('call_id') or ''),
                                       ev.get('name') or ev.get('function') or 'tool',
                                       ev.get('arguments') or ev.get('input') or {})

                elif t == 'function_call_output':
                    output = ev.get('output') or ''
                    if output:
                        emitted = True
                        yield ev_tool_result(str(ev.get('call_id') or ''),
                                             True, str(output)[:2000])

                elif t in ('error', 'turn.failed'):
                    msg = (ev.get('message')
                           or (ev.get('error') or {}).get('message') or str(ev))
                    if t == 'error' and _RETRYING.search(msg):
                        continue
                    emitted = True
                    yield ev_error(msg, recoverable=True)
        finally:
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        stderr_text = said_on_stderr(handle)
        rc = proc.returncode
        # Three endings that all used to look like a silent successful run:
        # non-zero exit, zero exit with no events, zero exit + stderr noise.
        if rc and rc not in (0, None):
            yield ev_error(explain_failure('Codex', _summarize_stderr(stderr_text) or stderr_text, rc))
        elif not emitted:
            hint = (_summarize_stderr(stderr_text)
                    or '(no stdout, no stderr — likely the OS blocked the nested codex spawn)')
            yield ev_error(f'returned no content (events seen: {events_seen}, '
                           f'exit: {rc}). {hint}')
        else:
            summary = _summarize_stderr(stderr_text) if stderr_text else ''
            yield ev_done(f'codex stderr: {summary[:300]}' if summary else '')
