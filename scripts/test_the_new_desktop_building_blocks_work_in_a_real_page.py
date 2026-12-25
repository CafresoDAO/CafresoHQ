#!/usr/bin/env python3
"""Daylight's building blocks, in a real page in Chromium (the gallery app).

What must hold:
  · every name the other apps import from design/ui.jsx and design/icons.jsx exists
  · the gallery opens wide, dark and at phone width with nothing going wrong
  · on a phone, everything you can press is at least 44 px
  · a sheet keeps the keyboard inside, closes on Escape and gives the keyboard back
  · a menu works with the arrow keys; a tooltip shows on hover
  · a dangerous button never fires on one press: twice, or press and hold
  · a drawer comes up from the bottom on a phone
  · with reduced motion, nothing loops but the spinner

Builds the bundle, serves it from a temporary folder on this machine only.
Needs node with Playwright and Chromium; skips (exit 0) without them.

Run: python3 scripts/test_the_new_desktop_building_blocks_work_in_a_real_page.py
"""
import functools
import http.server
import json
import os
import re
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


BLOCKS = '''Button Card Pill StatePill STATE_WORDS Avatar hueOf Stack Row Grow Title Sub Hint Label Page Field Input
TextArea Select Toggle Meter Empty Tabs Sheet List Item Spinner Banner Loaded money ago clock
Menu Tooltip Table Stat Timeline Diff CodeBlock Skeleton ProgressRing Segmented KeyHint Tag Drawer ConfirmButton
IconButton Grid Divider Theme readDiff'''.split()
ICONS = '''Home Work Rooms Watch Brains Library Online Wallets Trust Computer Office Play Pause Stop Rewind Keep Trash
Eye Hand Lock Shield Wallet Globe Chip Clock Check Cross Search Plus More Back Bell Terminal File Folder Spark'''.split()

with open(os.path.join(ROOT, 'cos_ui', 'design', 'ui.jsx'), encoding='utf-8') as f:
    ui = f.read()
with open(os.path.join(ROOT, 'cos_ui', 'design', 'icons.jsx'), encoding='utf-8') as f:
    icons = f.read()
missing = [b for b in BLOCKS if not re.search(r'export (const|function) %s\b' % b, ui)]
check('every block the apps import is exported from ui.jsx' + (': missing ' + ', '.join(missing) if missing else ''), not missing)
missing = [i for i in ICONS if not re.search(r'export const %s\b' % i, icons)]
check('every icon asked for is exported from icons.jsx' + (': missing ' + ', '.join(missing) if missing else ''), not missing)
with open(os.path.join(ROOT, 'cos_ui', 'design', 'base.css'), encoding='utf-8') as f:
    css = re.sub(r'/\*.*?\*/', '', f.read(), flags=re.S)
raw = re.findall(r'#[0-9a-fA-F]{3,8}\b', css)
check('base.css names no colour of its own, only tokens' + (': ' + ', '.join(raw[:5]) if raw else ''), not raw)

