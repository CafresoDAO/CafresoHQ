"""How the office tests an AI by itself (the brains piece, cos/brains.py).

Two families:

    an address   LM Studio, Ollama, the Cafreso GPU, OpenRouter and the other
                 services that speak the same protocol. Tested over HTTP: is
                 it there, does it take the key, has it something to run, does
                 it answer, can it use a tool and make use of the result.
    a tool       Claude Code, Codex, Gemini: command line tools the person
                 signs in to themselves. Tested by looking (installed, version,
                 signed in as far as the tool will say) and, when asked for a
                 full test, by one small job that needs a tool to finish.

Everything here returns steps, each `{id, name, state, text}`, where `text`
is a sentence for the person that says what to do when the step failed.
Nothing here keeps, returns or logs a key: headers come from the driver and
go straight onto the request, and an upstream's body is only ever matched
against, never repeated.
"""
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

STEP_NAMES = {'there': 'Found', 'signed': 'Signed in', 'has': 'Something to run', 'talks': 'Answers',
              'tools': 'Uses tools', 'speed': 'Speed'}


def wait_s(name, default):
    """A wait in seconds; CAFRESOHQ_BRAINS_<NAME> overrides it (the tests use short ones)."""
    try:
        return float(os.environ.get('CAFRESOHQ_BRAINS_' + name.upper(), '') or default)
    except ValueError:
        return float(default)


def step(sid, ok, text=''):
    """ok: True, False, or None for a step that was not tried."""
    return {'id': sid, 'name': STEP_NAMES[sid],
            'state': 'ok' if ok is True else 'failed' if ok is False else 'skipped', 'text': text}


# ── talking to an address ───────────────────────────────────────────────────
class Gone(Exception):
    """Nothing usable came back. kind: refused | timeout | unreachable | cut | odd"""

    def __init__(self, kind):
        Exception.__init__(self, kind)
        self.kind = kind


class Said(Exception):
    """The other end answered with an HTTP error. `body` is for matching only."""

    def __init__(self, status, body=''):
        Exception.__init__(self, str(status))
        self.status, self.body = status, body or ''


def is_near(url):
    """True for an address on this computer or its own network."""
    host = (urllib.parse.urlparse(url).hostname or '').lower()
    if host in ('localhost', 'host.docker.internal') or host.endswith(('.local', '.lan', '.internal')):
        return True
    return bool(re.match(r'^(127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|\[?::1\]?$|\[?f[cd])', host))


