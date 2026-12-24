#!/usr/bin/env python3
"""A cage for one command, built from what Cafreso Linux already allows.

A Cafreso Linux desktop is an unprivileged container: no root, no sudo, and
Docker's AppArmor profile refuses mounts, which rules out bubblewrap. The kernel
still offers three things to an ordinary process, and together they are enough:

  * Landlock   the command can open only the folders it was given. Everything
               else on disk is refused by the kernel, whatever the command does.
  * seccomp    no sockets at all, or, for a command the person allowed online,
               TCP only. That also closes the desktop's own doors (X11, D-Bus,
               the office on localhost), which are sockets too.
  * namespaces its own process list, where the kernel allows it, so it cannot
               signal anything outside and nothing it starts outlives it.

An online command reaches one TCP port: an EgressProxy in the office, which
connects to public addresses only. The office, the home network and the cloud
metadata address stay out of reach.

If Landlock or seccomp cannot be applied, the command does not run.

What this does not stop, so nobody assumes it does: a command can see that a
path exists, change the mode or date of a file its account owns, and use CPU,
memory and disk until its time is up.

Standard library only. This file is also the program that runs inside the cage:
    os_sandbox.py --cage SPEC_FD STATUS_FD     set up the cage and run a command
    os_sandbox.py --op                         one file operation, JSON on stdin
"""
import ctypes
import errno
import fnmatch
import ipaddress
import json
import os
import platform
import re
import select
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

# ── Kernel constants ────────────────────────────────────────────────────────
_NR_LANDLOCK_CREATE, _NR_LANDLOCK_ADD, _NR_LANDLOCK_RESTRICT = 444, 445, 446
_FS_EXECUTE, _FS_WRITE, _FS_READ_FILE, _FS_READ_DIR = 1, 2, 4, 8
_FS_TRUNCATE, _FS_IOCTL_DEV = 1 << 14, 1 << 15
_FS_FILE_RIGHTS = _FS_EXECUTE | _FS_WRITE | _FS_READ_FILE | _FS_TRUNCATE
_FS_RO = _FS_EXECUTE | _FS_READ_FILE | _FS_READ_DIR
_FS_RW = (1 << 15) - 1          # every right up to and including truncate
_NET_BIND, _NET_CONNECT = 1, 2
_SCOPE_ALL = 3                  # abstract unix sockets, signals
_O_PATH = getattr(os, 'O_PATH', 0o10000000)

_PR_SET_PDEATHSIG, _PR_SET_NO_NEW_PRIVS, _PR_SET_SECCOMP = 1, 38, 22
_PR_SET_CHILD_SUBREAPER = 36
_CLONE_NEWIPC, _CLONE_NEWUSER, _CLONE_NEWPID = 0x08000000, 0x10000000, 0x20000000
_MSG_FASTOPEN = 0x20000000

# Refused outright. io_uring can open sockets behind seccomp's back; the rest
# reach into other processes, the key ring, or the kernel.
_ARCH = {
    'x86_64': (0xC000003E, dict(
        socket=41, socketpair=53, sendto=44, sendmsg=46, sendmmsg=307,
        deny=(101, 165, 248, 249, 250, 272, 298, 308, 310, 311, 321, 323,
              425, 426, 427, 438))),
    'aarch64': (0xC00000B7, dict(
        socket=198, socketpair=199, sendto=206, sendmsg=211, sendmmsg=269,
        deny=(117, 40, 217, 218, 219, 97, 241, 268, 270, 271, 280, 282,
              425, 426, 427, 438))),
}

_libc = ctypes.CDLL(None, use_errno=True) if sys.platform == 'linux' else None

# Where programs and their libraries live. Read-only inside the cage.
SYSTEM_PATHS = ('/usr', '/bin', '/sbin', '/lib', '/lib32', '/lib64', '/etc',
                '/opt', '/proc', '/var/lib/dpkg')
_DEVICES_RW = ('/dev/null', '/dev/zero', '/dev/full')
_DEVICES_RO = ('/dev/random', '/dev/urandom')


