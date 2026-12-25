#!/usr/bin/env python3
"""A new member gets from a bare computer to a finished job without homework.

Drives a real serve.py, and a real browser when there is one:

  · with no PORT the office steps over a taken port, says where it is, and a
    second start points at the office already running instead of a stack trace;
  · a port asked for by name and taken is one sentence;
  · another set of records is another office, with a port of its own;
  · a refused work folder is fixed with one press, and stays fixed;
  · the browser walk: no AI, connect one, press one button, see the page.

The walk skips (exit 0) without node, Playwright and a Chromium.
"""
import errno
import http.server
import json
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT)]
import first_run  # noqa: E402
import test_any_ai_does_real_work_in_a_folder as stand_in  # noqa: E402
import test_home_starts_a_job_and_shows_what_changed as home_walk  # noqa: E402

check = stand_in.check

WALK = r'''
const { chromium } = require('playwright');
const [base, shots] = process.argv.slice(1);
const out = {};
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const p = await b.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });
  p.setDefaultTimeout(20000);
  const errors = [], t0 = Date.now();
  p.on('pageerror', e => errors.push(e.message));
  const shot = async (n) => { if (shots) { await p.waitForTimeout(500); await p.screenshot({ path: shots + '/' + n + '.png' }); } };
  await p.goto(base + '/hq.html');
  await p.waitForSelector('.fr-step.is-warn');
  out.first = await p.innerText('.hm-start');
  out.newJobOff = await p.isDisabled('.hm-new') && (await p.innerText('.hm-side')).includes('Connect an AI first.');
  if (shots) await p.waitForTimeout(2500);            // the start picture fades
  await shot('1-first-open');
  await p.click('.fr-step.is-warn button');
  await p.waitForSelector('.fr-step.is-warn', { state: 'detached' });
  await p.click('.connect-head:has-text("Run on this computer")');
  console.log('PICKED');                              // now the member opens Ollama
  await p.click('button[aria-label="Connect Ollama"]');
  await p.waitForSelector('.fr-step.is-done:has-text("Ollama is ready")');
  await p.waitForSelector('.fr button:has-text("Make my page"):not([disabled])');
  await shot('2-ai-connected');
  /* An AI that was there all along: Home picks its model from what it already
     knows, even when the list of models will not load. */
  await p.evaluate(() => Object.keys(localStorage).filter(x => x.endsWith('homeAI')).forEach(x => localStorage.removeItem(x)));
  await p.route('**/agent/models*', route => route.abort());
  await p.reload();
  await p.waitForSelector('.fr button:has-text("Make my page"):not([disabled])');
  out.model = await p.innerText('.hm-pick:has-text("AI")');
  await p.unroute('**/agent/models*');
  const access = async (name) => { await p.click('.hm-pick:has-text("Access")'); await p.click('.hm-pop button:has-text("' + name + '")'); };
  await access('Look only');
  out.lookOff = await p.isDisabled('.fr button:has-text("Make my page")');
  await access('Ask me first');
  await p.click('.fr button:has-text("Make my page")');
  await p.waitForSelector('.hm-ask');
  out.asked = await p.innerText('.hm-ask');
  await p.click('.hm-ask .primary');
  await p.click('button:has-text("See the page")');
  out.page = await p.frameLocator('.hm-page').locator('h1').innerText();
  out.sandbox = await p.getAttribute('.hm-page', 'sandbox');
  out.seconds = (Date.now() - t0) / 1000;
  await shot('3-first-job-done');
  await p.click('.hm-new');
  out.done = await p.innerText('.fr-done');
  out.access = await p.innerText('.hm-pick:has-text("Access")');
  out.cardGone = await p.locator('.fr').count() === 0;
  await shot('4-set-up');
  await p.click('.fr-done button');
  out.saidOnce = await p.locator('.fr-done').count() === 0;
  out.errors = errors;
  await b.close();
})().catch(e => { out.broke = e.message.slice(0, 600); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
'''


def office(home, state, extra=None, wait=True):
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy|^PORT$|^CAFRESOHQ_', k)}
    env.update(HOME=str(home), USERPROFILE=str(home), HERMES_HOME=str(home / '.hermes'), CAFRESOHQ_HQ_STATE_DIR=str(state),
               CAFRESOHQ_CLAUDE_BIN=str(home / 'none'), CAFRESOHQ_CODEX_BIN=str(home / 'none'))
    env.update(extra or {})
    log = state.parent / (state.name + '.log')
    with open(str(log), 'w') as f:
        srv = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=f, stderr=f)
    if not wait:
        srv.wait(timeout=30)
        return srv, '', log.read_text()
    for _ in range(100):
        m = re.search(r'^CafresoHQ -> https?://localhost:(\d+)', log.read_text(), re.M)
        if m:
            return srv, 'http://127.0.0.1:' + m.group(1), log.read_text()
        time.sleep(0.1)
    srv.kill()
    sys.exit('the office did not start:\n' + log.read_text()[-800:])


def ask(url, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'{}')


def python_is_lent():
    def run(code):
        return lambda *a, **k: subprocess.CompletedProcess(a, code)
    def lent(platform, found, code=0):
        env = {'PATH': '/x'}
        return first_run.lend_python(env, platform, lambda n: found, run(code), '/office/python3') and env['PATH'].startswith('/office' + os.pathsep)
    check('a computer with Python keeps its own', not lent('linux', '/usr/bin/python3'))
    check('one without borrows the office\'s', lent('linux', None))
    check('a Mac\'s stand-in does not count as Python', lent('darwin', '/usr/bin/python3', 2) and not lent('darwin', '/usr/bin/python3', 0))
    check('nor does the Store\'s on Windows', lent('win32', r'C:\Users\a\AppData\Local\Microsoft\WindowsApps\python.exe'))


