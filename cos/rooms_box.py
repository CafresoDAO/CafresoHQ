#!/usr/bin/env python3
"""A room's own Linux computer, built from what an ordinary account may do.

This file is a program as well as a module. The office starts it; it never
runs inside the office's own process.

    rooms_box.py keep  SPEC READY_FD   become the first process of a room
    rooms_box.py enter SPEC            run one command inside a room
    rooms_box.py probe DIR [UID GID]   can this machine build a room? JSON out

A room is a set of Linux namespaces that belong to one unprivileged account:

  users      the coworker is root inside. Outside, that root is the office's
             own account (or, when the office itself is root, a plain account
             with no rights at all), so being root in a room is being nobody
             special on the real computer.
  mounts     its own disk: the room base (or this computer's programs, read
             only) with the room's own layer on top. Everything installed or
             changed lands in that layer. The person's home, the office's
             folder and every other room are simply not there.
  processes  its own process list. The first process is this file ("the
             keeper"). When the keeper ends, the kernel ends everything else
             in the room, so nothing can be left running behind it.
  network    its own, with only a loopback of its own. 127.0.0.1 inside a room
             is the room, never the office. The one way out is a socket file
             the office listens on: its gate to public web sites.

Standard library only, and everything is imported at the top: after the room's
disk replaces this computer's, there may be no Python to import from.
"""
import array            # noqa: F401  (socket.recv_fds needs it after the pivot)
import ctypes
import errno
import json
import os
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

try:
    import fcntl
    import resource
except ImportError:                 # not Linux: the office only needs to load this file
    fcntl = resource = None

NEWNS, NEWUTS, NEWIPC = 0x00020000, 0x04000000, 0x08000000
NEWUSER, NEWPID, NEWNET = 0x10000000, 0x20000000, 0x40000000
MS_RDONLY, MS_NOSUID, MS_NODEV, MS_NOEXEC, MS_REMOUNT = 1, 2, 4, 8, 32
MS_BIND, MS_REC, MS_PRIVATE = 4096, 16384, 1 << 18
MNT_DETACH = 2
PR_SET_DUMPABLE = 4
_PIVOT = {'x86_64': 155, 'aarch64': 41, 'arm64': 41}

GATE_PORT = 3128                    # inside the room only: the way to public web sites
SUDO_NAME = b'\0cafreso-room-sudo'  # an address only this room's network has
WORKER_ID = 1000                    # the everyday account inside a room
ALONE_FOR = 20 * 60                 # a room whose office has gone this long ends itself

_libc = ctypes.CDLL(None, use_errno=True) if sys.platform == 'linux' else None


def _b(s):
    return None if s is None else os.fsencode(s)


def _fail(what):
    e = ctypes.get_errno()
    raise OSError(e, '%s: %s' % (what, os.strerror(e)))


def mount(src, dst, fstype=None, flags=0, data=None):
    _libc.mount.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p)
    if _libc.mount(_b(src), _b(dst), _b(fstype), flags, _b(data)) != 0:
        _fail('mount %s' % dst)


def _unshare(flags):
    if _libc.unshare(ctypes.c_int(flags)) != 0:
        _fail('unshare')


def _put(path, text):
    with open(path, 'w') as f:
        f.write(text)


def _step_down(spec):
    """An office running as root hands the room to a plain account first."""
    if spec.get('uid') and os.geteuid() == 0:
        os.setgroups([])
        os.setgid(spec['gid'])
        os.setuid(spec['uid'])
        _libc.prctl(PR_SET_DUMPABLE, ctypes.c_ulong(1), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0))


def _join(spec):
    """Count this process against the room's limits, where there are any."""
    for path in spec.get('cgroups') or ():
        try:
            _put(os.path.join(path, 'cgroup.procs'), str(os.getpid()))
        except OSError:
            pass


WIDE = 65536                    # accounts a room has when the office is root and can hand out a range