if sys.platform == 'linux':
    import resource     # not on Windows, where the office only needs to load this file


class SandboxError(Exception):
    """The cage could not be built. The command was not run."""


def _sys(nr, *args):
    r = _libc.syscall(ctypes.c_long(nr), *args)
    if r < 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))
    return r


def _prctl(option, a=0, b=0):
    if _libc.prctl(option, ctypes.c_ulong(a), ctypes.c_ulong(b),
                   ctypes.c_ulong(0), ctypes.c_ulong(0)) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))


def landlock_abi():
    """The kernel's Landlock version, 0 when it has none."""
    if _libc is None:
        return 0
    try:
        return _sys(_NR_LANDLOCK_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    except OSError:
        return 0


def problem():
    """Why this machine cannot build the cage, in a sentence. '' when it can."""
    if sys.platform != 'linux':
        return 'computer tools need Linux'
    if os.geteuid() == 0:
        return 'the office is running as root, and computer tools never do'
    if platform.machine() not in _ARCH:
        return 'computer tools do not support this kind of processor yet'
    # Before version 3 the kernel lets a caged command empty files it cannot open.
    if landlock_abi() < 3:
        return 'this Linux kernel is too old to keep a command in its folder'
    return ''


def can_go_online():
    return landlock_abi() >= 4


# ── Inside the cage's builder ───────────────────────────────────────────────
def _landlock(ro, rw, port):
    abi = landlock_abi()
    if abi < 3 or (port and abi < 4):
        raise SandboxError('the kernel cannot enforce this cage')
    handled = _FS_RW | (_FS_IOCTL_DEV if abi >= 5 else 0)
    attr = struct.pack('=QQQ', handled, (_NET_BIND | _NET_CONNECT) if abi >= 4 else 0,
                       _SCOPE_ALL if abi >= 6 else 0)
    size = 24 if abi >= 6 else 16 if abi >= 4 else 8
    ruleset = _sys(_NR_LANDLOCK_CREATE, ctypes.c_char_p(attr),
                   ctypes.c_size_t(size), ctypes.c_uint32(0))
    for paths, rights in ((ro, _FS_RO), (rw, _FS_RW)):
        for path in paths:
            fd = os.open(path, _O_PATH | os.O_CLOEXEC)
            try:
                # Every path arrives already resolved. If the name now leads
                # somewhere else, a link was swapped in since it was checked.
                if os.readlink(f'/proc/self/fd/{fd}') != path:
                    raise SandboxError(f'{path} moved while it was being opened')
                if not stat.S_ISDIR(os.fstat(fd).st_mode):
                    rights_here = rights & _FS_FILE_RIGHTS
                else:
                    rights_here = rights
                rule = struct.pack('=Qi', rights_here, fd)
                _sys(_NR_LANDLOCK_ADD, ctypes.c_int(ruleset), ctypes.c_int(1),
                     ctypes.c_char_p(rule), ctypes.c_uint32(0))
            finally:
                os.close(fd)
    if port:
        rule = struct.pack('=QQ', _NET_CONNECT, port)
        _sys(_NR_LANDLOCK_ADD, ctypes.c_int(ruleset), ctypes.c_int(2),
             ctypes.c_char_p(rule), ctypes.c_uint32(0))
    _sys(_NR_LANDLOCK_RESTRICT, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    os.close(ruleset)


def _bpf(online):
    """The seccomp filter, as packed sock_filter instructions."""
    arch, nr = _ARCH[platform.machine()]
    LD, JEQ, JGE, JSET, AND, RET = 0x20, 0x15, 0x35, 0x45, 0x54, 0x06
    ALLOW, KILL, DENY = 0x7FFF0000, 0x80000000, 0x00050000 | errno.EPERM
    ins = lambda code, jt, jf, k: struct.pack('=HBBI', code, jt, jf, k)
    arg = lambda i: 16 + 8 * i      # low half; the kernel takes these as ints
    out = [ins(LD, 0, 0, 4), ins(JEQ, 1, 0, arch), ins(RET, 0, 0, KILL),
           ins(LD, 0, 0, 0)]
    if platform.machine() == 'x86_64':          # the x32 calls, a second door
        out += [ins(JGE, 0, 1, 0x40000000), ins(RET, 0, 0, DENY)]
    for n in nr['deny']:
        out += [ins(JEQ, 0, 1, n), ins(RET, 0, 0, DENY)]

    def when(n, body):
        """Run `body` for syscall n. `body` always returns."""
        out.append(ins(JEQ, 0, len(body), n))
        out.extend(body)

    if online == 'root':
        # os_root.py: everything but the two ways round Landlock's port rules.
        out = out[:4] + (out[4:6] if platform.machine() == 'x86_64' else [])
        when(nr['socket'], [ins(LD, 0, 0, arg(2)), ins(JEQ, 0, 1, 262),
                            ins(RET, 0, 0, DENY), ins(RET, 0, 0, ALLOW)])
        for name, flags in (('sendto', 3), ('sendmsg', 2), ('sendmmsg', 3)):
            when(nr[name], [ins(LD, 0, 0, arg(flags)),
                            ins(JSET, 0, 1, _MSG_FASTOPEN), ins(RET, 0, 0, DENY),
                            ins(RET, 0, 0, ALLOW)])
        out.append(ins(RET, 0, 0, ALLOW))
        return b''.join(out), len(out)

    # A datagram pair can still be aimed at a named socket, so: streams only.
    when(nr['socketpair'], [ins(LD, 0, 0, arg(1)), ins(AND, 0, 0, 0xF),
                            ins(JEQ, 0, 1, 2), ins(RET, 0, 0, DENY),
                            ins(RET, 0, 0, ALLOW)])
    if not online:
        when(nr['socket'], [ins(RET, 0, 0, DENY)])
    else:
        # IPv4 or IPv6, stream, and plain TCP: Landlock does not see MPTCP.
        when(nr['socket'], [
            ins(LD, 0, 0, arg(0)), ins(JEQ, 1, 0, 2), ins(JEQ, 0, 6, 10),
            ins(LD, 0, 0, arg(1)), ins(AND, 0, 0, 0xF), ins(JEQ, 0, 3, 1),
            ins(LD, 0, 0, arg(2)), ins(JEQ, 2, 0, 0), ins(JEQ, 1, 0, 6),
            ins(RET, 0, 0, DENY), ins(RET, 0, 0, ALLOW)])
        # "Fast open" connects from inside a send, past Landlock's check.
        for name, flags in (('sendto', 3), ('sendmsg', 2), ('sendmmsg', 3)):
            when(nr[name], [ins(LD, 0, 0, arg(flags)),
                            ins(JSET, 0, 1, _MSG_FASTOPEN), ins(RET, 0, 0, DENY),
                            ins(RET, 0, 0, ALLOW)])
    out.append(ins(RET, 0, 0, ALLOW))
    return b''.join(out), len(out)


def _seccomp(online):
    code, n = _bpf(online)
    buf = ctypes.create_string_buffer(code, len(code))
    prog = struct.pack('@HP', n, ctypes.addressof(buf))
    pbuf = ctypes.create_string_buffer(prog, len(prog))
    _prctl(_PR_SET_SECCOMP, 2, ctypes.addressof(pbuf))


def _enter_namespaces():
    uid, gid = os.geteuid(), os.getegid()
    if _libc.unshare(_CLONE_NEWUSER | _CLONE_NEWPID | _CLONE_NEWIPC) != 0:
        return False
    try:
        for name, text in (('setgroups', 'deny'), ('uid_map', f'{uid} {uid} 1'),
                           ('gid_map', f'{gid} {gid} 1')):
            with open(f'/proc/self/{name}', 'w') as f:
                f.write(text)
    except OSError:
        return False
    return True


def _own_namespaces():
    """Own users, processes and IPC where the kernel allows it. True if so.

    A child tries it first. Ubuntu 24.04 and later let an ordinary program
    leave its namespaces and then refuse to say who it is in the new ones, and
    there is no way back from that."""
    pid = os.fork()
    if pid == 0:
        ok = False
        try:
            ok = _enter_namespaces()
        finally:
            os._exit(0 if ok else 1)
    if os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) != 0:
        return False
    if not _enter_namespaces():
        raise SandboxError('the kernel changed its mind about namespaces')
    return True


def _children_of(pid):
    out = []
    for name in os.listdir('/proc'):
        if name.isdigit():
            try:
                with open(f'/proc/{name}/stat') as f:
                    if int(f.read().rsplit(')', 1)[1].split()[1]) == pid:
                        out.append(int(name))
            except (OSError, IndexError, ValueError):
                pass
    return out


def _sweep():
    """Stop everything the command left behind. It all belongs to us: orphans
    come back to this process, however they tried to detach."""
    me = os.getpid()
    for _ in range(200):
        for pid in _children_of(me):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return
        time.sleep(0.01)


def _cage(spec_fd, status_fd):
    with os.fdopen(spec_fd) as f:
        spec = json.load(f)
    os.set_inheritable(status_fd, False)

    def report(**kw):
        os.write(status_fd, json.dumps(kw).encode())

    stopped = []        # asked to end early: the same tidy end as running out of time
    signal.signal(signal.SIGTERM, lambda *_: stopped.append(1))
    try:
        _prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
        _prctl(_PR_SET_CHILD_SUBREAPER, 1)
        own = _own_namespaces()
        err_r, err_w = os.pipe()
        pid = os.fork()
    except (OSError, SandboxError) as e:
        report(cage=str(e))
        return 1
    if pid == 0:
        try:
            os.close(err_r)
            _prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
            os.setsid()
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
            cap = 4 << 30
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap) if hard < 0 or hard > cap else (hard, hard))
            if own:     # counted per user namespace, so this is the command's own
                resource.setrlimit(resource.RLIMIT_NPROC, (512, 512))
            try:        # short of memory, this goes first and not the desktop
                with open('/proc/self/oom_score_adj', 'w') as f:
                    f.write('1000')
            except OSError:
                pass
            os.chdir(spec['cwd'])
            if os.getcwd() != spec['cwd']:
                raise SandboxError('the working folder moved')
            _prctl(_PR_SET_NO_NEW_PRIVS, 1)
            _landlock(spec['ro'], spec['rw'], spec['port'])
            _seccomp(bool(spec['port']))
            os.execvpe(spec['argv'][0], spec['argv'], spec['env'])
        except BaseException as e:      # noqa: BLE001 - nothing may run uncaged
            try:
                os.write(err_w, str(e).encode()[:500] or b'unknown')
            finally:
                os._exit(126)
    os.close(err_w)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    failed = b''
    while True:                         # closes on exec, so this ends at once
        chunk = os.read(err_r, 500)
        if not chunk:
            break
        failed += chunk
    deadline = time.monotonic() + spec['timeout']
    rc, timed_out = None, False
    while rc is None:
        done, st = os.waitpid(pid, os.WNOHANG)
        if done:
            rc = os.waitstatus_to_exitcode(st)
        elif stopped or time.monotonic() > deadline:
            timed_out = True
            os.kill(pid, signal.SIGKILL)
            rc = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        else:
            time.sleep(0.01)
    _sweep()
    if failed:
        report(cage=failed.decode(errors='replace'))
    else:
        report(rc=rc, timedOut=timed_out, ownProcesses=own)
    return 0


