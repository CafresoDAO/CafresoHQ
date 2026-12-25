#!/usr/bin/env python3
"""Your AIs (cos/brains.py): the choice of AI for a job, and of the next one
when it goes quiet. The calls the runtime makes: pick, next_after, healthy.

Four stand-in AIs that are real servers on this machine (two free ones on
this computer, the Cafreso GPU, and a paid one behind a key), the real
drivers, the real kernel and its doors.

What must hold:
  · a job starts on the first healthy AI in the person's order, or on the
    coworker's own when she has one
  · when that AI is down the job starts on the next, and the office says so
  · a new job never starts spending because a free AI was down
  · a job only moves from a free AI to a paid one after the person says yes
    to a spend door; no, silence, a rule of "never", or nobody to ask all
    mean it does not move
  · work that began on this computer stays on it unless the person lifts that
  · an AI that just failed a job is rested, not offered again straight away
"""
import os
import pathlib
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
from brains_standins import StandIn, clean_env      # noqa: E402

FAILS = []
KEY = 'sk-or-standin-77aa01bb22cc33dd'


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else '   ' + str(detail)[:600]))
    if not cond:
        FAILS.append(name)


class Asks(object):
    """Stands in for the office's approval tray: the person, answering."""

    def __init__(self):
        self.entries = []
        self.answer = None          # True, False, or None for silence

    def new(self, payload):
        e = dict(payload, id='ce_%d' % len(self.entries), decision=None, reason='', event=threading.Event())
        self.entries.append(e)
        if self.answer is not None:
            def go():
                time.sleep(0.15)
                e['decision'] = 'allow' if self.answer else 'deny'
                e['event'].set()
            threading.Thread(target=go, daemon=True).start()
        return e

    def drop(self, _aid):
        pass


tmp = pathlib.Path(tempfile.mkdtemp(prefix='cos-brains-pick-')).resolve()
lm = StandIn('healthy', native='lmstudio').start()
ol = StandIn('healthy', native='ollama', models=('qwen3:8b',)).start()
gpu = StandIn('healthy', native='lmstudio', models=('cafreso-qwen',)).start()
paid = StandIn('healthy', key=KEY, prefix='/api/v1', models=('acme/big-one',), prices={'acme/big-one': (3e-6, 15e-6)}).start()
os.environ.clear()
os.environ.update(clean_env(HOME=tmp / 'home', HERMES_HOME=tmp / 'hermes', CAFRESOHQ_LMSTUDIO_URL=lm.url,
                            CAFRESOHQ_OLLAMA_URL=ol.url, CAFRESO_BRAIN_URL=gpu.url, CAFRESOHQ_OPENROUTER_URL=paid.root,
                            CAFRESOHQ_BRAINS_QUIET='0', CAFRESOHQ_BRAINS_PACE='0.01', CAFRESOHQ_BRAINS_LOOK='2'))
(tmp / 'home').mkdir()
import cos                                  # noqa: E402
import drivers                              # noqa: E402
from cos import brains                      # noqa: E402

drivers.hermes.save_office_key('OPENROUTER_API_KEY', KEY)
asks = Asks()
k = cos.Kernel(str(tmp / 'state'), cos.Office(drivers=drivers, new_approval=asks.new, drop_approval=asks.drop)).load(('doors', 'brains'))


def fell(since=0):
    return k.bus.recent(kinds='brain.fell_back')[since:]


def look():
    brains.find(k)


def rested():
    time.sleep(3.2)         # the longest rest at this test's pace
    look()


