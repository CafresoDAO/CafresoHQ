#!/usr/bin/env python3
"""LM Studio can be made the office brain.

A beta user could not do it (2026-12-23). Three separate walls:
  * Settings → Brain said "not set" and had nothing to pick a brain with;
  * the connect step hid LM Studio until its server was on, and LM Studio's
    server is off until somebody turns it on;
  * it then offered only the first model on the disk, which may be one the
    computer cannot load, with no way to pick another.

A stand-in LM Studio, the real serve.py, the real page.

Run: python3 scripts/test_lm_studio_can_be_the_office_brain.py
"""
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from drivers.local_http import LMStudioDriver  # noqa: E402

FAILS = []
EMBED, BIG, GOOD, OTHER = 'text-embedding-nomic', 'big-70b', 'google/gemma-3-4b', 'qwen/qwen3-8b'


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)[:400]) if not cond else ''))
    if not cond:
        FAILS.append(name)


class Fake(http.server.BaseHTTPRequestHandler):
    on, native, asked = True, True, []
    rows = [(EMBED, 'embeddings', 'not-loaded'), ('secret-vectors', 'embeddings', 'loaded'),
            (BIG, 'llm', 'not-loaded'), (GOOD, 'vlm', 'loaded'), (OTHER, 'llm', 'not-loaded')]

    def log_message(self, *a):
        pass

    def _json(self, code, body):
        out = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        if not Fake.on:
            return self.connection.close()
        if self.path == '/v1/models':
            return self._json(200, {'data': [{'id': r[0]} for r in Fake.rows]})
        if self.path == '/api/v0/models' and Fake.native:
            return self._json(200, {'data': [{'id': i, 'type': t, 'state': s} for i, t, s in Fake.rows]})
        # What LM Studio really does with a path it does not know: a 200.
        return self._json(200, {'error': 'Unexpected endpoint or method.'})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        if not Fake.on:
            return self.connection.close()
        Fake.asked.append(body['model'])
        if body['model'] == BIG:
            return self._json(400, {'error': {'message': 'Failed to load model "big-70b". Error: insufficient system resources.'}})
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"content":"ready"}}]}\n\ndata: [DONE]\n\n')
        return None


def driver_half(base):
    d = LMStudioDriver(base_url=base)
    det = d.detect(probe_version=True)
    check('the loaded model is offered first, and only ones that can chat',
          det['models'] == [GOOD, BIG, OTHER], det['models'])
    check('Home gets the same order', d.list_models() == [GOOD, BIG, OTHER], d.list_models())
    Fake.native = False
    check('an LM Studio without the native list still lists its models',
          d.detect(probe_version=True)['models'] == ['secret-vectors', BIG, GOOD, OTHER])
    Fake.native = True


NODE = r"""
const src = require('fs').readFileSync('ui/connect.jsx', 'utf8').replace(/^import .*$/gm, '').replace(/^export /gm, '');
const C = new Function('React', 'CafresoHQClient', src.slice(0, src.indexOf('function Step(')) + '\nreturn { trialFailure, settingsForAI, officeAI };')({}, {});
const base = { provider: 'hermes', ceoModel: 'inherit', claudecodeModel: 'sonnet', codexModel: 'x', anthropicModel: 'a', googleModel: 'g' };
const round = m => C.officeAI({ ...base, ...C.settingsForAI(m) });
const all = ['lmstudio:google/gemma-3-4b', 'ollama:qwen3:8b', 'claudecode:opus', 'codex:gpt-5', 'anthropic:claude-opus-5-5', 'google:gemini-2.5-pro', 'openrouter:openrouter/free', 'hermes:hermes-agent'];
console.log(JSON.stringify({ all, back: all.map(round), fresh: C.officeAI(base),
  big: C.trialFailure('LM Studio 400: Failed to load model. Error: insufficient system resources.', 'lmstudio:x'),
  dead: C.trialFailure('Failed to fetch', 'lmstudio:x') }));
"""


def chosen_half(base):
    """The office was set up with a model (Cafreso Linux does this). Home starts jobs on the first
    one offered, and which model is in memory changes, so the chosen one always leads."""
    d = LMStudioDriver(base_url=base)
    before = os.environ.pop('LMSTUDIO_MODEL', None)
    try:
        for native in (True, False):
            Fake.native = native
            os.environ['LMSTUDIO_MODEL'] = OTHER
            check(f'the chosen model leads, though another is in memory (native list: {native})',
                  (d.list_models() or [''])[0] == OTHER, d.list_models())
            check('and in what the front desk is told',
                  (d.detect(probe_version=True)['models'] or [''])[0] == OTHER)
            os.environ['LMSTUDIO_MODEL'] = 'not/here'
            check('one that is not there is never offered', 'not/here' not in d.list_models())
    finally:
        Fake.native = True
        os.environ.pop('LMSTUDIO_MODEL', None)
        if before is not None:
            os.environ['LMSTUDIO_MODEL'] = before


