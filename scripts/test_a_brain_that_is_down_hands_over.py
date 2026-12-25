#!/usr/bin/env python3
"""A brain that does not answer hands over to a backup, and the office says so.

Before this, a closed LM Studio ended every message and every night shift, and
a key saved once in ~/.hermes beat the AI the office had chosen, so a local
office sent its nights to a cloud service. Checked here:
  * the night shift runs on the coworker's brain, then the office's;
  * a local brain is backed up by another local one and never by a cloud
    service, unless somebody picked that service by name;
  * the page hands over before the first word, never after it, never for a
    coworker with file and shell access, and tells the reader;
  * the Terminal's first tab opens on something this machine has.

Stand-in AI servers, the real night runner, the page's real code under node.

Run: python3 scripts/test_a_brain_that_is_down_hands_over.py
"""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)[:400]) if not cond else ''))
    if not cond:
        FAILS.append(name)


class AI:
    """One OpenAI-compatible server that can be switched off."""
    def __init__(self, models, loaded=(), native='/api/ps'):
        self.on, self.asked, self.thinks = True, [], False
        ai = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, doc):
                out = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self):
                if not ai.on:
                    return self._json(503, {})
                if self.path.endswith('/models') and '/api/v0' not in self.path:
                    return self._json(200, {'data': [{'id': m} for m in models]})
                if self.path == native == '/api/ps':
                    return self._json(200, {'models': [{'name': m, 'context_length': 4096} for m in loaded]})
                if self.path == native:
                    return self._json(200, {'data': [{'id': m, 'state': 'loaded' if m in loaded else 'not-loaded',
                                                      'loaded_context_length': 32768} for m in models]})
                return self._json(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if not ai.on:
                    return self._json(400, {'error': 'off'})
                ai.asked.append(body['model'])
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                delta = {'reasoning': 'hmm'} if ai.thinks else {'content': 'hello'}
                self.wfile.write(b'data: ' + json.dumps({'choices': [{'delta': delta, 'finish_reason': 'stop'}]}).encode()
                                 + b'\n\ndata: [DONE]\n\n')

        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = 'http://127.0.0.1:%d' % self.srv.server_address[1]


def night_half():
    lm = AI(['gemma', 'big-70b'], ['gemma'], '/api/v0/models')
    ol = AI(['huge:120b-cloud', 'llama3.2:3b', 'qwen3:8b'], ['qwen3:8b'])
    router = AI(['openrouter/free'])
    home = tempfile.mkdtemp()
    Path(home, '.env').write_text('OPENROUTER_API_KEY=sk-or-v1-notarealkey\n')
    os.environ.update(HERMES_HOME=home, HOME=home, CAFRESOHQ_LMSTUDIO_URL=lm.url + '/v1',
                      CAFRESOHQ_OLLAMA_URL=ol.url + '/v1', CAFRESOHQ_OPENROUTER_URL=router.url)
    for k in ('LMSTUDIO_BASE_URL', 'OPENROUTER_API_KEY', 'OPENAI_API_KEY', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR'):
        os.environ.pop(k, None)
    os.environ['PATH'] = '/nonexistent'      # no Claude Code or Codex on this machine

    import night_runner as nr
    from drivers import brains, get
    kept = {}
    nr._self_call = lambda ctx, method, path, **k: (200, json.dumps(kept).encode())
    nr.time.sleep = lambda s: None

    def ask(agent='', **office):
        kept.clear()
        kept.update(office)
        brains.forget()
        for ai in (lm, ol, router):
            ai.asked.clear()
        ctx = nr.NightContext('http://127.0.0.1:1', agent_model=agent)
        try:
            text, _ = nr.llm_call(ctx, [{'role': 'user', 'content': 'hi'}])
        except Exception as e:
            text = 'FAILED: ' + str(e)
        return text, ctx.brain_note

    text, note = ask(model='lmstudio:gemma')
    check('the office runs on LM Studio, so its night does too, saved cloud key or not',
          text == 'hello' and lm.asked == ['gemma'] and not router.asked and note == '', (text, router.asked))
    ask(agent='ollama:llama3.2:3b', model='lmstudio:gemma')
    check('a coworker with a brain of their own keeps it at night', ol.asked == ['llama3.2:3b'] and not lm.asked, ol.asked)
    ask()
    check('an office that chose nothing still uses the saved key', len(router.asked) == 1, router.asked)

    lm.on = False
    text, note = ask(model='lmstudio:gemma')
    check('LM Studio off: Ollama answers, on the model already in memory', ol.asked == ['qwen3:8b'], (text, ol.asked))
    check('and the run says so', note == 'LM Studio did not answer, so this ran on Ollama.', note)
    ask(model='lmstudio:gemma', backup='off')
    check('"do not switch" is kept', not ol.asked and not router.asked)
    brains.recovered('lmstudio:gemma')
    ol.on = False
    text, _ = ask(model='lmstudio:gemma')
    check('with nothing else local the night fails, and no cloud service hears about it',
          text.startswith('FAILED') and not router.asked, (text, router.asked))
    ask(model='lmstudio:gemma', backup='openrouter:openrouter/free')
    check('a cloud backup picked by name is used', len(router.asked) == 1)

    ol.on = True
    brains.forget()
    check('a cloud brain may fall back to a local one',
          brains.backup_for('openrouter:openrouter/free') == 'ollama:qwen3:8b', brains.backup_for('openrouter:openrouter/free'))
    check('a model Ollama runs on its own servers is not a local backup',
          not brains.is_private('ollama:huge:120b-cloud') and brains.is_private('ollama:qwen3:8b'))
    lm.on = True
    brains.forget()
    check('one model failing in LM Studio falls to the one it has loaded',
          brains.backup_for('lmstudio:big-70b') == 'lmstudio:gemma', brains.backup_for('lmstudio:big-70b'))

    det = get('ollama').detect(probe_version=True)
    check('Ollama offers what is in memory first and its cloud models last',
          det['models'] == ['qwen3:8b', 'llama3.2:3b', 'huge:120b-cloud'], det['models'])
    check('and says how much room it was loaded with', det['room'] == {'qwen3:8b': 4096}, det['room'])
    ol.thinks = True
    try:
        nr._run_task_text(get('ollama'), {'prompt': 'hi', 'model': 'qwen3:8b'})
        said = ''
    except Exception as e:
        said = str(e)
    check('a model that only thought is not "no content"', 'thinking' in said, said)


NODE = r"""
const fs = require('fs');
const src = fs.readFileSync('claude-client.jsx', 'utf8');
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b, src.indexOf(a)));
const body = cut('function parseModelId(id)', '/* The model that will actually answer.')
  + cut('/* ── When a brain does not answer', 'async function streamGoogle(')
  + cut('function effectiveModel(id', '\nasync function stream(opts)');
const listeners = [];
function office(answers, settings = {}) {
  const calls = [];
  const stream = async (o) => { calls.push(o.model || ''); return answers[calls.length - 1](o); };
  const f = new Function('stream', '_settings', 'onSettingsChange', 'fetch', 'hermesWhySilent', '_API_BASE', '_managedBrain',
    body + '\nreturn { streamWithBackup, effectiveModel };');
  const s = { provider: 'lmstudio', lmstudioModel: 'gemma', backupBrain: 'auto', ...settings };
  const api = f(stream, s, (fn) => listeners.push(fn), async () => ({ ok: true, json: async () => ({ model: 'ollama:qwen3:8b' }) }),
    async () => 'Its log says why.', '', null);
  return { calls, ...api };
}
const says = (...t) => async (o) => { t.forEach(x => o.onToken(x)); return {}; };
const dies = (m) => async () => { throw new Error(m); };
async function run(answers, opts = {}, settings) {
  const o = office(answers, settings);
  let text = '', note = '', error = '';
  try { await o.streamWithBackup({ onToken: t => { text += t; }, onSwitch: n => { note = n; }, ...opts }); } catch (e) { error = e.message; }
  return { text, note, error, calls: o.calls, next: o.effectiveModel(undefined).model || '', elevated: o.effectiveModel(undefined, { elevated: true }).model || '' };
}
(async () => {
  const t = fs.readFileSync('views/terminal.jsx', 'utf8');
  const firstCli = new Function(t.slice(t.indexOf('const CLI_OF ='), t.indexOf('function ProjectTerminal(')) + '\nreturn firstCli;')();
  const ag = (o) => ['hermes', 'claude-code', 'codex'].map(id => ({ id, installed: !!o[id], running: id === 'hermes' && !!o.hermes, authenticated: true }));
  const stop = new AbortController(); stop.abort();
  console.log(JSON.stringify({
    fine: await run([says('hel', 'lo')]),
    down: await run([dies('LM Studio 502'), says('hi')]),
    silent: await run([says(), says('hi')], {}, { provider: 'hermes' }),
    warned: await run([says('\n\n⚠ Codex exited 1'), says('hi')], {}, { provider: 'codex' }),
    midway: await run([async o => { o.onToken('half'); throw new Error('dropped'); }, says('hi')]),
    both: await run([dies('LM Studio 502'), dies('Ollama 502')]),
    hands: await run([dies('x'), says('hi')], { elevated: true }),
    test: await run([dies('x'), says('hi')], { noBackup: true }),
    stopped: await run([dies('x'), says('hi')], { signal: stop.signal }),
    tabs: [firstCli(ag({ 'claude-code': 1 }), 'hermes', true), firstCli(ag({ hermes: 1, codex: 1 }), 'codex', true),
      firstCli(ag({ hermes: 1 }), 'lmstudio', true), firstCli(ag({}), 'hermes', true), firstCli(ag({}), 'hermes', false)],
  }));
})();
"""


def page_half(path):
    p = subprocess.run(['node', '-e', NODE], cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, PATH=path))
    if p.returncode:
        return check('the page code runs', False, p.stderr[-600:])
    o = json.loads(p.stdout)
    check('a brain that answers is left alone', o['fine']['text'] == 'hello' and len(o['fine']['calls']) == 1, o['fine'])
    check('a brain that is down hands over', o['down']['text'] == 'hi' and o['down']['calls'] == ['', 'ollama:qwen3:8b'], o['down'])
    check('and the reader is told', o['down']['note'] == 'LM Studio did not answer, so this ran on Ollama.', o['down']['note'])
    check('the next message does not wait on it again', o['down']['next'] == 'ollama:qwen3:8b', o['down']['next'])
    check('except for a coworker with file and shell access', o['down']['elevated'] == '', o['down']['elevated'])
    check('a brain that ends with no words hands over, with its reason',
          o['silent']['text'] == 'hi' and 'Its log says why.' in o['silent']['note'], o['silent'])
    check('an error printed as a reply is not a reply', o['warned']['text'] == 'hi', o['warned'])
    check('half an answer is not restarted by a second brain',
          o['midway']['text'] == 'half' and o['midway']['error'] == 'dropped' and len(o['midway']['calls']) == 1, o['midway'])
    check('when both are down the first one\'s reason is given', o['both']['error'] == 'LM Studio 502' and not o['both']['note'], o['both'])
    check('hands-on work never moves to another brain', len(o['hands']['calls']) == 1 and o['hands']['error'] == 'x')
    check('a test asks only the brain it names', len(o['test']['calls']) == 1)
    check('a message the person stopped stays stopped', len(o['stopped']['calls']) == 1)
    check('the Terminal opens on what is there', o['tabs'] == ['claude', 'codex', 'hermes', 'shell', 'hqsh'], o['tabs'])


def main():
    print('A brain that is down hands over')
    path = os.environ.get('PATH', '')
    night_half()
    page_half(path)
    print()
    print(f'{len(FAILS)} FAILED — ' + ', '.join(FAILS) if FAILS else 'all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
