#!/usr/bin/env python3
"""A Home job outlives the office, whichever AI is doing it.

An office that died under a job used to take the job's undo with it, leave its
command running with nobody watching, and say only "interrupted". This drives a
real serve.py, kills it for real, starts it again, and pins what a person gets:

  · with EVERY AI on Home's list: the job goes on by itself, its change list
    covers both offices, and Undo puts back what was there before the first;
  · a command the dead office left running is ended, and is never run twice;
  · a question nobody had answered was not a yes: it is asked again;
  · a yes given before the crash still counts after it;
  · quitting is the same as crashing, except nothing is left running meanwhile;
  · after a long gap the job is closed, not resumed. Undo still works, and never
    touches what the person changed themselves in between;
  · a job that keeps taking the office down is not started for ever;
  · a second office on the same files does not take a live job from the first;
  · an undo that was cut short can be finished;
  · on the screen: what happened, Carry on, and Undo all.

The AIs are stand-ins on a socket or in a script, so this says nothing about how
well a real one does the work.
"""
import json
import os
import pathlib
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import http.server
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
import job_state   # noqa: E402
import workbench   # noqa: E402
import test_any_ai_does_real_work_in_a_folder as stand_in   # noqa: E402
import test_home_starts_a_job_and_shows_what_changed as screen   # noqa: E402

check, SCRIPT, ASKED, HANG = stand_in.check, stand_in.SCRIPT, stand_in.ASKED, stand_in.HANG
HTTP_AIS = ('ollama', 'lmstudio', 'openrouter', 'groq', 'gemini-api', 'openai', 'anthropic-api', 'custom')
CLI_AIS = ('claude-code', 'codex', 'gemini')

# serve.py as it is, with every AI pointed at the stand-in and the clocks a test can wait for.
OFFICE = r'''
import json, os, runpy, sys
sys.path.insert(0, os.getcwd())
import drivers, workbench
url, ais, knobs = sys.argv[1], sys.argv[2].split(','), json.loads(sys.argv[3])
for a in ais:
    drivers.DRIVERS[a]._base_override = url
    drivers.DRIVERS[a]._key_override = 'stand-in-key'
for k, v in knobs.items():
    assert hasattr(workbench, k), k
    setattr(workbench, k, v)
sys.argv = ['serve.py']
runpy.run_path('serve.py', run_name='__main__')
'''

# One command-line agent for all three. The first time it writes half and hangs.
AGENT = r'''#!%s
import json, os, sys, time
kind = %r
if '--version' in sys.argv: print('9.9.9'); sys.exit(0)
if 'auth' in sys.argv: print(json.dumps({'loggedIn': True})); sys.exit(0)
if sys.argv[1] in ('sandbox', 'login'): sys.exit(0)      # Codex, asked if it can hold itself
prompt = sys.argv[sys.argv.index('--prompt') + 1] if kind == 'gemini' else sys.stdin.read()
again = os.path.exists('half.txt')
def say(o): print(json.dumps(o), flush=True)
def words(t):
    if kind == 'gemini': print(t, flush=True)
    elif kind == 'codex': say({'type': 'item.completed', 'item': {'id': t, 'type': 'agent_message', 'text': t}})
    else: say({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': t}]}})
if not again:
    open('index.html', 'w').write('<h1>Half</h1>\n')
    open('half.txt', 'w').write(str(os.getpid()))
    words('Halfway there.')
    time.sleep(60)
    open('late.txt', 'w').write('too late')
else:
    open('told.txt', 'w').write(prompt)
    open('index.html', 'w').write('<h1>Whole</h1>\n')
    words('Finished it.')
if kind == 'claude-code': say({'type': 'result', 'subtype': 'success', 'usage': {'input_tokens': 3, 'output_tokens': 4}})
'''

START = '<h1>Helo</h1>\n'


