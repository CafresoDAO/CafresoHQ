#!/usr/bin/env python3
"""The desktop installers carry the whole office, and start it without help.

The installers (electron/, built by .github/workflows/desktop-installers.yml)
copy a fixed list of files next to serve.py — electron/app-files.json. The
Docker image has the same kind of list, and it once shipped without the
modules serve.py imports at start, so the container printed
ModuleNotFoundError and exited (docker/Dockerfile says so above its COPY).
An installer with that bug would be worse: a member double-clicks, the
splash spins, and the office never opens on a machine nobody can look at.

So this reads serve.py and every module it reaches, and checks each local
import is in the list. It also checks the launcher's two promises:

  * a port held by some other program is stepped over, and an office that
    is already running is reused rather than started twice;
  * the brain never blocks the office: on Windows Hermes is reported as
    unsupported, on a machine without it as missing, each with a sentence
    that names the way forward, and neither waits for anything.

Run: python3 scripts/test_the_desktop_app_carries_what_the_office_needs.py
"""
import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
failures = []


def check(name, ok, detail=''):
    print(('    ok    ' if ok else '    FAIL  ') + name + (f' — {detail}' if detail and not ok else ''))
    if not ok:
        failures.append(name)


listing = json.loads((ROOT / 'electron' / 'app-files.json').read_text(encoding='utf-8'))
files = set(listing['files'])
dirs = set(listing['dirs'])


def local_module(name):
    top = name.split('.')[0]
    if (ROOT / f'{top}.py').is_file():
        return f'{top}.py'
    if (ROOT / top / '__init__.py').is_file():
        return top
    return None


