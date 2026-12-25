"""CafresoHQ OS: the kernel the new HQ is built on (docs/os/CONTRACTS.md).

The OS is a set of pieces. Each piece is one module in this package with a
`mount(kernel)` function. A piece adds its routes under /cos/<piece>/..., tells
the rest of the office what happened through the event bus, and asks the
person through the doors. Pieces never import serve.py. Everything they may
use from the office comes in on `kernel.office`.

A piece that fails to load is left out and named in GET /cos/about. The
office itself always starts.
"""
import importlib
import json
import os
import pathlib
import re
import threading
import traceback
import urllib.parse

from . import bus as _bus

VERSION = '2.0.0-preview'

# Load order matters only where one piece calls another at mount time. `doors`
# comes first because every other piece may ask through it.
PIECES = ('doors', 'trust', 'machine', 'brains', 'rooms', 'runtime', 'watch', 'kit', 'chain', 'build')


class Office(object):
    """What the office lends to the OS. serve.py fills this in; tests pass
    their own. A handle that is missing is None, and a piece must cope."""

    def __init__(self, **handles):
        self.bench = None           # workbench.Bench: jobs
        self.crew = None            # crew.Crew: queue, repeating jobs, limits
        self.runs = None            # runs module: saved job records
        self.drivers = None         # drivers module: the AIs
        self.new_approval = None    # fn(payload) -> entry with ['event'], ['decision'], ['reason']
        self.drop_approval = None   # fn(approval_id)
        self.tell = None            # fn(kind, name, run_id=''): phone and desktop alerts
        self.allowed_dirs = None    # fn() -> [folders the person opened to the office]
        self.within_allowed = None  # fn(path) -> bool
        self.os_tools = None        # fn() -> os_tools.OsTools or None
        self.port = None            # fn() -> the office's own port
        self.scheme = lambda: 'http'    # or https, when the office signs its own certificate
        self.root = ''              # folder serve.py lives in
        for k, v in handles.items():
            setattr(self, k, v)


class Req(object):
    def __init__(self, method, path, query, body, params, handler=None):
        self.method = method
        self.path = path
        self.query = query          # {name: first value}
        self.body = body            # parsed JSON object, {} when none
        self.params = params        # {name: value} from <name> in the route
        self.handler = handler      # the http handler, for headers. Avoid.


class Stream(object):
    """Answer a GET with server-sent events. `events` yields dicts; a None is
    sent as a keep-alive comment."""

    def __init__(self, events):
        self.events = events


class Raw(object):
    def __init__(self, status, ctype, data, headers=None):
        self.status, self.ctype, self.data, self.headers = status, ctype, data, headers or {}


# A route that answered on the connection itself (a WebSocket, a long download)
# returns this, and the kernel sends nothing more. Use req.handler for that.
HANDLED = object()


class Problem(Exception):
    """A refusal the person can read. `raise Problem('That room has gone.', 404)`"""

    def __init__(self, sentence, status=400):
        Exception.__init__(self, sentence)
        self.status = status


def _compile(pattern):
    names = re.findall(r'<([a-z_]+)(?::path)?>', pattern)
    rx = re.escape(pattern)
    rx = re.sub(r'<([a-z_]+):path>', lambda m: '(?P<%s>.+)' % m.group(1), rx.replace('\\<', '<').replace('\\>', '>').replace('\\:', ':'))
    rx = re.sub(r'<([a-z_]+)>', lambda m: '(?P<%s>[^/]+)' % m.group(1), rx)
    return re.compile('^' + rx + '$'), names


