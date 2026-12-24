#!/usr/bin/env python3
"""The desktop app's own manners (electron/), checked without a screen.

  · the office paints with no other computer's help: its page asks nobody
    outside for a stylesheet or a font. A stylesheet that does not answer holds
    the first paint, and Google's, on a network that stalls it, held it for 30
    seconds;
  · a job that finishes or needs a yes is news once, and what was already over
    when the app opened, or what the person stopped, is not news;
  · the window comes back where it was, unless that screen is gone;
  · the page reaches the app through three named doors and no others, and only
    the office's own address is let through them.

Run: python3 scripts/test_the_desktop_app_tells_you_about_jobs_and_remembers_its_window.py
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ELECTRON = ROOT / 'electron'
failures = []


def check(name, ok, detail=''):
    print(('    ok    ' if ok else '    FAIL  ') + name + (f' — {detail}' if detail and not ok else ''))
    if not ok:
        failures.append(name)


read = lambda p: (ROOT / p).read_text(encoding='utf-8')  # noqa: E731

for page in ('hq.html', 'graph-viewer.html'):
    away = re.findall(r'<(?:link|script)[^>]+(?:href|src)="(https?:[^"]+)"', read(page))
    check(f'{page} loads nothing from another site before it paints', not away, str(away))
    check(f'{page} loads the office\'s own typefaces', 'assets/fonts/fonts.css' in read(page))
fonts = read('assets/fonts/fonts.css')
named = re.findall(r"url\('([^']+)'\)", fonts)
check('every typeface it names is here, with its licence',
      named and all((ROOT / 'assets' / 'fonts' / n).is_file() for n in named + ['OFL.txt']), str(named))
for family in ('Inter', 'JetBrains Mono', 'Playfair Display', 'Press Start 2P', 'VT323'):
    check(f'{family} is one of them', f"font-family: '{family}'" in fonts)

packed = json.loads(read('electron/package.json'))['build']['files']
for name in sorted(set(re.findall(r"require\('\./([a-z-]+)'\)", read('electron/main.js')))):
    check(f'{name}.js is packaged next to main.js', f'{name}.js' in packed)
check('the page\'s bridge and the tray pictures are packaged', {'preload.js', 'tray/**'} <= set(packed))
for f in ('tray.png', 'tray@2x.png', 'trayTemplate.png', 'trayTemplate@2x.png'):
    check(f'electron/tray/{f} exists', (ELECTRON / 'tray' / f).is_file())

bridge = read('electron/preload.js')
doors = re.search(r"exposeInMainWorld\('cafresoDesktop', \{(.*?)\n\}\);", bridge, re.S)
check('the page gets platform, onCommand and look, and no raw IPC',
      bool(doors) and re.findall(r'^  (\w+)[:(]', doors.group(1), re.M) == ['platform', 'onCommand', 'look'])
main_js = read('electron/main.js')
heard = re.findall(r"ipcMain\.on\('office:(\w+)', (.*)", main_js)
check('every message from the page is checked for where it came from',
      len(heard) == 3 and main_js.count('fromOffice(e)') >= 3, str(heard))
check('addresses are compared as origins, not as text',
      '.origin)' in main_js and 'startsWith(`http://localhost' not in main_js)
check('a window the office opens does not get the bridge', 'preload: undefined' in main_js)

NODE = r"""
const { JobsWatch, noticeFor, countsLine } = require(process.argv[1] + '/jobs.js');
const { placeWindow, isDark, Store } = require(process.argv[1] + '/store.js');
const fs = require('fs'), os = require('os'), path = require('path');
const out = {};
const run = (id, status, more) => ({ id, status, startedAt: 2000, prompt: 'Job ' + id, changes: [], ...more });
const w = new JobsWatch({ list: async () => [], now: () => 1000 });
const news = [];
w.on('needs', r => news.push('needs ' + r.id)); w.on('over', r => news.push('over ' + r.id));
w.look([run('old', 'done'), run('a', 'running')]);
w.look([run('old', 'done'), run('a', 'running', { waiting: true }), run('b', 'running')]);
w.look([run('old', 'done'), run('a', 'running', { waiting: true }), run('b', 'running')]);
out.mid = { ...w.counts, line: countsLine(w.counts) };
w.look([run('a', 'done'), run('b', 'cancelled'), run('quick', 'error'), run('ancient', 'done', { startedAt: 5 })]);
w.look([run('a', 'done')]);
out.news = news; out.after = w.counts;
let clock = 1000;
const night = new JobsWatch({ list: async () => [], now: () => clock }), told = [];
night.on('over', r => told.push(r.id));
const until = { via: { kind: 'shift', until: 9e6 } };
night.look([run('n1', 'running', until), run('h', 'running', { helperOf: 'n1' })]);
out.helpers = night.counts.running;
night.look([run('n1', 'done', until), run('h', 'done', { helperOf: 'n1' })]);
night.look([run('n2', 'running', { ...until, continues: 'n1' }), run('n1', 'done', until)]);
clock += 60000;
night.look([run('n2', 'done', { ...until, continues: 'n1' }), run('n1', 'done', until)]);
out.early = [...told];
clock += 60000;
night.look([run('n2', 'done', { ...until, continues: 'n1' }), run('n1', 'done', until)]);
out.shift = told;
out.words = [
  noticeFor('over', run('x', 'done', { prompt: 'Fix it\nplease', changes: [1, 2] })),
  noticeFor('needs', run('x', 'running')),
  noticeFor('over', run('x', 'error', { error: 'No key' })),
  noticeFor('over', run('x', 'done', { prompt: 'long '.repeat(40) })).title.length,
];
const one = [{ x: 0, y: 25, width: 1440, height: 875 }], two = one.concat({ x: 1440, y: 0, width: 1920, height: 1080 });
const saved = { x: 1600, y: 80, width: 1100, height: 700 };
out.place = { there: placeWindow(saved, two), gone: placeWindow(saved, one), first: placeWindow(null, one),
  above: placeWindow({ ...saved, x: 10, y: -500 }, one), broken: placeWindow({ x: 'a', width: -1 }, one),
  big: placeWindow({ x: 0, y: 30, width: 4000, height: 3000 }, one) };
