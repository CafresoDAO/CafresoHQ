#!/usr/bin/env python3
"""Wallets and Online, clicked through in the preview in a real browser.

Serves this folder, opens /cos.html?demo in Chromium (Playwright) and presses
what a person would press.

What must hold:
  · Wallets shows a card for Mara, Otto, Vera and Kai, with what each holds and its limits
  · a payment asks for a yes first; inside the limit it is paid and counted, over it it waits with the owner's step
  · changing a limit shows the owner's step and changes nothing
  · Freeze freezes; a coworker with no account gets one, and then waits for the owner
  · Online lists Otto's four apps, warns about the one running low on cycles, and puts one online after a yes
  · both fit a phone 360 wide, and nothing throws
"""
import functools
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


JS = r"""
const { chromium } = require('playwright');
const base = process.argv[2];
(async () => {
  const out = { errors: [] };
  const b = await chromium.launch();
  const open = async (app, w, h) => {
    const ctx = await b.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
    const p = await ctx.newPage();
    p.on('pageerror', e => out.errors.push(String(e.message)));
    await p.goto(base + '/cos.html?demo#' + app);
    await p.waitForSelector(app === 'wallets' ? '.wallets-grid' : '.online-grid');
    return p;
  };
  const card = (p, cls, name) => p.locator(cls).filter({ has: p.locator(`text="${name}"`) }).first();

  // Wallets
  let p = await open('wallets', 1440, 900);
  out.names = await p.locator('.wallets-name').allTextContents();
  out.otto = await card(p, '.wallets-card', 'Otto').innerText();
  const mara = card(p, '.wallets-card', 'Mara');
  const pay = async (amount) => {
    await mara.getByRole('button', { name: 'Pay…' }).click();
    await p.getByRole('dialog').getByLabel('Amount').fill(amount);
    await p.getByRole('dialog').getByRole('button', { name: 'Ask to pay' }).click();
    await mara.getByText('Needs your yes').waitFor();
  };
  await pay('4');
  out.asked = await mara.innerText();
  await mara.getByRole('button', { name: 'Yes, pay' }).click();
  await mara.getByText('4 of 30 ckUSDC spent').waitFor();
  out.paid = await mara.innerText();
  await pay('20');
  await mara.getByRole('button', { name: 'Yes, pay' }).click();
  await mara.getByText('Waits for you').waitFor();
  out.waiting = await mara.innerText();
  await mara.getByRole('button', { name: 'How to let it through' }).click();
  out.approve = await p.getByRole('dialog').innerText();
  await p.getByRole('dialog').getByRole('button', { name: 'Done' }).click();
  await pay('1');
  await mara.getByRole('button', { name: 'No', exact: true }).click();
  await mara.getByText('Refused').waitFor();
  out.refused = await mara.innerText();

  await mara.getByRole('button', { name: 'Change a limit…' }).click();
  await p.getByRole('dialog').getByLabel('Most in one payment').fill('15');
  await p.getByRole('dialog').getByLabel('Most in one day').fill('45');
  await p.getByRole('dialog').getByRole('button', { name: 'Show me the step' }).click();
  await p.getByRole('dialog').locator('.wallets-cmd').waitFor();
  out.limit = await p.getByRole('dialog').innerText();
  await p.getByRole('dialog').getByRole('button', { name: 'Done' }).click();
  out.after_limit = await mara.innerText();

  await mara.getByRole('button', { name: 'Freeze' }).click();
  await p.getByRole('dialog').getByRole('button', { name: /Freeze Mara/ }).click();
  await mara.getByText('Frozen', { exact: true }).waitFor();
  out.frozen = await mara.innerText();

  const vera = card(p, '.wallets-card', 'Vera');
  await vera.getByRole('button', { name: /Make Vera/ }).click();
  await vera.getByText('Waiting for you').waitFor();
  out.vera = await vera.innerText();

  await p.getByRole('button', { name: 'Who holds what' }).click();
  out.holds = await p.getByRole('dialog').innerText();
  out.wallets_text = await p.evaluate(() => {      // what is on screen, without the lines meant for a terminal
    const el = [...document.querySelectorAll('.c-page')].pop().cloneNode(true);
    el.querySelectorAll('.wallets-cmd code').forEach(c => c.remove());
    document.body.appendChild(el); const t = el.innerText; el.remove(); return t;
  });
  await p.context().close();

  // Online
  p = await open('online', 1440, 900);
  out.apps = await p.locator('.online-name').allTextContents();
  out.low = await card(p, '.online-card', 'Cycles calculator').innerText();
  out.banner = await p.locator('.c-page').last().locator('.c-banner').first().innerText();
  const uni = card(p, '.online-card', 'ckUNI tracker');
  await uni.getByRole('button', { name: 'Put online' }).click();
  await uni.getByRole('button', { name: 'Yes, put it online' }).waitFor();
  out.uni_asks = await uni.innerText();
  await uni.getByRole('button', { name: 'Yes, put it online' }).click();
  await uni.getByText('Going online', { exact: true }).waitFor();
  await uni.getByText('Online', { exact: true }).waitFor({ timeout: 15000 });
  out.uni_online = await uni.innerText();
  out.website = await card(p, '.online-card', 'Website').innerText();
  out.online_text = await p.locator('.c-page').last().innerText();
  await p.context().close();

  // a phone
  for (const app of ['wallets', 'online']) {
    p = await open(app, 360, 760);
    out[app + '_wide'] = await p.evaluate(() => { const el = [...document.querySelectorAll('.c-page')].pop(); return el.scrollWidth - el.clientWidth; });
    out[app + '_small'] = await p.evaluate(() => [...[...document.querySelectorAll('.c-page')].pop().querySelectorAll('button, a.c-btn')].filter(b => b.offsetParent && b.getBoundingClientRect().height < 43.5).map(b => b.innerText));
    await p.context().close();
  }
  await b.close();
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ crash: String(e && e.stack || e) })); process.exit(0); });
"""


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def translate_path(self, path):                 # the office serves the bundle from dist-ui beside the page
        full = http.server.SimpleHTTPRequestHandler.translate_path(self, path)
        if not os.path.exists(full):
            built = os.path.join(ROOT, 'dist-ui', os.path.relpath(full, ROOT))
            if os.path.exists(built):
                return built
        return full


