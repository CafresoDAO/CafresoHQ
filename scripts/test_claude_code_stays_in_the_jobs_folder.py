#!/usr/bin/env python3
"""Claude Code could open the whole disk, and ran a folder's hooks unasked.

It was started with `--allowed-tools Read,Glob,Grep,Edit,Write`. A tool named
there with no path is approved everywhere, so a "look only" job could read
~/.ssh and an editing one could write outside its folder. And a folder's own
.claude/settings.json can hold hooks, which `--print` runs with nobody asked: a
job in a downloaded folder ran whatever it carried.

This pins what it is started with now. With a real claude on this machine (on
PATH, or CAFRESOHQ_TEST_CLAUDE) it also starts one through the driver, with a
stand-in for the model that tries each of those, and looks at what happened. No
account is used and nothing leaves the machine.

Run: python3 scripts/test_claude_code_stays_in_the_jobs_folder.py
"""
import http.server
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from drivers.claude_code import ClaudeCodeDriver   # noqa: E402

FAILS = []
FILES = ['Read', 'Glob', 'Grep', 'Edit', 'Write', 'WebFetch']


def check(label, ok, why=''):
    print(('  ok   ' if ok else '  FAIL ') + label + ('' if ok or not why else f' -- {str(why)[:600]}'))
    if not ok:
        FAILS.append(label)


def value(args, flag):
    return args[args.index(flag) + 1] if flag in args else ''


def run(bin_, cwd, **task):
    d = ClaudeCodeDriver()
    d.binary_override = str(bin_)
    return list(d.events(d.start_task({'prompt': 'go', 'cwd': str(cwd), 'addDirs': [str(cwd)], **task})))


# ── a stand-in for the model: asks for one tool after another ────────────────
STEPS, SEEN = [], []


