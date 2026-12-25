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
from server_source import server_source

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
src = server_source()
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

# The welcome page only reaches the app through the bridge.
wjs = (ROOT / 'electron' / 'welcome' / 'welcome.js').read_text(encoding='utf-8')
pre = (ROOT / 'electron' / 'welcome' / 'preload.js').read_text(encoding='utf-8')
main_js = (ROOT / 'electron' / 'main.js').read_text(encoding='utf-8')
check('the welcome page has no Node and no raw IPC', 'require(' not in wjs and 'ipcRenderer' not in wjs)
check('the welcome window cannot open addresses at all', 'open:' not in pre and 'welcome:open\'' not in main_js)
check('the welcome window leaves choosing an AI to the office, which can test it', 'brains' not in wjs + pre)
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

  // The office's Hermes and the member's own (~/.hermes) are kept apart.
  const old = path.join(home, 'member'), data = path.join(home, 'data');
  fs.mkdirSync(old);
  fs.writeFileSync(path.join(old, '.env'), 'OPENROUTER_API_KEY=one\nANTHROPIC_API_KEY=theirs\nAPI_SERVER_KEY=theirs\n');
  fs.writeFileSync(path.join(old, 'config.yaml'), '_config_version: 61\nmodel:\n  default: a/b\n  provider: openrouter\nterminal:\n  backend: local\n');
  fs.writeFileSync(path.join(old, 'state.db'), 'theirs');
  const was = fs.readdirSync(old).map(f => f + fs.readFileSync(path.join(old, f), 'utf8')).join();
  delete process.env.HERMES_HOME; delete process.env.HERMES_API_PORT;
  const mine = L.hermesHome(data), files = d => fs.readdirSync(d).sort();
  L.adoptOldHermes({ home: mine, before: true, old });
  out.apart = { home: path.relative(data, mine), files: files(mine), env: fs.readFileSync(path.join(mine, '.env'), 'utf8'),
    model: fs.readFileSync(path.join(mine, 'model.yaml'), 'utf8'),
    untouched: was === fs.readdirSync(old).map(f => f + fs.readFileSync(path.join(old, f), 'utf8')).join() };
  fs.writeFileSync(path.join(mine, '.env'), 'changed');
  L.adoptOldHermes({ home: mine, before: true, old });
  out.apart.once = fs.readFileSync(path.join(mine, '.env'), 'utf8');
  L.adoptOldHermes({ home: path.join(home, 'fresh'), before: false, old });
  out.apart.fresh = files(path.join(home, 'fresh'));
  out.hermesPort = [await L.findHermesPort('k', { from: 8642, taken: async () => false, ours: async () => false }),
    await L.findHermesPort('k', { from: 8642, taken: async p => p === 8642, ours: async () => false }),
    await L.findHermesPort('k', { from: 8642, taken: async () => true, ours: async () => true })];
  out.desktop = L.linuxDesktopEntry({ appImage: '/home/a b/Cafreso$HQ.AppImage', icon: 'cafresohq', hidden: true });

  out.adhoc = L.signedByATeam('Identifier=com.cafreso.hq\nSignature=adhoc\nTeamIdentifier=not set\n');
  out.signed = L.signedByATeam('Identifier=com.cafreso.hq\nTeamIdentifier=ABCDE12345\n');
  out.unread = L.signedByATeam('');
  const rel = ['mac-arm64.zip', 'mac-arm64.dmg', 'mac-x64.dmg'].map(n => (
    { url: new URL(`https://example.test/CafresoHQ-1.2.0-${n}`), info: { sha512: 'x' } }));
  out.dmgs = ['arm64', 'x64', 'ia32'].map(a => String((L.diskImageFor(rel, a) || {}).url || '').split('/').pop());
  const entry = (appImage, hidden) => L.linuxDesktopEntry({ appImage, icon: 'cafresohq', hidden });
  out.moved = [false, true].every(h =>
    L.repointDesktopEntry(entry('/a/CafresoHQ-1.0.1.AppImage', h), '/a b/$&.AppImage') === entry('/a b/$&.AppImage', h));
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.stack); process.exit(1); });
"""

node = shutil.which('node')
if not node:
    check('node is available to run the launcher checks', False)
else:
    r = subprocess.run([node, '-e', NODE_CHECK, str(ROOT / 'electron' / 'launcher.js')],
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
        a = o['apart']
        check('the office\'s Hermes has its own folder', a['home'] == 'hermes', a['home'])
        check('an older office brings its own keys and model, and nothing else',
              a['files'] == ['.env', 'model.yaml'] and a['env'] == 'OPENROUTER_API_KEY=one\n'
              and a['model'] == 'model:\n  default: a/b\n  provider: openrouter\n', str(a))
        check('the member\'s own Hermes folder is only read', a['untouched'])
        check('that happens once', a['once'] == 'changed', a['once'])
        check('a new office takes no keys it was not given', a['fresh'] == [], str(a['fresh']))
        check('a Hermes on the usual port that is not ours is left alone, one that is ours is used',
              o['hermesPort'] == [8642, 8643, 8642], str(o['hermesPort']))
        check('a gateway someone else started is used, not started again',
              o['theirs'] == ['running', 'already running'], str(o['theirs']))
        check('an existing gateway key is reused', o['keyKept'] == 'abc123')
        check('a missing gateway key is made fresh on this machine', o['keyMade'] == 48)
        check('the Linux menu entry quotes the AppImage path and starts hidden at sign-in',
              'Exec="/home/a b/Cafreso\\$HQ.AppImage" --hidden %U' in o['desktop'], o['desktop'])
        check('a Mac app updates itself only when Apple knows its maker',
              (o['adhoc'], o['signed'], o['unread']) == (False, True, False), str(o))
        check('each kind of Mac is offered its own disk image',
              o['dmgs'] == ['CafresoHQ-1.2.0-mac-arm64.dmg', 'CafresoHQ-1.2.0-mac-x64.dmg', ''], str(o['dmgs']))
        check('after an update the Linux menu entries open the new file', o['moved'])

if failures:
    print(f'\n{len(failures)} FAILED')
    sys.exit(1)
print('\nall checks passed')
