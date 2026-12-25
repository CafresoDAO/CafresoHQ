#!/usr/bin/env python3
"""No AI is started on a model its maker has switched off, and a small one is
not killed by a normal file.

The office named a model for every AI it hired. Makers retire those names every
few months, and then each new hire failed on its first job. Pinned here:

  · Codex and Gemini are given a model only when a person chose one;
  · the office's own picks are the same in the browser and the server, and none
    is a name its maker has switched off;
  · a coworker hired on a pick that has since gone moves to the new one, and one
    on a model a person chose does not;
  · an app on this computer is asked for a model it has;
  · a conversation too long for the model is cut to fit and says so;
  · OpenAI's and Claude's newer models are asked in the shape they accept;
  · Claude Code's own "not signed in" notice is an error, not a reply;
  · Codex's token count is read, and its "trying again" notices are not errors.
"""
import http.server
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import workbench                                                # noqa: E402
from drivers import claude_code, codex, gemini_cli, hermes, local_http       # noqa: E402
from drivers.base import explain_failure                        # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, '' if cond else '  — ' + str(detail)[:500]))
    if not cond:
        FAILS.append(name)


class Service(http.server.BaseHTTPRequestHandler):
    """A stand-in service. `answer(body)` returns (status, error text or '')."""
    asked = []
    models = []
    answer = staticmethod(lambda body: (200, ''))

    def log_message(self, *a):
        pass

    def _send(self, code, kind, raw):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._send(200, 'application/json', json.dumps({'data': [{'id': m} for m in self.models]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Service.asked.append(body)
        code, said = Service.answer(body)
        if said:
            return self._send(code, 'application/json', json.dumps({'error': {'message': said}}).encode())
        frames = [{'choices': [{'delta': {'content': 'hello'}, 'finish_reason': 'stop'}]},
                  {'choices': [], 'usage': {'prompt_tokens': 7, 'completion_tokens': 2}}]
        raw = ''.join('data: %s\n\n' % json.dumps(f) for f in frames) + 'data: [DONE]\n\n'
        self._send(200, 'text/event-stream', raw.encode())


def ask(driver, **task):
    """(events, bodies the service got)"""
    Service.asked = []
    evs = list(driver.events(driver.start_task(dict({'prompt': 'hi'}, **task))))
    return evs, Service.asked


def of(evs, kind):
    return [e for e in evs if e.get('event') == kind]


def main():
    print('codex and gemini choose for themselves')
    for mod, old in ((codex, 'gpt-4.1'), (gemini_cli, 'gemini-1.5-pro')):
        name = mod.__name__
        check(f'{name}: no model is named when nobody chose one',
              mod.model_args('') == [] and mod.model_args(None) == [] and mod.model_args('default') == [])
        check(f'{name}: a name that is gone is not sent', mod.model_args(old) == [], mod.model_args(old))
        check(f'{name}: a choice is kept', mod.model_args(' some-model ') == ['--model', 'some-model'])

    print('the office picks the same models everywhere')
    client, cast, hire, connect = ((ROOT / f).read_text() for f in
                                   ('claude-client.jsx', 'app/cast.jsx', 'modals/hire.jsx', 'ui/connect.jsx'))
    for pid, cls in (('groq', local_http.GroqDriver), ('gemini-api', local_http.GeminiDriver)):
        want = f"'{pid}:{cls.DEFAULT_MODEL}'"
        check(f'{pid}: hire cards and candidates use {cls.DEFAULT_MODEL}', want in cast and want in hire)
        check(f'{pid}: so does the picker', f"model: '{cls.DEFAULT_MODEL}'" in client)
        check(f'{pid}: so does Hermes', cls.DEFAULT_MODEL in json.dumps(hermes.PROVIDERS, default=str))
    gone = re.compile(r"""['":](gpt-4\.1[\w-]*|gpt-4o[\w-]*|o3|o4-mini|gemini-1\.5[\w-]*|claude-sonnet-4-5[\w-]*"""
                      r"""|claude-opus-4-5|dall-e-3|gemini-2\.5-flash-image[\w-]*)['"]""")
    for f in ('claude-client.jsx', 'app/cast.jsx', 'modals/hire.jsx', 'ui/connect.jsx', 'views/terminal.jsx',
              'modals/settings.jsx', 'hq-runtime.jsx'):
        found = [m.group(0) for m in gone.finditer((ROOT / f).read_text())]
        check(f'{f} offers nothing that is switched off', not found, found)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Service)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/v1' % srv.server_address[1]

    print('a pick that has gone moves on; a choice does not')
    groq = local_http.GroqDriver(base_url=url, api_key='test-key-123')
    Service.answer = staticmethod(lambda b: (200, '') if b['model'] == groq.DEFAULT_MODEL else
                                  (404, 'The model `%s` does not exist or you do not have access to it.' % b['model']))
    evs, got = ask(groq, model=groq.OLD_DEFAULT)
    check('the old pick answers on the new one', [b['model'] for b in got] == [groq.OLD_DEFAULT, groq.DEFAULT_MODEL]
          and of(evs, 'token'), got)
    try:
        ask(groq, model='my-own-choice')
        check('a model a person chose is not swapped', False, 'it answered')
    except local_http.DriverError as e:
        check('a model a person chose is not swapped', 'no such model' in str(e) and len(Service.asked) == 1, e)

    print('an app on this computer')
    Service.answer = staticmethod(lambda b: (200, ''))
    Service.models = ['qwen3:1.7b', 'other']
    ollama = local_http.OllamaDriver(base_url=url)
    evs, got = ask(ollama)
    check('is asked for a model it has', got[0]['model'] == 'qwen3:1.7b', got)
    check('and what it used is counted', of(evs, 'usage'), evs)

    print('newer models, in the shape they accept')
    openai = local_http.OpenAIDriver(base_url=url, api_key='test-key-123')
    Service.answer = staticmethod(lambda b: (200, '') if 'max_tokens' not in b else
                                  (400, "Unsupported parameter: 'max_tokens' is not supported with this model. "
                                        "Use 'max_completion_tokens' instead."))
    evs, got = ask(openai, model='m', limits={'maxTokens': 1024})
    check('a length limit is sent under its new name', of(evs, 'token') and 'max_completion_tokens' in got[-1], got)
    check('with room to think before the answer', got[-1].get('max_completion_tokens', 0) > 1024, got[-1])
    Service.answer = staticmethod(lambda b: (200, ''))
    _, got = ask(ollama, limits={'maxTokens': 1024})
    check('a model on this computer gets exactly the limit', got[0]['max_tokens'] == 1024, got)

    fn = client[client.index('async function streamAnthropic('):client.index('/* Shared OpenAI-compatible streaming.')]
    js = 'let _settings={anthropicKey:"k",maxTokens:1024}; const normalizeMessages=m=>m; let sent;' + fn + '''
const fetchStreamHead = async (u, o) => { sent = JSON.parse(o.body); return { ok: true }; };
const parseSSE = async () => {};
(async () => { const out = {};
  for (const model of ['claude-opus-5-6','claude-haiku-5-5','claude-opus-4-7','claude-sonnet-4-6','claude-haiku-4-5-20251001']) {
    await streamAnthropic({ messages: [], model, temperature: 0.4, onToken() {} }); out[model] = sent; }
  console.log(JSON.stringify(out)); })();'''
    p = subprocess.run(['node', '-e', js], capture_output=True, text=True, timeout=30)
    sent = json.loads(p.stdout or '{}')
    check('newer Claude models are sent no temperature, which they refuse',
          sent and all('temperature' not in sent[m] and sent[m]['max_tokens'] > 1024
                       for m in ('claude-opus-5-6', 'claude-haiku-5-5', 'claude-opus-4-7')), p.stderr or sent)
    check('older ones still are', sent and all(sent[m].get('temperature') == 0.4 and 'output_config' not in sent[m]
                                               for m in ('claude-sonnet-4-6', 'claude-haiku-4-5-20251001')), sent)

    print('a file bigger than the model\'s memory')
    full = 'request (5295 tokens) exceeds the available context size (4096 tokens), try increasing it'
    Service.answer = staticmethod(lambda b: (400, full))
    try:
        ollama.converse([{'role': 'user', 'content': 'x'}], model='qwen3:1.7b')
        check('is known for what it is', False, 'it answered')
    except local_http.NoRoom as e:
        check('is known for what it is, with both sizes', (e.need, e.room) == (5295, 4096), (e.need, e.room))
        msgs = [{'role': 'system', 'content': 's' * 2000}, {'role': 'user', 'content': 'read it'},
                {'role': 'tool', 'content': 'line\n' * 4000}]
        before = sum(len(m['content']) for m in msgs)
        left = workbench._less(msgs, [], e, 10 ** 6)
        after = sum(len(m['content']) for m in msgs)
        check('the file is cut until it fits', 0 < after <= before * e.room / e.need, (before, after, left))
        check('and the AI is told it was', msgs[2]['content'].endswith(workbench.LEFT_OUT))
        check('the job itself is never cut', msgs[0]['content'] == 's' * 2000 and msgs[1]['content'] == 'read it')
        check('with nothing left to cut, it stops', workbench._less(msgs[:2], [], e, 10 ** 6) == 0)
    srv.shutdown()

    print('codex, read')
    with tempfile.TemporaryDirectory() as tmp:
        fake = pathlib.Path(tmp) / 'codex'
        lines = [{'type': 'error', 'message': 'Reconnecting... 1/5'},
                 {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'done'}},
                 {'type': 'turn.completed', 'usage': {'input_tokens': 900, 'output_tokens': 41}}]
        fake.write_text('#!%s\nimport sys, json\nsys.stdin.read()\nopen(%r, "w").write(json.dumps(sys.argv))\nprint(%r)\n'
                        % (sys.executable, tmp + '/argv', '\n'.join(map(json.dumps, lines))))
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        d = codex.CodexDriver()
        d.binary_override = str(fake)
        os.environ['CAFRESOHQ_ALLOWED_DIRS'] = tmp
        evs = list(d.events(d.start_task({'prompt': 'hi', 'model': 'default', 'cwd': tmp})))
        argv = json.loads(pathlib.Path(tmp, 'argv').read_text())
        check('is started with no model named', '--model' not in argv, argv)
        check('"reconnecting" is not an error', not of(evs, 'error'), of(evs, 'error'))
        u = of(evs, 'usage')
        check('what it used is counted', u and '900' in json.dumps(u) and '41' in json.dumps(u), evs)

    print('claude code, not signed in')
    with tempfile.TemporaryDirectory() as tmp:
        fake = pathlib.Path(tmp) / 'claude'
        def run(*lines):
            fake.write_text('#!%s\nimport sys\nsys.stdin.read()\nprint(%r)\n'
                            % (sys.executable, '\n'.join(map(json.dumps, lines))))
            fake.chmod(0o755)
            d = claude_code.ClaudeCodeDriver()
            d.binary_override = str(fake)
            return list(d.events(d.start_task({'prompt': 'hi', 'cwd': tmp})))
        def words(text, model='<synthetic>'):
            return {'type': 'assistant', 'message': {'model': model, 'content': [{'type': 'text', 'text': text}]}}
        out = 'Not logged in · Please run /login'
        evs = run(words(out), {'type': 'result', 'subtype': 'success', 'is_error': True, 'result': out})
        check('its own notice is not passed off as an answer', not of(evs, 'token'), evs)
        check('it is an error that says what to do', 'not signed in' in json.dumps(of(evs, 'error')), evs)
        evs = run(words('hello', 'claude-sonnet-5-6'), {'type': 'result', 'subtype': 'success', 'result': 'hello'})
        check('a real answer still arrives', [e['text'] for e in of(evs, 'token')] == ['hello'], evs)
        evs = run(words('No response requested.'), {'type': 'result', 'subtype': 'success', 'result': ''})
        check('a notice with no error behind it is still shown', of(evs, 'token') and not of(evs, 'error'), evs)
        # More than a pipe holds, to a program that never reads it: the question cannot be handed over.
        fake.write_text('#!/bin/sh\necho "Not logged in. Please run /login" >&2\nexit 1\n')
        d = claude_code.ClaudeCodeDriver()
        d.binary_override = str(fake)
        try:
            evs = list(d.events(d.start_task({'prompt': 'x' * 300000, 'cwd': tmp})))
        except Exception as e:      # noqa: BLE001
            evs = [{'event': 'error', 'message': str(e)}]
        check('one that quits before reading the question still says why',
              'not signed in' in json.dumps(of(evs, 'error')), evs)

    said = explain_failure('Gemini', 'Please set an Auth method in your /home/me/.gemini/settings.json', 41)
    check('gemini not signed in says so, not which file to edit',
          'sign' in said.lower() and 'settings.json' not in said, said)

    print('\n%s' % ('all ok' if not FAILS else '%d FAILED:\n  %s' % (len(FAILS), '\n  '.join(FAILS))))
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
