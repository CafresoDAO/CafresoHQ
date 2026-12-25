"""The first five minutes: the parts of getting started the office can do itself.

  Port      an office nobody gave a port to finds a free one, and a second
            start opens the office that is already running instead of failing.
  Folder    can a job save its work? If the usual folder is refused (a Mac's
            "access Documents" question answered No, a synced or read-only
            Documents), one press moves the work to a folder that is allowed.
  Python    jobs run `python3`; where the computer has none, the office lends
            them the Python it runs on itself.

serve.py owns the HTTP; nothing here touches a request object.
"""
import errno
import json
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request

# ai.cafreso.com looks for an office on these, and so does the desktop app
# (electron/launcher.js). Keep the three lists the same.
PORTS = tuple(range(8787, 8797))
_PORT_FILE = 'office-port.json'
_FOLDER_FILE = 'work-folder.json'
_STARTED_FILE = 'first-run.json'


def _read(path):
    try:
        doc = json.loads(pathlib.Path(path).read_text(encoding='utf-8'))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, doc):
    try:
        p = pathlib.Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + '.tmp')
        tmp.write_text(json.dumps(doc), encoding='utf-8')
        os.replace(str(tmp), str(p))
        return True
    except OSError as e:
        sys.stderr.write('[first-run] could not save %s: %s\n' % (path, type(e).__name__))
        return False


# ── Port ────────────────────────────────────────────────────────────────────
def _answers(port, host, family):
    try:                                # a computer with IPv6 off cannot even ask
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            return s.connect_ex((host, port)) == 0
    except OSError:
        return False


def port_free(port):
    """Nothing answers on this port and we may open it.

    Asking comes first: on a Mac a program holding every address (Docker's
    forwards) does not stop us opening 127.0.0.1, and then the browser's
    `localhost` reaches Docker instead of the office."""
    if _answers(port, '127.0.0.1', socket.AF_INET) or _answers(port, '::1', socket.AF_INET6):
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if os.name == 'nt':
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # a port we just left is ours to take back
        try:
            s.bind(('127.0.0.1', port))
            return True
        except OSError:
            return False


def _office_url(port):
    """The address of the office on this port, or ''."""
    trust = ssl.create_default_context()
    trust.check_hostname, trust.verify_mode = False, ssl.CERT_NONE      # loopback only, and only read
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=trust))
    for scheme in ('http', 'https'):
        try:
            with direct.open('%s://127.0.0.1:%d/health' % (scheme, port), timeout=2) as r:
                doc = json.loads(r.read(1 << 16))
            if doc.get('status') == 'ok' and 'apiVersion' in doc:
                return '%s://localhost:%d/hq.html' % (scheme, port)
        except (OSError, ValueError, AttributeError):
            continue
    return ''


def _alive(pid):
    if os.name == 'nt':
        return True                     # os.kill(pid, 0) would end it there; /health decides
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, TypeError):
        return False


def choose_port(state_dir):
    """→ (port, ''), or (port, url) when this same office is already running.

    Only an office with the same records counts as the same one: another
    checkout, or another person on this computer, gets a port of their own.
    The port used last time goes first, because the browser keeps things under
    the address."""
    last = _read(pathlib.Path(state_dir) / _PORT_FILE)
    mine = last.get('port') if isinstance(last.get('port'), int) else 0
    if mine and _alive(last.get('pid')):
        url = _office_url(mine)
        if url:
            return mine, url
    for port in ([mine] if mine in PORTS else []) + [p for p in PORTS if p != mine]:
        if port_free(port):
            return port, ''
    with socket.socket() as s:          # all ten taken: whatever the system has
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1], ''


def remember_port(state_dir, port):
    _write(pathlib.Path(state_dir) / _PORT_FILE, {'port': port, 'pid': os.getpid()})