def main():
    if not os.path.isfile(os.path.join(ROOT, 'dist-ui', 'cos-shell.js')):
        print('  FAIL the bundle is not built: run npm run build')
        return 1
    node = shutil.which('node')
    if not node:
        print('  FAIL node is not on this computer')
        return 1
    if subprocess.run([node, '-e', 'require("playwright")'], capture_output=True).returncode:
        print('  skip  Playwright is not on this machine')
        return 0
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        js = os.path.join(tmp, 'click.js')
        with open(js, 'w') as f:
            f.write(JS)
        env = dict(os.environ)
        if not env.get('NODE_PATH'):
            env['NODE_PATH'] = os.pathsep.join([os.path.join(ROOT, 'node_modules'), '/opt/node22/lib/node_modules', '/usr/lib/node_modules', '/usr/local/lib/node_modules'])
        p = subprocess.run([node, js, 'http://127.0.0.1:%d' % srv.server_address[1]], capture_output=True, text=True, timeout=240, env=env)
    srv.shutdown()
    try:
        o = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print('  FAIL the browser did not run: %s' % (p.stderr or p.stdout)[-800:])
        return 1
    if 'crash' in o:
        print('  FAIL the click-through stopped: %s' % o['crash'][:1500])
        return 1

    check('a card for each of Otto, Mara, Vera and Kai', sorted(o['names']) == ['Kai', 'Mara', 'Otto', 'Vera'])
    check('Otto\'s card shows what he holds, his limits as spent of the day, and where he may pay',
          all(t in o['otto'] for t in ('12.4', 'ICP', '1.5 of 5 ICP spent', 'up to 2 a payment', 'Cycles fund', 'MAY HOLD', 'HISTORY')))
    check('a payment asks for a yes before anything else', 'Needs your yes' in o['asked'] and 'Pay 4 ckUSDC to Picture library' in o['asked'] and '0 of 30 ckUSDC spent' in o['asked'])
    check('after the yes it is paid, counted against the day, and taken from what Mara holds', '4 of 30 ckUSDC spent' in o['paid'] and '36' in o['paid'] and '4 ckUSDC to Picture library' in o['paid'])
    check('over the limit it waits for the owner even after a yes, and nothing is counted', 'Waits for you' in o['waiting'] and '4 of 30 ckUSDC spent' in o['waiting'])
    check('with the exact step for the owner', 'approve' in o['approve'] and 'icp canister call' in o['approve'] and 'only you can decide' in o['approve'])
    check('a no leaves everything as it was', 'Refused' in o['refused'] and '4 of 30 ckUSDC spent' in o['refused'])
    check('changing a limit says the owner signs it, and gives the step', 'only its owner can change them' in o['limit'] and 'set_limits' in o['limit'])
    check('and changes nothing here', 'up to 10 a payment' in o['after_limit'])
    check('Freeze freezes, and says only you can unfreeze', 'Frozen' in o['frozen'] and 'How to unfreeze' in o['frozen'])
    check('a coworker with no account gets one, then waits for the owner to add it', 'Waiting for you' in o['vera'] and 'add_coworker' in o['vera'])
    check('who holds what is spelled out', all(t in o['holds'] for t in ('YOU', 'THE INTERNET COMPUTER', 'THIS OFFICE', 'A COWORKER', 'never typed here')))
    check('Online lists Otto\'s four apps', all(n in o['apps'] for n in ('ckBAT Pulse', 'Cycles calculator', 'Agent board', 'ckUNI tracker')))
    check('the one running low on cycles says so, on its card and at the top', 'about 9 days' in o['low'] and 'Cycles calculator is running low' in o['banner'])
    check('putting an app online asks for a yes first', 'Needs your yes' in o['uni_asks'] and 'Put ckUNI tracker online?' in o['uni_asks'])
    check('after the yes it goes online and shows its address', 'icp0.io' in o['uni_online'] and 'Open it' in o['uni_online'])
    check('an app still in a room is not put online from there', 'Keep the room' in o['website'] and 'Put online' not in o['website'] and 'Open the room' in o['website'])
    words = (o['wallets_text'] + o['online_text']).replace('Agent board', '').lower()
    bad = [w for w in ('agent', ' bot', 'sandbox', 'container', 'canister', 'principal', 'localhost', 'traceback', 'undefined', 'nan ') if w in words]
    if bad:
        print('       found:', bad)
    check('plain words: coworkers, rooms, no jargon', not any(w in words for w in ('agent', ' bot', 'sandbox', 'container', 'canister id', 'principal', 'localhost', 'traceback', 'undefined', 'nan ')))
    check('both fit a phone 360 wide', o['wallets_wide'] <= 1 and o['online_wide'] <= 1)
    check('every button on a phone is big enough for a thumb', not o['wallets_small'] and not o['online_small'])
    if o['wallets_small'] or o['online_small']:
        print('       too small:', o['wallets_small'], o['online_small'])
    check('nothing threw in the page', not o['errors'])
    if o['errors']:
        print('       ', o['errors'][:3])
    return 0


if __name__ == '__main__':
    code = main()
    print('%d FAILED' % len(FAILS) if FAILS or code else 'all passed') if not code else print('1 FAILED')
    sys.exit(1 if FAILS or code else 0)
