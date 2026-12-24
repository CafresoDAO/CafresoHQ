#!/usr/bin/env python3
"""The board on Home, in a real browser: every agent, what waits, what repeats.

  · a job set to repeat from the When menu is listed with its next time, in words;
  · a follow-up can be lined up while the job still works, and says it is next;
  · the board shows who works, on what, what waits and why, and the day's cost;
  · Stop, Remove and Pause do what they say;
  · on a phone nothing runs off the side.

Needs node with Playwright and a Chromium. Skips (exit 0) without them.
SHOTS=<folder> also saves pictures.
"""
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import test_many_agents_work_at_once_and_on_a_schedule as crew_test  # noqa: E402
from test_any_ai_does_real_work_in_a_folder import FAILS, check, free_port  # noqa: E402
from test_home_starts_a_job_and_shows_what_changed import _has_node  # noqa: E402

WALK = r'''
const { chromium } = require('playwright');
const [base, shots] = process.argv.slice(1);
const out = {};
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const p = await b.newPage({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: shots ? 2 : 1 });
  p.setDefaultTimeout(12000);
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  const shot = async (n) => { if (shots) await p.screenshot({ path: `${shots}/${n}.png` }); };
  const folder = async (name) => {
    await p.click('.hm-pick:has-text("Folder")');
    await p.click('text=Choose a folder');
    await p.click(`.hm-list button:has-text("${name}")`);
    await p.click('text=Use this folder');
  };
  await p.goto(base + '/hq.html');
  await p.waitForSelector('.hm-pick-v:has-text("slow-model")');
  // It repeats.
  await folder('shop');
  await p.click('.hm-pick:has-text("Access")');
  await p.click('.hm-ai:has-text("Edit files")');
  await p.fill('.hm-box textarea[aria-label="What do you want done?"]', 'Read the new orders and write a summary');
  await p.click('.hm-pick:has-text("When")');
  await p.selectOption('.hm-when select', 'weekdays');
  await p.fill('.hm-when input[type=time]', '07:30');
  await p.fill('.hm-when label:has-text("Keep working") input', '09:00');
  await p.fill('.hm-when textarea', 'npm test');
  out.fits = await p.evaluate(() => { const r = document.querySelector('.hm-pop').getBoundingClientRect(); return r.bottom <= innerHeight && r.right <= innerWidth; });
  await shot('1-when');
  await p.keyboard.press('Escape');
  await p.click('.hm-go');
  await p.waitForSelector('.hm-board .hm-crewrow:has-text("Read the new orders")');
  out.repeat = await p.innerText('.hm-crewrow:has-text("Read the new orders")');
  // One works, the next is lined up behind it.
  await p.click('.hm-new');
  await folder('site');
  await p.fill('.hm-box textarea[aria-label="What do you want done?"]', 'Build the pricing page');
  await p.click('.hm-go');
  await p.waitForSelector('.hm-working');
  await p.fill('.hm-job textarea', 'Check the page on a phone');
  out.button = await p.innerText('.hm-go');
  await p.click('.hm-go');
  await p.waitForSelector('.hm-next');
  out.next = await p.innerText('.hm-next');
  await shot('2-line-up');
  await p.evaluate(async (jobs) => { for (const j of jobs) await fetch('/runs', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ driver: 'ollama', model: 'slow-model', queue: true, ...j }) }); },
    [{ prompt: 'Explain how the shop works', cwd: process.env.SHOP, access: 'look' }, { prompt: 'Make the menu work on a phone', cwd: process.env.SITE, access: 'auto' }]);
  await p.click('.hm-every');
  await p.waitForSelector('.hm-crewrow:has-text("Make the menu")');
  await p.waitForSelector('.hm-helpers');
  out.board = await p.innerText('.hm-board');
  await shot('3-board');
  await p.setViewportSize({ width: 390, height: 844 });
  await p.waitForTimeout(400);
  out.sideways = await p.evaluate(() => [...document.querySelectorAll('.hm-board *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className || e.tagName).slice(0, 5));
  await shot('4-phone');
  await p.locator('.hm-board .hm-inline input').scrollIntoViewIfNeeded();
  out.reach = await p.evaluate(() => { const r = document.querySelector('.hm-board .hm-inline input').getBoundingClientRect(); return !!document.elementFromPoint(r.x + 5, r.y + r.height / 2).closest('.hm-inline'); });
  await p.setViewportSize({ width: 1280, height: 900 });
  await p.click('.hm-crewrow:has-text("Make the menu") button:has-text("Remove")');
  await p.waitForSelector('.hm-crewrow:has-text("Make the menu")', { state: 'detached' });
  await p.click('.hm-crewrow:has-text("Build the pricing") button:has-text("Stop")');
  await p.waitForSelector('.hm-crewrow:has-text("Check the page"):has-text("did not finish")');
  await p.click('.hm-crewrow:has-text("Read the new orders") button:has-text("Pause")');
  await p.waitForSelector('.hm-crewrow:has-text("Read the new orders"):has-text("Paused")');
  await p.click('.hm-crewname:has-text("Read the new orders")');
  await p.fill('.hm-edit > textarea', 'Read the returns');
  await p.click('.hm-edit button:has-text("Save")');
  await p.waitForSelector('.hm-crewrow:has-text("Read the returns")');
  out.edited = await p.innerText('.hm-crewrow:has-text("Read the returns")');
  out.errors = errors;
  await b.close();
})().catch(e => { out.broke = e.message.slice(0, 600); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
'''


