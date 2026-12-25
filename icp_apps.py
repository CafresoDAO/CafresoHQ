"""Apps for the Internet Computer: a folder, a job that builds it, and a yes
before anything goes online.

An app is a project folder with a fixed layout, so any AI can work on it:

    web/                     the finished pages; index.html is the front page
    backend/                 optional: a small program in Motoko, built to
    backend/.mops/.build/backend.wasm

It starts from pages someone hands in, from a sentence, or both. An app sent
from Obsidian.Computer (desk.py) is one page, index.html, in the folder itself;
it is taken in as it is. Going online uses `icp`, the Internet Computer's own command
line tool, signed in by the person in their own terminal. The office never
makes, reads, or asks for a key; without a signed-in tool it says so and stops.

What makes a yes worth something:

  · the office copies the app to its own folder BEFORE it asks, and puts that
    copy online, so what runs is what was shown;
  · `icp` runs there with --untrusted, against a project file the office wrote:
    no build step or script from the app's folder ever runs next to the
    person's identity;
  · which canister an app lives in is the office's record, not a file in the
    app's folder, so an app cannot point itself at another of the person's
    canisters and replace it;
  · new cycles are capped, and the balance is read before asking;
  · it never reinstalls, and a backend change that would break its callers is
    refused by `icp` itself.

A web page can start a deploy but cannot answer it. That happens in the office.
serve.py owns the HTTP. Standard library only.
"""
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid

from drivers.base import secret_names
from workbench import Refused, _SECRET_FILE

MAX_FILES, MAX_BYTES, MAX_WASM = 2000, 100 << 20, 30 << 20
MAX_IN_FILES, MAX_IN_BYTES = 300, 8 << 20
CYCLES_EACH = 2_000_000_000_000
APPROVAL_WAIT_S = 30 * 60
DEPLOY_S = 15 * 60
WASM = 'backend/.mops/.build/backend.wasm'

# The certified web host and the uploader made for it. They only work as a
# matched pair, so change both together, from the static-site recipe in
# github.com/dfinity/icp-cli-recipes.
_PARTS = 'https://github.com/dfinity/certified-assets/releases/download/v1.1.0/'
PARTS = {
    'host.wasm.gz': (_PARTS + 'canister-release.wasm.gz',
                     '922fd3ac8b98584912af8f50898aad8cad395674edbf6d2ac6ea3ebab703eed6'),
    'upload.wasm': (_PARTS + 'plugin-release.wasm',
                    '8535a16887c7bf40109e416325e87f472d5fc3ee8469ccf4180022b79eea8512'),
}

README = '''# %(name)s

An app for the Internet Computer, made in CafresoHQ.

- `web/` holds the finished pages. `web/index.html` is the front page. Everything in it goes online as it is, so if you use a build tool, have it write its output there. Links between files should be relative.
- `backend/` is optional: a program that keeps data on the Internet Computer, in Motoko. To add one, create the three files below. Build it with `cd backend && npx -y ic-mops build backend`, and again after every change. Data in a `var` survives updates; do not rename or change the type of one that is already online.
- Do not deploy from a command. The office puts the app online, after the person says yes.

backend/mops.toml:

    [toolchain]
    moc = "1.14.0"

    [moc]
    args = ["--default-persistent-actors"]

    [canisters.backend]
    main = "src/main.mo"
    candid = "backend.did"

backend/src/main.mo:

    actor {
      var visits : Nat = 0;
      public func visit() : async Nat { visits += 1; visits };
    };

backend/backend.did (must match main.mo):

    service : { visit : () -> (nat) }

Once online, pages find the backend in the `ic_env` cookie, a URL-encoded list with `PUBLIC_CANISTER_ID:backend=<id>` and `ic_root_key=<hex>`. The `@icp-sdk/core` package reads it with `getCanisterEnv` from `@icp-sdk/core/agent/canister-env`.
'''

JOB = '''This folder is an app for the Internet Computer. README.md says how it is laid out; read it first. The app must work when its pages are opened, on a phone as well as a computer.

The job: %s'''

