#!/usr/bin/env python3
"""Import from Hermes: a member's own Hermes agents come to work here.

Two halves. First hermes_import.py against made-up Hermes folders:

  · personality, memory, the person's own skills and a list of jobs come;
  · Hermes's own text and standard skills do not, so a folder our own desktop
    app or container made offers nothing;
  · no key comes: .env and auth.json are never opened, a key typed into a note
    is left out, and a link out of the agent's folder is not followed;
  · nothing in the Hermes folder changes.

Then a real browser against a real serve.py: the offer, the window, the hire,
the notes, and that a second look says they are already here. The browser half
skips without node, Playwright and a Chromium.
"""
import hashlib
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
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
import hermes_import  # noqa: E402
import test_any_ai_does_real_work_in_a_folder as stand_in  # noqa: E402

FAILS = []
OPENED = []
KEY = 'sk-or-v1-0123456789abcdef0123456789abcdef'


def check(name, ok, got=None):
    print(('  ok   ' if ok else '  FAIL ') + name + ('' if ok else '  -> %r' % (got,)))
    if not ok:
        FAILS.append(name)


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def make_home(h, outside):
    put(h / '.env', 'OPENROUTER_API_KEY=' + KEY)
    put(h / 'auth.json', '{"refresh_token": "never-read-me-1234"}')
    put(h / 'config.yaml', 'model:\n  default: x\nmcp_servers:\n  github:\n    env:\n      TOKEN: %s\n  linear:\n    url: https://x\ncron: {}\n' % KEY)
    put(h / 'SOUL.md', '<!-- a hint -->\nYou are a calm editor. Never use exclamation marks.')
    put(h / 'memories' / 'MEMORY.md', 'The blog lives in ~/site\n§\nDeploy key is %s, rotate it\n§\nTwo lines\nin one entry' % KEY)
    put(h / 'memories' / 'USER.md', 'Prefers short answers\n§\nWorks from Lisbon')
    put(h / 'skills' / '.bundled_manifest', 'arxiv:abc\n')
    put(h / 'skills' / 'research' / 'arxiv' / 'SKILL.md', '---\nname: arxiv\ndescription: standard\n---\nx')
    put(h / 'skills' / 'mine' / 'weekly-letter' / 'SKILL.md',
        '---\nname: weekly-letter\ndescription: >\n  Writes the\n  weekly letter\nversion: 1\n---\n' + 'Step. ' * 1200 + 'LAST STEP')
    put(h / 'skills' / 'mine' / 'weekly-letter' / 'scripts' / 'SKILL.md', 'not a skill of its own')
    put(h / 'skills' / '.archive' / 'old' / 'SKILL.md', 'archived')
    put(outside / 'SKILL.md', 'words from somewhere else')
    (h / 'skills' / 'linked').mkdir()
    os.symlink(str(outside / 'SKILL.md'), str(h / 'skills' / 'linked' / 'SKILL.md'))
    put(h / 'cron' / 'jobs.json', json.dumps({'jobs': [
        {'id': 'a', 'name': 'Morning news', 'prompt': 'Find the news', 'schedule_display': 'every day at 8am'}]}))
    put(h / 'profiles' / 'night-owl' / 'SOUL.md', 'You are Hermes Agent, built by Nous Research. Be direct.')
    put(h / 'profiles' / 'night-owl' / 'profile.yaml', 'display_name: "Night Owl"\ndescription: Watches the servers\n')
    put(h / 'profiles' / 'night-owl' / 'memories' / 'MEMORY.md', 'x' * 5000)
    put(h / 'profiles' / 'blank' / 'config.yaml', 'model: {}\n')
    put(h / 'profiles' / 'not an agent' / 'notes.txt', 'x')


def print_of(root):
    return {str(p.relative_to(root)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob('*')) if p.is_file()}


