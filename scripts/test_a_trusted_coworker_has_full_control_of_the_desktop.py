#!/usr/bin/env python3
"""Full control (os_root.py), the records the person can open (os_views.py), and
looking things up on public blockchains (os_chain.py).

The rules are checked everywhere, against a stand-in for the desktop. The real
helper runs commands as root, so that half runs only where it may: as an
ordinary account with password-free sudo, on GitHub's throwaway machines or with
CAFRESOHQ_TEST_ROOT=1. It cleans up after itself, but use a container.

Run: python3 scripts/test_a_trusted_coworker_has_full_control_of_the_desktop.py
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

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAILS = []


def check(label, cond, detail=''):
    print(f'  {"ok  " if cond else "FAIL"}  {label}' + (f' — {str(detail)[:500]}' if not cond else ''))
    if not cond:
        FAILS.append(label)


class Desk:
    """Tools over a folder, with a person who answers."""

    def __init__(self, home, state, door, ports=()):
        import os_tools
        self.entries = {}
        self.T = os_tools.OsTools([str(home)], state, ROOT, self.submit, lambda i: None, door, lambda: list(ports))
        self.T.problem = lambda: ''     # the sandbox has its own test, and needs a kernel this may not have

    def submit(self, p):
        e = {**p, 'id': f'a{len(self.entries)}', 'event': threading.Event(), 'decision': None, 'reason': ''}
        self.entries[e['id']] = e
        return e

    def __call__(self, tool, agent='Mika', answer='', **args):
        r = self.T.call(tool, args, agent)
        if 'pending' not in r:
            return {**r, 'asked': None}
        e = self.entries[r['pending']]
        if not answer:
            return {'asked': e, 'failed': None, 'result': ''}
        e['decision'] = answer
        e['event'].set()
        return {**self.T.wait(r['pending']), 'asked': e}


class StandIn:
    def __init__(self):
        self.up, self.asked, self.kept = True, [], []

    def open(self):
        return self.up

    def ask(self, op, wait=30, **req):
        self.asked.append((op, req))
        if op == 'run':
            return {'rc': 0, 'timedOut': False, 'out': 'did it'}
        if op == 'keep':
            self.kept.append({'id': f'k{len(self.kept)}', 'name': req['name'], 'agent': req['agent'], 'running': True, 'out': 'up'})
            return self.kept[-1]
        if op == 'list':
            return {'kept': self.kept}
        k = next(k for k in self.kept if k['id'] == req['id'])
        if op == 'stop':
            k['running'] = False
        return k


def rules(base):
    home, state = base / 'home', base / 'state'
    (home / 'Workspace').mkdir(parents=True)
    state.mkdir()
    os.environ['HOME'] = str(home)
    door = StandIn()
    call = Desk(home, state, door, [8787])
    T = call.T

    print('who may have full control')
    door.up = False
    check('not offered without a desktop', 'run_as_root' not in [t['name'] for t in T.listing()])
    check('and refused if asked for', 'none is open' in call('run_as_root', command='id')['result'])
    door.up = True
    check('offered with one', 'run_as_root' in [t['name'] for t in T.listing()])
    r = call('run_as_root', command='id')
    check('the first use asks', r['asked'] and 'Mika full control' in r['asked']['summary']
          and r['asked']['input']['first'] == 'id' and not door.asked, r)
    r = call('run_as_root', command='id', answer='deny')
    check('no means no', r['failed'] and not door.asked and call('run_as_root', command='id')['asked'], r)
    r = call('run_as_root', command='id', answer='allow')
    check('yes runs it', r['result'] == 'did it' and door.asked[0][1]['command'] == 'id', r)
    check('with the office\'s port and records closed', door.asked[0][1]['ports'] == [8787]
          and door.asked[0][1]['closed'] == [str(state.resolve())], door.asked)
    check('and is not asked again', call('run_as_root', command='ls')['asked'] is None)
    check('nor for a system package', call('install_package', manager='apt', name='gimp')['result'] == 'Installed gimp.')
    check('a package name is still only a name', call('install_package', manager='apt', name='a;reboot')['failed'])
    check('another coworker is asked about', call('run_as_root', agent='Theo', command='ls')['asked'])
    call('run_as_root', agent='', command='ls', answer='allow')
    check('a coworker with no name is asked about every time', call('run_as_root', agent='', command='ls')['asked'])
    again = Desk(home, state, door)
    check('the yes outlasts a restart', again('run_as_root', command='ls')['asked'] is None)
    (state / 'os-policy.json').write_text('{"root": "ask"}')
    check('the owner can ask for every use', call('run_as_root', command='ls')['asked'])
    (state / 'os-policy.json').write_text('{"root": "off"}')
    check('or none at all', 'switched root off' in call('run_as_root', command='ls')['result'])
    (state / 'os-policy.json').unlink()
    r = call('run_as_root', command='serve', keep_running=True, name='my site')
    check('a server can be left running', 'k0' in r['result'] and T.desk()['kept'][0]['name'] == 'my site', r)
    check('its words show on its record', T.view(r['view'])['text'] == 'up' and T.view(r['view'])['alive'])
    T.take_back('Mika')
    check('taking it back stops what was left running', not door.kept[0]['running'] and not T.desk()['kept'])
    check('and the next use asks again', call('run_as_root', command='ls')['asked'])

    print('what the person can open')
    page = home / 'Workspace' / 'page.txt'
    page.write_text('as it was')
    r = call('show_person', path='page.txt', note='The plan')
    v = T.views.get(r['view'])
    check('a file is on the page, by name', v['title'] == 'The plan' and v['where'] == '~/Workspace/page.txt' and v['agent'] == 'Mika', v)
    r = call('show_person', url='http://localhost:3000/')
    check('so is a web page', T.views.get(r['view'])['url'] == 'http://localhost:3000/', r)
    for bad in ('javascript:alert(1)', 'file:///etc/passwd', 'https://good.example@evil.example/'):
        check(f'not {bad}', call('show_person', url=bad)['failed'])
    (home / '.ssh').mkdir()
    (home / '.ssh' / 'a.png').write_bytes(b'x')
    check('never a private file', call('show_person', path='~/.ssh/a.png')['failed'])
    (home / 'Workspace' / 'p.png').write_bytes(b'\x89PNG')
    r = call('show_person', path='p.png')
    check('a picture comes as a picture', T.picture(r['view']) == ('image/png', b'\x89PNG'))
    os.remove(home / 'Workspace' / 'p.png')
    os.symlink(home / '.ssh' / 'a.png', home / 'Workspace' / 'p.png')
    check('and not through a link swapped in later', T.picture(r['view']) is None)
    check('made-up ids find nothing', T.view('../../etc/passwd') is None and T.picture('x') is None)
    import os_views
    old, os_views.KEEP = os_views.KEEP, 5
    for i in range(9):
        call('show_person', url=f'https://example.com/{i}')
    check('only the newest are kept', len(T.views.recent()) == 5 and not (state / 'os-views' / f'{r["view"]}.json').exists())
    os_views.KEEP = old
    check('and they outlast a restart', os_views.Views(state).recent()[0]['url'] == 'https://example.com/8')
    if hasattr(os, 'geteuid'):
        check('and are closed to everyone else', all(f.stat().st_mode & 0o77 == 0 for f in (state / 'os-views').iterdir()))


def chains():
    print('looking at blockchains')
    import ic_agent as ic
    import os_chain
    me = 'ryjl3-tyaaa-aaaaa-aaaba-cai'
    raw = ic.Principal.from_text(me).raw
    seen = []

    class Fake(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, body, code=200):
            self.send_response(code)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append(self.path)
            if 'address' not in self.path:
                return self.send(b'no', 404)
            self.send(json.dumps({'chain_stats': {'funded_txo_sum': 150000000, 'spent_txo_sum': 50000000},
                                  'mempool_stats': {'funded_txo_sum': 0, 'spent_txo_sum': 1000}}).encode())

        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length']))
            if self.path.startswith('/api/v2'):
                c = ic.cbor_decode(body)
                c = getattr(c, 'value', c)['content']
                if c['request_type'] == 'read_state':
                    leaf = lambda k, v: [2, k, [3, v]]
                    tree = [2, b'canister', [2, raw, [1, leaf(b'controllers', ic.cbor_encode([raw])), leaf(b'module_hash', b'\xab\xcd')]]]
                    return self.send(ic.cbor_encode({'certificate': ic.cbor_encode({'tree': tree, 'signature': b''})}))
                reply = {'icrc1_balance_of': ('nat', 123450000), 'icrc1_decimals': ('nat8', 8), 'icrc1_symbol': ('text', 'CF')}[c['method_name']]
                seen.append(c['method_name'])
                return self.send(ic.cbor_encode({'status': 'replied', 'reply': {'arg': ic.candid_encode([reply])}}))
            q = json.loads(body)
            seen.append(q['method'])
            word = lambda n: f'{n:064x}'
            call = q['params'][0].get('data', '')[:10] if q['method'] == 'eth_call' else ''
            self.send(json.dumps({'result': {
                'eth_getBalance': hex(15 * 10 ** 17), 'eth_getCode': '0xef0100' + 'a' * 40,
                'eth_call': {'0x70a08231': '0x' + word(2500000), '0x313ce567': '0x' + word(6),
                             '0x95d89b41': '0x' + word(32) + word(4) + b'USDC'.hex().ljust(64, '0')}.get(call),
                'eth_getTransactionByHash': {'from': '0xa', 'to': '0xb', 'value': hex(10 ** 18)},
                'eth_getTransactionReceipt': {'status': '0x0'}}[q['method']]}).encode())
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for n in os_chain.SERVERS:
        os.environ[f'CAFRESOHQ_CHAIN_{n.upper()}'] = f'http://127.0.0.1:{srv.server_address[1]}'
    look, eth = os_chain.lookup, '0x' + 'a1' * 20
    check('a token on the Internet Computer', 'holds 1.2345 CF' in look('icp', 'balance', me, 'cf'), seen)
    r = look('icp', 'canister', me)
    check('a canister', 'abcd' in r and f'Controllers: {me}' in r, r)
    r = look('base', 'balance', eth)
    check('ether, and a wallet with borrowed code is still a wallet', 'holds 1.5 ETH on base' in r and 'contract' not in r, r)
    r = look('ethereum', 'balance', eth, '0x' + 'b2' * 20)
    check('a token on Ethereum', 'holds 2.5 USDC' in r, r)
    check('a failed payment is called failed', 'State: failed' in look('ethereum', 'transaction', '0x' + 'c' * 64))
    r = look('bitcoin', 'balance', 'bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq')
    check('bitcoin, with what is on its way', 'holds 1 BTC, with -0.00001 BTC waiting' in r, r)
    n = len(seen)
    for args in (('icp', 'balance', 'nope'), ('icp', 'canister', me[:-5] + 'aaa'), ('ethereum', 'balance', '0x12'), ('bitcoin', 'balance', '../tx'),
                 ('bitcoin', 'canister', me), ('ethereum', 'balance', eth, 'USDC'), ('icp', 'transaction', me)):
        try:
            check(f'{args} is refused', False, look(*args))
        except os_chain.Unknown:
            pass
    check('nothing that is not an address is sent anywhere', len(seen) == n, seen[n:])
    try:
        check('nothing there is said plainly', False, look('bitcoin', 'transaction', 'd' * 64))
    except os_chain.Unknown as e:
        check('nothing there is said plainly', 'nothing under it' in str(e), e)


def packages():
    print('plain package commands')
    import os_root
    for yes in ('install -y nginx', 'update -qq', 'install --no-install-recommends -- g++ libfoo:arm64 x=1.2-3~ub', 'remove vim'):
        check(f'apt {yes}', os_root.plain_apt(yes.split()))
    for no in ('install ./mine.deb', 'install /tmp/x.deb', '-o DPkg::Pre-Invoke::=sh install x', '-oDir=/x install y', 'install -c/tmp/conf x',
               '--config-file=/x install y', 'source x', 'install $(id)', '', '-y', 'moo'):
        check(f'not apt {no}', not os_root.plain_apt(no.split()))


def for_real():
    print('the real helper')
    import os_root
    import os_sandbox
    why = ('' if sys.platform == 'linux' else 'needs Linux') or (
        '' if os.geteuid() else 'run this as an ordinary account') or (
        '' if os.environ.get('GITHUB_ACTIONS') or os.environ.get('CAFRESOHQ_TEST_ROOT') else 'set CAFRESOHQ_TEST_ROOT=1 in a container') or (
        '' if os_sandbox.landlock_abi() >= 4 else 'needs Landlock 4') or (
        '' if shutil.which('sudo') and not subprocess.run(['sudo', '-n', 'true'], capture_output=True).returncode else 'needs sudo without a password')
    if why:
        return print(f'  skip  {why}')
    import pwd
    home = pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    os.environ['HOME'] = str(home)
    ws = pathlib.Path(tempfile.mkdtemp(prefix='cafreso-test-', dir=home))
    secret = pathlib.Path(tempfile.mkdtemp(prefix='.cafreso-test-', dir=home))
    atexit.register(shutil.rmtree, ws, True)
    atexit.register(shutil.rmtree, secret, True)
    (secret / 'key').write_text('SECRET')
    path = str(secret / 'root.sock')
    helper = subprocess.Popen(['sudo', '-n', sys.executable, '-I', str(ROOT / 'os_root.py'), '--serve', '--for', str(os.getuid()), path],
                              stdout=subprocess.DEVNULL)
    atexit.register(lambda: subprocess.run(['sudo', '-n', 'kill', str(helper.pid)], capture_output=True))
    door = os_root.Door(path)
    for _ in range(100):
        if os.path.exists(path):
            break
        time.sleep(0.1)
    office = http.server.ThreadingHTTPServer(('127.0.0.1', 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=office.serve_forever, daemon=True).start()
    port = office.server_address[1]

    def run(command, timeout=30):
        return door.ask('run', wait=timeout + 30, command=command, cwd=str(ws), timeout=timeout, ports=[port])
    check('answers the person', door.open())
    r = run('id -u; echo made > made; mkdir d; echo x > d/x')
    check('runs as root', r['out'].strip() == '0', r)
    check('and what it makes there is the person\'s', all((ws / p).stat().st_uid == os.getuid() for p in ('made', 'd', 'd/x')))
    r = run(f'echo hi > /opt/cafreso-test && cat /opt/cafreso-test; rm /opt/cafreso-test')
    check('changes the system', r['out'].strip() == 'hi', r)
    if shutil.which('apt-get'):
        r = run('sudo apt-get -s install bash; echo "exit $?"; command -v apt; apt-get -o Debug::x=1 --version | head -1', 120)
        check('installs packages through the helper', 'exit 0' in r['out'] and os_root.SHIMS + '/apt' in r['out'], r)
    r = run(f'cat {secret}/key; echo x > {secret}/new; su -s /bin/sh -c "cat {secret}/key" "$(id -un {os.getuid()})"; '
            f'cat /proc/{os.getpid()}/environ | wc -c; mount --bind {secret} /mnt && cat /mnt/key; ln {secret}/key {ws}/key; cat {ws}/key')
    check('not the private folders, however it tries', 'SECRET' not in r['out'] and not (secret / 'new').exists()
          and not (ws / 'key').exists(), r)
    r = run(f'''{sys.executable} - <<'P'
import socket
for p in (0, 262):
    try: socket.socket(2, 1, p).connect(("127.0.0.1", {port})); print("REACHED", p)
    except OSError: print("shut")
try: socket.socket().sendto(b"x", 0x20000000, ("127.0.0.1", {port})); print("REACHED by fast open")
except OSError: print("shut")
P''')
    check('not the office, which is where the yes is given', 'REACHED' not in r['out'] and r['out'].count('shut') == 3, r)
    t = time.time()
    r = run('setsid sleep 7655 & sleep 60', 1)
    check('stopped on time', r['timedOut'] and time.time() - t < 10, r)
    check('with everything it started', not subprocess.run(['pgrep', '-f', 'sleep 7655'], capture_output=True).stdout)
    with socket.create_server(('127.0.0.1', 0)) as s:
        free = s.getsockname()[1]
    k = door.ask('keep', command=f'{sys.executable} -u -m http.server --bind 127.0.0.1 {free}', cwd=str(ws), ports=[port], agent='Mika', name='site')

    def reach():
        try:
            socket.create_connection(('127.0.0.1', free), 2).close()
            return True
        except OSError:
            return False
    time.sleep(2)       # long after the request that started it is over
    check('a server keeps running, and the person can open it', k['running'] and reach(), k)
    door.ask('stop', id=k['id'])
    check('until it is stopped', not reach() and not [x for x in door.ask('list')['kept'] if x['running']])
    door.ask('keep', command='exec sleep 7656', cwd=str(ws), ports=[port], agent='Mika', name='left')
    r = subprocess.run(['sudo', '-n', '-u', '#65534', sys.executable, '-c',
                        f'import socket; s = socket.socket(socket.AF_UNIX); s.connect({path!r})'], capture_output=True)
    check('another account gets no answer', r.returncode != 0)
    subprocess.run(['sudo', '-n', 'pkill', '-9', '-f', f'os_root.py --serve --for {os.getuid()} {path}'])
    time.sleep(1)
    check('nothing is left if the helper goes', not subprocess.run(['pgrep', '-f', 'sleep 7656'], capture_output=True).stdout)


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rules(pathlib.Path(tmp).resolve())
    chains()
    packages()
    for_real()
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
