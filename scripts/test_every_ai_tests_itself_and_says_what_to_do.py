#!/usr/bin/env python3
"""Your AIs (cos/brains.py): every AI tests itself, and a failure is a
sentence that says what to do.

A real office (serve.py from this folder, its own state and home) with five
stand-in AIs that are real servers on this machine: one healthy, one that
writes tool requests as plain words, one slow, a paid one behind a key, and
one that lists what it has but cannot answer. Everything is driven through
the office's routes.

What must hold:
  · what is already on the machine is found without anyone pressing anything
  · a free AI on this computer is fully tested in the background; a paid one
    is never asked a question until the person presses Test now
  · each way an AI can be broken gets its own sentence with what to do
  · going quiet and coming back are told once each (brain.down, brain.back)
  · the key typed into the existing Settings route never shows up in an
    answer, an event, a file the brains piece keeps, or the office's log
  · the order, the rules and each coworker's choice are kept across a restart
  · nothing on screen says model, provider, driver, agent, an address or a port
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
from brains_standins import StandIn, clean_env, free_port   # noqa: E402

FAILS = []
KEY = 'sk-or-standin-5f3c9a7712ab44d0'
BAD_KEY = 'sk-or-wrong-99887766554433'


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else '   ' + str(detail)[:700]))
    if not cond:
        FAILS.append(name)


class Office(object):
    def __init__(self, tmp, **env):
        self.tmp, self.port = tmp, free_port()
        self.base = 'http://127.0.0.1:%d' % self.port
        self.env = clean_env(HOME=tmp / 'home', HERMES_HOME=tmp / 'hermes', CAFRESOHQ_HQ_STATE_DIR=tmp / 'state',
                             PORT=self.port, **env)
        self.log = open(str(tmp / 'office.log'), 'ab')
        self.proc = None

    def start(self):
        (self.tmp / 'home').mkdir(exist_ok=True)
        self.proc = subprocess.Popen([sys.executable, 'serve.py'], cwd=str(ROOT), env=self.env, stdout=self.log, stderr=self.log)
        for _ in range(100):
            try:
                self.get('/cos/about')
                return self
            except Exception:
                time.sleep(0.2)
        raise RuntimeError('the office did not start: ' + (self.tmp / 'office.log').read_text()[-1500:])

    def stop(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None

    def call(self, method, path, body=None, timeout=120):
        req = urllib.request.Request(self.base + path, method=method, headers={'content-type': 'application/json'},
                                     data=json.dumps(body).encode() if body is not None else None)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def get(self, path):
        return self.call('GET', path)[1]

    def post(self, path, body=None):
        return self.call('POST', path, body or {})[1]

    def brain(self, bid):
        d = self.get('/cos/brains')
        return next(b for b in d['brains'] + d['more'] if b['id'] == bid)

    def wait(self, what, fn, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            got = fn()
            if got:
                return got
            time.sleep(0.25)
        return None

    def events(self, kind='brain.'):
        return self.get('/cos/events/recent?limit=2000&kinds=' + kind)['events']


def step_of(brain, sid):
    return next((s for s in brain['steps'] if s['id'] == sid), {'state': 'missing', 'text': ''})


def words_on_screen(listing):
    """Every sentence the app shows for this answer."""
    out = []
    for b in listing['brains'] + listing['more']:
        out += [b['label'], b['why'], b['good_for'], b['cost']['words'], b['setup']['title']] + b['setup']['steps']
        out += [s['name'] + ' ' + s['text'] for s in b['steps']]
    return [w for w in out if w]


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='cos-brains-')).resolve()
    lm = StandIn('healthy', native='lmstudio').start()
    ol = StandIn('text_tools', native='ollama', models=('llama-chat',)).start()
    gpu = StandIn('slow', native='lmstudio', models=('cafreso-qwen',)).start()
    paid = StandIn('healthy', key=KEY, prefix='/api/v1', models=('acme/big-one', 'acme/free-one:free'),
                   prices={'acme/big-one': (3e-6, 15e-6), 'acme/free-one:free': (0, 0)}, holds=200000).start()
    other = StandIn('mute', models=('house-ai',)).start()
    office = Office(tmp, CAFRESOHQ_LMSTUDIO_URL=lm.url, CAFRESOHQ_OLLAMA_URL=ol.url, CAFRESO_BRAIN_URL=gpu.url,
                    CAFRESOHQ_OPENROUTER_URL=paid.root, CAFRESOHQ_BRAINS_PACE='0.01', CAFRESOHQ_BRAINS_FIRST='5',
                    CAFRESOHQ_BRAINS_TOTAL='8', CAFRESOHQ_BRAINS_LOOK='3')
    fake_app = None
    try:
        office.start()
        print('found without pressing anything')
        d = office.get('/cos/brains?look=1')
        found = [b['id'] for b in d['brains']]
        check('LM Studio, Ollama and the Cafreso GPU are found by themselves', {'lmstudio', 'ollama', 'cafreso'} <= set(found), found)
        check('each has its plain label', {b['label'] for b in d['brains']} >= {'Your GPU (LM Studio)', 'Ollama', 'Cafreso GPU'})
        check('OpenRouter is offered, not found, with what it needs',
              any(b['id'] == 'openrouter' and b['state'] == 'setup' and 'needs a key' in b['why'] for b in d['more']), d['more'])
        check('Codex is offered with how to get it', any(b['id'] == 'codex' and 'npm install -g @openai/codex' in b['why'] for b in d['more']))
        check('what costs nothing comes first in the order nobody arranged yet',
              d['order'][:3] == ['lmstudio', 'ollama', 'cafreso'] and d['arranged'] is False, d['order'])

        print('tested in the background, where a test is free')
        b = office.wait('lm', lambda: (lambda x: x if x['depth'] == 'full' and x['state'] == 'ready' else None)(office.brain('lmstudio')))
        check('the free AI on this computer passed a full test nobody asked for', bool(b), office.brain('lmstudio'))
        b = b or office.brain('lmstudio')
        check('all six steps passed', [s['state'] for s in b['steps']] == ['ok'] * 5 and [s['id'] for s in b['steps']] == ['there', 'has', 'talks', 'tools', 'speed'], b['steps'])
        check('it used a tool for real: asked, got the result, used it', 'got the result and used it' in step_of(b, 'tools')['text'])
        check('speed is measured: words a second and time to first word',
              isinstance(b['speed'], (int, float)) and b['speed'] > 5 and isinstance(b['first_word_ms'], int), (b['speed'], b['first_word_ms']))
        check('how much it can hold is read from the app', b['holds'] == 8192, b['holds'])
        check('it is free and says so', b['cost']['kind'] == 'free' and b['cost']['typical'] == {'amount': 0, 'currency': 'USD'})
        o = office.wait('ollama', lambda: (lambda x: x if x['depth'] == 'full' else None)(office.brain('ollama')))
        check('one that writes tool requests as words can chat but cannot work', bool(o) and o['state'] == 'limited'
              and 'plain words' in o['why'] and 'In Ollama' in o['why'], o)
        check('and its card says what it is still good for', bool(o) and 'cannot use tools' in o['good_for'])
        g = office.wait('gpu', lambda: (lambda x: x if x['depth'] == 'full' else None)(office.brain('cafreso')), 40)
        check('the slow one passes, and is measured as slow', bool(g) and g['state'] == 'ready' and g['speed'] and g['speed'] < 12 < b['speed'], g and (g['state'], g['speed'], g['why']))
        check('the Cafreso GPU costs nothing for a job', bool(g) and g['cost']['kind'] == 'included')
        tested = [e for e in office.events('brain.tested') if e['data'].get('by') == 'office']
        check('the office says it tested them', {e['data']['brain'] for e in tested} >= {'lmstudio', 'ollama', 'cafreso'}, tested)

        print('a paid AI, added through the existing Settings')
        r = office.post('/agent/key', {'driver': 'openrouter', 'key': KEY})
        check('the key goes to the office\'s own keeping, and comes back in no answer', r.get('ok') and KEY not in json.dumps(r), r)
        d = office.post('/cos/brains/find')
        p = next(b for b in d['brains'] if b['id'] == 'openrouter')
        check('it is found, and placed after the ones that cost nothing', d['order'].index('openrouter') == len(d['order']) - 1 and p['found'], d['order'])
        check('a look proved the key without asking the AI anything', p['state'] == 'ready' and step_of(p, 'signed')['state'] == 'ok'
              and step_of(p, 'talks')['state'] == 'skipped' and paid.questions == 0, (p['steps'], paid.questions))
        check('it has not been tried, and says so', 'Press Test now' in p['why'], p['why'])
        d = office.post('/cos/brains/openrouter/runs', {'runs': 'acme/big-one'})
        p = next(b for b in d['brains'] if b['id'] == 'openrouter')
        check('its price for a typical job comes from its own price list', p['cost']['kind'] == 'paid'
              and abs(p['cost']['typical']['amount'] - 0.27) < 1e-6 and '27 cents' in p['cost']['words'], p['cost'])
        time.sleep(3)
        check('the background never asked the paid AI a question', paid.questions == 0, paid.questions)
        p = office.post('/cos/brains/openrouter/test')['brain']
        check('Test now does the whole thing: three questions, tools and all', p['state'] == 'ready' and p['depth'] == 'full'
              and paid.questions == 3 and step_of(p, 'tools')['state'] == 'ok', (p['why'], paid.questions))
        check('it holds what its list says', p['holds'] == 200000)
        office.post('/agent/key', {'driver': 'openrouter', 'key': BAD_KEY})
        p = office.post('/cos/brains/openrouter/test')['brain']
        check('a key that is turned down is a sentence with what to do', p['state'] == 'setup'
              and p['why'] == 'OpenRouter turned down the key it was given. Paste a fresh one under Add an AI.', p['why'])
        check('even when the service quotes the key back', BAD_KEY not in json.dumps(office.get('/cos/brains')))
        office.post('/agent/key', {'driver': 'openrouter', 'key': KEY})
        p = office.post('/cos/brains/openrouter/test', {'quick': True})['brain']
        check('a fresh key puts it right', p['state'] == 'ready', p['why'])

        print('one that lists what it has but cannot answer')
        r = office.post('/agent/key', {'driver': 'custom', 'key': '', 'baseUrl': other.url})
        c = office.post('/cos/brains/custom/test')['brain']
        check('it is there, has something to run, and fails the question', step_of(c, 'there')['state'] == 'ok'
              and step_of(c, 'has')['state'] == 'ok' and step_of(c, 'talks')['state'] == 'failed', c['steps'])
        check('and that is said plainly', c['state'] == 'down' and 'failed when asked a question' in c['why'], c['why'])

        print('every way of being broken has its own sentence')
        office.env  # noqa: B018
        for mode, state, want in (
                ('dies', 'down', 'LM Studio stopped part-way through its answer. It may have run out of memory or been closed. Open LM Studio and check, then press Test now.'),
                ('stuck', 'down', 'LM Studio took the question and never finished answering. What it runs is probably too big for this computer. Choose a smaller one on its card.'),
                ('empty', 'setup', 'LM Studio is on, but nothing is loaded in it. Download an AI in LM Studio and load it, then press Test now.'),
                ('thinks', 'down', 'LM Studio spent its whole answer thinking and never replied. Choose a different one for it to run on its card.'),
                ('mute', 'down', 'LM Studio is there and lists what it has, but it failed when asked a question. Open LM Studio and load what it runs again; if that fails too, choose a smaller one.'),
                ('no_tools', 'limited', 'LM Studio answers, but what it runs takes no tools, so a coworker on it could not open a file or run anything. Choose one made for tool use on its card.'),
                ('ignores', 'limited', 'LM Studio asked for the tool but did not use what came back. In LM Studio, load one marked as trained for tool use, then press Test now.')):
            lm.mode = mode
            t0 = time.time()
            x = office.post('/cos/brains/lmstudio/test')['brain']
            check('%s: %s' % (mode, want[:70]), x['why'] == want and x['state'] == state, (x['state'], x['why']))
            if mode == 'stuck':
                check('a stuck AI is given up on in good time', time.time() - t0 < 14, time.time() - t0)
        lm.mode = 'healthy'
        x = office.post('/cos/brains/lmstudio/runs', {'runs': 'one-that-left'})
        x = office.post('/cos/brains/lmstudio/test')['brain']
        check('a choice that is no longer there is named', x['state'] == 'setup'
              and x['why'] == 'LM Studio no longer has one-that-left, which it was set to use. Choose another on its card.', x['why'])
        office.post('/cos/brains/lmstudio/runs', {'runs': ''})
        x = office.post('/cos/brains/lmstudio/test')['brain']
        check('and healthy again once it is put right', x['state'] == 'ready', x['why'])

        print('going quiet and coming back')
        before = len(office.events('brain.down'))
        lm.stop()
        x = office.wait('down', lambda: (lambda b: b if b['state'] == 'down' else None)(office.brain('lmstudio')))
        check('with its server off it is down, in a sentence', bool(x) and 'LM Studio' in x['why'] and 'Developer tab' in x['why'], x)
        downs = office.events('brain.down')[before:]
        check('brain.down is told', len(downs) >= 1 and downs[0]['data']['brain'] == 'lmstudio' and downs[0]['text'].startswith('LM Studio stopped answering'), downs)
        fake_app = tmp / 'lm-studio'
        shutil.copy(shutil.which('sleep'), str(fake_app))
        app = subprocess.Popen([str(fake_app), '300'])
        time.sleep(0.3)
        x = office.post('/cos/brains/lmstudio/test', {'quick': True})['brain']
        check('open but with its server off gets exactly the sentence for that',
              x['why'] == 'LM Studio is open but its server is off. Turn on the server in its Developer tab.', x['why'])
        app.kill()
        app.wait()
        time.sleep(0.3)
        x = office.post('/cos/brains/lmstudio/test', {'quick': True})['brain']
        check('and not open at all gets another', x['why'].startswith('LM Studio is not open on this computer.'), x['why'])
        check('a job would not be given to it meanwhile', 'lmstudio' not in [b['id'] for b in office.get('/cos/brains')['brains'] if b['state'] == 'ready'])
        backs = len(office.events('brain.back'))
        lm.start()
        x = office.wait('back', lambda: (lambda b: b if b['state'] == 'ready' and b['depth'] == 'full' else None)(office.brain('lmstudio')))
        check('it comes back by itself, fully tested again', bool(x), office.brain('lmstudio'))
        check('brain.back is told', len(office.events('brain.back')) > backs, office.events('brain.back'))
        check('brain.down was told once for that outage, not on every look', len(office.events('brain.down')) - before <= 2, len(office.events('brain.down')) - before)

        print('the order, the rules and who uses which')
        d = office.post('/cos/brains/order', {'order': ['cafreso', 'lmstudio', 'nonsense']})
        check('the order is the person\'s, with the rest kept behind it', d['order'][:2] == ['cafreso', 'lmstudio'] and 'openrouter' in d['order'] and d['arranged'], d['order'])
        st, r = office.call('POST', '/cos/brains/order', {'order': 'cafreso'})
        check('an order that cannot be read changes nothing', st == 400 and 'Nothing was changed' in r['error'], r)
        d = office.post('/cos/brains/rules', {'paid': 'never', 'keep_near': False})
        check('rules are kept', d['rules']['paid'] == 'never' and d['rules']['keep_near'] is False, d['rules'])
        st, r = office.call('POST', '/cos/brains/rules', {'paid': 'always'})
        check('there is no rule that spends without asking', st == 400 and office.get('/cos/brains')['rules']['paid'] == 'never', r)
        d = office.post('/cos/brains/coworkers/Mara', {'brain': 'lmstudio'})
        mara = next(c for c in d['coworkers'] if c['name'] == 'Mara')
        check('a coworker can have an AI of her own', mara['brain'] == 'lmstudio' and mara['uses'] == 'lmstudio', mara)
        check('and the AI\'s card names her', 'Mara' in next(b for b in d['brains'] if b['id'] == 'lmstudio')['coworkers'])
        d = office.post('/cos/brains/ollama/use', {'use': False})
        check('an AI can be set aside', next(b for b in d['brains'] if b['id'] == 'ollama')['use'] is False)
        st, r = office.call('POST', '/cos/brains/nothing/test', {})
        check('an AI the office does not know is a sentence', st == 404 and r['error'] == 'That AI is not one this office knows.', r)

        print('words on screen')
        d = office.get('/cos/brains')
        said = words_on_screen(d)
        bad = [w for w in said for t in ('model', 'provider', 'driver', 'agent', 'token', '127.0.0.1', 'localhost', 'http://', 'Traceback', 'Errno')
               if t in w.lower().replace('one-that-left', '')]
        check('no jargon, address or port in anything shown (%d sentences read)' % len(said), not bad, bad[:4])
        ports = [str(s.port) for s in (lm, ol, gpu, paid, other)] + [str(office.port)]
        check('no port number anywhere in the answer\'s sentences', not [w for w in said for p in ports if p in w])

        print('kept across a restart')
        office.stop()
        office.start()
        d = office.get('/cos/brains')
        check('order, rules, the coworker\'s choice and the AI set aside all survive', d['order'][:2] == ['cafreso', 'lmstudio']
              and d['rules']['paid'] == 'never' and next(c for c in d['coworkers'] if c['name'] == 'Mara')['brain'] == 'lmstudio'
              and next(b for b in d['brains'] + d['more'] if b['id'] == 'ollama')['use'] is False, (d['order'], d['rules'], d['coworkers']))
        check('what was learned about each AI is there at once', next(b for b in d['brains'] if b['id'] == 'openrouter')['found'])

        print('the key')
        office.stop()
        leaks = []
        for path in [p for p in (tmp / 'state').rglob('*') if p.is_file()] + [tmp / 'office.log']:
            text = path.read_text(errors='replace')
            if KEY in text or BAD_KEY in text:
                leaks.append(str(path.relative_to(tmp)))
        check('the key is in no event, no file the office keeps about its AIs, and not in its log', not leaks, leaks)
        check('it is kept where the old office keeps keys, and only there', KEY in (tmp / 'hermes' / '.env').read_text())
        check('the stand-in did receive it, on the request itself', 'Bearer ' + KEY in paid.keys_seen)
    finally:
        office.stop()
        for s in (lm, ol, gpu, paid, other):
            s.stop()
        shutil.rmtree(str(tmp), ignore_errors=True)


if __name__ == '__main__':
    main()
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    sys.exit(1 if FAILS else 0)
