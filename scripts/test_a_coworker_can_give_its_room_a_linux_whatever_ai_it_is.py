#!/usr/bin/env python3
"""On a computer whose rooms are only copies of a project, a coworker can ask
for a Cafreso Linux, and gets one only with the person's yes.

Every AI can: the office's own loop has the tools, and Claude Code and Codex
reach the same ones through os_mcp.py. The Linux itself is stood in for here;
scripts/linux_rooms_for_real.py tries the real one on every system.

Run: python3 scripts/test_a_coworker_can_give_its_room_a_linux_whatever_ai_it_is.py
"""
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import rooms_test_kit as kit_mod                                # noqa: E402
from cos import linux, rooms, runtime_hands as hands            # noqa: E402

check = kit_mod.check
TOP = tempfile.mkdtemp(prefix='cafreso-hands-')
os.environ['CAFRESOHQ_LINUX_HOME'] = os.path.join(TOP, 'engine')


class Host(linux.Here):
    needs = 'It needs something first'
    broken = ''

    def missing(self):
        return self.needs

    def mend(self):
        self.needs = ''
        return ''


def build(self):
    if self.host.broken:
        raise linux.NotDone(self.host.broken)
    self._say('Building Cafreso Linux')
    time.sleep(0.3)
    (linux.home() / 'ready').write_text(linux.IMAGE)


def start(self, room, image):
    was = room in self.on
    self.on[room] = True
    return not was


ran = []
linux._host = Host
linux.Linux._build = build
linux.Linux.start = start
linux.Linux.stop = lambda self, room: self.on.pop(room, None)
linux.Linux.drop = linux.Linux.stop
linux.Linux.programs = lambda self, room: 0
linux.Linux.cut = lambda self, room, seq: 'cut:%d' % seq
linux.Linux.back = lambda self, room, seq: ran.append(('back', seq))
linux.Linux.close = lambda self: None


def run(self, room, command, env, timeout, stop=None, frozen=None):
    ran.append((room, command, env, timeout))
    return {'code': 0, 'out': 'ran ' + command}


linux.Linux.run = run

os.environ['LC_ALL'] = 'en_US.UTF-8'        # as on a Mac; a room has only its own
kit = kit_mod.Kit(TOP)
k = kit.kernel('')
k.office.scheme = lambda: 'http'
rs = rooms._of(k)
os.environ['CAFRESO_ROOM_KIND'] = 'folder'
project = kit.project()
rid = rooms.make(k, project, job='job_1', coworker='Mara')['id']
os.environ['CAFRESO_ROOM_KIND'] = 'linux'

print('A coworker with the office\'s own loop')
have = hands.tools(k, rid)
check('it can ask for one, and is not told it has one', set(have) == {'room_command', 'start_linux'}
      and hands.LINUX not in have['room_command'][0]['function']['description'], have)
kit.asks.next = False
said = have['start_linux'][1]({})
check('a no is passed on, and it is told to go on without', 'no Cafreso Linux' in said and 'Do not ask again' in said, said)
check('nothing was set up', not rs.linux.ready() and rs.linux.setup['state'] == 'idle')
card = str(kit.asks.entries[-1])
check('the card says what it is, and that the system asks too',
      'Set up Cafreso Linux on this computer' in card and 'your other files' in card and 'password' in card, card)

rs.linux.host.broken = 'it needs 12 GB of free disk space, and there is 3 GB'
kit.asks.next = True
said = have['start_linux'][1]({})
check('what went wrong is said in words', 'It needs 12 GB of free disk space' in said, said)
check('the room is still a copy that works', rooms.get(k, rid)['kind'] == 'folder')
rs.linux.host.broken = ''

print('Claude Code or Codex, through os_mcp.py')


class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        k.handle(self, 'GET')

    def do_POST(self):
        k.handle(self, 'POST')

    def log_message(self, *a):
        pass


web = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Web)
threading.Thread(target=web.serve_forever, daemon=True).start()
kit.port = web.server_address[1]
stop = threading.Event()
working = [(rid, stop)]
hands.mount(k, lambda jid: working[0] if jid == 'job_1' else None)
hands._WAIT_S = 0.2                         # so the waiting is walked through too
spec = hands.spec(k, 'job_1', 'Mara', project)
check('no key in what goes on a command line', 'KEY' not in json.dumps(spec), spec)
p = subprocess.Popen([spec['command'], *spec['args']], env=dict(os.environ, **spec['env']), text=True, stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE)


def rpc(method, params=None, n=[0]):
    n[0] += 1
    p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': n[0], 'method': method, 'params': params or {}}) + '\n')
    p.stdin.flush()
    while True:
        got = json.loads(p.stdout.readline())
        if got.get('id') == n[0]:
            return got.get('result') or got


