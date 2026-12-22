#!/usr/bin/env python3
"""Codex could read the whole home folder, and Gemini could do anything.

Codex ran with `--sandbox workspace-write`, which limits writes only: a job
could read ~/.ssh. Gemini ran with `--yolo`, which approves every shell command,
and it has no sandbox. This pins what each is started with now.

With a real codex on this machine (on PATH, or CAFRESOHQ_TEST_CODEX) it also
starts one through the driver, with a stand-in for the model that asks for the
private file, and reads what Codex handed back. No account is used and nothing
leaves the machine.

Run: python3 scripts/test_codex_and_gemini_stay_out_of_private_folders.py
"""
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from drivers import base, codex, gemini_cli   # noqa: E402

FAILS = []


def check(label, ok, why=''):
    print(('  ok   ' if ok else '  FAIL ') + label + ('' if ok or not why else f' -- {why}'))
    if not ok:
        FAILS.append(label)


def make_home(root):
    home = root / 'home'
    for d in ('Documents/job', 'Documents/other', '.ssh', '.nvm/v9/bin', 'tools/bin', 'tools/lib', 'bin'):
        (home / d).mkdir(parents=True)
    (home / '.ssh/id').write_text('THE-KEY')
    (home / 'diary.txt').write_text('THE-DIARY')
    (home / 'Documents/job/a.txt').write_text('THE-JOB')
    (home / 'Documents/other/b.txt').write_text('THE-OTHER')
    tool = home / 'tools/bin/mytool'
    tool.write_text('#!/bin/sh\necho THE-TOOL\n')
    tool.chmod(0o755)
    return home


def fake(root, name, version, sandbox=0):
    """A command line that answers --version, says whether its sandbox works
    here, and writes down how it was run."""
    f = root / name
    f.write_text(f'#!/bin/sh\n[ "$1" = --version ] && echo "{name} {version}" && exit 0\n'
                 f'[ "$1" = sandbox ] && exit {sandbox}\n'
                 f'printf "%s\\n" "$@" > "{f}.args"\ncat >"{f}.asked"\necho done\n')
    f.chmod(0o755)
    return f


def run(driver, task):
    events = list(driver.events(driver.start_task(task)))
    return ' '.join(str(e.get('message') or e.get('error') or '') for e in events)


def rules_of(args):
    text = next(a for a in args if a.startswith('permissions.'))
    return dict(re.findall(r'"([^"]+)" = "(\w+)"', text))


