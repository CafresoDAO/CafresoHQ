#!/usr/bin/env python3
"""Many jobs at once, jobs that wait and repeat, and agents that hand work on.

crew.py decides which job starts and when. The clock is checked on its own; the
rest runs against a real serve.py and a stand-in model that takes its time:

  · jobs past the limit wait, start by themselves, and are never refused;
  · two jobs that change one folder take turns; a look-only one does not wait;
  · a follow-up sent while a job works starts after it, with what it did;
  · when the job before it was stopped, the follow-up waits for the person;
  · an agent's helpers work side by side, look only, and get no tools to delegate;
  · an agent hands its job on once, with no more access than it had, and a chain
    of hand-offs ends;
  · bringing in another AI waits for the person's yes;
  · a repeating job starts once per time, once after a missed night, never twice
    at once, and pauses after three failures;
  · a night shift asks for the next piece until nothing is left;
  · a command agreed beforehand runs, any other still asks;
  · a night shift ends with its last hour, with the repeating job it belongs to,
    and at the day's spending limit, also after running out of steps;
  · a long queue is quick to look at, and a file Windows holds for a moment is
    tried again;
  · costs: known, free, and "not known" never shown as nothing; the day's limit
    holds what starts by itself;
  · a job waiting for a yes leaves its place free, and a repeating job outlives
    a crash as itself: not started twice, not asked again, its count whole.
"""
import http.server
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import crew      # noqa: E402
import prices    # noqa: E402
from test_any_ai_does_real_work_in_a_folder import FAILS, check, free_port  # noqa: E402

ASKED, SLOW, NOW_IN, MOST = [], {}, [0], [0]
LOCK = threading.Lock()


def answer(body):
    """What the stand-in says, from the words of the job. → text or [(tool, args)]"""
    msgs = body['messages']
    first = [m['content'] for m in msgs if m['role'] == 'user'][-1]
    done = [m for m in msgs if m['role'] == 'tool']
    if 'NAP' in first:
        time.sleep(1.2)
    if 'HOLD' in first:
        SLOW['hold'].wait(30)
    if first.startswith('HELP'):
        return done[0]['content'] if done else [('ask_helpers', {'questions': ['NAP what is a?', 'NAP what is b?', 'NAP what is c?']})]
    if first.startswith('PASS'):
        return 'Half done.' if done else [('hand_off', {'task': first.replace('PASS', 'PASS again', 1)})]
    if first.startswith('INVITE'):
        return done[0]['content'] if done else [('ask_helpers', {'questions': ['what is a?'], 'ai': 'LM Studio'})]
    if first.startswith('TEST'):
        return done[-1]['content'] if len(done) > 1 else [('run_command', {'command': 'echo agreed' if not done else 'echo other'})]
    if first.startswith(('SHIFT', 'Carry on')):
        n = sum(1 for m in msgs if 'Carry on' in str(m.get('content')))
        if n >= 2:
            return 'NOTHING LEFT.'
        return 'Wrote part %d.' % n if done else [('write_file', {'path': 'part%d.txt' % n, 'content': 'x'})]
    return 'Finished: ' + first[:40]