def imports_of(path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module


# Walk from serve.py through every local module it reaches.
seen, todo, missing = set(), ['serve.py'], []
while todo:
    rel = todo.pop()
    if rel in seen:
        continue
    seen.add(rel)
    paths = [ROOT / rel] if rel.endswith('.py') else sorted((ROOT / rel).glob('*.py'))
    for p in paths:
        for mod in imports_of(p):
            hit = local_module(mod)
            if hit and hit not in seen:
                todo.append(hit)
for rel in sorted(seen):
    if rel not in files and rel not in dirs:
        missing.append(rel)
check('every local module serve.py reaches is in electron/app-files.json',
      not missing, ', '.join(missing))

for rel in sorted(files):
    check(f'{rel} exists', (ROOT / rel).is_file())
for rel in sorted(dirs - {'dist-ui'}):
    check(f'{rel}/ exists', (ROOT / rel).is_dir())
check('the built UI is in the list', 'dist-ui' in dirs)
check('the Hermes bootstrap travels with the office', 'docker/hermes-bootstrap.py' in files)

# serve.py reads these by name from its own folder.
src = (ROOT / 'serve.py').read_text(encoding='utf-8')
for name in ('hq.html', 'graph-viewer.html'):
    check(f'serve.py still reads {name} and the installer carries it', name in src and name in files)

builder = json.loads((ROOT / 'electron' / 'package.json').read_text(encoding='utf-8'))['build']
for key in ('mac', 'win', 'linux'):
    check(f'electron-builder has a {key} target', key in builder)
targets = {t['target'] for k in ('mac', 'win', 'linux') for t in builder[k]['target']}
# The Mac .zip is not something members download: electron-updater on macOS
# can only install an update from a zip, so it rides along for auto-update.
check('the three installers are a dmg, an NSIS exe and an AppImage (plus the Mac update zip)',
      targets == {'dmg', 'zip', 'nsis', 'AppImage'}, str(targets))
check('the Mac update zip is only built for Mac',
      {t['target'] for t in builder['mac']['target']} == {'dmg', 'zip'})
check('the updater is packaged next to main.js', 'updater.js' in builder['files'])
check('updates come from this repo\'s GitHub Releases, as drafts until published',
      any(p.get('provider') == 'github' and p.get('repo') == 'CafresoHQ' and p.get('releaseType') == 'draft'
          for p in builder.get('publish', [])))
froms = {r['from'] for r in builder['extraResources']}
check('the app carries the staged office and its own Python',
      froms == {'app-files', 'python-runtime'}, str(froms))
check('the launcher module is packaged next to main.js', 'launcher.js' in builder['files'])
check('the welcome window is packaged', 'welcome/**' in builder['files'])
for f in ('welcome.html', 'welcome.css', 'welcome.js', 'preload.js'):
    check(f'electron/welcome/{f} exists', (ROOT / 'electron' / 'welcome' / f).is_file())
bg = builder.get('dmg', {}).get('background', '')
check('the Mac disk image has its drag-to-Applications picture',
      bool(bg) and (ROOT / 'electron' / bg).is_file()
      and (ROOT / 'electron' / bg.replace('.png', '@2x.png')).is_file(), bg)

# The welcome page only reaches the app through the bridge, and opens no
# address it was handed: links are looked up by name in main.js.
wjs = (ROOT / 'electron' / 'welcome' / 'welcome.js').read_text(encoding='utf-8')
main_js = (ROOT / 'electron' / 'main.js').read_text(encoding='utf-8')
check('the welcome page has no Node and no raw IPC', 'require(' not in wjs and 'ipcRenderer' not in wjs)
check('the welcome window opens links by name only',
      'WELCOME_LINKS[key]' in main_js and 'openExternal(key' not in main_js)
check('the welcome window runs sandboxed with a preload',
      "path.join(__dirname, 'welcome', 'preload.js')" in main_js and 'sandbox: true' in main_js)

# ── The launcher, run under node ─────────────────────────────────────────────
NODE_CHECK = r"""
const L = require(process.argv[1]);
const out = {};
(async () => {
  // 8787 held by something that is not an office, 8788 free.
  out.stepOver = await L.findOfficePort({ ports: [8787, 8788],
    free: async p => p === 8788, office: async () => false });
  // 8787 held by an office: reuse it.
  out.reuse = await L.findOfficePort({ ports: [8787, 8788],
    free: async () => false, office: async p => p === 8787 });
  out.none = await L.findOfficePort({ ports: [8787],
    free: async () => false, office: async () => false });

  const never = () => { throw new Error('must not spawn'); };
  const win = new L.HermesBrain({ env: { PATH: '' }, platform: 'win32',
    connect: async () => false, spawnFn: never });
  await win.start();
  out.win = [win.state, win.sentence()];

  const bare = new L.HermesBrain({ env: { PATH: '/nonexistent' }, platform: 'linux',
    connect: async () => false, spawnFn: never });
  await bare.start();
  out.missing = [bare.state, bare.sentence()];

  const theirs = new L.HermesBrain({ env: { PATH: '' }, platform: 'darwin',
    connect: async () => true, spawnFn: never });
  await theirs.start();
  out.theirs = [theirs.state, theirs.detail];

  const fs = require('fs'), os = require('os'), path = require('path');
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'hh-'));
  fs.writeFileSync(path.join(home, '.env'), 'API_SERVER_ENABLED=true\nAPI_SERVER_KEY=abc123\n');
  out.keyKept = L.hermesServerKey(home);
  out.keyMade = L.hermesServerKey(path.join(home, 'nope')).length;
  // The welcome window's idea of "ready" must be the front desk's own.
  const src = require('fs').readFileSync(process.argv[2], 'utf8');
  const start = src.indexOf('const candidateReady = (d) => {');
  const end = src.indexOf('\n};', start) + 3;
  const FRONT_DESK = { openrouter: { cloud: true }, groq: { cloud: true }, 'gemini-api': { cloud: true },
                       'claude-code': {}, codex: {}, gemini: {}, ollama: {}, lmstudio: {}, hermes: {} };
  const candidateReady = new Function('FRONT_DESK', src.slice(start, end) + '\nreturn candidateReady;')(FRONT_DESK);
  const cases = [];
  const dets = [{}, { installed: true }, { installed: true, probeError: 'x' }, { installed: true, version: 'reachable' },
                { installed: true, version: 'gateway up' }, { authenticated: true }, { installed: true, authenticated: true }];
  for (const id of Object.keys(FRONT_DESK)) for (const detect of dets) {
    const d = { id, detect };
    if (!!candidateReady(d) !== L.driverReady(d)) cases.push(`${id} ${JSON.stringify(detect)}`);
  }
  out.disagree = cases;
  out.brains = L.brainsFromDrivers({ drivers: [
    { id: 'claude-code', detect: { installed: true } },
    { id: 'ollama', detect: { installed: true, version: '' } },
    { id: 'groq', detect: { installed: true, authenticated: false } },
    { id: 'openrouter', detect: { installed: true, authenticated: true } } ] });
  out.unknown = L.brainsFromDrivers(null);
  out.desktop = L.linuxDesktopEntry({ appImage: '/home/a b/Cafreso$HQ.AppImage', icon: 'cafresohq', hidden: true });
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack); process.exit(1); });
"""

node = shutil.which('node')
if not node:
    check('node is available to run the launcher checks', False)
else:
    r = subprocess.run([node, '-e', NODE_CHECK, str(ROOT / 'electron' / 'launcher.js'),
                        str(ROOT / 'modals' / 'hire.jsx')],
                       capture_output=True, text=True, timeout=60)
    check('the launcher checks ran', r.returncode == 0, r.stderr[-400:])
    if r.returncode == 0:
        o = json.loads(r.stdout.strip().splitlines()[-1])
        check('a port another program holds is stepped over',
              o['stepOver'] == {'port': 8788, 'existing': False}, str(o['stepOver']))
        check('an office already running is reused, not doubled',
              o['reuse'] == {'port': 8787, 'existing': True}, str(o['reuse']))
        check('no usable port is said, not guessed', o['none'] is None)
        check('on Windows Hermes is unsupported and the sentence names the other brains',
              o['win'][0] == 'unsupported' and 'Claude Code' in o['win'][1] and 'Settings' in o['win'][1],
              str(o['win']))
        check('without Hermes the office goes on and says where to pick a brain',
              o['missing'][0] == 'missing' and 'Settings' in o['missing'][1], str(o['missing']))
        check('a gateway someone else started is used, not started again',
              o['theirs'] == ['running', 'already running'], str(o['theirs']))
        check('an existing gateway key is reused', o['keyKept'] == 'abc123')
        check('a missing gateway key is made fresh on this machine', o['keyMade'] == 48)
        check('the welcome window calls a brain ready exactly when the front desk does',
              o['disagree'] == [], '; '.join(o['disagree'][:5]))
        names = {b['id']: b['ready'] for b in o['brains']}
        check('a CLI the office found is ready, a daemon that is not answering is not',
              names.get('claude-code') is True and names.get('ollama') is False, str(names))
        check('a cloud key is only listed when one is already set; nobody is asked for one',
              'groq' not in names and names.get('openrouter') is True, str(names))
        check('when the office cannot be asked, nothing is claimed either way',
              all(b['ready'] is None for b in o['unknown']) and o['unknown'], str(o['unknown'])[:200])
        check('the Linux menu entry quotes the AppImage path and starts hidden at sign-in',
              'Exec="/home/a b/Cafreso\\$HQ.AppImage" --hidden %U' in o['desktop'], o['desktop'])

if failures:
    print(f'\n{len(failures)} FAILED')
    sys.exit(1)
print('\nall checks passed')
