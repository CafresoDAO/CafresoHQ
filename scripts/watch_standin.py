"""What the Watch tests stand on: a real desktop, a real coworker-shaped
process, and a small office around the real kernel.

    Desk     Xvfb with two xterms in it. One runs `cat`, so whatever is typed
             into the desktop lands in a file the test can read. The other is
             the "coworker": it counts, on screen and into a file, in its own
             process group, so pausing the room really stops it.
             The desktop is reachable as VNC (cos/watch_xvfb.py) and, when the
             Obsidian Screen binary can be found or built, as Obsidian Screen.
    Rooms    stands in for the rooms piece (worker 4's), with the calls
             CONTRACTS.md promises: get, all, screen, pause, resume, run.
    Office   an HTTP server that hands /cos/ to the kernel exactly as serve.py
             does, and serves the built desktop, so Chromium can open it.

Not a test itself. Linux only.
"""
import http.server
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                                  # noqa: E402
from cos import watch_screen, watch_xvfb    # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def can_run():
    return sys.platform.startswith('linux') and all(shutil.which(x) for x in ('Xvfb', 'xterm'))


def obsidian_screen_binary(tmp):
    """The Obsidian Screen server: $OBSIDIAN_SCREEN_BIN, or built from a
    checkout of obsidian-computer beside this one. None when neither is there."""
    given = os.environ.get('OBSIDIAN_SCREEN_BIN')
    if given and os.access(given, os.X_OK):
        return given
    if not shutil.which('go'):
        return None
    up = os.path.dirname(ROOT)
    for repo in (os.environ.get('OBSIDIAN_COMPUTER', ''), os.path.join(up, 'oc-watch'), os.path.join(up, 'obsidian-computer')):
        src = os.path.join(repo, 'infra', 'remote-desktop', 'vm', 'obsidian-screen', 'server')
        if repo and os.path.isfile(os.path.join(src, 'watch.go')):
            out = os.path.join(tmp, 'obsidian-screen')
            done = subprocess.run(['go', 'build', '-o', out, '.'], cwd=src, env=dict(os.environ, CGO_ENABLED='0'),
                                  capture_output=True, timeout=300)
            return out if done.returncode == 0 else None
    return None