def _new_world(spec):
    """Leave for namespaces of our own, as their root.

    An ordinary office can give a room one account: its own, which is root
    inside. An office that is root steps down first, and gives the room a whole
    range of accounts that exist nowhere else on the computer, so packages that
    make accounts of their own install as they would on a real machine."""
    if spec.get('uid') and os.geteuid() == 0:
        me = os.getpid()
        go_r, go_w = os.pipe()
        ok_r, ok_w = os.pipe()
        helper = os.fork()
        if helper == 0:                     # stays root just long enough to write the two lists
            try:
                os.close(go_w), os.close(ok_r)
                os.read(go_r, 1)
                _put('/proc/%d/uid_map' % me, '0 %d %d' % (spec['uid'], WIDE))
                _put('/proc/%d/gid_map' % me, '0 %d %d' % (spec['gid'], WIDE))
                os.write(ok_w, b'k')
            finally:
                os._exit(0)
        os.close(go_r), os.close(ok_w)
        _step_down(spec)
        _unshare(NEWUSER)
        os.write(go_w, b'1')
        good = os.read(ok_r, 1)
        os.waitpid(helper, 0)
        os.close(go_w), os.close(ok_r)
        if good != b'k':
            raise OSError(errno.EPERM, 'the room could not be given its accounts')
    else:
        uid, gid = os.geteuid(), os.getegid()
        _unshare(NEWUSER)
        _put('/proc/self/setgroups', 'deny')
        _put('/proc/self/uid_map', '0 %d 1' % uid)
        _put('/proc/self/gid_map', '0 %d 1' % gid)
    _unshare(NEWNS | NEWPID | NEWNET | NEWIPC | NEWUTS)


def _overlay(m, layers, target):
    name = m['name']
    lower = ['sys/layers/%d/%s' % (n, name) for n in sorted(layers, reverse=True)
             if os.path.isdir('sys/layers/%d/%s' % (n, name))] + list(m['lower'])
    opts = 'lowerdir=%s,upperdir=sys/upper/%s,workdir=sys/work/%s' % (':'.join(lower), name, name)
    try:
        mount('overlay', target, 'overlay', 0, opts + ',userxattr')
        return
    except OSError as first:
        try:
            mount('overlay', target, 'overlay', 0, opts)
            return
        except OSError:
            pass
        fuse = shutil.which('fuse-overlayfs')       # older kernels, and disks the kernel's own will not sit on
        if fuse and subprocess.call([fuse, '-o', opts, target], stdin=subprocess.DEVNULL) == 0:
            return
        raise first


_OPTS = {'nosuid': MS_NOSUID, 'nodev': MS_NODEV, 'noexec': MS_NOEXEC, 'noatime': 1024, 'nodiratime': 2048,
         'relatime': 1 << 21}


def _read_only(target):
    """Make a borrowed folder, and every disk attached inside it, read only."""
    here = os.getcwd()
    top = os.path.join(here, target)
    with open('/proc/self/mountinfo') as f:
        rows = [ln.split() for ln in f]
    for row in rows:
        at = row[4].replace('\\040', ' ')
        if at == top or at.startswith(top + '/'):
            flags = MS_REMOUNT | MS_BIND | MS_RDONLY
            for o in row[5].split(','):
                flags |= _OPTS.get(o, 0)
            try:
                mount(None, os.path.relpath(at, here), None, flags)
            except OSError:
                if at == top:
                    raise