class Model(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        b = json.dumps({'data': [{'id': 'slow-model'}]}).encode()
        self.send_response(200)
        self.send_header('content-type', 'application/json')
        self.send_header('content-length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['content-length'])))
        with LOCK:
            ASKED.append(body)
            NOW_IN[0] += 1
            MOST[0] = max(MOST[0], NOW_IN[0])
        try:
            step = answer(body)
            if 'BREAK' in str(body['messages'][-1]['content']):
                self.send_response(400)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('content-type', 'text/event-stream')
            self.end_headers()
            delta = {'content': step} if isinstance(step, str) else {'tool_calls': [
                {'index': n, 'id': 'c%d' % n, 'function': {'name': t, 'arguments': json.dumps(a)}} for n, (t, a) in enumerate(step)]}
            self.wfile.write(b'data: ' + json.dumps({'choices': [{'index': 0, 'delta': delta, 'finish_reason': 'stop'}]}).encode()
                             + b'\n\ndata: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":100}}\n\ndata: [DONE]\n\n')
        except OSError:
            pass
        finally:
            with LOCK:
                NOW_IN[0] -= 1


def clock():
    print('The clock')

    def at(line, start, tz='America/New_York'):
        import datetime
        import zoneinfo
        z = zoneinfo.ZoneInfo(tz)
        ms = int(datetime.datetime.strptime(start, '%Y-%m-%d %H:%M').replace(tzinfo=z).timestamp() * 1000)
        got = crew.Cron(line).after(ms, tz)
        return got and datetime.datetime.fromtimestamp(got / 1000, z).strftime('%Y-%m-%d %H:%M')
    for line, start, want in (
            ('0 2 * * *', '2026-12-23 01:59', '2026-12-23 02:00'), ('0 2 * * *', '2026-12-23 02:00', '2026-12-24 02:00'),
            ('30 9 * * 1-5', '2026-12-25 10:00', '2026-12-28 09:30'), ('0 */6 * * *', '2026-12-31 19:00', '2027-01-01 00:00'),
            ('0 8 * * 7', '2026-12-23 00:00', '2026-12-27 08:00'), ('0 0 29 2 *', '2026-12-23 00:00', '2028-02-29 00:00'),
            ('0 9 1 * 1', '2026-12-29 00:00', '2027-01-01 09:00'), ('0 0 31 2 *', '2026-12-23 00:00', None),
            # The clocks: skipped in spring means an hour later, twice in autumn means once.
            ('30 2 * * *', '2027-03-14 00:00', '2027-03-14 03:30'), ('30 1 * * *', '2027-11-07 01:30', '2027-11-08 01:30')):
        got = at(line, start)
        check('%s after %s' % (line, start), got == want, got)
    for bad in ('', '* * * *', '* * * * *', '*/2 * * * *', '0,1 * * * *', '61 * * * *', '5-1 * * * *', '0 0 * * mon', '0/0 1 * * *'):
        try:
            crew.Cron(bad)
            check('refuses %r' % bad, False)
        except crew.BadTime:
            pass
    now = crew._ms()
    check('a shift ends within a day', now < crew.shift_end('06:00', now, 'UTC') <= now + crew.SHIFT_MAX_MS)

    print('Prices')
    ant, router = {'id': 'anthropic-api', 'costHint': 'metered'}, {'id': 'openrouter', 'costHint': 'metered'}
    check('a listed model is worked out', abs(prices.cost(ant, 'claude-sonnet-5-6', 1000000, 100000) - 3.0) < 1e-9)
    check('repeated input costs less', abs(prices.cost(ant, 'claude-sonnet-5-6', 1000000, 0, 1000000) - 0.1) < 1e-9)
    check('a dated name is the same model', prices.cost(ant, 'claude-haiku-4-5-20251001', 1000000, 0) == 1)
    check('a model nobody listed is not free', prices.cost(ant, 'claude-next', 10, 10) is None and prices.billing(ant, 'claude-next') == 'unknown')
    check('what the service says it charged wins', prices.cost(router, 'x/y', 10, 10, told=0.25) == 0.25)


class Office(object):
    def __init__(self, tmp, mport):
        self.tmp, self.port = tmp, free_port()
        self.base = 'http://127.0.0.1:%d' % self.port
        env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
        at = 'http://127.0.0.1:%d/v1' % mport
        env.update(PORT=str(self.port), HOME=str(tmp / 'home'), HERMES_HOME=str(tmp / 'home' / '.hermes'),
                   CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'state'), CAFRESOHQ_ALLOWED_DIRS=str(tmp / 'Work'), TZ='UTC',
                   CAFRESOHQ_OLLAMA_URL=at, CAFRESOHQ_LMSTUDIO_URL=at, CAFRESOHQ_CLAUDE_BIN=str(tmp / 'none'))
        self.env = env
        self.open()

    def open(self):
        self.log = open(str(self.tmp / 'log'), 'a')
        self.p = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=self.env, stdout=self.log, stderr=self.log)
        for _ in range(100):
            try:
                return urllib.request.urlopen(self.base + '/health', timeout=2).read()
            except OSError:
                time.sleep(0.2)

    def close(self):
        self.p.kill()
        self.p.wait()

    def ask(self, path, body=None, method=None):
        req = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(),
                                     {'content-type': 'application/json'}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def job(self, prompt, cwd, access='look', **more):
        return self.ask('/runs', dict({'prompt': prompt, 'driver': 'ollama', 'model': 'slow-model', 'cwd': str(cwd),
                                       'access': access, 'queue': True}, **more))

    def crew(self):
        return self.ask('/crew')[1]

    def runs(self):
        return self.ask('/runs?limit=200')[1]['runs']

    def named(self, words):
        return [r for r in self.runs() if r['prompt'].startswith(words)]