class Place(object):
    """One person's computer: a folder, an office that can die, a stand-in AI."""

    def __init__(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='crash-')).resolve()
        self.work, self.home, self.state = self.tmp / 'Work', self.tmp / 'home', self.tmp / 'state'
        for d in (self.work, self.home, self.state):
            d.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
        self.env.update(HOME=str(self.home), HERMES_HOME=str(self.home / '.hermes'),
                        CAFRESOHQ_HQ_STATE_DIR=str(self.state), CAFRESOHQ_ALLOWED_DIRS=str(self.work))
        for kind, var in (('claude-code', 'CLAUDE'), ('codex', 'CODEX'), ('gemini', 'GEMINI')):
            f = self.tmp / kind
            f.write_text(AGENT % (sys.executable, kind))
            f.chmod(f.stat().st_mode | stat.S_IXUSR)
            self.env['CAFRESOHQ_%s_BIN' % var] = str(f)
        self.mport = stand_in.free_port()
        self.model_on()
        self.srv, self.n = None, 0

    def model_on(self):
        http.server.ThreadingHTTPServer.allow_reuse_address = True
        self.model = http.server.ThreadingHTTPServer(('127.0.0.1', self.mport), stand_in.Model)
        self.model.daemon_threads = True
        threading.Thread(target=self.model.serve_forever, daemon=True).start()

    def model_off(self):
        self.model.shutdown()
        self.model.server_close()

    def spawn(self, port, **knobs):
        log = open(str(self.tmp / 'log'), 'a')
        srv = subprocess.Popen([sys.executable, '-c', OFFICE, 'http://127.0.0.1:%d/v1' % self.mport, ','.join(HTTP_AIS),
                                json.dumps(knobs)], cwd=str(ROOT), env=dict(self.env, PORT=str(port)), stdout=log, stderr=log)
        for _ in range(200):
            try:
                urllib.request.urlopen('http://127.0.0.1:%d/health' % port, timeout=2).read()
                return srv
            except OSError:
                time.sleep(0.05)
        raise RuntimeError('the office did not start')

    def open(self, **knobs):
        self.port = stand_in.free_port()
        self.srv = self.spawn(self.port, **knobs)

    def crash(self):
        self.srv.send_signal(getattr(signal, 'SIGKILL', signal.SIGTERM))
        self.srv.wait()

    def close(self):
        if self.srv and self.srv.poll() is None:
            self.crash()
        HANG.set()
        self.model_off()

    def http(self, path, body=None):
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path),
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={'content-type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def folder(self):
        self.n += 1
        d = self.work / ('job%d' % self.n)
        d.mkdir()
        (d / 'index.html').write_text(START)
        (d / 'mine.txt').write_text('mine\n')
        return d

    def job(self, folder, script, driver='ollama', access='auto', **more):
        HANG.clear()
        SCRIPT[:] = script
        ASKED[:] = []
        code, r = self.http('/runs', dict({'driver': driver, 'model': 'big-model' if driver in HTTP_AIS else '',
                                           'cwd': str(folder), 'access': access, 'prompt': 'Fix the page'}, **more))
        if code != 202:
            raise RuntimeError('%s would not start: %s' % (driver, r))
        return r['id']

    def wait(self, rid, until=lambda r: r['run']['status'] != 'running', secs=25):
        end = time.time() + secs
        while True:
            r = self.http('/runs/' + rid)[1]
            if until(r) or time.time() > end:
                return r
            time.sleep(0.05)

    def answer(self, rid, decision, nth=1):
        r = self.wait(rid, lambda r: len(asks(r)) >= nth)
        return self.http('/approvals/external/decide', {'id': asks(r)[-1]['id'], 'decision': decision})[0]


def asks(r):
    return [e for e in r['events'] if e['type'] == 'approval']


def results(r):
    return [e['text'] for e in r['events'] if e['type'] == 'tool_result']


def until(cond, secs=10):
    end = time.time() + secs
    while not cond() and time.time() < end:
        time.sleep(0.03)
    return cond()


def paired(messages):
    """Every call the brain made has exactly one answer, right after it: what real AIs insist on."""
    owed = []
    for m in messages:
        if m['role'] == 'tool':
            if not owed or m['tool_call_id'] != owed.pop(0):
                return False
        elif owed:
            return False
        owed += [c['id'] for c in m.get('tool_calls') or []]
    return not owed


EDIT = [('edit_file', {'path': 'index.html', 'old': 'Helo', 'new': 'Hello'}), ('write_file', {'path': 'new.txt', 'content': 'one'})]
MORE = [('edit_file', {'path': 'new.txt', 'old': 'one', 'new': 'two'})]


def http_ais(p, ais):
    for ai in ais:
        print(ai)
        d = p.folder()
        p.open()
        rid = p.job(d, [EDIT, 'HANG'], ai)
        until(lambda: len(ASKED) == 2)
        p.crash()
        check(ai + ': it was half done', 'Hello' in (d / 'index.html').read_text() and (d / 'new.txt').exists())
        SCRIPT[:], ASKED[:] = [MORE, 'All finished.'], []
        HANG.set()
        p.open()
        r = p.wait(rid)
        run = r['run']
        check(ai + ': it goes on by itself', run['status'] == 'done' and run['summary'] == 'All finished.', r)
        check(ai + ': nothing was done twice', len(ASKED) == 2 and (d / 'new.txt').read_text() == 'two', ASKED)
        check(ai + ': the brain has its conversation back, every call answered', ASKED and paired(ASKED[0]['messages'])
              and ASKED[0]['messages'][-1]['content'] == 'Created new.txt.', ASKED[:1])
        check(ai + ': the changes are from before the first office', [(c['path'], c['status']) for c in run['changes']]
              == [('index.html', 'edited'), ('new.txt', 'added')], run['changes'])
        check(ai + ': the log says so', any(e['type'] == 'note' and 'restarted' in e['text'] for e in r['events']))
        finish(p, ai, rid, d)


def cli_ais(p):
    for ai in CLI_AIS:
        print(ai)
        d = p.folder()
        p.open()
        rid = p.job(d, [], ai)
        until(lambda: (d / 'half.txt').exists() and (d / 'half.txt').read_text())
        p.wait(rid, lambda r: 'Halfway' in json.dumps(r))
        pid = int((d / 'half.txt').read_text())
        p.crash()
        p.open()
        r = p.wait(rid)
        run = r['run']
        check(ai + ': it goes on by itself', run['status'] == 'done' and 'Finished it.' in run['summary'], r)
        check(ai + ': the first agent is not still at it', not job_state.who(pid))
        told = (d / 'told.txt').read_text() if (d / 'told.txt').exists() else ''
        check(ai + ': it is told the job and that it was cut off', 'Fix the page' in told and 'restarted' in told, told)
        check(ai + ': the changes are from before the first office', [c['path'] for c in run['changes']]
              == ['half.txt', 'index.html', 'told.txt'], run['changes'])
        finish(p, ai, rid, d)


def finish(p, ai, rid, d):
    for _ in range(20):         # tidied just after the log says it is over
        left = sorted(f.name for f in (p.state / 'runs' / (rid + '.files')).iterdir())
        if not any(n.startswith(('job', 'talk', 'before')) for n in left):
            break
        time.sleep(0.1)
    check(ai + ': only what Undo needs is kept', not any(n.startswith(('job', 'talk', 'before')) for n in left), left)
    code, u = p.http('/runs/%s/undo' % rid, {})
    check(ai + ': Undo puts back what was there before the crash', code == 200 and not u['kept']
          and sorted(f.name for f in d.iterdir()) == ['index.html', 'mine.txt'] and (d / 'index.html').read_text() == START, u)
    p.crash()


def cut_off(p):
    print('a command under way')
    d = p.folder()
    p.open()
    cmd = 'echo x >> ran.txt; sleep 6; echo late > late.txt'
    rid = p.job(d, [[('run_command', {'command': cmd}), ('write_file', {'path': 'after.txt', 'content': 'a'})]])
    p.answer(rid, 'allow')
    until(lambda: (d / 'ran.txt').exists())
    p.crash()
    SCRIPT[:], ASKED[:] = [[('run_command', {'command': 'echo x >> ran.txt; sleep 0'})], 'Checked.'], []
    p.open()
    r = p.wait(rid, lambda r: len(asks(r)) == 2)
    check('it is told the command was cut off', 'may have happened' in results(r)[0], results(r))
    check('and what came after was never started', ASKED and paired(ASKED[0]['messages'])
          and 'before this was started' in ASKED[0]['messages'][-1]['content'], ASKED[:1])
    p.answer(rid, 'deny', 2)
    r = p.wait(rid)
    time.sleep(6)
    check('the command left running was ended', not (d / 'late.txt').exists())
    check('and was not run again', (d / 'ran.txt').read_text() == 'x\n')
    check('what it did can be undone', p.http('/runs/%s/undo' % rid, {})[0] == 200 and not (d / 'ran.txt').exists())

    print('a question nobody answered, and a yes from before')
    d = p.folder()
    rid = p.job(d, [[('run_command', {'command': 'echo a >> a.txt'})], [('write_file', {'path': 'b.txt', 'content': 'b'})]], access='ask')
    p.answer(rid, 'allow')
    p.wait(rid, lambda r: len(asks(r)) == 2)
    p.crash()
    SCRIPT[:] = [[('run_command', {'command': 'echo a >> a.txt'})], [('write_file', {'path': 'b.txt', 'content': 'b'})], 'Done.']
    p.open()
    r = p.wait(rid, lambda r: len(asks(r)) == 3)
    check('the question is asked again, not taken as a yes', len(asks(r)) == 3 and not (d / 'b.txt').exists()
          and 'was not done' in results(r)[1], results(r))
    check('the old question is not left in the tray', len(p.http('/approvals/external/list')[1]['pending']) == 1)
    check('a yes from before still counts', (d / 'a.txt').read_text() == 'a\na\n')
    p.answer(rid, 'allow', 3)
    check('and the new yes happens', p.wait(rid)['run']['status'] == 'done' and (d / 'b.txt').read_text() == 'b')

    print('a model with no tools')
    d = p.folder()
    block = 'Writing.\n```tool\n{"tool": "write_file", "args": {"path": "a.txt", "content": "1"}}\n```'
    rid = p.job(d, ['NO_TOOLS', block, 'HANG'])
    until(lambda: len(ASKED) == 3)
    p.crash()
    SCRIPT[:], ASKED[:] = ['Finished.'], []
    HANG.set()
    p.open()
    r = p.wait(rid)
    check('it goes on in plain text', r['run']['status'] == 'done' and 'tools' not in ASKED[0]
          and '```tool' in ASKED[0]['messages'][0]['content'] and 'Created a.txt' in ASKED[0]['messages'][-1]['content'], ASKED)

    print('one job straight after another')
    d, refused = p.folder(), []
    for _ in range(15):
        rid = p.job(d, ['Done.'])
        while p.http('/runs/' + rid)[1]['run']['status'] == 'running':
            pass
        code, r = p.http('/runs', {'driver': 'ollama', 'model': 'big-model', 'cwd': str(d), 'access': 'auto', 'prompt': 'Next'})
        refused += [r] if code != 202 else []
        if code == 202:
            p.wait(r['id'])
            p.wait(rid)
    check('its folder is free the moment it reads as over', not refused, refused)

    print('an AI that goes away for a moment')
    d = p.folder()
    rid = p.job(d, [EDIT, [('run_command', {'command': 'sleep 1'})], 'Back again.'])
    p.wait(rid, lambda r: len(asks(r)) == 1)
    p.model_off()
    p.answer(rid, 'allow')
    time.sleep(2)
    p.model_on()
    check('a job under way waits for it', p.wait(rid)['run']['status'] == 'done')


def leaving(p):
    print('quitting')
    d = p.folder()
    p.open()
    rid = p.job(d, [[('run_command', {'command': 'echo x > began.txt; sleep 3; echo x > late.txt'})]])
    p.answer(rid, 'allow')
    until(lambda: (d / 'began.txt').exists())
    t = time.time()
    p.srv.terminate()
    p.srv.wait(10)
    if os.name != 'nt':
        check('it is quick', time.time() - t < 4, time.time() - t)
        time.sleep(3.5)
        check('and leaves nothing running while the office is away', not (d / 'late.txt').exists())
    SCRIPT[:] = ['Carried on.']
    p.open()
    check('the job goes on next time', p.wait(rid)['run']['summary'] == 'Carried on.')

    print('two offices, one set of files')
    d = p.folder()
    rid = p.job(d, ['HANG', 'Mine to finish.'])
    until(lambda: bool(ASKED))
    other = p.spawn(stand_in.free_port())
    time.sleep(0.5)
    r = p.http('/runs/' + rid)[1]
    check('the second leaves the first one\'s job alone', r['run']['status'] == 'running' and len(r['events']) == 1, r)
    other.kill()
    other.wait()

    print('stopped, then a crash')
    p.crash()
    rec = p.state / 'runs' / (rid + '.files') / 'job.json'
    rec.write_text(json.dumps(dict(json.loads(rec.read_text()), stopped=True)))
    ASKED[:] = []
    p.open()
    check('a stopped job stays stopped', p.wait(rid)['run']['status'] == 'cancelled' and not ASKED)

    print('a helper another job was waiting on')
    rid = p.job(p.folder(), ['HANG'], access='look')
    until(lambda: bool(ASKED))
    p.crash()
    log = p.state / 'runs' / (rid + '.jsonl')
    log.write_text(log.read_text().replace('"work": true', '"work": true, "helperOf": "run_0"', 1))
    ASKED[:] = []
    p.open()
    r = p.wait(rid)
    check('is closed, not started again with nobody to tell', r['run']['status'] == 'interrupted' and not ASKED, r)

    print('a job that takes the office down each time')
    d = p.folder()
    rid = p.job(d, [EDIT, 'HANG'])
    for n in range(workbench.RESUME_MAX + 1):
        until(lambda: len(ASKED) == (2 if n == 0 else 1))
        p.crash()
        HANG.clear()
        SCRIPT[:], ASKED[:] = ['HANG'], []
        p.open()
    r = p.wait(rid)
    check('is not started for ever', r['run']['status'] == 'interrupted' and 'kept closing' in r['run']['error'], r['run'])
    check('and can still be undone', p.http('/runs/%s/undo' % rid, {})[1]['restored'] == ['index.html', 'new.txt'])
    p.crash()


def long_gap(p):
    """The office comes back much later. RESUME_WITHIN_S is made short, not the wait long."""
    print('back after a long time')
    d = p.folder()
    p.open()
    rid = p.job(d, [EDIT, 'HANG'])
    until(lambda: len(ASKED) == 2)
    p.crash()
    time.sleep(2.5)
    (d / 'mine.txt').write_text('worked on this all day\n')
    (d / 'own.txt').write_text('and wrote this\n')
    ASKED[:] = []
    p.open(RESUME_WITHIN_S=0, PULSE_SLACK_S=1)
    r = p.wait(rid)
    run = r['run']
    check('it is closed, not started by surprise', run['status'] == 'interrupted' and not ASKED, run)
    check('only the job\'s own changes are its changes', [c['path'] for c in run['changes']] == ['index.html', 'new.txt'], run)
    check('the person\'s are named', 'mine.txt' in run['warning'] and 'own.txt' in run['warning'], run['warning'])
    return d, rid


def walk(p, d, rid):
    print('on the screen')
    probe = screen._has_node() and subprocess.run(
        ['node', '-e', "const {chromium}=require('playwright');process.exit(require('fs').existsSync("
                       "process.env.CHROME_PATH||chromium.executablePath())?0:1)"], capture_output=True).returncode == 0
    if not probe:
        print('  note  no Playwright browser on this machine, so the screen was not looked at')
        return p.http('/runs/%s/undo' % rid, {})
    SCRIPT[:] = ['Carried on and finished.']
    out = subprocess.run(['node', '-e', r'''
const { chromium } = require('playwright');
const out = {}; const [base, shot] = process.argv.slice(1);
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const p = await b.newPage({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 });
  p.setDefaultTimeout(15000);
  await p.goto(base + '/hq.html');
  await p.click('.hm-jobrow:has-text("Fix the page")');
  await p.waitForSelector('.hm-changes button:has-text("Undo all")');
  out.page = await p.innerText('.hm-job');
  if (shot) await p.waitForTimeout(2500);
  if (shot) await p.screenshot({ path: shot });
  await p.click('.hm-changes button:has-text("Undo all")');
  await p.click('.hm-changes .danger');
  await p.waitForSelector('.hm-changes :text("Undone")');
  await p.click('button:has-text("Carry on")');
  await p.waitForSelector('text=Carried on and finished.');
  out.carried = true;
  await b.close();
})().catch(e => { out.broke = e.message.slice(0, 600); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
''', 'http://127.0.0.1:%d' % p.port, os.environ.get('SHOT', '')], capture_output=True, text=True, timeout=100)
    line = [x for x in out.stdout.splitlines() if x.startswith('OUT')]
    got = json.loads(line[0][3:]) if line else {'broke': out.stderr[-600:]}
    check('it says what happened', 'Interrupted' in got.get('page', '') and 'stopped part-way' in got.get('page', ''), got)
    check('Undo all and Carry on both work', got.get('carried'), got)


def small_things(p):
    print('pieces')
    d = p.folder()
    keep = p.tmp / 'keep'
    (d / '.git' / 'hooks').mkdir(parents=True)
    (d / '.git' / 'hooks' / 'pre-push').write_text('theirs')
    c = workbench.Checkpoint(workbench.Folder(d), keep)
    c.remember('a.txt', d / 'a.txt')
    (d / 'a.txt').write_text('a')
    c.remember('a.txt', d / 'a.txt')          # the second write of a new file
    (d / 'a.txt').write_text('b')
    (d / 'index.html').write_text('changed')
    with open(str(keep / 'before.jsonl'), 'a') as f:
        f.write('["half a li')                 # cut short
    c = workbench.Checkpoint.load(workbench.Folder(d), keep)
    check('what git ran by itself before the job is remembered too', list(c.git) == ['hooks/pre-push'], c.git)
    rows = c.settle()
    check('a new file written twice is still new', [(r['path'], r['status']) for r in rows] == [('a.txt', 'added'), ('index.html', 'edited')], rows)
    (d / 'index.html').write_text(START)        # an undo that died after its first file
    u = workbench.undo(keep)
    check('an undo that was cut short can be finished', u['kept'] == [] and not (d / 'a.txt').exists(), u)
    (keep / 'before.jsonl').write_text('["index.html", [1, 1, null]]\n')
    check('originals never fully taken are not trusted', workbench.Checkpoint.load(workbench.Folder(d), keep) is None)
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    me = job_state.who(child.pid)
    check('a program is known by more than its number', me and not job_state.end({'pid': child.pid, 'who': 'somebody else'})
          and child.poll() is None)
    check('and ended when it is the one', job_state.end({'pid': child.pid, 'who': me}) and child.wait(5) is not None)


def gap_and_screen(p):
    d, rid = long_gap(p)
    walk(p, d, rid)
    check('Undo leaves the person\'s own work alone', (d / 'mine.txt').read_text() == 'worked on this all day\n'
          and (d / 'own.txt').exists() and (d / 'index.html').read_text() == START and not (d / 'new.txt').exists())


# Each on a computer of its own, so they can run side by side.
PARTS = {'pieces': small_things, 'http-1': lambda p: http_ais(p, HTTP_AIS[:4]), 'http-2': lambda p: http_ais(p, HTTP_AIS[4:]),
         'cli': cli_ais, 'cut-off': cut_off, 'leaving': leaving, 'long-gap': gap_and_screen}


def one(part):
    p, done = Place(), False
    try:
        PARTS[part](p)
        done = True
    finally:
        p.close()
        if stand_in.FAILS or not done:
            print((p.tmp / 'log').read_text()[-2500:] if (p.tmp / 'log').exists() else '')
    return 1 if stand_in.FAILS else 0


def main():
    if len(sys.argv) > 1:
        return one(sys.argv[1])
    procs = [(n, subprocess.Popen([sys.executable, __file__, n], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
             for n in PARTS]
    bad = []
    for n, proc in procs:
        print(proc.communicate()[0].rstrip())
        if proc.returncode:
            bad.append(n)
    print('%d FAILED: %s' % (len(bad), bad) if bad else 'all ok')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