def _build(spec):
    """Put the room's disk together under ./mnt and move into it. The working
    folder is the room's own folder, and every path of ours is relative to it:
    a room need not be able to walk the folders above its own."""
    mount(None, '/', None, MS_REC | MS_PRIVATE)
    for m in spec['mounts']:
        try:
            _overlay(m, spec.get('layers') or (), os.path.join('mnt', m['at']))
        except OSError:
            if not m['at'] or not m.get('borrow'):
                raise
            # Other disks are attached inside that folder, and the kernel will not
            # layer over those from here. The room gets it as it is, read only.
            mount(m['lower'][-1], os.path.join('mnt', m['at']), None, MS_BIND | MS_REC)
            _read_only(os.path.join('mnt', m['at']))
        if not m['at']:
            for d in spec.get('dirs') or ():
                os.makedirs(os.path.join('mnt', d.lstrip('/')), exist_ok=True)
            for d in ('tmp', 'var/tmp'):
                os.chmod(os.path.join('mnt', d), 0o1777)
            for name, to in spec.get('links') or ():
                if not os.path.lexists(os.path.join('mnt', name)):
                    os.symlink(to, os.path.join('mnt', name))
    mount('proc', 'mnt/proc', 'proc', MS_NOSUID | MS_NODEV | MS_NOEXEC)
    mount('tmpfs', 'mnt/dev', 'tmpfs', MS_NOSUID, 'mode=755,size=4m')
    for d in ('null', 'zero', 'full', 'random', 'urandom', 'tty'):
        open('mnt/dev/' + d, 'w').close()
        mount('/dev/' + d, 'mnt/dev/' + d, None, MS_BIND)
    os.mkdir('mnt/dev/pts')
    os.mkdir('mnt/dev/shm')
    mount('devpts', 'mnt/dev/pts', 'devpts', MS_NOSUID | MS_NOEXEC, 'newinstance,ptmxmode=0666,mode=620')
    mount('tmpfs', 'mnt/dev/shm', 'tmpfs', MS_NOSUID | MS_NODEV, 'mode=1777,size=%dm' % spec.get('shm_mb', 256))
    for name, to in (('ptmx', 'pts/ptmx'), ('fd', '/proc/self/fd'), ('stdin', '/proc/self/fd/0'),
                     ('stdout', '/proc/self/fd/1'), ('stderr', '/proc/self/fd/2')):
        os.symlink(to, 'mnt/dev/' + name)
    try:
        mount('sysfs', 'mnt/sys', 'sysfs', MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC)
    except OSError:
        pass                        # some programs count processors there; none need it
    for src, at in spec.get('binds') or ():
        mount(src, os.path.join('mnt', at.lstrip('/')), None, MS_BIND | MS_REC)
    for at in spec.get('hide') or ():
        if os.path.isdir(os.path.join('mnt', at.lstrip('/'))):
            mount('tmpfs', os.path.join('mnt', at.lstrip('/')), 'tmpfs', MS_RDONLY, 'mode=555,size=64k')
    os.chdir('mnt')
    if _libc.syscall(ctypes.c_long(_PIVOT[os.uname().machine]), b'.', b'.') != 0:
        _fail('pivot_root')
    if _libc.umount2(b'.', MNT_DETACH) != 0:
        _fail('leaving the old disk')
    os.chdir('/')
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        fcntl.ioctl(s, 0x8914, struct.pack('16sH14s', b'lo', 1, b''))     # the room's own loopback, up
    finally:
        s.close()
    socket.sethostname(spec.get('hostname') or 'room')


# ── The keeper: the first process of a room ─────────────────────────────────
def _pump(a, b):
    peer, live = {a: b, b: a}, [a, b]
    try:
        while live:
            ready = select.select(live, [], [], 600)[0]
            if not ready:
                return
            for s in ready:
                data = s.recv(65536)
                if data:
                    peer[s].sendall(data)
                else:
                    live.remove(s)
                    try:
                        peer[s].shutdown(socket.SHUT_WR)
                    except OSError:
                        return
    except OSError:
        pass
    finally:
        a.close()
        b.close()