class Desk(object):
    def __init__(self, tmp, size='800x500', obsidian=True):
        self.tmp = tmp
        self.procs = []
        self.typed = os.path.join(tmp, 'typed.txt')
        self.ticks = os.path.join(tmp, 'ticks.txt')
        open(self.typed, 'w').close()
        open(self.ticks, 'w').close()
        fb = os.path.join(tmp, 'fb')
        os.makedirs(fb)
        for n in range(80, 140):
            if not os.path.exists('/tmp/.X11-unix/X%d' % n) and not os.path.exists('/tmp/.X%d-lock' % n):
                break
        self.display = ':%d' % n
        self._start(['Xvfb', self.display, '-screen', '0', size + 'x24', '-fbdir', fb, '-nolisten', 'tcp'])
        for _ in range(100):
            if os.path.exists('/tmp/.X11-unix/X%d' % n) and os.path.exists(os.path.join(fb, 'Xvfb_screen0')):
                break
            time.sleep(0.05)
        env = dict(os.environ, DISPLAY=self.display)
        # Where the person's typing lands.
        self._start(['xterm', '-geometry', '60x10+8+8', '-e', 'sh', '-c', 'cat >> "%s"' % self.typed], env=env)
        # The coworker: its own process group, so the room can be paused.
        self.coworker = self._start(
            ['xterm', '-geometry', '60x10+8+220', '-e', 'sh', '-c',
             'i=0; while :; do i=$((i+1)); echo "working $i"; echo $i >> "%s"; sleep 0.1; done' % self.ticks],
            env=env)
        time.sleep(0.8)
        self.vnc_port = free_port()
        self.stop = threading.Event()
        ready = threading.Event()
        threading.Thread(target=watch_xvfb.serve, args=(self.display, fb, self.vnc_port),
                         kwargs={'stop': self.stop, 'ready': ready}, daemon=True).start()
        if not ready.wait(15):
            raise RuntimeError('the VNC stand-in did not start')
        # A VNC server nobody here wrote, when the machine has one: the office must read the real thing too.
        self.real_vnc_port = 0
        if shutil.which('x0vncserver'):
            port = free_port()
            self._start(['x0vncserver', '-display', self.display, '-rfbport', str(port), '-SecurityTypes', 'None', '-localhost'])
            for _ in range(60):
                try:
                    socket.create_connection(('127.0.0.1', port), timeout=0.5).close()
                    self.real_vnc_port = port
                    break
                except OSError:
                    time.sleep(0.1)
        self.obsidian_port = 0
        self.password, self.watch_password = 'main-' + os.urandom(4).hex(), 'look-' + os.urandom(4).hex()
        binary = obsidian_screen_binary(tmp) if obsidian else None
        if binary:
            self.obsidian_port = free_port()
            self._start([binary, '-display', self.display, '-listen', '127.0.0.1:%d' % self.obsidian_port,
                         '-client', os.path.join(tmp, 'none')],
                        env=dict(env, SCREEN_PASSWORD=self.password, SCREEN_WATCH_PASSWORD=self.watch_password))
            for _ in range(100):
                try:
                    if urllib.request.urlopen('http://127.0.0.1:%d/healthz' % self.obsidian_port, timeout=1).status == 200:
                        break
                except OSError:
                    time.sleep(0.1)

    def _start(self, argv, **kw):
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        self.procs.append(p)
        return p

    def typed_text(self):
        with open(self.typed) as f:
            return f.read()

    def tick_count(self):
        with open(self.ticks) as f:
            return len(f.read().split())

    def is_working(self, over=0.6):
        a = self.tick_count()
        time.sleep(over)
        return self.tick_count() > a

    def _coworker_processes(self):
        """The coworker's xterm and everything under it (its shell starts a session of its own)."""
        kids = {}
        for name in os.listdir('/proc'):
            if name.isdigit():
                try:
                    with open('/proc/%s/stat' % name) as f:
                        kids.setdefault(int(f.read().rsplit(')', 1)[1].split()[1]), []).append(int(name))
                except (OSError, ValueError, IndexError):
                    pass
        out, todo = [], [self.coworker.pid]
        while todo:
            pid = todo.pop()
            out.append(pid)
            todo += kids.get(pid, [])
        return out

    def _signal(self, sig):
        for pid in self._coworker_processes():
            try:
                os.kill(pid, sig)
            except OSError:
                pass

    def pause(self):
        self._signal(signal.SIGSTOP)

    def resume(self):
        self._signal(signal.SIGCONT)

    def close(self):
        self.stop.set()
        self._signal(signal.SIGCONT)
        for pid in reversed(self._coworker_processes()):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        for p in reversed(self.procs):          # only what this desk started
            try:
                p.terminate()
            except OSError:
                pass
        for p in self.procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


class Rooms(object):
    """The rooms piece, as far as Watch needs it."""

    def __init__(self):
        self.rooms = {}
        self.desks = {}
        self.kinds = {}
        self.paused = set()
        self.ran = []
        self.asked = []             # rooms whose screen was asked for (asking starts one)
        self.broken = False

    def add(self, rid, coworker, name, desk=None, kind='vnc', state='working', job='', project='Website'):
        self.rooms[rid] = {'id': rid, 'name': name, 'job': job, 'coworker': coworker, 'state': state, 'kind': 'folder',
                           'project': project, 'made': time.time(), 'size': 0, 'restore_points': [],
                           'changes': {'files': 0, 'added': 0, 'removed': 0}, 'screen': bool(desk)}
        if desk:
            self.desks[rid], self.kinds[rid] = desk, kind

    def get(self, kernel, rid):
        r = self.rooms.get(rid)
        return dict(r) if r else None

    def all(self, kernel):
        return [dict(r) for r in self.rooms.values()]

    def screen(self, kernel, rid):
        self.asked.append(rid)
        d = self.desks.get(rid)
        if not d:
            return {'kind': 'none'} if rid in self.rooms else None
        if self.kinds[rid] == 'obsidian':
            return {'kind': 'obsidian', 'host': '127.0.0.1', 'port': d.obsidian_port, 'password': d.password,
                    'watch_password': d.watch_password}
        return {'kind': 'vnc', 'host': '127.0.0.1', 'port': d.real_vnc_port if self.kinds[rid] == 'real-vnc' else d.vnc_port}

    def pause(self, kernel, rid):
        if self.broken:
            raise RuntimeError('cannot freeze')
        if rid in self.desks:
            self.desks[rid].pause()
        self.paused.add(rid)

    def resume(self, kernel, rid):
        if rid in self.desks:
            self.desks[rid].resume()
        self.paused.discard(rid)

    def run(self, kernel, rid, command, timeout=600, stop=None, root=False):
        self.ran.append((rid, command))
        p = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=timeout)
        return {'code': p.returncode, 'out': p.stdout + p.stderr}