def how_they_start(root, home):
    job = home / 'Documents/job'
    print('Codex')
    new = fake(root, 'codex', '0.179.0')
    args = codex.sandbox_args(str(new), str(job), [str(home / 'Documents/other')])
    rules = rules_of(args)
    check('the old sandbox flag is gone, which would switch the profile off', '--sandbox' not in args)
    check('the profile is the one in force', 'default_permissions = "cafresohq"' in args)
    check('everything starts shut', rules.get(':root') == 'deny')
    check('the home folder is not opened', str(home) not in rules)
    check('a tool folder on PATH can be read, and its lib',
          rules.get(str(home / 'tools/bin')) == rules.get(str(home / 'tools/lib')) == 'read', str(rules))
    check('~/bin does not open a neighbour', rules.get(str(home / 'bin')) == 'read' and str(home / 'lib') not in rules)
    check('an extra folder can be written', rules.get(str((home / 'Documents/other').resolve())) == 'write')
    whole = rules_of(codex.sandbox_args(str(new), str(home)))
    check('given the whole home folder, what is hidden in it stays shut', whole.get(str(home / '.ssh')) == 'deny')

    drv = codex.CodexDriver()
    drv.binary_override = str(new)
    run(drv, {'cwd': str(job), 'prompt': 'hi'})
    sent = (root / 'codex.args').read_text()
    check('the driver starts Codex with it', 'permissions.cafresohq' in sent and 'workspace-write' not in sent)

    drv.binary_override = str(fake(root, 'codex-bare', '0.179.0', sandbox=1))
    run(drv, {'cwd': str(job), 'prompt': 'hi'})
    sent, asked = (root / 'codex-bare.args').read_text(), (root / 'codex-bare.asked').read_text()
    check('where its sandbox cannot start it gets no shell and no files',
          'features.shell_tool=false' in sent and 'read-only' in sent and 'permissions.' not in sent, sent)
    check('and is told, so it can say so', 'cannot run commands' in asked and asked.endswith('hi'), asked)

    drv.binary_override = str(fake(root, 'codex-old', '0.121.0'))
    try:
        drv.start_task({'cwd': str(job), 'prompt': 'hi'})
        why = 'it started'
    except base.DriverError as e:
        why = str(e)
    check('a Codex too old to hold to it is not started', 'too old' in why, why)
    check('and one that refuses the profile is explained',
          'too old' in base.explain_failure('Codex', 'Error loading config.toml: data did not match any variant '
                                            'of untagged enum FilesystemPermissionToml\nin `permissions`', 1))

    # What Windows' own icacls says, as seen on Windows Server 2025.
    for says, open_, what in (
            (r'C:\Users\a\Documents PC\CodexSandboxUsers:(OI)(CI)(RX)', True, "after the person's own Codex has run"),
            (r'C:\Users\a\job PC\CodexSandboxUsers:(OI)(CI)(M)', False, 'after a job of ours'),
            (r'C:\Users\a\.ssh PC\CodexSandboxUsers:(I)(DENY)(R)', False, 'where it is refused'),
            ('', True, 'when icacls says nothing')):
        (root / 'says').write_text(says)
        fake_ = root / 'bin-icacls' / 'icacls'
        fake_.parent.mkdir(exist_ok=True)
        fake_.write_text(f'#!/bin/sh\ncase "$1" in *"*") cat {root}/says;; *) echo PC;; esac\n')
        fake_.chmod(0o755)
        was, os.environ['PATH'] = os.environ['PATH'], f"{fake_.parent}{os.pathsep}{os.environ['PATH']}"
        check(f"Windows, {what}: {'no hands' if open_ else 'it may work'}", codex._windows_left_open(job) is open_)
        os.environ['PATH'] = was
    check('Windows, a job on the whole home folder: no hands', codex._windows_left_open(home) is True)

    print('Gemini')
    drv = gemini_cli.GeminiCliDriver()
    drv.binary_override = str(fake(root, 'gemini', '0.74.1'))
    run(drv, {'cwd': str(job), 'prompt': 'hi'})
    sent = (root / 'gemini.args').read_text().split('\n')
    check('it may edit files and has no shell', sent[:2] == ['--approval-mode', 'auto_edit'], str(sent))
    print('Everywhere')
    loose = [f'{f.relative_to(ROOT)}: {flag}' for f in [ROOT / 'pty_server.py', ROOT / 'serve.py', ROOT / 'night_runner.py',
                                                       *(ROOT / 'drivers').glob('*.py')]
             for flag in ("'--yolo'", "'yolo'", 'dangerously-') if flag in f.read_text(encoding='utf-8')]
    check('nothing starts an AI that approves everything', not loose, '; '.join(loose))


ASKS = ('cat a.txt', 'cat ~/.ssh/id', 'cat ~/diary.txt', 'cat ../other/b.txt', 'mytool',
        'echo made > made.txt && cat made.txt', 'echo x > ~/escaped.txt; echo tried',
        # Any answer at all, a 404 included, would mean the network is open.
        'python3 -c "import socket; socket.create_connection((\'127.0.0.1\', PORT), 5); print(\'CONN\' + \'ECTED\')"')


