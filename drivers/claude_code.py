"""Claude Code driver — the local `claude` CLI behind the driver contract.

First driver extracted from serve.py (DRIVER_CONTRACT.md §5 step 1) because its
native stream-json output is closest to the canonical event schema, so the
translation layer here is the thinnest. The user's already-authenticated CLI
does the auth; serve.py never touches key material.
"""
import json
import os
import pathlib
import time
import shutil
import subprocess
import threading

from .base import (HANDS, HANDS_WAIT_MS, Driver, DriverError, TaskHandle, ev_done, ev_error, explain_failure,
                   ev_status, ev_token, ev_tool_call, ev_tool_result, ev_usage,
                   probe_cli, said_on_stderr)

# Tool names the CLI accepts for --disallowed-tools when a task runs with
# tools off. --allowed-tools '' (empty string) is rejected by the CLI; a
# disallow list is the correct idiom for "chat only".
_ALL_TOOLS = ('Bash,Edit,Write,MultiEdit,NotebookEdit,WebFetch,WebSearch,'
              'TodoWrite,Task')

# What the CLI can touch this machine with by itself.
_OWN_HANDS = 'Bash,BashOutput,KillShell,Read,Glob,Grep,Edit,Write,MultiEdit,NotebookEdit,Task,Agent'

# A task with `talkOnly` gets words and nothing else. _ALL_TOOLS is not enough
# for that: it leaves Read, Glob, Grep and the member's own MCP servers, and
# their CLAUDE.md goes along with every prompt.
_TALK_ONLY = ('--tools', '', '--strict-mcp-config', '--disable-slash-commands',
              '--setting-sources', '', '--no-session-persistence', '--include-partial-messages')
_NOT_HELD = 'Claude Code on this computer could not be kept to talking only, so it was stopped.'

