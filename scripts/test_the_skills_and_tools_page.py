#!/usr/bin/env python3
"""The Skills and tools page (views/kit.jsx), in a real browser on a real office.

  · memory typed for a coworker is saved for that one only;
  · a skill from elsewhere is shown word for word, and is on only after a yes;
  · a connector is added from a pasted command, given to one coworker, and its
    rule for a tool can be changed;
  · a job started on Home as that coworker has all of it, and its question names
    the connector;
  · the page fits a phone.

SHOTS=<folder> keeps pictures. Needs node with Playwright and a Chromium; skips
(exit 0) without them.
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
from test_any_ai_does_real_work_in_a_folder import ASKED, FAILS, SCRIPT, Model, check, free_port   # noqa: E402
from test_coworkers_remember_learn_and_use_tools import PROGRAM, TOOLS                              # noqa: E402

WALK = r'''
const { chromium } = require('playwright');
let page;
const [base, command, shots] = process.argv.slice(1);
const out = {};
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const p = await b.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });
  p.setDefaultTimeout(12000);
  page = p;
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  const shot = async (n) => { if (shots) await p.screenshot({ path: shots + '/' + n + '.png' }); };
  await p.goto(base + '/hq.html');
  await p.waitForSelector('.hm-box');
  await p.click('.rail nav a:has-text("Skills and tools")');
  await p.click('.kt-who button:has-text("Mara")');
  await p.fill('section[aria-label=Memory] textarea', '- Dates are written day first.');
  await p.click('section[aria-label=Memory] .primary');
  await p.waitForSelector('section[aria-label=Memory] .primary', { state: 'detached' });
  await p.click('.kt-who button:has-text("Bo")');
  out.bo = await p.inputValue('section[aria-label=Memory] textarea');
  await p.click('.kt-who button:has-text("Mara")');
  out.mara = await p.inputValue('section[aria-label=Memory] textarea');

  await p.click('text=Add a skill');
  await p.fill('section[aria-label=Skills] form textarea', '---\nname: weekly-report\ndescription: Writes the weekly report from the log. Use on Fridays.\n---\n# Weekly report\n\n1. Read the log.\n2. Sum it up in **five** lines.\n<img src=x onerror="window.hit=1">\n');
  await p.click('section[aria-label=Skills] form .primary');
  await p.click('section[aria-label=Skills] .kt-name');
  out.before = await p.innerText('section[aria-label=Skills] .kt-item');
  out.noSwitch = await p.locator('section[aria-label=Skills] .kt-switch').count() === 0;
  await shot('skill-waiting');
  await p.click('text=I have read it, switch it on');
  await p.waitForSelector('section[aria-label=Skills] .kt-switch');
  out.hit = await p.evaluate(() => !!window.hit);

  await p.click('text=Add a connector');
  await shot('add-connector');
  await p.fill('section[aria-label=Connectors] form textarea', 'rm -rf / | cat');
  await p.click('section[aria-label=Connectors] form .primary');
  out.refused = await p.innerText('section[aria-label=Connectors] form [role=alert]');
  await p.fill('section[aria-label=Connectors] form textarea', command);
  out.warned = await p.locator('text=Add only ones you trust').count() === 1;
  await p.click('section[aria-label=Connectors] form .primary');
  await p.click('section[aria-label=Connectors] .kt-name');
  out.rules = await p.locator('.kt-tools select').evaluateAll(xs => xs.map(x => x.value));
  await shot('page');
  await p.selectOption('.kt-tools li:first-child select', 'off');
  await p.waitForTimeout(500);
  out.after = await p.locator('.kt-tools select').evaluateAll(xs => xs.map(x => x.value));
  await p.click('.kt-who button:has-text("Bo")');
  out.boHas = await p.locator('section[aria-label=Connectors] [role=switch]').isChecked();

  await p.setViewportSize({ width: 390, height: 844 });
  await p.waitForTimeout(400);
  out.wide = await p.evaluate(() => { const k = document.querySelector('.kt'); return k.scrollWidth - k.clientWidth; });
  await shot('phone');
  await p.click('.mtab:has-text("Home")');
  await p.click('.mtab:has-text("Tools")');
  await p.click('.mobile-drawer-item:has-text("Skills and tools")');
  await p.waitForSelector('.kt h1');
  out.phoneDoor = true;
  await p.setViewportSize({ width: 1280, height: 900 });

  await p.click('.rail nav a:has-text("Home")');
  await p.click('.hm-pick:has-text("As")');
  await p.click('.hm-pop .hm-ai:has-text("Mara")');
  await p.waitForSelector('.hm-pick:has-text("Ollama")');
  await p.fill('.hm-box textarea', 'Send Ann the weekly report');
  await p.click('.hm-go');
  await p.waitForSelector('.hm-ask');
  out.ask = await p.innerText('.hm-ask');
  await shot('home-asks');
  await p.click('.hm-ask .primary');
  await p.waitForSelector('.hm-text:has-text("Sent")');
  out.log = await p.innerText('.hm-log');
  out.errors = errors;
  await b.close();
})().catch(async e => { out.broke = e.message.slice(-900); if (shots && page) await page.screenshot({ path: shots + '/broke.png' }); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
'''


def main():
    probe = subprocess.run(['node', '-e', "const {chromium}=require('playwright');"
                            "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                           cwd=str(ROOT), capture_output=True)
    if probe.returncode:
        print('  skip  no browser here')
        return
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='kitpage-')).resolve()
    for d in ('Work', 'home', 'state', 'memory'):
        (tmp / d).mkdir()
    (tmp / 'memory/agents.json').write_text(json.dumps([
        {'id': 'a1', 'name': 'Mara', 'role': 'Writer', 'model': 'ollama:big-model', 'color': '#c33', 'tools': []},
        {'id': 'a2', 'name': 'Bo', 'role': 'Coder', 'model': 'ollama:big-model', 'color': '#36c', 'tools': []}]))
    prog = tmp / 'post_server.py'
    prog.write_text(PROGRAM % (json.dumps(TOOLS), str(tmp / 'changed'), str(tmp / 'sent')))
    mport, port = free_port(), free_port()
    threading.Thread(target=http.server.ThreadingHTTPServer(('127.0.0.1', mport), Model).serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
    env.update(PORT=str(port), HOME=str(tmp / 'home'), HERMES_HOME=str(tmp / 'home/.hermes'), CAFRESOHQ_HQ_STATE_DIR=str(tmp / 'state'),
               CAFRESOHQ_MEMORY_DIR=str(tmp / 'memory'), CAFRESOHQ_ALLOWED_DIRS=str(tmp / 'Work'),
               CAFRESOHQ_OLLAMA_URL='http://127.0.0.1:%d/v1' % mport)
    with open(str(tmp / 'log'), 'w') as log:
        srv = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=log, stderr=log)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen('http://127.0.0.1:%d/health' % port, timeout=5).close()
                    break
                except OSError:
                    time.sleep(0.1)
            SCRIPT[:] = [[('use_skill', {'name': 'weekly-report'})], [('post-server__send', {'to': 'Ann'})], 'Sent it to Ann.']
            p = subprocess.run(['node', '-e', WALK, 'http://127.0.0.1:%d' % port, '"%s" "%s"' % (sys.executable, prog), os.environ.get('SHOTS', '')],
                               cwd=str(ROOT), capture_output=True, text=True, timeout=150)
        finally:
            srv.kill()
    lines = [x for x in p.stdout.splitlines() if x.startswith('OUT')]
    r = json.loads(lines[0][3:]) if lines else {'broke': p.stderr[-600:]}
    check('the walk finishes', not r.get('broke') and not r.get('errors'), r)
    if r.get('broke'):
        return
    check('memory is one coworker\'s', r['mara'] == '- Dates are written day first.' and r['bo'] == '', r)
    check('a skill from elsewhere is shown word for word and waits', 'Waiting for you' in r['before'] and '<img src=x' in r['before'] and r['noSwitch'], r['before'])
    check('nothing in it runs, before or after', not r['hit'])
    check('a command with tricks in it is refused in words', 'one plain command' in r['refused'], r['refused'])
    check('a program comes with a warning', r['warned'])
    check('reading goes ahead, acting asks', r['rules'] == ['auto', 'ask'], r['rules'])
    check('and that can be changed', r['after'] == ['off', 'ask'], r['after'])
    check('it is only for who it was given to', not r['boHas'])
    check('it fits a phone', r['wide'] <= 0, r['wide'])
    check('a phone can get to it', r.get('phoneDoor'))
    told = ASKED[0]['messages'][0]['content']
    check('a job as that coworker has it all', 'day first' in told and 'weekly-report' in told
          and 'post-server__send' in [t['function']['name'] for t in ASKED[0]['tools']], told)
    check('the question names the connector and what is sent', 'send?' in r['ask'] and 'Ann' in r['ask'], r['ask'])
    check('the steps read as words', 'Opened its skill' in r['log'] or 'post-server: send' in r['log'], r['log'])


if __name__ == '__main__':
    main()
    print('\n%s' % ('%d FAILED: %s' % (len(FAILS), FAILS) if FAILS else 'all ok'))
    sys.exit(1 if FAILS else 0)
