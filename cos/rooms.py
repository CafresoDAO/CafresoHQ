"""Rooms: a throwaway computer for every job (docs/os/CONTRACTS.md).

A room holds a copy of the person's project and everything a coworker does to
get the job done. Nothing leaves it until the person says Keep, and Throw away
removes every trace. A room is one of four kinds, the strongest this machine
can do, and the Rooms app says which in a sentence:

  container  a separate Linux computer (cos/rooms_box.py): its own disk in
             layers, its own processes, its own network with no way to the
             office. The coworker is root inside and nobody outside.
  linux      the same promise where this system cannot make one itself (a Mac,
             Windows, some Linux): a Cafreso Linux underneath, set up once
             with the person's yes, runs them (cos/linux.py).
  sandbox    Linux where namespaces are not allowed: a copy of the project,
             and each command held inside it by the office's own sandbox
             (os_sandbox.py: Landlock and seccomp).
  folder     Mac and Windows before that: a copy of the project, commands
             through that system's sandbox (workbench.py).

What every kind promises:
  · the office cannot be reached from inside a room, on any port
  · a room's environment is an allow list; nothing is inherited from the office
  · a restore point covers the whole room, and rewind returns to it exactly
  · Keep copies out only what changed, and refuses when the real folder moved
  · a room is on disk: it is still there after the office restarts

The network a room gets: public web sites (ports 80 and 443 at public
addresses), through a gate the office runs. Nothing on this computer, nothing
on the home network. More than that is a `reach` door.
"""
import json
import os
import pathlib
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import cos
from . import linux
from . import rooms_box as box
from . import rooms_files as files