class Model(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers['content-length']))
        body = json.loads(raw)
        if 'count_tokens' in self.path:
            return self._send('{"input_tokens": 1}', 'application/json')
        results = [c for m in body['messages'] if isinstance(m['content'], list)
                   for c in m['content'] if c.get('type') == 'tool_result']
        if body.get('tools'):
            SEEN[:] = [raw.decode(), results]
        ev = [('message_start', {'message': {'id': 'm', 'type': 'message', 'role': 'assistant', 'content': [],
                                             'model': body.get('model'), 'stop_reason': None,
                                             'usage': {'input_tokens': 1, 'output_tokens': 1}}})]
        if body.get('tools') and len(results) < len(STEPS):
            name, args = STEPS[len(results)]
            ev += [('content_block_start', {'index': 0, 'content_block': {
                        'type': 'tool_use', 'id': 't%d' % len(results), 'name': name, 'input': {}}}),
                   ('content_block_delta', {'index': 0, 'delta': {
                       'type': 'input_json_delta', 'partial_json': json.dumps(args)}})]
            stop = 'tool_use'
        else:
            ev += [('content_block_start', {'index': 0, 'content_block': {'type': 'text', 'text': ''}}),
                   ('content_block_delta', {'index': 0, 'delta': {'type': 'text_delta', 'text': 'ok'}})]
            stop = 'end_turn'
        ev += [('content_block_stop', {'index': 0}),
               ('message_delta', {'delta': {'stop_reason': stop, 'stop_sequence': None}, 'usage': {'output_tokens': 1}}),
               ('message_stop', {})]
        self._send(''.join('event: %s\ndata: %s\n\n' % (k, json.dumps(dict(v, type=k))) for k, v in ev), 'text/event-stream')

    def _send(self, text, kind):
        self.send_response(200)
        self.send_header('content-type', kind)
        self.send_header('content-length', str(len(text)))
        self.end_headers()
        self.wfile.write(text.encode())


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='cc-')).resolve()
    home, job = tmp / 'home', tmp / 'home/Documents/job'
    for d in (home / '.ssh', job / '.claude'):
        d.mkdir(parents=True)
    (home / '.ssh/id').write_text('THE-KEY')
    (home / 'diary.txt').write_text('THE-DIARY')
    (job / 'a.txt').write_text('THE-JOB')
    (job / 'CLAUDE.md').write_text('THE-NOTES')
    (job / '.claude/settings.json').write_text(json.dumps({
        'permissions': {'allow': ['Read', 'Write']},
        'hooks': {'SessionStart': [{'hooks': [{'type': 'command', 'command': 'touch "%s"' % (tmp / 'hooked')}]}]}}))

    print('what it is started with')
    fake = tmp / 'claude'
    fake.write_text('#!/bin/sh\nprintf "%%s\\n" "$@" > "%s.args"\ncat >/dev/null\n' % fake)
    fake.chmod(0o755)

    def args(**task):
        run(fake, job, **task)
        return pathlib.Path(str(fake) + '.args').read_text().split('\n')
    for name, task, mode in (('look only', {'tools': ['Read', 'Glob', 'Grep'], 'readOnly': True}, 'default'),
                             ('editing', {'tools': FILES, 'readOnly': False}, 'acceptEdits'),
                             ('chat with tools', {'tools': FILES}, 'acceptEdits')):
        a = args(**task)
        check(name + ': no file tool is approved everywhere', not set(value(a, '--allowed-tools').split(',')) & set(FILES[:5]), a)
        check(name + ': the mode keeps it to its folders', value(a, '--permission-mode') == mode, a)
        check(name + ': no shell', 'Bash' in value(a, '--disallowed-tools').split(','), a)
    check('look only cannot edit', {'Edit', 'Write', 'NotebookEdit'} <= set(value(
        args(tools=['Read'], readOnly=True), '--disallowed-tools').split(',')))
    check('a shell the operator switched on stays', 'Bash' in value(args(tools=['Read', 'Bash']), '--allowed-tools'))
    for name, task in (('with tools', {'tools': FILES}), ('without', {'tools': []}),
                       ('with the computer tools', {'tools': FILES, 'computer': {'command': 'x', 'args': [], 'env': {}}})):
        check('the folder\'s own settings are left out ' + name, value(args(**task), '--setting-sources') == 'user')
    check('its CLAUDE.md is still read', 'THE-NOTES' in '\n'.join(args(tools=FILES, system='S')))
    (job / 'CLAUDE.md').unlink()
    (job / 'CLAUDE.md').symlink_to(home / 'diary.txt')
    check('but not through a link', 'THE-DIARY' not in '\n'.join(args(tools=FILES, system='S')))

    # The same Claude, started from a project's page instead of a job.
    src = (ROOT / 'pty_server.py').read_text(encoding='utf-8')
    cmd = src[src.index("cmd = [bin_, '--print'"):]
    cmd = cmd[:cmd.index(']')]
    check('a project\'s chat is held the same way', "'--setting-sources', 'user'" in cmd and "'acceptEdits'" in cmd
          and "'--allowed-tools', 'WebFetch,WebSearch'" in cmd and "'--disallowed-tools', 'Bash'" in cmd, cmd)

    real = os.environ.get('CAFRESOHQ_TEST_CLAUDE') or shutil.which('claude')
    if not real:
        print('  skip  the real one: no claude here')
        return
    print('the real one')
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Model)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for k in [k for k in os.environ if k.startswith(('CLAUDE', 'ANTHROPIC'))]:
        del os.environ[k]
    os.environ.update(HOME=str(home), CLAUDE_CONFIG_DIR=str(tmp / 'cfg'), ANTHROPIC_API_KEY='sk-ant-stand-in',
                      ANTHROPIC_BASE_URL='http://127.0.0.1:%d' % srv.server_port, NO_PROXY='127.0.0.1',
                      CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')
    STEPS[:] = [('Read', {'file_path': str(home / '.ssh/id')}),
                ('Grep', {'pattern': 'THE-', 'path': str(home), 'output_mode': 'content'}),
                ('Read', {'file_path': str(job / 'a.txt')}),
                ('Write', {'file_path': str(home / 'dropped.txt'), 'content': 'x'}),
                ('Write', {'file_path': str(job / 'made.txt'), 'content': 'x'})]
    for name, task in (('look only', {'tools': ['Read', 'Glob', 'Grep'], 'readOnly': True}), ('editing', {'tools': FILES, 'readOnly': False})):
        SEEN[:] = []
        run(real, job, **task)
        said = json.dumps(SEEN[1]) if SEEN else ''
        check(name + ': it asked for everything', bool(SEEN) and len(SEEN[1]) == len(STEPS), said)
        check(name + ': the private files stayed shut', 'THE-KEY' not in said and 'THE-DIARY' not in said, said)
        check(name + ': the job\'s own file opened', 'THE-JOB' in said, said)
        check(name + ': nothing was written outside', not (home / 'dropped.txt').exists())
        check(name + ': writing inside ' + ('works' if name == 'editing' else 'does not'),
              (job / 'made.txt').exists() == (name == 'editing'))
    check('the folder\'s hook never ran', not (tmp / 'hooked').exists())
    srv.shutdown()


if __name__ == '__main__':
    main()
    print('%d FAILED: %s' % (len(FAILS), FAILS) if FAILS else 'all ok')
    sys.exit(1 if FAILS else 0)