def wait(what, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(0.15)
    return what()


class Shut(object):
    """A crew whose office is just closing, on a state folder of its own."""

    def __init__(self, o):
        self.dir = o.tmp / 'shut'

    def start_while_closing(self, cwd):
        class Bench(object):
            store, max_live, seen = None, 1, 0

            def start(self, _req, _extra):
                self.seen = 503
                return 503, {'error': 'The office is closing.'}

            def busy(self, _cwd):
                return False
        b = Bench()
        c = crew.Crew(self.dir, b, None, list)
        with c.book.edit() as doc:
            doc['queue'].append(c._item({'prompt': 'x', 'cwd': cwd, 'access': 'look'}, {}))
        c._start(c.book.read()['queue'][0]['id'], crew._ms(), 0)
        left = c.book.read()['queue'][0]
        return [b.seen, left['held'], left.get('starting')]


def rules():
    """What the night shift and the queue decide, with no office round them."""
    print('Where a night shift ends')
    now = crew._ms()

    class Store(object):
        looks, status = 0, 'done'

        def ids(self):
            self.looks += 1
            return []

        def events(self, _rid):
            return [{}]

        def summary(self, _rid):
            return {'status': self.status}

    class Bench(object):
        store, max_live, begun = Store(), 4, ()

        def running(self):
            return []

        def full(self):
            return False

        def busy(self, _cwd):
            return False

        def start(self, req, _extra):
            self.begun += (req['prompt'],)
            return 202, {'id': 'run_1', 'cwd': req['cwd']}
    b, told = Bench(), []
    c = crew.Crew(tempfile.mkdtemp(prefix='crew-'), b, None, list, alert=lambda *a: told.append(a))

    def ended(status, **via):
        b.store.status = status
        c.on_finish({'id': 'run_0', 'via': dict({'kind': 'shift', 'until': now + 3600000}, **via), 'status': status, 'summary': '',
                     'changes': [1], 'driver': 'x', 'model': '', 'access': 'auto', 'cwd': '/w', 'agentName': 'X', 'error': ''})
        return c.book.read()['queue']
    check('out of steps, it goes on', len(ended('out_of_turns')) == 1)
    spent, c.spent = c.spent, lambda *_a: {'cost': 9}
    c.settings({'dayLimit': 5})
    c.tick(now)
    check('but not past the day\'s spending limit', not b.begun and len(c.book.read()['queue']) == 1, b.begun)
    c.spent = spent
    c.settings({'dayLimit': 0})
    c.tick(now + 3600001)
    check('a round still waiting when the shift ends is dropped, and the person is told',
          not b.begun and not c.book.read()['queue'] and told == [('done', 'X', 'run_0')], (b.begun, told))
    ended('out_of_turns')
    c.tick(now)
    check('one in time starts', len(b.begun) == 1 and not c.book.read()['queue'], b.begun)
    check('a removed repeating job has no next round', not ended('done', kind='schedule', id='s_gone'))

    print('A long queue')
    c.settings({'dayLimit': 5})
    with c.book.edit() as doc:
        doc['queue'] = [c._item({'prompt': 'x', 'cwd': '/w', 'access': 'look'}, {}, notBefore=now + 3600000) for _n in range(50)]
    b.store.looks = 0
    c.view()
    c.tick(now)
    check('the jobs of the day are read once for all of it', b.store.looks == 2, b.store.looks)

    replace, busy = os.replace, [3]

    def held(*a):
        if busy[0]:
            busy[0] -= 1
            raise PermissionError(13, 'in use')
        return replace(*a)
    os.replace = held
    try:
        c.settings({'limit': 7})
    finally:
        os.replace = replace
    check('a change waits for a reader on Windows', c.book.read()['limit'] == 7 and not busy[0])


def main():
    clock()
    rules()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='crew-')).resolve()
    for d in ('home', 'state', 'Work/a', 'Work/b', 'Work/c'):
        (tmp / d).mkdir(parents=True)
    a, b, c = (tmp / 'Work' / x for x in 'abc')
    mport = free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), Model)
    model.daemon_threads = True
    threading.Thread(target=model.serve_forever, daemon=True).start()
    o = Office(tmp, mport)
    try:
        walk(o, tmp, a, b, c)
    finally:
        for e in SLOW.values():
            e.set()
        o.close()
        model.shutdown()
    if FAILS:
        print(open(str(tmp / 'log')).read()[-3000:])
        print('\n%d FAILED' % len(FAILS))
        sys.exit(1)
    print('\nall ok')


