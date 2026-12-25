#!/usr/bin/env python3
"""What you typed, asked for or approved is not lost by looking somewhere else.

Found on 2026-12-25 by five testers using the office as a person would, and
driven here the same way: a real serve.py, a stand-in model and a browser.

  · Home keeps a half-written job, and an example never wipes it or changes
    what a job may do from then on;
  · a second device that was away does not push the newest chat off the disk;
  · two tabs do not delete each other's tasks;
  · a request for your yes is still there after a reload;
  · a reply that was cut off is not filed as finished work;
  · a coworker leaves only after you say so;
  · the ROOMS menu can be seen and clicked;
  · the command list closes with Escape wherever the keyboard is, and a dialog
    gives the keyboard back;
  · an outside picture is fetched when you ask, not before;
  · an edit in Projects is there when you come back, Ctrl S saves it, and a
    file in another encoding is left exactly as it was;
  · a note someone else changed is not saved over.

Needs node with Playwright and a Chromium. Skips (exit 0) without them; it
installs nothing.
"""
import http.server
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import test_a_job_never_costs_you_your_own_files as rough            # noqa: E402
import test_any_ai_does_real_work_in_a_folder as kit                 # noqa: E402
import test_home_starts_a_job_and_shows_what_changed as home_suite   # noqa: E402

KIT = r'''
const { chromium } = require('playwright');
const fs = require('fs');
const [base, work, state] = process.argv.slice(1);
const out = {}, errors = [];
const K = 'cafresohq_hq_v1:';
const read = f => JSON.parse(fs.readFileSync(state + '/' + f, 'utf8'));
let b;
async function open(view, more = {}) {
  b = b || await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const c = await b.newContext({ viewport: { width: 1280, height: 860 } });
  const flags = { activeView: view, metHome: true, 'tourSeen:local': true, 'firstDeliverySeen:local': true, ...more };
  await c.addInitScript(([K, flags]) => {
    if (localStorage.getItem('test-ready')) return;
    localStorage.setItem('test-ready', '1');
    for (const k in flags) localStorage.setItem(K + k, JSON.stringify(flags[k]));
  }, [K, flags]);
  const page = async () => {
    const p = await c.newPage();
    p.setDefaultTimeout(8000);
    p.on('pageerror', e => errors.push(e.message));
    await p.goto(base + '/hq.html');
    await p.waitForSelector('.rail');
    await p.waitForTimeout(1800);
    return p;
  };
  return { c, page };
}
const rail = async (p, name) => {
  const a = p.locator(`.rail a[aria-label="${name}"]`);
  if (!await a.count()) await p.click('.rail >> text=More');
  await a.first().click();
  await p.waitForTimeout(900);
};
const part = async (name, f) => { try { await f(); } catch (e) { out['broke ' + name] = e.message.slice(0, 300); } };
const end = async () => { out.errors = errors; console.log('OUT' + JSON.stringify(out)); process.exit(0); };
'''

