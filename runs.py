"""Server-owned agent runs.

A job given to a coworker used to live in the browser tab that started it: close
the tab and the run was gone, with nothing to come back to. A run started here
lives in the office's own server. Every step is appended to a file as it
happens, so any screen (the office page, a phone) can open the run later, read
what happened from any point, stop it, or continue it with a follow-up.

    <state>/runs/<id>.jsonl      one JSON object per line, in order

Event types, each with `n` (0, 1, 2 ...) and `at` (ms):

    started       agentId, agentName, prompt, maxTurns, maxTokens, continues
    note          turn, text: something about the run, such as a backup brain
    reply         turn, text, tokens
    tool          turn, name, arg
    tool_result   turn, name, text, ok
    finished      status, summary, error, turns, tokens, writes, warning

`status` is one of done, error, cancelled, out_of_turns, interrupted. A run with
no `finished` line is still running, or the server died under it; `reconcile()`
at start-up closes those as interrupted so nothing claims to be running forever.

The engine does not know how to reach a model or run a tool. It is handed four
functions (see `Engine`), which serve.py fills in with the night runner's own:
the same brain, the same tool grammar, the same vault permission checks. So a
run here can read, search, fetch and file notes; it has no shell, no publishing
and no money, exactly like the night shift.
"""
import json
import os
import re
import threading
import time
import uuid

import job_state

MAX_TURNS_DEFAULT = 24
MAX_TURNS_CAP = 60
MAX_TOKENS_DEFAULT = 2048
MAX_TOKENS_CAP = 8192
MAX_RUNNING = 4
PROMPT_MAX = 20000
RESULT_MAX = 6000          # what of a tool's answer is kept in the log and sent back
LIST_MAX = 200
_ID_RE = re.compile(r'^run_[0-9a-f]{16}$')
FINAL = ('done', 'error', 'cancelled', 'out_of_turns', 'interrupted')


def _now():
    return int(time.time() * 1000)


def _clamp(v, default, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, n))


