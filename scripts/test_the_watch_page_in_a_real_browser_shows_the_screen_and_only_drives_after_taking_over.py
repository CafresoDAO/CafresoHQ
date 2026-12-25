#!/usr/bin/env python3
"""The Watch app itself, in a real Chromium, in front of a real desktop.

The office is the real kernel behind a real HTTP server, serving the built
desktop (scripts/watch_standin.py). The room's screen is a real Xvfb display
with two xterms: one where typing lands in a file, one counting like a
coworker. Chromium opens the Watch app on that room and a person's hands are
played by Playwright: real key presses, real clicks on the real buttons.

What must hold:
  · the page draws the room's screen (the canvas takes the screen's size and
    fills with a real picture) and says "You are watching."
  · keys pressed on the page while watching never reach the room, and neither
    does a second socket the page opens by itself to push keys through
  · pressing Take over really stops the coworker, the page says "You are
    driving.", and keys typed on the picture arrive in the room
  · pressing Hand back, with a note, starts the coworker again and the same
    page's keys stop arriving
  · closing the tab while driving leaves the room paused, and the office says so
  · the wall shows every room, and no ids, ports or addresses are on screen
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watch_standin as standin                 # noqa: E402

FAILS = []
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOM = 'room_aaaaaaaaaaaa'

PAGE = r"""
const { chromium } = require('playwright');
const readline = require('readline');
const URL0 = process.argv[2], ROOM = process.argv[3];
(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 1 });
  let page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  const canvas = () => page.locator('.watch-screen canvas');
  const picture = () => canvas().evaluate(c => {
    const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, seen = new Set();
    for (let i = 0; i < d.length; i += 4 * 97) seen.add(d[i] << 16 | d[i + 1] << 8 | d[i + 2]);
    return { w: c.width, h: c.height, colours: seen.size };
  });
  // Where the typing xterm sits on the room's screen, as a place on the page.
  const spot = async () => {
    const b = await canvas().boundingBox(), p = await picture();
    const k = Math.min(b.width / p.w, b.height / p.h);
    return { x: b.x + (b.width - p.w * k) / 2 + 120 * k, y: b.y + (b.height - p.h * k) / 2 + 60 * k };
  };
  const steps = {
    async open() {
      await page.goto(URL0 + '/cos.html#watch/' + ROOM);
      await canvas().waitFor({ timeout: 15000 });
      await page.waitForFunction(() => { const c = document.querySelector('.watch-screen canvas'); return c && c.width === 800 && !document.querySelector('.watch-screen-wait'); }, null, { timeout: 15000 });
      let p = await picture();
      for (let i = 0; i < 40 && p.colours < 2; i++) { await page.waitForTimeout(250); p = await picture(); }
      return { picture: p, mode: await page.locator('.watch-mode').innerText() };
    },
    async moving() {
      const snap = () => canvas().evaluate(c => c.toDataURL());
      const a = await snap();
      for (let i = 0; i < 20; i++) { await page.waitForTimeout(250); if (await snap() !== a) return { moved: true }; }
      return { moved: false };
    },
    async type({ text }) {
      const s = await spot();
      await page.mouse.click(s.x, s.y);
      await page.keyboard.type(text, { delay: 15 });
      await page.keyboard.press('Enter');
      await page.waitForTimeout(700);
      return {};
    },
    async sneak({ text }) {          // a page that opens its own socket and pushes keys through it
      return page.evaluate(({ room, text }) => new Promise(done => {
        const u = new URL('/cos/watch/' + room + '/screen?viewer=' + sessionStorage.getItem('cos.watch.viewer'), location.href);
        u.protocol = 'ws:';
        const ws = new WebSocket(u.href);
        let said = 0;
        ws.onmessage = () => {
          if (said++) return;
          ws.send(JSON.stringify({ t: 'move', x: 120, y: 60 }));
          ws.send(JSON.stringify({ t: 'btn', b: 1, down: true })); ws.send(JSON.stringify({ t: 'btn', b: 1, down: false }));
          for (const ch of text) { ws.send(JSON.stringify({ t: 'key', sym: ch.charCodeAt(0), down: true })); ws.send(JSON.stringify({ t: 'key', sym: ch.charCodeAt(0), down: false })); }
          ws.send(JSON.stringify({ t: 'type', text: text + '\n' }));
          setTimeout(() => { ws.close(); done({ opened: true }); }, 800);
        };
        ws.onerror = () => done({ opened: false });
      }), { room: ROOM, text });
    },
    async takeOver() {
      await page.getByRole('button', { name: 'Take over' }).click();
      await page.locator('.watch-mode.driving').waitFor({ timeout: 10000 });
      await page.waitForTimeout(600);
      return { mode: await page.locator('.watch-mode').innerText(), buttons: await page.locator('.watch-acts button').allInnerTexts() };
    },
    async handBack({ note }) {
      await page.locator('.watch-acts').getByRole('button', { name: 'Hand back' }).click();
      const sheet = page.getByRole('dialog');                      // the desk behind has a textarea of its own
      await sheet.locator('textarea').fill(note);
      await sheet.getByRole('button', { name: 'Hand back' }).click();
      await page.locator('.watch-mode:not(.driving)').waitFor({ timeout: 10000 });
      await page.waitForTimeout(600);
      return { mode: await page.locator('.watch-mode').innerText() };
    },
    async shot({ path }) { await page.screenshot({ path }); return {}; },
    async words() { return { text: await page.locator('body').innerText() }; },
    async wall() {
      await page.goto(URL0 + '/cos.html#watch');
      await page.locator('.watch-wall, .watch-tile').first().waitFor({ timeout: 10000 });
      await page.waitForTimeout(1500);
      return { text: await page.locator('body').innerText(), screens: await page.locator('.watch-screen canvas').count() };
    },
    async closeTab() { await page.close(); return {}; },
    async errors() { return { errors }; },
  };
  const rl = readline.createInterface({ input: process.stdin });
  for await (const line of rl) {
    const m = JSON.parse(line);
    if (m.do === 'quit') break;
    try { console.log(JSON.stringify({ ok: true, ...(await steps[m.do](m)) })); }
    catch (e) { console.log(JSON.stringify({ ok: false, error: String(e).slice(0, 600) })); }
  }
  await browser.close();
})();
"""


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


def until(fn, secs=10):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


class Browser(object):
    def __init__(self, tmp, url):
        js = os.path.join(tmp, 'page.js')
        with open(js, 'w') as f:
            f.write(PAGE)
        self.p = subprocess.Popen(['node', js, url, ROOM], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=tmp)

    def do(self, what, **more):
        self.p.stdin.write(json.dumps(dict(more, do=what)) + '\n')
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        out = json.loads(line) if line.strip() else {'ok': False, 'error': 'the browser went away'}
        if not out.get('ok'):
            print('       (%s: %s)' % (what, out.get('error')))
        return out

    def close(self):
        try:
            self.p.stdin.write('{"do":"quit"}\n')
            self.p.stdin.flush()
            self.p.wait(timeout=15)
        except Exception:
            self.p.kill()


def main():
    if not standin.can_run():
        print('skipped: this needs Linux with Xvfb and xterm')
        return 0
    if not shutil.which('node') or not os.path.exists(os.path.join(ROOT, 'dist-ui', 'cos-shell.js')):
        print('skipped: this needs node with Playwright, and the built desktop (npm run build)')
        return 0
    tmp = tempfile.mkdtemp(prefix='cos-watch-page-')
    shots = os.environ.get('WATCH_SHOTS', '')
    desk = office = browser = None
    try:
        desk = standin.Desk(tmp, obsidian=False)
        rooms = standin.Rooms()
        rooms.add(ROOM, 'Mara', 'Website pricing page', desk, 'vnc', job='run_1')
        rooms.add('room_cccccccccccc', 'Vera', 'Weekly note', None, state='working', job='run_3', project='Weekly note')
        office = standin.Office(os.path.join(tmp, 'state'), rooms)
        browser = Browser(tmp, office.url)

        print('-- watching --')
        r = browser.do('open')
        pic = r.get('picture') or {}
        check('the page opens the room and draws its screen at the screen\'s own size', r.get('ok') and pic.get('w') == 800 and pic.get('h') == 500)
        check('the picture is a real one, not a blank box', pic.get('colours', 0) >= 2)
        check('the page says, in words, that you are watching', 'You are watching.' in r.get('mode', ''))
        check('the picture moves as the coworker works', browser.do('moving').get('moved'))
        if shots:
            browser.do('shot', path=os.path.join(shots, 'real-watching.png'))
        before = desk.typed_text()
        browser.do('type', text='typed while watching')
        check('keys pressed on the page while watching never reach the room', desk.typed_text() == before)
        r = browser.do('sneak', text='sneaked')
        time.sleep(0.6)
        check('a socket the page opens by itself to push keys is let in to look', r.get('opened'))
        check('and what it pushes is dropped by the office', desk.typed_text() == before)
        check('the coworker worked the whole time', desk.is_working())

        print('-- driving --')
        r = browser.do('takeOver')
        check('pressing Take over makes the page say you are driving', 'You are driving.' in r.get('mode', ''))
        check('the button now offers to hand back', 'Hand back' in (r.get('buttons') or []) and 'Take over' not in (r.get('buttons') or []))
        check('the coworker really stopped', not desk.is_working())
        browser.do('type', text='typed by the driver')
        check('keys typed on the picture arrive in the room', until(lambda: 'typed by the driver' in desk.typed_text(), 6))
        if shots:
            browser.do('shot', path=os.path.join(shots, 'real-driving.png'))

        print('-- handing back --')
        r = browser.do('handBack', note='I signed in for you; carry on')
        check('pressing Hand back makes the page say you are watching again', 'You are watching.' in r.get('mode', ''))
        check('the coworker really carries on', until(desk.is_working, 5))
        back = office.events('watch.handed_back')
        check('the note written on the page travels with the hand-back', bool(back) and back[-1]['data'].get('note') == 'I signed in for you; carry on')
        before = desk.typed_text()
        browser.do('type', text='typed after handing back')
        check('the same page cannot type any more', desk.typed_text() == before)

        print('-- words on screen --')
        text = browser.do('words').get('text', '')
        wall = browser.do('wall')
        both = text + '\n' + wall.get('text', '')
        check('the wall shows every room, by coworker', 'Mara' in wall.get('text', '') and 'Vera' in wall.get('text', ''))
        check('the wall shows the live screen of the room that has one', wall.get('screens', 0) >= 1)
        check('no ids, ports or addresses are on screen', not any(bad in both for bad in ('room_', 'run_', '127.0.0.1', str(office.port), str(desk.vnc_port), 'Traceback', 'undefined')))
        check('nothing says agent, sandbox or container', not any(bad in both.lower() for bad in (' agent', 'sandbox', 'container', ' vm ')))
        if shots:
            browser.do('shot', path=os.path.join(shots, 'real-wall.png'))

        print('-- the tab closes while driving --')
        browser.do('open')
        browser.do('takeOver')
        check('the coworker is stopped again', not desk.is_working())
        browser.do('closeTab')
        check('the office notices, and says the room is still paused', until(
            lambda: any(e['data'].get('paused') and e['data'].get('notify') for e in office.events('watch.ended')), 15))
        check('nothing started the coworker again', not desk.is_working())
        st, w = office.call('GET', '/cos/watch?viewer=another1')
        check('the wall says which room waits for the person', [p['room'] for p in w.get('paused', [])] == [ROOM])
        st, body = office.call('POST', '/cos/watch/%s/hand-back' % ROOM, {'viewer': 'another1'})
        check('handing back from anywhere starts the coworker', st == 200 and until(desk.is_working, 5))
        check('the page had no errors of its own', browser.do('errors').get('errors') == [])
    finally:
        for thing in (browser, office, desk):
            try:
                if thing:
                    thing.close()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
    print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