KINDS = ('container', 'linux', 'sandbox', 'folder')
OUTPUT_MAX = 48000
MAX_POINTS = 40
ROOM_UID = 600100               # who a room's root is outside, when the office itself runs as root
SLEEP_AFTER = float(os.environ.get('CAFRESO_ROOM_IDLE_S', 15 * 60))
TICK = float(os.environ.get('CAFRESO_ROOM_TICK_S', 20))
GONE_KEPT = 30                  # how many thrown-away rooms are remembered by name
_ALLOW_ENV = ('LANG', 'LC_ALL', 'LC_CTYPE', 'TZ')
_ALLOW_ENV_NT = ('SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATHEXT', 'COMSPEC', 'PROGRAMFILES', 'PROGRAMFILES(X86)',
                 'PROGRAMDATA', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE', 'OS')
_SECRET_ENV = re.compile(r'KEY|TOKEN|SECRET|PASSW|CREDENTIAL|PRIVATE|OCI_|_AUTH|COOKIE|SESSION', re.I)
_SYSTEM_BIN = ('/usr/', '/opt/', '/bin', '/sbin', '/snap/')
_ROOM_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
_HOST_DIRS = ('usr', 'etc', 'opt', 'bin', 'sbin', 'lib', 'lib32', 'lib64', 'libx32',
              'var/lib/dpkg', 'var/lib/apt', 'var/cache/apt')
_HIDE = ('etc/ssh', 'etc/sudoers.d', 'etc/wireguard', 'etc/NetworkManager/system-connections', 'etc/docker',
         'etc/kubernetes', 'etc/rancher', 'etc/cafreso', 'etc/cafresohq', 'opt/cafreso', 'etc/ssl/private')
_COPIED = ('etc', 'var/lib/dpkg', 'var/lib/apt')     # small, and edited in place: rooms get their own copy
_BLANK = ('etc/environment', 'etc/machine-id', 'etc/krb5.keytab')
_ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')

_ALL = {}                       # id(kernel) -> Rooms


def _now():
    return int(time.time() * 1000)


def _started(pid):
    """When the system says that process began, '' when it is not there. Two
    processes never share a number and a start."""
    try:
        with open('/proc/%d/stat' % pid) as f:
            rest = f.read().rsplit(')', 1)[1].split()
        return '' if rest[0] == 'Z' else rest[19]
    except (OSError, IndexError, ValueError, TypeError):
        return ''


def _alive(mark):
    return bool(mark and mark.get('pid') and _started(mark['pid']) == mark.get('start'))


def _kill(pid, sig=None):
    try:
        os.kill(pid, sig or signal.SIGKILL)
    except (OSError, AttributeError):
        pass


def _group(pid):
    """Every process still in the group and session that `pid` started."""
    out = []
    try:
        names = os.listdir('/proc')
    except OSError:
        return out
    for name in names:
        if name.isdigit():
            try:
                with open('/proc/%s/stat' % name) as f:
                    rest = f.read().rsplit(')', 1)[1].split()
                if int(rest[2]) == pid and int(rest[3]) == pid:     # its group and its session
                    out.append(int(name))
            except (OSError, IndexError, ValueError):
                pass
    return out


def _left_in(folder):
    """This account's processes still working inside a room's own folder: started
    there, or told that its home is there. Only a room's commands ever are."""
    root, out, me = os.path.realpath(str(folder)) + os.sep, [], os.getpid()
    try:
        names = os.listdir('/proc')
    except OSError:
        return out
    for name in names:
        if not name.isdigit() or int(name) == me:
            continue
        try:
            if os.stat('/proc/' + name).st_uid != os.geteuid():
                continue
            inside = (os.path.realpath(os.readlink('/proc/%s/cwd' % name)) + os.sep).startswith(root)
            if not inside:
                with open('/proc/%s/environ' % name, 'rb') as f:
                    inside = any(v.startswith(b'HOME=') and (os.path.realpath(os.fsdecode(v[5:])) + os.sep).startswith(root)
                                 for v in f.read().split(b'\0'))
            if inside:
                out.append(int(name))
        except (OSError, ValueError):
            pass
    return out


def _children(pids):
    """Those processes and everything under them (where the system lists them)."""
    tree, out, todo = {}, [], list(pids)
    try:
        for name in os.listdir('/proc'):
            if name.isdigit():
                try:
                    with open('/proc/%s/stat' % name) as f:
                        tree.setdefault(int(f.read().rsplit(')', 1)[1].split()[1]), []).append(int(name))
                except (OSError, IndexError, ValueError):
                    pass
    except OSError:
        return list(pids)
    while todo:
        p = todo.pop()
        out.append(p)
        todo.extend(tree.get(p, ()))
    return out


def _memory_mb():
    try:
        with open('/proc/meminfo') as f:
            return int(f.readline().split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return 8192


class _Limits(object):
    """What holds a room's use of the computer down, strongest first: control
    groups where the office may make them, the process's own limits otherwise."""

    def __init__(self):
        self.kind, self.roots = '', {}
        if sys.platform != 'linux':
            return
        try:
            mine = {}
            with open('/proc/self/cgroup') as f:
                for line in f:
                    _, names, path = line.strip().split(':', 2)
                    for n in names.split(','):
                        mine[n] = path
            if os.path.exists('/sys/fs/cgroup/cgroup.controllers'):
                here = mine.get('', '/')
                for parent in ([here] if here == '/' else [os.path.dirname(here.rstrip('/')) or '/', here]):
                    root = os.path.join('/sys/fs/cgroup' + parent.rstrip('/'), 'cafreso-rooms')
                    try:
                        os.makedirs(root, exist_ok=True)
                        with open(os.path.join(os.path.dirname(root), 'cgroup.subtree_control'), 'w') as f:
                            f.write('+memory +pids')
                        with open(os.path.join(root, 'cgroup.subtree_control'), 'w') as f:
                            f.write('+memory +pids')
                        self.kind, self.roots = 'v2', {'': root}
                        break
                    except OSError:
                        try:
                            os.rmdir(root)
                        except OSError:
                            pass
            else:
                for ctrl in ('memory', 'pids', 'freezer'):
                    root = '/sys/fs/cgroup/%s%s/cafreso-rooms' % (ctrl, mine.get(ctrl, '/').rstrip('/'))
                    try:
                        os.makedirs(root, exist_ok=True)
                        if os.access(root, os.W_OK):
                            self.roots[ctrl] = root
                    except OSError:
                        pass
                if 'pids' in self.roots or 'memory' in self.roots:
                    self.kind = 'v1'
        except (OSError, ValueError):
            pass

    def make(self, room_id, memory_mb, procs):
        """Folders a room's processes join. [] when there are none."""
        out = []
        for ctrl, root in self.roots.items():
            d = os.path.join(root, room_id)
            try:
                os.makedirs(d, exist_ok=True)
                for name, value in ((('memory.max', memory_mb << 20), ('pids.max', procs)) if self.kind == 'v2' else
                                    (('memory.limit_in_bytes', memory_mb << 20),) if ctrl == 'memory' else
                                    (('pids.max', procs),) if ctrl == 'pids' else ()):
                    with open(os.path.join(d, name), 'w') as f:
                        f.write(str(value))
                out.append(d)
            except OSError:
                pass
        return out

    def freeze(self, room_id, on):
        """True when the system itself froze (or thawed) the whole room."""
        try:
            if self.kind == 'v2':
                with open(os.path.join(self.roots[''], room_id, 'cgroup.freeze'), 'w') as f:
                    f.write('1' if on else '0')
                return True
            if 'freezer' in self.roots:
                with open(os.path.join(self.roots['freezer'], room_id, 'freezer.state'), 'w') as f:
                    f.write('FROZEN' if on else 'THAWED')
                return True
        except OSError:
            pass
        return False

    def drop(self, room_id):
        for root in self.roots.values():
            try:
                os.rmdir(os.path.join(root, room_id))
            except OSError:
                pass

    def words(self, memory_mb, procs, disk_mb):
        gb = lambda mb: ('%d GB' % round(mb / 1024.0)) if mb >= 1024 else '%d MB' % mb
        if self.kind and ('memory' in self.roots or self.kind == 'v2'):
            mem = 'Each room may use up to %s of memory' % gb(memory_mb)
        else:
            mem = 'No single program in a room may use more than %s of memory' % gb(memory_mb)
        return '%s, run %d programs at once and fill %s of disk.' % (mem, procs, gb(disk_mb))


class _Gate(object):
    """A room's one way out: a socket file in the room, answered here by a
    proxy that connects to public web sites only (os_sandbox.EgressProxy). The
    office, this computer and the home network are not public, so they are
    refused like any other private address."""

    def __init__(self, ctl_dir, proxy_class):
        self.proxy = proxy_class()
        self.dirfd = os.open(ctl_dir, os.O_RDONLY)
        path = '/proc/self/fd/%d/gate.sock' % self.dirfd        # short, however deep the room's folder is
        try:
            os.unlink(path)
        except OSError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        os.chmod(path, 0o666)
        self.sock.listen(64)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                out = socket.create_connection(('127.0.0.1', self.proxy.port), timeout=10)
                out.settimeout(None)
            except OSError:
                conn.close()
                continue
            threading.Thread(target=box._pump, args=(conn, out), daemon=True).start()

    def reached(self):
        return sorted(self.proxy.reached), sorted(self.proxy.refused)

    def close(self):
        try:
            self.proxy.__exit__()
        except Exception:
            pass
        for fn in (self.sock.close, lambda: os.close(self.dirfd)):
            try:
                fn()
            except OSError:
                pass


class _Record(object):
    """Stands in for job_state.Record: told which processes a command is."""

    def __init__(self, live, note=None):
        self.live, self.note = live, note

    def started(self, pid, group=False):
        self.live[pid] = _started(pid)
        if self.note:                       # on disk, so an office that dies leaves a note of what it was running
            try:
                self.note()
            except Exception:
                pass

    def ended(self, pid):
        self.live.pop(pid, None)


class Rooms(object):
    def __init__(self, kernel):
        self.kernel = kernel
        self.dir = pathlib.Path(kernel.folder('rooms'))
        self.lock = threading.RLock()
        self.rooms = {}             # id -> record (what room.json holds)
        self.locks = {}             # id -> lock
        self.live = {}              # id -> {'runs': n, 'pids': {pid: start}, 'gate': _Gate, 'seen': {...}}
        self.gone = files.load(self.dir / 'gone.json', []) or []
        self.limits = _Limits()
        self.stop = threading.Event()
        self.linux = linux.Linux(kernel, self.dir)
        self._can = None
        self._workbench = False
        mem = _memory_mb()
        self.memory_mb = int(os.environ.get('CAFRESO_ROOM_MEMORY_MB', 0) or max(1024, min(8192, mem // 2)))
        self.procs = int(os.environ.get('CAFRESO_ROOM_PROCS', 0) or 512)
        self.disk_mb = int(os.environ.get('CAFRESO_ROOM_DISK_MB', 0) or 10240)

    # ── what this machine gives ─────────────────────────────────────────────
    def workbench(self):
        """The old office's command sandbox, or None when it is not around."""
        if self._workbench is False:
            try:
                root = getattr(self.kernel.office, 'root', '') or ''
                if root and root not in sys.path:
                    sys.path.append(root)
                import workbench
                self._workbench = workbench
            except Exception:
                self._workbench = None
        return self._workbench

    def base(self):
        """A prepared room base (Cafreso Linux ships one), or '' to borrow this
        computer's own programs read only."""
        for b in (os.environ.get('CAFRESO_ROOM_BASE', ''), '/opt/cafreso/rooms/base'):
            if b and os.path.isdir(os.path.join(b, 'usr')) and ':' not in b and ',' not in b:
                return os.path.realpath(b)
        return ''

    def can(self):
        """What a room is here, now that the Linux underneath may be there."""
        own = self._own_kind()
        want = os.environ.get('CAFRESO_ROOM_KIND', '')
        if want not in ('', 'linux') or (own['kind'] == 'container' and not want) or not self.linux.ready():
            return own
        return dict(own, kind='linux', commands=True, root=True, rewind='whole', screens=False,
                    why='Every room on this computer is a separate Cafreso Linux computer of its own. A coworker is root '
                        'inside its room and can install whatever a job needs; none of it touches your real computer.',
                    network='A room can open public web sites. It cannot reach the office, this computer or anything '
                            'else on your network.', limits=self.linux.host.limits)

    def could(self, r):
        """Can this room, a copy of a project so far, still get a Linux of its own?"""
        return r['kind'] in ('sandbox', 'folder') and bool(self.linux.host)

    def give_linux(self, room_id, stop=None):
        """The coworker in this room asks for one. The person is asked the first
        time on this computer. → '' or why not."""
        r = self.need(room_id)
        if not self.could(r):
            return '' if r['kind'] in ('container', 'linux') else 'This computer cannot give rooms a Linux of their own.'
        why = self.linux.ask(coworker=r['coworker'], job=r['job'], room=room_id, stop=stop)
        if why:
            return why
        with self.lock_of(room_id):
            if self.live_of(room_id)['runs']:
                return 'A command is still running in this room. Ask again when it has finished.'
            r = self.need(room_id)
            r.update(kind='linux', image=self.linux.image(), image0=self.linux.image(), seq=0)
            self.write(r)
            try:
                self.awake(r)
            except cos.Problem:
                r['kind'] = self._own_kind()['kind']
                self.write(r)
                raise
        return ''

    def lose_linux(self):
        """The Linux underneath was removed: what is left of its rooms are copies."""
        for r in list(self.rooms.values()):
            if r['kind'] == 'linux':
                with self.lock_of(r['id']):
                    r['kind'] = self._own_kind()['kind']
                    if r['kind'] == 'container':
                        r['kind'] = 'folder'
                    (self.at(r['id']) / 'home').mkdir(exist_ok=True)
                    self.write(r)

    def _own_kind(self):
        """What this computer gives a room without any help."""
        if self._can:
            return self._can
        want = os.environ.get('CAFRESO_ROOM_KIND', '')
        kind, why, blocked = '', '', ''
        if sys.platform == 'linux' and want in ('', 'container'):
            probe = self.dir / '.probe'
            files.rmtree(probe)
            try:
                uid = ROOM_UID if os.geteuid() == 0 else 0
                out = subprocess.run([sys.executable, '-I', box.__file__, 'probe', str(probe)] + ([str(uid)] * 2 if uid else []),
                                     capture_output=True, timeout=60, env={'LC_ALL': 'C.UTF-8'}, cwd='/')
                said = json.loads(out.stdout.decode() or '{}')
            except (OSError, ValueError, subprocess.SubprocessError):
                said = {}
            files.rmtree(probe)
            if said.get('ok'):
                kind = 'container'
                why = ('Every room on this computer is a separate Cafreso Linux computer of its own. A coworker is root '
                       'inside its room and can install whatever a job needs; none of it touches your real computer.'
                       if self.base() else
                       'Every room on this computer is a separate Linux computer that borrows this computer\'s programs, '
                       'read only. A coworker has the run of its room, and whatever it installs or breaks stays there.')
            else:
                blocked = 'This computer does not let HQ build separate computers for rooms. '
        wb = self.workbench()
        cage = ''
        try:
            cage = wb.cage() if wb else ''
        except Exception:
            cage = ''
        if not kind and sys.platform == 'linux' and cage == 'linux' and want in ('', 'sandbox', 'container'):
            kind = 'sandbox'
            why = (blocked + 'So a room here is a copy of your project, and every command a coworker runs is held '
                   'inside that copy by the system itself. It cannot open your other files or reach the office.')
        if not kind:
            kind = 'folder'
            system = 'On a Mac' if sys.platform == 'darwin' else 'On Windows' if os.name == 'nt' else 'On this computer'
            if cage:
                why = ('%s a room is a copy of your project. The system itself holds every command inside that copy: it can '
                       'change the copy and nothing else of yours.' % system)
            else:
                why = (blocked + '%s a room is a copy of your project. Nothing here can hold a command inside it, so '
                       'coworkers can change files in a room but cannot run commands there.' % system)
        online = kind == 'container' or (cage and (cage != 'linux' or self._online(wb)))
        self._can = {
            'kind': kind, 'why': why, 'commands': kind == 'container' or bool(cage),
            'root': kind == 'container', 'rewind': 'whole' if kind == 'container' else 'files',
            'network': ('A room can open public web sites. It cannot reach the office, this computer or anything '
                        'else on your network.' if online else 'A room has no network at all.'),
            'limits': self.limits.words(self.memory_mb, self.procs, self.disk_mb),
            'max': self.max_rooms(), 'screens': kind == 'container' and bool(shutil.which('Xvfb') or self.base())}
        return self._can

    @staticmethod
    def _online(wb):
        try:
            return bool(wb.os_sandbox.can_go_online())
        except Exception:
            return False

    def max_rooms(self):
        if os.environ.get('CAFRESO_ROOMS_MAX'):
            return max(1, int(os.environ['CAFRESO_ROOMS_MAX']))
        machine = self.kernel.piece('machine')
        try:
            n = int(machine.capacity(self.kernel)['rooms_max']) if machine else 0
        except Exception:
            n = 0
        return n or max(3, min(16, (os.cpu_count() or 2) * 2, _memory_mb() // 768))

    # ── records ─────────────────────────────────────────────────────────────
    def at(self, room_id):
        return self.dir / room_id

    def lock_of(self, room_id):
        with self.lock:
            return self.locks.setdefault(room_id, threading.RLock())

    def live_of(self, room_id):
        with self.lock:
            return self.live.setdefault(room_id, {'runs': 0, 'pids': {}, 'gate': None, 'seen': 0, 'sized': 0, 'screen': None})

    def need(self, room_id):
        r = self.rooms.get(str(room_id))
        if not r:
            raise cos.Problem('That room has gone.', 404)
        return r

    def write(self, r):
        r['pids'] = dict(self.live_of(r['id'])['pids'])
        files.save(self.at(r['id']) / 'room.json', r)

    def owner(self, r):
        return (r['uid'], r['uid']) if r.get('uid') else None

    def shown(self, r):
        """A room as other pieces and the app see it."""
        live = self.live_of(r['id'])
        state = r['state']
        if state in ('ready', 'working'):
            state = 'working' if live['runs'] else 'ready'
        return {'id': r['id'], 'name': r['name'], 'job': r['job'], 'coworker': r['coworker'], 'state': state,
                'kind': r['kind'], 'project': r['project'], 'made': r['made'], 'size': r.get('size', 0),
                'restore_points': [{'id': p['id'], 'at': p['at'], 'label': p['label']} for p in r['points']],
                'changes': dict(r.get('changes') or {'files': 0, 'added': 0, 'removed': 0}),
                'screen': bool(live['screen']), 'paused': bool(r.get('paused')), 'used': r.get('used', r['made']),
                'left_out': len(r.get('left_out') or ()), 'full': r.get('size', 0) > self.disk_mb << 20}

    def remember_gone(self, r, why):
        self.gone.insert(0, {'id': r['id'], 'name': r['name'], 'coworker': r['coworker'], 'job': r['job'],
                             'state': 'thrown_away', 'kind': r['kind'], 'project': r['project'], 'made': r['made'],
                             'at': _now(), 'kept': bool(r.get('kept_at')), 'why': why})
        del self.gone[GONE_KEPT:]
        files.save(self.dir / 'gone.json', self.gone)

    # ── a container room's computer ─────────────────────────────────────────
    def _mounts(self, r):
        skel = lambda name: ['../.skeleton/' + name] if (self.dir / '.skeleton' / name).is_dir() else []
        if r.get('base'):
            return [{'at': '', 'name': 'root', 'lower': skel('base') + [r['base']]}]
        out = [{'at': '', 'name': 'root', 'lower': ['sys/skel']}]
        for d in _HOST_DIRS:
            if os.path.isdir('/' + d) and not os.path.islink('/' + d):
                name = d.replace('/', '-')
                out.append({'at': d, 'name': name, 'lower': skel(name) + ['/' + d], 'borrow': True})
        return out

    def _skeleton(self, r):
        """What lets a room's root change a disk it only borrows.

        This computer's programs belong to this computer's root, and a room's
        root is not that. So under every room lies one shared, read-only layer
        that belongs to the rooms: the same folders, empty, and for the small
        places a package manager edits in place (settings, its own records) the
        files as well. With it a room's root can add, replace and remove
        anything; the real files underneath are never written."""
        with self.lock:
            top = self.dir / '.skeleton'
            stamp = top / 'made'
            if stamp.exists() and (self.rooms.keys() - {r['id']} or time.time() - stamp.stat().st_mtime < 86400):
                return
            files.rmtree(top)
            top.mkdir()
            owner = self.owner(r)
            me = r.get('uid') or os.geteuid()
            jobs = [('base', r['base'], False)] if r.get('base') else \
                [(d.replace('/', '-'), '/' + d, d in _COPIED) for d in _HOST_DIRS
                 if os.path.isdir('/' + d) and not os.path.islink('/' + d)]
            for name, src, whole in jobs:
                try:
                    if os.stat(src).st_uid == me and not whole:
                        continue                    # already the rooms' own
                    dev = os.stat(src).st_dev
                except OSError:
                    continue
                out, n = str(top / name), 0
                stack = [('', 0)]
                os.mkdir(out, 0o755)
                files._own(out, owner)
                while stack and n < 80000:
                    rel, depth = stack.pop()
                    try:
                        entries = list(os.scandir(os.path.join(src, rel)))
                    except OSError:
                        continue
                    for e in entries:
                        sub = os.path.join(rel, e.name)
                        to = os.path.join(out, sub)
                        try:
                            st = e.stat(follow_symlinks=False)
                            if stat.S_ISDIR(st.st_mode):
                                if st.st_mode & 0o005 != 0o005 or st.st_dev != dev or (depth >= 5 and not whole):
                                    continue
                                os.mkdir(to, stat.S_IMODE(st.st_mode) & 0o1777 | 0o700)
                                stack.append((sub, depth + 1))
                            elif whole and stat.S_ISLNK(st.st_mode):
                                os.symlink(os.readlink(e.path), to)
                            elif whole and stat.S_ISREG(st.st_mode) and st.st_mode & 0o004 and st.st_size < 64 << 20:
                                shutil.copyfile(e.path, to)
                                os.chmod(to, stat.S_IMODE(st.st_mode) & 0o777)
                            elif whole and stat.S_ISREG(st.st_mode) and st.st_size == 0:
                                open(to, 'w').close()       # a lock file: nothing in it, but it has to be the room's
                                os.chmod(to, stat.S_IMODE(st.st_mode) & 0o777)
                            else:
                                continue
                            files._own(to, owner)
                            n += 1
                        except OSError:
                            pass
            stamp.write_text('')

    def _prepare(self, r):
        """A new container room's folders, and the bottom layer that makes its
        disk a room's: an everyday account, a package manager that works
        through the gate, and blanks over what a room has no business reading."""
        d = self.at(r['id'])
        self._skeleton(r)
        mounts = self._mounts(r)
        for sub in ['sys/skel', 'sys/layers/0', 'mnt', 'ctl/x11', 'ctl/bin', 'tmp'] + \
                ['sys/%s/%s' % (k, m['name']) for m in mounts for k in ('upper', 'work')]:
            (d / sub).mkdir(parents=True, exist_ok=True)
        src = pathlib.Path(r['base'] or '/')
        etc = d / 'sys/layers/0' / ('root/etc' if r.get('base') else 'etc')
        (etc / 'apt/apt.conf.d').mkdir(parents=True, exist_ok=True)
        (etc / 'apt/apt.conf.d/00cafreso-room').write_text(
            'APT::Sandbox::User "root";\nAcquire::http::Proxy "http://127.0.0.1:%d";\n'
            'Acquire::https::Proxy "http://127.0.0.1:%d";\nDpkg::Use-Pty "0";\n' % (box.GATE_PORT, box.GATE_PORT))
        for name, line in (('passwd', 'coworker:x:%d:%d:Coworker:/home/coworker:/bin/sh' % (box.WORKER_ID, box.WORKER_ID)),
                           ('group', 'coworker:x:%d:' % box.WORKER_ID)):
            try:
                rows = [ln for ln in (src / 'etc' / name).read_text(errors='replace').splitlines()
                        if ln.split(':')[0] != 'coworker' and (ln.split(':') + ['', '', ''])[2] != str(box.WORKER_ID)]
            except OSError:
                rows = ['root:x:0:0:root:/root:/bin/sh' if name == 'passwd' else 'root:x:0:']
            (etc / name).write_text('\n'.join(rows + [line]) + '\n')
        for rel in _BLANK:
            if rel.startswith('etc/'):
                (etc / rel[4:]).parent.mkdir(parents=True, exist_ok=True)
                (etc / rel[4:]).write_text('')
        (d / 'ctl/bin/sudo').write_text(box.SUDO_SHIM)
        (d / 'ctl/bin/sudo').chmod(0o755)
        (d / 'ctl/alive').write_text('')
        if r.get('uid'):
            for top in ('sys', 'mnt', 'ctl'):
                for base, dirs, names in os.walk(str(d / top)):
                    for n in [base] + [os.path.join(base, x) for x in names]:
                        os.lchown(n, r['uid'], r['uid'])

    def shared(self):
        """The one folder every room sees: coworkers pass files to each other there.
        It is the office's own, so nothing in it has left the office."""
        d = self.dir / '.shared'             # beside the rooms, so a room's own account can reach it
        try:
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(str(d), 0o770)
            if hasattr(os, 'geteuid') and os.geteuid() == 0 and os.stat(str(d)).st_uid != ROOM_UID:
                os.chown(str(d), ROOM_UID, ROOM_UID)    # a room's root, seen from outside
        except OSError:
            pass
        return d

    def _spec(self, r):
        d = self.at(r['id'])
        project = str(d / 'project')
        links = [['work', project]]
        if not r.get('base'):
            for n in ('bin', 'sbin', 'lib', 'lib32', 'lib64', 'libx32'):
                if os.path.islink('/' + n):
                    links.append([n, os.readlink('/' + n)])
        hide = list(_HIDE)
        root = getattr(self.kernel.office, 'root', '') or ''
        if root.startswith(('/usr/', '/opt/')):
            hide.append(root.lstrip('/'))
        return {'dir': str(d), 'uid': r.get('uid', 0), 'gid': r.get('uid', 0), 'hostname': 'room',
                'mounts': self._mounts(r), 'layers': sorted(int(n) for n in os.listdir(str(d / 'sys/layers')) if n.isdigit()),
                'dirs': ['proc', 'dev', 'sys', 'tmp', 'var/tmp', 'run/cafreso', 'tmp/.X11-unix', 'root', 'home/coworker',
                         'etc', project, 'shared'] + [m['at'] for m in self._mounts(r) if m['at']],
                'links': links, 'binds': [['project', project], ['ctl', '/run/cafreso'], ['ctl/x11', '/tmp/.X11-unix'],
                                          ['../' + self.shared().name, '/shared']],
                'hide': hide, 'cgroups': self.limits.make(r['id'], self.memory_mb, self.procs)}

    def awake(self, r):
        """Make sure the room's computer is running. Starts it when it is not."""
        if r['kind'] == 'linux':
            self.shared()
            try:
                started = self.linux.start(r['id'], r['image'])
            except linux.NotDone as e:
                print('[rooms] a room would not start: %s' % e, file=sys.stderr, flush=True)
                raise cos.Problem('That room\'s computer would not start. Nothing in it was changed.', 500)
            if started:
                self._woke(r)
            return
        if r['kind'] != 'container':
            return
        live = self.live_of(r['id'])
        if _alive(r.get('keeper')):
            if not live['gate']:
                self._open_gate(r)
            return
        d = self.at(r['id'])
        spec = self._spec(r)
        files.save(d / 'tmp/keeper.json', spec)
        self._touch(r)
        self._open_gate(r)
        rd, wr = os.pipe()
        try:
            p = subprocess.Popen([sys.executable, '-I', box.__file__, 'keep', str(d / 'tmp/keeper.json'), str(wr)],
                                 pass_fds=(wr,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, cwd='/', env={'LC_ALL': 'C.UTF-8'})
        finally:
            os.close(wr)
        said, buf, deadline = {}, b'', time.time() + 60
        with os.fdopen(rd, 'rb', 0) as f:
            while time.time() < deadline and 'ok' not in said and 'error' not in said:
                chunk = f.read(4096)
                if not chunk:
                    break
                buf += chunk
                for line in buf.decode('utf-8', 'replace').splitlines():
                    try:
                        said.update(json.loads(line))
                    except ValueError:
                        pass
        p.wait()
        if not said.get('ok') or not said.get('pid'):
            if said.get('pid'):
                _kill(said['pid'])
            print('[rooms] a room would not start: %s' % said.get('error', 'no answer'), file=sys.stderr)
            raise cos.Problem('That room\'s computer would not start. Nothing in it was changed.', 500)
        r['keeper'] = {'pid': said['pid'], 'start': _started(said['pid'])}
        self._woke(r)

    def _woke(self, r):
        woke = r['state'] == 'asleep'
        if woke:
            r['state'] = 'ready'
        self.write(r)
        if woke:
            self.kernel.emit('room.woke', '%s woke up.' % self._whose(r), coworker=r['coworker'], job=r['job'], room=r['id'])

    def _open_gate(self, r):
        live = self.live_of(r['id'])
        if live['gate']:
            return
        wb = self.workbench()
        try:
            live['gate'] = _Gate(str(self.at(r['id']) / 'ctl'), wb.os_sandbox.EgressProxy)
        except Exception:
            live['gate'] = None         # no gate: the room simply has no way out

    def _touch(self, r):
        try:
            os.utime(str(self.at(r['id']) / 'ctl/alive'), None)
        except OSError:
            pass

    def halt(self, r):
        """End everything running in the room. Its disk stays."""
        live = self.live_of(r['id'])
        if r['kind'] == 'container':
            k = r.get('keeper')
            if _alive(k):
                self.limits.freeze(r['id'], False)
                _kill(k['pid'])                 # the first process: the kernel ends the rest with it
                for _ in range(200):
                    if not _started(k['pid']):
                        break
                    time.sleep(0.02)
            r['keeper'] = None
            if live['gate']:
                live['gate'].close()
                live['gate'] = None
            self._drop_screen(r)
            self.limits.drop(r['id'])
        elif r['kind'] == 'linux':
            self._linux(self.linux.stop, r['id'])
        for pid, start in list(live['pids'].items()):
            if _started(pid) == start:
                for p in _children([pid]):
                    _kill(p)
            live['pids'].pop(pid, None)
        r['paused'] = False

    @staticmethod
    def _linux(do, *args):
        """One thing the Linux underneath does for a room, its trouble in our words."""
        try:
            return do(*args)
        except linux.NotDone as e:
            print('[rooms] %s' % e, file=sys.stderr, flush=True)
            raise cos.Problem('Cafreso Linux could not do that just now, so nothing was changed. Try again.', 500)

    def programs(self, r):
        return self.linux.programs(r['id']) if r['kind'] == 'linux' else len(self.inside(r))

    def inside(self, r):
        """Process numbers of everything running in a container room, keeper aside."""
        k = r.get('keeper')
        if r['kind'] != 'container' or not _alive(k):
            return []
        try:
            ns = os.readlink('/proc/%d/ns/pid' % k['pid'])
        except OSError:
            return []
        out = []
        for name in os.listdir('/proc'):
            if name.isdigit() and int(name) != k['pid']:
                try:
                    if os.readlink('/proc/%s/ns/pid' % name) == ns:
                        out.append(int(name))
                except OSError:
                    pass
        return out

    def _drop_screen(self, r):
        live = self.live_of(r['id'])
        s, live['screen'] = live['screen'], None
        if s and s.get('close'):
            try:
                s['close']()
            except Exception:
                pass

    def _whose(self, r):
        return ('%s\'s room for %s' % (r['coworker'], r['name'])) if r['coworker'] else 'The room for %s' % r['name']

    # ── the environment of a command: an allow list, never the office's own ──
    def env_for(self, r, root, extra=None):
        env = {k: os.environ[k] for k in _ALLOW_ENV if os.environ.get(k)}
        env.update(CI='1', TERM='dumb', GIT_TERMINAL_PROMPT='0', CAFRESO_ROOM=r['name'])
        env['CAFRESO_SHARED'] = '/shared' if r['kind'] in ('container', 'linux') else str(self.shared())
        if r['kind'] == 'container':
            path = _ROOM_PATH
            if not r.get('base'):
                mine = [p for p in os.environ.get('PATH', '').split(':')
                        if p.startswith(_SYSTEM_BIN) and p not in _ROOM_PATH.split(':')]
                path = ':'.join(mine + [_ROOM_PATH])
            gate = 'http://127.0.0.1:%d' % box.GATE_PORT
            env.update(PATH='/run/cafreso/bin:' + path, HOME='/root' if root else '/home/coworker',
                       USER='root' if root else 'coworker', LOGNAME='root' if root else 'coworker', SHELL='/bin/sh',
                       LANG=env.get('LANG', 'C.UTF-8'), DEBIAN_FRONTEND='noninteractive',
                       PIP_BREAK_SYSTEM_PACKAGES='1', PIP_ROOT_USER_ACTION='ignore', PIP_DISABLE_PIP_VERSION_CHECK='1',
                       http_proxy=gate, https_proxy=gate, HTTP_PROXY=gate, HTTPS_PROXY=gate, all_proxy=gate,
                       ALL_PROXY=gate, no_proxy='localhost,127.0.0.1,::1', NO_PROXY='localhost,127.0.0.1,::1',
                       NODE_USE_ENV_PROXY='1')
            screen = self.live_of(r['id'])['screen']
            if screen:
                env['DISPLAY'] = screen['inside']
        elif r['kind'] == 'linux':
            env.update(linux.ENV)
        else:
            env['PATH'] = os.environ.get('PATH', '') or os.defpath
            if os.name == 'nt':
                env.update({k: v for k, v in os.environ.items() if k.upper() in _ALLOW_ENV_NT})
        for k, v in (extra or {}).items():
            if not _SECRET_ENV.search(str(k)):
                env[str(k)] = str(v)
        return env

    # ── running a command ───────────────────────────────────────────────────
    def run(self, room_id, command, timeout=600, stop=None, root=False, env=None):
        r = self.need(room_id)
        if r['state'] == 'thrown_away':
            raise cos.Problem('That room has gone.', 404)
        if r.get('size', 0) > self.disk_mb << 20:
            return {'code': 122, 'out': 'This room is full. Throw something away in it, or start a fresh room.'}
        live = self.live_of(room_id)
        with self.lock_of(room_id):
            self.awake(r)
            live['runs'] += 1
            r['used'] = _now()
            if r['state'] in ('asleep', 'kept'):
                r['state'] = 'ready'
        try:
            if r['kind'] == 'container':
                return self._run_inside(r, command, timeout, stop, root, env)
            if r['kind'] == 'linux':                # always as the room's root, which is nobody outside it
                said = self.linux.run(r['id'], command, self.env_for(r, True, env), timeout, stop, lambda: r.get('paused'))
                return dict(said, out=_ANSI.sub('', said['out']))
            return self._run_held(r, command, timeout, stop, root, env)
        finally:
            with self.lock_of(room_id):
                live['runs'] -= 1
                r['used'] = _now()
                live['sized'] = 0
                r['changes_at'] = 0
                if room_id in self.rooms:
                    self.write(r)

    def _enter(self, r, argv, root, extra, out):
        """Start a program inside a container room. → the helper's Popen."""
        d = self.at(r['id'])
        spec = {'pid': r['keeper']['pid'], 'uid': r.get('uid', 0), 'gid': r.get('uid', 0), 'root': bool(root),
                'argv': argv, 'cwd': str(d / 'project'), 'env': self.env_for(r, root, extra),
                'limits': {'procs': self.procs, 'file': self.disk_mb << 20,
                           'data': 0 if (self.limits.kind == 'v2' or 'memory' in self.limits.roots) else self.memory_mb << 20},
                'cgroups': self.limits.make(r['id'], self.memory_mb, self.procs), 'once': True}
        path = str(d / 'tmp' / ('run-%s.json' % uuid.uuid4().hex[:10]))
        files.save(path, spec)
        return subprocess.Popen([sys.executable, '-I', box.__file__, 'enter', path], stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=True, cwd='/',
                                env={'LC_ALL': 'C.UTF-8'})

    def _note_running(self, r):
        with self.lock_of(r['id']):
            self.write(r)

    def _run_inside(self, r, command, timeout, stop, root, extra):
        live = self.live_of(r['id'])
        with tempfile.TemporaryFile() as out:
            p = self._enter(r, ['/bin/sh', '-c', command], root, extra, out)
            live['pids'][p.pid] = _started(p.pid)
            with self.lock_of(r['id']):
                self.write(r)                       # on disk, so an office that dies leaves a note of what it was running
            end, note = time.monotonic() + timeout, ''
            try:
                while p.poll() is None:
                    if stop is not None and stop.is_set():
                        note = 'stopped'
                        break
                    if r.get('paused'):
                        end += 0.05                 # a frozen room's clock does not run
                    elif time.monotonic() > end:
                        note = 'stopped after %d seconds without finishing' % timeout
                        break
                    time.sleep(0.05)
            finally:
                if p.poll() is None:
                    p.terminate()                   # the helper ends the command and all it started
                    try:
                        p.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
                live['pids'].pop(p.pid, None)
            size = out.seek(0, os.SEEK_END)
            out.seek(max(0, size - OUTPUT_MAX))
            text = _ANSI.sub('', out.read().decode('utf-8', 'replace'))
        if size > OUTPUT_MAX:
            text = '… earlier output left out\n' + text
        if note:
            return {'code': 130 if note == 'stopped' else 124, 'out': (text.rstrip() + '\n(%s)' % note).lstrip(), 'note': note}
        return {'code': p.returncode, 'out': text}

    def _run_held(self, r, command, timeout, stop, root, extra):
        wb = self.workbench()
        kind = ''
        try:
            kind = wb.cage() if wb else ''
        except Exception:
            pass
        if not kind:
            return {'code': 126, 'out': 'This computer cannot hold a command inside a room, so it was not run.'}
        if root:
            return {'code': 126, 'out': 'Rooms on this computer have no root account. Run it without root.'}
        d = self.at(r['id'])
        live = self.live_of(r['id'])
        try:
            note, rc, text, size = wb._run_caged(kind, command, str(d / 'project'), timeout, stop or threading.Event(),
                                                 self.env_for(r, False, extra), d / 'home',
                                                 _Record(live['pids'], lambda: self._note_running(r)),
                                                 **({'also': [str(self.shared())]} if kind == 'linux' else {}))
        except wb.Refused as e:
            return {'code': 126, 'out': str(e)}
        text = _ANSI.sub('', text or '')
        if len(text) > OUTPUT_MAX:
            text = '… earlier output left out\n' + text[-OUTPUT_MAX:]
        if note:
            return {'code': 130 if note == 'stopped' else 124, 'out': (text.rstrip() + '\n(%s)' % note).lstrip(), 'note': note}
        return {'code': rc, 'out': text}

    # ── making a room ───────────────────────────────────────────────────────
    def make(self, project, job='', coworker='', name='', own=False):
        office = self.kernel.office
        if not project or not os.path.isdir(str(project)):
            raise cos.Problem('That project folder is not there.', 404)
        real = os.path.realpath(str(project))
        home = os.path.realpath(os.path.expanduser('~'))
        state = os.path.realpath(str(self.kernel.state))
        if real in ('/', home, os.path.dirname(home)) or len(pathlib.Path(real).parts) < 2 \
                or (state + os.sep).startswith(real + os.sep) or (real + os.sep).startswith(str(self.dir) + os.sep):
            raise cos.Problem('A room needs one project folder, not your whole home or disk.', 400)
        # `own` is for a folder the office made itself (the safety check's). Only
        # another piece can say so; the route that people and apps call never does.
        if not own and office.within_allowed and not office.within_allowed(real):
            raise cos.Problem('That folder has not been opened to the office yet.', 403)
        with self.lock:
            have = [r for r in self.rooms.values()]
            most = self.max_rooms()
            if len(have) >= most:
                kept = sorted((r for r in have if r['state'] == 'kept' and not self.live_of(r['id'])['runs']),
                              key=lambda r: r.get('kept_at', 0))
                if not kept:
                    raise cos.Problem('You have %d rooms, and that is as many as this computer can hold at once. '
                                      'Keep or throw one away, then try again.' % len(have), 409)
                self.throw_away(kept[0]['id'], why='made space for a new room')
            can = self.can()
            rid = 'room_' + uuid.uuid4().hex[:12]
            r = {'id': rid, 'name': str(name or os.path.basename(real))[:80], 'job': str(job or ''),
                 'coworker': str(coworker or ''), 'kind': can['kind'], 'project': real, 'made': _now(), 'state': 'ready',
                 'used': _now(), 'points': [], 'left_out': [], 'keeper': None, 'size': 0, 'paused': False,
                 'base': self.base() if can['kind'] == 'container' else '',
                 'image': self.linux.image() if can['kind'] == 'linux' else '', 'image0': self.linux.image(), 'seq': 0,
                 'uid': ROOM_UID if can['kind'] == 'container' and hasattr(os, 'geteuid') and os.geteuid() == 0 else 0,
                 'changes': {'files': 0, 'added': 0, 'removed': 0}}
            self.rooms[rid] = r
        d = self.at(rid)
        try:
            d.mkdir(parents=True)
            if hasattr(os, 'chmod'):
                os.chmod(str(d), 0o711 if r['uid'] else 0o700)    # a stepped-down room must be able to stand in its own folder
            store = files.Store(d / 'store')
            listing, real_listing, left_out = files.copy_in(real, d / 'project', store, owner=self.owner(r))
            r['left_out'] = left_out[:200]
            files.save(d / 'base.json', listing)
            files.save(d / 'real.json', real_listing)
            files.save(d / 'index.json', listing)
            (d / 'points').mkdir()
            if r['kind'] == 'container':
                self._prepare(r)
            elif r['kind'] != 'linux':
                (d / 'home').mkdir()
            self._point(r, 'When the room was made', listing)
            r['size'] = files.tree_size(d)
            self.write(r)
        except BaseException:
            with self.lock:
                self.rooms.pop(rid, None)
            files.rmtree(d)
            raise
        self.kernel.emit('room.made', '%s got a room for %s.' % (coworker, r['name']) if coworker
                         else 'A room was made for %s.' % r['name'], coworker=r['coworker'], job=r['job'], room=rid,
                         room_kind=r['kind'])
        return self.shown(r)

    # ── restore points ──────────────────────────────────────────────────────
    def _point(self, r, label, listing, home=None, seq=0):
        p = {'id': 'point_' + uuid.uuid4().hex[:10], 'at': _now(), 'label': str(label or 'Restore point')[:80], 'seq': seq}
        files.save(self.at(r['id']) / 'points' / (p['id'] + '.json'), {'project': listing, 'home': home})
        r['points'].append(p)
        while len(r['points']) > MAX_POINTS:
            old = r['points'].pop(1)                # the first one, as the room arrived, always stays
            try:
                os.unlink(str(self.at(r['id']) / 'points' / (old['id'] + '.json')))
            except OSError:
                pass
        return p

    def _cut(self, r):
        """Freeze what the room's disk has become as a layer of its own. → the
        number of the newest layer."""
        d = self.at(r['id'])
        have = sorted(int(n) for n in os.listdir(str(d / 'sys/layers')) if n.isdigit())
        uppers = [m['name'] for m in self._mounts(r) if os.listdir(str(d / 'sys/upper' / m['name']))]
        if not uppers:
            return have[-1]
        self.halt(r)                                # a disk is not cut while programs write to it
        seq = have[-1] + 1
        (d / 'sys/layers' / str(seq)).mkdir()
        for name in uppers:
            os.rename(str(d / 'sys/upper' / name), str(d / 'sys/layers' / str(seq) / name))
            files.rmtree(d / 'sys/work' / name)
            for k in ('upper', 'work'):
                (d / 'sys' / k / name).mkdir()
                if r.get('uid'):
                    os.chown(str(d / 'sys' / k / name), r['uid'], r['uid'])
        if r.get('uid'):
            os.chown(str(d / 'sys/layers' / str(seq)), r['uid'], r['uid'])
        return seq

    def save(self, room_id, label):
        r = self.need(room_id)
        d = self.at(room_id)
        with self.lock_of(room_id):
            if self.live_of(room_id)['runs']:
                raise cos.Problem('A command is running in that room. A restore point can be saved once it finishes.', 409)
            store = files.Store(d / 'store')
            listing = files.scan(d / 'project', known=files.load(d / 'index.json', {}), store=store)
            files.save(d / 'index.json', listing)
            if r['kind'] == 'container':
                p = self._point(r, label, listing, seq=self._cut(r))
            elif r['kind'] == 'linux':
                image = self._linux(self.linux.cut, room_id, r['seq'] + 1)
                if image:
                    r.update(image=image, seq=r['seq'] + 1)
                p = self._point(r, label, listing, seq=r['seq'])
                p['image'] = r['image']
            else:
                p = self._point(r, label, listing, home=files.scan(d / 'home', store=store))
            r['used'] = _now()
            self.live_of(room_id)['sized'] = 0
            self.write(r)
        self.kernel.emit('room.saved', 'Restore point saved in %s: %s.' % (self._whose(r)[0].lower() + self._whose(r)[1:], p['label']),
                         coworker=r['coworker'], job=r['job'], room=room_id, point=p['id'])
        return {'id': p['id'], 'at': p['at'], 'label': p['label']}

    def rewind(self, room_id, point_id):
        r = self.need(room_id)
        d = self.at(room_id)
        with self.lock_of(room_id):
            at = next((i for i, p in enumerate(r['points']) if p['id'] == point_id), None)
            if at is None:
                raise cos.Problem('That restore point is not there any more.', 404)
            p = r['points'][at]
            kept = files.load(d / 'points' / (p['id'] + '.json'))
            if not kept:
                raise cos.Problem('That restore point could not be read, so nothing was changed.', 500)
            self.halt(r)                            # the computer goes back: what was running on it ends
            store = files.Store(d / 'store')
            if r['kind'] == 'container':
                for n in os.listdir(str(d / 'sys/layers')):
                    if n.isdigit() and int(n) > p['seq']:
                        files.rmtree(d / 'sys/layers' / n)
                for m in self._mounts(r):
                    for k in ('upper', 'work'):
                        files.rmtree(d / 'sys' / k / m['name'])
                        (d / 'sys' / k / m['name']).mkdir()
                        if r.get('uid'):
                            os.chown(str(d / 'sys' / k / m['name']), r['uid'], r['uid'])
            elif r['kind'] == 'linux':
                self._linux(self.linux.back, room_id, p['seq'])
                r.update(image=p.get('image') or r.get('image0') or self.linux.image(), seq=p['seq'])
            elif kept.get('home') is not None:
                files.restore(d / 'home', kept['home'], store)
            listing = files.restore(d / 'project', kept['project'], store, owner=self.owner(r))
            files.save(d / 'index.json', listing)
            for later in r['points'][at + 1:]:
                try:
                    os.unlink(str(d / 'points' / (later['id'] + '.json')))
                except OSError:
                    pass
            del r['points'][at + 1:]
            wanted = set()
            for q in r['points']:
                saved = files.load(d / 'points' / (q['id'] + '.json'), {}) or {}
                for part in ('project', 'home'):
                    wanted.update(e[4] for e in (saved.get(part) or {}).values() if e[0] == 'f')
            wanted.update(e[4] for e in (files.load(d / 'base.json', {}) or {}).values() if e[0] == 'f')
            store.sweep(wanted)
            if r['state'] in ('asleep', 'kept'):
                r['state'] = 'ready'
            r['used'] = _now()
            r['changes_at'] = 0
            self.live_of(room_id)['sized'] = 0
            self.summary(r, force=True)
            self.write(r)
        self.kernel.emit('room.rewound', '%s went back to "%s".' % (self._whose(r), p['label']),
                         coworker=r['coworker'], job=r['job'], room=room_id, point=p['id'])
        return self.shown(r)

    # ── changes, Keep, Throw away ───────────────────────────────────────────
    def compare(self, r, with_diff=True):
        d = self.at(r['id'])
        base = files.load(d / 'base.json', {}) or {}
        real = r['project'] if os.path.isdir(r['project']) else None
        found = files.compare(base, str(d / 'project'), real, room_known=files.load(d / 'index.json', None),
                              real_known=files.load(d / 'real.json', None), with_diff=with_diff,
                              store=files.Store(d / 'store'))
        found['real_gone'] = real is None
        return found

    def summary(self, r, force=False):
        if r['state'] == 'thrown_away':
            return
        if not force and time.time() - r.get('changes_at', 0) < 8:
            return
        try:
            found = self.compare(r)
        except OSError:
            return
        r['changes'] = {'files': len(found['files']), 'added': found['added'], 'removed': found['removed'],
                        'clashes': len(found['clashes'])}
        r['changes_at'] = time.time()

    def changes(self, room_id):
        r = self.need(room_id)
        found = self.compare(r)
        r['changes'] = {'files': len(found['files']), 'added': found['added'], 'removed': found['removed'],
                        'clashes': len(found['clashes'])}
        r['changes_at'] = time.time()
        return {'files': found['files'], 'diff': found['diff'], 'added': found['added'], 'removed': found['removed'],
                'clashes': found['clashes'], 'seen': files.seen(found)}

    @staticmethod
    def _names(paths, most=6):
        paths = list(paths)
        return ', '.join(paths[:most]) + (' and %d more' % (len(paths) - most) if len(paths) > most else '')

    def keep_plan(self, r):
        """→ (found, sentence why not). The sentence is '' when Keep can go ahead."""
        found = self.compare(r, with_diff=False)
        if found['real_gone']:
            return found, 'The real folder for %s is not there any more, so there is nowhere to keep this.' % r['name']
        if not found['files']:
            return found, 'There is nothing to keep: this room has not changed the project.'
        if found['clashes']:
            return found, ('Nothing was kept, because these files changed in your real folder as well: %s. '
                           'Look at both, then rewind the room or change your copy.' % self._names(found['clashes']))
        return found, ''

    def keep_now(self, r, found):
        d = self.at(r['id'])
        try:
            done = files.bring_out(found, str(d / 'project'), r['project'], files.Store(d / 'store'))
        except files.Outside:
            raise cos.Problem('Nothing was kept: one of the changes would have landed outside the project folder.', 409)
        except files.Moved:
            raise cos.Problem(_CHANGED, 409)
        except ValueError:
            raise cos.Problem('Nothing was kept, because these files changed in your real folder as well: %s.'
                              % self._names(found['clashes']), 409)
        base = files.load(d / 'base.json', {}) or {}
        for row in found['files']:                  # what was kept is now what the room started from
            now = found['room'].get(row['path'])
            if now is None:
                base.pop(row['path'], None)
            else:
                base[row['path']] = now
                parts = row['path'].split('/')
                for i in range(1, len(parts)):
                    base.setdefault('/'.join(parts[:i]), ['d', 0o755, 0, 0, '', 0])
        files.save(d / 'base.json', base)
        try:
            os.unlink(str(d / 'real.json'))
        except OSError:
            pass
        r['state'] = 'kept'
        r['kept_at'] = _now()
        r['changes'] = {'files': 0, 'added': 0, 'removed': 0, 'clashes': 0}
        r['changes_at'] = time.time()
        self.write(r)
        n = len(done)
        self.kernel.emit('room.kept', '%d changed %s kept in %s.' % (n, 'file' if n == 1 else 'files', r['name']),
                         coworker=r['coworker'], job=r['job'], room=r['id'], files=n, notify=True, app='rooms', tone='good')
        return done

    def throw_away(self, room_id, why=''):
        r = self.need(room_id)
        with self.lock_of(room_id):
            self.halt(r)
            if r['kind'] == 'linux':
                try:
                    self.linux.drop(room_id)
                except linux.NotDone as e:          # swept at the next start
                    print('[rooms] %s' % e, file=sys.stderr, flush=True)
            r['state'] = 'thrown_away'
            with self.lock:
                self.rooms.pop(room_id, None)
                self.remember_gone(r, why)
            files.rmtree(self.at(room_id))
            if self.at(room_id).exists():           # layers a room's root made unreadable to us
                self._scrub(r)
        self.kernel.emit('room.thrown_away', '%s was thrown away.' % self._whose(r), coworker=r['coworker'],
                         job=r['job'], room=room_id)
        return {'id': room_id, 'state': 'thrown_away'}

    def _scrub(self, r):
        """Remove what is left by being the room's root for a moment."""
        d = str(self.at(r['id']))
        if r['kind'] == 'linux':
            self._linux(self.linux.host.scrub, d)
        elif sys.platform == 'linux' and shutil.which('unshare'):
            subprocess.run(['unshare', '--user', '--map-root-user', 'rm', '-rf', d], capture_output=True, timeout=120)
        files.rmtree(d)

    def sleep(self, r, why='It had been quiet for a while.'):
        with self.lock_of(r['id']):
            if r['state'] not in ('ready', 'working') or self.live_of(r['id'])['runs']:
                return False
            self.halt(r)
            r['state'] = 'asleep'
            self.write(r)
        self.kernel.emit('room.asleep', '%s went to sleep. %s' % (self._whose(r), why), coworker=r['coworker'],
                         job=r['job'], room=r['id'])
        return True

    # ── freeze and thaw ─────────────────────────────────────────────────────
    def pause(self, room_id, on=True):
        r = self.need(room_id)
        if r['kind'] != 'linux' and not hasattr(signal, 'SIGSTOP'):
            raise cos.Problem('This computer cannot pause a room.', 400)
        with self.lock_of(room_id):
            live = self.live_of(room_id)
            if r['kind'] == 'linux':
                self._linux(self.linux.pause, room_id, on)
            if on:
                r['paused'] = True
            if r['kind'] == 'linux':
                pass                                # done, or it would have raised
            elif r['kind'] == 'container':
                if not self.limits.freeze(room_id, on):
                    seen = set()
                    for _ in range(5):              # twice over: what was starting while we looked
                        new = [p for p in self.inside(r) if p not in seen]
                        if not new:
                            break
                        for p in new:
                            _kill(p, signal.SIGSTOP if on else signal.SIGCONT)
                            seen.add(p)
            else:
                for p in _children([pid for pid, start in live['pids'].items() if _started(pid) == start]):
                    _kill(p, signal.SIGSTOP if on else signal.SIGCONT)
            if not on:
                r['paused'] = False
            self.write(r)
        return self.shown(r)

    # ── at start, and while the office runs ─────────────────────────────────
    def load(self):
        for d in sorted(self.dir.iterdir()) if self.dir.is_dir() else ():
            r = files.load(d / 'room.json')
            if not r or r.get('id') != d.name:
                if d.is_dir() and d.name.startswith('room_'):
                    files.rmtree(d)                 # half made when the office went down
                continue
            self.rooms[r['id']] = r
            live = self.live_of(r['id'])
            for pid, start in (r.get('pids') or {}).items():    # commands of an office that is gone
                if _started(int(pid)) == start:
                    if r['kind'] == 'container':
                        _kill(int(pid), signal.SIGTERM)     # the helper ends its command; the room itself stays
                    else:
                        for p in set(_children([int(pid)]) + _group(int(pid))):
                            _kill(p)
                elif r['kind'] not in ('container', 'linux') and not _started(int(pid)):
                    for p in _group(int(pid)):      # its first process went with the office; the rest did not
                        _kill(p)
            if r['kind'] not in ('container', 'linux') and r.get('pids'):
                for p in _left_in(d):               # whatever its commands started that outlived them
                    _kill(p)
            r['pids'] = {}
            if r['kind'] == 'container' and _alive(r.get('keeper')):
                self._open_gate(r)                  # still running: it is this office's room again
                self._touch(r)
                if r.get('paused'):
                    try:
                        self.pause(r['id'], False)
                    except cos.Problem:
                        pass
                r['state'] = 'ready' if r['state'] in ('ready', 'working') else r['state']
            else:
                r['keeper'] = None
                r['paused'] = False
                if r['state'] in ('ready', 'working'):
                    r['state'] = 'asleep'
            live['runs'] = 0
            self.write(r)

    def tick(self):
        now = _now()
        for r in list(self.rooms.values()):
            live = self.live_of(r['id'])
            try:
                if r['kind'] == 'container' and r.get('keeper'):
                    if _alive(r['keeper']):
                        self._touch(r)
                    elif not live['runs']:
                        with self.lock_of(r['id']):
                            self.halt(r)
                            if r['state'] in ('ready', 'working'):
                                r['state'] = 'asleep'
                            self.write(r)
                idle = now - r.get('used', 0) > SLEEP_AFTER * 1000
                if idle and r['state'] in ('ready', 'working') and not live['runs'] and not r.get('paused') \
                        and (r['id'] in self.linux.on if r['kind'] == 'linux' else r['kind'] == 'container' and r.get('keeper')):
                    self.sleep(r)
                if not live['sized'] or (live['runs'] and time.time() - live['sized'] > 60):
                    r['size'] = files.tree_size(self.at(r['id']))
                    live['sized'] = time.time()
            except Exception:
                import traceback
                traceback.print_exc()

    def loop(self):
        while not self.stop.wait(TICK):
            self.tick()
            try:
                self.linux.tick()
            except Exception:                                       # noqa: BLE001
                import traceback
                traceback.print_exc()


# ── the calls other pieces make (docs/os/CONTRACTS.md) ──────────────────────
_CHANGED = 'Nothing was kept, because the room changed after you were shown what is in it. Look at the changes again.'


def _of(kernel):
    rooms = _ALL.get(id(kernel))
    if rooms is None:
        raise cos.Problem('Rooms are not running in this office.', 503)
    return rooms


def shared_files(kernel, most=50):
    """What is in the folder every room shares. → {'count', 'size', 'files': [{name, size, at}]}
    Looked at, never opened or followed: what is in there was put by coworkers."""
    top, found, size = str(_of(kernel).shared()), [], 0
    for base, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(base, d))]
        for n in names:
            try:
                st = os.lstat(os.path.join(base, n))
            except OSError:
                continue
            size += st.st_size
            found.append({'name': os.path.relpath(os.path.join(base, n), top).replace(os.sep, '/'),
                          'size': st.st_size, 'at': int(st.st_mtime * 1000)})
        if len(found) > 5000:
            break
    found.sort(key=lambda f: -f['at'])
    return {'count': len(found), 'size': size, 'files': found[:most]}


def make(kernel, project, job='', coworker='', name='', own=False):
    """A new room with a copy of the project inside. → room dict"""
    return _of(kernel).make(project, job=job, coworker=coworker, name=name, own=own)


def run(kernel, room_id, command, timeout=600, stop=None, root=False, env=None):
    """Run a shell command in the room, in its copy of the project.
    → {'code', 'out'}. `root` runs it as the room's root (container rooms);
    otherwise as the room's everyday account, where `sudo` works too. `env`
    adds names to the room's own environment; nothing that looks like a key
    is passed."""
    return _of(kernel).run(room_id, command, timeout=timeout, stop=stop, root=root, env=env)


def path(kernel, room_id):
    """The room's copy of the project. The same path inside the room and out."""
    rooms = _of(kernel)
    r = rooms.need(room_id)
    r['used'] = _now()
    return str(rooms.at(room_id) / 'project')


def save(kernel, room_id, label):
    return _of(kernel).save(room_id, label)


def rewind(kernel, room_id, point_id):
    return _of(kernel).rewind(room_id, point_id)


def changes(kernel, room_id):
    """→ {'files': [{'path', 'kind', ...}], 'diff': str, ...}"""
    return _of(kernel).changes(room_id)


class _No(object):
    """A refusal, shaped like doors.Decision, for an office with no doors."""
    allowed, door, by = False, '', 'nobody'

    def __init__(self, reason):
        self.reason = reason

    def __bool__(self):
        return False
    __nonzero__ = __bool__

    def as_dict(self):
        return {'allowed': False, 'reason': self.reason, 'door': '', 'by': 'nobody'}


def keep(kernel, room_id, stop=None):
    """Ask the person, then copy the room's changes into the real folder.
    → Decision. Call from a job's thread; it waits for the answer."""
    rooms = _of(kernel)
    r = rooms.need(room_id)
    doors = kernel.piece('doors')
    no = (lambda why: doors.Decision(False, why, by='nobody')) if doors else _No
    found, why = rooms.keep_plan(r)
    if why:
        return no(why)
    if not doors:
        return no('Nobody can be asked here, so nothing was kept.')
    n = len(found['files'])
    d = doors.ask(kernel, 'keep', 'Keep %d changed %s in %s' % (n, 'file' if n == 1 else 'files', r['name']),
                  detail='\n'.join('%s  %s' % ({'added': 'new', 'changed': 'changed', 'removed': 'removed'}[f['kind']], f['path'])
                                   for f in found['files'][:60]) + ('\n… and %d more' % (n - 60) if n > 60 else ''),
                  coworker=r['coworker'], job=r['job'], room=room_id, target=r['project'], stop=stop)
    if not d.allowed:
        return d
    with rooms.lock_of(room_id):
        shown = files.seen(found)
        found, why = rooms.keep_plan(r)             # the yes may have taken a while
        if why or files.seen(found) != shown:       # and it was for what the card said
            return no(why or _CHANGED)
        try:
            rooms.keep_now(r, found)
        except cos.Problem as e:
            return no(str(e))
    return d


def throw_away(kernel, room_id):
    return _of(kernel).throw_away(room_id)


def could(kernel, room_id):
    """Can that room, only a copy of a project now, get a Linux computer of its own?"""
    rooms = _of(kernel)
    return rooms.could(rooms.need(room_id))


def give_linux(kernel, room_id, stop=None):
    """Turn that room into a Cafreso Linux computer. The first time on this
    computer the person is asked, and it is set up. → '' or why not. Call from
    a job's thread; it waits."""
    return _of(kernel).give_linux(room_id, stop)


def screen(kernel, room_id):
    """Start (or find) the room's screen. → {'kind': 'vnc'|'none', 'host',
    'port', ...} or None when the room has gone."""
    rooms = _of(kernel)
    r = rooms.rooms.get(room_id)
    if not r:
        return None
    from . import rooms_screen
    return rooms_screen.screen(rooms, r)


def pause(kernel, room_id):
    return _of(kernel).pause(room_id, True)


def resume(kernel, room_id):
    return _of(kernel).pause(room_id, False)


def get(kernel, room_id):
    rooms = _of(kernel)
    r = rooms.rooms.get(room_id)
    if r:
        return rooms.shown(r)
    return next((dict(g) for g in rooms.gone if g['id'] == room_id), None)


def all(kernel):                # noqa: A001  (the contract's name)
    rooms = _of(kernel)
    return [rooms.shown(r) for r in sorted(rooms.rooms.values(), key=lambda r: -r['made'])]


def sleep(kernel, room_id):
    rooms = _of(kernel)
    return rooms.sleep(rooms.need(room_id), why='You put it to sleep.')


# ── routes ──────────────────────────────────────────────────────────────────
def mount(kernel):
    rooms = Rooms(kernel)
    _ALL[id(kernel)] = rooms
    rooms.load()
    threading.Thread(target=rooms.loop, daemon=True, name='rooms').start()

    def one(req):
        return rooms.need(req.params['id'])

    def listing(req):
        for r in list(rooms.rooms.values()):
            if r['state'] in ('ready', 'working', 'kept'):
                rooms.summary(r)
        can = dict(rooms.can())
        can['have'] = len(rooms.rooms)
        if can['kind'] != 'container':
            can['linux'] = rooms.linux.status()
        return {'rooms': all(kernel), 'can': can, 'gone': rooms.gone[:10], 'shared': shared_files(kernel)}

    def detail(req):
        r = one(req)
        found = rooms.changes(r['id'])
        gate = rooms.live_of(r['id'])['gate']
        reached, refused = gate.reached() if gate else ([], [])
        if r['kind'] == 'linux':
            reached = refused = None                # its own wall keeps no list
        return {'room': rooms.shown(r), 'changes': found, 'left_out': r.get('left_out') or [],
                'programs': rooms.programs(r), 'reached': reached and reached[:40], 'refused': refused and refused[:40]}

    def new(req):
        return {'room': make(kernel, req.body.get('project', ''), coworker=req.body.get('coworker', ''),
                             name=req.body.get('name', ''))}

    def set_up(req):                                # the person's own press is the yes
        rooms.linux.set_up()
        return {'linux': rooms.linux.status()}

    def remove(req):
        if any(rooms.live_of(r['id'])['runs'] for r in rooms.rooms.values() if r['kind'] == 'linux'):
            raise cos.Problem('A coworker is working in one of those rooms. Stop that job first, then remove it.', 409)
        rooms.linux.remove()
        rooms.lose_linux()
        return {'linux': rooms.linux.status()}

    def keep_pressed(req):                          # the person's own press is the yes, for what `seen` says they saw
        r = one(req)
        with rooms.lock_of(r['id']):
            found, why = rooms.keep_plan(r)
            if why or req.body.get('seen') != files.seen(found):
                raise cos.Problem(why or _CHANGED, 409)
            done = rooms.keep_now(r, found)
        return {'room': rooms.shown(r), 'kept': len(done)}

    kernel.route('GET', '/cos/rooms', listing)
    kernel.route('GET', '/cos/rooms/linux', lambda req: {'linux': rooms.linux.status()})
    kernel.route('POST', '/cos/rooms/linux/set-up', set_up)
    kernel.route('POST', '/cos/rooms/linux/remove', remove)
    kernel.route('POST', '/cos/rooms', new)
    kernel.route('GET', '/cos/rooms/<id>', detail)
    kernel.route('POST', '/cos/rooms/<id>/keep', keep_pressed)
    kernel.route('POST', '/cos/rooms/<id>/throw-away', lambda req: {'room': throw_away(kernel, one(req)['id'])})
    kernel.route('POST', '/cos/rooms/<id>/rewind', lambda req: {'room': rewind(kernel, one(req)['id'], req.body.get('point', ''))})
    kernel.route('POST', '/cos/rooms/<id>/save',
                 lambda req: {'point': save(kernel, one(req)['id'], req.body.get('label') or 'Saved by you'),
                              'room': rooms.shown(one(req))})
    kernel.route('POST', '/cos/rooms/<id>/sleep', lambda req: {'slept': sleep(kernel, one(req)['id']), 'room': rooms.shown(one(req))})


def shutdown(kernel):
    """The office is closing: nothing is left running, every room's disk stays."""
    rooms = _ALL.pop(id(kernel), None)
    if not rooms:
        return
    rooms.stop.set()
    rooms.linux.close()                             # all of its rooms at once
    for r in list(rooms.rooms.values()):
        with rooms.lock_of(r['id']):
            rooms.halt(r)
            if r['state'] in ('ready', 'working'):
                r['state'] = 'asleep'
            rooms.write(r)
