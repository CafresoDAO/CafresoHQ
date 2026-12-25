#!/usr/bin/env python3
"""A coworker with computer access is told what the computer is, and only what is true.

The words come from the machine (OsTools.about), so they follow what is installed,
what the person allowed, and whether full control is there. Also: opening things
on the desktop, and who on the team is told that there is a computer at all.

Run: python3 scripts/test_a_coworker_knows_what_computer_it_has.py
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
import os_tools                                                                  # noqa: E402
import test_a_coworker_uses_the_computer_inside_the_lines as inside              # noqa: E402
from test_a_trusted_coworker_has_full_control_of_the_desktop import Desk, StandIn  # noqa: E402

FAILS = []


def check(label, cond, detail=''):
    print(f'  {"ok  " if cond else "FAIL"}  {label}' + (f' — {str(detail)[:700]}' if not cond else ''))
    if not cond:
        FAILS.append(label)


def words(base):
    home, state = base / 'home', base / 'state'
    (home / 'Workspace').mkdir(parents=True)
    state.mkdir()
    os.environ['HOME'] = str(home)
    os.environ.pop('DISPLAY', None)
    door = StandIn()
    call = Desk(home, state, door)
    T = call.T

    print('what it is told')
    door.up = False
    said = T.about('Mika')
    check('which computer this is', os_tools.machine() in said and 'real computer' in said, said)
    check('what is installed', 'python3' in said, said)
    check('nothing that is not', 'dfx' not in said or shutil.which('dfx'), said)
    check('that there is no root, where there is none', 'no root' in said and 'run_as_root' not in said, said)
    check('nothing about a screen it cannot reach', 'open_on_desktop' not in said, said)
    check('short enough for every brain', len(said) < 2000, len(said))
    door.up = True
    said = T.about('Mika')
    check('that full control is there to ask for', 'run_as_root' in said and 'asked first' in said and 'no root' not in said, said)
    call('run_as_root', command='id', answer='allow')
    check('that it has it, once the person said yes', 'said yes to you' in T.about('Mika'), T.about('Mika'))
    check('and only that coworker', 'said yes to you' not in T.about('Theo') and 'said yes to you' not in T.about(''))
    (state / 'os-policy.json').write_text('{"root": "ask"}')
    check('not when the owner wants to be asked every time', 'said yes to you' not in T.about('Mika'))
    (state / 'os-policy.json').write_text('{"root": "off", "packages": "off"}')
    said = T.about('Mika')
    check('nothing about what the owner switched off', 'run_as_root' not in said and 'install_package' not in said, said)
    (state / 'os-policy.json').unlink()
    check('a job on Home hears it too', os_tools.machine() in T.for_jobs() and 'python3' in T.for_jobs())

    print('opening things on the desktop')
    apps, own = base / 'apps', base / 'own'
    apps.mkdir()
    own.mkdir()
    entry = '[Desktop Entry]\nType=Application\nName={}\nExec=true %U\n{}\n'
    (apps / 'files.desktop').write_text(entry.format('Files', ''))
    (apps / 'daemon.desktop').write_text(entry.format('Daemon', 'NoDisplay=true'))
    (apps / 'mouse.desktop').write_text(entry.format('Mouse', 'Categories=XFCE;Settings;'))
    (apps / 'broken.desktop').write_text('not a launcher')
    (apps / 'old.desktop').write_text(entry.format('Old', ''))
    (own / 'old.desktop').write_text(entry.format('Old', 'NoDisplay=true'))
    found = os_tools.desktop_apps((own, apps))
    check('the apps in the menu, hidden ones left out', list(found) == ['Files'], found)

    check('not offered without a screen', 'open_on_desktop' not in [t['name'] for t in T.listing()])
    check('and refused', 'cannot reach a desktop' in call('open_on_desktop', url='https://cafreso.com')['result'])
    bin_ = base / 'bin'
    bin_.mkdir()
    ran = base / 'ran'
    (bin_ / 'gio').write_text(f'#!/bin/sh\n{{ echo "$@"; env; }} > {ran}\n')
    (bin_ / 'gio').chmod(0o755)
    os.environ.update(DISPLAY=':9', PATH=f'{bin_}:{os.environ["PATH"]}', CAFRESOHQ_API_KEY='OFFICE-KEY')
    os_tools.desktop_apps, real = (lambda: found), os_tools.desktop_apps
    try:
        check('offered with one, and its apps named', 'Apps: Files.' in T.about('Mika'), T.about('Mika'))
        r = call('open_on_desktop', app='files')
        check('it always asks', r['asked'] and 'Open Files' in r['asked']['summary'] and not ran.exists(), r)
        r = call('open_on_desktop', app='files', answer='allow')
        check('a yes opens it', ran.read_text().startswith(f'launch {found["Files"]}\n') and not r['failed'], r)
        check("without the office's key", 'OFFICE-KEY' not in ran.read_text() and 'DISPLAY=:9' in ran.read_text())
        check('an app that is not there names those that are', 'There are: Files' in call('open_on_desktop', app='Gimp')['result'])
        ws = home / 'Workspace'
        for name in ('plan.md', 'page.html', 'run.sh', 'x.desktop'):
            (ws / name).write_text('hello')
        check('a document', call('open_on_desktop', path='plan.md', answer='allow')['failed'] is False
              and ran.read_text().startswith(f'open {(ws / "plan.md").resolve()}\n'))
        for name in ('page.html', 'run.sh', 'x.desktop', 'missing.md'):
            check(f'not {name}', call('open_on_desktop', path=name)['failed'])
        (ws / 'link.md').symlink_to(ws / 'run.sh')
        check('nor one behind a friendly name', call('open_on_desktop', path='link.md')['failed'])
        check('nor a private folder', 'private' in call('open_on_desktop', path='~/.ssh')['result'])
        check('nor an address that is not a web page', call('open_on_desktop', url='file:///etc/passwd')['failed'])
        check('one thing at a time', call('open_on_desktop', app='Files', path='plan.md')['failed'])
    finally:
        os_tools.desktop_apps = real


# The page's own runtime with a canned brain, from the neighbouring test.
ASKS = '''
globalThis.__tools = TOOL; globalThis.__done = [];
async function brief(agent, peers = [], tools = TOOL) {
  globalThis.__tools = tools;
  let system = '';
  globalThis.__brain = async (req) => { system = String(req.system); if (req.onToken) req.onToken('Done.', 'Done.'); return 'Done.'; };
  await HQ.agentStream({ id: 'a', name: 'Mika', role: 'Coder', tools: [], model: 'ollama:t', color: '#c33', ...agent },
                       'do it', () => {}, { chat: [], cwd: '/p', peers });
  return system;
}
async function newest(agent, chat) {
  globalThis.__tools = TOOL;
  let said = '';
  globalThis.__brain = async (req) => { said = String(req.messages[req.messages.length - 1].content); if (req.onToken) req.onToken('Done.', 'Done.'); return 'Done.'; };
  await HQ.agentStream({ id: 'a', name: 'Mika', role: 'Coder', tools: [], model: 'ollama:t', color: '#c33', ...agent },
                       'run ls', () => {}, { chat, cwd: '/p' });
  return said;
}
const refused = [{ id: '1', from: 'user', text: 'run ls' }, { id: '2', from: 'agent', name: 'Mika · Coder', text: "I can't run commands." }];
const used = [...refused, { id: '3', from: 'agent', name: 'Mika · Coder', text: 'Here.', visits: [{ name: 'COMPUTER', arg: 'run_command', body: 'a.txt' }] }];
const other = [{ id: '4', from: 'agent', name: 'Theo · Builder', text: "I can't run commands." }];
async function front(agents) {
  let system = '';
  globalThis.__brain = async (req) => { system = String(req.system); if (req.onToken) req.onToken('Done.', 'Done.'); return 'Done.'; };
  await HQ.ceoStream('run ls', () => {}, { agents });
  return system;
}
const team = [{ id: 'b', name: 'Theo', role: 'Builder', elevated: true }, { id: 'c', name: 'Ana', role: 'Writer' }];
console.log(JSON.stringify({
  on: await brief({ elevated: true }), plain: await brief({ elevated: true }, [], []),
  codex: await brief({ elevated: true, model: 'codex:x' }, [], []),
  junior: await brief({}, team), nowhere: await brief({}, team, []), boss: await front(team), alone: await front([team[1]]), empty: await front([]),
  granted: await newest({ elevated: true }, refused), usedIt: await newest({ elevated: true }, used),
  others: await newest({ elevated: true }, other), without: await newest({}, refused) }));
'''


def office():
    print('who on the team hears it')
    if not shutil.which('node') or not (ROOT / 'node_modules/esbuild').is_dir():
        print('  skip  needs node and npm install')
        return
    harness = inside.HARNESS.replace(
        "computerTools: async", "computerAbout: async (who) => 'ABOUT-THE-COMPUTER for ' + who,\n  computerTools: async")
    harness = harness[:harness.index('const on = await go(')] + ASKS
    with tempfile.TemporaryDirectory() as tmp:
        script = pathlib.Path(tmp, 'h.mjs')
        script.write_text(harness, 'utf-8')
        p = subprocess.run(['node', str(script), str(ROOT), tmp], capture_output=True, text=True, timeout=60)
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return check('the page runs', False, p.stderr[-600:])
    check('a coworker with access gets the words of the machine, in its name', 'ABOUT-THE-COMPUTER for Mika' in r['on'], r['on'][-900:])
    check('no brain is told it is Claude Code', 'Claude Code' not in r['on'] + r['plain'] + r['codex'])
    check('without computer tools it is pointed at the ones it has', 'BASH tools below' in r['plain'], r['plain'][-900:])
    check('and a command-line brain at its own', 'your own built-in tools' in r['codex'], r['codex'][-900:])
    check('one without access knows the computer exists', 'real Linux computer' in r['junior'] and 'ABOUT-' not in r['junior'], r['junior'][-900:])
    check('and who has it', 'can go to them: Theo.' in r['junior'], r['junior'][-900:])
    check('the chief of staff hands computer work to who can do it',
          'is done by Theo' in r['boss'] and '[HANDOFF_TO: Theo]' in r['boss'], r['boss'][-900:])
    check('and says how to allow it when nobody can', 'nobody has it yet' in r['alone'] and 'File & shell access' in r['alone'], r['alone'][-900:])
    check('and says nothing of it in an empty office', 'COMPUTER WORK' not in r['empty'])
    check('one who refused before it was given access is told that is out of date',
          'You have computer access now' in r['granted'] and r['granted'].startswith('run ls'), r['granted'])
    check('and only then', not any('access now' in r[k] for k in ('usedIt', 'others', 'without')))
    check('but not where there is none', 'real Linux computer' not in r['nowhere'])


def main():
    if sys.platform != 'linux':
        print('  skip: the computer tools are for Linux')
        return 0
    with tempfile.TemporaryDirectory(prefix='knows-') as d:
        words(pathlib.Path(d).resolve())
    office()
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
