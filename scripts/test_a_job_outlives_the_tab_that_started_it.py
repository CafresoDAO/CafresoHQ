#!/usr/bin/env python3
"""A job outlives the tab that started it.

A coworker's run used to live in the browser tab: close the tab and the work
was gone, with nothing to read afterwards. runs.py moves the run into the
office's own server and writes every step to a file as it happens.

This suite pins:
  · the engine alone, on stand-in brains: steps are logged in order, a run
    stops on a plain answer, runs out of steps honestly, can be stopped, turns
    a brain failure into a sentence, and can be continued from its own log;
  · a restart: a run the last server left open is closed as interrupted, and
    a log line cut short by a crash does not break reading;
  · the limits: an empty job, a job that is too long, too many at once;
  · the real thing: a real serve.py and a stand-in model on a socket. A job is
    started over HTTP by one client, which then goes away; another client reads
    the whole run back, the note it filed is really in the Library, and a
    coworker who was not given the Library cannot file one;
  · a hosted office is not stopped as idle while a job is running in it;
  · the door: /runs is behind the office key when one is set.
"""
import http.server
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import runs  # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print('  %s %s%s' % ('ok   ' if cond else 'FAIL ', name, ('' if cond else '  — ' + str(detail)[:400])))
    if not cond:
        FAILS.append(name)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_done(engine_or_get, rid, secs=20):
    end = time.time() + secs
    while time.time() < end:
        r = engine_or_get(rid)
        if r['run']['status'] != 'running':
            return r
        time.sleep(0.05)
    return engine_or_get(rid)


# ── the engine alone ─────────────────────────────────────────────────────────
def find_tool(text):
    if '[READ:' in text:
        return ('READ', text.split('[READ:')[1].split(']')[0], None, (0, 0))
    if '[WRITE:' in text:
        return ('WRITE', text.split('[WRITE:')[1].split(']')[0], 'body', (0, 0))
    return None


def make(tmp, script, gate=None, tool=None):
    """An engine whose brain answers from `script`, one entry per ask."""
    asked = []

    def ask(agent_id, messages, max_tokens):
        asked.append([dict(m) for m in messages])
        if gate is not None:
            gate.wait(10)
        nxt = script.pop(0) if script else 'Done.'
        if isinstance(nxt, Exception):
            raise nxt
        return nxt, 7

    def run_tool(agent_id, name, arg, body):
        if tool:
            return tool(name, arg)
        return ('contents of ' + arg.strip(), True, arg.strip() if name == 'WRITE' else None)

    eng = runs.Engine(runs.Store(tmp), lambda i, n: 'You are %s.' % (n or 'x'), ask, find_tool, run_tool,
                      check=lambda replies, writes: 'said it saved a note, nothing reached the vault'
                      if ('saved' in ' '.join(replies) and not writes) else '',
                      error_text=lambda e: 'The AI did not answer.')
    return eng, asked