out.dark = [isDark('rgb(17, 17, 17)'), isDark('rgb(253, 251, 246)'), isDark('rgba(0, 0, 0, 0)'), isDark('url(x)'), isDark('')];
const f = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'desk-')), 'in', 'desktop.json');
new Store(f).set('notify', false);
out.kept = new Store(f).get('notify');
fs.writeFileSync(f, '{half'); out.damaged = new Store(f).get('notify');
console.log(JSON.stringify(out));
"""
node = shutil.which('node')
if not node:
    print('    SKIP  node is not installed')
else:
    p = subprocess.run([node, '-e', NODE, str(ELECTRON)], capture_output=True, text=True, timeout=60)
    got = json.loads(p.stdout) if p.returncode == 0 else {}
    check('the desktop modules load without Electron', bool(got), p.stderr[-500:])
    if got:
        check('a yes that is needed is said once; what ended is said; the old, the stopped and the ancient are not',
              got['news'] == ['needs a', 'over a', 'over quick'], str(got['news']))
        check('a helper is part of the job that asked for it', got['helpers'] == 1, str(got['helpers']))
        check('a night shift is news once, when its last round is over',
              got['early'] == [] and got['shift'] == ['n2'], str((got['early'], got['shift'])))
        check('the tray counts who works and who waits',
              got['mid'] == {'running': 2, 'waiting': 1, 'line': '1 job working, 1 needs you'}, str(got['mid']))
        check('and goes back to nothing', got['after'] == {'running': 0, 'waiting': 0})
        check('a notification names the job and what happened',
              got['words'][:3] == [{'title': 'Fix it', 'body': 'Done. 2 files changed.'},
                                   {'title': 'Job x', 'body': 'Needs a yes or no from you.'},
                                   {'title': 'Job x', 'body': 'Stopped: No key'}] and got['words'][3] <= 60, str(got['words']))
        size = {'width': 1100, 'height': 700}
        check('the window comes back where it was', got['place']['there'] == {'x': 1600, 'y': 80, **size})
        check('a screen that is gone does not take the window with it', got['place']['gone'] == size)
        check('nor does a title bar above the screen', got['place']['above'] == size)
        check('a first run and a damaged file get the usual size',
              got['place']['first'] == got['place']['broken'] == {'width': 1280, 'height': 820}, str(got['place']))
        check('a window never opens bigger than its screen',
              got['place']['big'] == {'x': 0, 'y': 30, 'width': 1440, 'height': 875}, str(got['place']['big']))
        check('light, dark and nonsense colours are told apart', got['dark'] == [True, False, None, None, None], str(got['dark']))
        check('a switch is remembered, and a damaged file is not the end', got['kept'] is False and got['damaged'] is True)

print()
if failures:
    print(f'{len(failures)} FAILED: ' + '; '.join(failures))
    sys.exit(1)
print('desktop manners: all passed')