def rules_half():
    p = subprocess.run(['node', '-e', NODE], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if p.returncode:
        return check('the page rules run', False, p.stderr[-400:])
    o = json.loads(p.stdout)
    check('whatever is chosen is what Settings then shows', o['back'] == o['all'], o['back'])
    check('a new office has chosen nothing', o['fresh'] == '', o['fresh'])
    check('a model that will not fit says so', 'too big' in o['big'], o['big'])
    check('LM Studio is never told to sign in', 'sign' not in o['dead'] and 'server' in o['dead'], o['dead'])


def load(name):
    spec = importlib.util.spec_from_file_location(name[:-3], ROOT / 'scripts' / name)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def browser_half(root):
    S = load('test_a_coworker_signs_in_with_the_subscription_you_already_pay_for.py')
    A = load('test_an_ai_connects_in_one_click.py')
    H = S.H
    if H.find_chrome() is None or not (ROOT / 'dist-ui' / 'manifest.json').exists():
        print('  SKIPPED — no headless browser, or the UI is not built')
        return
    real_popen = subprocess.Popen

    def popen(cmd, *a, **k):    # that suite points LM Studio at a dead port
        if k.get('env') and 'CAFRESOHQ_LMSTUDIO_URL' in k['env']:
            k['env']['CAFRESOHQ_LMSTUDIO_URL'] = root + '/v1'
        return real_popen(cmd, *a, **k)

    Fake.on = False
    A.subprocess.Popen = popen
    try:
        office = A.Office('http://127.0.0.1:9', False)
    finally:
        A.subprocess.Popen = real_popen
    proc = ws = None
    say = lambda sel: "((document.querySelector(%s) || {}).innerText || '')" % json.dumps(sel)  # noqa: E731
    try:
        real, H.press_escape = H.press_escape, lambda _ws: None
        try:
            proc, ws = S.open_office(office.base)
        finally:
            H.press_escape = real
        H.wait_for(ws, "!!document.querySelector('.connect-ai')", 30, 'the connect step')
        H.evaluate(ws, "(() => { const b = [...document.querySelectorAll('.connect-head')].find(x => x.innerText.includes('Run on this computer')); if (b.getAttribute('aria-expanded') !== 'true') b.click(); return 1; })()")
        H.wait_for(ws, say('.connect-ai') + ".includes('Start server')", 10, 'how to turn the server on')
        check('with its server off, LM Studio is named, with the switch to turn on', True)

        # The server comes on, and Settings makes it the office brain.
        Fake.on = True
        H.evaluate(ws, "document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 's', bubbles: true })) && 1")
        pick = '[data-office-brain] select'
        H.wait_for(ws, "!!document.querySelector(%s)" % json.dumps(pick), 15, 'the office brain picker')
        H.wait_for(ws, "[...document.querySelectorAll(%s)].some(o => o.value === 'lmstudio:%s')" % (json.dumps(pick + ' option'), GOOD), 15, 'LM Studio in the picker')

        def choose(model):
            H.evaluate(ws, "(() => { const s = document.querySelector(%s); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(s, %s); s.dispatchEvent(new Event('change', { bubbles: true })); return 1; })()" % (json.dumps(pick), json.dumps('lmstudio:' + model)))
        kept = "(JSON.parse(localStorage.getItem('cafresohq_client_v1') || '{}').lmstudioModel || '')"
        choose(BIG)
        H.wait_for(ws, say('[data-office-brain]') + ".includes('too big')", 15, 'the refusal')
        check('a model that cannot load is not made the brain', H.evaluate(ws, kept) == '')
        choose(GOOD)
        H.wait_for(ws, say('[data-office-brain]') + ".includes('is your office brain now')", 15, 'the switch')
        check('one that answers is', H.evaluate(ws, kept) == GOOD and Fake.asked[-1] == GOOD, Fake.asked)
    except Exception as e:  # noqa: BLE001
        check('LM Studio is made the office brain in the page', False, e)
    finally:
        if proc:
            proc.kill()
        office.close()


def main():
    print('LM Studio can be the office brain')
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    root = f'http://127.0.0.1:{srv.server_address[1]}'
    driver_half(root + '/v1')
    chosen_half(root + '/v1')
    rules_half()
    browser_half(root)
    print()
    print(f'{len(FAILS)} FAILED — ' + ', '.join(FAILS) if FAILS else 'all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
