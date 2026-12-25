#!/usr/bin/env python3
"""What the office says when an AI on this computer lets it down.

Found 2026-12-23 by walking a new office on a stand-in LM Studio:
  * closing the AI mid-sentence left "half an ans" filed as a finished answer,
    in Home jobs and in chat. The socket closes as politely as after a full
    reply; what is missing is the finish_reason or [DONE];
  * a model loaded with a short context length answered "try a shorter prompt"
    to a one-line message. The cure is to load it with a larger context length;
  * "Vera and Kip are still working" was offered when the brain that had just
    gone was the one Vera and Kip use;
  * replies reached the chat with their ** marks showing;
  * ■ Stop did nothing once the first word had arrived, and nothing at all for
    a message sent straight to a coworker;
  * opening the stand-up took the whole office down (a hook below an early
    return, in features.jsx);
  * the office's AI was known only to the browser it was chosen in, so night
    shifts and a second browser had none.

Run: python3 scripts/test_a_local_ai_that_stops_early_is_not_a_finished_answer.py
"""
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from drivers.base import DriverError  # noqa: E402
from drivers.local_http import CUT_OFF, NO_ROOM, LMStudioDriver, _refusal  # noqa: E402

FAILS = []
HALF = 'data: {"choices":[{"delta":{"content":"half an ans"}}]}\n\n'
STOP = 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
DONE = 'data: [DONE]\n\n'
KEEP = ('The number of tokens to keep from the initial prompt is greater than the context length. '
        'Try to load the model with a larger context length, or provide a shorter input')
FULL = 'data: ' + json.dumps({'error': {'message': 'Reached context length of 4096 tokens with n_keep(5000)'}}) + '\n\n'


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)[:300]) if not cond else ''))
    if not cond:
        FAILS.append(name)


class Fake(http.server.BaseHTTPRequestHandler):
    status, wire = 200, ''

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        self.send_response(Fake.status)
        self.send_header('Content-Type', 'text/event-stream' if Fake.status == 200 else 'application/json')
        self.end_headers()
        self.wfile.write(Fake.wire.encode())


def driver_half(base):
    d = LMStudioDriver(base_url=base)

    def ask(wire, status=200):
        Fake.wire, Fake.status = wire, status
        try:
            said = d.converse([{'role': 'user', 'content': 'hi'}], 'm')['text']
        except DriverError as e:
            said = 'ERR ' + str(e)
        try:
            evs = list(d.events(d.start_task({'prompt': 'hi', 'model': 'm'})))
            last = evs[-1]
        except DriverError as e:
            last = {'type': 'error', 'message': str(e)}
        return said, json.dumps(last, ensure_ascii=False)

    said, last = ask(HALF)
    check('a Home job does not call half an answer done', said == 'ERR ' + CUT_OFF, said)
    check('nor does a night job', CUT_OFF in last, last)
    for name, wire in (('a finish_reason', HALF + STOP), ('[DONE]', HALF + DONE), ('both', HALF + STOP + DONE)):
        said, last = ask(wire)
        check('an answer that ends with %s is whole' % name, said == 'half an ans' and 'error' not in last, (said, last))
    for name, args in (('refused', (json.dumps({'error': KEEP}), 400)), ('mid-stream', (FULL,))):
        said, last = ask(*args)
        check('a model with too little room says so, %s' % name, said == 'ERR ' + NO_ROOM and NO_ROOM in last, (said, last))
    check('other refusals keep their own advice', 'shorter prompt' in _refusal(400, 'bad field'))
    check('the sentences fit the toast', all(len(s) <= 90 and not re.search(r'\d', s) for s in (NO_ROOM, CUT_OFF)))


NODE = r"""
const fs = require('fs');
const plain = f => fs.readFileSync(f, 'utf8').replace(/^import .*$/gm, '').replace(/^export .*$/gm, '');
const cut = (src, a, b) => { const i = src.indexOf(a); return src.slice(i, src.indexOf(b, i)); };
const client = plain('claude-client.jsx');
const { otherBrains } = new Function(plain('app/cast.jsx') + '\nreturn { otherBrains };')();
const floor = plain('app/floor.jsx');
const snagCause = new Function(cut(floor, 'const SNAG_CAUSES', '\nfunction snagCause') + cut(floor, 'function snagCause', '\n/* The sanitiser')
  + cut(floor, 'function cleanCause', '\nfunction snagSentence') + '\nreturn snagCause;')();
const compat = new Function('_settings', 'headTimeoutMs', 'fetchStreamHead', cut(client, 'async function parseSSE', '\n/* Bounded wait')
  + cut(client, 'async function streamOpenAICompat', '\nfunction streamLMStudio') + '\nreturn streamOpenAICompat;');
const ask = async wire => {
  const res = new Response(wire, { headers: { 'content-type': 'text/event-stream' } });
  let text = '', threw = '';
  try { await compat({}, () => 1, async () => res)({ base: 'http://x', label: 'LM Studio', messages: [], onToken: t => { text += t; } }); }
  catch (e) { threw = e.message; }
  return { text, threw };
};
const stopping = async () => {
  const ctl = new AbortController();
  globalThis.fetch = async (u, init) => new Response(new ReadableStream({ start(c) {
    init.signal.addEventListener('abort', () => c.error(init.signal.reason)); c.enqueue(new TextEncoder().encode(HALF)); } }));
  const res = await new Function('SLOW_HEAD_MS', cut(client, 'const _STREAM_RETRY_MAX', '\n/* A stream can fail AFTER') + '\nreturn fetchStreamHead;')(9999)('http://x', { signal: ctl.signal });
  const r = res.body.getReader(); await r.read();
  setTimeout(() => ctl.abort(), 20);
  return Promise.race([r.read().then(() => 'went on', e => e.name), new Promise(f => setTimeout(() => f('went on'), 1500))]);
};
const C = { getSettings: () => ({ provider: 'lmstudio', lmstudioModel: 'a' }),
  parseModelId: id => { const m = /^(\w+):(.+)$/.exec(id || ''); return m ? { provider: m[1], model: m[2] } : { provider: null, model: null }; } };
const team = [{ name: 'Same', model: 'lmstudio:a' }, { name: 'Inherits', model: '' }, { name: 'Next', model: 'lmstudio:b' }, { name: 'Away', model: 'ollama:c' }];
const left = (m, e) => otherBrains(team, m, C, e).map(a => a.name).join();
(async () => {
  const [half, whole, think] = [await ask(HALF), await ask(HALF + STOP), await ask('data: {"choices":[{"delta":{"reasoning_content":"hm"}}]}\n\n')];
  console.log(JSON.stringify({ stop: await stopping(), half, whole, think, ctx: snagCause('LM Studio 400: {"error":"' + KEEP + '"}'),
    quota: snagCause('Google 429: rate limit reached for tokens'), one: left('', 'model not loaded'), all: left('', 'Failed to fetch'),
    relay: left('lmstudio:b', 'LM Studio 502: {"error":"upstream: [Errno 111] Connection refused"}') }));
})();
"""