WALK = r'''
const { chromium } = require('playwright');
const base = process.argv[1];
const out = { errors: [] };
const open = async (b, opts) => {
  const ctx = await b.newContext({ deviceScaleFactor: 1, ...opts });
  const p = await ctx.newPage();
  p.on('pageerror', e => out.errors.push(String(e)));
  p.on('console', m => { if (m.type() === 'error' && !/favicon/.test(m.text())) out.errors.push(m.text()); });
  await p.goto(base + '/cos.html?demo#gallery');
  await p.waitForSelector('.gallery-section');
  return p;
};
(async () => {
  const b = await chromium.launch();

  /* wide, lights on */
  let p = await open(b, { viewport: { width: 1440, height: 900 }, colorScheme: 'light' });
  out.sections = await p.$$eval('.gallery-section', els => els.length);
  out.icons = await p.$$eval('.gallery-icon svg', els => els.filter(s => s.getAttribute('viewBox') === '0 0 24 24' && s.getAttribute('stroke') === 'currentColor' && s.getAttribute('stroke-width') === '1.8' && getComputedStyle(s).width === '24px' && getComputedStyle(s).height === '24px').length);   /* the laid-out size: the gallery now opens in a window that grows into place, which scales what is drawn for a moment */
  out.paperLight = await p.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--paper').trim());
  out.faces = await p.$$eval('.c-avatar svg', els => new Set(els.map(e => e.innerHTML)).size);

  /* a sheet */
  const opener = p.getByRole('button', { name: 'Open a sheet' });
  await opener.focus(); await p.keyboard.press('Enter');
  await p.waitForSelector('[role=dialog]');
  out.sheetFocusInside = await p.evaluate(() => !!document.activeElement.closest('[role=dialog]'));
  for (let i = 0; i < 12; i++) await p.keyboard.press('Tab');
  out.sheetKeepsFocus = await p.evaluate(() => !!document.activeElement.closest('[role=dialog]'));
  await p.keyboard.press('Escape');
  await p.waitForSelector('[role=dialog]', { state: 'detached' });
  out.sheetGivesFocusBack = await p.evaluate(() => document.activeElement.textContent === 'Open a sheet');

  /* a menu, with the keyboard */
  const more = p.getByRole('button', { name: 'More for this room' });
  await more.focus(); await p.keyboard.press('Enter');
  await p.waitForSelector('[role=menu]');
  out.menuFirst = await p.evaluate(() => document.activeElement.textContent);
  await p.keyboard.press('ArrowDown'); await p.keyboard.press('Enter');
  out.menuPicked = await p.getByText('You picked: Rewind.').count();
  out.menuClosed = (await p.$$('[role=menu]')).length === 0;

  /* a tooltip */
  await p.getByRole('button', { name: '5 ICP a day' }).hover();
  await p.waitForSelector('[role=tooltip]', { timeout: 3000 }).catch(() => {});
  out.tooltip = await p.$$eval('[role=tooltip]', els => els.map(e => e.textContent).join(''));
  await p.mouse.move(5, 5);

  /* dangerous buttons */
  const twice = p.getByRole('button', { name: 'Throw this room away' });
  await twice.click();
  out.onePressDidNothing = (await p.getByText('The room was thrown away.').count()) === 0;
  out.asksAgain = await p.getByRole('button', { name: 'Press again to throw it away' }).count();
  await p.getByRole('button', { name: 'Press again to throw it away' }).click();
  out.secondPressDid = await p.getByText('The room was thrown away.').count();
  const hold = p.getByRole('button', { name: 'Stop everything' });
  await hold.click();
  out.shortPressDidNothing = (await p.getByText('Everything was stopped.').count()) === 0;
  const box = await hold.boundingBox();
  await p.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await p.mouse.down(); await p.waitForTimeout(1200); await p.mouse.up();
  out.holdDid = await p.getByText('Everything was stopped.').count();
  await p.close();

  /* wide, lights down */
  p = await open(b, { viewport: { width: 1440, height: 900 }, colorScheme: 'dark' });
  out.paperDark = await p.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue('--paper').trim());
  out.sectionsDark = await p.$$eval('.gallery-section', els => els.length);
  await p.close();

  /* a phone */
  p = await open(b, { viewport: { width: 390, height: 844 }, colorScheme: 'light', hasTouch: true, isMobile: true });
  out.small = await p.$$eval('.gallery button, .gallery input, .gallery select, .gallery textarea, .gallery [role=button], .gallery [tabindex="0"]', els => els.map(el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || el.disabled) return null;
    if (el.matches('pre, .c-diff-body, span, .is-active')) return null;   /* scroll areas, plain text, and the picture of a pressed button */
    let h = r.height, w = r.width;
    for (const pseudo of ['::before', '::after']) {
      const s = getComputedStyle(el, pseudo);
      if (s.content === 'none' || s.position !== 'absolute') continue;
      const t = parseFloat(s.top), bt = parseFloat(s.bottom), l = parseFloat(s.left), rt = parseFloat(s.right);
      if (t < 0 || bt < 0) h = Math.max(h, r.height - (t < 0 ? t : 0) - (bt < 0 ? bt : 0));
      if (l < 0 || rt < 0) w = Math.max(w, r.width - (l < 0 ? l : 0) - (rt < 0 ? rt : 0));
    }
    return h < 43.5 || w < 43.5 ? (el.className || el.tagName) + ' "' + (el.textContent || el.getAttribute('aria-label') || '').slice(0, 24) + '" ' + Math.round(w) + 'x' + Math.round(h) : null;
  }).filter(Boolean));
  out.sideways = await p.evaluate(() => { const pg = document.querySelector('.gallery .c-page'); return pg.scrollWidth - pg.clientWidth; });
  out.tableFolds = await p.$eval('.c-table tbody tr', el => getComputedStyle(el).display);
  await p.getByRole('button', { name: 'Open a drawer' }).click();
  await p.waitForSelector('.c-drawer'); await p.waitForTimeout(400);
  out.drawer = await p.$eval('.c-drawer', el => { const r = el.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.width), Math.round(window.innerHeight - r.bottom)]; });
  await p.keyboard.press('Escape');
  await p.close();

  /* reduced motion */
  const ctx = await b.newContext({ viewport: { width: 1000, height: 800 }, reducedMotion: 'reduce' });
  p = await ctx.newPage();
  await p.goto(base + '/cos.html?demo#gallery'); await p.waitForSelector('.gallery-section');
  out.still = await p.evaluate(() => [getComputedStyle(document.querySelector('.c-dot.live'), '::after').animationName, getComputedStyle(document.querySelector('.c-avatar.live')).animationName, getComputedStyle(document.querySelector('.c-skel')).animationName, getComputedStyle(document.querySelector('.c-spin')).animationName]);
  await b.close();
  console.log(JSON.stringify(out));
})().catch(e => { console.log(JSON.stringify({ crash: String(e), ...out })); process.exit(0); });
'''