def on_this_computer(url):
    host = (urllib.parse.urlparse(url).hostname or '').lower()
    return host in ('localhost', '::1') or host.startswith('127.')


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _open(url, headers, body=None, timeout=5.0):
    req = urllib.request.Request(url, headers=dict(headers or {}), method='POST' if body is not None else 'GET',
                                 data=json.dumps(body).encode('utf-8') if body is not None else None)
    opener = _direct.open if is_near(url) else urllib.request.urlopen
    try:
        return opener(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            text = e.read(4000).decode('utf-8', 'replace')
        except Exception:
            text = ''
        raise Said(e.code, text)
    except urllib.error.URLError as e:
        why = e.reason
        if isinstance(why, ConnectionRefusedError):
            raise Gone('refused')
        if isinstance(why, (TimeoutError, OSError)) and 'timed out' in str(why).lower():
            raise Gone('timeout')
        raise Gone('unreachable')
    except TimeoutError:
        raise Gone('timeout')
    except (OSError, ValueError):
        raise Gone('unreachable')


def get_json(url, headers, timeout=5.0):
    with _open(url, headers, None, timeout) as r:
        try:
            return json.loads(r.read(8 << 20).decode('utf-8', 'replace'))
        except (ValueError, OSError):
            raise Gone('odd')


_NOT_CHAT = re.compile(r'embed|whisper|tts|dall-e|moderation|transcri|rerank|imagen|image|veo-|audio|realtime'
                       r'|guard|sora|aqa|computer-use|babbage|davinci', re.I)


def list_models(base, headers, timeout=5.0):
    """→ [{id, holds, price: (in, out) dollars per token or None, free: bool}]"""
    doc = get_json(base + '/models', headers, timeout)
    rows = doc.get('data') if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise Gone('odd')
    out = []
    for m in rows:
        if not isinstance(m, dict) or not m.get('id'):
            continue
        mid = str(m['id'])
        mid = mid[7:] if mid.startswith('models/') else mid
        if _NOT_CHAT.search(mid):
            continue
        price = None
        p = m.get('pricing')
        if isinstance(p, dict):
            try:
                price = (float(p.get('prompt')), float(p.get('completion')))
            except (TypeError, ValueError):
                price = None
        holds = m.get('context_length') or m.get('context_window') or 0
        out.append({'id': mid, 'holds': int(holds) if isinstance(holds, (int, float)) else 0, 'price': price})
    return out[:800]


def in_memory(base, headers, family):
    """What a local app has loaded now: {id: how much it holds, or 0}. None
    when the app will not say (an older version, or something else there)."""
    root = re.sub(r'/v\d+$', '', base)
    try:
        if family == 'ollama':
            doc = get_json(root + '/api/ps', headers, 2.5)
            rows = doc.get('models') if isinstance(doc, dict) else None
            if not isinstance(rows, list):
                return None
            return {str(m.get('name') or m.get('model')): int(m.get('context_length') or 0)
                    for m in rows if isinstance(m, dict) and (m.get('name') or m.get('model'))}
        doc = get_json(root + '/api/v0/models', headers, 2.5)
        rows = doc.get('data') if isinstance(doc, dict) else None
        if not isinstance(rows, list):
            return None
        out = {}
        for m in rows:
            if isinstance(m, dict) and m.get('id') and m.get('state') == 'loaded' \
                    and m.get('type') not in ('embeddings', 'embedding'):
                out[str(m['id'])] = int(m.get('loaded_context_length') or m.get('max_context_length') or 0)
        return out
    except (Gone, Said, ValueError, TypeError):
        return None


_NO_ROOM = re.compile(r'context (length|size|window)|n_keep|n_ctx|tokens to keep|context[^\n]{0,20}overflow'
                      r'|prompt is too long', re.I)
_TOOLS_REFUSED = re.compile(r'(tool|function.?call)[^\n]{0,80}(not|n.t|un)[ -]?(be )?(support|allow|available|enabled)'
                            r'|(not|n.t) support[^\n]{0,40}(tool|function)|no endpoints[^\n]{0,60}tool'
                            r'|enable-auto-tool-choice', re.I)
_NO_MODEL = re.compile(r'model[^\n]{0,60}(not found|does not exist|not loaded|no such|unknown)|no models? loaded'
                       r'|failed to load', re.I)
# A request to use a tool, written out as words instead of sent as one.
_TOOL_AS_TEXT = re.compile(r'<tool_call>|<\|tool_call\|>|\[TOOL_CALLS?\]|<function[=\s>]|<\|python_tag\|>'
                           r'|"(name|function|tool)"\s*:\s*"office_lookup"|office_lookup\s*\(|```tool', re.I)


def chat(base, headers, model, messages, tools=None, max_tokens=200, first_wait=45.0, total_wait=75.0):
    """One streamed turn. → {text, thought, calls, first_ms, ms, out_tokens,
    counted, finish}. Raises Gone or Said. `counted` says whether out_tokens
    came from the AI itself (True) or is our estimate (False)."""
    body = {'model': model, 'messages': messages, 'stream': True, 'max_tokens': int(max_tokens),
            'stream_options': {'include_usage': True}}
    if tools:
        body['tools'] = tools
    started = time.time()
    try:
        resp = _open(base + '/chat/completions', headers, body, first_wait)
    except Said as e:
        if e.status in (400, 422) and 'stream_options' in e.body:
            body.pop('stream_options')
            resp = _open(base + '/chat/completions', headers, body, first_wait)
        else:
            raise
    # A stream that goes quiet is cut off at the deadline, from outside the read.
    def cut():
        try:
            resp.fp.raw._sock.shutdown(2)
        except Exception:
            try:
                resp.close()
            except Exception:
                pass
    timer = threading.Timer(max(1.0, total_wait - (time.time() - started)), cut)
    timer.daemon = True
    timer.start()
    text, thought, calls, order = [], [], {}, []
    usage, finish, first, ended, late = {}, '', None, False, False

    def take(chunk):
        nonlocal usage, finish, first
        if chunk.get('usage'):
            usage = chunk['usage']
        for choice in (chunk.get('choices') or []):
            d = choice.get('delta') or choice.get('message') or {}
            t = d.get('content')
            if isinstance(t, list):
                t = ''.join(p.get('text') or '' for p in t if isinstance(p, dict))
            r = d.get('reasoning_content') or d.get('reasoning')
            if (t or r or d.get('tool_calls')) and first is None:
                first = time.time()
            if t:
                text.append(t)
            if isinstance(r, str) and r:
                thought.append(r)
            for tc in (d.get('tool_calls') or []):
                if not isinstance(tc, dict):
                    continue
                key = tc.get('index')
                if key is None:
                    key = tc.get('id') or 'n%d' % len(order)
                if key not in calls:
                    calls[key] = {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}}
                    order.append(key)
                c = calls[key]
                for k, v in tc.items():
                    if k not in ('index', 'function', 'id', 'type') and v:
                        c[k] = v
                c['id'] = c['id'] or tc.get('id') or ''
                fn = tc.get('function') or {}
                if fn.get('name') and not c['function']['name']:
                    c['function']['name'] = fn['name']
                a = fn.get('arguments')
                if a:
                    c['function']['arguments'] += a if isinstance(a, str) else json.dumps(a)
            finish = choice.get('finish_reason') or finish

    def refusal(chunk):
        e = chunk.get('error')
        if not e:
            return
        said = (e.get('message') or e.get('code') or '') if isinstance(e, dict) else str(e)
        raise Said(502, str(said)[:600])

    try:
        if 'text/event-stream' not in (resp.headers.get('Content-Type') or '').lower():
            raw = resp.read(8 << 20).decode('utf-8', 'replace').strip()
            ended = True
            if raw.startswith('{'):
                doc = json.loads(raw)
                refusal(doc)
                take(doc)
                lines = []
            else:
                lines = raw.splitlines()
        else:
            lines = resp
        for raw in lines:
            line = (raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else raw).strip()
            if not line.startswith('data:'):
                continue
            payload = line[5:].strip()
            if payload == '[DONE]':
                ended = True
                break
            try:
                chunk = json.loads(payload)
            except ValueError:
                continue
            if isinstance(chunk, dict):
                refusal(chunk)
                take(chunk)
    except Said:
        raise
    except (TimeoutError, OSError, ValueError, AttributeError) as e:
        # Silence is a stall; a dropped line after some words is the AI going away.
        late = isinstance(e, (TimeoutError, socket.timeout)) or time.time() - started >= total_wait - 0.5
        raise Gone('timeout' if late or first is None else 'cut')
    finally:
        timer.cancel()
        try:
            resp.close()
        except Exception:
            pass
    done = time.time()
    if not (ended or finish):
        raise Gone('timeout' if done - started >= total_wait - 0.5 else 'cut')
    out_calls = [calls[k] for k in order if calls[k]['function']['name']]
    for n, c in enumerate(out_calls):
        c['id'] = c['id'] or 'call_%d' % n
    said = ''.join(text)
    counted = bool(usage.get('completion_tokens'))
    tokens = int(usage.get('completion_tokens') or 0) or max(1, (len(said) + len(''.join(thought))) // 4)
    return {'text': said, 'thought': ''.join(thought), 'calls': out_calls, 'finish': finish,
            'first_ms': int(((first or done) - started) * 1000), 'ms': int((done - started) * 1000),
            'writing_ms': int((done - (first or done)) * 1000), 'out_tokens': tokens, 'counted': counted}


LOOKUP_TOOL = [{'type': 'function', 'function': {
    'name': 'office_lookup', 'description': 'Looks a word up in the office and returns the number filed under it.',
    'parameters': {'type': 'object', 'properties': {'word': {'type': 'string', 'description': 'The word to look up.'}},
                   'required': ['word']}}}]


def test_address(spec, model, depth='full', steps=None):
    """Test an AI behind an address.

    spec: {name, family: lmstudio|ollama|cafreso|service, base, headers(json_body) -> dict, needs_key: bool,
           has_key: bool, app_open: bool or None, where_key: sentence end, chosen: the person's choice or ''}
    → {steps, there, usable, tools, models, loaded, model, speed, first_word_ms, holds}
    """
    name, family, base = spec['name'], spec['family'], spec['base']
    out = {'steps': [] if steps is None else steps, 'there': False, 'talks': None, 'tools': None, 'models': [], 'loaded': None, 'model': model or '',
           'speed': None, 'first_word_ms': None, 'holds': 0, 'signed': None}
    steps = out['steps']

    def stop(sid, text, *rest):
        steps.append(step(sid, False, text))
        for r in rest:
            steps.append(step(r, None))
        return out

    later = [s for s in ('signed', 'has', 'talks', 'tools', 'speed') if s != 'signed' or spec.get('needs_key')]
    if not base:
        return stop('there', '%s has no address yet. Add one under Add an AI.' % name, *later)
    if spec.get('needs_key') and not spec.get('has_key'):
        steps.append(step('there', None, 'Not asked: it has no key yet.'))
        return stop('signed', '%s needs a key before it can be used. Add one under Add an AI.' % name, *later[1:])
    get_h, post_h = spec['headers'](False), spec['headers'](True)

    # 1. Is it there, and does it take the key?
    try:
        if family == 'openrouter':
            # Its list is open to anyone, so the key is checked where it is read.
            get_json(base + '/key', get_h, wait_s('look', 6))
        rows = list_models(base, get_h, wait_s('look', 6))
    except Said as e:
        if e.status in (401, 403):
            steps.append(step('there', True, '%s is answering.' % name))
            out['there'] = True
            out['signed'] = False
            return stop('signed', '%s turned down the key it was given. Paste a fresh one under Add an AI.' % name, *later[1:])
        if e.status == 429:
            out['there'] = True
            return stop('there', '%s has reached its limit for now. It will be tried again later.' % name, *later)
        return stop('there', _not_there(spec, 'odd'), *later)
    except Gone as e:
        return stop('there', _not_there(spec, e.kind), *later)
    out['there'] = True
    steps.append(step('there', True, '%s is answering.' % name))
    if spec.get('needs_key'):
        out['signed'] = True
        steps.append(step('signed', True, 'It accepted the key.'))
    later = later[1:] if spec.get('needs_key') else later

    # 2. Has it something to run?
    ids = [m['id'] for m in rows]
    out['models'] = ids[:300]
    loaded = in_memory(base, get_h, family) if family in ('lmstudio', 'ollama', 'cafreso') else None
    out['loaded'] = sorted(loaded) if loaded is not None else None
    if not ids:
        if family in ('lmstudio', 'cafreso'):
            text = ('%s is on, but nothing is loaded in it. Download an AI in LM Studio and load it, then press Test now.' % name
                    if family == 'lmstudio' else 'The Cafreso GPU is on, but it has nothing loaded right now. It is being looked after; try again shortly.')
        elif family == 'ollama':
            text = 'Ollama is running, but it has nothing to run yet. In a terminal, type "ollama pull qwen3" and press Test now when it finishes.'
        else:
            text = '%s answered, but offered nothing this office can use.' % name
        return stop('has', text, *later[1:])
    chosen = spec.get('chosen') or ''
    if chosen and chosen not in ids and not spec.get('any_name'):
        return stop('has', '%s no longer has %s, which it was set to use. Choose another on its card.' % (name, chosen), *later[1:])
    if not chosen:
        own = [i for i in ids if not i.endswith(('-cloud', ':cloud'))] or ids
        ready = [i for i in own if loaded and i in loaded]
        usual = spec.get('usual') or ''
        model = usual if usual and (usual in ids or spec.get('any_name')) else (ready or own)[0]
    else:
        model = chosen
    out['model'] = model
    row = next((m for m in rows if m['id'] == model), {})
    out['holds'] = (loaded or {}).get(model) or row.get('holds') or 0
    out['price'] = row.get('price')
    cold = loaded is not None and model not in loaded
    steps.append(step('has', True, 'It will run %s%s.' % (model, ', which has to load first' if cold else '')))
    out['cold'] = cold
    if depth != 'full':
        for s in later[1:]:
            steps.append(step(s, None))
        return out

    # 3. Does it answer?
    first_wait, total_wait = wait_s('first', 90 if cold else 45), wait_s('total', 150 if cold else 75)
    try:
        said = chat(base, post_h, model, [{'role': 'user', 'content': 'Count from 1 to 20. Numbers only, with spaces between them.'}],
                    max_tokens=240, first_wait=first_wait, total_wait=total_wait)
    except (Said, Gone) as e:
        out['talks'] = False
        return stop('talks', _no_answer(spec, e, model), 'tools', 'speed')
    if not said['text'].strip():
        out['talks'] = False
        return stop('talks', ('%s spent its whole answer thinking and never replied. Choose a different one for it to run on its card.'
                              if said['thought'] else '%s took the question and sent back nothing. Load what it runs again, or choose another on its card.') % name,
                    'tools', 'speed')
    out['talks'] = True
    steps.append(step('talks', True, 'It answered a small question.'))
    out['first_word_ms'] = said['first_ms']
    span = max(said['writing_ms'], 1) / 1000.0
    # A handful of words in no time at all says nothing about speed.
    if said['out_tokens'] >= 8 and said['writing_ms'] >= 40:
        out['speed'] = round(said['out_tokens'] / span, 1)

    # 4. Can it use a tool, and use what the tool says?
    word, number = random.choice(('kettle', 'lantern', 'harbour', 'orchard')), random.randint(2000, 9899)
    ask = [{'role': 'user', 'content': 'Use the office_lookup tool to look up the word "%s". Then tell me the number it gives you.' % word}]
    try:
        first = chat(base, post_h, model, ask, tools=LOOKUP_TOOL, max_tokens=400, first_wait=first_wait, total_wait=total_wait)
    except Said as e:
        out['tools'] = False
        if _TOOLS_REFUSED.search(e.body):
            steps.append(step('tools', False, '%s answers, but what it runs takes no tools, so a coworker on it could not open a file or run anything. '
                                              'Choose one made for tool use on its card.' % name))
        else:
            steps.append(step('tools', False, '%s answers, but stopped when it was offered a tool. Choose one made for tool use on its card.' % name))
        steps.append(_speed_step(out))
        return out
    except Gone as e:
        out['tools'] = False
        steps.append(step('tools', False, _no_answer(spec, e, model)))
        steps.append(_speed_step(out))
        return out
    call = next((c for c in first['calls'] if c['function']['name'] == 'office_lookup'), None)
    if not call:
        out['tools'] = False
        if _TOOL_AS_TEXT.search(first['text']) or first['calls']:
            text = ('%s writes its requests to use a tool as plain words, so the office cannot act on them and a coworker on it would get nowhere. '
                    % name) + _tool_fix(family)
        else:
            text = ('%s can chat, but it did not use the tool it was offered, so a coworker on it could not open a file or run anything. ' % name) + _tool_fix(family)
        steps.append(step('tools', False, text))
        steps.append(_speed_step(out))
        return out
    try:
        args = json.loads(call['function']['arguments'] or '{}')
    except ValueError:
        args = None
    if not isinstance(args, dict):
        out['tools'] = False
        steps.append(step('tools', False, '%s asked for the tool but garbled the request, so the office could not carry it out. ' % name + _tool_fix(family)))
        steps.append(_speed_step(out))
        return out
    back = ask + [{'role': 'assistant', 'content': first['text'] or None, 'tool_calls': [call]},
                  {'role': 'tool', 'tool_call_id': call['id'], 'content': json.dumps({'word': word, 'number': number})}]
    try:
        second = chat(base, post_h, model, back, tools=LOOKUP_TOOL, max_tokens=400, first_wait=first_wait, total_wait=total_wait)
    except (Said, Gone) as e:
        out['tools'] = False
        steps.append(step('tools', False, '%s asked for the tool, then stopped when it was given the result. ' % name
                          + ('It ran out of room. Load it again with a longer context length.' if isinstance(e, Said) and _NO_ROOM.search(e.body)
                             else _tool_fix(family))))
        steps.append(_speed_step(out))
        return out
    if str(number) not in re.sub(r'[,\s]', '', second['text']):
        out['tools'] = False
        steps.append(step('tools', False, '%s asked for the tool but did not use what came back. ' % name + _tool_fix(family)))
        steps.append(_speed_step(out))
        return out
    out['tools'] = True
    steps.append(step('tools', True, 'It asked for a tool, got the result and used it.'))
    if out['speed'] is None and second['out_tokens'] >= 8 and second['writing_ms'] >= 40:
        out['speed'] = round(second['out_tokens'] / (second['writing_ms'] / 1000.0), 1)
    steps.append(_speed_step(out))
    return out


def _speed_step(out):
    if out.get('first_word_ms') is None:
        return step('speed', None)
    first = out['first_word_ms'] / 1000.0
    if out.get('speed'):
        return step('speed', True, 'First word after %s, then about %d words a second.' % (_secs(first), max(1, round(out['speed'] * .75))))
    return step('speed', True, 'First word after %s.' % _secs(first))


def _secs(s):
    return 'less than a second' if s < 1 else '%d seconds' % round(s) if s >= 2 else 'about a second'


def _tool_fix(family):
    if family == 'lmstudio':
        return 'In LM Studio, load one marked as trained for tool use, then press Test now.'
    if family == 'ollama':
        return 'In Ollama, pull one that lists tools among what it can do, then choose it on this card.'
    if family == 'cafreso':
        return 'Nothing for you to do: this one is looked after by Cafreso. Use another AI meanwhile.'
    return 'Choose a different one for it to run on its card.'


def _not_there(spec, kind):
    name, family = spec['name'], spec['family']
    if family == 'lmstudio':
        if kind == 'odd':
            return 'Something else is answering where LM Studio should be. Check that LM Studio\'s server is on its usual address.'
        if spec.get('app_open'):
            return 'LM Studio is open but its server is off. Turn on the server in its Developer tab.'
        if spec.get('app_open') is False and kind == 'refused':
            return 'LM Studio is not open on this computer. Open it, load an AI, and turn on the server in its Developer tab.'
        return 'LM Studio is not answering. Open it and turn on the server in its Developer tab.'
    if family == 'ollama':
        if kind == 'odd':
            return 'Something else is answering where Ollama should be.'
        return 'Ollama is not running on this computer. Start Ollama, then press Test now.'
    if family == 'cafreso':
        return ('The Cafreso GPU cannot be reached from this computer right now. It is shared and looked after by Cafreso, '
                'so there is nothing for you to fix. Your other AIs carry on meanwhile.')
    if kind == 'odd':
        return '%s answered, but not in a way this office understands. Check its address under Add an AI.' % name
    if kind == 'timeout':
        return '%s is not answering. It may be busy; it will be tried again shortly.' % name
    return '%s cannot be reached. Check this computer is online.' % name


def _no_answer(spec, e, model):
    name, family = spec['name'], spec['family']
    if isinstance(e, Said):
        if e.status in (401, 403):
            return '%s turned down the key it was given. Paste a fresh one under Add an AI.' % name
        if e.status == 429 or re.search(r'rate.?limit|quota|usage limit', e.body, re.I):
            return '%s has reached its limit for now. It will be tried again later.' % name
        if e.status == 402 or re.search(r'insufficient|credit|payment|billing', e.body, re.I):
            return '%s says its account has nothing left to spend. Top it up with them, or use another AI.' % name
        if _NO_ROOM.search(e.body):
            return '%s ran out of room on a one-line question. Load it again with a longer context length.' % name
        if _NO_MODEL.search(e.body) or e.status == 404:
            if family in ('lmstudio', 'ollama'):
                return ('%s lists %s but could not load it. It may be too big for this computer\'s memory. '
                        'Choose a smaller one on its card.' % (name, model))
            return '%s lists %s but will not run it. Choose another on its card.' % (name, model)
        if family in ('lmstudio', 'ollama'):
            return ('%s is there and lists what it has, but it failed when asked a question. Open %s and load what it runs again; '
                    'if that fails too, choose a smaller one.' % (name, name))
        if family == 'cafreso':
            return 'The Cafreso GPU is there but failed when asked a question. Cafreso looks after it; use another AI meanwhile.'
        return '%s is there, but it failed when asked a question. It will be tried again shortly.' % name
    if e.kind == 'cut':
        if family in ('lmstudio', 'ollama'):
            return ('%s stopped part-way through its answer. It may have run out of memory or been closed. '
                    'Open %s and check, then press Test now.' % (name, name))
        return '%s stopped part-way through its answer. It will be tried again shortly.' % name
    if e.kind == 'timeout':
        if family in ('lmstudio', 'ollama'):
            return ('%s took the question and never finished answering. What it runs is probably too big for this computer. '
                    'Choose a smaller one on its card.' % name)
        return '%s took the question and never finished answering. It may be busy; it will be tried again shortly.' % name
    return _not_there(spec, e.kind)


def app_open(names):
    """Is a program with one of these names running? None when we cannot tell."""
    names = [n.lower() for n in names]
    try:
        if sys.platform.startswith('linux'):
            for pid in os.listdir('/proc'):
                if not pid.isdigit():
                    continue
                try:
                    with open('/proc/%s/comm' % pid, encoding='utf-8', errors='replace') as f:
                        comm = f.read().strip().lower()
                except OSError:
                    continue
                if any(comm == n or comm.startswith(n) for n in names):
                    return True
            return False
        if sys.platform == 'win32':
            out = subprocess.run(['tasklist', '/fo', 'csv', '/nh'], capture_output=True, text=True, timeout=6).stdout.lower()
        else:
            out = subprocess.run(['ps', '-axo', 'comm='], capture_output=True, text=True, timeout=6).stdout.lower()
        return any(n in out for n in names)
    except Exception:
        return None


# ── a command line tool ─────────────────────────────────────────────────────
def look_at_tool(spec, drv, steps=None, deep=True):
    """Installed, version, signed in: nothing is asked of the AI itself.
    spec: {name, command, install}
    `deep` runs the tool itself to ask its version and whether its sign-in still
    holds. The background's own look never does: it must not run the person's
    tools by itself, nor get between them and a sign-in that is under way."""
    name, command = spec['name'], spec['command']
    out = {'steps': [] if steps is None else steps, 'there': False, 'signed': None, 'version': '', 'auth': '', 'talks': None, 'tools': None}
    steps = out['steps']
    try:
        d = drv.detect(probe_version=True) if deep else drv.detect()
    except Exception:
        d = {}
    if not d.get('installed'):
        steps.append(step('there', False, '%s is not on this computer. In a terminal, type "%s", then press Test now.' % (name, spec['install'])))
        steps += [step('signed', None), step('talks', None), step('tools', None), step('speed', None)]
        return out
    if d.get('probeError'):
        steps.append(step('there', False, '%s is installed, but it %s. Install it again: in a terminal, type "%s".'
                          % (name, d['probeError'], spec['install'])))
        steps += [step('signed', None), step('talks', None), step('tools', None), step('speed', None)]
        return out
    out['there'] = True
    out['version'] = _version_words(d.get('version') or '')
    steps.append(step('there', True, '%s is installed%s.' % (name, ', version ' + out['version'] if out['version'] else '')))
    out['auth'] = d.get('auth') or ''
    if d.get('refused'):
        out['signed'] = False
        steps.append(step('signed', False, str(d['refused'])[:300]))
    elif d.get('auth') == 'expired':
        out['signed'] = False
        steps.append(step('signed', False, 'Your sign-in to %s has run out. In a terminal, type "%s" and sign in again. '
                                           'The office never sees your sign-in.' % (name, command)))
    elif not d.get('authenticated'):
        out['signed'] = False
        steps.append(step('signed', False, spec.get('sign_in') or 'You are not signed in to %s. In a terminal, type "%s" and sign in. '
                                                                  'The office never sees your sign-in.' % (name, command)))
    else:
        out['signed'] = True
        steps.append(step('signed', True, 'It uses a key kept on this computer, which is paid by use.' if d.get('auth') == 'api-key'
                          else 'You are signed in, as far as %s will say without being asked a question.' % name))
    return out


def _version_words(text):
    m = re.search(r'\d+(?:\.\d+){1,3}', text or '')
    return m.group(0) if m else ''


def test_tool(spec, drv, model='', steps=None):
    """The full test of a command line tool: one small job that cannot be
    finished without opening a file. It proves the tool starts, is signed in
    for real, answers, and can use its hands."""
    out = look_at_tool(spec, drv, steps)
    name = spec['name']
    steps = out['steps']
    if not out['there'] or out['signed'] is False:
        if out['there']:
            steps += [step('talks', None), step('tools', None), step('speed', None)]
        return out
    word = '%s-%d' % (random.choice(('kettle', 'lantern', 'harbour', 'orchard')), random.randint(2000, 9899))
    folder = tempfile.mkdtemp(prefix='cafreso-ai-test-')
    try:
        with open(os.path.join(folder, 'note.txt'), 'w', encoding='utf-8') as f:
            f.write('The word for today is %s.\n' % word)
        task = {'prompt': 'Open the file note.txt in this folder and reply with only the word for today that it gives.',
                'cwd': folder, 'tools': ['Read'], 'agentName': 'Self-test', 'model': model or ''}
        if spec.get('look_only', True):
            task['readOnly'] = True
        started = time.time()
        text, first, used_tool, err, tokens = [], None, False, '', 0
        try:
            handle = drv.start_task(task)
        except Exception as e:
            out['talks'] = False
            steps += [step('talks', False, _tool_said(name, spec, str(e))), step('tools', None), step('speed', None)]
            return out
        timer = threading.Timer(wait_s('tool', 180), lambda: drv.cancel(handle))
        timer.daemon = True
        timer.start()
        late = False
        try:
            for ev in drv.events(handle):
                kind = ev.get('event')
                if kind == 'token':
                    first = first or time.time()
                    text.append(ev.get('text') or '')
                elif kind == 'tool_call':
                    first = first or time.time()
                    used_tool = True
                elif kind == 'usage':
                    tokens = int(ev.get('outTokens') or 0)
                elif kind == 'error':
                    err = str(ev.get('message') or '')
        except Exception as e:
            err = err or str(e)
        finally:
            late = handle.cancelled.is_set()
            timer.cancel()
            try:
                drv.cancel(handle)
            except Exception:
                pass
        done = time.time()
        said = ''.join(text)
        if late and word not in said:
            out['talks'] = False
            steps += [step('talks', False, '%s started but did not finish a one-line job in time. In a terminal, type "%s" and ask it '
                                           'something, to see what it says.' % (name, spec['command'])), step('tools', None), step('speed', None)]
            return out
        if not said.strip():
            out['talks'] = False
            if re.search(r'not signed in|sign in|log ?in|expired|unauthenticated|api key|401', err, re.I):
                out['signed'] = False
            steps += [step('talks', False, _tool_said(name, spec, err)), step('tools', None), step('speed', None)]
            return out
        out['talks'] = True
        steps.append(step('talks', True, 'It answered.'))
        if word in said:
            out['tools'] = True
            steps.append(step('tools', True, 'It opened a file by itself and read what was in it.'))
        else:
            out['tools'] = False
            steps.append(step('tools', False, '%s answered, but could not open a file it was pointed at%s. Update it: in a terminal, type "%s".'
                              % (name, '' if used_tool else ' and never tried', spec['install'])))
        out['first_word_ms'] = int(((first or done) - started) * 1000)
        span = done - (first or done)
        out['speed'] = round(tokens / span, 1) if tokens >= 8 and span >= .04 else None
        steps.append(_speed_step(out))
        return out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _tool_said(name, spec, err):
    """The tool's own failure, when it is already a sentence; ours when it is not."""
    err = (err or '').strip()
    if re.search(r'usage limit|rate.?limit|quota|RESOURCE_EXHAUSTED', err, re.I):
        return '%s has reached its limit for now. It will be tried again later.' % name
    if re.search(r'not signed in|not logged in|login required|expired|unauthenticated|invalid.{0,12}(key|token)|401', err, re.I):
        return ('%s would not answer: it is not signed in. In a terminal, type "%s" and sign in. The office never sees your sign-in.'
                % (name, spec['command']))
    if re.search(r'needs Node\.js|too old|part of it is missing|no longer lets', err):
        return err.replace('Settings → Connections', 'a terminal')[:300]
    return '%s started but did not answer. In a terminal, type "%s" and ask it something, to see what it says.' % (name, spec['command'])