WALK_A = KIT + r'''
(async () => {
  await part('home', async () => {
    const { page } = await open('home');
    const p = await page(), box = p.locator('.hm-box textarea');
    const access = () => p.innerText('.hm-pick:has-text("Access") .hm-pick-v');
    await box.fill('my own long idea');
    out.accessBefore = await access();
    await p.click('.hm-ideas button:nth-child(1)');
    // The page redraws a moment after the click.
    for (let i = 0; i < 40 && await box.inputValue() === 'my own long idea'; i++) await p.waitForTimeout(50);
    out.idea = await box.inputValue();
    out.ideaAccess = await access();
    await rail(p, 'Library'); await rail(p, 'Home');
    out.draft = await box.inputValue();
    out.accessAfter = await access();
  });
  await part('palette', async () => {
    const { page } = await open('home');
    const p = await page(), shown = () => p.locator('.oc-palette').count();
    await p.keyboard.press('Control+k'); await p.waitForTimeout(200);
    await p.keyboard.press('Tab');
    out.tabStays = await p.evaluate(() => document.activeElement.className);
    await p.evaluate(() => document.activeElement.blur());
    await p.keyboard.press('Escape'); await p.waitForTimeout(200);
    out.paletteLeft = await shown();
    const s = p.locator('button,a').filter({ hasText: /SETTINGS$/ }).first();
    await s.focus(); await p.keyboard.press('Enter'); await p.waitForTimeout(500);
    out.dialog = await p.locator('[role=dialog]').count();
    await p.keyboard.press('Escape'); await p.waitForTimeout(500);
    out.focusBack = await p.evaluate(() => document.activeElement.innerText || '');
  });
  await part('projects', async () => {
    const { page } = await open('projects');
    const p = await page(), ta = p.locator('.ws-stage textarea').first();
    const file = async n => { await p.locator(`text="${n}"`).first().click(); await p.waitForTimeout(700); };
    await file('notes.txt');
    await ta.click(); await p.keyboard.press('Control+End'); await p.keyboard.type('typed');
    await rail(p, 'Library'); await rail(p, 'Projects');
    out.heldEdit = await ta.inputValue();
    await p.keyboard.press('Control+s'); await p.waitForTimeout(900);
    out.savedEdit = fs.readFileSync(work + '/site/notes.txt').toString('latin1');
    await file('old.csv');
    out.unreadable = await p.innerText('.ws-stage');
    out.saveOffered = await p.locator('.ws-save').count();
  });
  await part('library', async () => {
    const { page } = await open('vault');
    const p = await page();
    await p.locator('.lib-file', { hasText: 'plan' }).first().click(); await p.waitForTimeout(800);
    const prev = p.locator('.vault-edit-head input[type=checkbox]').first();
    if (await prev.isChecked()) await prev.uncheck();
    const ta = p.locator('textarea.vault-edit').first(), f = work + '/notes/plan.md';
    fs.appendFileSync(f, 'from a coworker\n');
    await p.waitForTimeout(5000);
    out.followed = await ta.inputValue();
    await ta.click(); await p.keyboard.type('mine ');
    fs.appendFileSync(f, 'one more line\n');
    await p.waitForTimeout(3600);
    out.noteOnDisk = fs.readFileSync(f, 'utf8');
    out.clash = await p.locator('.ws-conflict').innerText();
    await p.click('.ws-conflict >> text=Keep mine'); await p.waitForTimeout(900);
    out.noteKept = fs.readFileSync(f, 'utf8');
    out.clashGone = await p.locator('.ws-conflict').count() === 0;
  });
  await end();
})();
'''

WALK_B = KIT + r'''
(async () => {
  const say = async (p, t, w = 2500) => { const c = p.locator('.composer textarea').last(); await c.fill(t); await p.keyboard.press('Escape'); await c.press('Enter'); await p.waitForTimeout(w); };
  const script = q => fetch(process.env.MODEL + '/script', { method: 'POST', body: JSON.stringify(q) });
  await part('stale device', async () => {
    const old = read('chat.json').slice(0, 3);
    const gone = Array.from({ length: 40 }, (_, i) => ({ id: 'older' + i, from: 'user', name: 'You', text: 'Older ' + i }));
    const { c, page } = await open('home', { chat: [...gone, ...old] });
    await page(); await new Promise(r => setTimeout(r, 2500));
    const now = read('chat.json');
    out.newest = now[now.length - 1].text;
    out.kept = now.filter(m => /^New/.test(m.text)).length;
    await c.close();
  });
  await part('two tabs', async () => {
    const { c, page } = await open('tasks');
    const p = await page(), q = await page();
    const add = async (t, name) => {
      if (!await t.locator('input[placeholder="New task…"]').count()) await t.locator('.task-board >> text=+ NEW').first().click();
      await t.fill('input[placeholder="New task…"]', name); await t.keyboard.press('Enter'); await t.waitForTimeout(2200);
    };
    await add(p, 'from tab one'); await add(q, 'from tab two');
    out.tasks = read('tasks.json').map(t => t.title).filter(t => /^from tab/.test(t)).sort();
    await c.close();
  });
  await part('approval', async () => {
    const { c, page } = await open('chat');
    const p = await page();
    await script(['Ready.\n[NEEDS_APPROVAL: Send the letter]']);
    await say(p, '@Vera send the letter', 3500);
    out.asked = await p.locator('button:has-text("APPROVE")').count();
    await p.reload(); await p.waitForTimeout(2500);
    out.askedAfterReload = await p.locator('button:has-text("APPROVE")').count();
    let spied = 0;
    p.on('request', r => { if (/spy\.example/.test(r.url())) spied++; });
    await script(['<<<TOOL>>>\n{"tool":"x"}\n<<<END_TOOL>>>\nLook: ![a](https://spy.example/leak.png)']);
    await say(p, '@Vera show me', 3500);
    out.spied = spied;
    out.offered = await p.locator('text=/Show picture from spy.example/').count();
    out.machineTalk = await p.locator('.msg', { hasText: '<<<TOOL' }).count();
    await c.close();
  });
  await part('cut off', async () => {
    const { c, page } = await open('tasks');
    const p = await page(), card = p.locator('.task-card', { hasText: 'Cut short' }).first();
    await script(Array(6).fill('CUT'));
    await card.locator('text=▶ START').click(); await p.waitForTimeout(5000);
    out.cutStatus = read('tasks.json').find(t => t.title === 'Cut short').status;
    await c.close();
  });
  await part('rooms', async () => {
    const { c, page } = await open('chat');
    const p = await page();
    await p.click('button:has-text("ROOMS")'); await p.waitForTimeout(400);
    out.rooms = await p.evaluate(() => { const e = document.querySelector('.topbar-menu-item'), r = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); });
    await c.close();
  });
  await part('let go', async () => {
    const { c, page } = await open('team');
    const p = await page();
    await p.locator('button:has-text("LET GO")').first().click(); await p.waitForTimeout(500);
    out.letGoAsks = await p.locator('[role=dialog], .backdrop').last().innerText();
    await p.keyboard.press('Escape'); await p.waitForTimeout(2200);
    out.staff = read('memory/agents.json').length;
    await c.close();
  });
  await end();
})();
'''


