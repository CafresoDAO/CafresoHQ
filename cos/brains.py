"""Your AIs: every AI this office can use, tested by itself, in the person's
order, with a fallback when one goes quiet (docs/os/CONTRACTS.md, piece 7).

What other pieces call (stable):

    brains.pick(kernel, coworker='', want=None) -> {'driver', 'model', 'label', ...}
    brains.next_after(kernel, brain, coworker='', job='', stop=None) -> the fallback, or None
    brains.healthy(kernel) -> [brain dict]
    brains.report(kernel, brain, ok, why='')      # optional: what a real job found out

`pick` never blocks and never crosses into an AI that costs money by itself.
`next_after` may ask the person (a `spend` door) before a job moves from an AI
that costs nothing to one that is paid by use, so call it from the job's own
thread. Handing the job over is the runtime's part; this piece only chooses.

A key never passes through here. Keys stay where the old office keeps them
(its Settings), drivers put them on requests themselves, and what an AI says
back is matched against, never repeated.
"""
import json
import os
import threading
import time

import cos
from . import brains_probe as probe

try:
    import prices as _prices
except Exception:           # the office's price list is missing in a bare test
    _prices = None

# A typical job, for "what would this cost": what a coworker reads and writes
# over a dozen steps on a small project.
TYPICAL = {'reads': 60000, 'of_which_repeated': 40000, 'writes': 6000}

NODE = 'It needs Node.js, which also gives you the "npm" command.'
CATALOG = (
    {'id': 'lmstudio', 'label': 'Your GPU (LM Studio)', 'name': 'LM Studio', 'kind': 'local', 'family': 'lmstudio',
     'good_for': 'Private work that should never leave this computer, and long jobs where cost matters.',
     'setup': {'how': 'app', 'title': 'Use your own computer with LM Studio',
               'steps': ['Install LM Studio from lmstudio.ai and open it.',
                         'Download an AI in it. One marked for tool use works best for coworkers.',
                         'Open its Developer tab and turn on the server.'],
               'link': 'https://lmstudio.ai'}},
    {'id': 'ollama', 'label': 'Ollama', 'name': 'Ollama', 'kind': 'local', 'family': 'ollama',
     'good_for': 'Private work on this computer, started from a terminal with nothing else to open.',
     'setup': {'how': 'app', 'title': 'Use your own computer with Ollama',
               'steps': ['Install Ollama from ollama.com and start it.',
                         'In a terminal, type "ollama pull qwen3" and wait for it to finish.'],
               'link': 'https://ollama.com'}},
    {'id': 'cafreso', 'label': 'Cafreso GPU', 'name': 'The Cafreso GPU', 'kind': 'cafreso', 'family': 'cafreso',
     'good_for': 'Everyday jobs with nothing to set up, on a GPU that Cafreso looks after.',
     'setup': {'how': 'cafreso', 'title': 'The Cafreso GPU',
               'steps': ['The Cafreso GPU comes with Cafreso Linux. Open this office there and it is found by itself.'],
               'link': ''}},
    {'id': 'claude-code', 'label': 'Claude Code', 'name': 'Claude Code', 'kind': 'tool', 'driver': 'claude-code',
     'command': 'claude', 'install': 'npm install -g @anthropic-ai/claude-code',
     'good_for': 'Building and fixing software across many files, and jobs that need careful judgement.',
     'setup': {'how': 'tool', 'title': 'Use your Claude plan through Claude Code',
               'steps': ['In a terminal, type "npm install -g @anthropic-ai/claude-code". ' + NODE,
                         'Type "claude" and sign in with your own account. The office never sees your sign-in.'],
               'link': 'https://claude.com/claude-code'}},
    {'id': 'codex', 'label': 'Codex', 'name': 'Codex', 'kind': 'tool', 'driver': 'codex',
     'command': 'codex', 'install': 'npm install -g @openai/codex',
     'good_for': 'Code changes, tests and reviews, on a ChatGPT plan you already have.',
     'setup': {'how': 'tool', 'title': 'Use your ChatGPT plan through Codex',
               'steps': ['In a terminal, type "npm install -g @openai/codex". ' + NODE,
                         'Type "codex" and sign in with your own account. The office never sees your sign-in.'],
               'link': 'https://developers.openai.com/codex'}},
    {'id': 'gemini', 'label': 'Gemini', 'name': 'Gemini', 'kind': 'service', 'driver': 'gemini-api', 'family': 'service',
     'tool': {'driver': 'gemini', 'command': 'gemini', 'install': 'npm install -g @google/gemini-cli', 'look_only': False},
     'good_for': 'Reading a great deal at once, and research.',
     'setup': {'how': 'key', 'title': 'Use Gemini with a key from Google',
               'steps': ['Google ended the free sign-in for Gemini\'s command line tool, so Gemini needs a key.',
                         'Get one at Google AI Studio and paste it below. It is kept where this office keeps its other keys, and is never shown again.'],
               'link': 'https://aistudio.google.com/apikey', 'key_for': 'gemini-api'}},
    {'id': 'openrouter', 'label': 'OpenRouter', 'name': 'OpenRouter', 'kind': 'service', 'driver': 'openrouter', 'family': 'openrouter',
     'good_for': 'One key for hundreds of AIs, some of them free. A good spare for when the others are busy.',
     'setup': {'how': 'key', 'title': 'Use OpenRouter with a key',
               'steps': ['Make an account at openrouter.ai and create a key there.',
                         'Paste it below. It is kept where this office keeps its other keys, and is never shown again.'],
               'link': 'https://openrouter.ai/keys', 'key_for': 'openrouter'}},
    {'id': 'groq', 'label': 'Groq', 'name': 'Groq', 'kind': 'service', 'driver': 'groq', 'family': 'service', 'extra': True,
     'good_for': 'Very fast answers for short jobs.',
     'setup': {'how': 'key', 'title': 'Use Groq with a key', 'steps': ['Create a key at console.groq.com and paste it below.'],
               'link': 'https://console.groq.com/keys', 'key_for': 'groq'}},
    {'id': 'openai', 'label': 'OpenAI', 'name': 'OpenAI', 'kind': 'service', 'driver': 'openai', 'family': 'service', 'extra': True,
     'good_for': 'OpenAI\'s own AIs, paid by use. A ChatGPT plan goes through Codex instead.',
     'setup': {'how': 'key', 'title': 'Use OpenAI with a key', 'steps': ['Create a key at platform.openai.com and paste it below.'],
               'link': 'https://platform.openai.com/api-keys', 'key_for': 'openai'}},
    {'id': 'anthropic', 'label': 'Claude (with a key)', 'name': 'Claude', 'kind': 'service', 'driver': 'anthropic-api', 'family': 'service', 'extra': True,
     'good_for': 'Claude, paid by use. A Claude plan goes through Claude Code instead.',
     'setup': {'how': 'key', 'title': 'Use Claude with a key', 'steps': ['Create a key at platform.claude.com and paste it below.'],
               'link': 'https://platform.claude.com/settings/keys', 'key_for': 'anthropic-api'}},
    {'id': 'custom', 'label': 'Another AI', 'name': 'Your other AI', 'kind': 'service', 'driver': 'custom', 'family': 'service', 'extra': True,
     'good_for': 'Anything else that speaks the same language as OpenAI: a company gateway, vLLM, llama.cpp, Together, Mistral.',
     'setup': {'how': 'address', 'title': 'Use another AI by its address',
               'steps': ['Give its address. It usually ends in /v1.', 'Add its key if it needs one.'],
               'link': '', 'key_for': 'custom'}},
)
_BY_ID = {c['id']: c for c in CATALOG}
_DEFAULT_ORDER = ('lmstudio', 'ollama', 'cafreso', 'claude-code', 'codex', 'gemini', 'openrouter', 'groq', 'openai', 'anthropic', 'custom')
_REST_S = (60, 120, 300)