def reading(tmp):
    h = tmp / 'reader' / '.hermes'
    make_home(h, tmp / 'elsewhere')
    before = print_of(h)
    real_open = open

    def watched(file, *a, **kw):
        OPENED.append(os.path.basename(str(file)))
        return real_open(file, *a, **kw)
    hermes_import.open = watched
    doc = hermes_import.read([tmp / 'nowhere', h])
    del hermes_import.open
    raw = json.dumps(doc)
    check('the agents worth bringing are found', [a['name'] for a in doc['agents']] == ['Hermes', 'Night Owl'], [a['name'] for a in doc['agents']])
    a, owl = doc['agents']
    check('the personality comes, without the hint around it', a['soul'].startswith('You are a calm editor'), a['soul'])
    check('text Hermes wrote itself is not a personality', owl['soul'] == '', owl['soul'])
    check('memory comes entry by entry', len(a['memory']) == 3 and a['memory'][2] == 'Two lines\nin one entry', a['memory'])
    check('only the person\'s own skill comes', [s['name'] for s in a['skills']] == ['weekly-letter'] and a['standardSkills'] == 1, a['skills'])
    check('a folded description is read whole', a['skills'][0]['description'] == 'Writes the weekly letter', a['skills'][0]['description'])
    check('a skill with scripts says so', a['skillsWithFiles'] == 1, a['skillsWithFiles'])
    check('a link out of the folder is not followed', 'somewhere else' not in raw and a['unread'] == 1, a['unread'])
    check('jobs come as a list', a['jobs'][0]['when'] == 'every day at 8am', a['jobs'])
    check('connected tools come by name only', a['connections'] == ['github', 'linear'], a['connections'])
    check('no key is in the answer', KEY not in raw and 'never-read-me' not in raw)
    check('a key in a note is left out and counted', hermes_import.LEFT_OUT in a['memory'][1] and a['keysLeftOut'] == 1, a['keysLeftOut'])
    check('.env and auth.json are never opened', not {'.env', 'auth.json'} & set(OPENED) and 'MEMORY.md' in OPENED, OPENED)
    check('nothing in Hermes changed', print_of(h) == before)
    for words, gone in (('password: hunter2222', True), ('api_key = "abcd1234efgh"', True), ('the token is abcdefgh1234', True),
                        ('token limit: 4096', False), ('password: ask me first', False), ('Uses 1Password daily', False)):
        put(tmp / 'k' / 'MEMORY.md', words)
        got = hermes_import._Reader(tmp / 'k', [10000]).text(tmp / 'k' / 'MEMORY.md')
        check('%r is %s' % (words, 'left out' if gone else 'kept'), (hermes_import.LEFT_OUT in got) == gone, got)
    ours = tmp / 'ours' / '.hermes'
    put(ours / 'config.yaml', 'model: {}\n')
    put(ours / '.env', 'API_SERVER_KEY=x')
    put(ours / 'SOUL.md', hermes_import._STOCK_SOUL[1] + ' You are helpful.')
    check('a folder our own app made offers nothing', hermes_import.read([ours])['found'] is False)
    check('Windows and a moved home are looked at too',
          [str(p) for p in hermes_import.candidates({'LOCALAPPDATA': '/l', 'HERMES_HOME': '/m'}, '/h')]
          == ['/l/hermes', '/h/.hermes', '/m'])
    check('the folder the desktop app keeps for its own Hermes is not offered',
          [str(p) for p in hermes_import.candidates({'HERMES_HOME': '/m', 'CAFRESOHQ_OWN_HERMES': '1'}, '/h')]
          == ['/h/.hermes'])


