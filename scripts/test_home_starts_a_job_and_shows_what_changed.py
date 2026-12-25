#!/usr/bin/env python3
"""Home, driven in a real browser against a real serve.py and a stand-in model.

What a person gets on the screen the office now opens on (views/home.jsx):

  · a new office lands on Home, with nothing laid over it, ready to type into;
  · a job starts from the box, asks on its own page, and says yes or no there;
  · the file it changed is listed with its diff, and Undo all puts it back;
  · a model's words are shown, not obeyed: no picture of theirs is fetched and
    no link of theirs takes the app away;
  · an office from before /crew is offered no "later" it would not wait for;
  · Tasks and the builder tools are one press away under More;
  · Home is shown once to someone who had a favourite room, then never forced.

Needs node with Playwright and a Chromium. Skips (exit 0) without them; it
installs nothing.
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
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import test_any_ai_does_real_work_in_a_folder as stand_in  # noqa: E402

WALK = r'''
const { chromium } = require('playwright');
const { readFileSync } = require('fs');
const [base, file] = process.argv.slice(1);
const out = {};
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const p = await b.newPage({ viewport: { width: 1280, height: 860 } });
  p.setDefaultTimeout(15000);
  const asked = [], errors = [];
  p.on('request', r => asked.push(r.url()));
  p.on('pageerror', e => errors.push(e.message));
  await p.goto(base + '/hq.html');
  await p.waitForSelector('.hm-box');
  await p.waitForTimeout(3500);                       // longer than the hire sheet used to wait
  out.nothingOver = await p.locator('.modal').count() === 0;
  out.when = await p.locator('.hm-pick:has-text("When")').count();
  const old = await b.newPage({ viewport: { width: 1280, height: 860 } });
  await old.route('**/crew', r => r.fulfill({ status: 404, json: { error: 'not found' } }));
  await old.goto(base + '/hq.html');
  await old.waitForSelector('.hm-box');
  await old.waitForTimeout(1500);
  out.oldWhen = await old.locator('.hm-pick:has-text("When"), .hm-every').count();
  await old.close();
  out.shortRail = await p.locator('.rail nav a').allInnerTexts();
  await p.click('.hm-pick:has-text("Folder")');
  await p.click('text=Choose a folder');
  await p.click('.hm-list button:has-text("site")');
  await p.click('text=Use this folder');
  await p.fill('.hm-box textarea', 'Fix the heading');
  await p.click('.hm-go');
  await p.waitForSelector('.hm-ask');
  out.ask = await p.innerText('.hm-ask');
  out.untouched = readFileSync(file, 'utf8');
  await p.click('.hm-ask .primary');
  await p.waitForSelector('.hm-changes');
  out.after = readFileSync(file, 'utf8');
  await p.click('.hm-file');
  out.diff = await p.innerText('.hm-changes .hm-diff');
  out.pictures = asked.filter(u => u.includes('spy.example')).length + await p.locator('.hm-text img').count();
  const at = p.url();
  await p.click('.hm-text a:has-text("the page")');
  await p.click('.hm-text a:has-text("this")');
  await p.waitForTimeout(400);
  out.stayed = p.url() === at && await p.locator('.hm-job').count() === 1;
  await p.click('.hm-changes button:has-text("Undo all")');
  await p.click('.hm-changes .danger');
  await p.waitForSelector('.hm-changes :text("Undone")');
  out.undone = readFileSync(file, 'utf8');
  await p.click('.rail-more');
  out.longRail = await p.locator('.rail nav a').allInnerTexts();
  await p.click('.rail nav a:has-text("Library")');
  await p.waitForTimeout(800);
  await p.reload();
  await p.waitForSelector('.rail');
  await p.waitForTimeout(1500);
  out.kept = await p.locator('.hm').count() === 0;
  out.errors = errors;
  await b.close();
})().catch(e => { out.broke = e.message.slice(0, 600); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
'''


def main():
    probe = subprocess.run(['node', '-e', "const {chromium}=require('playwright');"
                            "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                           capture_output=True) if _has_node() else None
    if probe is None or probe.returncode:
        print('SKIP: no Playwright browser on this machine')
        return
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='home-')).resolve()
    site, home, state = tmp / 'Work' / 'site', tmp / 'home', tmp / 'state'
    for d in (site, home, state):
        d.mkdir(parents=True)
    page = site / 'index.html'
    page.write_text('<h1>Helo</h1>\n')
    stand_in.SCRIPT[:] = [
        [('edit_file', {'path': 'index.html', 'old': 'Helo', 'new': 'Hello'})],
        'Fixed. ![x](https://spy.example/leak.png) See [the page](javascript:alert(1)) or [this](/health).',
    ]
    mport, port = stand_in.free_port(), stand_in.free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), stand_in.Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
    env.update(PORT=str(port), HOME=str(home), HERMES_HOME=str(home / '.hermes'), CAFRESOHQ_HQ_STATE_DIR=str(state),
               CAFRESOHQ_ALLOWED_DIRS=str(tmp / 'Work'), CAFRESOHQ_OLLAMA_URL='http://127.0.0.1:%d/v1' % mport,
               CAFRESOHQ_CLAUDE_BIN=str(tmp / 'none'))
    log = open(str(tmp / 'log'), 'w')
    srv = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=log, stderr=log)
    base = 'http://127.0.0.1:%d' % port
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + '/health', timeout=2).read()
                break
            except OSError:
                time.sleep(0.2)
        r = subprocess.run(['node', '-e', WALK, base, str(page)], capture_output=True, text=True, timeout=100)
        line = [x for x in r.stdout.splitlines() if x.startswith('OUT')]
        got = json.loads(line[0][3:]) if line else {'broke': r.stderr[-600:]}
    finally:
        srv.terminate()
        model.shutdown()
    check = stand_in.check
    check('the walk finishes', not got.get('broke'), got.get('broke'))
    check('a new office opens on Home with nothing over it', got.get('nothingOver'))
    check('a job can be set for later', got.get('when') == 1, got.get('when'))
    check('an office that cannot wait is not asked to', got.get('oldWhen') == 0, got.get('oldWhen'))
    check('the rail starts short', 'Tasks' not in ''.join(got.get('shortRail', ['Tasks'])), got.get('shortRail'))
    check('the job asks on its own page, with the change to read',
          'Change index.html?' in got.get('ask', '') and '+<h1>Hello</h1>' in got.get('ask', ''), got.get('ask'))
    check('nothing is written before the yes', got.get('untouched') == '<h1>Helo</h1>\n', got.get('untouched'))
    check('the yes happens', got.get('after') == '<h1>Hello</h1>\n', got.get('after'))
    check('the changed file opens as a diff', '+<h1>Hello</h1>' in got.get('diff', ''), got.get('diff'))
    check('a picture in the reply is never fetched', got.get('pictures') == 0, got.get('pictures'))
    check('a link in the reply does not take the app away', got.get('stayed'))
    check('Undo all puts the file back', got.get('undone') == '<h1>Helo</h1>\n', got.get('undone'))
    check('More opens the rest', 'Tasks' in ''.join(got.get('longRail', [])), got.get('longRail'))
    check('after the first visit the office reopens where it was left', got.get('kept'))
    check('no script errors', got.get('errors') == [], got.get('errors'))
    if stand_in.FAILS:
        print('\n%d FAILED' % len(stand_in.FAILS))
        sys.exit(1)
    print('\nall ok')


def _has_node():
    try:
        return subprocess.run(['node', '--version'], capture_output=True).returncode == 0
    except OSError:
        return False


if __name__ == '__main__':
    main()