_S = {'kernel': None, 'stop': None, 'thread': None}
_lock = threading.RLock()
_recs = {}              # brain id -> what the last look and test found
_prefs = {}
_testing = {}           # brain id -> lock, so one AI is never tested twice at once


# ── what is kept ─────────────────────────────────────────────────────────────
def _folder(kernel):
    return kernel.folder('brains')


def _read(kernel, name, default):
    try:
        with open(os.path.join(str(_folder(kernel)), name), encoding='utf-8') as f:
            got = json.load(f)
        return got if isinstance(got, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(kernel, name, value):
    path = os.path.join(str(_folder(kernel)), name)
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(value, f, indent=1)
        os.replace(tmp, path)
    except OSError:
        pass


def _QUIET_TESTS_DEFAULT():
    # Off unless the person turns it on under Your AIs: a full test asks the AI a
    # real question, and nothing is asked of anyone's AI without the person wanting it.
    return os.environ.get('CAFRESOHQ_BRAINS_QUIET_TESTS', '') == '1'


def _default_prefs():
    # keep_near: a job that began on this computer only moves to another AI on it.
    # paid: what to do before a job moves from a free AI to one paid by use.
    return {'order': [], 'off': [], 'models': {}, 'coworkers': {}, 'arranged': False,
            'rules': {'keep_near': True, 'paid': 'ask', 'quiet_tests': _QUIET_TESTS_DEFAULT()}}


def _save_prefs(kernel):
    _write(kernel, 'choices.json', _prefs)


def _save_recs(kernel):
    keep = {}
    for bid, r in _recs.items():
        keep[bid] = {k: v for k, v in r.items() if k not in ('testing', 'rest_until', 'rest_n', 'progress')}
    _write(kernel, 'found.json', keep)


def _rec(bid):
    r = _recs.get(bid)
    if r is None:
        r = _recs[bid] = {'found': False, 'state': 'checking', 'why': '', 'steps': [], 'speed': None, 'first_word_ms': None,
                          'holds': 0, 'models': [], 'model': '', 'version': '', 'auth': '', 'tested_at': 0, 'checked_at': 0,
                          'depth': '', 'was_ready': False, 'talks': None, 'tools': None}
    return r


# ── which driver stands behind which AI ─────────────────────────────────────
def _drivers(kernel):
    return kernel.office.drivers


def _cafreso_url():
    return (os.environ.get('CAFRESO_BRAIN_URL', '').strip() or os.environ.get('LMSTUDIO_BASE_URL', '').strip()).rstrip('/')


def _extra_driver(kernel, did, name, like, base):
    """An AI the old office has no driver for of its own: the same kind of
    driver, at another address. Added to the office's list so a job can use it."""
    drivers = _drivers(kernel)
    have = drivers.get(did)
    if have is not None and getattr(have, '_base_override', None) == base:
        return have
    model = type(drivers.get(like))

    class Extra(model):
        MANIFEST = dict(model.MANIFEST, id=did, displayName=name)
    made = Extra(base_url=base)
    drivers.DRIVERS[did] = made
    return made


def _driver_for(kernel, entry):
    """(driver, how) for a catalog entry: how is 'address' or 'tool'. (None, '') when this office cannot have it."""
    drivers = _drivers(kernel)
    if drivers is None:
        return None, ''
    bid = entry['id']
    if bid in ('lmstudio', 'cafreso'):
        lm = drivers.get('lmstudio')
        if lm is None:
            return None, ''
        shared = _cafreso_url()
        lm_is_shared = bool(shared) and lm.base_url().rstrip('/') == shared and not probe.on_this_computer(shared)
        if bid == 'cafreso':
            if not shared:
                return None, ''
            return (lm if lm_is_shared else _extra_driver(kernel, 'cafreso-gpu', 'Cafreso GPU', 'lmstudio', shared)), 'address'
        if lm_is_shared:
            return _extra_driver(kernel, 'lmstudio-here', 'LM Studio', 'lmstudio', 'http://localhost:1234/v1'), 'address'
        return lm, 'address'
    if bid == 'gemini':
        api = drivers.get('gemini-api')
        if api is not None and _has_key(api):
            return api, 'address'
        tool = drivers.get('gemini')
        if tool is not None:
            try:
                d = tool.detect()
            except Exception:
                d = {}
            if d.get('installed') and d.get('authenticated') and not d.get('refused'):
                return tool, 'tool'
        return api, 'address'
    drv = drivers.get(entry.get('driver') or bid)
    return drv, ('tool' if entry['kind'] == 'tool' else 'address') if drv is not None else ''


def _has_key(drv):
    try:
        return bool(drv.api_key())
    except Exception:
        return False


def _needs_key(drv):
    return drv.MANIFEST.get('authMode') == 'api-key'


# ── money ────────────────────────────────────────────────────────────────────
def _cost(entry, drv, how, rec):
    """→ {kind: free|included|plan|paid|unknown, typical: money or None, words}"""
    model = rec.get('model') or getattr(drv, 'DEFAULT_MODEL', '') or ''
    if entry['kind'] == 'local':
        return {'kind': 'free', 'typical': {'amount': 0, 'currency': 'USD'}, 'words': 'Free. It runs on this computer.'}
    if entry['kind'] == 'cafreso':
        return {'kind': 'included', 'typical': {'amount': 0, 'currency': 'USD'}, 'words': 'Comes with Cafreso Linux. No charge for a job.'}
    if how == 'tool':
        if rec.get('auth') == 'api-key':
            return {'kind': 'unknown', 'typical': None,
                    'words': 'Paid by use, through a key on this computer. The office cannot see its price, so it asks before moving a job here.'}
        return {'kind': 'plan', 'typical': {'amount': 0, 'currency': 'USD'},
                'words': 'On the plan you already pay for. No charge for a job, up to your plan\'s limits.'}
    amount = None
    listed = rec.get('price')
    if listed:
        amount = TYPICAL['reads'] * listed[0] + TYPICAL['writes'] * listed[1]
    elif _prices is not None:
        try:
            amount = _prices.cost(drv.MANIFEST, model, TYPICAL['reads'], TYPICAL['writes'], TYPICAL['of_which_repeated'])
        except Exception:
            amount = None
        if entry['id'] == 'openrouter' and not amount:
            amount = 0.0 if model.endswith((':free', '/free')) else None
    if amount is None:
        return {'kind': 'unknown', 'typical': None,
                'words': 'Paid by use. The office does not know its price, so it asks before moving a job here.'}
    if amount == 0:
        return {'kind': 'free', 'typical': {'amount': 0, 'currency': 'USD'}, 'words': 'Free, with a daily limit set by %s.' % entry['name']}
    return {'kind': 'paid', 'typical': {'amount': round(amount, 4), 'currency': 'USD'},
            'words': 'Paid by use: about %s for a typical job.' % _dollars(amount)}


def _dollars(n):
    if n < 0.01:
        return 'less than a cent'
    if n < 1:
        return '%d cents' % round(n * 100)
    return '$%.2f' % n


# ── one AI, as everyone sees it ─────────────────────────────────────────────
def _view(kernel, entry):
    bid = entry['id']
    drv, how = _driver_for(kernel, entry)
    with _lock:
        rec = dict(_rec(bid))
        chosen = _prefs['models'].get(bid, '')
        off = bid in _prefs['off']
    cost = _cost(entry, drv, how, rec) if drv is not None else {'kind': 'unknown', 'typical': None, 'words': ''}
    state, why = rec['state'], rec.get('why') or ''
    if state == 'ready' and rec.get('rest_until', 0) > time.time():
        state, why = 'down', '%s stopped answering during a job. It is being given a moment before it is tried again.' % entry['name']
    if drv is None:
        state, why = 'setup', entry['setup']['steps'][0]
    out = {'id': bid, 'label': entry['label'], 'name': entry['name'], 'kind': entry['kind'], 'state': state,
           'speed': rec.get('speed'), 'why': why,
           'driver': drv.MANIFEST['id'] if drv is not None else '', 'model': chosen or rec.get('model') or '',
           'chosen': chosen, 'runs': (rec.get('models') or [])[:300], 'loaded': rec.get('loaded'),
           'found': bool(rec.get('found')), 'use': not off, 'depth': rec.get('depth') or '',
           'steps': _steps_now(rec, how, drv is not None and how != 'tool' and _needs_key(drv)),
           'tested_at': rec.get('tested_at') or 0, 'checked_at': rec.get('checked_at') or 0,
           'first_word_ms': rec.get('first_word_ms'), 'holds': rec.get('holds') or 0, 'version': rec.get('version') or '',
           'testing': bool(rec.get('testing')), 'cost': cost, 'good_for': _good_for(entry, rec),
           'near': entry['kind'] == 'local', 'setup': entry['setup'], 'extra': bool(entry.get('extra')),
           'by': 'tool' if how == 'tool' else 'address'}
    return out


def _good_for(entry, rec):
    words = entry['good_for']
    speed = rec.get('speed')
    if entry['kind'] == 'local' and speed:
        if speed < 8:
            words += ' Slow on this computer, so best for jobs that can run while you are away.'
        elif speed > 60:
            words += ' Quick on this computer.'
    if rec.get('tools') is False and rec.get('talks'):
        words = 'Chat and writing only for now: it cannot use tools, so coworkers cannot work on it.'
    return words


def _views(kernel, only_found=False):
    out = [_view(kernel, e) for e in CATALOG]
    out = [b for b in out if b['driver'] or b['id'] == 'cafreso']
    return [b for b in out if b['found']] if only_found else out


def _order(kernel, views=None):
    """The person's order: theirs first, then anything found since, in a sensible place."""
    views = views if views is not None else _views(kernel)
    found = [b['id'] for b in views if b['found']]
    with _lock:
        mine = [i for i in _prefs['order'] if i in found]
    rest = [i for i in _DEFAULT_ORDER if i in found and i not in mine]
    if not mine:
        # Nobody arranged anything yet: what costs nothing leads, what is paid by use goes last.
        cost = {b['id']: b['cost']['kind'] for b in views}
        rest.sort(key=lambda i: (cost.get(i) in ('paid', 'unknown'), _DEFAULT_ORDER.index(i)))
    return mine + rest


def _costs_money(b):
    return b['cost']['kind'] in ('paid', 'unknown')


def _is_healthy(b):
    return b['found'] and b['use'] and b['state'] == 'ready'


# ── testing ──────────────────────────────────────────────────────────────────
def _spec(kernel, entry, drv, how):
    bid = entry['id']
    with _lock:
        chosen = _prefs['models'].get(bid, '')
    if how == 'tool':
        tool = entry.get('tool') or entry
        return {'name': entry['name'], 'command': tool['command'], 'install': tool['install'],
                'look_only': tool.get('look_only', True), 'chosen': chosen}
    base = ''
    try:
        base = (drv.base_url() or '').rstrip('/')
    except Exception:
        base = ''
    family = entry.get('family') or 'service'
    spec = {'name': entry['name'], 'family': family, 'base': base, 'headers': lambda json_body: drv._headers(json_body),
            'needs_key': _needs_key(drv), 'has_key': _has_key(drv), 'chosen': chosen,
            'usual': getattr(drv, 'DEFAULT_MODEL', '') if family in ('openrouter', 'service') else '',
            # A router takes names that are not in its list ("openrouter/free").
            'any_name': family in ('openrouter', 'service')}
    if family == 'lmstudio' and probe.on_this_computer(base):
        spec['app_open'] = probe.app_open(('lm studio', 'lm-studio', 'lmstudio'))
    return spec


def test(kernel, bid, depth='full', quiet=False):
    """Test one AI now. → its brain dict. `quiet` is the background's own look."""
    entry = _BY_ID.get(bid)
    if entry is None:
        raise cos.Problem('That AI is not one this office knows.', 404)
    drv, how = _driver_for(kernel, entry)
    if drv is None:
        with _lock:
            r = _rec(bid)
            r.update(found=False, state='setup', why=entry['setup']['steps'][0], steps=[], checked_at=time.time())
        return _view(kernel, entry)
    with _lock:
        gate = _testing.setdefault(bid, threading.Lock())
    if not gate.acquire(blocking=not quiet):
        return _view(kernel, entry)         # already being tested; the quiet look can skip its turn
    try:
        with _lock:
            _rec(bid)['testing'] = depth == 'full'
            if depth == 'full':
                _rec(bid)['progress'] = []
        spec = _spec(kernel, entry, drv, how)
        live = _Live(bid) if depth == 'full' else None
        try:
            if how == 'tool':
                got = probe.test_tool(spec, drv, spec['chosen'], live) if depth == 'full' else probe.look_at_tool(spec, drv, deep=not quiet)
            else:
                got = probe.test_address(spec, spec['chosen'], depth, live)
            got['steps'] = list(got['steps'])
        except Exception:
            import traceback
            traceback.print_exc()
            got = {'steps': [probe.step('there', False, 'The office could not finish testing %s. Press Test now to try again.' % entry['name'])],
                   'there': None, 'talks': None, 'tools': None}
        have = {s['id'] for s in got['steps']}
        got['steps'] += [probe.step(i, None) for i in ('talks', 'tools', 'speed') if i not in have]
        return _settle(kernel, entry, how, got, depth, quiet)
    finally:
        with _lock:
            _rec(bid)['testing'] = False
            _rec(bid).pop('progress', None)
        gate.release()


class _Live(list):
    """The steps of a test under way, shown on the card as each one finishes."""

    def __init__(self, bid):
        list.__init__(self)
        self.bid = bid
        with _lock:
            _rec(bid)['progress'] = []

    def append(self, item):
        list.append(self, item)
        with _lock:
            _rec(self.bid)['progress'] = list(self)


def _steps_now(rec, how, needs_key):
    """While a test runs: what is done, what is being tried, what is still to come."""
    done = rec.get('progress')
    if not rec.get('testing') or done is None:
        return rec.get('steps') or []
    line = ['there', 'signed', 'talks', 'tools', 'speed'] if how == 'tool' else \
        ['there'] + (['signed'] if needs_key else []) + ['has', 'talks', 'tools', 'speed']
    have = {s['id'] for s in done}
    out, running = list(done), False
    for sid in line:
        if sid in have:
            continue
        out.append({'id': sid, 'name': probe.STEP_NAMES[sid], 'state': 'waiting' if running else 'running', 'text': ''})
        running = True
    return out


def _settle(kernel, entry, how, got, depth, quiet):
    """Turn what a test found into the AI's state, remember it, and say what changed."""
    bid, name = entry['id'], entry['name']
    now = time.time()
    failed = next((s for s in got['steps'] if s['state'] == 'failed'), None)
    with _lock:
        rec = _rec(bid)
        before = rec['state']
        was_usable = before == 'ready'
        if depth != 'full' and rec.get('depth') == 'full' and not failed and got.get('there'):
            # A quick look that found nothing wrong does not wipe what the full test learned.
            rec['checked_at'] = now
            for k in ('models', 'loaded', 'version', 'auth'):
                if got.get(k) not in (None, '', []):
                    rec[k] = got[k]
            if rec['state'] in ('down', 'setup') and rec.get('talks') is not False:
                rec['state'] = 'limited' if rec.get('tools') is False else 'ready'
                rec['why'] = _ready_words(entry, rec, how)
                for s in rec['steps']:
                    if s['id'] in ('there', 'signed', 'has'):
                        fresh = next((g for g in got['steps'] if g['id'] == s['id']), None)
                        if fresh:
                            s.update(fresh)
        else:
            rec['steps'] = got['steps']
            rec['checked_at'] = now
            if depth == 'full':
                rec['tested_at'] = now
            rec['depth'] = depth
            for k in ('models', 'loaded', 'version', 'auth', 'model', 'holds', 'price'):
                if k in got:
                    rec[k] = got[k]
            rec['talks'], rec['tools'] = got.get('talks'), got.get('tools')
            if depth == 'full':
                rec['speed'], rec['first_word_ms'] = got.get('speed'), got.get('first_word_ms')
            there, signed = got.get('there'), got.get('signed')
            if there:
                rec['found'] = signed is not False or rec['found'] or how == 'tool'
            if not there:
                rec['state'] = 'down' if rec['found'] else 'setup'
            elif signed is False or (failed and failed['id'] in ('signed', 'has')):
                rec['state'] = 'setup'
            elif got.get('talks') is False:
                rec['state'] = 'down'
            elif got.get('tools') is False:
                rec['state'] = 'limited'
            elif failed:
                rec['state'] = 'down'
            else:
                rec['state'] = 'ready'
            rec['why'] = failed['text'] if failed else _ready_words(entry, rec, how)
        after = rec['state']
        if after == 'ready' and depth == 'full':
            rec['rest_until'] = 0           # only a real answer ends a rest; a look proves too little
            rec['rest_n'] = 0
        came_back = after == 'ready' and before in ('down', 'setup', 'limited') and rec.get('was_ready')
        went_down = was_usable and after != 'ready'
        first_found = rec['found'] and not rec.get('announced')
        last_full = rec.get('last_full', '')
        if depth == 'full':
            rec['last_full'] = after
        if after == 'ready':
            rec['was_ready'] = True
        if first_found:
            rec['announced'] = True
        why = rec['why']
        users = [n for n, c in _prefs['coworkers'].items() if c.get('brain') == bid]
        _save_recs(kernel)
    view = _view(kernel, entry)
    if went_down:
        kernel.emit('brain.down', '%s stopped answering. %s' % (name, why), brain=bid, label=entry['label'], why=why,
                    notify=True, app='brains', tone='bad' if users else '')
    elif came_back:
        kernel.emit('brain.back', '%s is answering again.' % name, brain=bid, label=entry['label'], notify=bool(users), app='brains', tone='good')
    if depth == 'full' and (not quiet or after != last_full):
        # The office's own repeat tests are only worth a line when something changed.
        ok = after == 'ready'
        kernel.emit('brain.tested', ('%s passed its test.' % name) if ok else ('%s did not pass its test. %s' % (name, why)),
                    brain=bid, label=entry['label'], state=after, speed=view['speed'], by='office' if quiet else 'person')
    elif first_found and depth != 'full':
        kernel.emit('brain.tested', 'Found %s on this computer.' % name if entry['kind'] in ('local', 'tool') else 'Found %s.' % name,
                    brain=bid, label=entry['label'], state=after, by='office')
    return view


def _ready_words(entry, rec, how):
    name = entry['name']
    if rec.get('depth') == 'full' and rec.get('tools'):
        return '%s answers and can use tools. Ready for work.' % name
    if how == 'tool':
        return '%s is installed and signed in. Press Test now to see it do a small job.' % name
    if rec.get('loaded') == [] and entry['kind'] == 'local':
        return '%s is on. Nothing is in memory yet, so its first job waits while it loads.' % name
    return '%s is there and has something to run. Press Test now to see it answer.' % name


# ── the quiet look in the background ────────────────────────────────────────
def _pace():
    try:
        return max(0.001, float(os.environ.get('CAFRESOHQ_BRAINS_PACE', '') or 1))
    except ValueError:
        return 1.0


# Seconds between quick looks, which ask nothing of the AI and cost nothing.
_LOOK_EVERY = {'local': 45, 'cafreso': 90, 'tool': 300, 'service': 600}
# Seconds between full tests the office runs by itself, only where a test is free.
_TEST_EVERY = {'local': 1800, 'cafreso': 3600}


def _quiet_round(kernel, force=False):
    now, pace = time.time(), _pace()
    with _lock:
        quiet_tests = _prefs['rules'].get('quiet_tests', _QUIET_TESTS_DEFAULT())
    for entry in CATALOG:
        if _S['stop'] is not None and _S['stop'].is_set():
            return
        bid = entry['id']
        drv, how = _driver_for(kernel, entry)
        if drv is None:
            continue
        with _lock:
            rec = dict(_rec(bid))
        if rec.get('testing'):
            continue
        kind = 'tool' if how == 'tool' else entry['kind']
        # An AI that went quiet is looked at more often, so it is back the moment it answers.
        every = _LOOK_EVERY[kind] * pace * (0.5 if rec['state'] == 'down' else 1)
        was_full = rec.get('depth') == 'full'
        if not force and now - (rec.get('checked_at') or 0) < every:
            continue
        try:
            view = test(kernel, bid, 'light', quiet=True)
        except Exception:
            continue
        free_to_test = entry['kind'] in _TEST_EVERY and view['cost']['kind'] in ('free', 'included')
        if not (quiet_tests and free_to_test and view['found'] and view['state'] in ('ready', 'limited', 'down')):
            continue
        with _lock:
            rec = dict(_rec(bid))
        looked_fine = not any(s['state'] == 'failed' for s in view['steps'])
        since = now - (rec.get('tested_at') or 0)
        due = since >= _TEST_EVERY[entry['kind']] * pace
        # Not fully tested, or tested and found wanting a minute ago: worth another go.
        fresh = rec.get('depth') != 'full' and (not was_full or since >= 20 * pace)
        again = rec['state'] in ('down', 'limited') and since >= 60 * pace
        # Never make a computer load something big just to test it: only what is already in memory.
        warm = view.get('loaded') is None or bool(view.get('loaded'))
        if (due or fresh or again) and warm and looked_fine:
            try:
                test(kernel, bid, 'full', quiet=True)
            except Exception:
                pass


def _loop(kernel, stop):
    first = True
    while not stop.is_set():
        try:
            _quiet_round(kernel, force=first)
        except Exception:
            import traceback
            traceback.print_exc()
        first = False
        _looked.set()
        stop.wait(max(0.2, 15 * _pace()))


def find(kernel):
    """Look for every AI now, all at once. Quick: nothing is asked of any of them."""
    threads = []
    for entry in CATALOG:
        t = threading.Thread(target=lambda e=entry: _quietly(lambda: test(kernel, e['id'], 'light', quiet=False)), daemon=True)
        t.start()
        threads.append(t)
    deadline = time.time() + 20
    for t in threads:
        t.join(max(0.1, deadline - time.time()))


def _quietly(fn):
    try:
        fn()
    except Exception:
        pass


# ── the calls other pieces make ─────────────────────────────────────────────
def _as_choice(b, healthy=None):
    return {'id': b['id'], 'driver': b['driver'], 'model': b['model'], 'label': b['label'],
            'healthy': _is_healthy(b) if healthy is None else healthy, 'cost': b['cost']['kind'], 'why': b['why']}


def _id_of(brain):
    if isinstance(brain, dict):
        brain = brain.get('id') or brain.get('brain') or brain.get('driver') or ''
    brain = str(brain or '')
    if brain in _BY_ID:
        return brain
    k = _S['kernel']
    if k is not None:
        for b in _views(k):
            if b['driver'] == brain:
                return b['id']
    return {'gemini-api': 'gemini', 'anthropic-api': 'anthropic'}.get(brain, brain)


def _order_for(kernel, coworker, views):
    order = _order(kernel, views)
    with _lock:
        own = (_prefs['coworkers'].get(coworker or '') or {}).get('brain', '')
    if own and own in order:
        order = [own] + [i for i in order if i != own]
    return order, own


def healthy(kernel):
    """Every AI that can take a job now, in the person's order."""
    views = _views(kernel)
    by = {b['id']: b for b in views}
    return [by[i] for i in _order(kernel, views) if _is_healthy(by[i])]


def pick(kernel, coworker='', want=None):
    """The AI for a new job: the one asked for when it is healthy, else the
    coworker's own, else the first healthy one in the person's order. Never
    blocks. Returns None only when this office has no AI at all."""
    _ensure_looked(kernel)
    views = _views(kernel)
    by = {b['id']: b for b in views}
    order, own = _order_for(kernel, coworker, views)
    model = ''
    if isinstance(want, dict):
        model = str(want.get('model') or '')
    wanted = _id_of(want) if want else ''
    if wanted in by and _is_healthy(by[wanted]):
        out = _as_choice(by[wanted])
        out['model'] = model or out['model']
        return out
    first = wanted if wanted in by and by[wanted]['found'] else (order[0] if order else '')
    if not first:
        return None
    top = by[first]
    for bid in ([first] if first not in order else []) + order:
        b = by[bid]
        if not _is_healthy(b):
            continue
        # A new job never starts spending by itself because a free AI was down.
        if bid != first and _costs_money(b) and not _costs_money(top):
            continue
        if bid != first and not _may_leave(top, b):
            continue
        out = _as_choice(b)
        if bid != first:
            who = (coworker + '\'s job') if coworker else 'This job'
            kernel.emit('brain.fell_back', '%s starts on %s, because %s is not answering.' % (who, b['label'], top['label']),
                        coworker=coworker, brain=bid, instead_of=first, label=b['label'], why=top['why'])
        return out
    out = _as_choice(top, healthy=False)
    return out


def _may_leave(frm, to):
    """The person's rule: work that began on this computer stays on it."""
    with _lock:
        keep = _prefs['rules'].get('keep_near', True)
    return not (keep and frm['near'] and not to['near'])


def next_after(kernel, brain, coworker='', job='', stop=None, why=''):
    """The AI a job should move to when `brain` stopped answering, or None.

    Call it from the job's own thread: before a job moves from an AI that
    costs nothing to one paid by use, the person is asked (a `spend` door),
    and this waits for their answer."""
    gone = _id_of(brain)
    _rest(kernel, gone, why)
    views = _views(kernel)
    by = {b['id']: b for b in views}
    order, _own = _order_for(kernel, coworker, views)
    frm = by.get(gone)
    with _lock:
        paid_rule = _prefs['rules'].get('paid', 'ask')
    who = coworker or 'A coworker'
    for bid in order:
        b = by[bid]
        if bid == gone or not _is_healthy(b):
            continue
        if frm is not None and not _may_leave(frm, b):
            continue
        if _costs_money(b) and not (frm is not None and _costs_money(frm)):
            if paid_rule == 'never':
                continue
            doors = kernel.piece('doors')
            if doors is None:
                continue                    # nobody can be asked, so nothing is spent
            typical = b['cost']['typical']
            d = doors.ask(kernel, 'spend', 'Let %s carry on with %s, which is paid by use' % (who, b['label']),
                          detail='%s stopped answering in the middle of a job. %s can take over. %s\n\nNothing is spent unless you say yes. '
                                 'Say no and the job waits for an AI that costs nothing.'
                                 % (frm['label'] if frm else 'The AI it was using', b['label'], b['cost']['words']),
                          coworker=coworker, job=job, amount=(typical or {}).get('amount'), currency='USD',
                          target=b['label'], stop=stop)
            if not d.allowed:
                continue
        kernel.emit('brain.fell_back', '%s moved from %s to %s.' % ((coworker + '\'s job') if coworker else 'A job',
                                                                   frm['label'] if frm else 'an AI that stopped answering', b['label']),
                    coworker=coworker, job=job, brain=bid, instead_of=gone, label=b['label'], notify=True, app='brains')
        return _as_choice(b)
    return None


def report(kernel, brain, ok, why=''):
    """What a real job found: `ok` False rests the AI and has it looked at again."""
    bid = _id_of(brain)
    if bid not in _BY_ID:
        return
    if ok:
        with _lock:
            r = _rec(bid)
            r['rest_until'], r['rest_n'] = 0, 0
        return
    _rest(kernel, bid, why)


def _rest(kernel, bid, why=''):
    """An AI that just failed a job is not offered again straight away, and is looked at now."""
    entry = _BY_ID.get(bid)
    if entry is None:
        return
    with _lock:
        r = _rec(bid)
        n = int(r.get('rest_n') or 0)
        r['rest_until'] = time.time() + _REST_S[min(n, len(_REST_S) - 1)] * _pace()
        r['rest_n'] = n + 1
        was_ready = r['state'] == 'ready'
    try:
        view = test(kernel, bid, 'light', quiet=True)
    except Exception:
        return
    if was_ready and view['state'] == 'down' and _rec(bid)['state'] == 'ready':
        # It still looks fine from outside but a job says otherwise: tell the person once.
        kernel.emit('brain.down', '%s stopped answering during a job. It will be tried again in a moment.' % entry['name'],
                    brain=bid, label=entry['label'], why=why[:200] if isinstance(why, str) else '', notify=True, app='brains')


_looked = threading.Event()


def _ensure_looked(kernel):
    """The first pick in a fresh office must not find every AI still 'checking'."""
    if _looked.is_set():
        return
    with _lock:
        unknown = [e['id'] for e in CATALOG if _rec(e['id'])['state'] == 'checking']
    if unknown:
        find(kernel)
    _looked.set()


# ── routes ───────────────────────────────────────────────────────────────────
def _coworkers(kernel, views, order):
    """Who uses which AI. Names come from the runtime piece when it is there."""
    names = []
    try:
        if kernel.piece('runtime') is not None:
            _st, work = kernel.call('GET', '/cos/work')
            for c in (work or {}).get('coworkers') or []:
                if isinstance(c, dict) and c.get('name'):
                    names.append({'name': str(c['name']), 'role': str(c.get('role') or '')})
    except Exception:
        names = []
    with _lock:
        mine = dict(_prefs['coworkers'])
    seen = {n['name'] for n in names}
    names += [{'name': n, 'role': ''} for n in sorted(mine) if n not in seen]
    by = {b['id']: b for b in views}
    out = []
    for n in names:
        own = (mine.get(n['name']) or {}).get('brain', '')
        own = own if own in by and by[own]['found'] else ''
        line = ([own] if own else []) + [i for i in order if i != own]
        now = next((i for i in line if _is_healthy(by[i])), '')
        out.append({'name': n['name'], 'role': n['role'], 'brain': own, 'uses': now})
    return out


def _listing(kernel):
    views = _views(kernel)
    order = _order(kernel, views)
    by = {b['id']: b for b in views}
    people = _coworkers(kernel, views, order)
    for b in views:
        b['coworkers'] = [p['name'] for p in people if p['uses'] == b['id']]
    with _lock:
        rules = dict(_prefs['rules'])
        arranged = bool(_prefs.get('arranged'))
    mine = [by[i] for i in order]
    return {'brains': mine, 'order': order,
            'more': [b for b in views if not b['found']],
            'rules': rules, 'coworkers': people, 'arranged': arranged,
            'looking': not _looked.is_set() and not mine,
            'typical': dict(TYPICAL)}


def _get(req):
    k = _S['kernel']
    if req.query.get('look'):
        _ensure_looked(k)
    return _listing(k)


def _post_test(req):
    k = _S['kernel']
    bid = req.params['id']
    if bid not in _BY_ID:
        raise cos.Problem('That AI is not one this office knows.', 404)
    depth = 'light' if req.body.get('quick') else 'full'
    if req.body.get('wait') is False:
        threading.Thread(target=lambda: _quietly(lambda: test(k, bid, depth)), daemon=True).start()
        deadline = time.time() + 1.0
        while time.time() < deadline and not _rec(bid).get('testing'):
            time.sleep(0.02)
        return {'brain': _view(k, _BY_ID[bid]), 'testing': True}
    return {'brain': test(k, bid, depth), 'testing': False}


def _post_order(req):
    k = _S['kernel']
    want = req.body.get('order')
    if not isinstance(want, list) or not all(isinstance(i, str) for i in want):
        raise cos.Problem('That order could not be read. Nothing was changed.')
    found = [b['id'] for b in _views(k) if b['found']]
    order = []
    for i in want:
        if i in found and i not in order:
            order.append(i)
    if not order:
        raise cos.Problem('That order has none of your AIs in it. Nothing was changed.')
    with _lock:
        _prefs['order'] = order + [i for i in _order(k) if i not in order]
        _prefs['arranged'] = True
        _save_prefs(k)
    return _listing(k)


def _post_rules(req):
    k = _S['kernel']
    with _lock:
        rules = _prefs['rules']
        if 'keep_near' in req.body:
            rules['keep_near'] = bool(req.body['keep_near'])
        if 'quiet_tests' in req.body:
            rules['quiet_tests'] = bool(req.body['quiet_tests'])
        if 'paid' in req.body:
            # There is no "always": money is asked every time, or never spent.
            if req.body['paid'] not in ('ask', 'never'):
                raise cos.Problem('A paid AI can be asked about each time, or never used as a fallback. Nothing was changed.')
            rules['paid'] = req.body['paid']
        _save_prefs(k)
    return _listing(k)


def _post_use(req):
    k = _S['kernel']
    bid = req.params['id']
    if bid not in _BY_ID:
        raise cos.Problem('That AI is not one this office knows.', 404)
    with _lock:
        off = [i for i in _prefs['off'] if i != bid]
        if not req.body.get('use', True):
            off.append(bid)
        _prefs['off'] = off
        _save_prefs(k)
    return _listing(k)


def _post_runs(req):
    """Which of the things an AI has it should run."""
    k = _S['kernel']
    bid = req.params['id']
    if bid not in _BY_ID:
        raise cos.Problem('That AI is not one this office knows.', 404)
    name = str(req.body.get('runs') or '').strip()[:200]
    with _lock:
        if name:
            _prefs['models'][bid] = name
        else:
            _prefs['models'].pop(bid, None)
        _save_prefs(k)
        r = _rec(bid)
        r['model'] = name
        r['depth'] = ''         # what the last test learned was about another one
        r['speed'] = r['first_word_ms'] = None
    test(k, bid, 'light', quiet=True)
    return _listing(k)


def _post_coworker(req):
    k = _S['kernel']
    who = req.params['name'].strip()[:80]
    bid = str(req.body.get('brain') or '')
    if bid and bid not in _BY_ID:
        raise cos.Problem('That AI is not one this office knows.', 404)
    if not who:
        raise cos.Problem('Which coworker is that for?')
    with _lock:
        if bid:
            _prefs['coworkers'][who] = {'brain': bid}
        else:
            _prefs['coworkers'].pop(who, None)
        _save_prefs(k)
    return _listing(k)


def _post_find(req):
    k = _S['kernel']
    find(k)
    _looked.set()
    return _listing(k)


def mount(kernel):
    _S['kernel'] = kernel
    _looked.clear()
    with _lock:
        _recs.clear()
        _recs.update(_read(kernel, 'found.json', {}))
        for r in _recs.values():
            r['testing'] = False
        _prefs.clear()
        _prefs.update(_default_prefs())
        saved = _read(kernel, 'choices.json', {})
        for k, v in saved.items():
            if k == 'rules' and isinstance(v, dict):
                _prefs['rules'].update(v)
            elif k in _prefs and isinstance(v, type(_prefs[k])):
                _prefs[k] = v
    kernel.route('GET', '/cos/brains', _get)
    kernel.route('POST', '/cos/brains/find', _post_find)
    kernel.route('POST', '/cos/brains/order', _post_order)
    kernel.route('POST', '/cos/brains/rules', _post_rules)
    kernel.route('POST', '/cos/brains/coworkers/<name>', _post_coworker)
    kernel.route('POST', '/cos/brains/<id>/test', _post_test)
    kernel.route('POST', '/cos/brains/<id>/use', _post_use)
    kernel.route('POST', '/cos/brains/<id>/runs', _post_runs)
    if kernel.office.drivers is not None and os.environ.get('CAFRESOHQ_BRAINS_QUIET', '1') != '0':
        _S['stop'] = threading.Event()
        _S['thread'] = threading.Thread(target=_loop, args=(kernel, _S['stop']), name='brains-quiet-look', daemon=True)
        _S['thread'].start()


def shutdown(kernel):
    if _S['stop'] is not None:
        _S['stop'].set()
    t = _S['thread']
    if t is not None and t.is_alive():
        t.join(2)
    _S['stop'] = _S['thread'] = None
