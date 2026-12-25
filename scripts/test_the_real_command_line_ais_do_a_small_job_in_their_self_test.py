#!/usr/bin/env python3
"""Your AIs (cos/brains.py): the command line AIs are tested by doing a
small job that cannot be finished without opening a file.

Looking (installed, version, signed in) is tried with stand-in command line
tools in every state the office has to tell apart. The full test runs the
REAL Claude Code and the REAL Codex when they are on this machine (on PATH,
or in CAFRESOHQ_TEST_CLAUDE / CAFRESOHQ_TEST_CODEX), each pointed at a
stand-in on this machine in place of its company's servers, with a made-up
key and a home of its own: no account, no sign-in and no money are involved.

What must hold:
  · not installed, will not start, not signed in, sign-in run out: each is its
    own sentence, with the command to type; the office never offers to take
    the sign-in itself
  · looking asks the AI nothing
  · the full test proves the tool can open a file by itself and read it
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
sys.path.insert(0, str(ROOT / 'scripts'))
from brains_standins import Office      # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else '   ' + str(detail)[:900]))
    if not cond:
        FAILS.append(name)


def step_of(brain, sid):
    return next((s for s in brain['steps'] if s['id'] == sid), {'state': 'missing', 'text': ''})


def script(path, text):
    path.write_text('#!/bin/sh\n' + text)
    path.chmod(0o755)
    return path


FOLDER = re.compile(r'(/[^"\\\s]*cafreso-ai-test-[A-Za-z0-9_]+)')
WORD = re.compile(r'word for today is ([a-z]+-\d+)')


class Claude(http.server.BaseHTTPRequestHandler):
    """Anthropic's API, as far as Claude Code needs it: asks to read the note, then says the word."""
    asked = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('content-length') or 0)).decode('utf-8', 'replace')
        if 'count_tokens' in self.path:
            return self._send('{"input_tokens": 1}', 'application/json')
        body = json.loads(raw)
        results = [c for m in body['messages'] if isinstance(m['content'], list) for c in m['content'] if c.get('type') == 'tool_result']
        ev = [('message_start', {'message': {'id': 'm', 'type': 'message', 'role': 'assistant', 'content': [], 'model': body.get('model'),
                                             'stop_reason': None, 'usage': {'input_tokens': 20, 'output_tokens': 1}}})]
        folder = FOLDER.search(raw)
        tools = [t.get('name') for t in body.get('tools') or []]
        if 'Read' in tools and folder and not results:
            Claude.asked.append('read')
            ev += [('content_block_start', {'index': 0, 'content_block': {'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {}}}),
                   ('content_block_delta', {'index': 0, 'delta': {'type': 'input_json_delta',
                                                                  'partial_json': json.dumps({'file_path': folder.group(1) + '/note.txt'})}})]
            stop = 'tool_use'
        else:
            word = WORD.search(json.dumps(results))
            text = word.group(1) if word else 'ok'
            if word:
                Claude.asked.append('answer')
            ev += [('content_block_start', {'index': 0, 'content_block': {'type': 'text', 'text': ''}}),
                   ('content_block_delta', {'index': 0, 'delta': {'type': 'text_delta', 'text': text}})]
            stop = 'end_turn'
        ev += [('content_block_stop', {'index': 0}),
               ('message_delta', {'delta': {'stop_reason': stop, 'stop_sequence': None}, 'usage': {'output_tokens': 12}}),
               ('message_stop', {})]
        self._send(''.join('event: %s\ndata: %s\n\n' % (k, json.dumps(dict(v, type=k))) for k, v in ev), 'text/event-stream')

    def _send(self, text, kind):
        self.send_response(200)
        self.send_header('content-type', kind)
        self.send_header('content-length', str(len(text.encode())))
        self.end_headers()
        self.wfile.write(text.encode())


class Codex(http.server.BaseHTTPRequestHandler):
    """OpenAI's Responses API, as far as Codex needs it: asks to run `cat note.txt`, then says the word."""
    asked = []

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers.get('content-length') or 0)))
        names = [t.get('name') for t in asked.get('tools', [])]
        outs = [i for i in asked.get('input', []) if i.get('type') == 'function_call_output']
        if not outs:
            Codex.asked.append('run')
            name = 'exec_command' if 'exec_command' in names else 'shell_command'
            item = {'type': 'function_call', 'id': 'f0', 'call_id': 'c0', 'name': name,
                    'arguments': json.dumps({'cmd' if name == 'exec_command' else 'command': 'cat note.txt'})}
        else:
            word = WORD.search(json.dumps(outs))
            Codex.asked.append('answer')
            item = {'type': 'message', 'id': 'm', 'role': 'assistant',
                    'content': [{'type': 'output_text', 'text': word.group(1) if word else 'I could not read it.'}]}
        self.send_response(200)
        self.send_header('content-type', 'text/event-stream')
        self.end_headers()
        for kind, body in (('response.created', {'response': {'id': 'r'}}),
                           ('response.output_item.done', {'output_index': 0, 'item': item}),
                           ('response.completed', {'response': {'id': 'r', 'status': 'completed', 'output': [item],
                                                                'usage': {'input_tokens': 20, 'output_tokens': 12, 'total_tokens': 32}}})):
            self.wfile.write(('event: %s\ndata: %s\n\n' % (kind, json.dumps(dict(body, type=kind)))).encode())
        self.close_connection = True