# ── The way online ──────────────────────────────────────────────────────────
def public_address(host, port):
    """(family, sockaddr) for host, or PermissionError unless every address it
    has is on the public internet. The caller connects to this exact address,
    so a name cannot change its answer between the check and the call."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split('%')[0])
        ip = getattr(ip, 'ipv4_mapped', None) or ip
        inner = getattr(ip, 'sixtofour', None)
        if not ip.is_global or ip.is_multicast or (inner and not inner.is_global) \
                or (ip.version == 6 and ip in ipaddress.ip_network('64:ff9b::/96')):
            raise PermissionError(f'{host} is not on the public internet')
    return infos[0][0], infos[0][4]


class EgressProxy:
    """An HTTP proxy for one command. `hosts` narrows it to exact names."""

    def __init__(self, hosts=None):
        self.hosts = frozenset(hosts) if hosts else None
        self.reached, self.refused = set(), set()
        self._open = set()
        self._slots = threading.BoundedSemaphore(64)
        self._sock = socket.create_server(('127.0.0.1', 0))
        self.port = self._sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for s in [self._sock, *list(self._open)]:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            if not self._slots.acquire(blocking=False):
                conn.close()
                continue
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        up = None
        self._open.add(conn)
        try:
            conn.settimeout(30)
            head = b''
            while b'\r\n\r\n' not in head:
                chunk = conn.recv(4096)
                if not chunk or len(head) > 32768:
                    return
                head += chunk
            head, rest = head.split(b'\r\n\r\n', 1)
            lines = head.decode('latin-1').split('\r\n')
            method, target, version = lines[0].split(' ', 2)
            if method == 'CONNECT':
                host, _, port = target.rpartition(':')
                first = b''
            else:
                m = re.match(r'http://([^/:?#@\[\]]+)(?::(\d+))?(/[^#]*)?$', target)
                if not m:
                    raise PermissionError('not a plain web address')
                host, port = m.group(1), m.group(2) or '80'
                # One request per connection: a second one on the same line
                # would go to this host without being looked at.
                keep = [ln for ln in lines[1:] if not ln.lower().startswith(
                    ('proxy-', 'connection:', 'host:'))]
                first = '\r\n'.join([f'{method} {m.group(3) or "/"} {version}',
                                     f'Host: {host}', *keep, 'Connection: close',
                                     '', '']).encode('latin-1')
            host = host.strip('[]').lower().rstrip('.')
            try:
                if int(port) not in (80, 443):
                    raise PermissionError(f'port {int(port)} is not a web port')
                if self.hosts is not None and host not in self.hosts:
                    raise PermissionError(f'{host} was not part of what was allowed')
                family, addr = public_address(host, int(port))
            except PermissionError as e:
                self.refused.add(host[:200])
                conn.sendall(f'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n{e}\n'.encode())
                return
            up = socket.socket(family, socket.SOCK_STREAM)
            self._open.add(up)
            up.settimeout(30)
            up.connect(addr)
            self.reached.add(host)
            if method == 'CONNECT':
                conn.sendall(b'HTTP/1.1 200 OK\r\n\r\n')
            up.sendall(first + rest)
            self._pump(conn, up)
        except (OSError, ValueError, PermissionError):
            pass
        finally:
            for s in (conn, up):
                if s is not None:
                    self._open.discard(s)
                    s.close()
            self._slots.release()

    @staticmethod
    def _pump(a, b):
        peer = {a: b, b: a}
        live = [a, b]
        while live:
            ready = select.select(live, [], [], 300)[0]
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


# ── From the office's side ──────────────────────────────────────────────────
def _real(paths):
    return sorted({os.path.realpath(p) for p in paths if p and os.path.exists(p)})


def _python_paths():
    return [sys.prefix, sys.base_prefix, sys.exec_prefix,
            os.path.dirname(os.path.realpath(sys.executable))]


def run(argv, cwd, ro=(), rw=(), env=None, timeout=60, port=None, stdin=b'',
        limit=20000, stop=None, record=None):
    """Run argv in a cage. Returns {rc, out, timedOut, cut}. stdout and stderr
    come back together, the middle cut out past `limit` bytes. Setting
    `stop`, a threading.Event, ends it early, as if its time were up. `record`
    (job_state.Record) is told while it runs. Raises
    SandboxError, with nothing run, when the cage cannot be built."""
    why = problem()
    if why:
        raise SandboxError(why)
    cwd = os.path.realpath(cwd)
    tmp = tempfile.mkdtemp(prefix='cafreso-')
    spec_r, spec_w = os.pipe()
    status_r, status_w = os.pipe()
    proc = None
    try:
        spec = {'argv': list(argv), 'cwd': cwd, 'port': port, 'timeout': timeout,
                'ro': _real([*SYSTEM_PATHS, *_DEVICES_RO, *_python_paths(), *ro]),
                'rw': _real([*_DEVICES_RW, tmp, *rw]),
                'env': {**(env or {}), 'TMPDIR': os.path.realpath(tmp)}}
        proc = subprocess.Popen(
            [sys.executable, '-I', os.path.abspath(__file__), '--cage',
             str(spec_r), str(status_w)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            pass_fds=(spec_r, status_w), env={'LC_ALL': 'C.UTF-8'}, cwd='/')
        os.close(spec_r), os.close(status_w)
        spec_r = status_w = -1
        if record is not None:
            record.started(proc.pid)

        def feed():
            nonlocal spec_w
            try:
                with os.fdopen(spec_w, 'wb') as f:
                    f.write(json.dumps(spec).encode())
                proc.stdin.write(stdin)
                proc.stdin.close()
            except OSError:
                pass
        writer = threading.Thread(target=feed, daemon=True)
        writer.start()
        # The cage keeps its own clock. This one is for a cage that hangs.
        guard = threading.Timer(timeout + 15, proc.kill)
        guard.start()
        if stop is not None:
            def watch():
                while proc.poll() is None:
                    if stop.wait(0.1):
                        proc.terminate()
                        return
            threading.Thread(target=watch, daemon=True).start()
        head, tail, total = b'', b'', 0
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            total += len(chunk)
            room = limit // 2 - len(head)
            if room > 0:
                head, chunk = head + chunk[:room], chunk[room:]
            tail = (tail + chunk)[-(limit - limit // 2):]
        proc.wait()
        guard.cancel()
        writer.join(5)
        spec_w = -1
        raw = b''
        while True:
            chunk = os.read(status_r, 4096)
            if not chunk:
                break
            raw += chunk
        status = json.loads(raw or b'{}')
        if 'rc' not in status:
            raise SandboxError(status.get('cage') or 'the sandbox stopped unexpectedly')
        cut = max(0, total - len(head) - len(tail))
        text = head.decode('utf-8', 'replace')
        if cut:
            text += f'\n…({cut} bytes left out)…\n'
        return {**status, 'out': text + tail.decode('utf-8', 'replace'), 'cut': cut}
    finally:
        for fd in (spec_r, spec_w, status_r, status_w):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        shutil.rmtree(tmp, ignore_errors=True)
        if record is not None and proc is not None:
            record.ended(proc.pid)


def file_op(op, ro=(), rw=(), timeout=30, **args):
    """One file operation in a cage of its own: the kernel holds it to the paths
    named here even if something on the way was swapped for a link. Returns the
    result dict, or {'error': sentence}."""
    r = run([sys.executable, '-I', os.path.abspath(__file__), '--op'], cwd='/',
            ro=[*ro, os.path.abspath(__file__)], rw=rw, timeout=timeout,
            stdin=json.dumps({'op': op, **args}).encode(), limit=4 << 20)
    if r['timedOut']:
        return {'error': 'that took too long and was stopped'}
    try:
        return json.loads(r['out'])
    except ValueError:
        return {'error': 'that did not finish'}


# ── File operations (these run inside the cage) ─────────────────────────────
_READ_CAP = 2 << 20
_TEXT_CAP = 60000


class _Refused(Exception):
    pass


def _open_text(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise _Refused('that is not an ordinary file')
        data = f.read(_READ_CAP + 1)
    if b'\0' in data[:8192]:
        raise _Refused('that is not a text file')
    return data, st


def _op_list(path, hidden):
    rows, more = [], 0
    for e in sorted(os.scandir(path), key=lambda e: e.name.lower()):
        if e.name.startswith('.') and not hidden:
            continue
        if len(rows) >= 500:
            more += 1
            continue
        st = e.stat(follow_symlinks=False)
        kind = 'link' if e.is_symlink() else 'folder' if e.is_dir() else 'file'
        rows.append({'name': e.name, 'type': kind, 'size': st.st_size,
                     'modified': int(st.st_mtime)})
    return {'entries': rows, 'more': more}


def _op_read(path, start, count):
    data, _ = _open_text(path)
    lines = data[:_READ_CAP].decode('utf-8', 'replace').splitlines(keepends=True)
    text = ''.join(lines[start - 1:start - 1 + count])
    end = min(len(lines), start - 1 + count)
    if len(text) > _TEXT_CAP:
        text = text[:_TEXT_CAP]
        end = start - 1 + text.count('\n')
    return {'text': text, 'from': start, 'to': end, 'lines': len(lines),
            'more': end < len(lines) or len(data) > _READ_CAP}


def _op_search(roots, name, text):
    deadline, hits, seen = time.monotonic() + 20, [], 0
    needle = text.lower() if text else ''
    for root in roots:
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in ('.git', 'node_modules', '__pycache__'))
            for f in sorted(files):
                seen += 1
                if len(hits) >= 200 or time.monotonic() > deadline:
                    return {'hits': hits, 'complete': False}
                if name and not fnmatch.fnmatch(f.lower(), name.lower()):
                    continue
                path = os.path.join(folder, f)
                if not needle:
                    hits.append({'path': path})
                    continue
                try:
                    lines = _open_text(path)[0].decode('utf-8', 'replace').splitlines()
                except (OSError, _Refused):
                    continue
                for i, line in enumerate(lines, 1):
                    if needle in line.lower():
                        hits.append({'path': path, 'line': i, 'text': line.strip()[:200]})
                        if len(hits) >= 200:
                            break
    return {'hits': hits, 'complete': True, 'looked': seen}


def _replace(path, data, mode):
    """Write beside the file, then swap it in, so a stop halfway loses nothing."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.cafreso-')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _op_write(path, content):
    if os.path.isdir(path):
        raise _Refused('that is a folder')
    existed = os.path.exists(path)
    mode = stat.S_IMODE(os.stat(path).st_mode) & 0o777 if existed else 0o644
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = content.encode('utf-8')
    _replace(path, data, mode)
    return {'bytes': len(data), 'replaced': existed}


