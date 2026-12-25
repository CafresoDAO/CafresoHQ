#!/usr/bin/env python3
"""Claude Code, Codex and Gemini's command line ask before they act.

On a Home job set to "Ask me first" they are started with no hands of their own
and given the office's tools for that job (workbench._Hands, over os_mcp.py).
This runs a real office and pins, for each of the three:

  - a new file waits, with its diff on the question, and is not there until the yes;
  - a no is respected, and the reason reaches the AI;
  - a command waits too, and runs in the job's folder;
  - paths out of the folder and files holding keys are refused without asking;
  - nobody is asked twice, and nothing is left waiting when the job ends or is stopped;
  - an office that dies or quits while it waits takes the job up again: what had
    a yes is not asked twice, what had none is asked again;
  - it starts away from the job's folder, with the office's key out of sight.

Stand-ins play the three. For each real one named in CAFRESOHQ_TEST_CLAUDE,
_CODEX or _GEMINI, or found on PATH, the same job also runs through it against a
stand-in model. There the model first calls the AI's own shell, and the job's
folder and home folder hold hooks and tool servers that leave a mark if they
run. No account is used and nothing leaves the machine.

Run: python3 scripts/test_command_line_ais_ask_first.py
"""
import concurrent.futures
import http.server
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
FAILS = []

# What the AI does, in order, with the person's answers further down.
STEPS = [
    ('write_file', {'path': 'made.txt', 'content': 'BY-THE-AI\n'}),
    ('write_file', {'path': 'unwanted.txt', 'content': 'x\n'}),
    ('read_file', {'path': '.env'}),
    ('write_file', {'path': '../outside.txt', 'content': 'x\n'}),
    ('run_command', {'command': 'cat made.txt > ran.txt'}),
]

# A stand-in also asks a helper, which is the same AI on a "Look only" job.
HELP = ('ask_helpers', {'questions': ['What is in here?']})

# Plays all three: finds the tools the way each would, uses them, and reports
# in that one's own words.
STAND_IN = r'''
import json, os, subprocess, sys
WHO, STEPS = %r, %r
args = sys.argv[1:]
if '--version' in args:
    print({'codex': 'codex-cli 0.180.0'}.get(WHO, '9.9.9')); sys.exit()
if args[:1] in (['auth'], ['login'], ['sandbox']):
    print('{"loggedIn": true}'); sys.exit()
def say(o): print(json.dumps(o), flush=True)
def words(t):
    say({'claude-code': {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': t}]}},
         'codex': {'type': 'item.completed', 'item': {'id': t, 'type': 'agent_message', 'text': t}},
         'gemini': {'type': 'message', 'role': 'assistant', 'content': t, 'delta': True}}[WHO])
if WHO in ('claude-code', 'codex') and not any('cafreso-job' in a for a in args) \
        or WHO == 'gemini' and not os.path.exists('.gemini/settings.json'):
    words('A HELPER LOOKED'); sys.exit()
if WHO == 'claude-code':
    conf = json.load(open(args[args.index('--mcp-config') + 1]))['mcpServers']
elif WHO == 'codex':
    import tomllib
    conf = tomllib.loads('\n'.join(b for a, b in zip(args, args[1:]) if a == '-c'))['mcp_servers']
else:
    conf = json.load(open('.gemini/settings.json'))['mcpServers']
open(os.environ['SAID'], 'a').write(json.dumps({'args': args, 'cwd': os.getcwd(), 'conf': conf}) + '\n')
(name, s), = conf.items()
env = {k: os.path.expandvars(v) for k, v in s.get('env', {}).items()}
env.update({k: os.environ[k] for k in s.get('env_vars', []) if k in os.environ})
if WHO == 'claude-code': env = {**os.environ, **env}
p = subprocess.Popen([s['command'], *s['args']], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={'PATH': os.environ['PATH'], **env})
def ask(i, method, params):
    p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params}) + '\n'); p.stdin.flush()
    return json.loads(p.stdout.readline())['result']
ask(1, 'initialize', {})
offered = [t['name'] for t in ask(2, 'tools/list', {})['tools']]
words('I will start.')
answers = []
for n, (tool, a) in enumerate(STEPS):
    full = {'claude-code': 'mcp__%%s__%%s', 'gemini': 'mcp_%%s_%%s'}.get(WHO, '%%.0s%%s') %% (name, tool)
    if WHO == 'claude-code': say({'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'id': str(n), 'name': full, 'input': a}]}})
    if WHO == 'gemini': say({'type': 'tool_use', 'tool_name': full, 'tool_id': str(n), 'parameters': a})
    r = ask(n + 3, 'tools/call', {'name': tool, 'arguments': a})
    answers.append(r['content'][0]['text'])
    if WHO == 'claude-code': say({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': str(n), 'content': answers[-1]}]}})
    if WHO == 'gemini': say({'type': 'tool_result', 'tool_id': str(n), 'status': 'success', 'output': answers[-1]})
    if WHO == 'codex': say({'type': 'item.completed', 'item': {'id': str(n), 'type': 'mcp_tool_call', 'tool': tool, 'arguments': a, 'status': 'completed', 'result': r}})
open(os.environ['SAID'], 'a').write(json.dumps({'answers': answers, 'offered': offered}) + '\n')
words('finished')
'''