def port_taken_line(port, err):
    # Windows says "not permitted" of a port another program holds.
    taken = getattr(err, 'errno', None) == errno.EADDRINUSE or (os.name == 'nt' and isinstance(err, PermissionError))
    if isinstance(err, PermissionError) and not taken:
        return 'This computer does not let CafresoHQ use port %d. Start it without PORT and it finds one itself.' % port
    if not taken:
        return 'The office could not open port %d, so it did not start. The computer said: %s' % (port, err)
    return ('The office did not start: port %d is in use by another program. '
            'Start it without PORT and it finds a free one itself.' % port)


# ── Folder ──────────────────────────────────────────────────────────────────
def folder_ok(folder):
    """Can a job save its work here? Leaves nothing behind."""
    p = pathlib.Path(folder)
    while not p.is_dir():
        if p.parent == p or os.path.lexists(str(p)):     # a file, or a link to nowhere, in its place
            return False
        p = p.parent
    try:
        with tempfile.TemporaryFile(dir=str(p)):
            return True
    except OSError:
        return False


def other_folder():
    return os.path.join(os.path.expanduser('~'), 'CafresoHQ')


def restore_folder(state_dir, allowed):
    """At start: the folder chosen with `use_other_folder` still goes first."""
    if _read(pathlib.Path(state_dir) / _FOLDER_FILE).get('other') is True and other_folder() not in allowed:
        allowed.insert(0, other_folder())


def use_other_folder(state_dir, allowed):
    """→ (http status, body). The folder is ours to name, never the caller's."""
    folder = other_folder()
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        pass
    if not folder_ok(folder):
        return 409, {'error': 'This computer did not allow that folder either. Check its privacy or antivirus settings.'}
    if folder not in allowed:
        allowed.insert(0, folder)
    _write(pathlib.Path(state_dir) / _FOLDER_FILE, {'other': True})
    return 200, {'ok': True}


def short_path(p):
    home = os.path.expanduser('~')
    return p[len(home) + 1:] if p.startswith(home + os.sep) else p


# ── Python ──────────────────────────────────────────────────────────────────
def _python_missing(platform, which, run):
    if platform == 'win32':
        found = which('python')
        return not found or 'WindowsApps' in found      # that one only opens the Store
    found = which('python3')
    if not found:
        return True
    if platform == 'darwin' and found == '/usr/bin/python3':
        # Without Apple's tools this is a stand-in that opens an install window
        # in the middle of a job. Ask about the tools, never run the stand-in.
        try:
            return run(['/usr/bin/xcode-select', '-p'], capture_output=True, timeout=5).returncode != 0
        except (OSError, subprocess.SubprocessError):
            return True
    return False


def lend_python(env=None, platform=sys.platform, which=None, run=subprocess.run, exe=sys.executable):
    """Put the office's own Python on PATH when the computer has none."""
    env = os.environ if env is None else env
    if getattr(sys, 'frozen', False) or not exe:
        return False
    if not _python_missing(platform, which or (lambda n: shutil.which(n, path=env.get('PATH'))), run):
        return False
    env['PATH'] = os.pathsep.join([os.path.dirname(exe)] + [p for p in env.get('PATH', '').split(os.pathsep) if p])
    return True


# ── How it is going ─────────────────────────────────────────────────────────
def status(state_dir, folder, port, jobs, local=True, desktop=False, can_move=True):
    """What the getting-started card on Home shows. `jobs` are run summaries."""
    f = pathlib.Path(state_dir) / _STARTED_FILE
    opened = _read(f).get('openedAt')
    if not isinstance(opened, (int, float)):
        opened = 0
        if not jobs:
            opened = int(time.time() * 1000)
            _write(f, {'openedAt': opened})
    done = [j['finishedAt'] for j in jobs if j.get('status') == 'done' and j.get('finishedAt')]
    ok = not local or (bool(folder) and folder_ok(folder))
    return {
        'local': local, 'desktop': desktop, 'port': port, 'moved': bool(local and port != PORTS[0]),
        'folder': {'ok': ok, 'name': short_path(folder), 'canMove': bool(can_move and folder != other_folder())},
        'tookS': max(0, int((min(done) - opened) / 1000)) if done and opened else None,
    }