def _op_edit(path, old, new, every):
    data, st = _open_text(path)
    if len(data) > _READ_CAP:
        raise _Refused('that file is too big to edit this way')
    text = data.decode('utf-8')
    n = text.count(old)
    if not n:
        raise _Refused('the text to replace is not in the file, exactly as given')
    if n > 1 and not every:
        raise _Refused(f'the text to replace is there {n} times; give more of it, or set replace_all')
    _replace(path, text.replace(old, new).encode('utf-8'), stat.S_IMODE(st.st_mode) & 0o777)
    return {'changed': n}


def _op_move(moves):
    done = []
    for src, dst in moves:
        try:
            if os.path.lexists(dst):
                raise _Refused('something is already there')
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
        except (OSError, _Refused, shutil.Error) as e:
            return {'moved': done, 'error': f'{src}: {_plain(e)}'}
        done.append([src, dst])
    return {'moved': done}


def _plain(e):
    if isinstance(e, OSError):
        return {errno.ENOENT: 'there is nothing there',
                errno.EACCES: 'not allowed', errno.EPERM: 'not allowed',
                errno.ELOOP: 'that is a link', errno.ENOTDIR: 'that is not a folder',
                errno.EISDIR: 'that is a folder', errno.ENOSPC: 'the disk is full',
                errno.EDQUOT: 'your storage is full',
                }.get(e.errno, e.strerror or 'that did not work')
    if isinstance(e, UnicodeError):
        return 'that file is not UTF-8 text'
    return str(e)


def _op():
    req = json.load(sys.stdin)
    fn = {'list': _op_list, 'read': _op_read, 'search': _op_search,
          'write': _op_write, 'edit': _op_edit, 'move': _op_move}[req.pop('op')]
    try:
        out = fn(**req)
    except (OSError, _Refused, UnicodeError) as e:
        out = {'error': _plain(e)}
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['--cage'] and len(sys.argv) == 4:
        sys.exit(_cage(int(sys.argv[2]), int(sys.argv[3])))
    if sys.argv[1:] == ['--op']:
        sys.exit(_op())
    sys.exit('this file is part of CafresoHQ and is not run by hand')
