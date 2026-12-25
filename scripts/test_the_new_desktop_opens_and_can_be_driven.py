#!/usr/bin/env python3
"""The new desktop (/os), driven in a real Chromium against a real office.

Starts serve.py from this folder on a spare port with an empty state folder,
then walks three pages with Playwright:

  the real office at /os
    · it opens with nothing in the console, and a new office says what to do first
    · apps open as windows; a window drags, resizes, snaps to an edge, fills the
      desk, goes away to the dock and comes back, and is where it was after a reload
    · Tile puts the open windows side by side with none on top of another
    · Ctrl+` goes to the window behind, Ctrl+K finds an app and opens it, Esc
      closes whatever is on top
    · the old office opens inside a window
  the same real office, whose runtime and trust pieces answer for real; this test
  only adds one job, two coworkers and a card to what they say, and answers the
  sending of a job itself (an office with no AI has nobody to take one)
    · the dock and the top bar show who is working
    · typing a job in the command bar shows the coworker and "in its own room"
      before anything is sent, and Enter sends what was chosen
    · Home says to connect an AI while none can take a job, and offers a
      first job as soon as one can
  the clickable preview at /cos.html?demo
    · a door card answered Yes disappears, everywhere at once
    · notifications are offered only after the first card, and asked of the
      browser only when the person presses Tell me (the browser's own pop-up
      cannot be seen from a test, so a recorder stands in for it)
    · the command bar turns the lights down, and the page really is dark
    · at phone width there is a tab bar of five apps and More, one app at a
      time, and every tab is big enough for a thumb

Needs node with Playwright and a Chromium. Skips (exit 0) without them; it
installs nothing.

Run: python3 scripts/test_the_new_desktop_opens_and_can_be_driven.py
"""
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + (('  : ' + str(detail)[:300]) if not cond and detail != '' else ''))
    if not cond:
        FAILS.append(name)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