def main():
    probe = _has_node() and subprocess.run(['node', '-e', "const {chromium}=require('playwright');"
                                            "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                                           capture_output=True).returncode == 0
    if not probe:
        print('SKIP: no Playwright browser on this machine')
        return
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='board-')).resolve()
    for d in ('home', 'state', 'Work/site', 'Work/shop'):
        (tmp / d).mkdir(parents=True)
    crew_test.SLOW['hold'] = threading.Event()
    mport = free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), crew_test.Model)
    model.daemon_threads = True
    threading.Thread(target=model.serve_forever, daemon=True).start()
    o = crew_test.Office(tmp, mport)

    def answer(body):
        if 'Explain' in body['messages'][-1]['content']:
            return [('ask_helpers', {'questions': ['How is an order paid for?', 'Where are prices kept?', 'What happens when stock runs out?']})]
        crew_test.SLOW['hold'].wait(30)
        return 'ok'
    crew_test.answer = answer
    try:
        r = subprocess.run(['node', '-e', WALK, o.base, os.environ.get('SHOTS', '')], capture_output=True, text=True, timeout=100,
                           env=dict(os.environ, SITE=str(tmp / 'Work/site'), SHOP=str(tmp / 'Work/shop')))
        line = [x for x in r.stdout.splitlines() if x.startswith('OUT')]
        got = json.loads(line[0][3:]) if line else {'broke': r.stderr[-600:]}
    finally:
        crew_test.SLOW['hold'].set()
        o.close()
        model.shutdown()
    check('the walk finishes', not got.get('broke'), got.get('broke'))
    said = got.get('repeat', '')
    check('a repeating job says when, in words', 'Weekdays at 07:30, until 09:00' in said and 'Next: ' in said, said)
    check('the When menu stays on the screen', got.get('fits'))
    check('a follow-up can be lined up behind a working job', got.get('button') == 'Line up' and 'Check the page' in got.get('next', ''), got)
    board = got.get('board', '')
    check('the board counts who works', '2 of 4' in board, board)
    check('it shows the helpers under their job', board.count('Helper ·') == 3, board)
    check('it says why a job waits', 'After the job before it' in board and 'changing files in that folder' in board, board)
    check('and what today cost', 'free, on this computer' in board, board)
    check('nothing runs off a phone', got.get('sideways') == [], got.get('sideways'))
    check('the end of the board can be reached on a phone', got.get('reach'))
    check('changing the words keeps the times and the pause', 'Weekdays at 07:30' in got.get('edited', '') and 'Paused' in got.get('edited', ''), got.get('edited'))
    check('no script errors', got.get('errors') == [], got.get('errors'))
    if FAILS:
        print('\n%d FAILED' % len(FAILS))
        sys.exit(1)
    print('\nall ok')


if __name__ == '__main__':
    main()