class Kernel(object):
    def __init__(self, state_dir, office=None):
        self.state = pathlib.Path(state_dir) / 'cos'
        self.state.mkdir(parents=True, exist_ok=True)
        self.office = office or Office()
        self.bus = _bus.Bus(self.state)
        self.routes = []
        self.pieces = {}
        self.problems = {}
        self.lock = threading.RLock()
        self.route('GET', '/cos/about', self._about)
        self.route('GET', '/cos/front', lambda req: {'front': self.front()})
        self.route('POST', '/cos/front', self._front_set)
        self.route('GET', '/cos/events', self._events)
        self.route('GET', '/cos/events/recent', self._recent)

    # -- for pieces ---------------------------------------------------------
    def route(self, method, pattern, fn):
        if not pattern.startswith('/cos/'):
            raise ValueError('OS routes live under /cos/')
        rx, _ = _compile(pattern)
        self.routes.append((method, rx, fn, pattern))

    def piece(self, name):
        """Another piece, or None when it did not load. Always check."""
        return self.pieces.get(name)

    def folder(self, name):
        """A piece's own state folder."""
        d = self.state / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def emit(self, kind, text='', **fields):
        return self.bus.emit(kind, text, **fields)

    # -- start-up -----------------------------------------------------------
    def load(self, names=PIECES):
        for name in names:
            try:
                mod = importlib.import_module('cos.' + name)
            except ImportError as e:
                if getattr(e, 'name', '') == 'cos.' + name:
                    continue                    # not built yet: simply absent
                self.problems[name] = 'could not load: %s' % e
                traceback.print_exc()
                continue
            except Exception as e:
                self.problems[name] = 'could not load: %s' % e
                traceback.print_exc()
                continue
            try:
                if hasattr(mod, 'mount'):
                    mod.mount(self)
                self.pieces[name] = mod
            except Exception as e:
                self.problems[name] = 'could not start: %s' % e
                traceback.print_exc()
        return self

    def shutdown(self):
        for name, mod in list(self.pieces.items()):
            try:
                if hasattr(mod, 'shutdown'):
                    mod.shutdown(self)
            except Exception:
                traceback.print_exc()

    # -- the office's HTTP handler calls this --------------------------------
    def handle(self, handler, method):
        url = urllib.parse.urlparse(handler.path)
        path = url.path.rstrip('/') or '/'
        query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        body = {}
        if method in ('POST', 'PUT', 'DELETE'):
            try:
                n = int(handler.headers.get('content-length', 0) or 0)
                body = json.loads(handler.rfile.read(n).decode('utf-8')) if n else {}
            except ValueError:
                return _send(handler, 400, {'ok': False, 'error': 'That request could not be read.'})
            if not isinstance(body, dict):
                return _send(handler, 400, {'ok': False, 'error': 'That request could not be read.'})
        status, answer = self.call(method, path, query, body, handler)
        if answer is HANDLED:
            return None
        if isinstance(answer, Stream):
            return _send_stream(handler, answer)
        if isinstance(answer, Raw):
            return _send_raw(handler, answer)
        return _send(handler, status, answer)

    def call(self, method, path, query=None, body=None, handler=None):
        """Run a route without HTTP. Tests and other pieces use this."""
        seen = False
        for m, rx, fn, _ in self.routes:
            hit = rx.match(path)
            if not hit:
                continue
            seen = True
            if m != method:
                continue
            try:
                out = fn(Req(method, path, query or {}, body or {}, hit.groupdict(), handler))
            except Problem as e:
                return e.status, {'ok': False, 'error': str(e)}
            except Exception:
                traceback.print_exc()
                return 500, {'ok': False, 'error': 'Something went wrong in the office. Nothing was changed.'}
            if out is HANDLED or isinstance(out, (Stream, Raw)):
                return 200, out
            if isinstance(out, tuple):
                status, out = out
            else:
                status = 200
            out = dict(out or {})
            out.setdefault('ok', status < 400)
            return status, out
        return (405 if seen else 404), {'ok': False, 'error': 'not found'}

    # -- which screen opens first --------------------------------------------
    def front(self):
        """'desktop', or 'office' when the person chose to open the old office first."""
        try:
            return 'office' if json.loads((self.state / 'front.json').read_text('utf-8')).get('front') == 'office' else 'desktop'
        except (OSError, ValueError, AttributeError):
            return 'desktop'

    # -- the kernel's own routes ----------------------------------------------
    def _front_set(self, req):
        want = (req.body or {}).get('front')
        if want not in ('desktop', 'office'):
            raise Problem('Choose the new desktop or the old office.')
        tmp = self.state / 'front.json.new'
        tmp.write_text(json.dumps({'front': want}), 'utf-8')
        os.replace(str(tmp), str(self.state / 'front.json'))
        return {'front': want}

    def _about(self, req):
        return {'version': VERSION,
                'pieces': sorted(self.pieces),
                'problems': self.problems}

    def _recent(self, req):
        return {'events': self.bus.recent(after=req.query.get('after', ''),
                                          kinds=req.query.get('kinds', ''),
                                          limit=int(req.query.get('limit', 200) or 200))}

    def _events(self, req):
        return Stream(self.bus.follow(after=req.query.get('after', '')))


def _send(handler, status, payload):
    data = json.dumps(payload).encode('utf-8')
    handler.send_response(status)
    handler.send_header('content-type', 'application/json; charset=utf-8')
    handler.send_header('content-length', str(len(data)))
    handler.send_header('cache-control', 'no-store')
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _send_raw(handler, raw):
    handler.send_response(raw.status)
    handler.send_header('content-type', raw.ctype)
    handler.send_header('content-length', str(len(raw.data)))
    handler.send_header('cache-control', 'no-store')
    for k, v in raw.headers.items():
        handler.send_header(k, v)
    handler.end_headers()
    try:
        handler.wfile.write(raw.data)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _send_stream(handler, stream):
    handler.send_response(200)
    handler.send_header('content-type', 'text/event-stream; charset=utf-8')
    handler.send_header('cache-control', 'no-store')
    handler.send_header('x-accel-buffering', 'no')
    handler.end_headers()
    try:
        for ev in stream.events:
            if ev is None:
                handler.wfile.write(b': still here\n\n')
            else:
                handler.wfile.write(('id: %s\ndata: %s\n\n' % (ev.get('id', ''), json.dumps(ev))).encode('utf-8'))
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        close = getattr(stream.events, 'close', None)
        if close:
            close()