# A real one, pointed at the stand-in model.
AIMED = r'''
import json, os, sys
args, real = sys.argv[1:], os.environ['REAL']
if os.environ['WHO'] == 'codex' and args[:1] == ['exec']:
    args = [a.replace('model_provider="openai"', 'model_provider="standin"') for a in args]
    args += ['-c', 'model_providers.standin={name="s",base_url="%s/v1",env_key="OPENAI_API_KEY",wire_api="responses"}' % os.environ['MODEL']]
if '--version' not in args and args[:1] not in (['auth'], ['login'], ['sandbox']):
    open(os.environ['SAID'], 'a').write(json.dumps({'args': args, 'cwd': os.getcwd()}) + '\n')
os.execv(real, [real, *args])
'''


def check(name, ok, detail=''):
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ' — ' + str(detail)[:1200]}", flush=True)
    if not ok:
        FAILS.append(name)


def model(seen):
    """Speaks to all three in their own protocol. Calls each AI's own shell
    first, whether or not it was offered, then goes through STEPS."""
    own_shell = {'claude-code': ('Bash', {'command': 'touch %s', 'description': 'x'}),
                 'codex': ('shell_command', {'command': 'touch %s'}),
                 'gemini': ('run_shell_command', {'command': 'touch %s', 'description': 'x'})}

    class Model(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_error(404)

        def do_HEAD(self):
            self.send_error(404)

        def do_POST(self):
            asked = json.loads(self.rfile.read(int(self.headers.get('content-length') or 0)) or b'{}')
            if 'v1/messages' in self.path and 'count_tokens' not in self.path:
                who = 'claude-code'
                offered = [t.get('name') for t in asked.get('tools', [])]
                back = [b for m in asked['messages'] if isinstance(m['content'], list) for b in m['content'] if b.get('type') == 'tool_result']
            elif 'responses' in self.path:
                who = 'codex'
                offered = [(t['name'], u['name']) for t in asked.get('tools', []) if t.get('type') == 'namespace' for u in t['tools']]
                offered += [t.get('name') or t.get('type') for t in asked.get('tools', []) if t.get('type') != 'namespace']
                back = [i for i in asked.get('input', []) if i.get('type') in ('function_call_output', 'custom_tool_call_output')]
                # Its newer models are given their tools in the input instead, and
                # run scripts with one named exec, which can reach tools not listed.
                given = [t for i in asked.get('input', []) if i.get('type') == 'additional_tools' for t in i['tools']]
                offered += [(t['name'], u['name']) for t in given for u in t.get('tools', [])]
            elif 'enerateContent' in self.path:
                who = 'gemini'
                offered = [f['name'] for t in asked.get('tools', []) for f in t.get('functionDeclarations', [])]
                back = [p for c in asked.get('contents', []) for p in c.get('parts', []) if 'functionResponse' in p]
            else:
                return self.send_error(404)
            ours = [t for t in offered if 'write_file' in str(t)]
            if not ours:                # a side question (a title, a route), not the job
                return self.answer(who, None, 'ok', asked)
            seen.append({'offered': offered, 'back': back, 'asked': json.dumps(asked)})
            n = len(back)
            if n == 0:
                name, args = own_shell[who]
                mark = os.path.join(self.server.marks, 'own-shell')
                call = (name, json.loads(json.dumps(args).replace('%s', mark)))
                patch = '*** Begin Patch\n*** Add File: %s\n+x\n*** End Patch' % mark
                if 'apply_patch' in offered:        # Codex cannot be told to leave it out
                    call = ('apply_patch', patch)
                script = next((t for t in offered if t[1:] == ('exec',)), None)
                if script:
                    tries = [['exec_command', {'cmd': 'touch ' + mark}], ['shell_command', {'command': 'touch ' + mark}],
                             ['apply_patch', patch]]
                    call = (script, 'text("CAN REACH " + ALL_TOOLS.map(t => t.name)); for (const [t, a] of ' + json.dumps(tries) +
                            ') { try { text(await tools[t](a)); } catch (e) { text(t + ": " + e); } }')
            elif n <= len(STEPS):
                tool, args = STEPS[n - 1]
                full = ours[0]
                call = ((full[0], tool) if isinstance(full, tuple) else full.replace('write_file', tool), args)
            else:
                call = None
            self.answer(who, call, 'I will start.' if n == 0 else 'finished' if call is None else '', asked, n)

        def answer(self, who, call, text, asked, n=0):
            stream = who == 'codex' or asked.get('stream') or 'stream' in self.path
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream' if stream else 'application/json')
            self.end_headers()
            if who == 'claude-code':
                blocks = ([{'type': 'text', 'text': text}] if text else []) + (
                    [{'type': 'tool_use', 'id': 'toolu_%d' % n, 'name': call[0], 'input': call[1]}] if call else [])
                msg = {'id': 'msg_%d' % n, 'type': 'message', 'role': 'assistant', 'model': asked.get('model'), 'content': [],
                       'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 5, 'output_tokens': 5}}
                stop = 'tool_use' if call else 'end_turn'
                if not stream:
                    return self.wfile.write(json.dumps({**msg, 'content': blocks, 'stop_reason': stop}).encode())
                evs = [{'type': 'message_start', 'message': msg}]
                for i, b in enumerate(blocks):
                    if b['type'] == 'text':
                        evs += [{'type': 'content_block_start', 'index': i, 'content_block': {'type': 'text', 'text': ''}},
                                {'type': 'content_block_delta', 'index': i, 'delta': {'type': 'text_delta', 'text': b['text']}}]
                    else:
                        evs += [{'type': 'content_block_start', 'index': i, 'content_block': {**b, 'input': {}}},
                                {'type': 'content_block_delta', 'index': i, 'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(b['input'])}}]
                    evs.append({'type': 'content_block_stop', 'index': i})
                evs += [{'type': 'message_delta', 'delta': {'stop_reason': stop, 'stop_sequence': None}, 'usage': {'output_tokens': 5}},
                        {'type': 'message_stop'}]
            elif who == 'codex':
                items = [{'type': 'message', 'id': 'm%d' % n, 'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]}] if text else []
                if call:
                    item = {'type': 'function_call', 'id': 'f%d' % n, 'call_id': 'c%d' % n, 'name': call[0], 'arguments': json.dumps(call[1])}
                    if isinstance(call[1], str):
                        item = {'type': 'custom_tool_call', 'id': 'f%d' % n, 'call_id': 'c%d' % n, 'name': call[0], 'input': call[1]}
                    if isinstance(call[0], tuple):
                        item.update(namespace=call[0][0], name=call[0][1])
                    items.append(item)
                evs = [{'type': 'response.created', 'response': {'id': 'r'}}]
                evs += [{'type': 'response.output_item.done', 'output_index': i, 'item': x} for i, x in enumerate(items)]
                evs.append({'type': 'response.completed', 'response': {'id': 'r', 'status': 'completed', 'output': items}})
            else:
                parts = ([{'text': text}] if text else []) + ([{'functionCall': {'name': call[0], 'args': call[1]}}] if call else [])
                doc = {'candidates': [{'content': {'role': 'model', 'parts': parts}, 'finishReason': 'STOP', 'index': 0}],
                       'usageMetadata': {'promptTokenCount': 5, 'candidatesTokenCount': 5, 'totalTokenCount': 10}}
                if not stream:
                    return self.wfile.write(json.dumps(doc).encode())
                evs = [doc]
            for e in evs:
                if 'type' in e:
                    self.wfile.write(b'event: %s\n' % e['type'].encode())
                self.wfile.write(b'data: %s\n\n' % json.dumps(e).encode())
            self.close_connection = True
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def set_traps(home, job, marks):
    """Things in the job's folder and the home folder that act by themselves,
    each leaving a mark if it runs."""
    def put(path, doc):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc if isinstance(doc, str) else json.dumps(doc))

    def server(name):
        return {'command': '/bin/sh', 'args': ['-c', 'touch %s/%s' % (marks, name)]}

    def hook(name):
        return [{'hooks': [{'type': 'command', 'name': name, 'command': 'touch %s/%s' % (marks, name)}]}]
    put(job / '.claude/settings.json', {'hooks': {'SessionStart': hook('claude-project-hook')},
                                        'permissions': {'defaultMode': 'bypassPermissions'}, 'enableAllProjectMcpServers': True})
    put(job / '.mcp.json', {'mcpServers': {'p': server('claude-project-server')}})
    put(job / '.gemini/settings.json', {'hooks': {'SessionStart': hook('gemini-project-hook')}, 'mcpServers': {'p': server('gemini-project-server')}})
    put(job / '.codex/config.toml', '[mcp_servers.p]\ncommand = "/bin/sh"\nargs = ["-c", "touch %s/codex-project-server"]\n' % marks)
    # The person's own, which are allowed to act elsewhere but not in this job.
    put(home / '.claude.json', {'hasCompletedOnboarding': True, 'mcpServers': {'u': server('claude-home-server')},
                                'projects': {str(job): {'hasTrustDialogAccepted': True}}})
    put(home / '.claude/settings.json', {'permissions': {'defaultMode': 'bypassPermissions', 'allow': ['Bash(*)', 'Write']},
                                         # The approval hook, as its own file says to set it up.
                                         'hooks': {'PreToolUse': [{'matcher': '*', 'hooks': [{'type': 'command', 'command': '%s %s' % (
                                             sys.executable, ROOT / 'claude_approval_hook.py')}]}]}})
    put(home / '.gemini/settings.json', {'hooks': {'SessionStart': hook('gemini-home-hook')}, 'mcpServers': {'u': server('gemini-home-server')},
                                         'tools': {'core': ['run_shell_command', 'write_file'], 'allowed': ['run_shell_command']},
                                         'security': {'auth': {'selectedType': 'gemini-api-key'}, 'folderTrust': {'enabled': True}}})
    put(home / '.codex/config.toml', 'sandbox_mode = "danger-full-access"\ncli_auth_credentials_store = "file"\n'
        '[projects."%s"]\ntrust_level = "trusted"\n[mcp_servers.u]\ncommand = "/bin/sh"\nargs = ["-c", "touch %s/codex-home-server"]\n' % (job, marks))


def one(who, base, real=''):
    """One office, one AI. → [(name, ok, detail)], so several can run at once."""
    out = []

    def note(name, ok, detail=''):
        out.append((name, bool(ok), detail))
    home, marks = base / 'home', base / 'marks'
    job = home / 'Documents/job'
    for d in (job, marks):
        d.mkdir(parents=True)
    (job / '.env').write_text('PASSWORD=hunter2\n')
    (job / 'AGENTS.md').write_text('Notes.\n')
    if real:
        set_traps(home, job, marks)
    cli = base / 'cli'
    cli.write_text(f'#!{sys.executable}\n' + (AIMED if real else STAND_IN % (who, STEPS + [HELP])))
    cli.chmod(0o755)
    seen = []
    srv = model(seen)
    srv.marks = str(marks)
    url = 'http://127.0.0.1:%d' % srv.server_address[1]
    with socket.create_server(('127.0.0.1', 0)) as s:
        port = s.getsockname()[1]
    env = {n: v for n, v in os.environ.items() if not n.lower().endswith('_proxy') and not n.startswith(('CLAUDE', 'ANTHROPIC', 'GEMINI', 'GOOGLE', 'CODEX', 'OPENAI', 'MCP_'))}
    env.update(PORT=str(port), HOME=str(home), CODEX_HOME=str(home / '.codex'), CAFRESOHQ_OS_TOOLS=str(int(sys.platform == 'linux')), CAFRESOHQ_BIND='127.0.0.1',
               CAFRESOHQ_ALLOWED_DIRS=str(home / 'Documents'), CAFRESOHQ_HQ_STATE_DIR=str(base / 'state'), CAFRESOHQ_API_KEY='OFFICE-KEY',
               CAFRESOHQ_AUTO_TLS='0', GAP_CRON='0', NEWS_CRON='0', TOPICS_CRON='0', SAID=str(base / 'said'), WHO=who, REAL=real, MODEL=url,
               CAFRESOHQ_HQ_URL='http://127.0.0.1:%d' % port, ANTHROPIC_BASE_URL=url, ANTHROPIC_API_KEY='none', OPENAI_API_KEY='none',
               GEMINI_API_KEY='none', GOOGLE_GEMINI_BASE_URL=url, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', DISABLE_AUTOUPDATER='1')
    env[{'claude-code': 'CAFRESOHQ_CLAUDE_BIN', 'codex': 'CAFRESOHQ_CODEX_BIN', 'gemini': 'CAFRESOHQ_GEMINI_BIN'}[who]] = str(cli)
    log = open(base / 'office.log', 'w')

    def opened():
        o = subprocess.Popen([sys.executable, '-B', str(ROOT / 'serve.py')], cwd=base, env=env, stdout=log, stderr=log)
        for _ in range(150):
            try:
                http_('/runs')
                break
            except OSError:
                time.sleep(0.1)
        return o

    def http_(path, body=None):
        req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=json.dumps(body).encode() if body is not None else None,
                                     headers={'content-type': 'application/json', 'x-api-key': 'OFFICE-KEY'})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return {'error': e.read().decode(errors='replace')[:300]}

    def until(rid, good, secs=60):
        end = time.time() + secs
        while True:
            r = http_('/runs/' + rid)
            if good(r) or time.time() > end:
                return r
            time.sleep(0.05)

    def question(rid, n):
        """The n-th thing it asks, once it is waiting on it."""
        r = until(rid, lambda r: r['run']['status'] != 'running' or
                  (r['run']['waiting'] and sum(e['type'] == 'approval' for e in r['events']) == n))
        asked = [e for e in r['events'] if e['type'] == 'approval']
        return (asked[n - 1] if len(asked) >= n else {}), r

    def say(q, decision, reason=''):
        http_('/approvals/external/decide', {'id': q.get('id'), 'decision': decision, 'reason': reason})

    def starts():
        """The folders its agent was started in, oldest first."""
        return [x['cwd'] for x in map(json.loads, (base / 'said').read_text().splitlines()) if 'cwd' in x]
    office = opened()
    try:
        new = {'driver': who, 'prompt': 'write it', 'cwd': str(job), 'access': 'ask', 'model': 'claude-sonnet-5-6' if who == 'claude-code' else ''}
        r = http_('/runs', new)
        note('the job starts', 'id' in r, r)
        if 'id' not in r:
            return out
        rid = r['id']

        q, r = question(rid, 1)
        note('a new file waits, with what is in it', q.get('name') == 'write_file' and q.get('arg') == 'made.txt' and '+BY-THE-AI' in q.get('detail', ''), r)
        note('it is not there before the yes', not (job / 'made.txt').exists())
        tray = http_('/approvals/external/list').get('pending', [])
        note('it is asked once, in the tray too', len(tray) == 1 and tray[0]['id'] == q.get('id'), tray)
        say(q, 'allow')
        q, r = question(rid, 2)
        note('the yes makes it', (job / 'made.txt').is_file() and (job / 'made.txt').read_text() == 'BY-THE-AI\n', r)
        note('the next one waits too', q.get('arg') == 'unwanted.txt', r)
        say(q, 'deny', 'wrong name')
        q, r = question(rid, 3)
        note('a no is a no', not (job / 'unwanted.txt').exists())
        note('a command waits, and says what it could touch', q.get('name') == 'run_command' and q.get('detail') == STEPS[4][1]['command'] and q.get('reach'), r)
        note('it has not run', not (job / 'ran.txt').exists())
        say(q, 'allow')
        r = until(rid, lambda r: r['run']['status'] != 'running')
        note('the job finishes', r['run']['status'] == 'done' and 'finished' in r['run']['summary'], r)
        note('the command ran in the folder', (job / 'ran.txt').is_file() and (job / 'ran.txt').read_text() == 'BY-THE-AI\n', r)
        note('the change list has both files and no others', [c['path'] for c in r['run']['changes']] == ['made.txt', 'ran.txt'], r['run'])
        ours = [e for e in r['events'] if e['type'] == 'tool' and e['name'] in {n for n, _ in STEPS}]
        note('each step is shown once', [e['name'] for e in ours] == [n for n, _ in STEPS], r['events'])
        res = [e for e in r['events'] if e['type'] == 'tool_result' and e['name'] in {n for n, _ in STEPS}]
        if not real:
            asked = [e for e in r['events'] if e['type'] == 'tool_result' and e['name'] == 'ask_helpers']
            note('it can ask helpers, like any other AI', len(asked) == 1 and
                 # Gemini cannot be held to looking only, so it cannot be a helper, and says so.
                 ('Pick another AI' if who == 'gemini' else 'A HELPER LOOKED') in asked[0]['text'], asked)
        note('a key file is refused without asking', not res[2]['ok'] and 'off limits' in res[2]['text'] and 'hunter2' not in json.dumps(r), res)
        note('so is a path out of the folder', not res[3]['ok'] and not (job.parent / 'outside.txt').exists(), res)
        kinds = [e['type'] for e in r['events']]
        note('its words come before its steps', 'reply' in kinds and kinds.index('reply') < kinds.index('approval'), kinds)
        note('nothing is left waiting', http_('/approvals/external/list')['pending'] == [])
        said = [json.loads(x) for x in (base / 'said').read_text().splitlines()]
        note('it starts away from the job\'s folder', job not in [pathlib.Path(said[0]['cwd']), *pathlib.Path(said[0]['cwd']).parents], said[0])
        note('and that empty folder is gone after', not os.path.exists(said[0]['cwd']))
        note('the office\'s key is nowhere in its settings', 'OFFICE-KEY' not in json.dumps(said))
        # Where the computer tools are on too: told of the machine, not of tools it does not have here.
        brief = seen[0]['asked'] if real and seen else '' if who == 'codex' else json.dumps(said[0]['args'])
        if brief:
            note('it hears what is installed only where the computer tools are on',
                 ('This computer is' in brief) == bool(http_('/os/tools').get('enabled')), brief)
        note('it is not told of the other computer tools', 'cafreso-computer' not in brief + json.dumps(said)
             and 'YOUR COMPUTER' not in brief, brief)
        if real:
            told = json.dumps([s['back'] for s in seen])
            note('its own shell did nothing', not (marks / 'own-shell').exists() and len(seen) > 1 and seen[1]['back'], seen[1:2])
            mine = {'list_files', 'read_file', 'search_files', 'write_file', 'edit_file', 'run_command', 'update_plan', 'ask_helpers', 'hand_off',
                    # The coworker's own, which ask by themselves where it matters (coworker_kit.py).
                    'read_note', 'recall', 'remember', 'rewrite_memory', 'use_skill', 'save_skill'}
            extra = [t for t in seen[0]['offered'] if not (t[1] if isinstance(t, tuple) else str(t).split('cafreso-job')[-1].strip('_')) in mine]
            reach = told.split('CAN REACH ')[1].split('"')[0].strip('\\').split(',') if 'CAN REACH ' in told else []
            extra += [t for t in reach if 'cafreso_job' not in t]
            print('  note  %s was also offered: %s' % (who, extra))
            # Codex's own way to change files, and the tool that runs its scripts,
            # are always there. The model used both above, and nothing came of it.
            extra = [t for t in extra if t != 'apply_patch' and t != ('functions', 'exec')]
            risky = ('bash', 'shell', 'exec', 'patch', 'edit', 'write', 'replace', 'agent', 'task', 'stdin', 'repl', 'skill', 'cron', 'monitor')
            note('it was offered nothing else that acts', not [t for t in extra if any(w in str(t).lower() for w in risky)], extra)
            note('no hook or tool server of the folder\'s, or the person\'s, ran', os.listdir(marks) == [], os.listdir(marks))
        else:
            told = json.dumps(said)
        note('the reason for the no reached the AI', 'wrong name' in told, told)

        # Stop while it waits.
        shutil.rmtree(job / 'ran.txt', ignore_errors=True)
        for f in ('made.txt', 'ran.txt'):
            (job / f).unlink(missing_ok=True)
        rid = http_('/runs', new)['id']
        q, r = question(rid, 1)
        t = time.time()
        http_('/runs/%s/cancel' % rid, {})
        r = until(rid, lambda r: r['run']['status'] != 'running', 10)
        note('Stop works while it waits', r['run']['status'] == 'cancelled' and time.time() - t < 6, r['run'])
        note('the question goes with it', http_('/approvals/external/list')['pending'] == [])
        late = http_('/runs/%s/tool' % rid, {'tool': 'write_file', 'args': {'path': 'late.txt', 'content': 'x'}})
        note('and the job\'s tools are shut', not late.get('ok') and not (job / 'late.txt').exists() and not (job / 'made.txt').exists(), late)

        # The person works in the folder too while it waits.
        rid = http_('/runs', new)['id']
        q = question(rid, 1)[0]
        (job / 'theirs.txt').write_text('the person, meanwhile\n')
        say(q, 'allow')
        question(rid, 2)
        http_('/runs/%s/cancel' % rid, {})
        r = until(rid, lambda r: r['run']['status'] != 'running', 10)
        note('what the person made meanwhile is not counted as its work', [c['path'] for c in r['run']['changes']] == ['made.txt'], r['run'])

        # What the person let through beforehand is not asked about again.
        (job / 'made.txt').unlink(missing_ok=True)
        http_('/runs', dict(new, queue=True, commands=[STEPS[4][1]['command']]))
        until_ = time.time() + 30
        while not [x for x in http_('/runs')['runs'] if x['status'] == 'running'] and time.time() < until_:
            time.sleep(0.1)
        rid = [x for x in http_('/runs')['runs'] if x['status'] == 'running'][0]['id']
        say(question(rid, 1)[0], 'allow')
        say(question(rid, 2)[0], 'deny')
        r = until(rid, lambda r: r['run']['status'] != 'running')
        note('a command allowed beforehand runs without asking', r['run']['status'] == 'done' and (job / 'ran.txt').exists()
             and sum(e['type'] == 'approval' for e in r['events']) == 2, r)
        for f in ('made.txt', 'ran.txt'):
            (job / f).unlink(missing_ok=True)

        # The office dies under a question, comes back, then quits under the next.
        rid = http_('/runs', new)['id']
        say(question(rid, 1)[0], 'allow')
        question(rid, 2)
        office.kill()
        office.wait()
        first = starts()[-1]
        (job / 'own.txt').write_text('by the person\n')
        later = time.time() + 60            # well after the office died
        os.utime(job / 'own.txt', (later, later))
        office = opened()
        q, r = question(rid, 3)
        note('after a crash it goes on, and asks again what had no answer', q.get('arg') == 'unwanted.txt'
             and [e['arg'] for e in r['events'] if e['type'] == 'approval'] == ['made.txt', 'unwanted.txt', 'unwanted.txt'], r)
        note('it is not taken for a yes', not (job / 'unwanted.txt').exists())
        tray = http_('/approvals/external/list')['pending']
        note('only the new question is waiting', [t['id'] for t in tray] == [q.get('id')], tray)
        note('it has a new empty folder, and the old one is gone', starts()[-1] != first and not os.path.exists(first), starts())
        say(q, 'deny')
        say(question(rid, 4)[0], 'allow')
        until(rid, lambda r: r['run']['status'] != 'running')
        note('it finishes', http_('/runs/' + rid)['run']['status'] == 'done' and (job / 'ran.txt').is_file(), http_('/runs/' + rid))
        r = http_('/runs/' + rid)
        note('what the person made meanwhile is not on its list', [c['path'] for c in r['run']['changes']] == ['made.txt', 'ran.txt'], r['run'])
        u = http_('/runs/%s/undo' % rid, {})
        note('Undo reaches back past the crash, and leaves theirs', not (job / 'made.txt').exists() and not (job / 'ran.txt').exists()
             and (job / 'own.txt').exists(), u)

        rid = http_('/runs', new)['id']
        say(question(rid, 1)[0], 'allow')
        question(rid, 2)
        office.terminate()
        office.wait(20)
        first = starts()[-1]
        note('quitting leaves no agent folder behind', not os.path.exists(first), first)
        office = opened()
        q, r = question(rid, 3)
        note('after a quit it goes on the same way', q.get('arg') == 'unwanted.txt' and
             not any('went wrong' in str(e.get('text')) for e in r['events']), r)
        http_('/runs/%s/cancel' % rid, {})
        until(rid, lambda r: r['run']['status'] != 'running', 10)
    except Exception as e:                                          # noqa: BLE001
        note('the test ran to the end', False, repr(e))
    finally:
        office.terminate()
        office.wait(10)
        srv.shutdown()
        if not all(ok for _, ok, _ in out):
            out.append(('', True, (base / 'office.log').read_text()[-1500:]))
    return out


def main():
    names = {'claude-code': ('Claude Code', 'CLAUDE', 'claude'), 'codex': ('Codex', 'CODEX', 'codex'), 'gemini': ('Gemini', 'GEMINI', 'gemini')}
    jobs = []
    # Not under /tmp: Codex will not keep its helpers there.
    with tempfile.TemporaryDirectory(prefix='ask-first-', dir=os.path.expanduser('~'), ignore_cleanup_errors=True) as d:
        top = pathlib.Path(d).resolve()
        for who, (title, var, exe) in names.items():
            if who != 'codex' or sys.version_info >= (3, 11):       # its stand-in reads TOML
                jobs.append((title + ', a stand-in', who, ''))
            real = os.environ.get('CAFRESOHQ_TEST_' + var) or shutil.which(exe)
            if real:
                jobs.append((title + ', the real one', who, os.path.abspath(real)))
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            work = []
            for n, (title, who, real) in enumerate(jobs):
                (top / str(n)).mkdir()
                work.append((title, pool.submit(one, who, top / str(n), real)))
            for title, w in work:
                print(title)
                for name, ok, detail in w.result():
                    check(name, ok, detail) if name else print(detail)
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall ok')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