def page_half():
    head = ''.join('const %s = %s;\n' % (k, json.dumps(v)) for k, v in (('HALF', HALF), ('STOP', STOP), ('KEEP', KEEP)))
    p = subprocess.run(['node', '-e', head + NODE], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if p.returncode:
        return check('the page rules run', False, p.stderr[-300:])
    o = json.loads(p.stdout)
    check('chat marks a reply that stopped part-way', 'half an ans' in o['half']['text'] and 'incomplete' in o['half']['text'], o['half'])
    check('chat leaves a whole reply alone', o['whole'] == {'text': 'half an ans', 'threw': ''}, o['whole'])
    check('stopping while still thinking is a failure', 'part-way' in o['think']['threw'], o['think'])
    check('chat names the context length', 'context length' in o['ctx'], o['ctx'])
    check('a rate limit is still a rate limit', 'rate-limited' in o['quota'], o['quota'])
    check('Stop reaches a reply that has already started', o['stop'] == 'AbortError', o['stop'])
    check('nobody on the failed model is offered', o['one'] == 'Next,Away', o['one'])
    check('with the program closed, nobody on it is offered', o['all'] == o['relay'] == 'Away', (o['all'], o['relay']))


def hooks_half():
    """No hook may sit below an `if (!open) return null` in these windows."""
    for f in ('features.jsx', 'missions.jsx', 'modals/collab.jsx', 'modals/hire.jsx'):
        src = (ROOT / f).read_text(encoding='utf-8')
        late = []
        for body in re.split(r'\n(?=(?:export )?function [A-Z])', src):
            gate = re.search(r'\n  if \(!\w+\) return null;', body)
            if gate:
                late += re.findall(r'\n  (?:const [^=\n]+ = )?((?:React\.)?use[A-Z]\w*)\(', body[gate.end():].split('\n}\n')[0])
        check('%s: no hook after a window has decided not to draw' % f, not late, late)
    chat = (ROOT / 'ui/chat.jsx').read_text(encoding='utf-8')
    app = (ROOT / 'app.jsx').read_text(encoding='utf-8')
    check('every send that skips the chief of staff opens a turn Stop can reach',
          chat.count('onBossTurn(true)') == chat.count('onBossTurn(false)') == 4 and 'onBossTurn={markBossTurn}' in app)


def office_ai_half(base):
    import night_runner as nr
    kept = {}
    nr._self_call = lambda ctx, *a, **k: (200, json.dumps(kept).encode())
    os.environ['CAFRESOHQ_LMSTUDIO_URL'] = base
    with tempfile.TemporaryDirectory() as home:
        ctx = nr.NightContext('http://127.0.0.1:9', hermes_home=home)
        Fake.wire, Fake.status = HALF + STOP, 200
        try:
            nr.llm_call(ctx, [{'role': 'user', 'content': 'hi'}])
            said = 'answered'
        except RuntimeError as e:
            said = str(e)
        check('with no AI at all a night shift says so', 'no provider key' in said, said)
        kept['model'] = 'lmstudio:m'
        text, _ = nr.llm_call(ctx, [{'role': 'user', 'content': 'hi'}])
        check('a night shift runs on the LM Studio the office is on', text == 'half an ans', text)
    ui = (ROOT / 'ui/connect.jsx').read_text(encoding='utf-8')
    keep = ui[ui.index('export function keepOfficeAI'):ui.index('function Step(')]
    check('the office keeps the names of its AI and backup, never a key',
          "{ model: officeAI(s), backup: s.backupBrain || 'auto' }" in keep and 'Key' not in keep)


def main():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    driver_half('http://127.0.0.1:%d/v1' % srv.server_address[1])
    page_half()
    hooks_half()
    office_ai_half('http://127.0.0.1:%d/v1' % srv.server_address[1])
    print('%d FAILED' % len(FAILS) if FAILS else 'all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
