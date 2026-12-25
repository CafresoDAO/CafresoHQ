"""The computer HQ runs on (docs/os/CONTRACTS.md, piece 6).

HQ has to know its computer to use it well: how much memory, disk and how many
processors it has, whether a GPU is here or the Cafreso GPU answers, how many
rooms can work at once, and what is wrong with it, in sentences with a fix.

  GET  /cos/machine         this computer at a glance, and its health checks
  GET  /cos/machine/busy    is a room or a job working right now? (the idle
                            sweep of a hosted desktop reads this before it
                            puts the desktop to sleep)
  POST /cos/machine/check   look again now
  POST /cos/machine/fix     { id }: one of the safe fixes a check offers

  machine.capacity(kernel) -> {'rooms_max', 'memory_free_mb', 'cpus', 'gpu', 'kind'}

On Cafreso Linux the checks come from `cafreso doctor --json`, which knows the
desktop from the inside. Everywhere else this file measures what it can with
the standard library alone, on Linux, Mac and Windows.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

import cos

TICK = float(os.environ.get('CAFRESO_MACHINE_TICK_S', 20))       # memory and disk are looked at this often
SLOW_EVERY = float(os.environ.get('CAFRESO_MACHINE_SLOW_S', 90))  # the doctor and the GPUs this often
ROOM_MB = 400            # a room with a build or a test run going; an idle one is a few MB
RESERVE_MB = 300         # always left for the desktop and the office
LOW_MEMORY = float(os.environ.get('CAFRESO_MACHINE_LOW_MEMORY', 0.90))    # of memory in use
LOW_DISK_MB = int(os.environ.get('CAFRESO_MACHINE_LOW_DISK_MB', 1024))
FIXES = {'clean': 'What thrown-away rooms left behind was removed.',
         'warm': 'Your room recipes are being prepared. New rooms start with them once that is done.',
         'caches': 'The downloads kept for rooms were cleared.'}
KINDS = {'cafreso': 'Cafreso Linux desktop', 'linux': 'Your own Linux computer', 'mac': 'Your Mac', 'windows': 'Your Windows PC'}

_lock = threading.RLock()
_stop = threading.Event()
_state = {'slow': None, 'slow_at': 0.0, 'low': set(), 'gpu': None, 'thread': None, 'kernel': None, 'boot': None}


# ── measuring ────────────────────────────────────────────────────────────────
def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except (OSError, ValueError):
        return ''


def _run(argv, timeout=8):
    try:
        out = subprocess.run(argv, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return out.stdout.decode('utf-8', 'replace').strip() if out.returncode == 0 else ''
    except (OSError, ValueError, subprocess.SubprocessError):
        return ''


def kind():
    if sys.platform == 'darwin':
        return 'mac'
    if os.name == 'nt':
        return 'windows'
    if os.environ.get('CAFRESO_MACHINE_KIND') in KINDS:
        return os.environ['CAFRESO_MACHINE_KIND']
    return 'cafreso' if os.path.isfile('/etc/cafreso-release') else 'linux'


def _name(k):
    if k == 'cafreso':
        rel = dict(l.split('=', 1) for l in _read('/etc/cafreso-release').splitlines() if '=' in l)
        v = rel.get('VERSION', '').strip('"')
        return 'Cafreso Linux' + (' ' + v if v else '')
    if k == 'mac':
        return ('macOS ' + platform.mac_ver()[0]).strip()
    if k == 'windows':
        return ('Windows ' + platform.release()).strip()
    for line in _read('/etc/os-release').splitlines():
        if line.startswith('PRETTY_NAME='):
            return line.split('=', 1)[1].strip().strip('"')
    return 'Linux'


def memory():
    """(used MB, total MB). In a hosted desktop these are the desktop's own
    limits, not the whole server's."""
    if sys.platform == 'linux':
        info = {}
        for line in _read('/proc/meminfo').splitlines():
            k, _, v = line.partition(':')
            info[k] = int(v.split()[0]) * 1024 if v.split() else 0
        total = info.get('MemTotal', 0)
        lim, used, stat = (_read('/sys/fs/cgroup/memory.max'), _read('/sys/fs/cgroup/memory.current'),
                           _read('/sys/fs/cgroup/memory.stat'))
        if not lim:
            lim, used, stat = (_read('/sys/fs/cgroup/memory/memory.limit_in_bytes'),
                               _read('/sys/fs/cgroup/memory/memory.usage_in_bytes'),
                               _read('/sys/fs/cgroup/memory/memory.stat'))
        if lim.isdigit() and used.isdigit() and 0 < int(lim) < total:
            cache = 0
            for line in stat.splitlines():
                if line.startswith(('inactive_file ', 'total_inactive_file ')):
                    cache = int(line.split()[1])
            return max(0, int(used) - cache) // 1048576, int(lim) // 1048576
        return (total - info.get('MemAvailable', 0)) // 1048576, total // 1048576
    if sys.platform == 'darwin':
        total = int(_run(['sysctl', '-n', 'hw.memsize']) or 0)
        free = 0
        page = 4096
        for line in _run(['vm_stat']).splitlines():
            if 'page size of' in line:
                page = int(''.join(c for c in line.split('page size of')[1] if c.isdigit()) or 4096)
            name, _, v = line.partition(':')
            if name in ('Pages free', 'Pages inactive', 'Pages speculative', 'Pages purgeable'):
                free += int(v.strip().rstrip('.') or 0)
        return max(0, total - free * page) // 1048576, total // 1048576
    if os.name == 'nt':
        try:
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ('total', 'avail', 'tp', 'ap', 'tv', 'av', 'aev')]
            s = Status()
            s.length = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return (s.total - s.avail) // 1048576, s.total // 1048576
        except Exception:
            pass
    return 0, 0


