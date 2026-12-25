#!/usr/bin/env python3
"""Putting an app online from the office, with the member's own `icp` tool.

A project in the person's folder is put on a test network that runs on this
computer, started with the Internet Computer's own tool (@icp-sdk/icp-cli) and
an identity made for the test. Nothing touches mainnet.

What must hold:
  · the office lists what can go online from the person's folders, and says why a thing cannot
  · a project still in a coworker's room is listed and is not put online from there
  · "Put online" asks the publish door first; a no leaves nothing online
  · after a yes the member's own tool puts it online: it has an address, its parts, and cycles that can be read
  · without the tool the office says so, with the steps, and does nothing

When the `icp` tool is not on this computer the same checks run against a small
stand-in for it, and the last line says so.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                      # noqa: E402

FAILS = []
PORT = int(os.environ.get('CAFRESOHQ_TEST_ICP_PORT2', '8940'))
NETWORK = os.environ.get('CAFRESOHQ_TEST_ICP_NETWORK', 'v16.1.0-2026-12-11-03-25')
EMPTY_WASM = b'\x00asm\x01\x00\x00\x00'          # the smallest program there is: it installs and does nothing

STAND_IN = r'''#!/usr/bin/env python3
# A stand-in for the icp tool: the few answers the office reads, in the tool's own shapes.
import json, os, sys
a = sys.argv[1:]
ids = os.path.join(os.getcwd(), '.icp', 'cache', 'mappings', 'local.ids.json')
if a[:2] == ['identity', 'default']:
    print('me')
elif a[:1] == ['deploy']:
    assert '--json' in a and '--identity' in a and '-y' not in a
    os.makedirs(os.path.dirname(ids), exist_ok=True)
    json.dump({'app': 'uxrrr-q7777-77774-qaaaq-cai'}, open(ids, 'w'))
    print(json.dumps({'canisters': [{'name': 'app', 'canister_id': 'uxrrr-q7777-77774-qaaaq-cai', 'url': 'http://uxrrr-q7777-77774-qaaaq-cai.localhost:8940/'}]}))
elif a[:2] == ['canister', 'status']:
    print(json.dumps({'id': a[2], 'status': 'Running', 'cycles': '1_990_000_000_000', 'idle_cycles_burned_per_day': '900_000_000',
                      'settings': {'freezing_threshold': '2_592_000'}}))
else:
    sys.exit(2)
'''


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


class Asks(object):
    def __init__(self):
        self.entries, self.say = [], True

    def new(self, payload):
        e = dict(payload, id='ce_%d' % len(self.entries), decision=None, reason='', event=threading.Event())
        self.entries.append(e)
        say = self.say

        def go():
            time.sleep(0.15)
            e['decision'] = 'allow' if say else 'deny'
            e['event'].set()
        threading.Thread(target=go, daemon=True).start()
        return e

    def drop(self, aid):
        pass


class Rooms(object):
    """Stands in for the rooms piece: one room that holds a project."""

    def __init__(self, folder):
        self.folder = folder

    def all(self, kernel):
        return [{'id': 'room_aaaaaaaaaaaa', 'state': 'ready'}]

    def path(self, kernel, rid):
        return self.folder


def one(k, name, fresh=False):
    out = k.call('GET', '/cos/chain/online', {'fresh': '1'} if fresh else {})[1]
    return next((a for a in out['apps'] if a['name'] == name), None), out


def settle(k, name, wait=240):
    end = time.time() + wait
    while time.time() < end:
        app, _ = one(k, name)
        if app and app['state'] not in ('waiting', 'going_online'):
            return app
        time.sleep(0.3)
    return app


def events(k, kind):
    return [e for e in k.bus.recent(limit=300) if e['kind'] == kind]


def main(tmp, icp):
    projects = os.path.join(tmp, 'Projects')
    proj = os.path.join(projects, 'ckUNI tracker')
    old = os.path.join(projects, 'Old board')
    room = os.path.join(tmp, 'room', 'Website')
    for d in (proj, old, room):
        os.makedirs(d)
    manifest = ('canisters:\n  - name: app\n    build:\n      steps:\n        - type: pre-built\n          path: app.wasm\n'
                'networks:\n  - name: local\n    mode: managed\n    version: %s\n    gateway:\n      port: %d\n' % (NETWORK, PORT))
    for d in (proj, room):
        with open(os.path.join(d, 'icp.yaml'), 'w') as f:
            f.write(manifest)
        with open(os.path.join(d, 'app.wasm'), 'wb') as f:
            f.write(EMPTY_WASM)
    with open(os.path.join(old, 'dfx.json'), 'w') as f:
        f.write('{"canisters": {}}')

    real = bool(icp)
    home = os.path.join(tmp, 'icp-home')
    os.makedirs(home)
    path_before = os.environ.get('PATH', '')
    if real:
        had = os.path.expanduser('~/.local/share/icp-cli/pkg')
        if os.path.isdir(had):
            os.symlink(had, os.path.join(home, 'pkg'))
        tool_dir = os.path.dirname(icp)
    else:
        tool_dir = os.path.join(tmp, 'bin')
        os.makedirs(tool_dir)
        icp = os.path.join(tool_dir, 'icp')
        with open(icp, 'w') as f:
            f.write(STAND_IN)
        os.chmod(icp, os.stat(icp).st_mode | stat.S_IEXEC)
    os.environ.update(ICP_HOME=home, CAFRESOHQ_ICP_ENVIRONMENT='local', DO_NOT_TRACK='1', NO_COLOR='1')

    def tool(args, cwd=proj, timeout=240):
        p = subprocess.run([icp] + args, cwd=cwd, env=dict(os.environ, PATH=tool_dir + os.pathsep + path_before), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout)
        if p.returncode:
            raise RuntimeError('icp %s: %s' % (' '.join(args[:3]), (p.stderr or p.stdout)[-500:]))
        return p.stdout

    asks = Asks()
    k = cos.Kernel(os.path.join(tmp, 'state'), cos.Office(new_approval=asks.new, drop_approval=asks.drop, allowed_dirs=lambda: [projects])).load(('doors', 'chain'))
    k.pieces['rooms'] = Rooms(room)
    started = False
    try:
        # without the tool
        os.environ['PATH'] = os.path.join(tmp, 'nothing-here')
        app, out = one(k, 'ckUNI tracker', fresh=True)
        check('without the icp tool the office says so, with the steps', not out['tool']['ok'] and 'not on this computer' in out['tool']['why'] and len(out['tool']['steps']) == 2)
        check('the project is still listed, and cannot go online yet', app is not None and app['state'] == 'not_online' and not app['can'] and app['why'])
        check('and pressing the button is turned down in a sentence', k.call('POST', '/cos/chain/online/%s/put-online' % app['id'])[0] == 409)

        # the member installs the tool, signs in, and starts a test network
        os.environ['PATH'] = tool_dir + os.pathsep + path_before
        if real:
            tool(['identity', 'new', 'me', '--storage', 'plaintext', '--output-seed', os.path.join(tmp, 'seed')], cwd=tmp)
            tool(['identity', 'default', 'me'], cwd=tmp)
            tool(['network', 'start', '-d'])
            started = True
        app, out = one(k, 'ckUNI tracker', fresh=True)
        check('with the tool signed in, the office knows who will put things online', out['tool']['ok'] and out['tool']['who'] == 'me' and out['network'] == 'test')
        check('the project in the person\'s folder can go online', app['can'] and app['state'] == 'not_online' and app['where'] == 'In your folder Projects')
        older, _ = one(k, 'Old board')
        check('a project for the older tool is listed and explained, not run', older is not None and not older['can'] and 'older dfx tool' in older['why'])
        in_room, _ = one(k, 'Website')
        check('a project in a coworker\'s room is listed with its room', in_room is not None and in_room['state'] == 'in_a_room' and in_room['room'] == 'room_aaaaaaaaaaaa' and not in_room['can'])
        check('and is not put online from there', k.call('POST', '/cos/chain/online/%s/put-online' % in_room['id'])[0] == 409 and not asks.entries)

        # a no
        asks.say = False
        st, got = k.call('POST', '/cos/chain/online/%s/put-online' % app['id'])
        check('Put online answers at once and waits for a yes', st == 202 and got['app']['state'] == 'waiting')
        app = settle(k, 'ckUNI tracker')
        door = asks.entries[-1]
        check('the door was a publish door that names the app and who signs', door['tool'] == 'door:publish' and door['summary'] == 'Put ckUNI tracker online' and '"me"' in door['input']['detail'])
        check('a no leaves nothing online and is not called a failure', app['state'] == 'not_online' and not app['parts'] and not app['error'] and not events(k, 'app.put_online'))
        check('the office says it did not go online', len(events(k, 'app.not_online')) == 1)
        check('no part of it exists on the network', not os.path.exists(os.path.join(proj, '.icp', 'cache', 'mappings', 'local.ids.json')))

        # a yes
        asks.say = True
        st, got = k.call('POST', '/cos/chain/online/%s/put-online' % app['id'])
        check('a second press while it waits is turned down', k.call('POST', '/cos/chain/online/%s/put-online' % app['id'])[0] == 409)
        app = settle(k, 'ckUNI tracker')
        check('after the yes it is online', app['state'] == 'online' and app['parts'] == ['app'])
        if app['state'] != 'online':
            print('       ', app.get('error'))
        check('it has an address', app['address'].startswith('http') and app['at'] > 0)
        put = events(k, 'app.put_online')
        check('the office says so, once', len(put) == 1 and put[0]['text'] == 'ckUNI tracker is online.' and put[0]['data'].get('address') == app['address'])
        app, _ = one(k, 'ckUNI tracker', fresh=True)
        c = app['cycles'] or {}
        check('its cycles are read with the member\'s own tool, in words', c.get('amount', 0) > 10 ** 11 and c.get('days') is not None and 'cycles' in c.get('text', ''))
        check('healthy cycles raise no warning', not c.get('low') and not events(k, 'app.cycles_low'))
        if real:
            status = json.loads(tool(['canister', 'status', 'app', '-e', 'local', '--json']))
            check('the tool itself agrees it is there and running', status['status'] == 'Running' and status['id'] in app['address'])
        check('the button now offers the next version', app['can'])
    finally:
        k.shutdown()
        if started:
            try:
                tool(['network', 'stop'], timeout=60)
            except Exception as e:                          # noqa: BLE001
                print('  (the test network did not stop cleanly: %s)' % e)
        os.environ['PATH'] = path_before
    return 'the real icp tool and a test network on this computer' if real else 'a stand-in for the icp tool (the tool is not on this computer)'


def low_cycles():
    from cos import chain_online
    v = chain_online.cycles_view(600 * 10 ** 9, 15 * 10 ** 9, 30, 'Cycles calculator')
    check('cycles close to running dry are a warning in words', v['low'] and v['days'] == 10 and 'about 10 days before Cycles calculator stops' in v['text'])
    v = chain_online.cycles_view(100 * 10 ** 9, 15 * 10 ** 9, 30, 'it')
    check('under the reserve it says to add cycles now', v['low'] and v['days'] == 0 and 'Add cycles now' in v['text'])


if __name__ == '__main__':
    found = shutil.which('icp') or next((p for p in [os.environ.get('CAFRESOHQ_TEST_ICP', ''), '/tmp/chain-tools/icp/node_modules/.bin/icp'] if p and os.path.isfile(p)), '')
    if os.environ.get('CAFRESOHQ_TEST_STAND_IN'):
        found = ''
    with tempfile.TemporaryDirectory() as tmp:
        ran = main(tmp, found)
    low_cycles()
    print('ran against %s' % ran)
    print('%d FAILED' % len(FAILS) if FAILS else 'all passed')
    sys.exit(1 if FAILS else 0)