class Office(object):
    """The kernel behind a real HTTP server, with the built desktop."""

    def __init__(self, state_dir, rooms=None, pieces=('doors', 'watch')):
        self.kernel = k = cos.Kernel(state_dir, cos.Office()).load(pieces)
        if rooms is not None:
            k.pieces['rooms'] = rooms
        files = {'/cos.html': ('cos.html', 'text/html; charset=utf-8'), '/os': ('cos.html', 'text/html; charset=utf-8'),
                 '/cos-shell.js': ('dist-ui/cos-shell.js', 'text/javascript'), '/cos-shell.css': ('dist-ui/cos-shell.css', 'text/css')}

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'           # as serve.py

            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split('?')[0]
                if path.startswith('/cos/'):
                    return k.handle(self, 'GET')
                if path in files:
                    name, ctype = files[path]
                    with open(os.path.join(ROOT, name), 'rb') as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header('content-type', ctype)
                    self.send_header('content-length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                self.send_error(404)
                return None

            def do_POST(self):
                return k.handle(self, 'POST')

            def do_DELETE(self):
                return k.handle(self, 'DELETE')

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

        self.server = Server(('127.0.0.1', 0), Handler)
        self.port = self.server.server_address[1]
        self.url = 'http://127.0.0.1:%d' % self.port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def call(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers=dict({'content-type': 'application/json'}, **(headers or {})))
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def screen(self, room, viewer, headers=None):
        """Open a room's screen as a page would."""
        return Page(watch_screen.dial('127.0.0.1', self.port, '/cos/watch/%s/screen?viewer=%s' % (room, viewer), headers))

    def events(self, kind):
        return self.kernel.bus.recent(kinds=kind)

    def close(self):
        self.kernel.shutdown()
        self.server.shutdown()
        self.server.server_close()


class Page(object):
    """A page's end of the screen socket: it draws nothing, but it answers
    every frame the way the real page does, and remembers what it was sent."""

    def __init__(self, ws):
        self.ws = ws
        self.hello = None
        self.tiles = 0
        self.frames = 0
        self.bye = None
        self.png = b''
        self.said = []
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            op, data = self.ws.recv()
            if op is None:
                self.closed.set()
                return
            if op == 1:
                m = json.loads(data.decode())
                self.said.append(m)
                if m.get('t') == 'hello':
                    self.hello = m
                if m.get('t') == 'bye':
                    self.bye = m.get('reason')
            elif data[:1] == b'\x01':
                self.tiles += 1
                if data[9] == 2:
                    self.png = data[10:]
            elif data[:1] == b'\x03':
                self.frames += 1
                self.send(t='ack', seq=int.from_bytes(data[1:5], 'big'))

    def send(self, **msg):
        return self.ws.send(json.dumps(msg))

    def wait_frames(self, n=1, secs=10):
        end = time.time() + secs
        while self.frames < n and time.time() < end:
            time.sleep(0.05)
        return self.frames >= n

    def type(self, text):
        """Everything a keyboard and a mouse can send, the way a page sends it."""
        self.send(t='move', x=120, y=60)
        self.send(t='btn', b=1, down=True)
        self.send(t='btn', b=1, down=False)
        for ch in text:
            sym = watch_screen.keysym_of(ch)
            self.send(t='key', sym=sym, down=True)
            self.send(t='key', sym=sym, down=False)

    def close(self):
        self.ws.close()