WALK = r'''
const { chromium } = require('playwright');
const base = process.argv[1];
const out = { real: {}, work: {}, demo: {}, phone: {} };
const box = async (p, id) => p.locator('.sh-win[data-win=' + id + ']').boundingBox();
const watch = (p, into) => {
  p.on('console', m => { if (m.type() === 'error') into.push(m.text()); });
  p.on('pageerror', e => into.push('page: ' + e.message));
};
/* The browser's own notifications cannot be seen from a test, so the page gets
   a recorder in their place: what was asked for, and what would have popped up. */
const recorder = (permission, hidden) => `
  window.__asked = 0; window.__raised = [];
  window.Notification = class { constructor(title, o) { window.__raised.push([title, o && o.body]); } close() {}
    static get permission() { return window.__perm; } static requestPermission() { window.__asked++; window.__perm = 'granted'; return Promise.resolve('granted'); } };
  window.__perm = '${permission}';
  if (${hidden}) Object.defineProperty(document, 'hidden', { get: () => true });`;
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});

  /* ---- Home, by what the office says about its AIs ---- */
  {
    out.ais = {};
    const ai = (state, why) => ({ id: 'x', label: 'Some AI', name: 'Some AI', found: true, use: true, state, why: why || '', cost: {} });
    for (const [name, brains] of Object.entries({ none: [], signedOut: [ai('setup', 'You are not signed in to Some AI.')], chatOnly: [ai('limited')],
      ready: [ai('setup', 'Not signed in.'), ai('ready')], looking: [ai('checking')], resting: [ai('down')] })) {
      const p = await b.newPage();
      p.setDefaultTimeout(15000);
      await p.route('**/cos/brains', x => x.fulfill({ json: { brains } }));
      const heard = p.waitForResponse('**/cos/brains');
      await p.goto(base + '/os');
      await p.waitForSelector('.home-first');
      await heard;
      await p.waitForTimeout(400);
      out.ais[name] = await p.locator('.home-first').innerText();
      await p.close();
    }
  }

  /* ---- the real office ---- */
  {
    const r = out.real, errors = [];
    const c = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    const p = await c.newPage();
    p.setDefaultTimeout(15000);
    watch(p, errors);
    await p.addInitScript(recorder('default', false));
    await p.goto(base + '/os');
    await p.waitForSelector('.sh-dock');
    await p.waitForSelector('.home-ask textarea');
    await p.waitForTimeout(800);
    r.title = await p.title();
    r.preview = await p.locator('.sh-top :text("Preview")').count();
    r.firstStep = await p.locator('.home-first').count();
    r.how = await p.locator('.home-how li').allInnerTexts();
    r.calm = await p.locator('.home-calm').first().innerText();
    r.dockApps = await p.locator('.sh-dock [data-app]').count();
    r.offer = await p.locator('.home :text("Want to be told")').count();
    r.asked = await p.evaluate(() => window.__asked);

    await p.click('.sh-dock [data-app=build]');
    await p.click('.sh-dock [data-app=work]');
    await p.waitForTimeout(400);
    r.windows = await p.locator('.sh-win:visible').count();
    r.front = await p.locator('.sh-win.front').getAttribute('data-win');
    r.address = new URL(p.url()).hash;

    const a = await box(p, 'work');
    await p.mouse.move(a.x + 200, a.y + 18); await p.mouse.down();
    await p.mouse.move(a.x + 320, a.y + 78, { steps: 6 }); await p.mouse.up();
    await p.waitForTimeout(350);
    const moved = await box(p, 'work');
    r.dragged = [Math.round(moved.x - a.x), Math.round(moved.y - a.y), Math.round(moved.width - a.width)];

    /* Work is a tall window now, and after that drag its bottom edge is under the dock,
       so it is resized from the corner that is still on the desk: the top left one. */
    await p.mouse.move(moved.x + 6, moved.y + 6); await p.mouse.down();
    await p.mouse.move(moved.x + 106, moved.y + 66, { steps: 6 }); await p.mouse.up();
    await p.waitForTimeout(350);
    const sized = await box(p, 'work');
    r.resized = [Math.round(sized.width - moved.width), Math.round(sized.height - moved.height), Math.round(sized.x - moved.x), Math.round(sized.y - moved.y)];

    await p.reload();
    await p.waitForSelector('.sh-win[data-win=work]');
    await p.waitForTimeout(500);
    const back = await box(p, 'work');
    r.remembered = Math.abs(back.x - sized.x) < 2 && Math.abs(back.y - sized.y) < 2 && Math.abs(back.width - sized.width) < 2 && Math.abs(back.height - sized.height) < 2;
    r.reopened = await p.locator('.sh-win:visible').count();

    await p.mouse.move(back.x + 200, back.y + 18); await p.mouse.down();
    await p.mouse.move(300, back.y + 60, { steps: 4 }); await p.mouse.move(4, 400, { steps: 6 });
    r.ghost = await p.locator('.sh-ghost').count();
    await p.mouse.up();
    await p.waitForTimeout(450);
    const snapped = await box(p, 'work');
    const desk = await p.locator('.sh-desk').boundingBox();
    r.snapped = snapped.x < 12 && Math.abs(snapped.width - desk.width / 2) < 16 && snapped.height > desk.height - 24;

    await p.dblclick('.sh-win[data-win=work] [data-tab=work]');
    await p.waitForTimeout(450);
    const full = await box(p, 'work');
    r.filled = Math.abs(full.width - desk.width) < 2 && Math.abs(full.height - desk.height) < 2;
    await p.dblclick('.sh-win[data-win=work] [data-tab=work]');

    await p.click('.sh-dock [data-app=settings]');
    await p.click('.sh-top [aria-label^="Tile"]');
    await p.waitForTimeout(500);
    const tiles = [];
    for (const id of ['work', 'build', 'brains']) tiles.push(await box(p, id));
    const over = (m, n) => m.x < n.x + n.width - 1 && n.x < m.x + m.width - 1 && m.y < n.y + n.height - 1 && n.y < m.y + m.height - 1;
    r.tiled = !over(tiles[0], tiles[1]) && !over(tiles[0], tiles[2]) && !over(tiles[1], tiles[2]);
    r.tiledArea = Math.round(100 * tiles.reduce((s, t) => s + t.width * t.height, 0) / (desk.width * desk.height));

    await p.click('.sh-win[data-win=brains] [aria-label^="Put"]');
    await p.waitForTimeout(200);
    r.away = await p.locator('.sh-win[data-win=brains]').isHidden() && await p.locator('.sh-dock [data-app=settings].away').count() === 1;
    await p.click('.sh-dock [data-app=settings]');
    await p.waitForTimeout(200);
    r.cameBack = await p.locator('.sh-win.front').getAttribute('data-win') === 'brains';

    await p.keyboard.down('Control'); await p.keyboard.press('Backquote');
    r.switcher = await p.locator('.sh-switch').count();
    await p.keyboard.up('Control');
    await p.waitForTimeout(200);
    r.switched = await p.locator('.sh-win.front').getAttribute('data-win');

    /* A place holds several pages, and its window turns to the one that is picked. */
    await p.click('.sh-dock [data-app=work]');
    if (await p.locator('.sh-win.front').getAttribute('data-win') !== 'work') await p.click('.sh-dock [data-app=work]');
    r.tabs = await p.locator('.sh-win.front .sh-place [role=tab]').allInnerTexts();
    const before = await p.locator('.sh-win:visible').count();
    await p.click('.sh-win.front .sh-place [data-tab=rooms]');
    await p.waitForTimeout(300);
    r.turned = await p.locator('.sh-win.front').getAttribute('data-win') === 'rooms' && await p.locator('.sh-win:visible').count() === before
      && new URL(p.url()).hash === '#rooms' && await p.locator('.sh-dock [data-app=work].on').count() === 1;

    await p.keyboard.press('Control+k');
    await p.waitForSelector('.sh-bar input');
    await p.keyboard.type('libr');
    r.found = await p.locator('.sh-bar [role=option][aria-selected=true]').innerText();
    await p.keyboard.press('Enter');
    await p.waitForTimeout(300);
    r.ran = await p.locator('.sh-win.front').getAttribute('data-win');
    r.barShut = await p.locator('.sh-bar').count() === 0;

    await p.click('.sh-bell');
    r.tray = await p.locator('.sh-tray').innerText();
    await p.keyboard.press('Escape');
    r.escaped = await p.locator('.sh-tray').count() === 0;

    await p.click('.sh-win.front [aria-label^="Close"]');
    r.closed = await p.locator('.sh-win[data-win=library]').count() === 0;
    await p.click('.sh-brand');
    await p.waitForTimeout(200);
    r.desk = await p.locator('.sh-win:visible').count() === 0 && new URL(p.url()).hash === '#home';
    r.errors = errors.slice();

    await p.click('.home-link:has-text("Hire a coworker")');
    await p.click('.work-role:has-text("Reviewer")');
    await p.locator('.c-sheet').getByLabel('Name').fill('Nora');
    await p.locator('.c-sheet').getByRole('button', { name: 'Hire', exact: true }).click();
    await p.locator('.work-name', { hasText: 'Nora' }).waitFor();
    r.hired = await p.locator('.work-who', { hasText: 'Nora' }).innerText();

    await p.keyboard.press('Control+k');
    await p.keyboard.type('office as it was');
    await p.keyboard.press('Enter');
    const frame = p.frameLocator('.sh-win[data-win=classic] iframe');
    await frame.locator('#root').waitFor({ state: 'attached' });
    r.oldOffice = await p.locator('.sh-win[data-win=classic] iframe').getAttribute('src');
    const door = async () => { const q = await c.newPage(); await q.goto(base + '/'); const at = new URL(q.url()).pathname; await q.close(); return at; };
    r.doorNew = await door();
    const saved = () => p.waitForResponse(x => x.url().endsWith('/cos/front') && x.request().method() === 'POST');
    let done = saved(); await p.getByLabel('Open this one first').click(); await done;
    r.doorOld = await door();
    await p.waitForTimeout(500);
    done = saved(); await p.getByLabel('Open this one first').click(); await done;
    r.doorBack = await door();
    await c.close();
  }

  /* ---- the real office, with a job, two coworkers and a card put into what it answers ---- */
  {
    const w = out.work, errors = [], sent = [];
    const c = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    const p = await c.newPage();
    p.setDefaultTimeout(15000);
    watch(p, errors);
    await p.addInitScript(recorder('granted', true));
    const job = { id: 'job_1', title: 'New pricing page', coworker: 'Mara', brain: 'Claude Code', state: 'working', room: 'room_aaaaaaaaaaaa', started: Date.now() / 1000 - 300, ended: 0, cost: { amount: 0.4, currency: 'USD' }, steps: 12, needs: '' };
    /* The office's own runtime and trust pieces answer. An office with no AI has nobody working,
       so this test puts one job, two coworkers and what was spent into their real answers. */
    const limits = { day: { amount: 5, currency: 'USD' }, job: { amount: 2, currency: 'USD' }, spent_today: { amount: 0.4, currency: 'USD' } };
    await p.route('**/cos/trust', async route => {
      const j = await (await route.fetch()).json();
      await route.fulfill({ json: { ...j, limits: { ...j.limits, ...limits } } });
    });
    /* one card arrives while the person watches: the office's own event and door shapes */
    const door = { id: 'door_abc', kind: 'keep', title: 'Keep 3 changed files in Website', detail: 'index.html and two pictures', coworker: 'Mara', job: 'job_1', room: 'room_aaaaaaaaaaaa', amount: null, currency: '', target: '~/Projects/Website', at: Date.now() / 1000, approval: 'ce_77' };
    let streams = 0, answered = null;
    await p.route(/\/cos\/events(\?.*)?$/, route => {
      const at = Date.now(), first = ++streams === 1;
      const ev = { id: String(at).padStart(16, '0') + '-000001', at, kind: 'door.asked', text: 'Waiting for your yes: ' + door.title, coworker: 'Mara', job: 'job_1', room: door.room, data: { door: door.id, door_kind: 'keep', approval: door.approval } };
      return route.fulfill({ status: 200, contentType: 'text/event-stream', body: first ? 'id: ' + ev.id + '\ndata: ' + JSON.stringify(ev) + '\n\n' : ': still here\n\n' });
    });
    await p.route('**/cos/doors', route => route.fulfill({ json: { ok: true, waiting: streams && !answered ? [door] : [], kinds: [] } }));
    await p.route('**/approvals/external/decide', route => { answered = route.request().postDataJSON(); return route.fulfill({ json: { ok: true } }); });
    await p.route('**/cos/work', async route => {
      const j = await (await route.fetch()).json();
      w.realWork = Array.isArray(j.jobs) && Array.isArray(j.coworkers) && !!j.limits;
      await route.fulfill({ json: { ...j, jobs: [job],
        coworkers: [{ name: 'Mara', role: 'Web builder', state: 'working', job: 'job_1', brain: 'Claude Code' }, { name: 'Kai', role: 'Tests and reviews', state: '', job: '', brain: 'Codex' }],
        limits: { ...j.limits, at_once: 3, day: limits.day, spent_today: limits.spent_today } } });
    });
    /* sending stays answered here: this office has no AI, so no real coworker could take the job */
    await p.route('**/cos/work/jobs', route => { sent.push(route.request().postDataJSON()); return route.fulfill({ json: { ok: true, job: { ...job, id: 'job_2', title: 'Weekly note', coworker: 'Kai', state: 'waiting' } } }); });
    await p.goto(base + '/os');
    await p.waitForSelector('.sh-crew-one');
    await p.waitForSelector('.sh-toast.asks');
    w.doorNote = await p.locator('.sh-toast.asks').innerText();
    w.doorNotes = await p.locator('.sh-toast.asks').count();
    w.raised = await p.evaluate(() => window.__raised);
    w.crewAsks = await p.locator('.sh-crew-one').evaluateAll(els => els.map(e => e.getAttribute('aria-label')));
    await p.click('.sh-toast.asks .sh-toast-body');
    await p.waitForSelector('.sh-tray .sh-door');
    w.needs = await p.locator('.sh-status').innerText();
    await p.click('.sh-tray .sh-door button:has-text("Yes")');
    await p.waitForFunction(() => !document.querySelector('.sh-tray .sh-door'));
    w.answered = answered;
    await p.keyboard.press('Escape');
    await p.waitForFunction(() => !document.querySelector('.sh-toast'), null, { timeout: 12000 });
    w.crew = await p.locator('.sh-crew-one').evaluateAll(els => els.map(e => e.getAttribute('aria-label')));
    w.status = await p.locator('.sh-status').innerText();
    w.people = await p.locator('.home-person').allInnerTexts();
    await p.keyboard.press('Control+k');
    await p.keyboard.type('Write the weekly note from what changed');
    w.askFirst = await p.locator('.sh-bar [role=option][aria-selected=true]').innerText();
    await p.keyboard.press('Enter');
    await p.waitForSelector('.sh-bar.give');
    w.nothingSentYet = sent.length === 0;
    w.give = await p.locator('.sh-bar.give').innerText();
    await p.keyboard.press('Alt+ArrowRight'); await p.keyboard.press('Alt+ArrowRight');
    w.button = await p.locator('.sh-bar.give button[type=submit]').innerText();
    await p.keyboard.press('Enter');
    await p.waitForSelector('.sh-toast');
    w.sent = sent;
    w.toast = await p.locator('.sh-toast').first().innerText();
    w.barShut = await p.locator('.sh-bar').count() === 0;
    await p.keyboard.press('Control+k');
    w.recent = await p.locator('.sh-bar [role=listbox]').innerText();
    await p.keyboard.press('Escape');
    /* many notes at once never stack up the screen */
    await p.fill('.home-ask textarea', 'One');
    for (let i = 0; i < 6; i++) { await p.fill('.home-ask textarea', 'Job number ' + i); await p.keyboard.press('Enter'); await p.waitForTimeout(250); }
    await p.waitForTimeout(300);
    w.toasts = await p.locator('.sh-toast').count();
    w.more = await p.locator('.sh-toast-more').count();
    w.errors = errors;
    await c.close();
  }

  /* ---- the preview ---- */
  {
    const d = out.demo, errors = [];
    const c = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, colorScheme: 'light' });
    const p = await c.newPage();
    p.setDefaultTimeout(15000);
    watch(p, errors);
    const asked = [];
    p.on('request', q => { const u = new URL(q.url()); if (u.pathname.startsWith('/cos/') || u.pathname.startsWith('/approvals')) asked.push(u.pathname); });
    await p.addInitScript(recorder('default', false));
    await p.goto(base + '/cos.html?demo');
    await p.waitForSelector('.home .sh-door');
    await p.waitForTimeout(600);
    d.offer = await p.locator('.home :text("Want to be told")').count();
    d.askedBefore = await p.evaluate(() => window.__asked);
    await p.click('.home button:has-text("Tell me")');
    await p.waitForFunction(() => !document.querySelector('.home .c-banner.info'));
    d.askedAfter = await p.evaluate(() => window.__asked);
    d.preview = await p.locator('.sh-top :text("Preview")').count();
    d.doors = await p.locator('.home .sh-door').count();
    d.bell = await p.locator('.sh-bell b').innerText();
    d.title = await p.title();
    const first = await p.locator('.home .sh-door .sh-door-title').first().innerText();
    await p.locator('.home .sh-door').first().locator('button:has-text("Yes")').click();
    await p.waitForFunction(n => document.querySelectorAll('.home .sh-door').length === n - 1, d.doors);
    d.doorsAfter = await p.locator('.home .sh-door').count();
    d.goneFromHome = !(await p.locator('.home .sh-door .sh-door-title').allInnerTexts()).includes(first);
    d.bellAfter = await p.locator('.sh-bell b').count() ? await p.locator('.sh-bell b').innerText() : '0';
    await p.click('.sh-bell');
    d.trayDoors = await p.locator('.sh-tray .sh-door').count();
    d.said = (await p.locator('.sh-tray').innerText()).includes('You said yes: ' + first);
    await p.keyboard.press('Escape');

    d.themeBefore = await p.evaluate(() => document.documentElement.dataset.theme);
    await p.keyboard.press('Control+k');
    await p.keyboard.type('lights down');
    d.found = await p.locator('.sh-bar [role=option][aria-selected=true]').innerText();
    await p.keyboard.press('Enter');
    await p.waitForTimeout(300);
    d.theme = await p.evaluate(() => document.documentElement.dataset.theme);
    d.paper = await p.evaluate(() => getComputedStyle(document.body).backgroundColor);
    d.ink = await p.evaluate(() => getComputedStyle(document.body).color);
    await p.reload();
    await p.waitForSelector('.sh-dock');
    d.themeKept = await p.evaluate(() => document.documentElement.dataset.theme);
    await p.click('.sh-theme'); await p.click('.sh-theme');
    d.themeButton = await p.evaluate(() => document.documentElement.dataset.theme);

    await p.click('.sh-app.launch');
    await p.keyboard.type('wall');
    await p.keyboard.press('Enter');
    await p.waitForTimeout(300);
    d.launched = await p.locator('.sh-win.front').getAttribute('data-win');
    d.leftThePage = asked;
    d.errors = errors;
    await c.close();
  }

  /* ---- the preview on a phone ---- */
  {
    const f = out.phone, errors = [];
    const c = await b.newContext({ viewport: { width: 360, height: 740 }, deviceScaleFactor: 1, hasTouch: true, isMobile: true });
    const p = await c.newPage();
    p.setDefaultTimeout(15000);
    watch(p, errors);
    await p.goto(base + '/cos.html?demo');
    await p.waitForSelector('.sh-tabs');
    await p.waitForTimeout(500);
    f.dock = await p.locator('.sh-dock').count();
    f.tabs = await p.locator('.sh-tabs button').allInnerTexts();
    f.sizes = await p.locator('.sh-tabs button').evaluateAll(els => els.map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }));
    f.sideways = await p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    await p.locator('.sh-tabs [data-app=work]').tap();
    await p.waitForTimeout(300);
    f.oneApp = await p.locator('.sh-win:visible').count();
    f.homeHidden = await p.locator('.sh-home').isHidden();
    const w = await p.locator('.sh-win:visible').boundingBox();
    f.fills = w.x === 0 && w.width === 360;
    f.noBar = await p.locator('.sh-win-bar').count();
    await p.locator('.sh-tabs button:last-child').tap();
    await p.waitForSelector('.sh-more');
    f.more = await p.locator('.sh-more [data-app]').count();
    await p.locator('.sh-more [data-app]').first().tap();
    await p.waitForTimeout(300);
    f.moreShut = await p.locator('.sh-more').count() === 0;
    f.moreOn = await p.locator('.sh-tabs button:last-child.on').count();
    await p.locator('.sh-tabs [data-app=home]').tap();
    await p.waitForTimeout(200);
    f.homeAgain = await p.locator('.home-ask').isVisible();
    f.yes = await p.locator('.home .sh-door button:has-text("Yes")').first().evaluate(e => Math.round(e.getBoundingClientRect().height));
    f.errors = errors;
    await c.close();
  }
  await b.close();
})().catch(e => { out.broke = String(e && e.stack || e).slice(0, 900); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
'''