def engine_suite():
    print('the engine')
    tmp = tempfile.mkdtemp(prefix='runs-')
    eng, asked = make(tmp, ['[READ: a.md]', '[WRITE: out.md]', 'All done.'])
    code, body = eng.start({'prompt': 'Summarise a.md', 'agentId': 'a1', 'agentName': 'Vera'})
    check('a job starts and answers with its id', code == 202 and body['id'].startswith('run_'), (code, body))
    r = wait_done(eng.get, body['id'])
    kinds = [e['type'] for e in r['events']]
    check('every step is in the log, in order', kinds == ['started', 'reply', 'tool', 'tool_result', 'reply', 'tool',
                                                         'tool_result', 'reply', 'finished'], kinds)
    check('the numbers run 0, 1, 2 ...', [e['n'] for e in r['events']] == list(range(len(r['events']))))
    check('a plain answer ends it as done', r['run']['status'] == 'done' and r['run']['summary'] == 'All done.', r['run'])
    check('it counts steps and tokens', r['run']['turns'] == 3 and r['run']['tokens'] == 21, r['run'])
    check('a note it filed is recorded', [w['path'] for w in r['run']['writes']] == ['out.md'], r['run']['writes'])
    check('the tool result went back to the brain', 'contents of a.md' in asked[1][-1]['content'], asked[1][-1])
    check('reading from a point returns only what came after', [e['n'] for e in eng.get(body['id'], 6)['events']] == [7, 8])
    check('it is listed, newest first', eng.list()[0]['id'] == body['id'])

    eng, asked = make(tmp, ['[READ: a]'] * 10)
    r = wait_done(eng.get, eng.start({'prompt': 'loop', 'maxTurns': 3})[1]['id'])
    check('out of steps is said, not called done', r['run']['status'] == 'out_of_turns' and r['run']['turns'] == 3
          and 'Continue' in r['run']['error'], r['run'])

    eng, asked = make(tmp, [RuntimeError('http://127.0.0.1:1234 refused')])
    r = wait_done(eng.get, eng.start({'prompt': 'x'})[1]['id'])
    check('a brain failure is a sentence', r['run']['status'] == 'error' and r['run']['error'] == 'The AI did not answer.', r['run'])
    check('...with no address in it', '127.0.0.1' not in json.dumps(r))

    eng, asked = make(tmp, ['I saved the note.'])
    r = wait_done(eng.get, eng.start({'prompt': 'x'})[1]['id'])
    check('a claim the log does not back is flagged', r['run']['warning'].startswith('said it saved'), r['run'])

    gate = threading.Event()
    eng, asked = make(tmp, ['[READ: a]', '[READ: b]', 'never'], gate=gate)
    rid = eng.start({'prompt': 'slow'})[1]['id']
    check('it shows as running', rid in eng.running() and eng.get(rid)['run']['status'] == 'running')
    check('stopping it is accepted', eng.cancel(rid) is True)
    gate.set()
    r = wait_done(eng.get, rid)
    check('a stopped run ends as cancelled', r['run']['status'] == 'cancelled', r['run'])
    check('...and ran no tool after the stop', [e['type'] for e in r['events']].count('tool') == 0, r['events'])
    check('stopping a finished run says no', eng.cancel(rid) is False)

    # The brain can be minutes into an answer. Stop must not wait for it.
    gate = threading.Event()
    eng, asked = make(tmp, ['An answer that arrives after the stop.'], gate=gate)
    _, body = eng.start({'prompt': 'think for a long time'})
    rid = body['id']
    for _ in range(100):
        if asked:
            break
        time.sleep(0.02)
    check('stopping mid-answer is accepted', eng.cancel(rid) is True)
    r = eng.get(rid)
    check('and it is stopped at once, not when the brain gets round to it',
          r['run']['status'] == 'cancelled' and eng.running() == [], r['run'])
    gate.set()
    time.sleep(0.4)
    evs = eng.get(rid)['events']
    check('the late answer is not added to a stopped run',
          [e['type'] for e in evs].count('finished') == 1 and not any(e['type'] == 'reply' for e in evs), evs)
    check('its place is free for the next job', eng.start({'prompt': 'next'})[0] == 202)

    # continue from the log
    eng, asked = make(tmp, ['[READ: a.md]', 'First answer.'])
    first = wait_done(eng.get, eng.start({'prompt': 'Read a.md', 'agentId': 'a1', 'agentName': 'Vera'})[1]['id'])
    eng.ask = lambda i, m, t: (asked.append([dict(x) for x in m]) or ('Second answer.', 3))
    code, body = eng.start({'prompt': 'Now shorten it', 'continueFrom': first['run']['id']})
    second = wait_done(eng.get, body['id'])
    convo = [m['content'] for m in asked[-1]]
    check('a follow-up carries the earlier conversation', code == 202 and 'Read a.md' in convo[1]
          and '[READ: a.md]' in convo[2] and 'contents of a.md' in convo[3] and convo[4] == 'First answer.'
          and convo[5] == 'Now shorten it', convo)
    check('...keeps the same coworker', second['run']['agentName'] == 'Vera' and second['run']['continues'] == first['run']['id'])
    check('continuing a run that does not exist is refused', eng.start({'prompt': 'x', 'continueFrom': 'run_0000000000000000'})[0] == 404)

    # limits
    check('an empty job is refused', eng.start({'prompt': '  '})[0] == 400)
    check('a job that is too long is refused', eng.start({'prompt': 'x' * (runs.PROMPT_MAX + 1)})[0] == 400)
    check('an id that is not an id reads as missing', _raises(lambda: eng.get('../../etc/passwd')))
    gate = threading.Event()
    eng, asked = make(tempfile.mkdtemp(prefix='runs-'), [], gate=gate)
    codes = [eng.start({'prompt': 'j%d' % i})[0] for i in range(runs.MAX_RUNNING + 1)]
    check('no more than %d at once' % runs.MAX_RUNNING, codes == [202] * runs.MAX_RUNNING + [429], codes)
    gate.set()

    # restart
    tmp2 = tempfile.mkdtemp(prefix='runs-')
    st = runs.Store(tmp2)
    rid = st.create()
    st.append(rid, 'started', agentId='a1', agentName='Vera', prompt='x')
    st.append(rid, 'reply', turn=1, text='[READ: a]', tokens=5)
    with open(os.path.join(tmp2, rid + '.jsonl'), 'a') as f:
        f.write('{"n": 2, "type": "to')          # the crash, mid-line
    eng2, _ = make(tmp2, [])
    check('before the restart check it reads as running', eng2.get(rid)['run']['status'] == 'running')
    check('a run the last server left open is closed', eng2.reconcile() == [rid])
    r = eng2.get(rid)
    check('...as interrupted, in plain words', r['run']['status'] == 'interrupted' and 'restarted' in r['run']['error'], r['run'])
    check('...and only once', eng2.reconcile() == [])