# An app from Obsidian.Computer is written for `window.obsidian`, which the
# desktop gives it (src/box/index.html there). At its own address it gets this:
# what can work without the desktop does, and the rest says why not. Same
# promises, same error name, same page theme. Nothing here sends anything.
STAND_IN = '''<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><script>
(function () {
  'use strict';
  if (window.obsidian) return;
  var P = 'obsidian.store.';
  var fail = function (m) { var e = new Error(m); e.name = 'ObsidianError'; return e; };
  var only = function (what) { return function () { return Promise.reject(fail(what + ' works only when this app is open in Obsidian.Computer.')); }; };
  var keep = function (f) { return function (k, v) { return new Promise(function (yes) {
    try { yes(f(String(k), v)); } catch (e) { throw e.name === 'ObsidianError' ? e : fail('This browser is not letting the app keep anything.'); }
  }); }; };
  var names = function () { return Object.keys(localStorage).filter(function (k) { return k.indexOf(P) === 0; }); };
  var dark = window.matchMedia('(prefers-color-scheme: dark)');
  var ACCENT = '#c8963e';
  var paint = function () { document.documentElement.setAttribute('data-theme', dark.matches ? 'dark' : 'light'); };
  dark.addEventListener('change', function () { paint(); window.dispatchEvent(new CustomEvent('obsidian-theme', { detail: { dark: dark.matches, accent: ACCENT } })); });
  paint();
  var api = {
    store: Object.freeze({
      get: keep(function (k) { var t = localStorage.getItem(P + k); return t === null ? null : JSON.parse(t); }),
      set: keep(function (k, v) {
        var text = JSON.stringify(v === undefined ? null : v), size = text.length;
        names().forEach(function (n) { if (n !== P + k) size += localStorage.getItem(n).length; });
        if (size > 200 * 1024) throw fail('The app has used its space. It can keep about 200 KB.');
        localStorage.setItem(P + k, text); return null;
      }),
      remove: keep(function (k) { localStorage.removeItem(P + k); return null; }),
      keys: keep(function () { return names().map(function (n) { return n.slice(P.length); }); })
    }),
    ai: Object.freeze({ ask: only('The AI') }),
    chain: Object.freeze({ query: only('Reading the blockchain'), balance: only('Reading a balance'), price: only('Reading a price'), describe: only('Looking at a canister') }),
    account: only('Your account'),
    pay: only('Paying'),
    notify: function (text) { return new Promise(function (yes) {
      var n = document.createElement('div');
      n.setAttribute('role', 'status');
      n.textContent = String(text).slice(0, 300);
      n.style.cssText = 'position:fixed;right:16px;bottom:16px;max-width:min(320px,calc(100vw - 32px));padding:12px 16px;border-radius:12px;background:#222;color:#fff;font:15px/1.4 system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.3);z-index:2147483647;overflow-wrap:anywhere';
      document.body.appendChild(n);
      setTimeout(function () { n.remove(); }, 6000);
      yes(null);
    }); },
    theme: Object.freeze({ get dark() { return dark.matches; }, get accent() { return ACCENT; } })
  };
  Object.defineProperty(window, 'obsidian', { value: Object.freeze(api) });
})();
</script>'''
_DESK_ONLY = {'ai': 'the AI', 'chain': 'reading the blockchain', 'account': 'your account', 'pay': 'paying'}
_DOCTYPE = re.compile(rb'(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*)*<!doctype[^>]*>', re.I | re.S)


def standalone(page):
    """A desktop app's page, ready for an address of its own."""
    m = _DOCTYPE.match(page)
    head, rest = (page[:m.end()], page[m.end():]) if m else (b'<!doctype html>', page.removeprefix(b'\xef\xbb\xbf'))
    return head + STAND_IN.encode() + rest


TOOL = {'type': 'function', 'function': {
    'name': 'put_online',
    'description': 'Put this app online on the Internet Computer, or update it there. Use it once the app is '
                   'finished and checked. The person is shown what will go online and what it can cost, and '
                   'decides. Returns the public link.',
    'parameters': {'type': 'object', 'properties': {}, 'required': []}}}


def _trillions(n):
    return ('%.2f' % (n / 1e12)).rstrip('0').rstrip('.') + ' trillion'


def _size(n):
    return '%.1f MB' % (n / 1e6) if n >= 1e6 else '%d KB' % max(1, round(n / 1000))


def _clean_path(raw):
    """A file name from outside, as a path inside web/."""
    rel = str(raw or '').strip()
    parts = rel.split('/')
    if not rel or len(rel) > 300 or '\\' in rel or ':' in rel or any(ord(c) < 32 for c in rel) \
            or any(p in ('', '.', '..') or p.startswith('.') or p != p.strip() for p in parts):
        raise Refused('%s is not a file name an app can have.' % (rel[:80] or 'An empty name'))
    if _SECRET_FILE.search(rel):
        raise Refused('%s looks like it holds passwords or keys, so it was not taken in.' % rel)
    return parts


