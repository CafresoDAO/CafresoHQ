#!/usr/bin/env python3
"""In Cafreso Linux, Codex works through the office's computer tools.

Codex cannot build its own sandbox inside a member's desktop, so there it is
started with no hands of its own and handed os_mcp.py instead. This runs a real
office and a Codex job on it, and pins what matters:

  - Codex gets no shell of its own, and no key on its command line;
  - it changes files in the job's folder, and they are in the change list;
  - a file outside that folder waits in the approval tray, under its name, and
    a no is a no;
  - a job that may only look is not given the computer tools.

A stand-in plays Codex. With a real one on PATH (or in CAFRESOHQ_TEST_CODEX) the
same job runs through it, against a stand-in model.

Run: python3 scripts/test_codex_works_through_the_computer_tools.py
"""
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
sys.path.insert(0, str(ROOT))
import os_tools                                          # noqa: E402

FAILS = []

# Reads the arguments the driver wrote, starts the tools the way Codex would,
# writes two files through them and reports it the way Codex does.
STAND_IN = r'''
import json, os, subprocess, sys, tomllib
args = sys.argv[1:]
if args == ['--version']:
    print('codex-cli 0.179.0'); sys.exit()
open(os.environ['SAID'], 'a').write(json.dumps(args) + '\n')
if args[0] != 'exec':
    sys.exit()
sys.stdin.read()
conf = tomllib.loads('\n'.join(b for a, b in zip(args, args[1:]) if a == '-c'))
for s in conf.get('mcp_servers', {}).values():
    env = {k: os.environ[k] for k in ('PATH', 'HOME', *s['env_vars']) if k in os.environ}
    p = subprocess.Popen([s['command'], *s['args']], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**env, **s['env']})
    def ask(i, method, params):
        p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params}) + '\n'); p.stdin.flush()
        return json.loads(p.stdout.readline())['result']
    ask(1, 'initialize', {})
    for n, path in enumerate(('made.txt', '../outside.txt')):
        call = {'path': path, 'content': 'BY-CODEX'}
        r = ask(n + 2, 'tools/call', {'name': 'write_file', 'arguments': call})
        print(json.dumps({'type': 'item.completed', 'item': {'id': f'i{n}', 'type': 'mcp_tool_call', 'server': 'cafreso-computer',
              'tool': 'write_file', 'arguments': call, 'status': 'completed', 'result': r}}))
    p.stdin.close(); p.wait()
print(json.dumps({'type': 'item.completed', 'item': {'id': 'i9', 'type': 'agent_message', 'text': 'finished'}}))
'''

# The real one, pointed at a stand-in model.
AIMED = r'''
import json, os, sys
args = sys.argv[1:]
if args[:1] == ['exec']:
    open(os.environ['SAID'], 'a').write(json.dumps(args) + '\n')
    args = [a.replace('model_provider="openai"', 'model_provider="standin"') for a in args]
    args += ['-c', 'model_providers.standin={name="s",base_url="%s",env_key="OPENAI_API_KEY",wire_api="responses"}' % os.environ['MODEL_URL']]
os.execv(os.environ['REAL_CODEX'], [os.environ['REAL_CODEX'], *args])
'''


def check(name, ok, detail=''):
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ' — ' + str(detail)[:900]}")
    if not ok:
        FAILS.append(name)


def model(offered):
    """Asks for two files to be written, then finishes."""
    class Model(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_error(404)

        def do_POST(self):
            asked = json.loads(self.rfile.read(int(self.headers['content-length'])))
            done = [i for i in asked.get('input', []) if i.get('type') == 'function_call_output']
            names = []
            for t in asked.get('tools', []):
                names += [(t['name'], u['name']) for u in t['tools']] if t.get('type') == 'namespace' else [('', t.get('name') or t.get('type'))]
            offered.append([n for _, n in names])
            space, name = next(((s, n) for s, n in names if n.endswith('write_file')), ('', ''))
            if name and len(done) < 2:
                item = {'type': 'function_call', 'id': f'f{len(done)}', 'call_id': f'c{len(done)}', 'name': name,
                        'arguments': json.dumps({'path': ('made.txt', '../outside.txt')[len(done)], 'content': 'BY-CODEX'})}
                if space:
                    item['namespace'] = space
            else:
                item = {'type': 'message', 'id': 'm', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'finished'}]}
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            for kind, body in (('response.created', {'response': {'id': 'r'}}),
                               ('response.output_item.done', {'output_index': 0, 'item': item}),
                               ('response.completed', {'response': {'id': 'r', 'status': 'completed', 'output': [item]}})):
                self.wfile.write(f'event: {kind}\ndata: {json.dumps({"type": kind, **body})}\n\n'.encode())
            self.close_connection = True
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def office(base, script, more):
    home, state = base / 'home', base / 'state'
    job = home / 'Documents/job'
    job.mkdir(parents=True)
    (home / '.codex').mkdir()
    cli = base / 'codex'
    cli.write_text(f'#!{sys.executable}\n{script}')
    cli.chmod(0o755)
    with socket.create_server(('127.0.0.1', 0)) as s:
        port = s.getsockname()[1]
    env = {n: v for n, v in os.environ.items() if not n.lower().endswith('_proxy')}
    env.update(PORT=str(port), HOME=str(home), CODEX_HOME=str(home / '.codex'), CAFRESOHQ_OS_TOOLS='1',
               CAFRESOHQ_ALLOWED_DIRS=str(home), CAFRESOHQ_HQ_STATE_DIR=str(state), CAFRESOHQ_BIND='127.0.0.1',
               CAFRESOHQ_API_KEY='OFFICE-KEY', CAFRESOHQ_CODEX_BIN=str(cli), OPENAI_API_KEY='none', SAID=str(base / 'said'),
               CAFRESOHQ_ROOT_SOCKET=str(base / 'none.sock'), CAFRESOHQ_AUTO_TLS='0', GAP_CRON='0', NEWS_CRON='0', TOPICS_CRON='0', **more)
    log = open(base / 'office.log', 'w')
    proc = subprocess.Popen([sys.executable, '-B', str(ROOT / 'serve.py')], cwd=base, env=env, stdout=log, stderr=log)

    def http_(path, body=None, meanwhile=None):
        if meanwhile:       # a stream that asks on the way: answer from here
            box = []
            t = threading.Thread(target=lambda: box.append(http_(path, body)))
            t.start()
            while t.is_alive():
                for q in http_('/approvals/external/list').get('pending', []):
                    http_('/approvals/external/decide', {'id': q['id'], 'decision': meanwhile})
                t.join(0.2)
            return box
        req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=json.dumps(body).encode() if body is not None else None,
                                     headers={'content-type': 'application/json', 'x-api-key': 'OFFICE-KEY'})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                said = r.read()
                return json.loads(said) if 'json' in r.headers.get('content-type', '') else said.decode()
        except urllib.error.HTTPError as e:
            return {'error': e.read().decode(errors='replace')[:300]}
    for _ in range(150):
        try:
            http_('/os/tools')
            break
        except OSError:
            time.sleep(0.1)
    return proc, http_, job


