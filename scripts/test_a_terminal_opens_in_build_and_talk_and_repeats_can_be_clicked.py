#!/usr/bin/env python3
"""A terminal in Build, talking and repeating jobs, clicked through in Chromium.

In a real office: a project's terminal opens in that project's folder, runs what
is typed, is still there after a look at the files, hands what it shows to a
coworker as words the person sends, and is gone when ended. A repeating job and
a night job are set up from Work. In the preview: a talk becomes a job with one
press. All of it fits a phone 360 wide.

Needs the bundle: run `npm run build` first.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, cond, got=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else '  : %r' % (got,)))
    if not cond:
        FAILS.append(name)


DRIVER = r"""
const { chromium } = require('playwright');
const [base, id, shots] = process.argv.slice(2);
const out = {}, errors = [];
(async () => {
  const b = await chromium.launch();
  const page = async (w, h) => { const p = await b.newPage({ viewport: { width: w, height: h } }); p.setDefaultTimeout(20000); p.on('pageerror', e => errors.push(e.message)); return p; };
  const text = (p) => p.locator('.xterm-rows').innerText();
  const p = await page(1280, 860);
  await p.goto(base + '/os#build/' + id + '/terminal');
  await p.getByRole('button', { name: 'Open a terminal' }).click();
  await p.waitForSelector('.build-term .xterm-rows');
  await p.getByText('It stays open while you look elsewhere').waitFor();
  await p.waitForTimeout(800);
  await p.keyboard.type('echo "in $(basename "$PWD")" && echo made > from-terminal.txt\n');
  await p.waitForFunction(() => /in Garden/.test(document.querySelector('.xterm-rows').textContent), null, { timeout: 15000 });
  out.ran = true;
  await p.screenshot({ path: shots + '/terminal.png' });
  await p.getByRole('tab', { name: /^Files/ }).click();
  await p.waitForSelector('.build-files');
  await p.getByRole('tab', { name: 'Terminal' }).click();
  await p.waitForSelector('.build-term .xterm-rows');
  await p.waitForTimeout(400);
  out.stayed = /in Garden/.test(await text(p));
  await p.keyboard.type('echo again-$((40+2))\n');
  await p.waitForFunction(() => /again-42/.test(document.querySelector('.xterm-rows').textContent));
  out.goesOn = true;
  await p.getByRole('button', { name: 'Ask a coworker about this' }).click();
  out.asked = await p.getByLabel('What should change').inputValue();
  await p.getByRole('button', { name: 'End it' }).click();
  await p.getByRole('button', { name: 'Open a terminal' }).waitFor();
  out.ended = await p.locator('.xterm-rows').count() === 0;

  await p.goto(base + '/os#work/repeats');
  await p.getByRole('button', { name: 'Set up a repeating job' }).click();
  await p.getByLabel('What should be done?').fill('Tell me what changed');
  await p.getByRole('button', { name: 'Set it up' }).click();
  await p.locator('.work-repeat').first().waitFor();
  out.repeat = await p.locator('.work-repeat').first().innerText();
  await p.getByRole('button', { name: 'New repeating job' }).click();
  await p.getByLabel('What should be done?').fill('Fix the small things');
  await p.getByLabel('How often').selectOption('once');
  await p.screenshot({ path: shots + '/repeat-sheet.png' });
  await p.getByRole('button', { name: 'Set it up' }).click();
  await p.locator('.work-repeat').nth(1).waitFor();
  out.night = (await p.locator('.work-repeat').allInnerTexts()).find(t => /Fix the small/.test(t));

  const d = await page(1280, 860);
  await d.goto(base + '/os?demo#work/talk/Mara');
  await d.getByLabel('Say something to Mara').fill('Do the prices look right?');
  await d.keyboard.press('Enter');
  await d.getByRole('button', { name: 'Start this job' }).click();
  await d.waitForFunction(() => /^#work\/job_/.test(location.hash));
  await d.waitForSelector('.work-facts');
  out.talkJob = await d.locator('.sh-win.front').innerText();

  const f = await page(360, 740);
  out.wide = [];
  for (const place of ['work/talk/Mara', 'work/repeats']) {
    await f.goto(base + '/os?demo#' + place);
    await f.waitForSelector(place.includes('talk') ? '.work-talk-say' : '.work-repeat');
    await f.waitForTimeout(400);
    if (await f.evaluate(() => document.documentElement.scrollWidth > innerWidth || [...document.querySelectorAll('.work-talk, .work-repeat')].some(e => e.getBoundingClientRect().right > innerWidth + 1))) out.wide.push(place);
    await f.screenshot({ path: shots + '/' + place.replace(/\W/g, '-') + '.png' });
    await f.goto('about:blank');
  }
  await b.close();
})().catch(e => { errors.push(String(e)); }).finally(() => { console.log('RESULT ' + JSON.stringify({ ...out, errors })); process.exit(0); });
"""


def main():
    if not os.path.exists(os.path.join(ROOT, 'dist-ui', 'cos-terminal.js')):
        return check('the bundle is built (run `npm run build` first)', False)
    if subprocess.run(['node', '-e', 'require("playwright")'], capture_output=True, cwd=ROOT).returncode:
        return print('  skip  Playwright is not on this machine')
    # Under the home folder: the office only works in folders it was given.
    tmp = tempfile.mkdtemp(prefix='cos-terminal-', dir=os.path.expanduser('~'))
    site, state = os.path.join(tmp, 'Projects', 'Garden'), os.path.join(tmp, 'state')
    shots = os.environ.get('COS_SHOTS') or os.path.join(tmp, 'shots')
    for d in (site, os.path.join(state, 'memory'), shots):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(site, 'index.html'), 'w') as f:
        f.write('<h1>Garden</h1>')
    with open(os.path.join(state, 'memory', 'agents.json'), 'w') as f:
        json.dump([{'id': 'a-mara', 'name': 'Mara', 'role': 'Web builder'}], f)
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    base = 'http://127.0.0.1:%d' % port
    env = dict(os.environ, HOME=tmp, PORT=str(port), CAFRESOHQ_HQ_STATE_DIR=state, CAFRESOHQ_VAULT=os.path.join(tmp, 'Library'),
               CAFRESOHQ_ALLOWED_DIRS=os.path.join(tmp, 'Projects'), SHELL='/bin/bash', PYTHONUNBUFFERED='1')
    env.pop('CAFRESOHQ_API_KEY', None)
    log = open(os.path.join(tmp, 'office.log'), 'w')
    office = subprocess.Popen([sys.executable, os.path.join(ROOT, 'serve.py')], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        projects = []
        for _n in range(120):
            try:
                projects = json.load(urllib.request.urlopen(base + '/cos/build', timeout=5))['projects']
                break
            except (OSError, ValueError, KeyError):
                time.sleep(0.25)
        mine = next((p for p in projects if p['name'] == 'Garden'), None)
        check('a real office started and sees the project', bool(mine), projects)
        if not mine:
            return
        driver = os.path.join(tmp, 'drive.js')
        with open(driver, 'w') as f:
            f.write(DRIVER)
        run = subprocess.run(['node', driver, base, mine['id'], shots], cwd=ROOT, capture_output=True, text=True, timeout=200)
        line = next((ln for ln in run.stdout.splitlines() if ln.startswith('RESULT ')), '')
        r = json.loads(line[7:]) if line else {'errors': [run.stderr[-600:]]}
        check('nothing went wrong on the page', r['errors'] == [], r['errors'])
        check('the terminal is in the project\'s own folder and runs what is typed', r.get('ran') and os.path.exists(os.path.join(site, 'from-terminal.txt')))
        check('it is still there, and still running, after a look at the files', r.get('stayed') and r.get('goesOn'))
        check('what it shows can be handed to a coworker, and nothing is sent before the person presses Ask', 'again-42' in r.get('asked', ''), r.get('asked'))
        check('ended means ended', r.get('ended'))
        check('a repeating job is set up from Work', 'Every day at 08:00' in r.get('repeat', '') and 'Next ' in r.get('repeat', ''), r.get('repeat'))
        check('"Once, tonight" is a night job that goes on until morning', 'Once, at 22:00, and keeps going until 06:00' in (r.get('night') or ''), r.get('night'))
        check('what a coworker suggests in a talk becomes a job with one press', 'Replace the old prices' in r.get('talkJob', ''), r.get('talkJob'))
        check('it all fits a small phone', r.get('wide') == [], r.get('wide'))
    finally:
        office.terminate()
        try:
            office.wait(20)
        except subprocess.TimeoutExpired:
            office.kill()
        log.close()
        shutil.rmtree(tmp, ignore_errors=True)


main()
print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