def walk(o, tmp, a, b, c):
    print('Many at once')
    check('the limit is the person\'s to set', o.ask('/crew/settings', {'limit': 3})[1].get('limit') == 3)
    MOST[0] = 0
    sent = [o.job('NAP number %d' % n, a) for n in range(5)]
    check('five jobs are all taken', all(s[0] == 202 for s in sent), sent)
    check('the ones over the limit wait', sum(1 for s in sent if s[1].get('queued')) == 2, sent)
    ok = wait(lambda: len([r for r in o.named('NAP number') if r['status'] == 'done']) == 5)
    check('and start by themselves', ok, o.crew())
    check('three worked at the same time, never more', MOST[0] == 3, MOST)

    print('One folder, and following on')
    SLOW['hold'] = threading.Event()
    one = o.job('HOLD the folder', a, 'auto')[1]
    two = o.job('Second in the folder', a, 'auto')[1]
    look = o.job('Only looking', a)[1]
    after = o.job('And then this', a, 'auto', continueFrom=one['id'])[1]
    last = o.job('And last this', a, 'auto', continueFrom=one['id'])[1]
    check('a second job in the folder waits', bool(two.get('queued')), two)
    check('looking does not wait', bool(look.get('id')), look)
    check('the board says why', any('changing files in that folder' in q['why'] for q in o.crew()['queue']), o.crew()['queue'])
    check('a follow-up waits for its job', bool(after.get('queued')) and bool(last.get('queued')), after)
    SLOW['hold'].set()
    wait(lambda: any(r['status'] == 'done' for r in o.named('And last')))
    x, y = o.named('And then'), o.named('And last')
    check('the follow-up continues the job', x and x[0]['continues'] == one['id'], x)
    check('the next one continues the follow-up', y and x and y[0]['continues'] == x[0]['id'], y)
    check('nothing is left waiting', not o.crew()['queue'], o.crew()['queue'])

    SLOW['hold'] = threading.Event()
    one = o.job('HOLD and be stopped', a)[1]
    o.job('Follow the stopped one', a, continueFrom=one['id'])
    o.ask('/runs/%s/cancel' % one['id'], {})
    SLOW['hold'].set()
    q = wait(lambda: [q for q in o.crew()['queue'] if q['needsYou']])
    check('after a stopped job the follow-up waits for the person', q and 'did not finish' in q[0]['why'], q)
    o.ask('/crew/queue/%s/start' % q[0]['id'], {})
    check('and starts when they say so', wait(lambda: any(r['status'] == 'done' for r in o.named('Follow the stopped'))))

    print('Agents and each other')
    MOST[0] = 0
    o.ask('/crew/settings', {'limit': 1})
    rid = o.job('HELP me read', b, 'auto')[1]['id']
    done = wait(lambda: [r for r in o.named('HELP') if r['status'] != 'running'])
    check('three helpers answer, past the limit of one', done and done[0]['status'] == 'done' and MOST[0] == 3, (done, MOST))
    kids = [r for r in o.runs() if r.get('helperOf') == rid]
    check('helpers only look', len(kids) == 3 and all(k['access'] == 'look' for k in kids), kids)
    check('the answers come back', 'ANSWER 3' in done[0]['summary'], done[0]['summary'])
    offered = [{t['function']['name'] for t in m.get('tools') or []} for m in ASKED
               if m['messages'][-1]['role'] == 'user' and 'NAP what is' in m['messages'][-1]['content']]
    check('a helper cannot delegate or write', offered and not any(x & {'ask_helpers', 'hand_off', 'write_file', 'run_command'} for x in offered), offered)
    o.ask('/crew/settings', {'limit': 3})

    o.job('PASS it on', b)
    wait(lambda: len(o.named('PASS')) >= 4 and not o.crew()['now'] and not o.crew()['queue'])
    time.sleep(1)
    chain = o.named('PASS')
    check('a chain of hand-offs ends', len(chain) == 1 + crew.MAX_HOPS, len(chain))
    check('nobody gains access on the way', all(r['access'] == 'look' for r in chain))

    rid = o.job('INVITE another', b)[1]['id']
    ev = wait(lambda: [e for e in o.ask('/runs/' + rid)[1]['events'] if e['type'] == 'approval'])
    check('another AI joins only after a yes', ev and ev[0]['name'] == 'bring_in' and ev[0]['arg'] == 'LM Studio'
          and not [r for r in o.runs() if r.get('helperOf') == rid], ev)
    o.ask('/approvals/external/decide', {'id': ev[0]['id'], 'decision': 'allow'})
    wait(lambda: o.ask('/runs/' + rid)[1]['run']['status'] != 'running')
    kids = [r for r in o.runs() if r.get('helperOf') == rid]
    check('then it does the work', len(kids) == 1 and kids[0]['driver'] == 'lmstudio', kids)

    print('Again and again')
    code, r = o.ask('/crew/schedules', {'prompt': 'Nightly', 'driver': 'ollama', 'model': 'slow-model', 'cwd': str(c), 'access': 'look', 'cron': '0 2 * * *', 'tz': 'UTC'})
    sid = r['schedule']['id']
    check('a repeating job is kept', code == 200 and r['schedule']['nextAt'] > time.time() * 1000, r)
    check('a time that is too often is refused in words', o.ask('/crew/schedules', {'prompt': 'x', 'driver': 'ollama', 'cron': '* * * * *'})[0] == 400)
    check('a folder outside the office is refused', o.ask('/crew/schedules', {'prompt': 'x', 'driver': 'ollama', 'cwd': '/etc', 'cron': '0 2 * * *'})[0] == 400)

    def missed(**put):
        """The office was off when it was due."""
        o.close()
        p = tmp / 'state' / 'crew.json'
        doc = json.loads(p.read_text())
        s = next(s for s in doc['schedules'] if s['id'] == sid)
        s.update({'nextAt': int(time.time() * 1000) - 3 * 86400000}, **put)
        p.write_text(json.dumps(doc))
        o.open()
    missed()
    got = wait(lambda: [r for r in o.named('Nightly') if r['status'] == 'done'])
    s = next(s for s in o.crew()['schedules'] if s['id'] == sid)
    check('three missed nights start one job', len(got) == 1, got)
    check('the next time is ahead, and it says it was late', s['nextAt'] > time.time() * 1000 and 'late' in s['note'], s)
    check('the board knows its last job', s['last'] and s['last']['id'] == got[0]['id'], s)
    missed(catchUp=False)
    time.sleep(6)
    check('told not to catch up, it does not', len(o.named('Nightly')) == 1 and 'Missed' in o.crew()['schedules'][0]['note'], o.crew()['schedules'])

    o.ask('/crew/schedules', {'id': sid, 'prompt': 'BREAK it'})
    for n in range(3):
        o.ask('/crew/schedules/%s/run' % sid, {})
        wait(lambda: len([r for r in o.named('BREAK') if r['status'] == 'error']) == n + 1)
    s = wait(lambda: [s for s in o.crew()['schedules'] if not s['enabled']])
    check('three failures in a row pause it, with the reason', s and s[0]['note'].startswith('Paused'), o.crew()['schedules'])
    check('it can be removed', o.ask('/crew/schedules/' + sid, method='DELETE')[0] == 200 and not o.crew()['schedules'])

    print('A night shift')
    later = time.strftime('%H:%M', time.gmtime(time.time() + 3 * 3600))
    o.job('SHIFT work', c, 'auto', until=later, tz='UTC')
    wait(lambda: any('NOTHING LEFT' in r['summary'] for r in o.runs()))
    time.sleep(1)
    rounds = o.named('SHIFT') + o.named('Carry on')
    check('it goes on to the next piece', (c / 'part0.txt').exists() and (c / 'part1.txt').exists(), sorted(os.listdir(str(c))))
    check('and stops when nothing is left', len(rounds) == 3 and not o.crew()['queue'] and not o.crew()['now'], len(rounds))

    print('Agreed beforehand')
    rid = o.job('TEST it', c, 'auto', commands='echo agreed')[1]['id']
    ev = wait(lambda: [e for e in o.ask('/runs/' + rid)[1]['events'] if e['type'] == 'approval'])
    evs = o.ask('/runs/' + rid)[1]['events']
    ran = [e for e in evs if e['type'] == 'tool_result']
    check('the agreed command ran without asking', ran and ran[0]['ok'] and 'agreed' in ran[0]['text'], evs)
    check('another one asks', len(ev) == 1 and ev[0]['arg'] == 'echo other', ev)
    o.ask('/runs/%s/cancel' % rid, {})

    print('Waiting for a person, and a crash')
    idle = lambda: not o.crew()['now']                              # noqa: E731
    wait(idle)
    o.ask('/crew/settings', {'limit': 1})
    rid = o.job('TEST and wait', c, 'auto')[1]['id']
    wait(lambda: [r for r in o.runs() if r['id'] == rid and r['waiting']])
    check('a job waiting for a yes leaves its place to another', bool(o.job('Meanwhile', a)[1].get('id')))
    o.ask('/runs/%s/cancel' % rid, {})
    wait(idle)
    o.ask('/crew/settings', {'limit': 4})
    SLOW['hold'].clear()
    s = o.ask('/crew/schedules', {'prompt': 'TEST then HOLD', 'driver': 'ollama', 'model': 'slow-model', 'cwd': str(c),
                                  'access': 'auto', 'cron': '0 3 * * *', 'tz': 'UTC', 'commands': 'echo agreed\necho other'})[1]['schedule']
    o.ask('/crew/schedules/%s/run' % s['id'], {})
    rid = wait(lambda: [r['id'] for r in o.crew()['now'] if (r.get('via') or {}).get('id') == s['id']])[0]
    o.close()
    o.open()
    now = [r for r in o.crew()['now'] if r['id'] == rid]
    check('a repeating job is picked up after a crash, still as one', now and now[0]['via']['id'] == s['id'], now)
    check('and is not started a second time', o.ask('/crew/schedules/%s/run' % s['id'], {})[0] == 409)
    SLOW['hold'].set()
    done = wait(lambda: [r for r in o.runs() if r['id'] == rid and r['status'] == 'done'])
    check('it finishes, with what was agreed and its whole count', done and done[0]['tokens'] == 3300 and done[0]['costKnown'], done or o.ask('/runs/' + rid))
    check('nobody was asked', not [e for e in o.ask('/runs/' + rid)[1]['events'] if e['type'] == 'approval'])
    o.ask('/crew/schedules/' + s['id'], method='DELETE')
    code = Shut(o).start_while_closing(str(c))
    check('a job reached while the office closes keeps its turn', code == [503, '', None], code)

    print('What it costs')
    t = o.crew()['today']
    check('today adds up, free on this computer', t['tokens'] > 1000 and t['cost'] == 0 and t['known'] and {x['billing'] for x in t['by']} == {'free'}, t)
    run = {'type': 'started', 'n': 0, 'at': int(time.time() * 1000), 'work': True, 'prompt': 'paid', 'driver': 'openai', 'billing': 'metered', 'cwd': str(c), 'access': 'look'}
    path = tmp / 'state' / 'runs' / 'run_00000000000000aa.jsonl'
    end = {'type': 'finished', 'n': 2, 'at': run['at'], 'status': 'done', 'tokens': 10, 'inTokens': 5, 'outTokens': 5}
    path.write_text('\n'.join(json.dumps(x) for x in (run, {'type': 'reply', 'n': 1, 'at': run['at'], 'tokens': 10, 'cost': 2.5}, dict(end, cost=2.5))) + '\n')
    (tmp / 'state' / 'runs' / 'run_00000000000000ab.jsonl').write_text(
        '\n'.join(json.dumps(x) for x in (dict(run, billing='unknown'), {'type': 'reply', 'n': 1, 'at': run['at'], 'tokens': 10, 'cost': None}, dict(end, cost=None))) + '\n')
    t = o.crew()['today']
    check('a known cost counts, an unknown one is said to be unknown', t['cost'] == 2.5 and not t['known'], t)
    o.ask('/crew/settings', {'dayLimit': 2})
    q = o.job('Later on', c, startAt=int(time.time() * 1000) + 1500)[1]
    got = wait(lambda: [x for x in o.crew()['queue'] if 'spending limit' in x['why']], 12)
    time.sleep(5.5)
    check('past the day\'s limit nothing starts by itself', got and not o.named('Later on'), o.crew()['queue'])
    check('the person can still start a job', bool(o.job('By hand', c)[1].get('id')))
    o.ask('/crew/queue/%s/start' % q['queued'], {})
    check('and the waiting one', wait(lambda: o.named('Later on')))

    print('Two offices, one state folder')
    o.ask('/crew/settings', {'dayLimit': 0})
    book = crew.Book(tmp / 'state')
    check('only one of them starts things', not book.leads())
    with book.edit() as doc:
        doc['limit'] = 5
    check('each sees what the other changed', o.crew()['limit'] == 5)


if __name__ == '__main__':
    main()