try:
    check('the piece loaded', 'brains' in k.pieces and not k.problems, k.problems)
    brains.find(k)
    k.call('POST', '/cos/brains/openrouter/runs', body={'runs': 'acme/big-one'})
    for b in ('lmstudio', 'ollama', 'cafreso', 'openrouter'):
        brains.test(k, b)
    ids = [b['id'] for b in brains.healthy(k)]
    check('healthy() lists what can take a job, free first, paid last', ids == ['lmstudio', 'ollama', 'cafreso', 'openrouter'], ids)

    print('starting a job')
    p = brains.pick(k)
    check('pick gives the first healthy AI as the contract says', (p['driver'], p['model'], p['label']) == ('lmstudio', 'qwen3-8b-tools', 'Your GPU (LM Studio)') and p['healthy'], p)
    check('the driver it names is one a job can be started on', drivers.get(p['driver']) is not None and drivers.get(brains.pick(k, want='cafreso')['driver']) is not None)
    check('the Cafreso GPU is its own driver at its own address', drivers.get(brains.pick(k, want='cafreso')['driver']).base_url() == gpu.url)
    check('an AI asked for by name is used', brains.pick(k, want='ollama')['id'] == 'ollama' and brains.pick(k, want={'driver': 'openrouter', 'model': 'x/y'})['model'] == 'x/y')
    k.call('POST', '/cos/brains/coworkers/Kai', body={'brain': 'openrouter'})
    check('a coworker\'s own AI comes first for her, paid or not', brains.pick(k, coworker='Kai')['id'] == 'openrouter' and brains.pick(k, coworker='Mara')['id'] == 'lmstudio')

    lm.stop()
    look()
    n = len(fell())
    p = brains.pick(k, coworker='Mara')
    check('with the first one down, a job starts on the next', p['id'] == 'ollama' and p['healthy'], p)
    said = fell(n)
    check('and the office says so, once', len(said) == 1 and said[0]['text'] == 'Mara\'s job starts on Ollama, because Your GPU (LM Studio) is not answering.'
          and said[0]['coworker'] == 'Mara' and said[0]['data']['instead_of'] == 'lmstudio', said)

    ol.stop()
    look()
    p = brains.pick(k)
    check('work that began on this computer does not start elsewhere by itself', p['id'] == 'lmstudio' and p['healthy'] is False and p['why'], p)
    k.call('POST', '/cos/brains/rules', body={'keep_near': False})
    p = brains.pick(k)
    check('with that rule lifted it starts on the Cafreso GPU, which costs nothing', p['id'] == 'cafreso' and p['healthy'], p)
    gpu.stop()
    look()
    n_asks = len(asks.entries)
    p = brains.pick(k)
    check('a new job never starts on a paid AI because the free ones were down', p['id'] == 'lmstudio' and p['healthy'] is False, p)
    check('and nobody was asked: pick never blocks', len(asks.entries) == n_asks)

    print('moving a job that is under way')
    lm.start()
    ol.start()
    gpu.start()
    look()
    n = len(fell())
    nxt = brains.next_after(k, brains.pick(k), coworker='Mara', job='job_1')
    check('from one free AI to the next: no question asked', nxt and nxt['id'] == 'ollama' and len(asks.entries) == n_asks, nxt)
    said = fell(n)
    check('brain.fell_back says who moved where', len(said) == 1 and said[0]['text'] == 'Mara\'s job moved from Your GPU (LM Studio) to Ollama.'
          and said[0]['job'] == 'job_1', said)
    check('the AI that failed the job is rested even though it still looks fine', brains.pick(k)['id'] == 'ollama'
          and 'lmstudio' not in [b['id'] for b in brains.healthy(k)])
    brains.report(k, 'lmstudio', True)
    check('and is back the moment a job reports it worked', brains.pick(k)['id'] == 'lmstudio')

    ol.stop()
    gpu.stop()
    look()
    asks.answer = True
    n = len(fell())
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara', job='job_2')
    door = asks.entries[-1] if asks.entries else {}
    check('before a job moves from a free AI to a paid one, the person is asked', len(asks.entries) == n_asks + 1 and door.get('tool') == 'door:spend', door)
    check('the card says who, which AI, and what it costs', door.get('summary') == 'Let Mara carry on with OpenRouter, which is paid by use'
          and '27 cents' in door['input']['detail'] and abs(door['input']['amount'] - 0.27) < 1e-6 and door['input']['currency'] == 'USD', door.get('input'))
    check('a yes moves the job', nxt and nxt['id'] == 'openrouter' and nxt['driver'] == 'openrouter' and nxt['model'] == 'acme/big-one', nxt)
    check('and that is told', len(fell(n)) == 1 and 'to OpenRouter' in fell(n)[0]['text'])
    brains.report(k, 'lmstudio', True)

    asks.answer = False
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara', job='job_3')
    check('a no leaves the job where it is', nxt is None and len(asks.entries) == n_asks + 2, nxt)
    brains.report(k, 'lmstudio', True)

    asks.answer = None
    stop = threading.Event()
    threading.Timer(0.6, stop.set).start()
    t0 = time.time()
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara', job='job_4', stop=stop)
    check('a job that is stopped while the card waits does not move, and does not hang', nxt is None and time.time() - t0 < 6, (nxt, time.time() - t0))
    brains.report(k, 'lmstudio', True)

    k.call('POST', '/cos/brains/rules', body={'paid': 'never'})
    n_now = len(asks.entries)
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara')
    check('with the rule "never", nothing is asked and nothing is spent', nxt is None and len(asks.entries) == n_now, nxt)
    k.call('POST', '/cos/brains/rules', body={'paid': 'ask'})
    brains.report(k, 'lmstudio', True)

    doors_piece = k.pieces.pop('doors')
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara')
    check('with nobody to ask, the answer is no', nxt is None, nxt)
    k.pieces['doors'] = doors_piece
    brains.report(k, 'lmstudio', True)

    ol.start()
    look()
    n_now = len(asks.entries)
    nxt = brains.next_after(k, 'openrouter', coworker='Kai')
    check('from a paid AI to a free one: no question', nxt and nxt['id'] == 'lmstudio' and len(asks.entries) == n_now, nxt)
    brains.report(k, 'openrouter', True)

    print('staying on this computer')
    k.call('POST', '/cos/brains/rules', body={'keep_near': True})
    gpu.start()
    look()
    ol.stop()
    look()
    asks.answer = True
    n_now = len(asks.entries)
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara')
    check('a job that began on this computer does not leave it, healthy AIs elsewhere or not', nxt is None and len(asks.entries) == n_now, nxt)
    brains.report(k, 'lmstudio', True)
    nxt = brains.next_after(k, 'cafreso', coworker='Otto')
    check('one that began elsewhere may come home', nxt and nxt['id'] == 'lmstudio', nxt)
    brains.report(k, 'cafreso', True)

    print('going quiet during a job')
    lm.mode = 'mute'            # still there, still lists what it has
    downs = len(k.bus.recent(kinds='brain.down'))
    ol.start()
    look()
    nxt = brains.next_after(k, 'lmstudio', coworker='Mara', why='it stopped answering')
    check('the job moves on', nxt and nxt['id'] == 'ollama', nxt)
    said = k.bus.recent(kinds='brain.down')[downs:]
    check('and the person is told the AI went quiet during a job', len(said) == 1 and 'during a job' in said[0]['text'], said)
    view = k.call('GET', '/cos/brains')[1]
    check('its card says so too', next(b for b in view['brains'] if b['id'] == 'lmstudio')['state'] == 'down')
    lm.mode = 'healthy'
    rested()
    check('after its rest it is offered again', brains.pick(k)['id'] == 'lmstudio', brains.pick(k))

    print('nothing at all')
    for s in (lm, ol, gpu, paid):
        s.stop()
    look()
    p = brains.pick(k)
    check('with every AI down, pick still names the first choice and says why it cannot work',
          p['id'] == 'lmstudio' and p['healthy'] is False and 'LM Studio' in p['why'], p)
    check('and healthy() is empty', brains.healthy(k) == [])
    check('next_after has nowhere to go', brains.next_after(k, 'lmstudio') is None)
    leaked = [e for e in k.bus.recent(limit=2000) if KEY in str(e)]
    check('no event carries the key', not leaked)
finally:
    k.shutdown()
    for s in (lm, ol, gpu, paid):
        s.stop()
    import shutil
    shutil.rmtree(str(tmp), ignore_errors=True)

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