# Pre-approving one of these by name approves it for the whole disk, sign-ins
# and keys included. So they are never pre-approved: the permission mode lets
# them work in the task's own folders, and the CLI refuses them anywhere else.
_FILE_TOOLS = ('Read', 'Glob', 'Grep', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit')
_CHANGES = ('Bash', 'Edit', 'Write', 'NotebookEdit')
_NOTES_MAX = 40000


def _folder_notes(cwd):
    """The folder's CLAUDE.md, which --setting-sources user leaves out."""
    p = pathlib.Path(cwd or '.') / 'CLAUDE.md'
    try:
        # Not through a link: it could name any file on the disk.
        if p.is_symlink() or not p.is_file():
            return ''
        with open(str(p), encoding='utf-8', errors='replace') as f:
            text = f.read(_NOTES_MAX).strip()
    except OSError:
        return ''
    return 'Notes this folder keeps for you, from its CLAUDE.md:\n' + text if text else ''


# Git Bash locations prepended to PATH on Windows so the CLI's Bash tool can
# find bash.exe (without this it exits 255, "cannot find the path specified").
_GIT_BASH_DIRS = (r'C:\Program Files\Git\usr\bin',
                  r'C:\Program Files\Git\bin',
                  r'C:\Program Files\Git\mingw64\bin')


class ClaudeCodeDriver(Driver):
    MANIFEST = {
        'id': 'claude-code',
        'displayName': 'Claude',
        'sprite': 'coworker-claude',
        'kind': 'cli',
        'authMode': 'oauth-cli',
        'models': [],   # runtime-managed; --model passes through when set
        'capabilities': {'streaming': True, 'tools': True,
                         'artifacts': True, 'workspaces': True, 'mcp': True},
        'costHint': 'subscription',
    }

    def __init__(self):
        self.binary_override = os.environ.get('CAFRESOHQ_CLAUDE_BIN', '').strip()

    # ── lifecycle ────────────────────────────────────────────────────────────
    def resolve(self):
        """Absolute path to the claude binary, or ''."""
        if self.binary_override and pathlib.Path(self.binary_override).is_file():
            return self.binary_override
        # shutil.which respects PATH and Windows .cmd/.exe extensions.
        return shutil.which(self.binary_override or 'claude') or ''

    @staticmethod
    def detect_auth():
        """(authenticated, mechanism) via file/env checks only — no key
        material is read or returned. False is a hint, not a verdict (macOS
        keychain-stored creds have no file to see)."""
        home = pathlib.Path.home()
        # CLAUDE_CONFIG_DIR moves BOTH files into one folder (the fleet image points it at the
        # /data volume so a subscription sign-in survives a rebuild); look where the CLI does.
        cfg_dir = os.environ.get('CLAUDE_CONFIG_DIR', '').strip()
        base = pathlib.Path(cfg_dir) if cfg_dir else home / '.claude'
        try:
            if (base / '.credentials.json').is_file():
                return True, 'oauth'
            cfg = (base / '.claude.json') if cfg_dir else (home / '.claude.json')
            if cfg.is_file():
                try:
                    if '"oauthAccount"' in cfg.read_text(encoding='utf-8',
                                                         errors='ignore'):
                        return True, 'oauth'
                except OSError:
                    pass
            if os.environ.get('ANTHROPIC_API_KEY', '').strip():
                return True, 'api-key'
        except OSError:
            pass
        return False, ''

    # Cached briefly so the roster poll does not spawn the CLI every few seconds.
    _LIVE_TTL = 20.0

    def session_live(self):
        """True / False from the CLI's own `auth status`, None when it cannot say."""
        bin_ = self.resolve()
        if not bin_:
            return None
        now = time.time()
        cached = getattr(self, '_live_cache', None)
        if cached and now - cached[0] < self._LIVE_TTL:
            return cached[1]
        value = None
        try:
            proc = subprocess.run([bin_, 'auth', 'status', '--json'], capture_output=True, text=True,
                                  timeout=8, env=dict(os.environ, TERM='dumb'))
            data = json.loads((proc.stdout or '').strip() or '{}')
            if isinstance(data, dict) and 'loggedIn' in data:
                value = bool(data['loggedIn'])
        except Exception:
            value = None
        self._live_cache = (now, value)
        return value

    def forget_session(self):
        self._live_cache = None

    def detect_auth_live(self):
        """detect_auth(), then the CLI's own word: a file the CLI no longer
        honours is 'expired', not signed in."""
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

    def can_talk_only(self):
        """Whether this claude knows every switch _TALK_ONLY needs."""
        bin_ = self.resolve()
        try:
            which = bin_ and (bin_, os.stat(bin_).st_mtime)
        except OSError:
            return False
        if not which:
            return False
        cached = getattr(self, '_talk_cache', None)
        if cached and cached[0] == which:
            return cached[1]
        try:
            out = subprocess.run([bin_, '--help'], capture_output=True, text=True, timeout=15,
                                 stdin=subprocess.DEVNULL, env=dict(os.environ, TERM='dumb')).stdout or ''
        except (OSError, subprocess.SubprocessError):
            return False        # not remembered: a slow start is not an answer
        ok = all(flag in out for flag in _TALK_ONLY if flag)
        self._talk_cache = (which, ok)
        return ok

    def configure(self, settings):
        path = str((settings or {}).get('binary') or '').strip()
        if path and not pathlib.Path(path).is_file():
            raise DriverError(f'not a file: {path}', status=400)
        self.binary_override = path
        return self.detect()

    def start_task(self, task):
        bin_ = self.resolve()
        if not bin_:
            raise DriverError('claude CLI not found — install Claude Code or '
                              'set CAFRESOHQ_CLAUDE_BIN', status=503)

        prompt = (task.get('prompt') or '').strip()
        if not prompt:
            # Flatten chat history for non-interactive --print mode: roles get
            # prefixed so the model sees the conversation shape.
            lines = []
            for m in (task.get('messages') or []):
                role = (m.get('role') or 'user').upper()
                content = (m.get('content') or '').strip()
                if content:
                    lines.append(f'{role}: {content}')
            prompt = '\n\n'.join(lines)
        if not prompt:
            raise DriverError('no prompt', status=400)

        tools = [t for t in (task.get('tools') or []) if t]
        # The office's computer tools replace the CLI's own hands: same machine,
        # but in the office's sandbox and behind the office's approvals.
        computer = task.get('computer') if tools else None
        room = task.get('room') if tools and not computer else None
        hands = task.get('hands')
        cmd = [bin_, '--print',
               '--output-format', 'stream-json',
               '--verbose',
               '--input-format', 'text']
        kit = task.get('kit')          # the coworker's memory, skills and connectors
        ours = {**({'cafreso-computer': computer} if computer else {}), **({'cafreso-office': kit} if kit else {}),
                **({'cafreso-room': room} if room else {})}     # commands run in the job's room, never here
        kits = [*(['mcp__cafreso-office'] if kit else []), *(['mcp__cafreso-room'] if room else [])]
        talk_only = bool(task.get('talkOnly'))
        system = (task.get('system') or '').strip()
        if talk_only:
            if tools or kit or not self.can_talk_only():
                raise DriverError(_NOT_HELD, status=503)
            cmd += _TALK_ONLY
            # A file, not an argument: it can be longer than a command line may
            # be, and other accounts can read a command line.
            note = os.path.join(task['cwd'], 'system.txt')
            with open(note, 'x', encoding='utf-8') as f:
                f.write(system or 'You are a helpful assistant.')
            cmd += ['--system-prompt-file', note]
            system = ''
        else:
            # A folder can carry its own Claude settings, and with --print
            # their hooks run with nobody asked. Only the person's own count.
            cmd += ['--setting-sources', 'user']
            system = '\n\n'.join(t for t in (system, _folder_notes(task.get('cwd'))) if t)
        if ours:
            cmd += ['--mcp-config', json.dumps({'mcpServers': ours})]
        if talk_only:
            pass
        elif hands:
            # --tools names every tool of its own it is given at all, so one a
            # later version adds is not among them. Its config goes in a file:
            # on Windows claude can be a .cmd, and cmd.exe mangles quotes.
            conf = pathlib.Path(task['cwd']) / 'tools.json'
            conf.write_text(json.dumps({'mcpServers': {HANDS: hands}}), encoding='utf-8')
            cmd += ['--mcp-config', str(conf), '--strict-mcp-config',
                    '--tools', ','.join(tools), '--disable-slash-commands',
                    '--allowed-tools', ','.join(['mcp__' + HANDS, *tools])]
        elif computer:
            cmd += ['--strict-mcp-config',
                    '--allowed-tools', ','.join(['mcp__cafreso-computer', *kits,
                                                 *(t for t in tools if t.startswith('Web'))]),
                    '--disallowed-tools', _OWN_HANDS]
        elif tools:
            edits = any(t in tools for t in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'))
            cmd += ['--permission-mode', 'acceptEdits' if edits else 'default']
            free = [*(t for t in tools if t not in _FILE_TOOLS), *kits]
            if free:
                cmd += ['--allowed-tools', ','.join(free)]
            # The member's own Claude settings may allow more than this task does.
            extra = [t for t in _CHANGES if t not in tools]
            if extra:
                cmd += ['--disallowed-tools', ','.join(extra)]
            for d in (task.get('addDirs') or []):
                cmd += ['--add-dir', d]
        else:
            cmd += (['--allowed-tools', ','.join(kits)] if kits else []) + ['--disallowed-tools', _ALL_TOOLS]
        model = (task.get('model') or '').strip()
        if model:
            cmd += ['--model', model]
        if system:
            cmd += ['--append-system-prompt', system]

        env = dict(os.environ)
        if ours:            # a person may take half an hour to answer
            env.setdefault('MCP_TOOL_TIMEOUT', '2400000')
            # These are its only hands: load them, rather than leave them to be looked for.
            env.setdefault('ENABLE_TOOL_SEARCH', 'false')
        if hands:
            env.update(MCP_TOOL_TIMEOUT=str(HANDS_WAIT_MS), ENABLE_TOOL_SEARCH='false',
                       # The person's own claude_approval_hook.py steps aside:
                       # the office is already asking.
                       CAFRESOHQ_OFFICE_ASKS='1')
        for d in reversed(_GIT_BASH_DIRS):
            if os.path.isdir(d) and d not in env.get('PATH', ''):
                env['PATH'] = d + os.pathsep + env.get('PATH', '')

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True, bufsize=1, encoding='utf-8',
                cwd=(task.get('cwd') or None),
                env=env,
            )
        except (FileNotFoundError, OSError) as e:
            raise DriverError(f'spawn: {e}', status=500)

        handle = TaskHandle()
        handle.proc = proc
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
        except OSError:
            # It quit without reading the question: not signed in, a switch it
            # does not know. What it printed and how it exited say why, and
            # stream() reports both; "stdin: Broken pipe" said nothing.
            pass
        except Exception as e:
            self.cancel(handle)
            raise DriverError(f'stdin: {e}', status=500)

        # Drain stderr in a thread so the pipe doesn't fill up and stall the
        # CLI; kept on the handle to surface on a silent non-zero exit.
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
        handle.private['talkOnly'] = talk_only
        return handle

    def events(self, handle):
        proc = handle.proc
        yield ev_status('starting')
        in_tok = out_tok = 0
        emitted = False
        # Latched cause of a failed turn, read by the terminal branch below.
        # Every other driver in this package already keeps one: #282 taught
        # local_http.py that a stream which dies after a few tokens must not
        # terminate with a success event, and codex.py / gemini_cli.py both
        # end a non-zero exit as ev_error whether or not text arrived first.
        # This driver — the office's flagship one — was the odd one out on
        # both counts. See the tail.
        err = ''
        # What Claude Code itself said in place of the model: not signed in,
        # out of usage. It comes dressed as the reply, and streamed as one it
        # passed for an answer, so Settings called an AI nobody had signed in
        # to "Working". Held here until the result says which it was.
        own_words = ''
        # talkOnly: the CLI's first line lists what it loaded. Nothing it says
        # is passed on until that list is known to be empty.
        talk_only = handle.private.get('talkOnly')
        held = not talk_only
        pieces = False        # this turn's text is arriving piece by piece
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
                # stream-json wraps Anthropic message events:
                #   {"type":"system","subtype":"init", ...}
                #   {"type":"assistant","message":{"content":[...],"usage":{...}}}
                #   {"type":"user","message":{"content":[{"type":"tool_result",...}]}}
                #   {"type":"result","result":"…","usage":{...}}
                t = ev.get('type')
                if talk_only and t == 'system' and ev.get('subtype') == 'init':
                    held = ev.get('tools') == [] and ev.get('mcp_servers') == []
                if not held and t != 'result' and (t != 'system' or ev.get('subtype') == 'init'):
                    err = _NOT_HELD
                    proc.kill()
                    break
                if t == 'stream_event':       # only with --include-partial-messages
                    d = (ev.get('event') or {}).get('delta') or {}
                    if d.get('type') == 'text_delta' and d.get('text'):
                        emitted = pieces = True
                        yield ev_token(d['text'])
                    if d.get('stop_reason'):
                        handle.private['cut'] = d['stop_reason'] == 'max_tokens'
                elif t == 'assistant':
                    msg = ev.get('message') or {}
                    for block in (msg.get('content') or []):
                        bt = block.get('type')
                        if bt == 'text' and msg.get('model') == '<synthetic>':
                            own_words = own_words or str(block.get('text') or '').strip()
                            continue
                        if bt == 'text' and pieces:
                            continue
                        if bt == 'text' and block.get('text'):
                            emitted = True
                            yield ev_token(block['text'])
                        elif bt == 'tool_use':
                            # The CLI's own PreToolUse hook handles approvals
                            # (serve.py /approvals bridge), so these stream as
                            # informational — they drive the office animation.
                            yield ev_tool_call(block.get('id') or '',
                                               block.get('name') or '',
                                               block.get('input') or {})
                    u = msg.get('usage')
                    if u:
                        in_tok = u.get('input_tokens', in_tok)
                        out_tok = u.get('output_tokens', out_tok)
                elif t == 'user':
                    msg = ev.get('message') or {}
                    for block in (msg.get('content') or []):
                        if block.get('type') == 'tool_result':
                            content = block.get('content')
                            if isinstance(content, list):
                                content = ' '.join(
                                    c.get('text', '') for c in content
                                    if isinstance(c, dict))
                            yield ev_tool_result(
                                block.get('tool_use_id') or '',
                                not block.get('is_error'),
                                str(content or '')[:200])
                elif t == 'result':
                    u = ev.get('usage') or {}
                    in_tok = u.get('input_tokens', in_tok)
                    out_tok = u.get('output_tokens', out_tok)
                    # The CLI's own verdict on the turn, and the only place it
                    # states one: `subtype` is 'success' on a clean finish and
                    # names the failure otherwise ('error_max_turns',
                    # 'error_during_execution'), with `is_error` saying the
                    # same as a bool. Neither field was read, so a turn the
                    # CLI itself declared failed reached the tail below
                    # indistinguishable from a finished one.
                    sub = str(ev.get('subtype') or '')
                    if ev.get('is_error') or (sub and sub != 'success'):
                        err = (str(ev.get('result') or '').strip()
                               or sub or 'the CLI reported a failed turn')
                elif t == 'error':
                    err = str(ev.get('message') or ev)
                    break
        finally:
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if in_tok or out_tok:
            yield ev_usage(in_tok, out_tok, self.MANIFEST['costHint'])
        # A finished turn is the ONE ending that gets ev_done. The old test
        # here was `returncode and not emitted and not (in_tok or out_tok)`:
        # a CLI that streamed half a paragraph and then died — OOM, killed,
        # a hook refusal, a dropped API socket — exited non-zero with
        # `emitted` True and terminated with a success event, and usage alone
        # was enough to excuse it even when no text ever arrived, because the
        # first assistant message carries usage. The host reads the terminal
        # event as the verdict: base.run_task_text() marks "stopped early"
        # only when an error event was seen, and the task card goes green
        # above a reply that stops mid-sentence. Non-zero exit is a failure
        # however much text preceded it — codex.py and gemini_cli.py have
        # always said so; recoverable marks that the words already yielded
        # stand and this only says where the reply stops.
        if own_words and not err and not emitted and not proc.returncode:
            emitted = True
            yield ev_token(own_words)
        if own_words and err:
            err = explain_failure('Claude Code', own_words) or err
        if err:
            yield ev_error(err[:600], recoverable=bool(emitted))
        elif proc.returncode:
            stderr_text = said_on_stderr(handle)
            yield ev_error(explain_failure('Claude', stderr_text, proc.returncode),
                           recoverable=bool(emitted))
        else:
            yield ev_done()