# The real Codex, with its company's address swapped for the stand-in's.
AIMED = '''#!%s
import os, sys
args = sys.argv[1:]
if args[:1] == ['exec']:
    args = [a.replace('model_provider="openai"', 'model_provider="standin"') for a in args]
    args += ['-c', 'model_providers.standin={name="s",base_url="%%s",env_key="OPENAI_API_KEY",wire_api="responses"}' %% os.environ['STANDIN_URL']]
os.execv(os.environ['REAL_CODEX'], [os.environ['REAL_CODEX'], *args])
''' % sys.executable


def serve(handler):
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def looking(tmp):
    print('looking, with stand-in tools in each state')
    bins = tmp / 'bins'
    bins.mkdir()
    said = tmp / 'said.txt'
    # Signed in as far as it will say: has a sign-in file, and its own status agrees.
    good = script(bins / 'claude-good', 'echo "$@" >> %s\ncase "$1" in --version) echo "2.1.0 (Claude Code)";; auth) echo \'{"loggedIn": true}\';; esac\n' % said)
    stale = script(bins / 'claude-stale', 'case "$1" in --version) echo "2.1.0 (Claude Code)";; auth) echo \'{"loggedIn": false}\';; esac\n')
    broken = script(bins / 'codex-broken', 'echo "Error: spawn /x/vendor/codex ENOENT" >&2\nexit 1\n')
    home = tmp / 'home'
    (home / '.claude').mkdir(parents=True)

    office = Office(ROOT, tmp, CAFRESOHQ_BRAINS_QUIET='0', CAFRESOHQ_CLAUDE_BIN=bins / 'nothing-here',
                    CAFRESOHQ_CODEX_BIN=broken, PATH='/usr/bin:/bin')
    try:
        office.start()
        c = office.post('/cos/brains/claude-code/test', {'quick': True})['brain']
        check('not installed: the command to type',
              c['why'] == 'Claude Code is not on this computer. In a terminal, type "npm install -g @anthropic-ai/claude-code", then press Test now.'
              and c['found'] is False and c['state'] == 'setup', c['why'])
        x = office.post('/cos/brains/codex/test', {'quick': True})['brain']
        check('installed but will not start: said so, without the stack trace',
              x['why'] == 'Codex is installed, but it will not start. Install it again: in a terminal, type "npm install -g @openai/codex".'
              and 'ENOENT' not in json.dumps(x), x['why'])
        g = office.post('/cos/brains/gemini/test', {'quick': True})['brain']
        check('Gemini asks for a key, since its free sign-in ended', g['state'] == 'setup' and 'needs a key' in g['why']
              and 'Google ended the free sign-in' in g['setup']['steps'][0], (g['why'], g['setup']))
    finally:
        office.stop()

    office = Office(ROOT, tmp, CAFRESOHQ_BRAINS_QUIET='0', CAFRESOHQ_CLAUDE_BIN=good, PATH='/usr/bin:/bin')
    try:
        office.start()
        c = office.post('/cos/brains/claude-code/test', {'quick': True})['brain']
        check('installed, never signed in: how to sign in, and that the office stays out of it', c['state'] == 'setup' and c['found']
              and c['why'] == 'You are not signed in to Claude Code. In a terminal, type "claude" and sign in. The office never sees your sign-in.', c['why'])
        check('its version is read', c['version'] == '2.1.0' and 'version 2.1.0' in step_of(c, 'there')['text'], c['version'])
        (home / '.claude' / '.credentials.json').write_text('{}')
        c = office.post('/cos/brains/claude-code/test', {'quick': True})['brain']
        check('signed in: ready, and honest that it was not asked anything', c['state'] == 'ready' and c['depth'] == 'light'
              and c['why'] == 'Claude Code is installed and signed in. Press Test now to see it do a small job.'
              and step_of(c, 'talks')['state'] == 'skipped', (c['state'], c['why']))
        check('it is on the person\'s plan: no charge for a job', c['cost']['kind'] == 'plan' and c['cost']['typical']['amount'] == 0, c['cost'])
        check('looking never started a job on it', '--print' not in said.read_text(), said.read_text())
        d = office.get('/cos/brains')
        check('a signed-in tool is found and placed in the order by itself', 'claude-code' in d['order'], d['order'])
    finally:
        office.stop()

    office = Office(ROOT, tmp, CAFRESOHQ_BRAINS_QUIET='0', CAFRESOHQ_CLAUDE_BIN=stale, PATH='/usr/bin:/bin')
    try:
        office.start()
        c = office.post('/cos/brains/claude-code/test', {'quick': True})['brain']
        check('a sign-in that ran out is not called signed in', c['state'] == 'setup'
              and c['why'] == 'Your sign-in to Claude Code has run out. In a terminal, type "claude" and sign in again. The office never sees your sign-in.', c['why'])
        check('and going from ready to that is told as the AI going down',
              any(e['data'].get('brain') == 'claude-code' for e in office.events('brain.down')), office.events('brain.'))
    finally:
        office.stop()


