#!/usr/bin/env python3
"""An AI counts as connected only when it answers.

A clean install of 1.0.0 (2026-12-16) said "Hermes · Ready" and answered every
message with "No LLM provider configured": the gateway was up and had no model
behind it. Ollama with nothing downloaded and a mistyped key looked ready too.

Pinned here: Hermes's needsBrain, both readiness rules, a saved key outliving
the process that saved it, and the connect step's verdicts (ui/connect.jsx).

Run: python3 scripts/test_an_ai_counts_as_connected_only_when_it_answers.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)) if not cond else ''))
    if not cond:
        FAILS.append(name)


KEYS = ('OPENROUTER_API_KEY', 'GROQ_API_KEY', 'GOOGLE_API_KEY', 'GEMINI_API_KEY')


def hermes_half():
    for k in KEYS:
        os.environ.pop(k, None)
    home = Path(tempfile.mkdtemp(prefix='hq-needs-'))
    os.environ['HERMES_HOME'] = str(home)
    from drivers import hermes
    from drivers.local_http import OpenRouterDriver

    def cfg(provider, base=''):
        (home / 'config.yaml').write_text(
            'model:\n  default: m\n' + (f'  provider: {provider}\n' if provider else '')
            + (f'  base_url: {base}\n' if base else '') + 'approvals:\n  mode: manual\n')

    check('no config at all: Hermes needs an AI', hermes.needs_brain())
    cfg('openrouter', 'https://openrouter.ai/api/v1')
    check('the config a clean install writes, with no key: still needs one', hermes.needs_brain())
    check('...and OpenRouter itself is not signed in', not OpenRouterDriver().detect()['authenticated'])
    (home / '.env').write_text('API_SERVER_KEY=x\nOPENROUTER_API_KEY=sk-or-saved12345\n')
    check('with the key saved: ready', not hermes.needs_brain())
    check('a saved key works after a restart, when the environment has none',
          OpenRouterDriver().api_key() == 'sk-or-saved12345')
    (home / '.env').write_text('OPENROUTER_API_KEY=\n')
    check('an emptied key is no key', hermes.needs_brain() and not OpenRouterDriver().api_key())
    cfg('lmstudio', 'http://localhost:1234/v1')
    check('a local backend needs no key', not hermes.needs_brain())
    cfg('nous')
    check('a provider set up outside this office is left alone', not hermes.needs_brain())


NODE = r"""
const fs = require('fs');
const strip = s => s.replace(/^import .*$/gm, '').replace(/^export /gm, '');
const hire = fs.readFileSync('modals/hire.jsx', 'utf8');
const a = hire.indexOf('const candidateReady = (d) => {');
const ready = new Function('FRONT_DESK', hire.slice(a, hire.indexOf('\n};', a) + 3) + '\nreturn candidateReady;')({});
const b = hire.indexOf('const realModel = ');
let shared = null;
const real = new Function('CafresoHQClient', hire.slice(b, hire.indexOf('\n};', b) + 3) + '\nreturn realModel;')({ managedBrain: () => shared });
const src = strip(fs.readFileSync('ui/connect.jsx', 'utf8'));
const pure = src.slice(0, src.indexOf('function Step('));
let reply = '', thrown = '', asked = null;
const client = { stream: async o => { asked = o; if (thrown) throw new Error(thrown); if (reply) o.onToken(reply); } };
const C = new Function('React', 'CafresoHQClient', pure + '\nreturn { aiName, trialFailure, tryAI, settingsForAI };')({}, client);
(async () => {
  const out = {};
  const h = x => !!ready({ id: 'hermes', detect: { installed: true, version: 'gateway up', ...x } });
  out.hermes = [h({ needsBrain: true }), h({ needsBrain: false }), h({})];
  const o = models => !!ready({ id: 'ollama', detect: { version: 'reachable', models } });
  out.ollama = [o([]), o(['qwen3:8b']), o(null)];
  const dr = m => [{ id: 'ollama', detect: { models: m } }, { id: 'lmstudio', detect: { models: m } }];
  out.real = [real('ollama:llama3.1', dr(['qwen3:8b'])), real('ollama:llama3.1', dr(['qwen3:8b', 'llama3.1:latest'])),
              real('ollama:llama3.1', dr(null)), real('claudecode:sonnet', []), real(null, [])];
  shared = { model: 'gemma' }; out.shared = real('lmstudio:local-model', dr(['x']));
  const t = async (r, e, m = 'openrouter:openrouter/free') => { reply = r; thrown = e || ''; return C.tryAI(m); };
  out.yes = await t('ready'); out.asked = asked.model;
  out.empty = await t('');
  out.warned = await t('\n⚠ Claude: not signed in', '', 'claudecode:sonnet');
  out.noProvider = await t('No LLM provider configured. Run `hermes model`', '', 'hermes:hermes-agent');
  out.badKey = await t('', 'OpenRouter 502: {"error": "that brain turned down the key — check it in the settings panel"}');
  out.limit = await t('', 'OpenRouter 502: that brain is rate-limiting us');
  out.settings = ['claudecode:sonnet', 'ollama:qwen3:8b', 'hermes:hermes-agent', 'openrouter:openrouter/free'].map(C.settingsForAI);
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack); process.exit(1); });
"""


def office_half():
    p = subprocess.run(['node', '-e', NODE], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if p.returncode:
        check('the office half runs', False, p.stderr[-600:])
        return
    o = json.loads(p.stdout.strip().splitlines()[-1])
    check('a Hermes with no AI model is not offered as ready', o['hermes'] == [False, True, True], o['hermes'])
    check('an Ollama with nothing downloaded is not ready', o['ollama'] == [False, True, True], o['ollama'])
    check('a hire gets a model this machine has',
          o['real'] == ['ollama:qwen3:8b', 'ollama:llama3.1:latest', 'ollama:llama3.1', 'claudecode:sonnet', None], o['real'])
    check('the shared Cafreso GPU keeps its own model', o['shared'] == 'lmstudio:local-model', o['shared'])
    check('an answer is a yes, asked of the model being connected',
          o['yes']['ok'] and o['asked'] == 'openrouter:openrouter/free', o['yes'])
    check('silence is a no', not o['empty']['ok'])
    check('a warning printed in place of an answer is a no, and says to sign in',
          not o['warned']['ok'] and 'not signed in' in o['warned']['reason'], o['warned'])
    check("Hermes's own \"no provider\" text is a no",
          not o['noProvider']['ok'] and 'no AI model' in o['noProvider']['reason'], o['noProvider'])
    check('a refused key says so', 'key was not accepted' in o['badKey']['reason'], o['badKey'])
    check('a limit is not called a bad key', 'limit' in o['limit']['reason'] and 'key' not in o['limit']['reason'], o['limit'])
    s = o['settings']
    check('the chief of staff moves onto the connected AI',
          s[0]['provider'] == 'claudecode' and s[1]['ollamaModel'] == 'qwen3:8b'
          and s[2]['hermesVerified'] and s[3]['ceoModel'] == 'openrouter:openrouter/free', s)


def main():
    print('an AI counts as connected only when it answers')
    hermes_half()
    office_half()
    stale = [f for f in ('claude-client.jsx', 'modals/hire.jsx', 'app/cast.jsx', 'drivers/hermes.py',
                         'drivers/local_http.py') if 'gpt-oss-120b:free' in (ROOT / f).read_text(encoding='utf-8')]
    check('nobody defaults to the free model OpenRouter retired', not stale, stale)
    print()
    print(f'{len(FAILS)} FAILED — ' + ', '.join(FAILS) if FAILS else 'all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