class IcpApps(object):
    """
    state_dir      the office's own records, closed to coworkers
    home()         where new apps get their folder
    allowed(path)  whether the office may work there
    start_job(req) workbench.Bench.start
    job_status(id) 'running', 'done', … or ''
    busy(folder)   whether a job is changing that folder now
    new_approval, drop_approval   as in workbench.Bench
    touch()        the office is busy
    """

    def __init__(self, state_dir, home, allowed, start_job, job_status, busy, new_approval, drop_approval,
                 touch=lambda: None, environ=os.environ):
        self.dir = pathlib.Path(state_dir) / 'icp-apps'
        self.home, self.allowed, self.start_job, self.job_status = home, allowed, start_job, job_status
        self.busy, self.new_approval, self.drop_approval, self.touch = busy, new_approval, drop_approval, touch
        self.environ = environ
        self._lock = threading.RLock()
        self._going = {}            # app id -> {'state', 'stop'}
        self._parts_lock = threading.Lock()
        # A test network, for trying this without spending anything.
        self.net_url = environ.get('CAFRESOHQ_ICP_NETWORK_URL', '').strip()
        self.net_key = environ.get('CAFRESOHQ_ICP_ROOT_KEY', '').strip()
        self.net = 'local' if self.net_url else 'ic'

    # ── records ─────────────────────────────────────────────────────────────
    def _all(self):
        try:
            doc = json.loads((self.dir / 'apps.json').read_text('utf-8'))
            return doc if isinstance(doc, dict) else {}
        except FileNotFoundError:
            return {}

    def _update(self, aid, **fields):
        with self._lock:
            apps = self._all()
            apps.setdefault(aid, {'id': aid}).update(fields)
            self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.dir / 'apps.json.new'
            tmp.write_text(json.dumps(apps, indent=1), 'utf-8')
            os.replace(str(tmp), str(self.dir / 'apps.json'))
            return apps[aid]

    def _app(self, aid):
        app = self._all().get(str(aid))
        if not app:
            raise KeyError(aid)
        return app

    def _view(self, app):
        """What the screens, here and in Obsidian.Computer, are told."""
        going = self._going.get(app['id'])
        live = (app.get('live') or {}).get(self._net_id())
        job = self.job_status(app['jobId']) if app.get('jobId') else ''
        state = going['state'] if going else 'building' if job == 'running' else \
            'failed' if app.get('error') else 'live' if live else 'draft'
        return {'id': app['id'], 'name': app['name'], 'folder': app['folder'], 'state': state,
                'error': '' if going else app.get('error') or '', 'url': (live or {}).get('url') or '',
                'liveAt': (live or {}).get('at') or 0, 'canisters': self._ids(app), 'network': self.net,
                'jobId': app.get('jobId') or '', 'job': job, 'created': app.get('created') or 0}

    # Held across both reads: a deploy ends by writing how it went and leaving
    # _going in one step, and a look must not fall between the two.
    def get(self, aid):
        with self._lock:
            return self._view(self._app(aid))

    def list(self):
        with self._lock:
            return sorted((self._view(a) for a in self._all().values()), key=lambda a: -a['created'])

    def of_folder(self, folder):
        for a in self._all().values():
            if a['folder'] == str(folder):
                return a
        return None

    # ── making one ──────────────────────────────────────────────────────────
    def make(self, req):
        """{name, files?, prompt?, driver?, model?, access?} → (code, body).
        files is {path: text} or {path: {"base64": …}}, and lands in web/."""
        name = ' '.join(str(req.get('name') or '').split())[:60]
        if not name or not name.isprintable():
            return 400, {'error': 'Give the app a name.'}
        files, prompt = req.get('files') or {}, str(req.get('prompt') or '').strip()
        try:
            ready = self._taken_in(files)
        except Refused as e:
            return 400, {'error': str(e)}
        if not ready and not prompt:
            return 400, {'error': 'Send the app\'s files, or say what to build.'}
        if prompt and not req.get('driver'):
            return 400, {'error': 'Pick an AI for this job.'}
        base = self.home()
        if not base or not self.allowed(base):
            return 400, {'error': 'This office has no folder to work in yet.'}
        folder = self._new_folder(pathlib.Path(base), name)
        (folder / 'web').mkdir()
        for parts, data in ready:
            p = folder.joinpath('web', *parts)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        (folder / 'README.md').write_text(README % {'name': name}, 'utf-8')
        aid = 'app_' + uuid.uuid4().hex[:12]
        self._update(aid, name=name, folder=str(folder.resolve()), created=time.time())
        if prompt:
            code, body = self.build(aid, req)
            if code != 202:
                return 201, dict(self.get(aid), jobError=body.get('error') or '')
        return 201, self.get(aid)

    def take(self, folder, name, needs=()):
        """An app Obsidian.Computer just had saved, as desk.Apps.save names it.
        needs: what it uses that only the desktop has."""
        path = (pathlib.Path(self.home()) / pathlib.PurePosixPath(folder).name).resolve()
        self._update('app_' + uuid.uuid4().hex[:12], name=name, folder=str(path), created=time.time(),
                     desk=str(folder), needs=list(needs))

    def for_desk(self, folder):
        """How an app is doing, for the web page that sent it: nothing it could
        not learn from the app's public address, and no more than that."""
        with self._lock:
            app = next((a for a in self._all().values() if a.get('desk') and a['desk'] == folder), None)
            if not app:
                raise KeyError(folder)
            v = self._view(app)
        out = {'state': {'draft': 'saved', 'checking': 'building', 'deploying': 'building'}.get(v['state'], v['state'])}
        if v['url']:
            out.update(url=v['url'], canister=v['canisters'].get('web', ''))
        if out['state'] == 'failed':
            out['message'] = 'Your office did not put this app online. Open the office to see why.'
        return out

    @staticmethod
    def _taken_in(files):
        if not isinstance(files, dict):
            raise Refused('files should be a list of names with what is in each.')
        if len(files) > MAX_IN_FILES:
            raise Refused('That app has too many files. The most is %d.' % MAX_IN_FILES)
        out, size, seen = [], 0, {}
        for rel, body in files.items():
            parts = _clean_path(rel)
            # Macs and Windows see these as one file, and a folder is not a file.
            low = tuple(p.lower() for p in parts)
            if low in seen or any(seen.setdefault(low[:n], 'folder') == 'file' for n in range(1, len(low))):
                raise Refused('Two files in that app would land on the same name: %s.' % rel)
            seen[low] = 'file'
            try:
                data = body.encode('utf-8') if isinstance(body, str) else \
                    base64.b64decode(body['base64'], validate=True)
            except (KeyError, TypeError, ValueError):
                raise Refused('%s did not arrive in a form the office can read.' % rel)
            size += len(data)
            if size > MAX_IN_BYTES:
                raise Refused('That app is too big to take in. The most is %s.' % _size(MAX_IN_BYTES))
            out.append((parts, data))
        return out

    @staticmethod
    def _new_folder(base, name):
        slug = '-'.join(re.findall(r'[^\W_]+', name.lower())[:6])[:48].strip('-') or 'app'
        base.mkdir(parents=True, exist_ok=True)
        for n in range(1, 500):
            p = base / (slug if n == 1 else '%s-%d' % (slug, n))
            try:
                p.mkdir()
                return p
            except FileExistsError:
                continue
        raise OSError('no free folder name')

    def build(self, aid, req):
        """Start a job on the app: {prompt, driver, model?, access?}."""
        app = self._app(aid)
        prompt = str(req.get('prompt') or '').strip()
        if not prompt:
            return 400, {'error': 'Say what to build or change.'}
        code, body = self.start_job({
            'prompt': JOB % prompt, 'driver': req.get('driver'), 'model': req.get('model'),
            'access': req.get('access') or 'ask', 'agentName': req.get('agentName'), 'cwd': app['folder']})
        if code == 202:
            self._update(aid, jobId=body['id'], error='')
        return code, body

    # ── going online ────────────────────────────────────────────────────────
    def ready(self):
        """Can this computer put apps online? {ok, why, identity, principal}"""
        try:
            who = self._identity()
        except Refused as e:
            return {'ok': False, 'why': str(e), 'network': self.net}
        return {'ok': True, 'why': '', 'network': self.net, **who}

    def _icp(self, args, cwd=None, timeout=60, stop=None):
        """Run the person's own `icp`. → (exit code, stdout, stderr)"""
        exe = shutil.which('icp', path=self.environ.get('PATH'))
        if not exe:
            raise Refused('The Internet Computer\'s tool, icp, is not on this computer. Install it with '
                          '"npm install -g @icp-sdk/icp-cli", then sign in to it in your own terminal.')
        hidden = set(secret_names(self.environ))
        env = {k: v for k, v in self.environ.items()
               if k not in hidden and (not k.startswith('ICP_') or k == 'ICP_HOME')}
        env.update(DO_NOT_TRACK='1', NO_COLOR='1')
        # Files, not pipes: nothing is lost or stuck however long it talks.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                p = subprocess.Popen([exe, *args], cwd=str(cwd or self._empty()), env=env,
                                     stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except OSError as e:
                raise Refused('The icp tool could not start: %s.' % (e.strerror or e))
            end = time.time() + timeout
            while p.poll() is None:
                if time.time() > end:
                    p.kill()
                    p.wait()
                    raise Refused('The icp tool did not finish in time. It may be waiting for a password: '
                                  'open it in your own terminal and check.')
                self.touch()
                time.sleep(0.05)
            out.seek(0)
            err.seek(0)
            return p.returncode, out.read().decode('utf-8', 'replace'), err.read().decode('utf-8', 'replace')

    def _empty(self):
        """A folder with no project in it, so `icp` cannot pick one up."""
        d = self.dir / 'empty'
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        (d / 'icp.yaml').write_text('canisters: []\n', 'utf-8')
        return d

    def _identity(self):
        code, out, _err = self._icp(['identity', 'default'])
        name = out.strip()
        if code or not re.fullmatch(r'[\w.@-]{1,100}', name):
            raise Refused('The icp tool did not say who it is signed in as. Check it in your own terminal.')
        if name == 'anonymous' and self.net == 'ic':
            raise Refused('The icp tool is not signed in. In your own terminal, set up an identity with '
                          '"icp identity new" and choose it with "icp identity default", then try again.')
        code, out, _err = self._icp(['identity', 'principal', '--identity', name])
        if code or not re.fullmatch(r'[a-z0-9-]{8,80}', out.strip()):
            raise Refused('The icp tool could not open the identity "%s". Check it in your own terminal.' % name)
        return {'identity': name, 'principal': out.strip()}

    def _balance(self, who):
        args = ['cycles', 'balance', '--json', '--identity', who['identity']]
        args += ['-n', self.net_url, '-k', self.net_key] if self.net_url else ['-n', 'ic']
        code, out, _err = self._icp(args)
        try:
            return int(re.sub(r'\D', '', json.loads(out)['balance'])) if code == 0 else None
        except (ValueError, KeyError, TypeError):
            return None

    def _parts(self):
        """The two pieces every app is served with, fetched once and checked."""
        d = self.dir / 'parts'
        with self._parts_lock:
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            for name, (url, want) in PARTS.items():
                p = d / name
                if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == want:
                    continue
                try:
                    with urllib.request.urlopen(url, timeout=60) as r:
                        data = r.read(MAX_WASM)
                except OSError:
                    raise Refused('The office could not download what serves apps on the Internet Computer. '
                                  'Check the internet connection, then try again.')
                if hashlib.sha256(data).hexdigest() != want:
                    raise Refused('What serves apps on the Internet Computer did not arrive as expected, '
                                  'so nothing was put online.')
                tmp = d / (name + '.new')
                tmp.write_bytes(data)
                os.replace(str(tmp), str(p))
        return d

    def _stage(self, app):
        """Copy the app to the office's own folder and check it on the way."""
        src = pathlib.Path(app['folder'])
        if not src.is_dir() or not self.allowed(str(src)):
            raise Refused('The app\'s folder is not there any more.')
        dst = self._staging(app)
        self._ids(app)                          # before the last copy goes
        shutil.rmtree(str(dst), ignore_errors=True)
        dst.mkdir(parents=True, mode=0o700)
        names, size, print_ = [], 0, hashlib.sha256()
        web, one_page = src / 'web', False
        if app.get('desk') and not os.path.lexists(str(web)):
            # One page, in the folder itself, beside notes that stay home.
            one_page = True
            data = standalone(_read_plain(str(src / 'index.html'), 'index.html', MAX_BYTES))
            (dst / 'web').mkdir()
            (dst / 'web' / 'index.html').write_bytes(data)
            names, size = ['index.html'], len(data)
            print_.update(data)
        elif web.is_symlink() or not (web / 'index.html').is_file():
            raise Refused('There is no web/index.html yet, so there is no page to put online.')

        def lost(e):
            raise Refused('%s could not be opened, so nothing was put online.' % os.path.basename(e.filename or 'A folder'))
        for d, dirs, files in () if one_page else os.walk(str(web), onerror=lost):
            dirs.sort()
            for f in sorted(files) + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
                full = os.path.join(d, f)
                rel = os.path.relpath(full, str(web)).replace(os.sep, '/')
                if any(p.startswith('.') and p != '.well-known' for p in rel.split('/')) or _SECRET_FILE.search(rel):
                    if f in ('.DS_Store', '.gitkeep'):
                        continue
                    raise Refused('web/%s is hidden or looks like it holds passwords or keys. Everything in web '
                                  'becomes public, so take it out first.' % rel)
                data = _read_plain(full, 'web/' + rel, MAX_BYTES - size)
                size += len(data)
                names.append(rel)
                if len(names) > MAX_FILES:
                    raise Refused('That app has too many files. The most is %d.' % MAX_FILES)
                out = dst / 'web' / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
                print_.update(('%s\0%s\0' % (rel, hashlib.sha256(data).hexdigest())).encode('utf-8', 'surrogateescape'))
        backend = self._stage_backend(src, dst)
        if backend:
            print_.update(backend.encode())
        return dst, {'files': names, 'size': size, 'backend': backend, 'print': print_.hexdigest()[:16]}

    @staticmethod
    def _stage_backend(src, dst):
        home, wasm = src / 'backend', src / WASM
        if not os.path.lexists(str(home)):
            return ''
        if any(p.is_symlink() for p in (home, *wasm.parents) if src in p.parents):
            raise Refused('The backend folder is a link to somewhere else, so it was left alone.')
        if not os.path.lexists(str(wasm)):
            raise Refused('The backend has not been built yet. README.md says how.')
        data = _read_plain(str(wasm), WASM, MAX_WASM)
        if data[:4] != b'\0asm':
            raise Refused('%s is not a built program.' % WASM)
        built = wasm.stat().st_mtime
        for f in [home / 'mops.toml', home / 'backend.did', *(home / 'src').rglob('*')]:
            if f.is_file() and f.stat().st_mtime > built + 1:
                raise Refused('The backend changed after it was last built. Build it again first.')
        (dst / 'backend.wasm').write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    def _staging(self, app):
        return self.dir / 'staging' / (app['id'] + '-' + self._net_id().replace(' ', '-'))

    def _ids_file(self, app):
        return self._staging(app) / '.icp' / 'data' / 'mappings' / (self.net + '.ids.json')

    def _ids(self, app):
        """{web, backend}: the canisters this app has here. A deploy that broke
        off, or an office that did, may have made one: it is in the copy's own
        list, and is kept, so the next try does not pay for another."""
        ids = dict((app.get('canisters') or {}).get(self._net_id()) or {})
        try:
            found = json.loads(self._ids_file(app).read_text('utf-8'))
        except (OSError, ValueError):
            return ids
        fresh = {k: v for k, v in found.items() if k in ('web', 'backend') and isinstance(v, str) and ids.get(k) != v}
        if fresh:
            ids.update(fresh)
            with self._lock:
                held = dict(self._app(app['id']).get('canisters') or {})
                held[self._net_id()] = ids
                app['canisters'] = held
                self._update(app['id'], canisters=held)
        return ids

    def _net_id(self):
        return self.net if self.net == 'ic' else 'local ' + hashlib.sha256(self.net_key.encode()).hexdigest()[:12]

    def _manifest(self, dst, what, ids):
        """The project file `icp` works from. JSON is YAML."""
        parts = self._parts()
        for name in PARTS:
            shutil.copyfile(str(parts / name), str(dst / name))
        canisters = [{'name': 'web',
                      'build': {'steps': [{'type': 'pre-built', 'path': 'host.wasm.gz', 'sha256': PARTS['host.wasm.gz'][1]}]},
                      'sync': {'steps': [{'type': 'plugin', 'path': 'upload.wasm', 'sha256': PARTS['upload.wasm'][1],
                                          'dirs': ['web']}]}}]
        if what['backend']:
            canisters.insert(0, {'name': 'backend', 'build': {'steps': [
                {'type': 'pre-built', 'path': 'backend.wasm', 'sha256': what['backend']}]}})
        doc = {'canisters': canisters}
        if self.net_url:
            doc['networks'] = [{'name': self.net, 'mode': 'connected', 'url': self.net_url, 'root-key': self.net_key}]
            doc['environments'] = [{'name': self.net, 'network': self.net, 'canisters': [c['name'] for c in canisters]}]
        (dst / 'icp.yaml').write_text(json.dumps(doc, indent=1), 'utf-8')
        if ids:
            f = dst / '.icp' / 'data' / 'mappings' / (self.net + '.ids.json')      # _ids_file
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps(ids), 'utf-8')
        return [c['name'] for c in canisters]

    def _begin(self, aid, inside=False):
        """From here on the app is on its way, for everyone who looks."""
        app = self._app(aid)
        going = {'state': 'checking', 'stop': threading.Event()}
        with self._lock:
            if aid in self._going:
                raise Refused('This app is already on its way online.')
            if not inside and self.busy(app['folder']):
                raise Refused('A job is still working on this app. Wait for it, or stop it first.')
            self._going[aid] = going
        return going

    def deploy(self, aid, ask=None, inside=False):
        """Check, ask, put online. Returns the app; raises Refused.
        `ask(summary, details)` returns on a yes and raises on anything else.
        `inside` means the job working in the folder is the one asking."""
        return self._deploy(aid, self._begin(aid, inside), ask)

    def _deploy(self, aid, going, ask=None):
        error = ''
        try:
            app = self._app(aid)
            who = self._identity()
            dst, what = self._stage(app)
            app = self._app(aid)
            ids = self._ids(app)
            names = self._manifest(dst, what, ids)
            new = [n for n in names if n not in ids]
            most = CYCLES_EACH * len(new)
            held = self._balance(who) if new else None
            if new and held is None:
                raise Refused('The office could not read your cycles balance, so it did not start. Try again shortly.')
            if new and held < most:
                raise Refused('Putting this online needs %s cycles, and the identity "%s" has %s. Add cycles to %s, '
                              'then try again.' % (_trillions(most), who['identity'], _trillions(held), who['principal']))
            going['state'] = 'waiting'
            (ask or self._ask(app, going))(*self._question(app, who, what, ids, new, most, held))
            if going['stop'].is_set():
                raise Refused('Stopped before anything went online.')
            going['state'] = 'deploying'
            url = self._go(dst, who, names)
            live = dict(self._app(aid).get('live') or {})
            live[self._net_id()] = {'url': url, 'at': time.time(), 'print': what['print']}
            self._ids(app)
            self._update(aid, live=live, error='')
        except Refused as e:
            error = str(e)
            raise
        except Exception as e:                                  # noqa: BLE001
            print('[icp] %s: %s: %s' % (aid, type(e).__name__, e))
            error = 'Something went wrong in the office. Try again.'
            raise Refused(error)
        finally:
            with self._lock:
                try:
                    self._ids(self._app(aid))
                    self._update(aid, error=error)
                finally:
                    self._going.pop(aid, None)
        return self.get(aid)

    def _question(self, app, who, what, ids, new, most, held):
        local = self.net != 'ic'
        where = 'a test network on this computer' if local else 'the public Internet Computer'
        first = 'web' not in ids
        shown = {
            'what goes online': '%d %s, %s%s' % (
                len(what['files']), 'file' if len(what['files']) == 1 else 'files', _size(what['size']),
                ', and a backend program' if what['backend'] else ''),
            'where': '%s, as a new app' % where if first else '%s, replacing what is there now at %s' % (where, ids['web']),
            'who can open it': 'Only this computer' if local else 'Anyone with the link',
        }
        if new:
            shown['cost'] = 'Up to %s cycles%s. It pays for making %s and keeping it running.' % (
                _trillions(most), '' if local else ' from your balance of ' + _trillions(held), 'a canister' if len(new) == 1 else '%d canisters' % len(new))
        else:
            shown['cost'] = 'Nothing from your balance. The app\'s own cycles pay for the update.'
        if 'backend' in ids:
            shown['its data'] = 'The backend program keeps its saved data.' if what['backend'] else \
                'The backend is no longer in the folder. The one online stays as it is.'
        lost = [_DESK_ONLY[n] for n in app.get('needs') or [] if n in _DESK_ONLY]
        if lost:
            shown['will not work there'] = '%s. The app gets these from Obsidian.Computer, and its own address does not ' \
                'have them.' % (lost[0][0].upper() + ', '.join(lost)[1:])
        shown['signed by'] = 'the identity "%s" in your icp tool (%s)' % (who['identity'], who['principal'])
        shown['files'] = ', '.join(what['files'][:60]) + (
            ' and %d more' % (len(what['files']) - 60) if len(what['files']) > 60 else '')
        shown['fingerprint'] = what['print']
        return ('%s "%s" online' % ('Put' if first else 'Update', app['name']), shown)

    def _ask(self, app, going):
        def ask(summary, shown):
            entry = self.new_approval({'tool': 'Internet Computer', 'summary': summary, 'cwd': app['folder'],
                                       'agent': 'CafresoHQ', 'sessionId': app['id'], 'input': shown})
            until = time.time() + APPROVAL_WAIT_S
            try:
                while not entry['event'].wait(0.25):
                    self.touch()
                    if going['stop'].is_set():
                        raise Refused('Stopped before anything went online.')
                    if time.time() > until:
                        raise Refused('Nobody answered, so nothing went online. Try again when you are back.')
            finally:
                self.drop_approval(entry['id'])
            if entry.get('decision') != 'allow':
                why = str(entry.get('reason') or '')
                raise Refused('Nobody answered, so nothing went online. Try again when you are back.'
                              if why.startswith('expired') else
                              'You said no, so nothing went online.' + (' You said: %s' % why if why else ''))
        return ask

    def _go(self, dst, who, names):
        code, out, err = self._icp(['deploy', *names, '--untrusted', '--json', '-e', self.net, '--mode', 'auto',
                                    '--cycles', str(CYCLES_EACH), '--identity', who['identity']], dst, DEPLOY_S)
        if code:
            raise Refused(_why(err))
        try:
            return next(c['url'] for c in json.loads(out)['canisters'] if c['name'] == 'web')
        except (ValueError, KeyError, TypeError, StopIteration):
            raise Refused('The icp tool finished without saying where the app is. Try again.')

    def start_deploy(self, aid):
        """From a button: answers at once, then follow it with get()."""
        try:
            going = self._begin(aid)
        except Refused as e:
            return 409, {'error': str(e)}

        def go():
            try:
                self._deploy(aid, going)
            except (Refused, KeyError):
                pass                                    # kept on the app, for the screen
        threading.Thread(target=go, name='deploy-' + aid, daemon=True).start()
        return 202, self.get(aid)

    def stop(self, aid):
        """Take a request back. Once it is going online it is let finish."""
        self._app(aid)
        with self._lock:
            going = self._going.get(aid)
            if not going or going['state'] == 'deploying':
                return False
            going['stop'].set()
            return True

    # ── for a job in an app's folder ────────────────────────────────────────
    def tools(self, cwd, access, ask):
        """Extra tools for a job in an app's folder: [(spec, run(args))]."""
        app = self.of_folder(cwd)
        if not app or access == 'look':
            return []

        def run(_args):
            def asked(summary, shown):
                ask('put_online', summary, '\n'.join('%s: %s' % kv for kv in shown.items()))
            done = self.deploy(app['id'], asked, inside=True)
            return 'It is online at %s' % done['url']
        return [(TOOL, run)]


def _read_plain(full, name, most):
    """The bytes of an ordinary file, never what a link points at."""
    try:
        if not stat.S_ISREG(os.lstat(full).st_mode):
            raise Refused('%s is a link, not a file. Put the file itself there.' % name)
        fd = os.open(full, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0))
        with os.fdopen(fd, 'rb') as f:
            data = f.read(most + 1)
    except OSError:
        raise Refused('%s could not be read, so nothing was put online.' % name)
    if len(data) > most:
        raise Refused('That app is too big to put online. The most is %s for pages and %s for a backend.'
                      % (_size(MAX_BYTES), _size(MAX_WASM)))
    return data


def _why(err):
    """What `icp` said went wrong, as a sentence with its own words in it."""
    text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', err or '')
    if 'compatibility check failed' in text:
        m = re.search(r'^Method .*$', text, re.M)
        return ('This change to the backend would break pages that already use it, so nothing was replaced. '
                'Keep the old functions as they are and add new ones beside them.' + (' (%s)' % m.group(0)[:300] if m else ''))
    at = text.rfind('Error:')
    said = ' '.join(text[at + 6:].split()) if at >= 0 else ' '.join(text.split())[-300:]
    return 'It did not go online. The icp tool said: %s' % (said[:400] or 'nothing')