def main():
    print('the new desktop opens and can be driven')
    node = shutil.which('node')
    probe = subprocess.run([node, '-e', "const {chromium}=require('playwright');"
                            "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                           capture_output=True, cwd=str(ROOT)) if node else None
    if probe is None or probe.returncode:
        print('SKIP: no Playwright browser on this machine')
        return 0
    if not (ROOT / 'dist-ui' / 'cos-shell.js').exists() or \
            max(f.stat().st_mtime for f in (ROOT / 'cos_ui').rglob('*') if f.is_file()) > (ROOT / 'dist-ui' / 'cos-shell.js').stat().st_mtime:
        built = subprocess.run(['npm', 'run', 'build'], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        check('the desktop builds', built.returncode == 0, (built.stderr or built.stdout)[-400:])
        if built.returncode:
            return 1

    tmp = pathlib.Path(tempfile.mkdtemp(prefix='cos-desktop-')).resolve()
    home, state = tmp / 'home', tmp / 'state'
    home.mkdir()
    state.mkdir()
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy', k)}
    env.update(PORT=str(port), HOME=str(home), HERMES_HOME=str(home / '.hermes'), CAFRESOHQ_HQ_STATE_DIR=str(state),
               CAFRESOHQ_CLAUDE_BIN=str(tmp / 'none'))
    log = open(str(tmp / 'log'), 'w')
    srv = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=log, stderr=log)
    base = 'http://127.0.0.1:%d' % port
    about, got = {}, {}
    try:
        for _ in range(150):
            try:
                about = json.loads(urllib.request.urlopen(base + '/cos/about', timeout=2).read().decode())
                break
            except (OSError, ValueError):
                time.sleep(0.2)
        check('a real office starts and its OS answers', bool(about.get('ok')), about)
        if about.get('ok'):
            r = subprocess.run([node, '-e', WALK, base], capture_output=True, text=True, timeout=240, cwd=str(ROOT))
            line = [x for x in r.stdout.splitlines() if x.startswith('OUT')]
            got = json.loads(line[0][3:]) if line else {'broke': (r.stderr or r.stdout)[-900:]}
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        log.close()
        shutil.rmtree(str(tmp), ignore_errors=True)
    if not about.get('ok'):
        return 1
    check('the walk finishes', not got.get('broke'), got.get('broke'))
    r, w, d, f = got.get('real', {}), got.get('work', {}), got.get('demo', {}), got.get('phone', {})

    print(' the real office')
    check('it opens with nothing in the console', r.get('errors') == [], r.get('errors'))
    check('it is called CafresoHQ and is not marked as a preview', r.get('title') == 'CafresoHQ' and r.get('preview') == 0, (r.get('title'), r.get('preview')))
    ais = got.get('ais', {})
    for name in ('none', 'signedOut', 'chatOnly'):
        check('Home says to connect an AI first: ' + name, 'Connect an AI' in ais.get(name, ''), ais.get(name))
    check('and says what is missing', 'You are not signed in to Some AI.' in ais.get('signedOut', ''), ais.get('signedOut'))
    for name in ('ready', 'looking', 'resting'):
        check('Home offers a first job: ' + name, 'Try a small job' in ais.get(name, ''), ais.get(name))
    check('a new office gets one first step', r.get('firstStep') == 1, r.get('firstStep'))
    how = ' '.join(r.get('how') or [])
    check('rooms and doors are explained in three short steps', len(r.get('how') or []) == 3 and 'room' in how and 'door' in how and 'your yes' in how, r.get('how'))
    check('with nothing waiting, Home says so calmly', 'Nothing is waiting' in (r.get('calm') or ''), r.get('calm'))
    check('with no card yet, nobody is asked about notifications', r.get('offer') == 0 and r.get('asked') == 0, (r.get('offer'), r.get('asked')))
    check('the dock holds five places, not every app', r.get('dockApps') == 5, r.get('dockApps'))
    check('a place shows its pages as tabs, and turns to one in the same window', len(r.get('tabs') or []) >= 2 and r.get('turned'), (r.get('tabs'), r.get('turned')))
    check('apps open as windows, the newest in front', r.get('windows') == 2 and r.get('front') == 'work' and r.get('address') == '#work', (r.get('windows'), r.get('front'), r.get('address')))
    check('a window drags by its title bar and keeps its size', r.get('dragged') == [120, 60, 0], r.get('dragged'))
    check('a window resizes from its corner', r.get('resized') == [-100, -60, 100, 60], r.get('resized'))
    check('after a reload the windows are back where they were', r.get('remembered') and r.get('reopened') == 2, (r.get('remembered'), r.get('reopened')))
    check('pushed against the left edge, a window shows where it will land and takes that half', r.get('ghost') == 1 and r.get('snapped'), (r.get('ghost'), r.get('snapped')))
    check('a double-click on the title bar fills the desk', r.get('filled'))
    check('Tile puts three windows side by side, none over another, using the whole desk', r.get('tiled') and (r.get('tiledArea') or 0) > 90, (r.get('tiled'), r.get('tiledArea')))
    check('a window goes away to the dock and comes back from it', r.get('away') and r.get('cameBack'), (r.get('away'), r.get('cameBack')))
    check('Ctrl+` shows the windows and goes to the one behind', r.get('switcher') == 1 and r.get('switched') in ('work', 'build'), (r.get('switcher'), r.get('switched')))
    check('the command bar finds an app from a few letters and opens it', 'Open Library' in (r.get('found') or '') and r.get('ran') == 'library' and r.get('barShut'), (r.get('found'), r.get('ran')))
    check('notifications say nothing is waiting, and Esc closes them', 'Nothing is waiting for your yes' in (r.get('tray') or '') and r.get('escaped'), r.get('tray'))
    check('a window closes, and the brand shows the desk', r.get('closed') and r.get('desk'), (r.get('closed'), r.get('desk')))
    check('someone is hired from Home, with a role', 'Reviewer' in (r.get('hired') or ''), r.get('hired'))
    check('the office opens on the new desktop, and one switch makes the old office open first and back', [r.get('doorNew'), r.get('doorOld'), r.get('doorBack')] == ['/os', '/', '/os'], [r.get('doorNew'), r.get('doorOld'), r.get('doorBack')])
    check('the old office opens inside a window', r.get('oldOffice') == '/hq.html', r.get('oldOffice'))

    print(' the real office, with a job, two coworkers and a card put into what it answers')
    check('nothing in the console', w.get('errors') == [], w.get('errors'))
    check('the office\'s own runtime answers the work route, in the shape the desktop reads', w.get('realWork') is True, w.get('realWork'))
    check('the dock shows who is working', any('Mara is working on New pricing page' in (x or '') for x in w.get('crew') or []), w.get('crew'))
    check('the top bar counts them and says what was spent today', '1 working' in (w.get('status') or '') and '$0.40 today' in (w.get('status') or ''), w.get('status'))
    check('a card that arrives while you watch raises one note that names who asks', w.get('doorNotes') == 1 and 'Mara needs your yes' in (w.get('doorNote') or '') and 'Keep 3 changed files' in (w.get('doorNote') or ''), w.get('doorNote'))
    check('with the page in the background and the person\'s leave, it is raised as a notification once', w.get('raised') == [['Mara needs your yes', 'Keep 3 changed files in Website']], w.get('raised'))
    check('the dock shows who is asking', any('Mara needs your yes: Keep 3 changed files' in (x or '') for x in w.get('crewAsks') or []), w.get('crewAsks'))
    check('the top bar says someone needs you', 'needs you' in (w.get('needs') or ''), w.get('needs'))
    check('Yes sends the person\'s own answer for exactly that card', w.get('answered') == {'id': 'ce_77', 'decision': 'allow'}, w.get('answered'))
    check('Home lists each coworker with what it is doing', len(w.get('people') or []) == 2 and 'New pricing page' in (w.get('people') or [''])[0], w.get('people'))
    check('a sentence typed in the bar is offered to a coworker first', 'Give to a coworker' in (w.get('askFirst') or ''), w.get('askFirst'))
    check('nothing is sent before the person sees who and where', w.get('nothingSentYet') and 'In its own room' in (w.get('give') or '') and 'Whoever is free' in (w.get('give') or '') and 'Mara' in (w.get('give') or ''), w.get('give'))
    check('the keyboard alone picks the coworker', 'Give it to Kai' in (w.get('button') or ''), w.get('button'))
    check('Enter sends exactly what was chosen', (w.get('sent') or [None])[0] == {'prompt': 'Write the weekly note from what changed', 'room': True, 'coworker': 'Kai'}, w.get('sent'))
    check('the person is told who has it, and the bar closes', 'Kai has it' in (w.get('toast') or '') and w.get('barShut'), w.get('toast'))
    check('the bar remembers what was asked', 'Write the weekly note from what changed' in (w.get('recent') or ''), w.get('recent'))
    check('six notes at once show as three and a line for the rest', w.get('toasts') == 3 and w.get('more') == 1, (w.get('toasts'), w.get('more')))

    print(' the preview')
    check('nothing in the console', d.get('errors') == [], d.get('errors'))
    check('it is marked Preview, and nothing leaves the page', d.get('preview') == 1 and d.get('leftThePage') == [], d.get('leftThePage'))
    check('door cards wait on Home, counted on the bell and in the tab title', (d.get('doors') or 0) >= 1 and d.get('bell') == str(d.get('doors')) and d.get('title') == '(%s) CafresoHQ' % d.get('doors'), (d.get('doors'), d.get('bell'), d.get('title')))
    check('after the first card the person is offered notifications, and the browser is asked only when they press Tell me', d.get('offer') == 1 and d.get('askedBefore') == 0 and d.get('askedAfter') == 1, (d.get('offer'), d.get('askedBefore'), d.get('askedAfter')))
    check('a door card answered Yes disappears', d.get('doorsAfter') == (d.get('doors') or 0) - 1 and d.get('goneFromHome'), (d.get('doors'), d.get('doorsAfter')))
    check('it is gone from the bell and the notification centre too, and the yes is written down', d.get('bellAfter') == str(d.get('doorsAfter')) and d.get('trayDoors') == d.get('doorsAfter') and d.get('said'), (d.get('bellAfter'), d.get('trayDoors'), d.get('said')))
    check('the command bar finds "lights down" and runs it', d.get('themeBefore') == 'light' and 'Turn the lights down' in (d.get('found') or '') and d.get('theme') == 'dark', (d.get('themeBefore'), d.get('found'), d.get('theme')))
    nums = [int(x) for x in re.findall(r'\d+', d.get('paper') or '')][:3]
    ink = [int(x) for x in re.findall(r'\d+', d.get('ink') or '')][:3]
    check('dark really is dark: dark paper, light ink', len(nums) == 3 and sum(nums) < 120 and sum(ink) > 600, (d.get('paper'), d.get('ink')))
    check('the lights stay down after a reload, and the top bar switch changes them', d.get('themeKept') == 'dark' and d.get('themeButton') == 'light', (d.get('themeKept'), d.get('themeButton')))
    check('the launcher finds an app by name', d.get('launched') == 'wallets', d.get('launched'))

    print(' the preview on a phone')
    check('nothing in the console', f.get('errors') == [], f.get('errors'))
    tabs = [t.split('\n')[-1].strip() for t in f.get('tabs') or []]
    check('a tab bar of four places and More replaces the dock', f.get('dock') == 0 and len(tabs) == 5 and tabs[0] == 'Home' and tabs[-1] == 'More', tabs)
    check('every tab is big enough for a thumb', bool(f.get('sizes')) and all(s[0] >= 44 and s[1] >= 44 for s in f.get('sizes')), f.get('sizes'))
    check('nothing scrolls sideways', f.get('sideways') is False, f.get('sideways'))
    check('one app at a time, edge to edge, with no window bar', f.get('oneApp') == 1 and f.get('homeHidden') and f.get('fills') and f.get('noBar') == 0, (f.get('oneApp'), f.get('homeHidden'), f.get('fills'), f.get('noBar')))
    check('More holds the other apps and closes when one is picked', (f.get('more') or 0) >= 1 and f.get('moreShut') and f.get('moreOn') == 1, (f.get('more'), f.get('moreShut'), f.get('moreOn')))
    check('Home comes back, and its Yes is big enough for a thumb', f.get('homeAgain') and (f.get('yes') or 0) >= 44, (f.get('homeAgain'), f.get('yes')))

    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