WALK = r'''
const { chromium } = require('playwright');
const [base, shots] = process.argv.slice(1);
const out = {};
(async () => {
  const b = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
  const p = await b.newPage({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: shots ? 2 : 1 });
  p.setDefaultTimeout(20000);
  const errors = [];
  p.on('pageerror', e => errors.push(e.message));
  await p.goto(base + '/hq.html');
  await p.waitForSelector('.hm-box');
  const step = '.fr-step:has-text("Hermes is on this computer")';
  await p.waitForSelector(step);
  out.step = await p.innerText(step);
  if (shots) { await p.waitForTimeout(4000); await p.locator(step).scrollIntoViewIfNeeded(); await p.screenshot({ path: shots + '/0-home.png' }); }
  await p.click(step + ' button');
  await p.waitForSelector('.hermes-import li');
  await p.click('.modal:has(.hermes-import) button:has-text("Cancel")');
  await p.waitForSelector('.hermes-import', { state: 'detached' });   // it fades out
  await p.evaluate(() => window.dispatchEvent(new CustomEvent('cafresohq:openSettings', { detail: { tab: 'agents' } })));
  await p.waitForSelector('.hermes-offer');
  out.offer = await p.innerText('.hermes-offer');
  await p.click('.hermes-offer button');
  await p.waitForSelector('.hermes-import li');
  await p.waitForSelector('.modal:has(.hermes-import) button:has-text("Import 2 coworkers"):not([disabled])');
  out.window = await p.innerText('.hermes-import');
  if (shots) await p.screenshot({ path: shots + '/1-choose.png' });
  await p.click('.modal:has(.hermes-import) button:has-text("Import 2 coworkers")');
  await p.waitForSelector('.hermes-import [role=status] b');
  out.done = await p.innerText('.hermes-import');
  if (shots) await p.screenshot({ path: shots + '/2-done.png' });
  await p.click('.modal:has(.hermes-import) button:has-text("Done")');
  await p.waitForTimeout(1200);
  out.offerGone = await p.locator('.hermes-offer').count() === 0;
  out.stepGone = await p.locator(step).count() === 0 && await p.locator('.fr').count() === 1;
  await p.evaluate(() => window.dispatchEvent(new CustomEvent('cafresohq:openHermesImport')));
  await p.waitForSelector('.hermes-import li');
  out.again = await p.innerText('.hermes-import ul');
  out.cannotTwice = await p.locator('.modal:has(.hermes-import) button:has-text("Import")[disabled]').count() === 1;
  await p.setViewportSize({ width: 390, height: 844 });
  out.fits = await p.evaluate(() => document.querySelector('.hermes-import').scrollWidth <= document.querySelector('.hermes-import').clientWidth);
  await p.waitForTimeout(2500);
  out.errors = errors;
  await b.close();
})().catch(e => { out.broke = e.message.slice(0, 600); }).finally(() => { console.log('OUT' + JSON.stringify(out)); process.exit(0); });
'''


def fetch(base, path, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers or {}), timeout=10) as r:
            return r.status, r.read().decode('utf-8'), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8'), e.headers


