#!/usr/bin/env python3
"""Full control of a Cafreso Linux desktop, for coworkers the person has said yes to.

The office never runs as root. This small helper does, on the person's own
desktop, and the office asks it to run commands. A Studio member's office lives
in a container of its own with no root in it at all; the two share the home
folder, so they meet at a socket there: ~/.cafresohq/root.sock.

    sudo python3 -I os_root.py --serve --for UID

It answers only the person's own account. On Cafreso Linux that account can use
sudo without a password already, so this opens nothing that was shut. Who among
the coworkers may use it is the office's business (os_tools.py).

Root here can install, build, change and run anything on this desktop. Two
things stay shut, held by the kernel (Landlock) rather than by asking nicely:

  * private folders: the hidden ones in the home folder (sign-ins, wallets,
    keys, browser profiles), and the office's records
  * the office's port, so a command cannot answer its own approval card

That is a guard rail and not a wall. Root can change the programs the person
runs later, and those run outside it. It keeps a mistake or a nosy web page away
from the keys; it does not hold a determined attacker.

Standard library only. Linux only.
"""
import ctypes
import json
import os
import re
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time

if __name__ == '__main__':      # python3 -I leaves this folder off the path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import os_sandbox as box
from os_sandbox import SandboxError

if sys.platform == 'linux':
    import resource     # the office loads this file on Windows too

LOGS = '/var/log/cafreso-coworkers'
MAX_KEPT = 12
SHIMS = '/usr/local/lib/cafreso-root'
APT_SOCK = '/run/cafreso-root-apt.sock'
_LOG_CAP = 20 << 20
_OUT_CAP = 40000


# ── What stays shut ─────────────────────────────────────────────────────────
def closed_paths(home, more=()):
    """Resolved paths no command may open."""
    # Keep this to the home folder. Closing something inside, say, /usr/lib means
    # nothing new can be made in /usr/lib either, and then apt cannot work.
    out = {os.path.realpath(p) for p in more}
    try:
        out |= {os.path.join(home, n) for n in os.listdir(home) if n.startswith('.')}
    except OSError:
        pass
    return sorted(p for p in out if os.path.lexists(p))


def _open_paths(closed):
    """The fewest folders that cover the whole disk except `closed`."""
    closed = set(closed)

    def walk(p):
        if p in closed:
            return
        if not any(c.startswith(p.rstrip('/') + '/') for c in closed):
            yield p
            return
        for name in sorted(os.listdir(p)):
            child = os.path.join(p, name)
            if not os.path.islink(child):
                yield from walk(child)
    return list(walk('/'))