check('it is told where it works', 'room_command' in rpc('initialize')['instructions'])
names = [t['name'] for t in rpc('tools/list')['tools']]
check('it has the same two tools', sorted(names) == ['room_command', 'start_linux'], names)
kit.asks.next = True
got = rpc('tools/call', {'name': 'start_linux', 'arguments': {}})
check('it asks, waits for the yes and the set-up, and is told', 'Your room is ready' in got['content'][0]['text'] and not got['isError'], got)
check('the same room is a Linux computer now', rooms.get(k, rid)['kind'] == 'linux' and k.call('GET', '/cos/rooms')[1]['can']['kind'] == 'linux')
got = rpc('tools/call', {'name': 'room_command', 'arguments': {'command': 'make test', 'timeout': 99999}})
check('its commands run in it, within limits', 'ran make test' in got['content'][0]['text'] and ran[-1][:2] == (rid, 'make test') and ran[-1][3] == 1800, got)
check('as root there, with nothing of the office', ran[-1][2]['HOME'] == '/root' and ran[-1][2]['CAFRESO_SHARED'] == '/shared'
      and not any('proxy' in e.lower() or 'KEY' in e for e in ran[-1][2]), ran[-1][2])
check('in the language it has, not this computer\'s', ran[-1][2]['LC_ALL'] == 'C.UTF-8', ran[-1][2])
check('there is nothing left to ask for', [t['name'] for t in rpc('tools/list')['tools']] == ['room_command'])
working[0] = None
got = rpc('tools/call', {'name': 'room_command', 'arguments': {'command': 'late'}})
check('when the job is over, so are its hands', got['isError'] and ran[-1][1] != 'late', got)
p.stdin.close()
p.wait(5)

print('What the two command-line AIs are started with')
sys.path.insert(0, ROOT)
from drivers import claude_code, codex                          # noqa: E402
fake = pathlib.Path(TOP) / 'ai'
fake.write_text('#!%s\nimport json, os, sys\nopen(%r, "w").write(json.dumps(sys.argv[1:]))\n' % (sys.executable, str(fake) + '.args'))
fake.chmod(0o755)


def started(drv, **task):
    d = drv()
    d.binary_override = str(fake)
    d.resolve = lambda *a: str(fake)
    h = d.start_task(dict({'prompt': 'hi', 'cwd': project, 'tools': ['Read', 'Edit', 'Write']}, **task))
    h.proc.wait(10)
    return json.loads(pathlib.Path(str(fake) + '.args').read_text())


if os.name != 'nt':
    args = started(claude_code.ClaudeCodeDriver, room=spec)
    allowed = args[args.index('--allowed-tools') + 1]
    check('Claude Code gets the room, and still no shell here', 'cafreso-room' in args[args.index('--mcp-config') + 1]
          and 'mcp__cafreso-room' in allowed and 'Bash' in args[args.index('--disallowed-tools') + 1], args)
    check('and without a room nothing changes', '--mcp-config' not in started(claude_code.ClaudeCodeDriver))
    args = started(codex.CodexDriver, room=spec)
    check('Codex gets it beside its own sandbox', any('mcp_servers.cafreso-room' in a for a in args), args)
    check('but not to look only', not any('cafreso-room' in a for a in started(codex.CodexDriver, room=spec, readOnly=True)))

print('The person\'s own buttons')
a = rooms.save(k, rid, 'One')
rooms.save(k, rid, 'Two')
rooms.rewind(k, rid, a['id'])
r = rs.need(rid)
check('a rewound room is made of what it was then', r['image'] == 'cut:1' and r['seq'] == 1 and ran[-1] == ('back', 1), r)
rs.live_of(rid)['runs'] = 1
check('it is not removed under a coworker at work', k.call('POST', '/cos/rooms/linux/remove')[0] == 409)
rs.live_of(rid)['runs'] = 0
rs.linux.host.remove = lambda: True
status, body = k.call('POST', '/cos/rooms/linux/remove')
check('removed, the room is a copy again', status == 200 and not body['linux']['ready'] and rooms.get(k, rid)['kind'] == 'folder', body)
status, body = k.call('POST', '/cos/rooms/linux/set-up')
rs.linux.done.wait(10)
check('and can be set up again with a press, no question', status == 200 and rs.linux.ready() and len(kit.asks.entries) == 3, body)

web.shutdown()
kit.close()
shutil.rmtree(TOP, ignore_errors=True)
print('\n%s' % ('%d FAILED: %s' % (len(kit_mod.FAILS), '; '.join(kit_mod.FAILS)) if kit_mod.FAILS else 'all passed'))
sys.exit(1 if kit_mod.FAILS else 0)