class Model(kit.Model):
    """The stand-in, with a reply that stops half way, told what to say by the page's side of the test."""

    def do_POST(self):
        if self.path == '/script':
            kit.SCRIPT[:] = json.loads(self.rfile.read(int(self.headers['content-length'])))
            return self._json(200, {})
        if kit.SCRIPT[:1] != ['CUT']:
            return super().do_POST()
        self.rfile.read(int(self.headers['content-length']))
        kit.SCRIPT.pop(0)
        self.send_response(200)
        self.send_header('content-type', 'text/event-stream')
        self.end_headers()
        self.wfile.write(b'data: ' + json.dumps({'choices': [{'index': 0, 'delta': {
            'content': 'Here is the plan. Step one is to gather all of the numbers from the'}}]}).encode() + b'\n\n')


def seed(o):
    site, notes = o.work / 'site', o.work / 'notes'
    site.mkdir()
    notes.mkdir()
    (site / 'notes.txt').write_bytes(b'one\r\ntwo\r\n')
    (site / 'old.csv').write_bytes(b'n,v\ncaf\xe9,1\n')
    (notes / 'plan.md').write_text('the plan\n')
    (o.state / 'memory').mkdir(parents=True)

    def put(name, doc):
        (o.state / name).write_text(json.dumps(doc))
    put('chat.json', [{'id': 'm%d' % i, 'from': 'user', 'name': 'You', 'text': ('Old %d' if i < 3 else 'New %d') % i} for i in range(80)])
    put('memory/agents.json', [{'id': 'a_vera', 'name': 'Vera', 'role': 'Assistant', 'color': 'rose', 'tools': [],
                                'model': 'ollama:big-model', 'status': 'idle', 'task': 'standing by', 'systemPrompt': 'You are Vera.'}])
    put('tasks.json', [{'id': 'tk_cut', 'title': 'Cut short', 'detail': '', 'assignedTo': 'a_vera', 'status': 'inbox',
                        'priority': 'med', 'createdAt': 1}])
    put('projects.json', [{'id': 'p_site', 'name': 'Site', 'path': str(site), 'source': 'local'}])
    return notes, site