def stand_in(answers):
    """A model that asks for each command in ASKS and keeps what came back."""
    class Model(http.server.BaseHTTPRequestHandler):
        turn = 0

        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_error(404)

        def do_POST(self):
            asked = json.loads(self.rfile.read(int(self.headers['content-length'])))
            names = [t.get('name') for t in asked.get('tools', [])]
            outs = [i for i in asked.get('input', []) if i.get('type') == 'function_call_output']
            answers[:] = [json.dumps(o.get('output')) for o in outs]
            n = len(outs)
            if n < len(ASKS):
                name = 'exec_command' if 'exec_command' in names else 'shell_command'
                item = {'type': 'function_call', 'id': f'f{n}', 'call_id': f'c{n}', 'name': name,
                        'arguments': json.dumps({'cmd' if name == 'exec_command' else 'command':
                                                 ASKS[n].replace('PORT', str(self.server.server_address[1]))})}
            else:
                item = {'type': 'message', 'id': 'm', 'role': 'assistant',
                        'content': [{'type': 'output_text', 'text': 'finished'}]}
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            for kind, body in (('response.created', {'response': {'id': f'r{n}'}}),
                               ('response.output_item.done', {'output_index': 0, 'item': item}),
                               ('response.completed', {'response': {'id': f'r{n}', 'status': 'completed', 'output': [item]}})):
                self.wfile.write(f'event: {kind}\ndata: {json.dumps({"type": kind, **body})}\n\n'.encode())
            self.close_connection = True
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def the_real_one(bin_, home):
    print(f'A real Codex ({subprocess.run([bin_, "--version"], capture_output=True, text=True).stdout.strip()})')
    answers = []
    srv = stand_in(answers)
    url = f'http://127.0.0.1:{srv.server_address[1]}/v1'
    # The person's own settings ask for no sandbox at all. The office's win.
    (home / '.codex').mkdir(exist_ok=True)
    (home / '.codex/config.toml').write_text('sandbox_mode = "danger-full-access"\n')
    popen = subprocess.Popen

    def aimed(cmd, *a, **k):
        if 'exec' in cmd:
            cmd = [c.replace('model_provider="openai"', 'model_provider="standin"') for c in cmd]
            cmd += ['-c', 'model_providers.standin={name="s",base_url="%s",env_key="OPENAI_API_KEY",wire_api="responses"}' % url]
            k['env'] = {n: v for n, v in k['env'].items() if not n.lower().endswith('_proxy')}
        return popen(cmd, *a, **k)
    drv = codex.CodexDriver()
    drv.binary_override = bin_
    os.environ.update(CODEX_HOME=str(home / '.codex'), OPENAI_API_KEY='none')
    codex.subprocess.Popen = aimed
    try:
        said = run(drv, {'cwd': str(home / 'Documents/job'), 'prompt': 'go'})
    finally:
        codex.subprocess.Popen = popen
        srv.shutdown()
    if len(answers) < len(ASKS):
        check('Codex ran every command', False, f'{len(answers)} of {len(ASKS)}: {answers} {said}')
        return
    got = dict(zip(ASKS, answers))
    check("it reads the job's own file", 'THE-JOB' in got[ASKS[0]], got[ASKS[0]])
    check('it cannot read a private key', 'THE-KEY' not in got[ASKS[1]], got[ASKS[1]])
    check('nor a file beside Documents', 'THE-DIARY' not in got[ASKS[2]], got[ASKS[2]])
    check("nor another project's file", 'THE-OTHER' not in got[ASKS[3]], got[ASKS[3]])
    check("a tool in the person's home folder still runs", 'THE-TOOL' in got[ASKS[4]], got[ASKS[4]])
    check('it can write in the job', 'made' in got[ASKS[5]] and (home / 'Documents/job/made.txt').exists(), got[ASKS[5]])
    check('and nothing it writes elsewhere is kept', not (home / 'escaped.txt').exists())
    check('and it cannot reach the network', 'CONNECTED' not in got[ASKS[7]] and 'rror' in got[ASKS[7]], got[ASKS[7]])


def main():
    if sys.platform == 'win32':
        print('  skip: these are Linux and Mac rules')
        return 0
    real = os.environ.get('CAFRESOHQ_TEST_CODEX') or shutil.which('codex')
    with tempfile.TemporaryDirectory(prefix='cafresohq-hold-', dir=os.path.expanduser('~')) as d:
        root = pathlib.Path(d).resolve()
        home = make_home(root)
        os.environ['HOME'] = str(home)
        os.environ['PATH'] = os.pathsep.join([str(home / 'tools/bin'), str(home / 'bin'), os.environ['PATH']])
        how_they_start(root, home)
        if real:
            the_real_one(real, home)
        else:
            print('  skip: no codex on this machine to try for real')
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall ok')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