def _gate():
    """127.0.0.1:3128 in the room leads to the office's gate, and nowhere else."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', GATE_PORT))
    srv.listen(64)
    while True:
        conn, _ = srv.accept()
        out = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            out.connect('/run/cafreso/gate.sock')
        except OSError:
            conn.close()
            out.close()
            continue
        threading.Thread(target=_pump, args=(conn, out), daemon=True).start()


_ended = {}                 # pid -> exit code, for what the keeper started itself
_ended_cv = threading.Condition()


def _sudo_one(conn):
    """`sudo ...` typed by the everyday account: the keeper, which is root in
    this room and nothing outside it, runs the command on the caller's own
    terminal."""
    fds = []
    try:
        msg, fds, _, _ = socket.recv_fds(conn, 1 << 20, 3)
        ask = json.loads(msg.decode('utf-8'))
        if len(fds) != 3:
            return
        p = subprocess.Popen(ask['argv'], stdin=fds[0], stdout=fds[1], stderr=fds[2], cwd=ask.get('cwd') or '/',
                             env=ask.get('env') or {}, start_new_session=True)
    except (OSError, ValueError, KeyError) as e:
        try:
            conn.sendall(json.dumps({'code': 127, 'error': str(e)}).encode())
        except OSError:
            pass
        conn.close()
        return
    finally:
        for fd in fds:
            os.close(fd)
    conn.setblocking(False)
    while True:
        with _ended_cv:
            if p.pid in _ended:
                code = _ended.pop(p.pid)
                break
            _ended_cv.wait(0.2)
        try:                                    # the caller went away: so does its command
            if conn.recv(1) == b'':
                os.killpg(p.pid, signal.SIGKILL)
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            pass
    try:
        conn.setblocking(True)
        conn.sendall(json.dumps({'code': code}).encode())
    except OSError:
        pass
    conn.close()


def _sudo():
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SUDO_NAME)
    srv.listen(16)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=_sudo_one, args=(conn,), daemon=True).start()


def keep(spec, ready_fd):
    os.chdir(spec['dir'])
    log = os.open('ctl/keeper.log', os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0), os.dup2(log, 1), os.dup2(log, 2)
    _join(spec)

    def say(**kw):
        os.write(ready_fd, (json.dumps(kw) + '\n').encode())
    try:
        _new_world(spec)
        pid = os.fork()
    except OSError as e:
        say(error=str(e))
        return 1
    if pid:
        say(pid=pid)
        return 0                    # the keeper stays; the office knows it by this number
    try:
        os.setsid()
        _build(spec)
    except BaseException as e:      # noqa: BLE001
        say(error=str(e))
        os._exit(1)
    if spec.get('probe'):
        say(ok=True)
        os._exit(0)
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGCHLD})
    for fn in (_gate, _sudo):
        threading.Thread(target=fn, daemon=True).start()
    say(ok=True)
    os.close(ready_fd)
    while True:
        signal.sigtimedwait({signal.SIGCHLD}, 15)
        while True:
            try:
                done, st = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if not done:
                break
            with _ended_cv:
                _ended[done] = os.waitstatus_to_exitcode(st)
                if len(_ended) > 256:
                    _ended.pop(next(iter(_ended)))
                _ended_cv.notify_all()
        try:                        # an office that never came back leaves nothing running
            if time.time() - os.stat('/run/cafreso/alive').st_mtime > ALONE_FOR:
                os._exit(0)
        except OSError:
            pass


# ── One command in a room ───────────────────────────────────────────────────
def _limits(lim):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for name, key in (('RLIMIT_NPROC', 'procs'), ('RLIMIT_FSIZE', 'file'), ('RLIMIT_DATA', 'data')):
        want = lim.get(key)
        if not want:
            continue
        soft, hard = resource.getrlimit(getattr(resource, name))
        want = want if hard < 0 else min(want, hard)
        try:
            resource.setrlimit(getattr(resource, name), (want, want))
        except (OSError, ValueError):
            pass
    try:                            # short of memory, a room goes first and not the desktop
        _put('/proc/self/oom_score_adj', '1000')
    except OSError:
        pass


def enter(spec):
    """Join the room whose keeper is spec['pid'] and run spec['argv'] there.
    Exits with the command's own code."""
    _join(spec)
    _step_down(spec)
    fds = [os.open('/proc/%d/ns/%s' % (spec['pid'], n), os.O_RDONLY) for n in ('user', 'pid', 'net', 'ipc', 'uts', 'mnt')]
    for fd in fds:
        if _libc.setns(fd, 0) != 0:
            _fail('could not go into the room')
        os.close(fd)
    pid = os.fork()
    if pid == 0:
        try:
            os.setsid()
            _limits(spec.get('limits') or {})
            if not spec.get('root'):            # the everyday account: root's files are its own, root's powers are not
                _unshare(NEWUSER)
                try:
                    _put('/proc/self/setgroups', 'deny')
                except OSError:
                    pass
                _put('/proc/self/uid_map', '%d 0 1' % WORKER_ID)
                _put('/proc/self/gid_map', '%d 0 1' % WORKER_ID)
            try:
                os.chdir(spec.get('cwd') or '/')
            except OSError:
                os.chdir('/')
            os.execvpe(spec['argv'][0], spec['argv'], spec.get('env') or {})
        except BaseException as e:      # noqa: BLE001
            try:
                os.write(2, ('The room could not start that: %s\n' % e).encode())
            finally:
                os._exit(127)

    def end(*_):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)
    while True:
        try:
            _, st = os.waitpid(pid, 0)
            break
        except InterruptedError:
            continue
    code = os.waitstatus_to_exitcode(st)
    return code if code >= 0 else 128 - code


