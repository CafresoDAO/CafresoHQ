#!/usr/bin/env python3
"""Whole notes, and the map made of them.

What must hold:
  · a coworker writes a whole note, with a tool or with "Note: … End of note" in
    its answer; more than a handful can come from one job
  · it is one thing: not a pile of facts, and taking a change back restores it whole
  · one for everyone waits for the person's yes; a key is refused
  · a long note does not crowd out the brief before a job
  · subjects are words from the notes, and the same Library gives the same map
  · every note has a fold, big or small Library, and a press on it finds it
  · in a browser with no graphics: opens, zooms, reads, searches, goes back in
    time, by mouse and by keyboard, day and night, on a phone; and draws
    nothing while nothing changes

The browser part needs Playwright and the bundle (`npm run build`); without them it is skipped.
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
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix='map-test-')
LIB, STATE = os.path.join(TMP, 'Library'), os.path.join(TMP, 'state')
os.makedirs(os.path.join(STATE, 'memory'))
os.environ['CAFRESOHQ_VAULT'] = LIB
os.environ.pop('CAFRESOHQ_MEMORY_DIR', None)
with open(os.path.join(STATE, 'memory', 'agents.json'), 'w') as f:
    json.dump([{'id': 'a-mara', 'name': 'Mara', 'role': 'Web builder'}, {'id': 'a-kai', 'name': 'Kai', 'role': 'Tests'}], f)

import cos                  # noqa: E402
from cos import kit         # noqa: E402

FAILS = []


def check(name, cond, detail=''):
    print(('  ok   ' if cond else '  FAIL ') + name + ('  : %s' % (detail,) if detail != '' and not cond else ''))
    if not cond:
        FAILS.append(name)


def disk(rel):
    try:
        with open(os.path.join(LIB, *rel.split('/')), encoding='utf-8') as fh:
            return fh.read()
    except OSError:
        return None


class Office(object):
    port = 0

    def __getattr__(self, _name):
        return None


class Yes(object):
    """The doors: remembers what was asked and answers as told."""
    allow, asked = True, []

    def ask(self, _k, kind, title, **more):
        self.asked.append((kind, title, more))
        return type('D', (), {'allowed': self.allow, 'reason': ''})()


class Kernel(object):
    def __init__(self):
        self.state, self.office, self.doors, self.events, self.routes = os.path.join(STATE, 'cos'), Office(), Yes(), [], {}

    def piece(self, name):
        return self.doors if name == 'doors' else None

    def emit(self, kind, text, **more):
        self.events.append((kind, text, more))

    def route(self, method, path, fn):
        self.routes[method + ' ' + path] = fn


class Req(object):
    def __init__(self, query=None, body=None, **params):
        self.query, self.body, self.params = query or {}, body or {}, params


k = Kernel()
kit.mount(k)
get = lambda path, **q: k.routes['GET ' + path](Req(query=q))                      # noqa: E731
MARA = 'coworker:Mara'

print('A coworker writes a whole note')
tools = kit.tools_for(k, 'Mara', 'job_1', 'Website')
check('there is a tool to write one and a tool to read one', {'library_note', 'library_read'} <= set(tools))
LONG = '\n\n'.join('Paragraph %d about the pricing page and how the build puts its pictures together.' % i for i in range(60))
tools['library_note'][1]({'title': 'How the pricing page is built', 'text': LONG + '\n\nSee [[Picture sizes]].'})
page = 'Agents/Mara/notes/pages/how-the-pricing-page-is-built.md'
check('it is a plain file with its title', (disk(page) or '').startswith('# How the pricing page is built\n\nParagraph 0'))
got = get('/cos/kit/facts', who=MARA)
check('sixty paragraphs are one note, not sixty facts', got['facts'] == [] and len(got['pages']) == 1, (len(got['facts']), len(got['pages'])))
check('with who wrote it and in which job', got['pages'][0]['by'] == 'Mara' and got['pages'][0]['job'] == 'job_1', got['pages'][0])
check('and it can be read back in full', 'Paragraph 59' in tools['library_read'][1]({'title': 'how the pricing page is built'}))
tools['library_note'][1]({'title': 'Launch day', 'text': 'We go at nine.', 'for': 'project'})
check('a note for a project goes to the project', 'nine' in (disk('Projects/Website/notes/pages/launch-day.md') or ''))
check('a key is refused', 'never saved' in tools['library_note'][1]({'title': 'Keys', 'text': 'token: abcdefgh12345678'}) and disk('Agents/Mara/notes/pages/keys.md') is None)

print('An AI without tools writes them in its answer')
said = 'Done.\n\n' + '\n\n'.join('Note: Lesson %d\nWhat we learned, part %d. See [[Lesson %d]].\nEnd of note' % (i, i, i + 1) for i in range(10)) \
    + '\n\nNote: this line has no end and is only talk.\n\nRemember: The tests take four minutes.'
n = kit.heard(k, 'Kai', said, 'job_2')
check('ten notes and a fact from one answer', n == 11, n)
check('each is its own file, links kept', '[[Lesson 4]]' in (disk('Agents/Kai/notes/pages/lesson-3.md') or ''))
check('talk that only starts like a note is not one', not any('only talk' in (disk('Agents/Kai/notes/pages/' + f) or '') for f in os.listdir(os.path.join(LIB, 'Agents/Kai/notes/pages'))))
check('and the coworker is told how', 'End of note' in kit.HOW_TO_KEEP)
kit.heard(k, 'Kai', 'Note: Lesson 1\nIt was the cache after all.\nEnd of note', 'job_3')
text = disk('Agents/Kai/notes/pages/lesson-1.md')
check('the same title again adds to the note', 'part 1' in text and 'the cache after all' in text)
change = get('/cos/kit/changes')['changes'][0]
k.routes['POST /cos/kit/changes/<id>/undo'](Req(id=change['id']))
check('taking that back restores the note whole', disk('Agents/Kai/notes/pages/lesson-1.md').strip() == '# Lesson 1\n\nWhat we learned, part 1. See [[Lesson 2]].', disk('Agents/Kai/notes/pages/lesson-1.md'))

print('A note for everyone')
k.doors.allow = False
got = kit.write_note(k, 'Mara', 'Office hours', 'Nine to five.', shared=True, job='job_4')
time.sleep(0.3)
check('asks first, and no means no', got['waiting'] and k.doors.asked[-1][0] == 'share' and disk('Team/notes/pages/office-hours.md') is None)
k.doors.allow = True
kit.write_note(k, 'Mara', 'Office hours', 'Nine to five.', shared=True, job='job_4')
time.sleep(0.3)
check('a yes files it', 'Nine to five' in (disk('Team/notes/pages/office-hours.md') or ''))

print('Before a job')
brief = kit.brief_report(k, 'Mara', about='rebuild the pricing page pictures', budget=6000)
check('a long note gives its parts that matter, not all of itself', 'Paragraph' in brief['text'] and brief['text'].count('Paragraph') < 10 and len(brief['text']) <= 6000, brief['text'].count('Paragraph'))

print('The map')
first = get('/cos/kit/map')
count = first['total']
check('every note and fact is on it', count == len(first['notes']) == 14, count)
check('links join notes', any({first['notes'][a]['title'], first['notes'][b]['title']} == {'Lesson 3', 'Lesson 4'} for a, b in first['links']))
check('subjects are words the notes use', 'Lesson' in [s['name'] for s in first['subjects']], first['subjects'])
kit._kits[id(k)].map._made = (None, None)
check('the same Library gives the same map', get('/cos/kit/map') == first)
out = k.routes['POST /cos/kit/map/texts'](Req(body={'paths': [page, '../state/memory/agents.json', '/etc/passwd', 'Agents/Mara/skills/x/SKILL.md']}))
check('it hands out notes in the Library and nothing else', list(out['texts']) == [page], list(out['texts']))

print('The shape')
shutil.copy(os.path.join(ROOT, 'cos_ui/apps/library_map_shape.js'), os.path.join(TMP, 'shape.mjs'))
with open(os.path.join(TMP, 'shape-test.mjs'), 'w') as f:
    f.write('''
import * as S from './shape.mjs';
const make = (n, k) => ({ notes: Array.from({ length: n }, (_, i) => ({ path: 'n' + i, subject: i * 7 % k, words: 20 + i * 37 % 900 })), subjects: Array.from({ length: k }, (_, i) => ({ name: 'Subject ' + i, other: k > 2 && i === k - 1 })) });
const out = {};
for (const [n, k] of [[1, 1], [2, 1], [3, 2], [9, 3], [300, 12], [5000, 18]]) {
  const d = make(n, k), t = Date.now(), m = S.layout(d.notes, d.subjects, [[0, k > 1 ? 1 : 0, 3]]), ms = Date.now() - t;
  const again = S.layout(d.notes, d.subjects, [[0, k > 1 ? 1 : 0, 3]]);
  const drawn = m.folds.filter(f => f && f.line.every(p => Number.isFinite(p[0]) && Number.isFinite(p[1]))).length;
  const hit = m.folds.filter((f, i) => f && S.noteAt(m, f.x, f.y) === i).length;
  const within = m.folds.filter(f => f && (S.inside(f.x, f.y, S.cortex) || S.inside(f.x, f.y, S.back))).length;
  out[n] = { ms, drawn, hit, within, same: JSON.stringify(m.folds) === JSON.stringify(again.folds) };
}
console.log(JSON.stringify(out));
''')
got = subprocess.run(['node', os.path.join(TMP, 'shape-test.mjs')], capture_output=True, text=True, timeout=120)
shape = json.loads(got.stdout or '{}')
check('it runs', bool(shape), got.stderr[-400:])
for n, r in shape.items():
    n = int(n)
    check('%d notes: all drawn, all in the brain, all found by a press, always the same' % n,
          r['drawn'] == n and r['within'] >= n * 0.99 and r['hit'] >= n * 0.99 and r['same'], r)

DRIVE = r'''
const { chromium } = require('playwright');
(async () => {
  const [, , base] = process.argv, out = {}, wrong = [];
  const b = await chromium.launch({ args: ['--disable-gpu', '--disable-3d-apis', '--no-sandbox'] });
  const open = async (w, h, theme, still) => {
    const p = await b.newPage({ viewport: { width: w, height: h }, reducedMotion: still ? 'reduce' : 'no-preference' });
    p.on('pageerror', e => wrong.push(e.message));
    await p.goto(base + '/cos.html#library/map');
    if (theme) await p.evaluate(t => document.documentElement.setAttribute('data-theme', t), theme);
    await p.waitForFunction(() => window.__libraryMap && window.__libraryMap.frames > 0, null, { timeout: 20000 });
    await p.waitForTimeout(400);
    return p;
  };
  const m = (p, f) => p.evaluate(f);
  const p = await open(1300, 850, 'light');
  out.webgl = await m(p, () => !!document.createElement('canvas').getContext('webgl'));
  out.idle = await m(p, async () => { const a = window.__libraryMap.frames; await new Promise(r => setTimeout(r, 1500)); return window.__libraryMap.frames - a; });
  const press = async (title) => { const at = await p.evaluate(t => { const x = window.__libraryMap, i = x.data.notes.findIndex(n => n.title === t), f = x.map.folds[i], r = x.canvas.getBoundingClientRect(), s = x.to(f.x, f.y); return [r.left + s[0], r.top + s[1]]; }, title); await p.mouse.click(...at); await p.waitForTimeout(700); };
  await press('Launch day');
  out.read = await p.innerText('.library-map-side');
  out.near = await m(p, () => !window.__libraryMap.isWhole());
  await p.focus('.library-map canvas');
  await p.keyboard.press('Escape'); await p.keyboard.press('Escape'); await p.waitForTimeout(700);
  out.out = await m(p, () => window.__libraryMap.isWhole());
  await p.keyboard.press('ArrowRight'); await p.waitForTimeout(300);
  out.keys = await m(p, () => window.__libraryMap.pick);
  out.told = await p.innerText('.library-map-side [role=status]');
  await p.keyboard.press('Escape');
  await p.fill('.library-search input', 'cache'); await p.fill('.library-search input', 'nine'); await p.waitForTimeout(700);
  out.lit = await m(p, () => window.__libraryMap.lit && [...window.__libraryMap.lit].map(i => window.__libraryMap.data.notes[i].title).sort());
  await p.fill('.library-search input', ''); await p.waitForTimeout(400);
  await p.locator('.library-map-foot input').fill('0'); await p.waitForTimeout(200);
  out.before = await m(p, () => Number.isFinite(window.__libraryMap.until));
  const dark = await open(1300, 850, 'dark');
  out.dark = await m(dark, () => window.__libraryMap.ink.dark);
  const phone = await open(360, 740, '', true);
  out.wide = await m(phone, () => document.documentElement.scrollWidth - innerWidth);
  out.still = await m(phone, () => { const x = window.__libraryMap; x.flyNote(0); return !x.flying && !x.isWhole(); });
  out.wrong = wrong;
  console.log(JSON.stringify(out));
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
'''
print('In a browser, with no graphics card')
can = subprocess.run(['node', '-e', "require('playwright')"], capture_output=True, cwd=ROOT).returncode == 0
if not can or not os.path.exists(os.path.join(ROOT, 'dist-ui', 'cos-shell.js')):
    print('  (skipped: no Playwright or no bundle here)')
else:
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    office = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              env=dict(os.environ, PORT=str(port), CAFRESOHQ_HQ_STATE_DIR=os.path.join(TMP, 'office'), CAFRESOHQ_VAULT=LIB))
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen('http://127.0.0.1:%d/cos/kit/map' % port, timeout=2)
                break
            except OSError:
                time.sleep(0.5)
        drive = os.path.join(TMP, 'drive.js')
        with open(drive, 'w') as f:
            f.write(DRIVE)
        got = subprocess.run(['node', drive, 'http://127.0.0.1:%d' % port], capture_output=True, text=True, timeout=180, cwd=ROOT)
        r = json.loads(got.stdout.strip().splitlines()[-1]) if got.stdout.strip() else {}
        check('it ran', bool(r), got.stderr[-600:])
        if r:
            check('there really is no WebGL', r['webgl'] is False)
            check('nothing is drawn while nothing changes', r['idle'] == 0, r['idle'])
            check('a press goes close and opens the note', r['near'] and 'We go at nine.' in r['read'], r['read'])
            check('Escape goes back out', r['out'])
            check('arrow keys walk from note to note, and say which', r['keys'] >= 0 and r['told'], (r['keys'], r['told']))
            check('a search lights the notes that say it', r['lit'] == ['Launch day', 'Office hours'], r['lit'])
            check('the slider goes back in time', r['before'])
            check('it has night colours', r['dark'])
            check('it fits a phone 360 wide', r['wide'] <= 0, r['wide'])
            check('with less motion it does not fly', r['still'])
            check('and nothing went wrong on the page', r['wrong'] == [], r['wrong'])
    finally:
        office.terminate()
        office.wait(10)

kit.shutdown(k)
shutil.rmtree(TMP, ignore_errors=True)
print('\n%s' % ('all passed' if not FAILS else '%d failed: %s' % (len(FAILS), '; '.join(FAILS))))
sys.exit(1 if FAILS else 0)
