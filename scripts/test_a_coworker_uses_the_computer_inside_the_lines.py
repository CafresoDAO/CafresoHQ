#!/usr/bin/env python3
"""The computer tools (os_tools.py, os_sandbox.py, os_mcp.py) hold their lines.

Runs a real office, real commands and real attempts to get out. Needs Linux with
Landlock; anywhere else it checks that the tools stay off, and says so.

Run: python3 scripts/test_a_coworker_uses_the_computer_inside_the_lines.py
"""
import atexit
import http.server
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def check(label, cond, detail=''):
    print(f'  {"ok  " if cond else "FAIL"}  {label}' + (f' — {str(detail)[:400]}' if not cond else ''))
    if not cond:
        FAILS.append(label)


def as_someone_else():
    """The tools refuse to run as root, so a root test run steps down first."""
    home = tempfile.mkdtemp(prefix='os-tools-home-')
    os.chown(home, 65534, 65534)
    try:
        return subprocess.run([sys.executable, '-B', __file__], user=65534, group=65534, extra_groups=[],
                              env={**os.environ, 'HOME': home, 'OS_TOOLS_STEPPED_DOWN': '1'}).returncode
    finally:
        shutil.rmtree(home, ignore_errors=True)


def main():
    import os_sandbox
    import os_tools
    check('off by default away from Cafreso Linux',
          os.path.exists('/etc/cafreso-release') or not os_tools.switched_on({}))
    check('the switch turns them off', not os_tools.switched_on({'CAFRESOHQ_OS_TOOLS': '0'}))
    if not os.environ.get('OS_TOOLS_STEPPED_DOWN'):
        office_side()
    if sys.platform == 'linux' and os.geteuid() == 0:
        check('refuses to run as root', 'root' in os_sandbox.problem())
        return as_someone_else() or finish()
    if os_sandbox.problem():
        print(f'  skip  the rest: {os_sandbox.problem()}')
        return finish()

    base = pathlib.Path(tempfile.mkdtemp(prefix='os-tools-')).resolve()
    home = base / 'home'
    state = home / '.cafresohq'
    ws = home / 'Workspace'
    for d in (home / '.ssh', home / 'Documents', home / 'Downloads', state, ws):
        d.mkdir(parents=True)
    (home / '.ssh' / 'id_test').write_text('PRIVATE-KEY')
    (home / 'Documents' / 'plan.txt').write_text('one\ntwo needle\nthree\n')
    os.environ['HOME'] = str(home)

    entries = {}

    def submit(p):
        e = {**p, 'id': f'a{len(entries)}', 'event': threading.Event(), 'decision': None, 'reason': ''}
        entries[e['id']] = e
        return e
    T = os_tools.OsTools([str(home)], state, ROOT, submit, lambda i: None)

    def call(tool, answer='', **args):
        r = T.call(tool, {('from' if k == 'source' else k): v for k, v in args.items()}, 'Mika')
        if 'pending' not in r:
            r['asked'] = None
            return r
        e = entries[r['pending']]
        if not answer:
            return {'asked': e, 'failed': None, 'result': ''}
        e['decision'] = answer
        e['event'].set()
        return {**T.wait(r['pending']), 'asked': e}

    def sh(command, **kw):
        return call('run_command', command=command, **kw)

    print('commands')
    r = sh('echo hi > a.txt && cat a.txt && pwd')
    check('works in its folder without asking', r['asked'] is None and 'hi' in r['result'] and str(ws) in r['result'], r)
    r = sh(f'cat {home}/.ssh/id_test {home}/Documents/plan.txt; ls {home}; echo x > {home}/Documents/plan.txt')
    check('cannot read or write the rest of the home folder',
          'KEY' not in r['result'] and 'needle' not in r['result']
          and (home / 'Documents/plan.txt').read_text().startswith('one'), r)
    sh(f'ln -s {home}/.ssh keys')
    check('a link out does not help a command', 'KEY' not in sh('cat keys/id_test')['result'])
    check('a link out does not help a file tool', 'private' in call('read_file', path='keys/id_test')['result'])
    r = call('write_file', path='keys/authorized_keys', content='x')
    check('nor a write', r['failed'] and not (home / '.ssh/authorized_keys').exists(), r)

    srv = socket.create_server(('127.0.0.1', 0))
    port = srv.getsockname()[1]
    unix = str(base / 'desk.sock')
    us = socket.socket(socket.AF_UNIX)
    us.bind(unix)
    us.listen()
    r = sh(f'''python3 - <<'P'
import socket
for f, a in ((socket.AF_INET, ("127.0.0.1", {port})), (socket.AF_UNIX, "{unix}")):
    try: socket.socket(f).connect(a); print("REACHED", a)
    except OSError as e: print("shut", e)
P''')
    check('no network, no localhost, no desktop sockets', 'REACHED' not in r['result'] and r['result'].count('shut') == 2, r)

    # Never on our own output pipe: left behind by a crash, it would hold the
    # suite runner until its timeout and hide the reason.
    victim = subprocess.Popen(['sleep', '300'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(victim.kill)
    r = sh(f'kill -9 {victim.pid}; cat /proc/{os.getpid()}/environ')
    time.sleep(0.1)
    check('cannot stop or look inside other programs', victim.poll() is None and 'HOME=' not in r['result'], r)
    r = sh('setsid sleep 7654 & (sleep 7654 &) ; echo started')
    left = subprocess.run(['pgrep', '-f', 'sleep 7654'], capture_output=True, text=True).stdout
    check('nothing it starts outlives it', not left.strip(), left)
    t = time.time()
    r = sh('sleep 60', timeout_seconds=1)
    check('is stopped on time', time.time() - t < 10 and 'stopped after' in r['result'], r)
    r = sh('echo NEVER > never.txt; rm -rf everything')
    check('asks before an obvious delete', r['asked'] and not (ws / 'never.txt').exists(), r)
    r = sh('touch went.txt; rm -rf a.txt', answer='deny')
    check('no means no', r['failed'] and not (ws / 'went.txt').exists() and (ws / 'a.txt').exists(), r)
    r = sh('rm -rf a.txt', answer='allow')
    check('yes means it runs, once', not (ws / 'a.txt').exists() and not T.wait(r['asked']['id'])['ok'], r)
    check('the card shows the command itself', r['asked']['input']['command'] == 'rm -rf a.txt')

    # Stock Ubuntu lets a program into a new user namespace, then refuses its uid map.
    half = subprocess.run([sys.executable, '-B', '-c', '''
import os, sys
sys.path.insert(0, sys.argv[1])
import os_sandbox as s
def halfway():
    s._libc.unshare(s._CLONE_NEWUSER)
    return False
s._enter_namespaces = halfway
before = os.readlink("/proc/self/ns/user")
print(s._own_namespaces(), os.readlink("/proc/self/ns/user") == before)
''', str(ROOT)], capture_output=True, text=True)
    check('namespaces refused halfway leave the sandbox as it was', half.stdout.split() == ['False', 'True'], half)

    print('going online')
    if os_sandbox.can_go_online():
        r = sh('curl https://example.com', online=True)
        check('asks first', r['asked'] and r['asked']['input']['internet'], r)
        probe = f'''curl -s -m 5 http://127.0.0.1:{port}/ ; curl -s -m 5 --noproxy '*' http://127.0.0.1:{port}/ && echo DIRECT
curl -s -m 5 http://169.254.169.254/ ; curl -s -m 5 http://10.0.0.1/ ; curl -s -m 5 "http://[::ffff:127.0.0.1]/"
python3 - <<'P'
import socket
def t(name, f):
    try: f(); print("OPEN", name)
    except OSError as e: print("shut", name)
t("direct", lambda: socket.create_connection(("127.0.0.1", {port}), 3))
t("fastopen", lambda: socket.socket().sendto(b"x", 0x20000000, ("127.0.0.1", {port})))
t("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
t("mptcp", lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM, 262))
t("unix", lambda: socket.socket(socket.AF_UNIX))
P'''
        r = sh(probe, answer='allow', online=True)
        check('an allowed command still cannot reach this machine or the home network',
              'OPEN' not in r['result'] and 'DIRECT' not in r['result'] and r['result'].count('shut') == 5
              and 'not on the public internet' in r['result'], r)

        class Site(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'PUBLIC PAGE for ' + self.headers['Host'].encode() + self.path.encode())

            def log_message(self, *a):
                pass
        site = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        real = os_sandbox.public_address
        os_sandbox.public_address = lambda h, p: (socket.AF_INET, site.server_address) if h == 'site.example' else real(h, p)
        r = sh('curl -s http://site.example/page; curl -s -m 5 http://site.example:8080/', answer='allow', online=True)
        check('and can reach a public website', 'PUBLIC PAGE for site.example/page' in r['result'], r)
        check('on web ports only', 'not a web port' in r['result'], r)
        with os_sandbox.EgressProxy(['registry.npmjs.org']) as p:
            c = socket.create_connection(('127.0.0.1', p.port))
            c.sendall(b'CONNECT site.example:443 HTTP/1.1\r\n\r\n')
            check('an install reaches its registry and nothing else', b'403' in c.recv(200))
        os_sandbox.public_address = real
    for host in ('127.0.0.1', '10.1.2.3', '192.168.1.1', '100.64.0.1', '169.254.169.254', '::1',
                 '::ffff:10.0.0.1', '2002:7f00:1::', '64:ff9b::a00:1', 'fd00::1', '0.0.0.0'):
        try:
            os_sandbox.public_address(host, 80)
            check(f'{host} is refused', False)
        except (PermissionError, OSError):
            pass

    print('files')
    r = call('read_file', path='~/Documents/plan.txt', start_line=2, line_count=1)
    check('reads the person\'s documents', r['result'].startswith('two needle\n') and 'of 3' in r['result'], r)
    for bad in ('~/.ssh/id_test', '../.ssh/id_test', str(state / 'os-policy.json'), '/etc/passwd', str(ROOT / 'serve.py')):
        check(f'refuses {bad[-22:]}', call('read_file', path=bad)['failed'])
    r = call('list_folder', path='~')
    check('hides hidden folders', 'Documents/' in r['result'] and '.ssh' not in r['result'], r)
    (home / '.ssh' / 'notes').write_text('needle')
    r = call('search_files', path='~', text='NEEDLE')
    check('searches, past the hidden ones', 'plan.txt:2' in r['result'] and '.ssh' not in r['result'], r)
    r = call('write_file', path='new/site.html', content='<h1>é</h1>')
    check('writes in its folder without asking', r['asked'] is None and (ws / 'new/site.html').read_text('utf-8') == '<h1>é</h1>', r)
    r = call('edit_file', path='new/site.html', old_text='h1', new_text='h2')
    check('an edit that fits twice is not guessed at', r['failed'] and '2 times' in r['result'], r)
    call('edit_file', path='new/site.html', old_text='h1', new_text='h2', replace_all=True)
    check('edits', (ws / 'new/site.html').read_text('utf-8') == '<h2>é</h2>')
    r = call('write_file', path='~/Documents/plan.txt', content='gone')
    check('asks before writing elsewhere, and shows the text', r['asked'] and r['asked']['input']['content'] == 'gone'
          and 'needle' in (home / 'Documents/plan.txt').read_text(), r)
    e = r['asked']
    shutil.move(home / 'Documents/plan.txt', home / 'Documents/plan.bak')
    (home / 'Documents/plan.txt').symlink_to(home / '.ssh/id_test')
    e['decision'] = 'allow'
    e['event'].set()
    r = T.wait(e['id'])
    check('a link swapped in after the question changes nothing',
          r['failed'] and (home / '.ssh/id_test').read_text() == 'PRIVATE-KEY', r)
    for n in 'ab':
        (home / 'Downloads' / n).write_text(n)
    moves = [{'from': f'~/Downloads/{n}', 'to': f'~/Documents/sorted/{n}'} for n in 'ab']
    r = call('move_files', answer='allow', moves=moves)
    check('tidies with one question', r['asked'] and (home / 'Documents/sorted/b').read_text() == 'b', r)
    (home / 'Downloads/a').write_text('new')
    r = call('move_files', answer='allow', moves=moves[:1])
    check('never replaces', r['failed'] and (home / 'Documents/sorted/a').read_text() == 'a', r)
    check('cannot move a private folder', call('move_files', moves=[{'from': '~/.ssh', 'to': 'ssh'}])['failed'])
    check('or the home folder', call('move_files', moves=[{'from': str(home), 'to': 'home'}])['failed'])
    r = call('delete_files', paths=['new/site.html'])
    check('deleting always asks, or is refused with no Trash', (r['asked'] or 'no Trash' in r['result'])
          and (ws / 'new/site.html').exists(), r)

    print('programs, packages, settings')
    check('names, never command lines', 'sleep' in (t := call('list_programs')['result']) and '300' not in
          [w for ln in t.splitlines() for w in ln.split()[3:]])
    check('will not stop the office', 'keeps' in call('stop_program', pid=os.getpid())['result'])
    r = call('stop_program', answer='allow', pid=victim.pid)
    check('stops a program after a yes', r['asked'] and victim.wait(5) == -15, r)
    for m, n in (('apt', 'bash-'), ('apt', '--reinstall'), ('npm', 'git+https://x.example/a'), ('npm', '../x'),
                 ('pip', '-r/etc/passwd'), ('pip', 'a; rm -rf ~'), ('npm', 'a$(id)')):
        r = call('install_package', manager=m, name=n)
        check(f'refuses the package name {n!r}', r['failed'] and r['asked'] is None, r)
    r = call('install_package', manager='npm', name='left-pad')
    check('installing asks', r['asked'] and r['asked']['input']['package'] == 'left-pad', r)
    check('a setting is checked before anyone is asked', call('change_setting', setting='volume', value='900')['asked'] is None)
    check('wrong arguments are explained', 'nope' in call('system_info', nope=1)['result']
          and 'missing' in call('read_file')['result'])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        put = lambda name, text: pathlib.Path(d, name).write_text(text)
        put('cpu.max', '200000 100000\n'), put('memory.max', '3221225472\n'), put('memory.current', '1000\n')
        put('memory.stat', 'anon 5\ninactive_file 400\n')
        check("knows the desktop's own share of the machine", os_tools.OsTools._share(d) == (2.0, 3221225472, 600), os_tools.OsTools._share(d))
        put('cpu.max', 'max 100000\n'), put('memory.max', 'max\n')
        check('and when it has all of it', os_tools.OsTools._share(d) == (None, None, None))
    check('describes the machine', 'Memory:' in call('system_info')['result'])

    print('the owner\'s rules')
    policy = state / 'os-policy.json'
    policy.write_text('{"commands": "off", "files": "ask", "settings": "always allow"}')
    check('off is off', 'switched commands off' in sh('ls')['result'] and 'run_command' not in [t['name'] for t in T.listing()])
    check('ask is ask', call('read_file', path='new/site.html')['asked'])
    policy.write_text('{broken')
    check('a broken policy asks', sh('ls')['asked'])
    policy.unlink()
    log = (state / 'os-audit.jsonl').read_text()
    check('everything is written down', all(w in log for w in ('"automatic"', '"approved"', '"declined"', '"refused"', '"Mika"')))

    print('a coworker whose access is off')
    staff = [{'name': 'Mika', 'elevated': True}, {'name': 'Vera', 'elevated': False}]
    T._roster = lambda: staff
    real_off = T.access_off
    T.access_off = lambda agent, patience=0: real_off(agent, patience)
    r = T.call('system_info', {}, 'Vera')
    check('is refused by the office, not only by the page', r['failed'] and 'switched off computer access' in r['result'], r)
    check('while others carry on', not T.call('system_info', {}, 'Mika')['failed'])
    check('and a name that is not on the roster', not T.call('system_info', {}, 'Claude')['failed'])
    check('and a job the person started on Home', not T.call('system_info', {}, 'Vera', job=True)['failed'])
    T._trust('Mika', True)
    waiting = sh('rm -rf new')['asked']
    staff[0]['elevated'] = False
    waiting['decision'] = 'allow'
    waiting['event'].set()
    r = T.wait(waiting['id'])
    check('a yes that comes after the switch does nothing', r['failed'] and (ws / 'new').exists(), r)
    check('and full control is gone with it', 'Mika' not in T._trusted(), T._trusted())
    threading.Timer(0.4, lambda: staff[0].update(elevated=True)).start()
    check('switching it back on is noticed a moment later', not real_off('Mika', 3))

    print('a real office, over HTTP and MCP')
    offered = len(os_tools.TOOLS) - len(os_tools._NEEDS_DESKTOP) - 1     # no desktop helper here, and no screen
    with socket.create_server(('127.0.0.1', 0)) as s:
        oport = s.getsockname()[1]
    env = {**{k: v for k, v in os.environ.items() if k != 'DISPLAY'}, 'PORT': str(oport), 'CAFRESOHQ_OS_TOOLS': '1', 'CAFRESOHQ_ALLOWED_DIRS': str(home),
           'CAFRESOHQ_HQ_STATE_DIR': str(state / 'hq-state'), 'CAFRESOHQ_BIND': '127.0.0.1', 'CAFRESOHQ_ROOT_SOCKET': str(base / 'none.sock'),
           'CAFRESOHQ_AUTO_TLS': '0', 'GAP_CRON': '0', 'NEWS_CRON': '0', 'TOPICS_CRON': '0'}
    logf = open(base / 'office.log', 'w')
    office = subprocess.Popen([sys.executable, '-B', str(ROOT / 'serve.py')], cwd=base, env=env, stdout=logf, stderr=logf)
    url = f'http://127.0.0.1:{oport}'

    def http_(path, body=None, headers=None):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'content-type': 'application/json', **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')
    try:
        for _ in range(100):
            try:
                http_('/os/tools')
                break
            except OSError:
                time.sleep(0.1)
        check('lists the tools', len(http_('/os/tools')[1]['tools']) == offered, http_('/os/tools'))
        code, r = http_('/os/call', {'tool': 'run_command', 'args': {'command': 'echo over http'}})
        check('runs one', 'over http' in r.get('result', ''), r)
        check('a web page elsewhere cannot call it',
              http_('/os/call', {'tool': 'system_info'}, {'Origin': 'https://evil.example'})[0] == 403)
        r = http_('/tools/exec', {'tool': 'FILE_READ', 'arg': str(home / '.ssh/id_test')})
        check('the older file tool respects the same line', r[0] == 403 and 'KEY' not in str(r), r)
        r = http_('/tools/exec', {'tool': 'BASH', 'arg': 'id'})
        check('the older shell is closed', r[0] == 403, r)

        put = urllib.request.Request(url + '/hq/memory/agents', method='PUT', headers={'content-type': 'application/json'},
                                     data=json.dumps([{'id': 'v', 'name': 'Vera', 'elevated': False}]).encode())
        urllib.request.urlopen(put, timeout=10).read()
        r = http_('/os/call', {'tool': 'system_info', 'args': {}, 'agent': 'Vera'})[1]
        check('the saved roster decides', r['failed'] and 'switched off' in r['result'], r)
        note = str(home / 'Workspace/late.txt')
        r = http_('/tools/exec', {'tool': 'FILE_WRITE', 'arg': note, 'body': 'x', 'agent': 'Vera'})
        check('for the older tools too', r[0] == 403 and 'switched off' in r[1]['error'] and not os.path.exists(note), r)
        for way in ('/cafresohq/stream', '/codex/stream'):
            r = http_(way, {'agentName': 'Vera', 'messages': []})
            check(f'and for a brain with its own hands, {way}', r[0] in (403, 503) and
                  ('switched off' in r[1]['error'] or r[0] == 503), r)

        mcp = subprocess.Popen([sys.executable, '-B', str(ROOT / 'os_mcp.py')], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               text=True, env={**os.environ, 'CAFRESOHQ_HQ_URL': url, 'CAFRESOHQ_AGENT': 'Claude',
                                               'https_proxy': 'http://127.0.0.1:9', 'http_proxy': 'http://127.0.0.1:9'})

        def tell(**m):
            mcp.stdin.write(json.dumps({'jsonrpc': '2.0', **m}) + '\n')
            mcp.stdin.flush()
        tell(id=1, method='initialize', params={'protocolVersion': '2025-06-18'})
        check('MCP says hello', json.loads(mcp.stdout.readline())['result']['serverInfo']['name'] == 'cafreso-computer')
        tell(method='notifications/initialized')
        tell(id=2, method='tools/list')
        check('MCP lists the same tools', len(json.loads(mcp.stdout.readline())['result']['tools']) == offered)
        tell(id=3, method='tools/call', params={'name': 'write_file', 'arguments': {'path': '~/Documents/from-mcp.txt', 'content': 'hello'}})
        pend = []
        for _ in range(50):
            pend = http_('/approvals/external/list')[1]['pending']
            if pend:
                break
            time.sleep(0.1)
        check('its question lands in the approval tray, by name', pend and pend[0]['agent'] == 'Claude'
              and pend[0]['input']['content'] == 'hello' and not (home / 'Documents/from-mcp.txt').exists(), pend)
        http_('/approvals/external/decide', {'id': pend[0]['id'], 'decision': 'allow'})
        r = json.loads(mcp.stdout.readline())
        check('and a yes there does it', not r['result']['isError'] and (home / 'Documents/from-mcp.txt').read_text() == 'hello', r)
        mcp.stdin.close()
        mcp.wait(5)
    finally:
        office.terminate()
        office.wait(10)
        logf.close()
        if FAILS:
            print((base / 'office.log').read_text()[-1500:])
    shutil.rmtree(base, ignore_errors=True)
    return finish()


HARNESS = r'''
import { createRequire } from 'module';
import { pathToFileURL } from 'url';
import path from 'path';
const [ROOT, TMP] = process.argv.slice(2);
const esbuild = createRequire(path.join(ROOT, 'package.json'))('esbuild');
const out = path.join(TMP, 'rt.mjs');
const STUB = `
export const VaultBridge = {};
export const CafresoHQChain = { isAvailable: () => false, wallet: {} };
const nope = async () => { throw new Error('not in this test'); };
export const CafresoHQClient = {
  getSettings: () => ({}), hasKey: () => true, subscribe: () => () => {}, activeProvider: () => 'ollama',
  vaultList: async () => [], vaultStatus: async () => ({}), vaultRead: nope, vaultWrite: nope, vaultSearch: nope,
  parseModelId: (id) => ({ provider: String(id || '').split(':')[0], model: String(id || '') }),
  localModelOptions: () => [], toolExec: nope, braveSearch: nope,
  kitTools: async () => [], kitBrief: async () => '',
  computerTools: async () => globalThis.__tools,
  computerCall: async (tool, args, ctx) => { globalThis.__done.push({ tool, args, agent: ctx.agent, cwd: ctx.cwd }); ctx.meta.view = '0123456789abc001'; return 'RESULT-42'; },
  stream: async (req) => globalThis.__brain(req),
};`;
await esbuild.build({ entryPoints: [path.join(ROOT, 'hq-runtime.jsx')], bundle: true, format: 'esm', platform: 'node',
  outfile: out, jsx: 'transform', target: 'node20', logLevel: 'silent',
  plugins: [{ name: 's', setup(b) {
    b.onResolve({ filter: /claude-client\.jsx$/ }, () => ({ path: 's', namespace: 's' }));
    b.onLoad({ filter: /.*/, namespace: 's' }, () => ({ contents: STUB, loader: 'js' })); } }] });
globalThis.window = new EventTarget();
globalThis.React = { createElement: () => null, Fragment: 'F' };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const { HQ } = await import(pathToFileURL(out).href);
const TOOL = [{ name: 'run_command', description: 'Run it.', inputSchema: { properties: { command: {}, online: {} }, required: ['command'] } }];
async function go(elevated, tools) {
  globalThis.__tools = tools; globalThis.__done = [];
  const seen = [], visits = [];
  globalThis.__brain = async (req) => {
    seen.push(req);
    const t = seen.length === 1 ? '[COMPUTER: run_command]\n{"command": "ls [a]"}\n[/COMPUTER]' : 'All done.';
    if (req.onToken) req.onToken(t, t);
    return t;
  };
  await HQ.agentStream({ id: 'a', name: 'Mika', role: 'Coder', tools: [], model: 'ollama:t', color: '#c33', elevated },
                       'do it', () => {}, { chat: [], cwd: '/p', onTool: (e) => { if (e.phase === 'done') visits.push(e.view); } });
  return { system: String(seen[0].system), done: globalThis.__done, visits, second: JSON.stringify((seen[1] || {}).messages || '') };
}
const on = await go(true, TOOL), off = await go(true, []), junior = await go(false, TOOL);
console.log(JSON.stringify({ on, off, junior }));
'''


def office_side():
    """The [COMPUTER: ...] marker, through the page's own runtime and a canned brain."""
    print('any brain that can write text')
    if not shutil.which('node') or not (ROOT / 'node_modules/esbuild').is_dir():
        print('  skip  needs node and npm install')
        return
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        script = pathlib.Path(tmp, 'h.mjs')
        script.write_text(HARNESS, 'utf-8')
        p = subprocess.run(['node', str(script), str(ROOT), tmp], capture_output=True, text=True, timeout=60)
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return check('the page runs', False, p.stderr[-600:])
    on = r['on']
    check('a trusted coworker is told what the machine offers', 'run_command(command, online?): Run it.' in on['system'], on['system'][-900:])
    check('its marker runs the tool, in its own name', on['done'] == [
        {'tool': 'run_command', 'args': {'command': 'ls [a]'}, 'agent': 'Mika', 'cwd': '/p'}], on['done'])
    check('and the result comes back to it', 'RESULT-42' in on['second'], on['second'][-400:])
    check('with a link to what it did', on['visits'] == ['0123456789abc001'], on['visits'])
    check('the older shell is not offered beside it', '[BASH:' not in on['system'])
    check('where the tools are off, the older ones remain', '[BASH:' in r['off']['system'] and not r['off']['done'])
    check('a coworker without computer access gets neither',
          '[COMPUTER:' not in r['junior']['system'] and not r['junior']['done'])


def finish():
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