def has_browser():
    try:
        r = subprocess.run(['node', '-e', "const {chromium}=require('playwright');chromium.launch().then(b=>b.close())"],
                           capture_output=True, timeout=60, cwd=ROOT)
        return r.returncode == 0
    except Exception:
        return False


def main():
    if not has_browser():
        print('  skip  no node with Playwright and Chromium here; the checks above still ran')
        return
    build = subprocess.run(['npm', 'run', 'build'], cwd=ROOT, capture_output=True, text=True, timeout=300)
    check('npm run build passes', build.returncode == 0)
    if build.returncode != 0:
        print(build.stdout[-2000:], build.stderr[-2000:])
        return
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(os.path.join(ROOT, 'cos.html'), tmp)
        for name in ('cos-shell.js', 'cos-shell.css'):
            shutil.copy(os.path.join(ROOT, 'dist-ui', name), tmp)

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=tmp))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(['node', '-e', WALK, 'http://127.0.0.1:%d' % srv.server_address[1]],
                               capture_output=True, text=True, timeout=240, cwd=ROOT)
        finally:
            srv.shutdown()
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        check('the walk through the gallery finished', False)
        print(r.stdout[-2000:], r.stderr[-2000:])
        return
    check('the walk through the gallery finished' + (': ' + out.get('crash', '') if out.get('crash') else ''), 'crash' not in out)
    check('nothing went wrong on the page' + (': ' + ' | '.join(out['errors'][:3]) if out.get('errors') else ''), not out.get('errors'))
    check('all 13 sections show, lights on and lights down', out.get('sections') == 13 and out.get('sectionsDark') == 13)
    check('the lights really change the paper', out.get('paperLight') and out.get('paperDark') and out['paperLight'] != out['paperDark'])
    check('every icon is 24 by 24 with a 1.8 stroke in the colour of the text (%s drawn)' % out.get('icons'), (out.get('icons') or 0) >= len(ICONS))
    check('different names get different faces (%s faces)' % out.get('faces'), (out.get('faces') or 0) >= 10)
    check('a sheet takes the keyboard, keeps it, and gives it back on Escape',
          out.get('sheetFocusInside') and out.get('sheetKeepsFocus') and out.get('sheetGivesFocusBack'))
    check('a menu opens on its first item and the arrow keys and Enter pick one',
          'Watch the screen' in (out.get('menuFirst') or '') and out.get('menuPicked') == 1 and out.get('menuClosed'))
    check('a tooltip shows when pointed at', 'Internet Computer' in (out.get('tooltip') or ''))
    check('one press on a dangerous button does nothing but ask again', out.get('onePressDidNothing') and out.get('asksAgain') == 1)
    check('the second press does it', out.get('secondPressDid') == 1)
    check('a short press on a hold button does nothing, holding does it', out.get('shortPressDidNothing') and out.get('holdDid') == 1)
    small = out.get('small')
    check('on a phone everything you can press is at least 44 px' + (': ' + ' | '.join(small[:6]) if small else ''), small == [])
    check('on a phone nothing scrolls sideways (%s px over)' % out.get('sideways'), out.get('sideways') is not None and out['sideways'] <= 1)
    check('on a phone a table row folds into a card', out.get('tableFolds') == 'block')
    d = out.get('drawer') or [1, 0, 1]
    check('on a phone a drawer comes up from the bottom, full width', d[0] == 0 and d[1] == 390 and d[2] == 0)
    still = out.get('still') or []
    check('with reduced motion nothing loops but the spinner', still[:3] == ['none', 'none', 'none'] and len(still) == 4 and still[3] != 'none')


main()
if FAILS:
    print('%d FAILED' % len(FAILS))
    sys.exit(1)
print('all passed')