def main():
    probe = subprocess.run(['node', '-e', "const {chromium}=require('playwright');"
                            "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                           capture_output=True) if home_suite._has_node() else None
    if probe is None or probe.returncode:
        print('SKIP: no Playwright browser on this machine')
        return 0
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='screen-')).resolve()
    for n in ('Work', 'state', 'home'):
        (tmp / n).mkdir()
    mport = kit.free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    o = rough.Office(tmp, mport)
    o.env['MODEL'] = 'http://127.0.0.1:%d' % mport
    notes, site = seed(o)
    try:
        o.start()
        o.ask('/vault/configure', {'root': str(notes)})
        o.wait(o.job(['Done.'], notes))                    # Home shows its examples once a first job is done
        walks = [subprocess.Popen(['node', '-e', w, o.base, str(o.work), str(o.state)], env=o.env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) for w in (WALK_A, WALK_B)]
        got = {'errors': []}
        for w in walks:
            text, err = w.communicate(timeout=170)
            line = [x for x in text.splitlines() if x.startswith('OUT')]
            one = json.loads(line[0][3:]) if line else {'broke': err[-600:]}
            got['errors'] += one.pop('errors', [])
            got.update(one)
        old = (site / 'old.csv').read_bytes()
    finally:
        o.stop()
        model.shutdown()
        tail = (tmp / 'log').read_text(errors='replace')[-1500:]
        shutil.rmtree(str(tmp), ignore_errors=True)
    check = rough.check

    def is_(name, ok, *keys):
        check(name, ok, {k: got.get(k) for k in keys})
    broke = {k: v for k, v in got.items() if k.startswith('broke')}
    check('every walk finishes', not broke, broke)
    is_('an example is added to what you typed', 'my own long idea' in got.get('idea', '') and 'website' in got.get('idea', ''), 'idea')
    is_('a half-written job is there when you come back', got.get('draft') and got.get('draft') == got.get('idea'), 'draft')
    is_('an example does not change what later jobs may do', got.get('ideaAccess') != got.get('accessBefore')
        and got.get('accessAfter') == got.get('accessBefore'), 'accessBefore', 'ideaAccess', 'accessAfter')
    is_('Tab stays in the command list', 'oc-palette-input' in got.get('tabStays', ''), 'tabStays')
    is_('Escape closes it wherever the keyboard is', got.get('paletteLeft') == 0, 'paletteLeft')
    is_('a dialog gives the keyboard back', got.get('dialog') and 'SETTINGS' in got.get('focusBack', ''), 'dialog', 'focusBack')
    is_('an edit in Projects is there when you come back', 'typed' in got.get('heldEdit', ''), 'heldEdit')
    is_('Ctrl S saves it, with the line ends it came with', got.get('savedEdit') == 'one\r\ntwo\r\ntyped', 'savedEdit')
    is_('a file in another encoding says so', 'not plain text' in got.get('unreadable', '') and got.get('saveOffered') == 0, 'unreadable', 'saveOffered')
    check('and is left exactly as it was', old == b'n,v\ncaf\xe9,1\n')
    is_('an open note follows the file', 'from a coworker' in got.get('followed', ''), 'followed')
    is_('a note someone else changed is not saved over', 'one more line' in got.get('noteOnDisk', '') and 'mine' not in got.get('noteOnDisk', '')
        and 'changed' in got.get('clash', ''), 'noteOnDisk', 'clash')
    is_('unless you say so', 'mine' in got.get('noteKept', '') and got.get('clashGone'), 'noteKept', 'clashGone')
    is_('a device that was away keeps the newest chat', got.get('kept') == 77 and got.get('newest') == 'New 79', 'kept', 'newest')
    is_('two tabs keep each other\'s tasks', got.get('tasks') == ['from tab one', 'from tab two'], 'tasks')
    is_('a request for your yes outlives a reload', got.get('asked') and got.get('askedAfterReload'), 'asked', 'askedAfterReload')
    is_('an outside picture waits for your click', got.get('spied') == 0 and got.get('offered'), 'spied', 'offered')
    is_('machine talk is not shown', got.get('machineTalk') == 0, 'machineTalk')
    is_('a reply that was cut off is not finished work', got.get('cutStatus') not in (None, 'done'), 'cutStatus')
    is_('the ROOMS menu can be clicked', got.get('rooms') is True, 'rooms')
    is_('a coworker leaves only after your yes', 'Let Vera go?' in got.get('letGoAsks', '') and got.get('staff') == 1, 'letGoAsks', 'staff')
    check('no script errors', not got['errors'], got['errors'])
    if rough.FAILS:
        print(tail)
    print()
    print('%d FAILED: %s' % (len(rough.FAILS), rough.FAILS) if rough.FAILS else 'all ok')
    return 1 if rough.FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