# What `sudo` is inside a room (the office puts this text in the room's own
# /run/cafreso/bin). It asks the keeper, and runs on the caller's terminal.
SUDO_SHIM = r'''#!/usr/bin/env python3
import json, os, socket, sys
a = sys.argv[1:]
while a and a[0].startswith('-'):
    if a[0] in ('-u', '-g', '-C', '-p', '-h', '-D', '-R', '-T'):
        a = a[2:]
    elif a[0] == '--':
        a = a[1:]
        break
    else:
        a = a[1:]
env = dict(os.environ)
while a and '=' in a[0] and not a[0].startswith('/'):
    k, v = a[0].split('=', 1)
    env[k] = v
    a = a[1:]
if not a:
    sys.exit(0)
if os.geteuid() == 0 and os.path.exists('/proc/self/uid_map') and open('/proc/self/uid_map').read().split()[:1] == ['0']:
    os.execvpe(a[0], a, env)
env.update(HOME='/root', USER='root', LOGNAME='root')
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    s.connect(b'\0cafreso-room-sudo')
    socket.send_fds(s, [json.dumps({'argv': a, 'cwd': os.getcwd(), 'env': env}).encode()], [0, 1, 2])
    out = b''
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        out += chunk
    r = json.loads(out or b'{}')
except (OSError, ValueError) as e:
    sys.stderr.write('sudo: this room could not do that: %s\n' % e)
    sys.exit(1)
if r.get('error'):
    sys.stderr.write('sudo: %s\n' % r['error'])
sys.exit(int(r.get('code', 1)) if int(r.get('code', 1)) >= 0 else 1)
'''


def probe(folder, uid=0, gid=0):
    """Build a whole room once, in `folder`, and say whether it worked."""
    for d in ('sys/upper/root', 'sys/work/root', 'sys/skel', 'mnt', 'ctl'):
        os.makedirs(os.path.join(folder, d), exist_ok=True)
    spec = {'dir': folder, 'uid': uid, 'gid': gid, 'probe': True,
            'mounts': [{'at': '', 'name': 'root', 'lower': ['sys/skel']},
                       {'at': 'usr', 'name': 'usr', 'lower': ['/usr']}],
            'dirs': ['usr', 'proc', 'dev', 'sys', 'tmp', 'var/tmp']}
    for d in ('sys/upper/usr', 'sys/work/usr'):
        os.makedirs(os.path.join(folder, d), exist_ok=True)
    if uid and os.geteuid() == 0:
        for base, dirs, _ in os.walk(folder):
            for d in [base] + [os.path.join(base, x) for x in dirs]:
                os.chown(d, uid, gid)
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        try:
            code = keep(spec, w)
        except BaseException:       # noqa: BLE001
            code = 1
        os._exit(code)
    os.close(w)
    os.waitpid(pid, 0)
    out = b''
    deadline = time.time() + 20
    while time.time() < deadline:
        if not select.select([r], [], [], 1)[0]:
            continue
        chunk = os.read(r, 4096)
        if not chunk:
            break
        out += chunk
        if b'"ok"' in out or b'"error"' in out:
            break
    os.close(r)
    said = {}
    for line in out.decode('utf-8', 'replace').splitlines():
        try:
            said.update(json.loads(line))
        except ValueError:
            pass
    return {'ok': bool(said.get('ok')), 'why': said.get('error', '' if said.get('ok') else 'no answer')}


def main(argv):
    if len(argv) >= 3 and argv[1] == 'keep':
        with open(argv[2]) as f:
            spec = json.load(f)
        return keep(spec, int(argv[3]))
    if len(argv) >= 3 and argv[1] == 'enter':
        with open(argv[2]) as f:
            spec = json.load(f)
        if spec.get('once'):
            os.unlink(argv[2])
        return enter(spec)
    if len(argv) >= 3 and argv[1] == 'probe':
        print(json.dumps(probe(argv[2], *[int(a) for a in argv[3:5]])))
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