def office(tmp, shots):
    home, state = tmp / 'home', tmp / 'state'
    make_home(home / '.hermes', tmp / 'elsewhere2')
    state.mkdir()
    mport, port, hport = stand_in.free_port(), stand_in.free_port(), stand_in.free_port()
    model = http.server.ThreadingHTTPServer(('127.0.0.1', mport), stand_in.Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not re.search('KEY|PROXY|proxy|FLEET', k)}
    env.update(PORT=str(port), HOME=str(home), HERMES_HOME=str(tmp / 'office-hermes'), HERMES_API_PORT=str(hport),
               CAFRESOHQ_HQ_STATE_DIR=str(state), CAFRESOHQ_ALLOWED_DIRS=str(tmp),
               CAFRESOHQ_OLLAMA_URL='http://127.0.0.1:%d/v1' % mport, CAFRESOHQ_CLAUDE_BIN=str(tmp / 'none'))
    log = open(str(tmp / 'log'), 'w')
    srv = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env, stdout=log, stderr=log)
    base = 'http://127.0.0.1:%d' % port
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + '/health', timeout=2).read()
                break
            except OSError:
                time.sleep(0.2)
        code, body, _h = fetch(base, '/import/hermes')
        check('the office answers with what it found', code == 200 and json.loads(body)['found'], (code, body[:200]))
        code, body, h = fetch(base, '/import/hermes', {'Origin': 'https://evil.example'})
        check('a page the person is visiting cannot read it', not h.get('Access-Control-Allow-Origin'), h.get('Access-Control-Allow-Origin'))
        code, body, _h = fetch(base, '/import/hermes', {'Host': 'evil.example'})
        check('a page that renamed itself to this computer cannot either', code == 403 and 'calm editor' not in body, code)
        if not browser():
            print('SKIP: no Playwright browser on this machine')
            return
        r = subprocess.run(['node', '-e', WALK, base] + ([shots] if shots else []), capture_output=True, text=True, timeout=120)
        line = [x for x in r.stdout.splitlines() if x.startswith('OUT')]
        got = json.loads(line[0][3:]) if line else {'broke': r.stderr[-600:]}
        check('the walk finishes', not got.get('broke'), got.get('broke'))
        if got.get('broke'):
            return
        check('the offer says what is there', 'its 2 coworkers' in got['offer'], got['offer'])
        check('the window says what comes and what stays', all(w in got['window'] for w in (
            'personality', '5 memories', '1 skill', 'keys, sign-ins, chats', 'github, linear', 'Ollama')), got['window'])
        check('both are on the team', 'Hermes, Night Owl' in got['done'], got['done'])
        check('Home offers it while the person is getting started', 'its 2 coworkers' in got['step'], got['step'])
        check('that step goes away too', got['stepGone'])
        check('the offer goes away once they are here', got['offerGone'])
        check('they cannot be brought in twice', got['again'].count('Already on your team') == 2 and got['cannotTwice'], got['again'])
        check('it fits a phone', got['fits'])
        check('no errors on the page', not got['errors'], got['errors'])
        vault = state / 'vault' / 'Agents'
        notes = sorted(str(p.relative_to(vault)) for p in vault.rglob('*.md'))
        check('the notes are filed where a coworker keeps its own', notes == [
            'Hermes/MEMORY.md', 'Hermes/notes/about-the-boss.md', 'Hermes/notes/hermes-scheduled-jobs.md',
            'Hermes/skills/weekly-letter/SKILL.md', 'Night_Owl/notes/hermes-memory.md'], notes)
        skill = (vault / 'Hermes/skills/weekly-letter/SKILL.md').read_text(encoding='utf-8')
        check('a skill arrives whole', skill.startswith('---\nname: weekly-letter') and skill.rstrip().endswith('LAST STEP'))
        saved = json.loads(fetch(base, '/hq/memory/agents')[1])
        team = {a['name']: a for a in saved}
        brief = team.get('Hermes', {}).get('systemPrompt', '')
        check('the brief carries the personality and the boss', all(w in brief for w in ('calm editor', 'Prefers short answers')), brief)
        waiting = [(s['name'], s['state']) for s in json.loads(fetch(base, '/kit')[1])['skills']]
        told = json.loads(fetch(base, '/kit/brief?agent=%s&about=weekly+letter' % team.get('Hermes', {}).get('id'))[1])['text']
        check('a skill waits for the person, and nobody is told of it before', waiting == [('weekly-letter', 'new')]
              and 'weekly-letter' not in brief + told and '1 skill waits for you' in got['done'], (waiting, told, got['done']))
        check('nobody arrives with computer access', team and not any(a.get('elevated') for a in team.values()))
        check('no key reached the office', KEY not in json.dumps(saved) and not any(
            KEY in p.read_text(encoding='utf-8') for p in vault.rglob('*.md')))
        check('Hermes is as it was', (home / '.hermes' / 'memories' / 'MEMORY.md').read_text(encoding='utf-8').count(KEY) == 1)
    finally:
        srv.terminate()
        model.shutdown()


def browser():
    try:
        return subprocess.run(['node', '-e', "const {chromium}=require('playwright');"
                               "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                              capture_output=True).returncode == 0
    except OSError:
        return False


if __name__ == '__main__':
    work = pathlib.Path(tempfile.mkdtemp(prefix='hermes-import-')).resolve()
    reading(work)
    office(work, sys.argv[1] if len(sys.argv) > 1 else '')
    print('%d FAILED' % len(FAILS) if FAILS else 'ALL PASSED')
    sys.exit(1 if FAILS else 0)