def _landlock(home, closed, ports):
    abi = box.landlock_abi()
    if abi < 4:
        raise SandboxError('this Linux kernel cannot keep a root command away from the office')
    attr = struct.pack('=QQQ', box._FS_RW, box._NET_BIND | box._NET_CONNECT, 0)
    rules = box._sys(box._NR_LANDLOCK_CREATE, ctypes.c_char_p(attr), ctypes.c_size_t(16), ctypes.c_uint32(0))

    def allow(path, rights):
        try:
            fd = os.open(path, box._O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            return              # gone since it was listed
        try:
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                rights &= box._FS_FILE_RIGHTS
            box._sys(box._NR_LANDLOCK_ADD, ctypes.c_int(rules), ctypes.c_int(1),
                     ctypes.c_char_p(struct.pack('=Qi', rights, fd)), ctypes.c_uint32(0))
        finally:
            os.close(fd)
    for path in _open_paths(closed_paths(home, closed)):
        allow(path, box._FS_RW)
    # `ls /` and `ls ~` work. The names inside closed folders show too; nothing in them opens.
    allow('/', box._FS_READ_DIR)
    # There is no "every port but one", so: every port, one by one. About a tenth of a second.
    for port in range(65536):
        if port not in ports:
            box._sys(box._NR_LANDLOCK_ADD, ctypes.c_int(rules), ctypes.c_int(2),
                     ctypes.c_char_p(struct.pack('=QQ', box._NET_BIND | box._NET_CONNECT, port)),
                     ctypes.c_uint32(0))
    box._sys(box._NR_LANDLOCK_RESTRICT, ctypes.c_int(rules), ctypes.c_uint32(0))
    os.close(rules)


# ── One command and everything it starts ────────────────────────────────────
def _hand_back(folder, home, uid, gid):
    """What root made in the person's folder becomes the person's. Works on open
    folders and never through a link, so nothing outside can be swapped in."""
    folder = os.path.realpath(folder)
    if folder == home or not folder.startswith(home + '/'):
        return
    try:
        for _, dirs, files, fd in os.fwalk(folder, follow_symlinks=False):
            for name in dirs + files:
                try:
                    if os.stat(name, dir_fd=fd, follow_symlinks=False).st_uid == 0:
                        os.chown(name, uid, gid, dir_fd=fd, follow_symlinks=False)
                except OSError:
                    pass
    except OSError:
        pass


def _supervise(fd):
    """Run one command, stop all it started, hand back its files. The exit code
    goes out on `fd`. SIGTERM ends it early, and so does the helper going away.
    (Not PDEATHSIG: that fires when the helper's thread ends, not the helper.)"""
    with os.fdopen(os.dup(fd)) as f:
        spec = json.loads(f.readline())
    sock = socket.socket(fileno=fd)
    ending = []
    signal.signal(signal.SIGTERM, lambda *_: ending.append('stopped'))
    box._prctl(box._PR_SET_CHILD_SUBREAPER, 1)
    err_r, err_w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(err_r)
            sock.close()
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            os.setsid()
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            os.chdir(spec['cwd'])
            box._prctl(box._PR_SET_NO_NEW_PRIVS, 1)
            _landlock(spec['home'], spec['closed'], frozenset(spec['ports']))
            box._seccomp('root')
            os.execve('/bin/bash', ['bash', '-lc', f'PATH={SHIMS}:$PATH\n' + spec['command']], spec['env'])
        except BaseException as e:      # noqa: BLE001 - nothing may run unguarded
            os.write(err_w, str(e).encode()[:500] or b'unknown')
            os._exit(126)
    os.close(err_w)
    null = os.open(os.devnull, os.O_RDWR)
    for n in (0, 1, 2):
        os.dup2(null, n)
    failed = b''
    while chunk := os.read(err_r, 500):
        failed += chunk
    deadline = time.monotonic() + spec['timeout'] if spec['timeout'] else None
    tidy, rc, timed_out = time.monotonic() + 30, None, False
    while rc is None:
        done, st = os.waitpid(pid, os.WNOHANG)
        if done:
            rc = os.waitstatus_to_exitcode(st)
            break
        if not ending and select.select([sock], [], [], 0)[0]:
            ending.append('the helper has gone')
        if ending or (deadline and time.monotonic() > deadline):
            timed_out = not ending
            rc = -15
            break
        if time.monotonic() > tidy:     # a long-running program keeps making files
            _hand_back(spec['cwd'], spec['home'], spec['uid'], spec['gid'])
            tidy = time.monotonic() + 60
        time.sleep(0.02)
    if rc == -15 and not failed:        # ask first, then insist
        try:
            os.killpg(pid, signal.SIGTERM)
            until = time.monotonic() + 3
            while time.monotonic() < until and not os.waitpid(pid, os.WNOHANG)[0]:
                time.sleep(0.02)
        except (OSError, ChildProcessError):
            pass
    box._sweep()
    _hand_back(spec['cwd'], spec['home'], spec['uid'], spec['gid'])
    out = {'error': failed.decode('utf-8', 'replace')} if failed else {'rc': rc, 'timedOut': timed_out}
    try:
        sock.sendall(json.dumps(out).encode())
    except OSError:
        pass
    return 0


# ── Packages ────────────────────────────────────────────────────────────────
# dpkg replaces entries in / itself, and Landlock cannot allow that without
# allowing the same inside private folders. So a plain apt command, from the
# person's own package sources, is run by the helper, outside the guard. Plain
# means names and everyday flags: nothing that names a file or a command to run.
_APT_DO = frozenset(('update', 'install', 'reinstall', 'remove', 'purge', 'autoremove', 'upgrade', 'full-upgrade', 'dist-upgrade'))
_APT_FLAG = re.compile(r'-[yqsfV]+|-q=\d|--(yes|assume-yes|quiet|no-remove|no-install-recommends|install-recommends|'
                       r'no-upgrade|only-upgrade|reinstall|purge|auto-remove|autoremove|fix-broken|allow-downgrades|'
                       r'fix-missing|simulate|dry-run|download-only|show-progress)|--')
_APT_WORD = re.compile(r'[a-z0-9][a-z0-9+.-]*(:[a-z0-9-]+)?([=][\w.+:~-]+|/[a-z-]+)?[+-]?', re.A)


def plain_apt(args):
    words = [a for a in args if not a.startswith('-')]
    return bool(words) and words[0] in _APT_DO and all(
        (_APT_FLAG if a.startswith('-') else _APT_WORD).fullmatch(a) for a in args)


def _apt_shim(args):
    """What `apt` and `apt-get` are to a root command."""
    if plain_apt(args):
        proxies = {k: v for k, v in os.environ.items() if k.lower() in ('http_proxy', 'https_proxy', 'no_proxy')}
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.connect(APT_SOCK)
                s.sendall(json.dumps({'args': args, 'env': proxies}).encode() + b'\n')
                tail = b''
                while chunk := s.recv(65536):   # the words, then a zero byte and the exit code
                    tail += chunk
                    os.write(1, tail[:-8])
                    tail = tail[-8:]
            words, _, code = tail.rpartition(b'\0')
            os.write(1, words)
            return int(code)
        except (OSError, ValueError):
            pass
    os.execv('/usr/bin/apt-get', ['apt-get', *args])


def _apt_door():
    os.makedirs(SHIMS, mode=0o755, exist_ok=True)
    me = os.path.abspath(__file__)
    for name, text in (('apt-get', f'exec {sys.executable} -I {me} --apt "$@"'),
                       ('apt', f'exec {sys.executable} -I {me} --apt "$@"'),
                       # Already root, and the real one would drop these from the path.
                       ('sudo', 'case "$1" in -*|*=*|"") exec /usr/bin/sudo "$@";; esac; exec "$@"')):
        with open(os.path.join(SHIMS, name), 'w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o755)
            f.write(f'#!/bin/sh\n{text}\n')
    try:
        os.unlink(APT_SOCK)
    except FileNotFoundError:
        pass
    door = socket.socket(socket.AF_UNIX)
    old = os.umask(0o177)
    door.bind(APT_SOCK)
    os.umask(old)
    door.listen(4)

    def answer(conn):
        with conn:
            try:
                raw = b''
                while not raw.endswith(b'\n') and len(raw) < 100_000:
                    raw += conn.recv(65536) or b'\n'
                req = json.loads(raw)
                if not plain_apt(req['args']):
                    return
                p = subprocess.Popen(['/usr/bin/apt-get', '-o', 'DPkg::Lock::Timeout=120', *req['args']], cwd='/',
                                     stdin=subprocess.DEVNULL, stdout=conn.fileno(), stderr=subprocess.STDOUT, start_new_session=True,
                                     env={**{k: str(v) for k, v in req['env'].items()}, 'DEBIAN_FRONTEND': 'noninteractive',
                                          'NEEDRESTART_MODE': 'a', 'HOME': '/root', 'LANG': 'C.UTF-8',
                                          'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'})
                conn.sendall(b'\0%d' % p.wait())
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass

    def loop():
        while True:
            threading.Thread(target=answer, args=(door.accept()[0],), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()


class Helper:
    def __init__(self, uid):
        import pwd
        who = pwd.getpwuid(uid)
        self.uid, self.gid, self.user = uid, who.pw_gid, who.pw_name
        self.home = os.path.realpath(who.pw_dir)
        self.kept, self.lock, self.count = {}, threading.Lock(), 0

    def _start(self, req, stdout, timeout):
        cwd = os.path.realpath(req['cwd'])
        if not os.path.isdir(cwd):
            raise SandboxError('that working folder is not on this desktop')
        spec = {'command': str(req['command']), 'cwd': cwd, 'home': self.home, 'uid': self.uid, 'gid': self.gid,
                'timeout': timeout, 'ports': [int(p) for p in req.get('ports', [])],
                'closed': [str(p) for p in req.get('closed', [])],
                'env': {'HOME': '/root', 'USER': 'root', 'LOGNAME': 'root', 'LANG': 'C.UTF-8', 'TERM': 'dumb',
                        'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
                        'DEBIAN_FRONTEND': 'noninteractive', 'NEEDRESTART_MODE': 'a'}}
        ours, theirs = socket.socketpair()
        with theirs:
            proc = subprocess.Popen(
                [sys.executable, '-I', os.path.abspath(__file__), '--supervise', str(theirs.fileno())],
                pass_fds=(theirs.fileno(),), stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT,
                env={'LC_ALL': 'C.UTF-8', 'PATH': '/usr/bin:/bin'}, cwd='/')
        ours.sendall(json.dumps(spec).encode() + b'\n')
        return proc, ours

    @staticmethod
    def _verdict(ours):
        with ours:
            raw = b''
            while chunk := ours.recv(4096):
                raw += chunk
        return json.loads(raw or b'{"error": "the command was stopped from outside"}')

    def run(self, req, conn):
        timeout = max(1, min(int(req.get('timeout', 120)), 3600))
        proc, ours = self._start(req, subprocess.PIPE, timeout)
        head, tail, total = b'', b'', 0
        while True:
            ready = select.select([proc.stdout, *([conn] if conn else [])], [], [])[0]
            if conn in ready and not conn.recv(1):      # the office has gone: so has the question
                proc.terminate()
                conn = None
                continue
            chunk = proc.stdout.read1(65536) if proc.stdout in ready else None
            if chunk == b'':
                break
            if chunk:
                total += len(chunk)
                room = _OUT_CAP // 2 - len(head)
                if room > 0:
                    head, chunk = head + chunk[:room], chunk[room:]
                tail = (tail + chunk)[-_OUT_CAP // 2:]
        out = self._verdict(ours)
        proc.wait()
        cut = max(0, total - len(head) - len(tail))
        middle = f'\n…({cut} bytes left out)…\n' if cut else ''
        return {**out, 'out': head.decode('utf-8', 'replace') + middle + tail.decode('utf-8', 'replace')}

    def keep(self, req, _conn):
        with self.lock:
            if sum(k['proc'].poll() is None for k in self.kept.values()) >= MAX_KEPT:
                raise SandboxError(f'{MAX_KEPT} programs are already being kept running; stop one first')
            for old in [i for i, k in self.kept.items() if k['proc'].poll() is not None][:-20]:
                del self.kept[old]
            self.count += 1
            jid = f'{int(time.time()):x}-{self.count}'
            os.makedirs(LOGS, mode=0o755, exist_ok=True)
            log = os.path.join(LOGS, jid + '.log')
            with open(log, 'wb') as f:
                proc, ours = self._start(req, f, 0)
            k = self.kept[jid] = {'proc': proc, 'log': log, 'name': str(req.get('name') or req['command'])[:80],
                                  'agent': str(req.get('agent', ''))[:60], 'command': str(req['command']),
                                  'cwd': str(req['cwd']), 'started': time.time(), 'verdict': None}

        def watch():
            k['verdict'] = self._verdict(ours)
            proc.wait()
        threading.Thread(target=watch, daemon=True).start()
        for _ in range(30):             # long enough to see it fall over at once
            time.sleep(0.1)
            if k['verdict']:
                break
        return self._about(jid, k, 4000)

    def _about(self, jid, k, tail=0):
        out = {n: k[n] for n in ('name', 'agent', 'command', 'cwd', 'started')}
        out.update(id=jid, running=k['proc'].poll() is None, **(k['verdict'] or {}))
        if tail:
            with open(k['log'], 'rb') as f:
                size = f.seek(0, 2)
                f.seek(max(0, size - tail))
                out['out'] = f.read().decode('utf-8', 'replace')
            if size > _LOG_CAP:
                os.truncate(k['log'], 0)
        return out

    def _kept(self, req):
        k = self.kept.get(str(req.get('id')))
        if not k:
            raise SandboxError('nothing is being kept running under that id')
        return k

    def log(self, req, _conn):
        return self._about(req['id'], self._kept(req), _OUT_CAP)

    def list(self, _req, _conn):
        return {'kept': [self._about(i, k) for i, k in list(self.kept.items())]}

    def stop(self, req, _conn):
        k = self._kept(req)
        k['proc'].terminate()
        try:
            k['proc'].wait(15)
        except subprocess.TimeoutExpired:
            k['proc'].kill()
        return self._about(req['id'], k)

    def hello(self, _req, _conn):
        return {'user': self.user, 'home': self.home}

    def answer(self, conn):
        with conn:
            _, uid, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != self.uid:
                return
            try:
                conn.settimeout(20)
                raw = b''
                while not raw.endswith(b'\n'):
                    chunk = conn.recv(65536)
                    if not chunk or len(raw) > 4_000_000:
                        return
                    raw += chunk
                conn.settimeout(None)
                req = json.loads(raw)
                op = req.get('op')
                if op not in ('hello', 'run', 'keep', 'list', 'log', 'stop'):
                    raise SandboxError('unknown request')
                out = {'ok': True, **getattr(self, op)(req, conn)}
            except (SandboxError, KeyError, ValueError, TypeError, AttributeError) as e:
                out = {'ok': False, 'error': str(e)}
            except OSError as e:
                out = {'ok': False, 'error': e.strerror or 'that did not work'}
            try:
                conn.sendall(json.dumps(out).encode() + b'\n')
            except OSError:
                pass


def serve(uid, path):
    me = Helper(uid)
    path = path or os.path.join(me.home, '.cafresohq', 'root.sock')
    # As the person, so a link in their folder cannot aim root at something else.
    os.setegid(me.gid)
    os.seteuid(uid)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    sock = socket.socket(socket.AF_UNIX)
    old = os.umask(0o177)
    sock.bind(path)
    os.umask(old)
    os.seteuid(0)
    os.setegid(0)
    sock.listen(16)
    _apt_door()
    print(f'ready for {me.user} at {path}', flush=True)
    while True:
        conn, _ = sock.accept()
        threading.Thread(target=me.answer, args=(conn,), daemon=True).start()


# ── The office's side ───────────────────────────────────────────────────────
class Door:
    """Asks the helper on the desktop. Unprivileged, like the rest of the office."""

    def __init__(self, path=''):
        self.path = path or os.environ.get('CAFRESOHQ_ROOT_SOCKET') or \
            os.path.join(os.path.expanduser('~'), '.cafresohq', 'root.sock')
        self._seen = (0, False)

    def ask(self, op, wait=30, **req):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(wait)
            try:
                s.connect(self.path)
                s.sendall(json.dumps({'op': op, **req}).encode() + b'\n')
                raw = b''
                while not raw.endswith(b'\n'):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    raw += chunk
                out = json.loads(raw)
            except (OSError, ValueError):
                raise SandboxError('the desktop is not answering; full control needs the Cafreso Linux desktop open')
        if not out.pop('ok', False):
            raise SandboxError(out.get('error') or 'the desktop said no')
        return out

    def open(self):
        """True while a helper is there to ask. Remembered for a few seconds."""
        at, yes = self._seen
        if time.monotonic() - at > 5 or not at:
            try:
                yes = os.path.exists(self.path) and bool(self.ask('hello', wait=3))
            except SandboxError:
                yes = False
            self._seen = (time.monotonic(), yes)
        return yes


def main(argv):
    if argv[:1] == ['--supervise']:
        return _supervise(int(argv[1]))
    if argv[:1] == ['--apt']:
        return _apt_shim(argv[1:])
    if argv[:2] == ['--serve', '--for'] and re.fullmatch(r'[1-9]\d*', argv[2]) and len(argv) in (3, 4):
        if os.geteuid() != 0:
            sys.exit('this part runs as root')
        return serve(int(argv[2]), argv[3] if len(argv) == 4 else '')
    sys.exit('usage: os_root.py --serve --for UID [SOCKET]')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