def clean(v):
    """`v` with its text fit to write down. Half a character pair is joined to
    its other half when that came next, and shown as unreadable when not: an AI
    can split an emoji over two pieces, and an old file name can be any bytes."""
    if isinstance(v, str):
        return v.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace')
    if isinstance(v, dict):
        return {clean(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    return v


class Store(object):
    """The run files. One lock; appends are short."""

    def __init__(self, root):
        self.root = str(root)
        self._lock = threading.Lock()
        self._count = {}          # id -> events written so far
        self._told = {}           # id -> (events counted, summary)

    def _path(self, rid):
        if not _ID_RE.match(rid or ''):
            raise KeyError(rid)
        return os.path.join(self.root, rid + '.jsonl')

    def create(self):
        os.makedirs(self.root, exist_ok=True)
        rid = 'run_' + uuid.uuid4().hex[:16]
        with self._lock:
            open(self._path(rid), 'a', encoding='utf-8').close()
            self._count[rid] = 0
        return rid

    def drop(self, rid):
        """Take away a run that never began."""
        with self._lock:
            self._count.pop(rid, None)
            self._told.pop(rid, None)
            try:
                os.unlink(self._path(rid))
            except OSError:
                pass

    def append(self, rid, kind, **data):
        with self._lock:
            n = self._count.get(rid)
            if n is None:
                n = len(self._read(rid))
            ev = clean(dict(data, n=n, at=_now(), type=kind))
            path = self._path(rid)
            # A crash can leave the last line cut short with no line ending.
            # Start on a fresh line, or this event is glued to that one and
            # both are lost.
            lead = ''
            try:
                with open(path, 'rb') as f:
                    f.seek(0, os.SEEK_END)
                    if f.tell() > 0:
                        f.seek(-1, os.SEEK_END)
                        if f.read(1) != b'\n':
                            lead = '\n'
            except OSError:
                pass
            with open(path, 'a', encoding='utf-8') as f:
                f.write(lead + json.dumps(ev, ensure_ascii=False) + '\n')
                f.flush()
            self._count[rid] = n + 1
        return ev

    def _read(self, rid):
        out = []
        try:
            # A full disk can cut a line in the middle of a character.
            with open(self._path(rid), 'r', encoding='utf-8', errors='replace') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue   # a line cut short by a crash is skipped
                    if isinstance(ev, dict):
                        out.append(ev)
        except FileNotFoundError:
            raise KeyError(rid)
        return out

    def events(self, rid, after=-1):
        with self._lock:
            evs = self._read(rid)
        return [e for e in evs if e.get('n', -1) > after]

    def has_after(self, rid, after):
        """Whether there may be events after `after`, without reading the file."""
        with self._lock:
            n = self._count.get(rid)
        return n is None or n - 1 > after

    def ids(self):
        try:
            names = os.listdir(self.root)
        except FileNotFoundError:
            return []
        return [n[:-6] for n in names if n.endswith('.jsonl') and _ID_RE.match(n[:-6])]

    def summary(self, rid):
        """A run reads the same until something is added to it, so an office with
        thousands of them does not read every file on every look."""
        with self._lock:
            n, (at, told) = self._count.get(rid), self._told.get(rid, (None, None))
        if told is not None and n == at:
            return dict(told)
        evs = self.events(rid)
        out = summarize(rid, evs)
        # Not counted here (n is None) means another office may still be adding to it.
        if n is not None or out['finishedAt'] is not None:
            with self._lock:
                self._told[rid] = (n, dict(out))
        return out


def summarize(rid, evs):
    """What a list or a header needs, from the events alone."""
    first = evs[0] if evs and evs[0].get('type') == 'started' else {}
    last = evs[-1] if evs and evs[-1].get('type') == 'finished' else None
    turns = sum(1 for e in evs if e.get('type') == 'reply')
    tokens = sum(int(e.get('tokens') or 0) for e in evs if e.get('type') == 'reply')
    if last and last.get('tokens'):
        tokens = last['tokens']        # a command-line agent reports one total, at the end
    work = {}
    if first.get('work'):    # a workbench job (workbench.py)
        answered = {e.get('id') for e in evs if e.get('type') == 'approval_done'}
        work = {'kind': 'work', 'waiting': not last and any(
                    e.get('type') == 'approval' and e.get('id') not in answered for e in evs),
                'changes': (last or {}).get('changes') or [], 'partial': bool((last or {}).get('partial'))}
        work.update({k: first.get(k) or '' for k in ('driver', 'model', 'cwd', 'access', 'billing', 'helperOf')})
        said = [last] if (last or {}).get('cost') is not None else [e for e in evs if e.get('type') == 'reply']
        work.update({k: sum(int(e.get(k) or 0) for e in said) for k in ('inTokens', 'outTokens')})
        # costKnown false: at least this much, and some of it at a price nobody told us.
        work['cost'] = round(sum(e.get('cost') or 0 for e in said), 6)
        work['costKnown'] = all(e.get('cost') is not None for e in said if e.get('tokens'))
        work['via'] = first.get('via') or {}
        step = next((e for e in reversed(evs) if e.get('type') in ('tool', 'reply')), None)
        work['doing'] = {k: step.get(k) or '' for k in ('name', 'arg')} if step and not last else {}
    return {
        **work,
        'id': rid,
        'agentId': first.get('agentId', ''),
        'agentName': first.get('agentName', ''),
        'prompt': (first.get('prompt') or '')[:300],
        'continues': first.get('continues') or '',
        'startedAt': first.get('at') or (evs[0].get('at') if evs else 0),
        'finishedAt': last.get('at') if last else None,
        'status': last.get('status') if last else 'running',
        'summary': (last or {}).get('summary', ''),
        'error': (last or {}).get('error', ''),
        'warning': (last or {}).get('warning', ''),
        'writes': (last or {}).get('writes', []),
        'turns': turns,
        'tokens': tokens,
        'events': len(evs),
    }


def messages_from(evs):
    """The conversation a finished run had, rebuilt from its log, so a follow-up
    continues it instead of starting from the brief again."""
    msgs = []
    pending = None
    for e in evs:
        t = e.get('type')
        if t == 'started':
            msgs.append({'role': 'user', 'content': e.get('prompt') or ''})
        elif t == 'reply':
            msgs.append({'role': 'assistant', 'content': e.get('text') or ''})
        elif t == 'tool':
            pending = e.get('name')
        elif t == 'tool_result':
            msgs.append({'role': 'user', 'content': tool_turn(e.get('name') or pending or 'TOOL', e.get('text') or '')})
            pending = None
    return msgs


def tool_turn(name, result):
    return ('TOOL RESULT [%s]:\n%s\n\nContinue. Use one more tool if you need it, '
            'or finish with your answer.' % (name, result))


class Engine(object):
    """Starts runs and owns their threads.

    system_for(agent_id, agent_name) -> the system prompt for this coworker
    ask(agent_id, messages, max_tokens) -> (text, tokens[, note]), raising on a brain failure
    find_tool(text) -> (name, arg, body) or None
    run_tool(agent_id, name, arg, body) -> (result text, ok, wrote path or None)
    check(replies, writes) -> a warning sentence or '' (claims the log does not back)
    ask_live(agent_id, messages, max_tokens, on_token) -> as `ask`, telling on_token
        each piece of the reply as it is written. Optional.
    on_finish(summary) is told about each run that ends. Optional.
    """

    def __init__(self, store, system_for, ask, find_tool, run_tool, check=None, error_text=None,
                 ask_live=None, on_finish=None):
        self.store = store
        self.system_for = system_for
        self.ask = ask
        self.find_tool = find_tool
        self.run_tool = run_tool
        self.check = check or (lambda replies, writes: '')
        self.error_text = error_text or (lambda e: str(e)[:300])
        self.ask_live = ask_live
        self.on_finish = on_finish
        self._news = threading.Condition()
        self._ticks = 0           # goes up whenever a follower may have something new
        self._drafts = {}         # id -> [turn, pieces of the reply being written]
        self._lock = threading.Lock()
        self._live = {}           # id -> threading.Event (set = stop asked)
        self._closed = set()      # ids whose 'finished' line is already written

    def reconcile(self):
        """Close every run the last server left open. A Home job that kept its
        own record is left for the workbench, which can go on with it."""
        closed = []
        for rid in self.store.ids():
            if rid in self._live:
                continue
            evs = self.store.events(rid)
            if not evs:                  # its first line was never written: nothing to stop or to read
                self.store.drop(rid)
                continue
            if evs[-1].get('type') != 'finished' and not os.path.exists(job_state.record_path(self.store.root, rid)):
                self.store.append(rid, 'finished', status='interrupted', summary='',
                                  error='The office restarted while this was running.',
                                  turns=sum(1 for e in evs if e.get('type') == 'reply'),
                                  tokens=sum(int(e.get('tokens') or 0) for e in evs if e.get('type') == 'reply'),
                                  writes=[], warning='')
                closed.append(rid)
        return closed

    def _tick(self):
        with self._news:
            self._ticks += 1
            self._news.notify_all()

    def _log(self, rid, kind, **data):
        if kind in ('reply', 'finished'):
            with self._news:
                self._drafts.pop(rid, None)
        self.store.append(rid, kind, **data)
        self._tick()

    def _typing(self, rid, turn, piece):
        with self._news:
            if rid in self._closed:
                return
            draft = self._drafts.get(rid)
            if draft is None or draft[0] != turn:
                draft = self._drafts[rid] = [turn, []]
            draft[1].append(piece)
        self._tick()

    def follow(self, rid, after=-1, beat=15.0):
        """What happens in a run, as it happens, until it ends. Yields the log's
        events after `after`; {'type': 'typing', 'turn', 'text'} for each new part
        of the reply being written (with 'reset' on the first one this follower
        gets, which holds everything so far); and None when nothing has happened
        for `beat` seconds, so the caller can check its line is still open."""
        self.store.events(rid, after)       # KeyError when there is no such run
        turn, told, replied = 0, 0, 0
        while True:
            with self._news:
                tick = self._ticks
                draft = self._drafts.get(rid)
                d_turn, pieces = (draft[0], draft[1][:]) if draft else (0, [])
            live = rid in self._live
            if self.store.has_after(rid, after):
                for e in self.store.events(rid, after):
                    after = e.get('n', after)
                    if e.get('type') == 'reply':
                        replied = e.get('turn') or replied
                    yield e
                    if e.get('type') == 'finished':
                        return
            if not live:
                return
            # A draft read just before its reply was logged is old news.
            if d_turn > replied:
                fresh = d_turn != turn
                if fresh:
                    turn, told = d_turn, 0
                if len(pieces) > told:
                    ev = {'type': 'typing', 'turn': turn, 'text': ''.join(pieces[told:])}
                    if fresh:
                        ev['reset'] = True
                    told = len(pieces)
                    yield ev
            with self._news:
                quiet = self._ticks == tick and not self._news.wait_for(lambda: self._ticks != tick, beat)
            if quiet:
                yield None

    def running(self):
        with self._lock:
            return list(self._live.keys())

    def start(self, req):
        """Returns (status code, body). 202 with the run's id when it started."""
        prompt = str(req.get('prompt') or '').strip()
        if not prompt:
            return 400, {'error': 'Say what the job is.'}
        if len(prompt) > PROMPT_MAX:
            return 400, {'error': 'That job is too long. Keep it under %d characters.' % PROMPT_MAX}
        agent_id = str(req.get('agentId') or '').strip()[:80]
        agent_name = str(req.get('agentName') or '').strip()[:80]
        max_turns = _clamp(req.get('maxTurns'), MAX_TURNS_DEFAULT, 1, MAX_TURNS_CAP)
        max_tokens = _clamp(req.get('maxTokens'), MAX_TOKENS_DEFAULT, 256, MAX_TOKENS_CAP)
        prior = []
        continues = str(req.get('continueFrom') or '').strip()
        if continues:
            try:
                old = self.store.events(continues)
            except KeyError:
                return 404, {'error': 'There is no run with that id to continue.'}
            if not old or old[-1].get('type') != 'finished':
                return 409, {'error': 'That run is still going. Stop it or wait for it first.'}
            prior = messages_from(old)
            agent_id = agent_id or old[0].get('agentId', '')
            agent_name = agent_name or old[0].get('agentName', '')
        with self._lock:
            if len(self._live) >= MAX_RUNNING:
                return 429, {'error': 'The office is already running %d jobs. Wait for one to finish.' % MAX_RUNNING}
            rid = self.store.create()
            stop = threading.Event()
            self._live[rid] = stop
        try:
            self._log(rid, 'started', agentId=agent_id, agentName=agent_name, prompt=prompt,
                      maxTurns=max_turns, maxTokens=max_tokens, continues=continues)
        except Exception:
            with self._lock:
                self._live.pop(rid, None)
            self.store.drop(rid)         # or it would be listed as working for ever
            raise
        t = threading.Thread(target=self._run, name='run-' + rid, daemon=True,
                             args=(rid, stop, agent_id, agent_name, prompt, prior, max_turns, max_tokens))
        t.start()
        return 202, {'id': rid}

    def cancel(self, rid):
        """Stop a run now. The brain may be minutes into an answer and cannot be
        interrupted, so the run is closed here and the late answer is dropped
        when it arrives, instead of the run saying "running" until then."""
        with self._lock:
            stop = self._live.get(rid)
        if stop is None:
            return False
        stop.set()
        self._finish(rid, status='cancelled', summary='', error='', turns=0, tokens=0, writes=[], warning='')
        return True

    def _finish(self, rid, **fields):
        """Write the one 'finished' line a run gets and free its place."""
        with self._lock:
            if rid in self._closed:
                return False
            self._closed.add(rid)
        try:
            self._log(rid, 'finished', **fields)
        finally:
            with self._lock:
                self._live.pop(rid, None)
        if self.on_finish:
            try:
                self.on_finish(self.store.summary(rid))
            except Exception:                                       # noqa: BLE001
                pass
        return True

    def _run(self, rid, stop, agent_id, agent_name, prompt, prior, max_turns, max_tokens):
        turns, tokens, writes, replies, noted = 0, 0, [], [], ''
        status, error, summary = 'out_of_turns', '', ''
        try:
            messages = [{'role': 'system', 'content': self.system_for(agent_id, agent_name)}]
            messages += prior
            messages.append({'role': 'user', 'content': prompt})
            while turns < max_turns:
                if stop.is_set():
                    status = 'cancelled'
                    break
                if self.ask_live:
                    answer = self.ask_live(agent_id, messages, max_tokens,
                                           lambda piece, turn=turns + 1: self._typing(rid, turn, piece))
                else:
                    answer = self.ask(agent_id, messages, max_tokens)
                text, used = answer[:2]
                if stop.is_set():
                    # Stopped while the brain was answering: the run is already
                    # closed, and this answer is not part of it.
                    status = 'cancelled'
                    break
                turns += 1
                tokens += int(used or 0)
                note = answer[2] if len(answer) > 2 else ''
                if note and note != noted:
                    noted = note
                    self._log(rid, 'note', turn=turns, text=note)
                replies.append(text or '')
                self._log(rid, 'reply', turn=turns, text=text or '', tokens=int(used or 0))
                hit = self.find_tool(text or '')
                if not hit:
                    status, summary = 'done', (text or '').strip()[-600:]
                    break
                if stop.is_set():
                    status = 'cancelled'
                    break
                name, arg, body = hit[0], hit[1], hit[2]
                self._log(rid, 'tool', turn=turns, name=name, arg=(arg or '').strip()[:500])
                result, ok, wrote = self.run_tool(agent_id, name, arg, body)
                result = str(result or '')[:RESULT_MAX]
                if wrote:
                    writes.append({'name': name, 'path': wrote, 'at': _now()})
                self._log(rid, 'tool_result', turn=turns, name=name, text=result, ok=bool(ok))
                messages.append({'role': 'assistant', 'content': text or ''})
                messages.append({'role': 'user', 'content': tool_turn(name, result)})
            if status == 'out_of_turns':
                error = 'Stopped after %d steps without finishing. Continue it to give it more.' % max_turns
        except Exception as e:                                      # noqa: BLE001
            status, error = 'error', self.error_text(e)
        warning = ''
        try:
            warning = self.check(replies, writes) or ''
        except Exception:                                           # noqa: BLE001
            warning = ''
        try:
            self._finish(rid, status=status, summary=summary, error=error,
                         turns=turns, tokens=tokens, writes=writes, warning=warning)
        finally:
            with self._lock:
                self._live.pop(rid, None)
                self._closed.discard(rid)

    def list(self, limit=50):
        out = []
        for rid in self.store.ids():
            try:
                out.append(self.store.summary(rid))
            except KeyError:
                continue
        out.sort(key=lambda r: r.get('startedAt') or 0, reverse=True)
        return out[:max(1, min(LIST_MAX, int(limit or 50)))]

    def get(self, rid, after=-1):
        evs = self.store.events(rid)
        return {'run': summarize(rid, evs), 'events': [e for e in evs if e.get('n', -1) > after]}