def the_reason_is_the_real_one():
    say = first_run.port_taken_line
    check('a port is called taken only when it is', 'in use' in say(8795, OSError(errno.EADDRINUSE, 'x'))
          and 'in use' not in say(8795, OSError(errno.ENOBUFS, 'no room')) and 'no room' in say(8795, OSError(errno.ENOBUFS, 'no room')))


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='first-')).resolve()
    home, state = tmp / 'home', tmp / 'state'
    for d in (home, state, tmp / 'other', tmp / 'third'):
        d.mkdir()
    (home / 'Documents').write_text('not a folder')          # refused, whoever runs this test
    python_is_lent()
    the_reason_is_the_real_one()

    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        blocker.bind(('127.0.0.1', first_run.PORTS[0]))
        blocker.listen(5)
    except OSError:
        pass                                                  # taken already: just as good
    mport = stand_in.free_port()
    stand_in.SCRIPT[:] = ['ready', [('write_file', {'path': 'index.html', 'content': '<h1>Hello from Sam</h1><script>try { parent.document; document.querySelector(\'h1\').append(\' GOT IN\') } catch (e) {}</script>'})],
                          'Your page is ready.']
    running, model = [], None
    try:
        srv, base, log = office(home, state, {'CAFRESOHQ_OLLAMA_URL': 'http://127.0.0.1:%d/v1' % mport})
        running.append(srv)
        port = int(base.rsplit(':', 1)[1])
        check('a taken port is stepped over', port in first_run.PORTS[1:], port)
        check('and the office says so', 'is in use by another program, so your office uses %d' % port in log, log[:400])

        check('no phone address while only this computer can connect', 'Mobile / LAN' not in log, log[:400])

        again, _, said = office(home, state, wait=False)
        check('a second start points at the running office', again.returncode == 0 and 'already running' in said
              and str(port) in said and 'Traceback' not in said, said[-300:])
        named, _, said = office(home, tmp / 'third', {'PORT': str(port)}, wait=False)
        check('a port asked for and taken is one sentence', named.returncode == 1 and 'port %d is in use' % port in said
              and 'Traceback' not in said, said[-300:])
        other, obase, _ = office(home, tmp / 'other')
        running.append(other)
        check('other records are another office', obase != base, obase)

        code, s = ask(base + '/agents/setup')
        check('the refused folder is noticed', code == 200 and s['folder'] == {'ok': False, 'name': os.path.join('Documents', 'CafresoHQ'), 'canMove': True}, s)
        check('a page from elsewhere cannot move it', _from_elsewhere(base) == 403)

        if home_walk._has_node():
            node = subprocess.Popen(['node', '-e', WALK, base, os.environ.get('FIRST_RUN_SHOTS', '')],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            lines = []
            for x in node.stdout:
                lines.append(x)
                if x.startswith('PICKED'):
                    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), stand_in.Model)
                    threading.Thread(target=model.serve_forever, daemon=True).start()
            node.wait(timeout=30)
            line = [x for x in lines if x.startswith('OUT')]
            got = json.loads(line[0][3:]) if line else {}
            if not got or 'Executable doesn' in got.get('broke', ''):
                print('SKIP the walk: no Playwright browser on this machine')
                ask(base + '/agents/setup/folder', {})
            else:
                walk(got, home)
        else:
            ask(base + '/agents/setup/folder', {})

        srv.send_signal(signal.SIGTERM)
        srv.wait(timeout=10)
        srv, base2, _ = office(home, state)
        running.append(srv)
        check('it comes back at the same address', base2 == base, base2)
        s = ask(base2 + '/agents/setup')[1]
        check('and remembers the folder', s['folder']['ok'] and s['folder']['name'] == 'CafresoHQ', s)
    finally:
        for p in running:
            p.kill()
        blocker.close()
        if model:
            model.shutdown()
    if stand_in.FAILS:
        print('\n%d FAILED' % len(stand_in.FAILS))
        sys.exit(1)
    print('\nall ok')


def _from_elsewhere(base):
    req = urllib.request.Request(base + '/agents/setup/folder', data=b'{}', headers={'Origin': 'https://evil.example'})
    try:
        return urllib.request.urlopen(req, timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code


def walk(got, home):
    check('the walk finishes', not got.get('broke'), got.get('broke'))
    text = got.get('first', '')
    check('the first screen says what is ready, what is wrong and what is next',
          all(w in text for w in ('Your office runs on this computer', 'moved to', 'did not let CafresoHQ use Documents', 'Connect an AI', 'Get a first job done')), text)
    check('one press later there is a page to look at', got.get('page') == 'Hello from Sam', got.get('page'))
    check('it is really in the new folder', any((home / 'CafresoHQ').glob('*/index.html')))
    check('a model\'s page has no way into the office', got.get('sandbox') == 'allow-scripts', got.get('sandbox'))
    check('the office says how long it took, once', 'first job was done' in got.get('done', '') and got.get('cardGone') and got.get('saidOnce'), got)
    check('+ New job says why it cannot start yet', got.get('newJobOff'))
    check('a model is picked without the list of models', 'pick a model' not in got.get('model', 'pick a model') and '·' in got['model'], got.get('model'))
    check('the first job keeps to the access on screen', got.get('lookOff') and 'Create index.html?' in got.get('asked', ''), got)
    check('new jobs still ask first', 'Ask me first' in got.get('access', ''), got.get('access'))
    check('no script errors', got.get('errors') == [], got.get('errors'))
    print('       first screen to a page on screen: %.1f s with an instant AI' % got.get('seconds', 0))


if __name__ == '__main__':
    main()
