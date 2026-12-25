"""What a Home job writes down so that it can outlive the office.

A job runs on a thread of the office's server. If the office dies under it
(a crash, a power cut, a quit, an update) the thread is gone, but the folder it
was changing is not, and neither is a command it had started. So while a job is
going, workbench.py keeps this beside its log, in <state>/runs/<id>.files:

    job.json      which office has it, which programs it started, whether Stop
                  was pressed. Its file time is the job's pulse: the last moment
                  the office was known to be alive.
    talk.jsonl    the conversation with the brain, whole, so another office can
                  go on with it. The log keeps only what a person reads.
    before.*      the folder as it was (workbench.Checkpoint)

All of it goes when the job ends. The next office finds a job.json with no
"finished" line in the log, and takes the job up from there (Bench.recover).

Standard library only.
"""
import json
import os
import pathlib
import signal
import subprocess
import sys
import threading

BEAT_S = 2


# ── Programs ─────────────────────────────────────────────────────────────────
def who(pid):
    """A name for a running process that no later process can have: a pid alone
    is handed out again. '' when it is not running."""
    try:
        if sys.platform.startswith('linux'):
            with open('/proc/%d/stat' % pid, 'rb') as f:
                rest = f.read().rsplit(b')', 1)[1].split()
            if rest[0] in (b'Z', b'X'):
                return ''
            with open('/proc/sys/kernel/random/boot_id') as f:
                return '%s/%s' % (f.read().strip(), rest[19].decode())
        if os.name == 'nt':
            return _who_windows(pid)
        r = subprocess.run(['ps', '-o', 'stat=,lstart=', '-p', str(pid)], capture_output=True, text=True,
                           timeout=10, env=dict(os.environ, LC_ALL='C'))
        state, _, started = r.stdout.strip().partition(' ')
        return '' if state.startswith('Z') else started.strip()
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return ''


def _who_windows(pid):
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32')
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)          # may ask about it, nothing more
    if not h:
        return ''
    try:
        t = [ctypes.c_ulonglong() for _ in range(4)]
        ok = k.GetProcessTimes(h, *[ctypes.byref(x) for x in t])
        return str(t[0].value) if ok and not t[1].value else ''
    finally:
        k.CloseHandle(h)


def _below(pid):
    """Every process started by this one, and by those."""
    kids = {}
    try:
        if os.path.isdir('/proc/self'):
            for d in os.listdir('/proc'):
                if d.isdigit():
                    try:
                        with open('/proc/%s/stat' % d, 'rb') as f:
                            kids.setdefault(int(f.read().rsplit(b')', 1)[1].split()[1]), []).append(int(d))
                    except (OSError, IndexError):
                        pass
        else:
            r = subprocess.run(['ps', '-axo', 'pid=,ppid='], capture_output=True, text=True, timeout=10)
            for line in r.stdout.splitlines():
                a, b = line.split()
                kids.setdefault(int(b), []).append(int(a))
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    out, todo = [], [pid]
    while todo:
        more = [k for k in kids.get(todo.pop(), []) if k not in out]
        out += more
        todo += more
    return out


def end(proc):
    """End a program a dead office left running, and what it started. Only if it
    is still that program: its pid may be somebody else's by now."""
    pid = proc.get('pid')
    if not isinstance(pid, int) or pid <= 1 or not proc.get('who') or who(pid) != proc['who']:
        return False
    if os.name == 'nt':
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)], capture_output=True)
        return True
    family = _below(pid)
    try:
        if proc.get('group') and os.getpgid(pid) == pid:
            os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
    for p in [pid] + family:
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass
    return True


# ── The record ───────────────────────────────────────────────────────────────
def save_json(path, doc):
    """All of the new file or all of the old one, even through a power cut."""
    tmp = str(path) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, str(path))


def lines_of(path):
    """The entries of a file written one JSON line at a time. A line cut short
    by a crash is not one."""
    out = []
    try:
        with open(str(path), 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except FileNotFoundError:
        pass
    return out


def record_path(runs_root, rid):
    return os.path.join(str(runs_root), rid + '.files', 'job.json')


class Record(object):
    """One job's notes to the next office."""

    def __init__(self, keep_dir):
        self.dir = pathlib.Path(keep_dir)
        self.path, self._talk = self.dir / 'job.json', self.dir / 'talk.jsonl'
        self._lock = threading.Lock()
        self.doc = {'office': {}, 'procs': [], 'resumes': 0, 'stopped': False}

    def load(self):
        """What the last office wrote. False when it cannot be read."""
        try:
            with open(str(self.path), 'r', encoding='utf-8') as f:
                doc = json.load(f)
        except (OSError, ValueError):
            return False
        if not isinstance(doc, dict):
            return False
        self.doc.update(doc)
        return True

    def take(self, resuming=False):
        """This office has the job now."""
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self._lock:
            self.doc.update(office={'pid': os.getpid(), 'who': who(os.getpid())}, procs=[])
            self.doc['resumes'] += bool(resuming)
            save_json(self.path, self.doc)

    def held_by_another(self):
        """Another office, still running, has this job: hands off."""
        o = self.doc.get('office') or {}
        return bool(o.get('who')) and o.get('pid') != os.getpid() and who(o['pid']) == o['who']

    # the pulse
    def beat(self):
        try:
            os.utime(str(self.path))
        except OSError:
            pass

    def last_beat(self):
        try:
            return os.stat(str(self.path)).st_mtime
        except OSError:
            return 0.0

    # what is running, and what was asked
    def _set(self, **kw):
        with self._lock:
            self.doc.update(kw)
            if self.path.exists():           # not after the job has ended
                save_json(self.path, self.doc)

    def started(self, pid, group=False, acts=True):
        """`acts` is False for an agent that can change nothing without the office."""
        self._set(procs=self.doc['procs'] + [{'pid': pid, 'who': who(pid), 'group': group, 'acts': acts}])

    def ended(self, pid):
        self._set(procs=[p for p in self.doc['procs'] if p['pid'] != pid])

    def scratch(self, path):
        """The empty folder its agent starts in, to be removed if the office cannot."""
        self._set(scratch=path)

    def stopped(self):
        self._set(stopped=True)

    # the conversation
    def say(self, **entry):
        with open(str(self._talk), 'a', encoding='utf-8') as f:
            f.write('\n' + json.dumps(entry))        # never glued to a line cut short

    def talk(self):
        return lines_of(self._talk)

    def clear(self):
        """The job has ended: only what Undo needs stays."""
        with self._lock:
            for p in (self._talk, self.dir / 'before.pack', self.dir / 'before.jsonl', self.path):
                try:
                    p.unlink()
                except OSError:
                    pass
        try:
            self.dir.rmdir()                          # nothing changed, nothing to keep
        except OSError:
            pass