def _raises(fn):
    try:
        fn()
    except KeyError:
        return True
    return False


# ── the real server ──────────────────────────────────────────────────────────
class Brain(http.server.BaseHTTPRequestHandler):
    script, seen, delay = [], [], []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
        Brain.seen.append(body)
        text = Brain.script.pop(0) if Brain.script else 'Done.'
        if Brain.delay:
            time.sleep(Brain.delay.pop(0))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.wfile.write(('data: ' + json.dumps({'choices': [{'delta': {'content': text}}]}) + '\n\n').encode())
        self.wfile.write(('data: ' + json.dumps({'choices': [], 'usage': {'prompt_tokens': 11, 'completion_tokens': 4}}) + '\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


def call(base, path, body=None, key=''):
    req = urllib.request.Request(base + path, data=(json.dumps(body).encode() if body is not None else None),
                                 method='POST' if body is not None else 'GET')
    if body is not None:
        req.add_header('Content-Type', 'application/json')
    if key:
        req.add_header('X-API-Key', key)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b'{}')
        except ValueError:
            return e.code, {}


def start_server(tmp, brain_port, key=''):
    port = free_port()
    env = dict(os.environ)
    for k in list(env):
        if k.startswith('OCI_') or k in ('CAFRESOHQ_VAULT_BACKEND', 'CAFRESOHQ_API_KEY', 'OBSIDIAN_API_KEY',
                                         'OBSIDIAN_API_URL', 'BRAVE_API_KEY'):
            env.pop(k)
    home = tmp / 'hermes'
    home.mkdir(exist_ok=True)
    (home / 'config.yaml').write_text('model:\n  provider: lmstudio\n  default: stand-in\n  base_url: http://127.0.0.1:%d/v1\n' % brain_port)
    env.update(PORT=str(port), CAFRESOHQ_VAULT=str(tmp / 'vault'), CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'hq'),
               CAFRESOHQ_MEMORY_DIR=str(tmp / 'hq' / 'memory'), CAFRESOHQ_ALLOWED_DIRS=str(tmp / 'work'),
               HERMES_HOME=str(home))
    if key:
        env['CAFRESOHQ_API_KEY'] = key
    srv = subprocess.Popen([sys.executable, 'serve.py'], cwd=str(ROOT), env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = 'http://127.0.0.1:%d' % port
    for _ in range(120):
        if srv.poll() is not None:
            return srv, base, False
        try:
            urllib.request.urlopen(base + '/health', timeout=2)
            return srv, base, True
        except Exception:
            time.sleep(0.25)
    return srv, base, False


def server_suite():
    print('a real office')
    brain = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Brain)
    threading.Thread(target=brain.serve_forever, daemon=True).start()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='runs-office-'))
    for d in ('vault', 'hq', 'hq/memory', 'work'):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    (tmp / 'vault' / 'Brief.md').write_text('# Brief\n\nThe launch is on Friday.\n')
    (tmp / 'hq' / 'memory' / 'agents.json').write_text(json.dumps([
        {'id': 'a1', 'name': 'Vera', 'tools': ['vault']}, {'id': 'a2', 'name': 'Kip', 'tools': ['web']}]))
    srv, base, up = start_server(tmp, brain.server_address[1])
    try:
        check('the office came up', up)
        if not up:
            return
        Brain.script[:] = ['[VAULT_READ: Brief.md]',
                           '[VAULT_NEW: Notes/launch.md]\n# Launch\n\nFriday.\n[/VAULT_NEW]',
                           'Filed Notes/launch.md: the launch is on Friday.']
        code, body = call(base, '/runs', {'prompt': 'Read the brief and file a one-line note.', 'agentId': 'a1', 'agentName': 'Vera'})
        check('a job starts over HTTP', code == 202 and 'id' in body, (code, body))
        rid = body.get('id', '')
        # The client that started it is gone. Somebody else reads it back.
        r = wait_done(lambda i: call(base, '/runs/' + i)[1], rid, 30)
        check('it finished with nobody attached', r['run']['status'] == 'done', r['run'])
        kinds = [e['type'] for e in r['events']]
        check('the whole run can be read back', kinds == ['started', 'reply', 'tool', 'tool_result', 'reply', 'tool',
                                                         'tool_result', 'reply', 'finished'], kinds)
        check('the brief really reached the brain', any('The launch is on Friday.' in m.get('content', '')
              for m in (Brain.seen[1].get('messages') or [])), Brain.seen[1:2])
        note = tmp / 'vault' / 'Notes' / 'launch.md'
        check('the note is really in the Library', note.exists() and 'Friday' in note.read_text())
        check('...and recorded on the run', [w['path'] for w in r['run']['writes']] == ['Notes/launch.md'], r['run']['writes'])
        check('the system prompt names the coworker', 'Vera' in (Brain.seen[0]['messages'][0].get('content') or ''))
        check('the file is on disk for the next reader', (tmp / 'hq' / 'runs' / (rid + '.jsonl')).exists())
        code, lst = call(base, '/runs')
        check('it is in the list', code == 200 and lst['runs'][0]['id'] == rid and lst['running'] == [], lst)
        code, part = call(base, '/runs/%s?after=7' % rid)
        check('reading from a point works over HTTP', [e['n'] for e in part['events']] == [8], part)

        Brain.script[:] = ['[VAULT_NEW: Notes/kip.md]\n# Kip\n[/VAULT_NEW]', 'I could not file it.']
        rid2 = call(base, '/runs', {'prompt': 'File a note.', 'agentId': 'a2', 'agentName': 'Kip'})[1]['id']
        r2 = wait_done(lambda i: call(base, '/runs/' + i)[1], rid2, 30)
        res = [e for e in r2['events'] if e['type'] == 'tool_result']
        check('a coworker not given the Library cannot file', res and res[0]['ok'] is False
              and not (tmp / 'vault' / 'Notes' / 'kip.md').exists() and r2['run']['writes'] == [], (res, r2['run']))

        Brain.script[:] = ['Shorter: Friday.']
        code, body = call(base, '/runs', {'prompt': 'Make it shorter.', 'continueFrom': rid})
        r3 = wait_done(lambda i: call(base, '/runs/' + i)[1], body.get('id', ''), 30)
        sent = [m.get('content', '') for m in Brain.seen[-1]['messages']]
        check('a follow-up continues the same conversation', r3['run']['status'] == 'done'
              and any('Filed Notes/launch.md' in c for c in sent) and sent[-1] == 'Make it shorter.', sent)

        # Nobody is attached and nothing is asked of the office while it works.
        # The fleet stops offices that look idle, so the work itself has to count.
        Brain.script[:] = ['[VAULT_READ: Brief.md]', 'Read it.']
        Brain.delay[:] = [3]
        rid4 = call(base, '/runs', {'prompt': 'Read the brief.', 'agentId': 'a1'})[1]['id']
        log = tmp / 'hq' / 'runs' / (rid4 + '.jsonl')
        end = time.time() + 20
        while time.time() < end and '"finished"' not in log.read_text():
            time.sleep(0.1)
        idle = call(base, '/idle')[1].get('idle_seconds', 99)
        check('a job with nobody attached keeps the office awake', '"finished"' in log.read_text() and idle <= 1, idle)

        check('a missing run is a 404', call(base, '/runs/run_0000000000000000')[0] == 404)
        check('stopping a missing run is a 404', call(base, '/runs/run_0000000000000000/cancel', {})[0] == 404)
        check('an empty job is a 400', call(base, '/runs', {'prompt': ''})[0] == 400)
    finally:
        srv.kill()

    tmp2 = pathlib.Path(tempfile.mkdtemp(prefix='runs-office-'))
    for d in ('vault', 'hq', 'hq/memory', 'work'):
        (tmp2 / d).mkdir(parents=True, exist_ok=True)
    srv, base, up = start_server(tmp2, brain.server_address[1], key='office-key')
    try:
        check('the keyed office came up', up)
        if up:
            check('without the key, the list is refused', call(base, '/runs')[0] == 401)
            check('without the key, starting is refused', call(base, '/runs', {'prompt': 'x'})[0] == 401)
            check('with the key it answers', call(base, '/runs', key='office-key')[0] == 200)
    finally:
        srv.kill()
        brain.shutdown()


def main():
    print('a job outlives the tab that started it')
    engine_suite()
    server_suite()
    print()
    if FAILS:
        print('%d FAILED — %s' % (len(FAILS), '; '.join(FAILS)))
        sys.exit(1)
    print('all checks passed')


if __name__ == '__main__':
    main()
