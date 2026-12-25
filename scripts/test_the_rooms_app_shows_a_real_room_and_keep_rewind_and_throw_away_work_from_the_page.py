#!/usr/bin/env python3
"""The Rooms app is where a person decides what a coworker's work becomes, so
the page has to tell the truth about a real room and its buttons have to do
what they say.

A real office (serve.py), a real room, a real page in Chromium:
  · the list says in a sentence what kind of room this computer gives
  · the room's page shows what changed as lines a person can read
  · Rewind asks first, then puts the room back
  · Keep asks first, names the files, then the change is in the real folder
  · Keep from a finished job in Work asks the same way, and a change made
    while it asks is not kept
  · Throw away asks first, then the room's folder is gone
  · the same page fits a phone, and nothing on it is an id, a port or a path
    into the office

Needs node with Playwright and a Chromium; says so and passes without them.

Run: python3 scripts/test_the_rooms_app_shows_a_real_room_and_keep_rewind_and_throw_away_work_from_the_page.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rooms_test_kit as kit_mod                # noqa: E402
from rooms_test_kit import check, ROOT          # noqa: E402

WALK = r'''
const { chromium } = require('playwright');
(async () => {
  const [base, room, name] = process.argv.slice(1);
  const out = { errors: [] };
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1280, height: 860 } });
  const p = await ctx.newPage();
  p.on('pageerror', e => out.errors.push(e.message));
  const text = () => p.locator('.c-page').last().innerText();
  await p.goto(base + '/os#rooms');
  await p.getByText('What a room is on this computer').waitFor({ timeout: 20000 });
  out.list = await text();
  await p.getByRole('button', { name: new RegExp('room for ' + name) }).click();
  await p.locator('.rooms-file').first().waitFor({ timeout: 20000 });
  out.page = await text();
  out.added = await p.locator('.rooms-line.add').allInnerTexts();
  out.removed = await p.locator('.rooms-line.del').allInnerTexts();

  await p.getByRole('tab', { name: /Restore points/ }).click();
  await p.getByRole('button', { name: 'Save a restore point' }).click();
  await p.getByRole('dialog').getByRole('textbox').fill('Looks right');
  await p.getByRole('button', { name: 'Save it' }).click();
  // the shell also says 'Restore point saved ...: Looks right.' in its own notices, so wait for the point in the Rooms list itself
  await p.locator('.rooms-point').filter({ hasText: 'Looks right' }).first().waitFor({ timeout: 20000 });
  out.points = await p.locator('.rooms-point').allInnerTexts();
  console.log('STEP ' + JSON.stringify({ step: 'saved' }));
  await new Promise(r => process.stdin.once('data', r));          // the test changes the room again

  await p.getByRole('button', { name: 'Rewind to here' }).first().click();
  out.rewindAsk = await p.getByRole('dialog').innerText();
  await p.getByRole('button', { name: 'Rewind the room' }).click();
  await p.getByRole('dialog').waitFor({ state: 'detached', timeout: 20000 });
  console.log('STEP ' + JSON.stringify({ step: 'rewound' }));
  await new Promise(r => process.stdin.once('data', r));

  await p.getByRole('tab', { name: /Changes/ }).click();
  await p.getByRole('button', { name: 'Keep changes' }).click();
  out.keepAsk = await p.getByRole('dialog').innerText();
  console.log('STEP ' + JSON.stringify({ step: 'keep-asked' }));
  await new Promise(r => process.stdin.once('data', r));
  await p.getByRole('dialog').getByRole('button', { name: /^Keep \d+ files? in/ }).click();
  await p.getByText(/Everything here has been kept/).waitFor({ timeout: 20000 });
  out.afterKeep = await text();

  // The same room from a finished job in Work. The job is a stand-in, the room and Keep are the real ones.
  await p.route('**/cos/work/jobs/job_standin', r => r.fulfill({ json: { feed: [], typing: '', ask: null, plan: null, changed: [],
    job: { id: 'job_standin', title: 'New prices', coworker: 'Mara', brain: 'Ollama', state: 'done', room, room_state: '', started: 1, ended: 2, queued: 1,
           cost: { amount: 0, currency: 'USD' }, cost_known: true, cost_says: 'Free', steps: 1, needs: '', doing: '', why: '', error: '', summary: '',
           project: 'Website', plan: '', plan_title: '', step: '', tries: 1, handed: [], changes: 0, origin: 'you', can: {} } } }));
  console.log('STEP ' + JSON.stringify({ step: 'kept' }));
  await new Promise(r => process.stdin.once('data', r));          // the coworker changes the room again
  await p.goto('about:blank');
  await p.goto(base + '/os#work/job_standin');
  const keepInWork = async () => {
    await p.getByRole('button', { name: 'Keep the changes' }).click();
    await p.getByRole('dialog').getByRole('button', { name: /^Keep \d+ files? in/ }).waitFor({ timeout: 20000 });
    return p.getByRole('dialog').innerText();
  };
  out.workAsk = await keepInWork();
  console.log('STEP ' + JSON.stringify({ step: 'work-asked' }));
  await new Promise(r => process.stdin.once('data', r));          // and once more, with the question open
  await p.getByRole('dialog').getByRole('button', { name: /^Keep \d+ files? in/ }).click();
  await p.getByText(/the room changed after you were shown/).first().waitFor({ timeout: 20000 });
  console.log('STEP ' + JSON.stringify({ step: 'work-refused' }));
  await new Promise(r => process.stdin.once('data', r));
  out.workAgain = await keepInWork();
  await p.getByRole('dialog').getByRole('button', { name: /^Keep \d+ files? in/ }).click();
  await p.getByRole('dialog').waitFor({ state: 'detached', timeout: 20000 });
  await p.goto('about:blank');
  await p.goto(base + '/os#rooms/' + room);
  await p.getByRole('button', { name: 'Throw away' }).waitFor({ timeout: 20000 });

  await p.setViewportSize({ width: 360, height: 740 });
  await p.waitForTimeout(300);
  out.phoneWide = await p.evaluate(() => document.documentElement.scrollWidth);
  out.small = await p.locator('.c-page').last().locator('button:visible').evaluateAll(els => els.map(e => [e.innerText, Math.round(e.getBoundingClientRect().height)]).filter(x => x[1] < 44));
  await p.setViewportSize({ width: 1280, height: 860 });

  await p.getByRole('button', { name: 'Throw away' }).click();
  out.throwAsk = await p.getByRole('dialog').innerText();
  console.log('STEP ' + JSON.stringify({ step: 'throw-asked' }));
  await new Promise(r => process.stdin.once('data', r));
  await p.getByRole('dialog').getByRole('button', { name: 'Throw this room away' }).click();
  await p.getByText('What a room is on this computer').waitFor({ timeout: 20000 });
  await p.waitForTimeout(500);
  out.listAfter = await text();
  console.log('DONE ' + JSON.stringify(out));
  await b.close();
})().catch(e => { console.log('DONE ' + JSON.stringify({ crash: String(e && e.stack || e) })); process.exit(1); });
'''


def node_path():
    try:
        root = subprocess.run(['npm', 'root', '-g'], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ''
    probe = subprocess.run(['node', '-e', "const {chromium}=require('playwright');chromium.launch().then(b=>b.close())"],
                           capture_output=True, env=dict(os.environ, NODE_PATH=root), timeout=120)
    return root if probe.returncode == 0 else ''


def main():
    np = node_path()
    if not np:
        print('skipped: this machine has no node with Playwright and a Chromium')
        return
    if not os.path.exists(os.path.join(ROOT, 'dist-ui', 'manifest.json')):
        print('skipped: the page has not been built (npm run build)')
        return
    top = tempfile.mkdtemp(prefix='cos-rooms-page-', dir='/home' if os.access('/home', os.W_OK) else None)
    kit = kit_mod.Kit(top)
    walk = None
    try:
        project = kit.project('Website')
        port = kit.office(port=8924)
        st, body = kit.http('POST', '/cos/rooms', {'project': project, 'coworker': 'Mara'})
        room = body['room']
        rid, kind = room['id'], room['kind']
        print('The Rooms app on a real %s room, as %s' % (kind, kit_mod.WHO))
        inside = os.path.join(kit.office_state, 'cos', 'rooms', rid, 'project')
        check('a real office made a real room', st == 200 and os.path.isfile(os.path.join(inside, 'index.html')), body)

        def work(rel, text=None):                       # what a coworker would do in the room's copy
            path = os.path.join(inside, rel)
            if text is None:
                os.unlink(path)
                return
            with open(path, 'w') as f:
                f.write(text)
            if room.get('kind') == 'container' and os.geteuid() == 0:
                os.chown(path, os.stat(inside).st_uid, os.stat(inside).st_gid)
        work('index.html', '<h1>Prices</h1>\n<p>New price for everyone</p>\n')
        work('notes.txt', 'remember the yearly plan\n')
        work('src/old.py')

        walk = subprocess.Popen(['node', '-e', WALK, 'http://127.0.0.1:%d' % port, rid, 'Website'], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=dict(os.environ, NODE_PATH=np))

        def until(step):
            while True:
                line = walk.stdout.readline()
                if not line:
                    return {'crash': walk.stderr.read()[-800:]}
                if line.startswith('DONE '):
                    return json.loads(line[5:])
                if line.startswith('STEP ') and json.loads(line[5:])['step'] == step:
                    return None

        def go_on():
            walk.stdin.write('\n')
            walk.stdin.flush()
        real = lambda rel: open(os.path.join(project, rel)).read() if os.path.exists(os.path.join(project, rel)) else None

        early = until('saved')
        if early:
            check('the page walked through', False, early)
            return
        work('index.html', '<h1>Prices</h1>\n<p>A mistake nobody wants</p>\n')
        work('junk.txt', 'junk\n')
        go_on()
        early = until('rewound')
        check('Rewind from the page put the room back: the later mistake is gone',
              not early and open(os.path.join(inside, 'index.html')).read().endswith('<p>New price for everyone</p>\n')
              and not os.path.exists(os.path.join(inside, 'junk.txt')), early)
        go_on()
        early = until('keep-asked')
        check('asking to keep wrote nothing yet', not early and real('notes.txt') is None and 'Old price' in real('index.html'), early)
        go_on()
        early = until('kept')
        check('Keep from the page put exactly the changes in the real folder',
              not early and real('notes.txt') == 'remember the yearly plan\n' and 'New price for everyone' in real('index.html')
              and real('src/old.py') is None and real('README.md') == '# Website\n' and 'sk_live' in real('.env'), early)
        if early:
            return
        work('more.txt', 'shown\n')
        go_on()
        early = until('work-asked')
        check('pressing Keep in Work asks first', not early and real('more.txt') is None, early)
        work('late.txt', 'not shown\n')
        go_on()
        early = until('work-refused')
        check('a change made while it asks stops it: nothing is kept', not early and real('more.txt') is None and real('late.txt') is None, early)
        go_on()
        early = until('throw-asked')
        check('asked again, it keeps what it then shows', not early and real('more.txt') == 'shown\n' and real('late.txt') == 'not shown\n', early)
        check('asking to throw away removed nothing yet', os.path.isdir(inside))
        go_on()
        out = until('never')
        if out.get('crash'):
            check('the page walked through', False, out['crash'])
            return
        check('no error on the page', not out['errors'], out['errors'])
        check('the list says what kind of room this computer gives, in a sentence',
              'what a room is on this computer' in out['list'].lower() and 'A room' in out['list'] and 'Mara' in out['list'], out['list'][:400])
        check('the room page shows the change as lines a person can read',
              any('New price for everyone' in x for x in out['added']) and any('Old price' in x for x in out['removed'])
              and any('print("goes")' in x for x in out['removed']) and 'notes.txt' in out['page'], (out['added'], out['removed']))
        check('the restore point saved from the page is listed first', out['points'] and out['points'][0].startswith('Looks right'), out['points'])
        check('Rewind asks first, and says what is lost', 'Looks right' in out['rewindAsk'] and 'undone' in out['rewindAsk'], out['rewindAsk'])
        check('Keep asks first, and names the files', all(n in out['keepAsk'] for n in ('index.html', 'notes.txt', 'src/old.py', 'Website')), out['keepAsk'])
        check('Keep in Work names the files, each time as they are then', 'more.txt' in out['workAsk'] and 'late.txt' not in out['workAsk']
              and 'late.txt' in out['workAgain'], (out['workAsk'], out['workAgain']))
        check('after Keep the page says everything was kept', 'Everything here has been kept' in out['afterKeep'])
        check('Throw away asks first, in a button that says what happens', 'Throw this room away' in out['throwAsk'] and 'cannot be undone' in out['throwAsk'], out['throwAsk'])
        check('after Throw away the room is gone from the page and from the disk',
              'thrown away lately' in out['listAfter'].lower() and not os.path.exists(os.path.dirname(inside)), out['listAfter'][:300])
        check('the page fits a phone, with buttons big enough to press', out['phoneWide'] <= 360 and not out['small'], (out['phoneWide'], out['small']))
        words = ' '.join(out[k] for k in ('list', 'page', 'rewindAsk', 'keepAsk', 'workAsk', 'afterKeep', 'throwAsk', 'listAfter'))
        check('nothing on it is an id, a port or a path into the office',
              rid not in words and 'room_' not in words and str(port) not in words and kit.office_state not in words
              and 'sandbox' not in words.lower() and 'container' not in words.lower(), words[:300])
    finally:
        if walk and walk.poll() is None:
            walk.kill()
        kit.close()
        shutil.rmtree(top, ignore_errors=True)


if __name__ == '__main__':
    main()
    if kit_mod.FAILS:
        print('\n%d FAILED' % len(kit_mod.FAILS))
        sys.exit(1)
    print('\nall passed')