def one_job(base, script, more=None, offered=None):
    proc, http_, job = office(base, script, more or {})
    try:
        def start(access):
            r = http_('/runs', {'driver': 'codex', 'prompt': 'write it', 'cwd': str(job), 'access': access})
            check(f'a job starts ({access})', 'id' in r, r)
            return r.get('id')

        def finished(rid, answer=None):
            asked = []
            for _ in range(600):
                for q in http_('/approvals/external/list').get('pending', []):
                    asked.append(q)
                    http_('/approvals/external/decide', {'id': q['id'], 'decision': answer})
                r = http_('/runs/' + rid)
                if r['run']['status'] != 'running':
                    return r, asked
                time.sleep(0.1)
            return r, asked
        r, asked = finished(start('auto'), 'deny')
        check('it writes in the folder', (job / 'made.txt').is_file() and (job / 'made.txt').read_text() == 'BY-CODEX', r)
        check('a file outside waits in the tray, by name', len(asked) == 1 and asked[0]['agent'] == 'Codex'
              and 'outside' in json.dumps(asked[0]['input']), (asked, r))
        check('and a no is a no', not (job.parent / 'outside.txt').exists())
        check('the job finishes with it in the change list', r['run']['status'] == 'done'
              and [c['path'] for c in r['run']['changes']] == ['made.txt'], r)
        check('the step is shown', any(e['type'] == 'tool' and 'write_file' in json.dumps(e) for e in r['events']), r['events'])
        finished(start('look'), 'deny')
        (job / 'made.txt').unlink()
        chat = http_('/codex/stream', {'agentName': 'Mika', 'messages': [{'role': 'user', 'content': 'write it'}], 'cwd': str(job)}, 'deny')
        check('a hired Codex works through them in chat too', (job / 'made.txt').is_file()
              and (job / 'made.txt').read_text() == 'BY-CODEX', chat)
        check('and a file outside still waits', not (job.parent / 'outside.txt').exists())
        said = [json.loads(x) for x in (base / 'said').read_text().splitlines()]
        said = [' '.join(a) for a in said if a[0] == 'exec']
        check('Codex has no shell of its own', 'features.shell_tool=false' in said[0] and 'mcp_servers' in said[0], said)
        check("the office's key is not on its command line", 'OFFICE-KEY' not in said[0])
        check('a job that may only look gets no computer tools', 'cafreso-computer' not in said[1], said[1])
        if offered is not None:
            check('the model is offered the tools, and nothing that runs a command here', 'write_file' in ' '.join(offered[0])
                  and not {'shell', 'shell_command', 'exec_command', 'apply_patch'} & set(offered[0]), offered[0])
    finally:
        proc.terminate()
        proc.wait(10)
        if FAILS:
            print((base / 'office.log').read_text()[-1500:])


def main():
    if not os_tools.switched_on({'CAFRESOHQ_OS_TOOLS': '1'}) or sys.platform != 'linux':
        print('  skip: the computer tools are for Linux')
        return 0
    with tempfile.TemporaryDirectory(prefix='codex-tools-', dir=os.path.expanduser('~')) as d:
        print('A stand-in for Codex')
        base = pathlib.Path(d).resolve() / 'a'
        base.mkdir()
        one_job(base, STAND_IN)
        real = os.environ.get('CAFRESOHQ_TEST_CODEX') or shutil.which('codex')
        if real:
            print('A real Codex (%s)' % subprocess.run([real, '--version'], capture_output=True, text=True).stdout.strip())
            offered = []
            srv = model(offered)
            base = pathlib.Path(d).resolve() / 'b'
            base.mkdir()
            one_job(base, AIMED, {'REAL_CODEX': real, 'MODEL_URL': f'http://127.0.0.1:{srv.server_address[1]}/v1'}, offered)
            srv.shutdown()
        else:
            print('  skip: no codex on this machine to try for real')
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall ok')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
