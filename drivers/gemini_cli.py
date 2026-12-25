"""Gemini CLI driver — Google's `gemini --prompt` behind the driver contract.

The last un-checked item in DRIVER_CONTRACT.md §5 step 2. Gemini CLI was the
one bespoke integration style never folded in: it lived only in
pty_server.py's /terminal/run (still there, unchanged — the PTY terminal is
parked off the newcomer path per north-star §5, so its own spawn stays as
is). This driver gives the contract-native paths (POST /agent/stream,
night_runner) the same access serve.py's other four CLIs already have.

Auth comes from `~/.gemini/oauth_creds.json` (Google account login) or
GEMINI_API_KEY/GOOGLE_API_KEY — never from us. The host must only pass a cwd
it has already validated.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading

from .base import (HANDS, HANDS_WAIT_MS, Driver, DriverError, TaskHandle, ev_done, ev_error,
                   explain_failure, ev_status, ev_token, ev_tool_call, ev_tool_result, ev_usage,
                   probe_cli, said_on_stderr)

# Gemini's plain-text stdout carries spinner/color escapes; strip them so a
# chat bubble or a filed note never carries raw ANSI.
_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')


# How much Gemini may do with nobody there to ask. `--yolo` stood here: it
# approved every shell command, and Gemini runs those with no sandbox, so one
# could read or change anything the person can. auto_edit lets it read and edit
# files, which Gemini keeps to the working folder, and takes the shell away.
APPROVAL = ('--approval-mode', 'auto_edit')


def model_args(model):
    """`--model` only for a model somebody chose. Left alone, Gemini picks one
    the account can use; Google keeps 2.5 for people who already used it, and
    1.5 is gone."""
    model = (model or '').strip()
    return [] if model in ('', 'default') or model.startswith('gemini-1.5') else ['--model', model]


# What a folder's .gemini may hold and still do nothing by itself: the files of
# Google's code review app. Anything else there (settings, hooks, extensions,
# tool servers) can start programs with nobody asked.
_HARMLESS = {'config.yaml', 'styleguide.md'}
# Gemini fills in what is missing here from a .env in the folder, and these say
# where the person's key is sent. An empty one counts as set.
_NOT_FROM_THE_FOLDER = ('GOOGLE_GEMINI_BASE_URL', 'GOOGLE_VERTEX_BASE_URL', 'CODE_ASSIST_ENDPOINT',
                        'GEMINI_SANDBOX_PROXY_COMMAND', 'OTEL_EXPORTER_OTLP_ENDPOINT')


def _in_this_folder(cwd):
    """The environment to work in `cwd` with. Gemini will not start in a folder
    nobody has trusted, and one that is trusted may run its own commands. So the
    office trusts it for this one run, after looking."""
    try:
        own = {f.name.lower() for f in (pathlib.Path(cwd) / '.gemini').iterdir()} - _HARMLESS
    except (FileNotFoundError, NotADirectoryError):
        own = set()
    except OSError:
        own = {'?'}
    if own:
        raise DriverError('This folder has its own Gemini settings (in .gemini), and those can run commands '
                          'without asking you. Move them out of the folder, or pick another AI.', status=400)
    return {**{k: '' for k in _NOT_FROM_THE_FOLDER}, **os.environ, 'GEMINI_CLI_TRUST_WORKSPACE': 'true'}
# Everything refused, then the office's tools let through. Gemini puts both above
# the person's own rules. Two files, because it skips a whole file over one rule
# it cannot read: whatever happens to the second, the first still refuses.
_POLICY = {
    'refuse.toml': '[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 1\n',
    'hands.toml': f'[[rule]]\nmcpName = "{HANDS}"\ntoolName = "*"\ndecision = "allow"\npriority = 999\n',
}


def hold_to_hands(folder, hands):
    """For a job where a person approves every change and command: the office's
    tools for that job, and nothing else. → (arguments, environment).

    Two locks, and either holds alone. `folder` is the empty one the office just
    made, and Gemini lets a project's settings beat the person's, so ours take
    away its own tools, hooks and other tool servers. (Its system settings file
    beats both, but it skips one it finds in a temp folder and carries on.) The
    second is a set of rules, which it takes from anywhere; a Gemini too old for
    that will not start with it."""
    folder = pathlib.Path(folder)
    server = dict(hands, trust=True, timeout=HANDS_WAIT_MS)
    # Gemini keeps anything that looks like a key from a tool server unless it
    # is named here. The name only: Gemini fills it in.
    if os.environ.get('CAFRESOHQ_API_KEY', '').strip():
        server['env'] = dict(hands['env'], CAFRESOHQ_API_KEY='$CAFRESOHQ_API_KEY')
    (folder / '.gemini').mkdir()
    (folder / '.gemini' / 'settings.json').write_text(json.dumps({
        'tools': {'core': [f'mcp_{HANDS}_*'], 'allowed': [], 'discoveryCommand': '', 'callCommand': ''},
        'mcp': {'allowed': [HANDS], 'serverCommand': ''},
        'hooksConfig': {'enabled': False}, 'skills': {'enabled': False},
        'mcpServers': {HANDS: server}}), encoding='utf-8')
    (folder / 'policy').mkdir()
    for name, rule in _POLICY.items():
        (folder / 'policy' / name).write_text(rule, encoding='utf-8')
    return (['--approval-mode', 'default', '--admin-policy', str(folder / 'policy'),
             '--allowed-mcp-server-names', HANDS, '--extensions', 'none', '--output-format', 'stream-json'],
            # An untrusted folder's settings are not read. This one is ours.
            {'GEMINI_CLI_TRUST_WORKSPACE': 'true'})


class GeminiCliDriver(Driver):
    MANIFEST = {
        'id': 'gemini',
        'displayName': 'Gemini',
        'sprite': 'coworker-gemini',
        'kind': 'cli',
        'authMode': 'oauth-cli',
        'models': [],   # runtime-managed; default wire model below
        'capabilities': {'streaming': True, 'tools': True,
                         'artifacts': True, 'workspaces': True},
        'costHint': 'subscription',
    }
    DEFAULT_MODEL = ''   # Gemini picks: see model_args

    def __init__(self):
        self.binary_override = os.environ.get('CAFRESOHQ_GEMINI_BIN', '').strip()

    def resolve(self):
        """Absolute path to the gemini binary, or ''. Same OSError-193
        reasoning as codex: on Windows the extensionless npm wrapper is a
        shell script Windows can't exec, so prefer gemini.cmd."""
        if self.binary_override and pathlib.Path(self.binary_override).is_file():
            return self.binary_override
        if sys.platform == 'win32':
            return (shutil.which('gemini.cmd')
                    or shutil.which(self.binary_override or 'gemini')
                    or shutil.which('gemini') or '')
        return shutil.which(self.binary_override or 'gemini') or shutil.which('gemini.cmd') or ''

    # Set when a real run was turned away for a reason signing in again will
    # not cure (Google refusing the account type). The sign-in files are
    # still on disk, so detect_auth() keeps answering True; without this the
    # front desk went on saying "We found your Google sign-in" above a
    # coworker that could never answer. Cleared by the next run that works.
    refused = ''

    @staticmethod
    def detect_auth():
        try:
            gdir = pathlib.Path.home() / '.gemini'
            if ((gdir / 'oauth_creds.json').is_file()
                    or (gdir / 'google_accounts.json').is_file()):
                return True, 'oauth'
            if (os.environ.get('GEMINI_API_KEY', '').strip()
                    or os.environ.get('GOOGLE_API_KEY', '').strip()):
                return True, 'api-key'
        except OSError:
            pass
        return False, ''

    def detect(self, probe_version=False):
        bin_ = self.resolve()
        authed, mech = self.detect_auth()
        version, problem, pdetail = (probe_cli(bin_) if (bin_ and probe_version)
                                     else ('', '', ''))
        return {'installed': bool(bin_), 'authenticated': authed,
                'auth': mech, 'version': version, 'detail': bin_,
                'refused': type(self).refused,
                # A probe that RAN and failed. Absent/'' means either
                # not probed or probed clean -- never 'broken'.
                'probeError': problem, 'probeDetail': pdetail}

    def configure(self, settings):
        path = str((settings or {}).get('binary') or '').strip()
        if path and not pathlib.Path(path).is_file():
            raise DriverError(f'not a file: {path}', status=400)
        self.binary_override = path
        return self.detect()

    def start_task(self, task):
        bin_ = self.resolve()
        if not bin_:
            raise DriverError('gemini CLI not found — install via '
                              'npm i -g @google/gemini-cli or set CAFRESOHQ_GEMINI_BIN',
                              status=503)
        cwd = (task.get('cwd') or '').strip()
        if not cwd:
            raise DriverError('gemini requires a working directory', status=503)

        if task.get('readOnly'):
            raise DriverError('The Gemini command line cannot be held to looking only. '
                              'Pick another AI for this, or let it edit.', status=400)
        env = _in_this_folder(cwd)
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
        system = (task.get('system') or '').strip()
        if system:
            prompt = system + '\n\n' + prompt

        # The prompt goes in argv, not stdin — gemini reads --prompt and runs
        # once, printing the answer to stdout.
        hands = task.get('hands')
        held, more = hold_to_hands(cwd, hands) if hands else (APPROVAL, {})
        cmd = [bin_, *held, '--prompt', prompt]
        cmd += model_args(task.get('model'))

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True, bufsize=1, encoding='utf-8',
                cwd=cwd,
                env={**env, **more},
            )
        except (FileNotFoundError, OSError) as e:
            raise DriverError(f'spawn gemini: {e}', status=500)

        handle = TaskHandle()
        handle.proc = proc
        handle.private['json'] = bool(hands)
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
        emitted, failed = False, ''
        try:
            while handle.private.get('json'):
                line = proc.stdout.readline()
                if not line or handle.cancelled.is_set():
                    break
                try:
                    ev = json.loads(line)
                    kind = ev.get('type')
                except (ValueError, AttributeError):
                    continue
                if kind == 'message' and ev.get('role') == 'assistant' and ev.get('content'):
                    emitted = True
                    yield ev_token(str(ev['content']))
                elif kind == 'tool_use':
                    emitted = True
                    yield ev_tool_call(str(ev.get('tool_id') or ''), ev.get('tool_name') or 'tool', ev.get('parameters') or {})
                elif kind == 'tool_result':
                    yield ev_tool_result(str(ev.get('tool_id') or ''), ev.get('status') != 'error', str(ev.get('output') or '')[:2000])
                elif kind == 'result':
                    if ev.get('status') == 'error':
                        failed = str((ev.get('error') or {}).get('message') or 'the run failed')
                    s = ev.get('stats') or {}
                    if s.get('total_tokens'):
                        yield ev_usage(s.get('input_tokens') or 0, s.get('output_tokens') or 0, self.MANIFEST['costHint'])
            while not handle.private.get('json'):
                if handle.cancelled.is_set():
                    break
                chunk = proc.stdout.read(256)
                if not chunk:
                    break
                clean = _ANSI_RE.sub('', chunk)
                if clean:
                    emitted = True
                    yield ev_token(clean)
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
        if failed or rc and rc not in (0, None):
            why = explain_failure('Gemini', '\n'.join(filter(None, (failed, stderr_text))), rc)
            if 'no longer lets this kind of account' in why:
                type(self).refused = why
            yield ev_error(why)
        elif not emitted:
            hint = (explain_failure('Gemini', stderr_text)
                    or 'is the gemini CLI logged in? run it once in PTY mode to authenticate')
            yield ev_error(f'gemini returned no content — {hint}')
        else:
            type(self).refused = ''
            yield ev_done()
