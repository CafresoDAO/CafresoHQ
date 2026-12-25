#!/usr/bin/env python3
"""Your AIs, the app (cos_ui/apps/brains.jsx), in a real Chromium.

Against a real office with stand-in AIs behind it, and against the clickable
preview. Needs the bundle (`npm run build`) and Playwright; skips without them.

What must hold:
  · opening the app for the first time shows what was found on the machine
  · Test now shows each step as it finishes and ends in a state that is true
  · the order changes by dragging a card's handle and by the arrow keys, and
    the office keeps it
  · Add an AI takes a key, tests for real, and only then says it was added;
    the key is not in the page afterwards
  · it fits a phone, has no jargon on it, and the preview behaves the same
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
from brains_standins import Office, StandIn     # noqa: E402

KEY = 'sk-or-standin-0f0e0d0c0b0a0908'
PAGE = r'''
const { chromium } = require('playwright');
const [base, key] = process.argv.slice(2);
const out = [];
const check = (name, ok, detail) => out.push({ name, ok: !!ok, detail: ok ? '' : String(detail === undefined ? '' : detail).slice(0, 600) });
const api = async (path, body) => (await fetch(base + path, body ? { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) } : {})).json();
(async () => {
  const browser = await chromium.launch();
  const errors = [];
  const fresh = async (w, h, url) => {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(url);
    await page.waitForSelector('.brains-card', { timeout: 20000 });
    return page;
  };
  const card = (page, id) => page.locator(`.brains-card[data-brain="${id}"]`);
  const ids = (page) => page.locator('.brains-card').evaluateAll(els => els.map(e => e.dataset.brain));

  // ---- the real office ----
  let page = await fresh(1280, 900, base + '/os#brains');
  await page.waitForFunction(() => document.querySelectorAll('.brains-card').length >= 2);
  check('first run says what it found here', await page.getByText(/Found 2 AIs already here/).count() === 1, await page.locator('.c-page').last().innerText());
  check('LM Studio first, because it costs nothing and came first', (await ids(page))[0] === 'lmstudio', await ids(page));
  await card(page, 'lmstudio').getByText('Ready', { exact: true }).waitFor({ timeout: 30000 });
  check('the office tested it by itself and the card says Ready', true);
  await card(page, 'ollama').getByText('Chat only').waitFor({ timeout: 30000 });
  check('the one that cannot use tools says Chat only, with what to do', (await card(page, 'ollama').locator('.brains-why').innerText()).includes('plain words'));
  check('a free AI says it is free', (await card(page, 'lmstudio').innerText()).includes('Free. It runs on this computer.'));
  check('speed is in words a second', /About [\d,]+ words a second/.test(await card(page, 'lmstudio').innerText()), await card(page, 'lmstudio').innerText());

  await card(page, 'lmstudio').getByRole('button', { name: 'Test now' }).click();
  await card(page, 'lmstudio').getByText('Testing', { exact: true }).waitFor({ timeout: 5000 });
  check('Test now shows it is testing', true);
  await card(page, 'lmstudio').locator('.brains-steps li.ok').nth(4).waitFor({ timeout: 30000 });
  check('and ends with all five steps passed on the card', await card(page, 'lmstudio').locator('.brains-steps li.ok').count() === 5);
  check('with the tool step in words', (await card(page, 'lmstudio').innerText()).includes('It asked for a tool, got the result and used it.'));

  await card(page, 'ollama').locator('.brains-grip').focus();
  await page.keyboard.press('ArrowUp');
  await page.waitForFunction(() => document.querySelector('.brains-card').dataset.brain === 'ollama');
  check('the up arrow on a handle moves the card', (await api('/cos/brains')).order[0] === 'ollama', (await api('/cos/brains')).order);
  check('and it is said aloud for someone who cannot see it', (await page.locator('.brains-sr[aria-live]').innerText()).includes('Ollama is now first choice of 2'), await page.locator('.brains-sr[aria-live]').innerText());
  check('focus stays on the handle that moved', await page.evaluate(() => document.activeElement.closest('.brains-card').dataset.brain) === 'ollama');

  const grip = await card(page, 'ollama').locator('.brains-grip').boundingBox();
  const below = await card(page, 'lmstudio').boundingBox();
  await page.mouse.move(grip.x + grip.width / 2, grip.y + 20);
  await page.mouse.down();
  await page.mouse.move(grip.x + grip.width / 2, below.y + below.height / 2 + 40, { steps: 8 });
  await page.mouse.up();
  await page.waitForFunction(() => document.querySelector('.brains-card').dataset.brain === 'lmstudio');
  await page.waitForTimeout(400);
  check('dragging a handle moves the card, and the office keeps the order', (await api('/cos/brains')).order[0] === 'lmstudio', (await api('/cos/brains')).order);

  await page.getByRole('button', { name: 'Add an AI' }).click();
  const sheet = page.getByRole('dialog');
  await sheet.getByRole('button', { name: /OpenRouter/ }).click();
  check('the set-up says where the key is kept', (await sheet.innerText()).includes('Kept where this office keeps its other keys'));
  await sheet.locator('input[type=password]').fill(key);
  await sheet.getByRole('button', { name: 'Connect and test' }).click();
  await sheet.locator('.c-banner.good').waitFor({ timeout: 40000 });
  check('adding ends with a real test that passed', (await sheet.locator('.c-banner.good').innerText()).includes('OpenRouter answered and used a tool'), await sheet.innerText());
  check('six steps, each passed', await sheet.locator('.brains-steps li.ok').count() === 6, await sheet.innerText());
  await sheet.getByRole('button', { name: 'Done' }).click();
  await card(page, 'openrouter').waitFor({ timeout: 8000 });
  check('it is on the list, last, after the ones that cost nothing', (await ids(page)).slice(-1)[0] === 'openrouter', await ids(page));
  check('the key is nowhere in the page', !(await page.content()).includes(key));
  check('a wrong key is a sentence in the sheet, and nothing is called added', await (async () => {
    await api('/agent/key', { driver: 'openrouter', key: 'sk-or-not-the-right-one' });
    await card(page, 'openrouter').getByRole('button', { name: 'Test now' }).click();
    await card(page, 'openrouter').locator('.brains-why').getByText('OpenRouter turned down the key it was given.').waitFor({ timeout: 20000 });
    return (await card(page, 'openrouter').innerText()).includes('Needs setting up');
  })());

  const said = await page.locator('.c-page').last().innerText();
  const bad = ['model', 'provider', 'driver', 'agent', 'token', '127.0.0.1', 'localhost', 'undefined', 'NaN', 'null'].filter(w => said.toLowerCase().includes(w.toLowerCase()));
  check('no jargon, address or blank value on screen', bad.length === 0, bad.join(', '));
  await page.goto(base + '/os#home');
  await page.getByText(/\d of \d ready/).first().waitFor({ timeout: 8000 });
  check('Home has its card: how many are ready, and where a job starts', (await page.locator('body').innerText()).includes('A new job starts on Your GPU (LM Studio).'), await page.locator('body').innerText());
  await page.keyboard.press('Control+k');
  await page.keyboard.type('add an ai');
  await page.keyboard.press('Enter');
  await page.getByRole('dialog', { name: 'Add an AI' }).waitFor({ timeout: 5000 });
  check('the command bar opens Add an AI', true);
  await page.context().close();

  // ---- a phone ----
  page = await fresh(360, 740, base + '/os#brains');
  check('on a phone nothing runs off the side', await page.evaluate(() => document.scrollingElement.scrollWidth) <= 360);
  const small = await page.locator('.brains-card button').evaluateAll(els => els.map(e => e.getBoundingClientRect()).filter(r => r.width && (r.height < 44 || r.width < 44)).length);
  check('every button on a card is big enough for a thumb', small === 0, small + ' too small');
  await page.context().close();

  // ---- the preview ----
  page = await fresh(1280, 900, base + '/cos.html?demo#brains');
  check('the preview shows the cast\'s five AIs', (await ids(page)).length === 5, await ids(page));
  check('each coworker is on the AI the preview gives them', (await card(page, 'claude-code').innerText()).includes('Mara') && (await card(page, 'codex').innerText()).includes('Kai'));
  await card(page, 'codex').getByRole('button', { name: 'Test now' }).click();
  await card(page, 'codex').locator('.c-spin').first().waitFor({ timeout: 4000 });
  await card(page, 'codex').getByText('It opened a file by itself and read what was in it.').waitFor({ timeout: 10000 });
  await card(page, 'codex').getByText('Ready', { exact: true }).waitFor({ timeout: 6000 });
  check('Test now runs step by step in the preview, and ends Ready', (await card(page, 'codex').innerText()).includes('Codex answers and can use tools. Ready for work.'));
  await card(page, 'codex').locator('.brains-grip').focus();
  await page.keyboard.press('ArrowUp');
  await page.waitForFunction(() => [...document.querySelectorAll('.brains-card')].map(e => e.dataset.brain).indexOf('codex') === 2);
  check('cards reorder in the preview', true);
  await page.getByLabel('The AI Vera starts on').selectOption('cafreso');
  await card(page, 'cafreso').getByText('Vera').waitFor({ timeout: 4000 });
  check('giving a coworker another AI moves her to that card', true);
  await page.context().close();

  check('no errors in the page', errors.length === 0, errors.join(' | '));
  await browser.close();
  console.log('RESULT ' + JSON.stringify(out));
})().catch(e => { console.log('RESULT ' + JSON.stringify(out.concat([{ name: 'the browser run finished', ok: false, detail: String(e).slice(0, 900) }]))); process.exit(0); });
'''

FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('' if cond else '   ' + str(detail)[:700]))
    if not cond:
        FAILS.append(name)


def main():
    if not (ROOT / 'dist-ui' / 'cos-shell.js').is_file() or not shutil.which('node'):
        print('  skip  needs the bundle (npm run build) and node')
        return
    if subprocess.run(['node', '-e', 'require("playwright")'], capture_output=True).returncode:
        print('  skip  Playwright is not on this machine')
        return
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='cos-brains-ui-')).resolve()
    lm = StandIn('healthy', native='lmstudio', gap=0.05).start()
    ol = StandIn('text_tools', native='ollama', models=('llama-chat',)).start()
    paid = StandIn('healthy', key=KEY, prefix='/api/v1', models=('acme/big-one',), gap=0.05).start()
    office = Office(ROOT, tmp, CAFRESOHQ_LMSTUDIO_URL=lm.url, CAFRESOHQ_OLLAMA_URL=ol.url, CAFRESOHQ_OPENROUTER_URL=paid.root,
                    CAFRESOHQ_CLAUDE_BIN=tmp / 'none', PATH='/usr/bin:/bin', CAFRESOHQ_BRAINS_QUIET_TESTS='1', CAFRESOHQ_BRAINS_PACE='0.02', CAFRESOHQ_BRAINS_TOTAL='20')
    try:
        office.start()
        script = tmp / 'page.js'
        script.write_text(PAGE)
        env = {k: v for k, v in os.environ.items() if k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy')}
        r = subprocess.run(['node', str(script), office.base, KEY], capture_output=True, text=True, timeout=280, env=env, cwd=str(tmp))
        line = next((x for x in r.stdout.splitlines() if x.startswith('RESULT ')), '')
        if not line:
            check('the browser run reported back', False, (r.stdout + r.stderr)[-900:])
            return
        for c in json.loads(line[7:]):
            check(c['name'], c['ok'], c['detail'])
    finally:
        office.stop()
        for s in (lm, ol, paid):
            s.stop()
        shutil.rmtree(str(tmp), ignore_errors=True)


if __name__ == '__main__':
    main()
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    sys.exit(1 if FAILS else 0)