def disk():
    """(free MB, total MB) where the person's files and the rooms live."""
    try:
        u = shutil.disk_usage(os.path.expanduser('~'))
        return u.free // 1048576, u.total // 1048576
    except OSError:
        return 0, 0


def cpus():
    n = os.cpu_count() or 1
    if sys.platform == 'linux':
        quota = _read('/sys/fs/cgroup/cpu.max').split()
        if len(quota) == 2 and quota[0].isdigit() and int(quota[1] or 0) > 0:
            n = min(n, max(1, -(-int(quota[0]) // int(quota[1]))))
        try:
            n = min(n, len(os.sched_getaffinity(0)) or n)
        except (AttributeError, OSError):
            pass
    return n


def _local_gpu():
    if shutil.which('nvidia-smi'):
        out = _run(['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'], 5)
        if out:
            return out.splitlines()[0].strip()
    if sys.platform == 'darwin' and platform.machine() == 'arm64':
        return 'Apple silicon'
    return ''


def _brain_url():
    url = os.environ.get('CAFRESO_BRAIN_URL', '')
    if not url:
        for line in _read('/etc/cafresohq/office.env').splitlines() + _read('/etc/cafreso-office.env').splitlines():
            if line.startswith('CAFRESO_BRAIN_URL='):
                url = line.split('=', 1)[1].strip().strip('"')
    return url if url.startswith(('http://', 'https://')) else ''


def _cafreso_gpu():
    """'none' when this office was not given the Cafreso GPU, else 'answers' or 'silent'."""
    url = _brain_url()
    if not url:
        return 'none'
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url.rstrip('/') + '/models', timeout=4) as r:
            return 'answers' if r.status == 200 else 'silent'
    except Exception:
        return 'silent'


def _doctor():
    """What `cafreso doctor --json` says, or None where there is no such thing."""
    exe = os.environ.get('CAFRESO_DOCTOR', '') or shutil.which('cafreso') or ''
    if not exe or not os.path.isfile(exe):
        return None
    try:
        out = subprocess.run([exe, 'doctor', '--json'], capture_output=True, timeout=150, stdin=subprocess.DEVNULL)
        said = json.loads(out.stdout.decode('utf-8', 'replace') or 'null')
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return said if isinstance(said, dict) and isinstance(said.get('checks'), list) else None


# ── the rest of the office ───────────────────────────────────────────────────
def _rooms(kernel):
    """([room], can or None) from the rooms piece, never raising."""
    if not kernel.piece('rooms'):
        return [], None
    try:
        st, out = kernel.call('GET', '/cos/rooms')
        if st == 200:
            return list(out.get('rooms') or []), out.get('can') or None
    except Exception:
        pass
    return [], None


def _jobs(kernel):
    runtime = kernel.piece('runtime')
    if not runtime:
        return []
    try:
        if hasattr(runtime, 'jobs'):
            return list(runtime.jobs(kernel) or [])
        st, out = kernel.call('GET', '/cos/work')
        return list(out.get('jobs') or []) if st == 200 else []
    except Exception:
        return []


def busy(kernel):
    """A room or a job that is working counts as someone using this computer."""
    rooms = [r for r in _rooms(kernel)[0] if r.get('state') == 'working']
    jobs = [j for j in _jobs(kernel) if j.get('state') in ('working', 'waiting')]
    n_r, n_j = len(rooms), len(jobs)
    if n_r or n_j:
        parts = []
        if n_j:
            parts.append('%d job%s' % (n_j, '' if n_j == 1 else 's'))
        if n_r:
            parts.append('%d room%s' % (n_r, '' if n_r == 1 else 's'))
        text = '%s %s working, so this computer stays awake.' % (' and '.join(parts), 'is' if n_r + n_j == 1 else 'are')
    else:
        text = 'Nothing is working right now.'
    return {'busy': bool(n_r or n_j), 'rooms': n_r, 'jobs': n_j, 'text': text, 'at': int(time.time())}


def _rooms_max(used, total, n_cpus, in_rooms_mb=0):
    if os.environ.get('CAFRESO_ROOMS_MAX', '').isdigit():
        return max(1, int(os.environ['CAFRESO_ROOMS_MAX']))
    if not total:
        return max(2, n_cpus)
    by_memory = (total - max(0, used - in_rooms_mb) - RESERVE_MB) // ROOM_MB
    return int(max(1, min(by_memory, n_cpus * 4, 32)))


def capacity(kernel):
    """Quick enough to call before every room: nothing here starts a program
    (the GPU answer is the last one the slow look found)."""
    used, total = memory()
    n = cpus()
    with _lock:
        slow = _state['slow'] or {}
    doc = slow.get('doctor') or {}
    in_rooms = 0
    try:
        in_rooms = int(doc.get('rooms_working', 0)) * ROOM_MB if doc else 0
    except (TypeError, ValueError):
        in_rooms = 0
    return {'rooms_max': _rooms_max(used, total, n, in_rooms), 'memory_free_mb': max(0, total - used), 'cpus': n,
            'gpu': bool(slow.get('gpu') or slow.get('cafreso_gpu') == 'answers'), 'kind': kind()}


# ── health checks ────────────────────────────────────────────────────────────
def _check(cid, title, state, text, fix='', fix_id=''):
    return {'id': cid, 'title': title, 'state': state, 'text': text, 'fix': fix, 'fix_id': fix_id}


def _gb(mb):
    return ('%.1f GB' % (mb / 1024.0)) if mb >= 1024 else '%d MB' % mb


def _memory_check(used, total, rooms_max):
    if not total:
        return _check('memory', 'Memory', 'warn', 'HQ could not measure this computer\'s memory.')
    part = used / float(total)
    if part >= LOW_MEMORY:
        return _check('memory', 'Memory', 'bad', '%s of %s is in use: nearly full. New jobs wait, and a room may be paused to '
                      'keep this computer answering.' % (_gb(used), _gb(total)),
                      'Close an app or a browser tab you are not using, or stop a job you do not need.')
    return _check('memory', 'Memory', 'ok' if part < .8 else 'warn',
                  '%s of %s is in use. There is room for about %d working room%s at once.'
                  % (_gb(used), _gb(total), rooms_max, '' if rooms_max == 1 else 's'))


def _disk_check(free, total, can_clean):
    if not total:
        return _check('disk', 'Disk', 'warn', 'HQ could not measure this computer\'s disk.')
    if free < LOW_DISK_MB:
        return _check('disk', 'Disk', 'bad', 'Only %s is free where your files live. Rooms and builds may fail.' % _gb(free),
                      'Remove what thrown-away rooms left behind.' if can_clean else 'Free some space, then look again.',
                      'clean' if can_clean else '')
    return _check('disk', 'Disk', 'ok' if free >= 4096 else 'warn', '%s is free where your files live.' % _gb(free))


def _rooms_check(can):
    if not can:
        return None
    strong = can.get('kind') in ('container', 'linux')
    more = (can.get('linux') or {}).get('supported')
    return _check('rooms', 'Rooms', 'ok' if strong else 'warn', can.get('why') or '',
                  '' if strong else 'Set up Cafreso Linux in Rooms, and every room is a computer of its own.' if more else
                  'Nothing to do: HQ gives rooms the strongest walls this computer allows.')


def _gpu_checks(local, cafreso):
    out = []
    if cafreso == 'answers':
        out.append(_check('cafreso-gpu', 'Cafreso GPU', 'ok', 'The Cafreso GPU answers. Coworkers can think on it at no cost to you.'))
    elif cafreso == 'silent':
        out.append(_check('cafreso-gpu', 'Cafreso GPU', 'warn', 'The Cafreso GPU is not answering right now. Coworkers who use it '
                          'wait or hand over to another of your AIs.', 'Nothing to do: HQ asks it again by itself.'))
    if local:
        out.append(_check('gpu', 'This computer\'s GPU', 'ok', '%s. AIs that run on this computer use it.' % local))
    return out


def _slow(kernel, force=False):
    """The parts that start a program or wait on the network, kept for a while."""
    with _lock:
        have, at = _state['slow'], _state['slow_at']
    if have and not force and time.time() - at < SLOW_EVERY * 2:
        return have
    doc = _doctor() if kind() in ('cafreso', 'linux') else None
    fresh = {'doctor': doc, 'gpu': _local_gpu(), 'cafreso_gpu': _cafreso_gpu(), 'name': _name(kind())}
    with _lock:
        _state['slow'], _state['slow_at'] = fresh, time.time()
    return fresh


def _stronger(k, total, n_cpus, free, local, cafreso, can):
    """One line on what would make this computer do more, most useful first."""
    hosted = k == 'cafreso'
    if total and total < 6000:
        return ('This desktop has %s of memory for you, the office and every room. More memory is what would let more '
                'coworkers work at once; ask Cafreso for a larger desktop.' % _gb(total)) if hosted else (
            'With %s of memory, two or three rooms can work at once. More memory is what would let more coworkers work side by side.' % _gb(total))
    if can and can.get('kind') not in ('container', 'linux'):
        if (can.get('linux') or {}).get('supported'):
            return ('Rooms here are copies of your project, not whole computers. Set up Cafreso Linux in Rooms, and every room '
                    'is a computer of its own where a coworker can install anything.')
        return ('Rooms here are copies of your project, not whole computers. On a Cafreso Linux desktop, or on Linux, '
                'every room is a computer of its own where a coworker can install anything.')
    if n_cpus <= 2:
        return 'With %d processor%s, builds in several rooms take turns. More processors would make them run side by side.' % (n_cpus, '' if n_cpus == 1 else 's')
    if not local and cafreso != 'answers':
        return 'There is no GPU here, so AIs that run on this computer are slow. Your online AIs are not affected.'
    if total and free < 20480:
        return 'Disk is the tightest thing here: %s free. Every room is a copy of a project, so space goes quickly.' % _gb(free)
    return 'This computer has room to spare. Nothing here is holding your coworkers back.'


def look(kernel, force=False):
    """Everything GET /cos/machine answers."""
    slow = _slow(kernel, force)
    doc = slow.get('doctor') or {}
    k = kind()
    used, total = memory()
    free, disk_total = disk()
    n = cpus()
    rooms, can = _rooms(kernel)
    working = len([r for r in rooms if r.get('state') == 'working'])
    in_rooms = max(working, int(doc.get('rooms_working') or 0)) * ROOM_MB
    rooms_max = _rooms_max(used, total, n, in_rooms)
    local, cafreso = slow.get('gpu') or '', slow.get('cafreso_gpu') or 'none'
    fixable = bool(doc)
    mine = [_rooms_check(can), _memory_check(used, total, rooms_max), _disk_check(free, disk_total, fixable)] + _gpu_checks(local, cafreso)
    mine = [c for c in mine if c]
    fresh = set(c['id'] for c in mine)
    checks = list(mine)
    for c in doc.get('checks') or []:
        if isinstance(c, dict) and c.get('id') not in fresh and c.get('text'):
            fix_id = c.get('fix_id') if c.get('fix_id') in FIXES else ''
            checks.append(_check(str(c.get('id', '')), str(c.get('title', '')), c.get('state') if c.get('state') in ('ok', 'warn', 'bad') else 'warn',
                                 str(c['text']), str(c.get('fix') or ''), fix_id))
    for piece in sorted(kernel.problems):
        checks.append(_check('piece-' + piece, 'HQ itself', 'bad', 'A part of HQ did not start: %s. The rest of the office works without it.' % piece,
                             'Restart HQ. If it happens again, tell Cafreso.'))
    order = {'bad': 0, 'warn': 1, 'ok': 2}
    checks.sort(key=lambda c: order[c['state']])
    if local and cafreso == 'answers':
        gpu_words = '%s here, and the Cafreso GPU answers.' % local
    elif local:
        gpu_words = '%s is in this computer.' % local
    elif cafreso == 'answers':
        gpu_words = 'No GPU in this computer. The Cafreso GPU answers, and coworkers can think on it.'
    elif cafreso == 'silent':
        gpu_words = 'No GPU in this computer, and the Cafreso GPU is not answering right now.'
    else:
        gpu_words = 'No GPU in this computer. Your online AIs do the thinking.'
    if can:
        protection = can.get('why') or ''
        room_kind = can.get('kind') or 'folder'
    else:
        protection = 'Rooms are not running in this office, so HQ cannot say how they are protected here.'
        room_kind = ''
    bad = len([c for c in checks if c['state'] == 'bad'])
    warn = len([c for c in checks if c['state'] == 'warn'])
    return {
        'kind': k, 'kind_words': KINDS[k], 'name': slow.get('name') or KINDS[k],
        'memory': {'used_mb': used, 'total_mb': total, 'free_mb': max(0, total - used)},
        'disk': {'used_mb': max(0, disk_total - free), 'total_mb': disk_total, 'free_mb': free},
        'cpus': n,
        'gpu': {'local': local, 'cafreso': cafreso, 'any': bool(local or cafreso == 'answers'), 'words': gpu_words},
        'rooms_max': rooms_max,
        'rooms': {'working': working, 'here': len([r for r in rooms if r.get('state') not in ('kept', 'thrown_away')]),
                  'kind': room_kind, 'protection': protection,
                  'network': (can or {}).get('network', ''), 'limits': (can or {}).get('limits', '')},
        'checks': checks, 'health': 'bad' if bad else 'warn' if warn else 'ok',
        'stronger': _stronger(k, total, n, free, local, cafreso, can),
        'busy': busy(kernel), 'checked': int(_state['slow_at'] * 1000), 'can_fix': sorted(FIXES) if fixable else [],
    }


# ── watching ─────────────────────────────────────────────────────────────────
def _watch_once(kernel):
    """Say so once when memory or disk runs low, and once when it is fine again."""
    used, total = memory()
    free, disk_total = disk()
    low = set()
    if total and used / float(total) >= LOW_MEMORY:
        low.add('memory')
    if disk_total and free < LOW_DISK_MB:
        low.add('disk')
    with _lock:
        was, _state['low'] = _state['low'], low
    if 'memory' in low - was:
        kernel.emit('machine.low', 'This computer is nearly out of memory: %s of %s in use. New jobs wait until there is room.' % (_gb(used), _gb(total)),
                    what='memory', used_mb=used, total_mb=total, notify=True, app='computer', tone='bad')
    if 'disk' in low - was:
        kernel.emit('machine.low', 'This computer is nearly out of disk: %s free. Rooms and builds may fail.' % _gb(free),
                    what='disk', free_mb=free, total_mb=disk_total, notify=True, app='computer', tone='bad')
    for what in was - low:
        kernel.emit('machine.checked', 'This computer has enough %s again.' % what, what=what, health='ok')
    return low


def _gpu_changed(kernel, slow):
    now = slow.get('cafreso_gpu')
    with _lock:
        was, _state['gpu'] = _state['gpu'], now
    if was is None or was == now or 'none' in (was, now):
        return
    if now == 'answers':
        kernel.emit('machine.gpu', 'The Cafreso GPU is answering again.', answers=True)
    else:
        kernel.emit('machine.gpu', 'The Cafreso GPU stopped answering. Coworkers who use it wait or hand over to another of your AIs.',
                    answers=False, notify=True, app='computer', tone='')


def _loop(kernel):
    last_slow = 0.0
    while not _stop.is_set():
        try:
            if time.time() - last_slow >= SLOW_EVERY:
                last_slow = time.time()
                _gpu_changed(kernel, _slow(kernel, force=True))
            _watch_once(kernel)
        except Exception:
            pass
        _stop.wait(TICK)


# ── routes ───────────────────────────────────────────────────────────────────
def mount(kernel):
    _stop.clear()
    with _lock:
        _state.update(slow=None, slow_at=0.0, low=set(), gpu=None, kernel=kernel)

    def get(req):
        return look(kernel)

    def get_busy(req):
        return busy(kernel)

    def check(req):
        out = look(kernel, force=True)
        _gpu_changed(kernel, _state['slow'] or {})
        _watch_once(kernel)
        bad = len([c for c in out['checks'] if c['state'] != 'ok'])
        kernel.emit('machine.checked', 'This computer was checked: %s.' % (
            'everything is fine' if not bad else '%d thing%s to look at' % (bad, '' if bad == 1 else 's')), health=out['health'])
        return out

    def fix(req):
        fid = str(req.body.get('id') or '')
        if fid not in FIXES:
            raise cos.Problem('HQ does not know that fix.', 404)
        exe = os.environ.get('CAFRESO_DOCTOR', '') or shutil.which('cafreso') or ''
        if not exe:
            raise cos.Problem('That fix only works on a Cafreso Linux desktop.', 409)
        if fid == 'warm':        # minutes long: start it and answer
            try:
                subprocess.Popen([exe, 'rooms', 'fix', fid], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=(os.name != 'nt'))
            except OSError:
                raise cos.Problem('That fix could not be started. Nothing was changed.', 500)
        else:
            try:
                done = subprocess.run([exe, 'rooms', 'fix', fid], capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                raise cos.Problem('That fix did not finish. Nothing else was changed.', 500)
            if done.returncode != 0:
                raise cos.Problem('That fix did not work. Nothing else was changed.', 500)
        kernel.emit('machine.checked', FIXES[fid], fix=fid, health='ok')
        return dict(look(kernel, force=True), done=FIXES[fid])

    kernel.route('GET', '/cos/machine', get)
    kernel.route('GET', '/cos/machine/busy', get_busy)
    kernel.route('POST', '/cos/machine/check', check)
    kernel.route('POST', '/cos/machine/fix', fix)
    t = threading.Thread(target=_loop, args=(kernel,), name='cos-machine', daemon=True)
    _state['thread'] = t
    t.start()


def shutdown(kernel):
    _stop.set()
    t = _state.get('thread')
    if t and t.is_alive():
        t.join(timeout=2)