def real_claude(tmp, real):
    print('the real Claude Code (%s)' % subprocess.run([real, '--version'], capture_output=True, text=True).stdout.strip())
    srv = serve(Claude)
    office = Office(ROOT, tmp, CAFRESOHQ_BRAINS_QUIET='0', CAFRESOHQ_CLAUDE_BIN=real, CLAUDE_CONFIG_DIR=tmp / 'claude-cfg',
                    ANTHROPIC_API_KEY='sk-ant-stand-in', ANTHROPIC_BASE_URL='http://127.0.0.1:%d' % srv.server_port,
                    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')
    try:
        office.start()
        c = office.post('/cos/brains/claude-code/test', {'quick': True})['brain']
        check('looked at: installed, with its version', step_of(c, 'there')['state'] == 'ok' and re.match(r'\d+\.\d+', c['version'] or ''), c['steps'])
        check('a key on this computer is called paid by use, not a plan', c['cost']['kind'] == 'unknown' and 'key' in step_of(c, 'signed')['text'], c['cost'])
        check('looking asked it nothing', Claude.asked == [], Claude.asked)
        c = office.post('/cos/brains/claude-code/test')['brain']
        check('the full test: it answered', step_of(c, 'talks')['state'] == 'ok', c['steps'])
        check('it opened the file by itself and read the word in it', step_of(c, 'tools')['state'] == 'ok'
              and Claude.asked[:2] == ['read', 'answer'], (c['steps'], Claude.asked))
        check('it is ready for work, and says so', c['state'] == 'ready' and c['depth'] == 'full'
              and c['why'] == 'Claude Code answers and can use tools. Ready for work.', (c['state'], c['why']))
        check('time to its first word was measured', isinstance(c['first_word_ms'], int) and c['first_word_ms'] > 0, c['first_word_ms'])
        ev = [e for e in office.events('brain.tested') if e['data'].get('brain') == 'claude-code' and e['data'].get('by') == 'person']
        check('brain.tested is told', bool(ev) and ev[-1]['text'] == 'Claude Code passed its test.', ev)
        check('the folder made for the test is gone', not list(pathlib.Path(tempfile.gettempdir()).glob('cafreso-ai-test-*')))
    finally:
        office.stop()
        srv.shutdown()


def real_codex(tmp, real):
    print('the real Codex (%s)' % subprocess.run([real, '--version'], capture_output=True, text=True).stdout.strip())
    srv = serve(Codex)
    aimed = tmp / 'codex-aimed'
    aimed.write_text(AIMED)
    aimed.chmod(0o755)
    (tmp / 'codex-home').mkdir()
    office = Office(ROOT, tmp, CAFRESOHQ_BRAINS_QUIET='0', CAFRESOHQ_CODEX_BIN=aimed, REAL_CODEX=real, CODEX_HOME=tmp / 'codex-home',
                    OPENAI_API_KEY='none', STANDIN_URL='http://127.0.0.1:%d/v1' % srv.server_port)
    try:
        office.start()
        c = office.post('/cos/brains/codex/test')['brain']
        check('the full test: it answered', step_of(c, 'talks')['state'] == 'ok', (c['steps'], Codex.asked))
        check('it opened the file by itself and read the word in it', step_of(c, 'tools')['state'] == 'ok'
              and Codex.asked[:2] == ['run', 'answer'], (c['steps'], Codex.asked))
        check('it is ready for work', c['state'] == 'ready' and c['why'] == 'Codex answers and can use tools. Ready for work.', (c['state'], c['why']))
    finally:
        office.stop()
        srv.shutdown()


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='cos-brains-cli-')).resolve()
    try:
        looking(tmp)
        real = os.environ.get('CAFRESOHQ_TEST_CLAUDE') or shutil.which('claude')
        if real:
            real_claude(tmp, real)
        else:
            print('  skip  the real Claude Code: none on this machine')
        real = os.environ.get('CAFRESOHQ_TEST_CODEX') or shutil.which('codex')
        if real:
            real_codex(tmp, real)
        else:
            print('  skip  the real Codex: none on this machine (npm install -g @openai/codex, or CAFRESOHQ_TEST_CODEX)')
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


if __name__ == '__main__':
    main()
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    sys.exit(1 if FAILS else 0)
