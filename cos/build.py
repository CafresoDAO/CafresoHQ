"""Build: one place to work on a project, and the place where coworkers and the
person meet over it.

A project is a folder the person opened to this office. This piece reads and
saves its files, says where its page can be previewed, makes a new app for the
Internet Computer, and says which card on the chain piece is this project's.
Everything else about a project comes from the piece that knows it: jobs from
runtime, rooms and Keep from rooms, what coworkers know from kit, going online
from chain. Those are asked by the page itself.

What the person types here is saved straight to their own folder: pressing Save
is their yes. A file a coworker changed since it was opened is never written
over.
"""
import base64
import hashlib
import os
import stat
import tempfile

import cos

SKIP = frozenset(('node_modules', '__pycache__', 'target', 'dist', 'build', 'venv', '.git', '.icp', '.dfx', '.mops'))
FILES_MAX = 3000
TEXT_MAX = 1 << 20
FRONTS = ('web', '', 'public', 'dist', 'site', 'docs')

START = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(name)s</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; font: 18px/1.5 system-ui, sans-serif; background: #f5f2ea; color: #1f1c18; }
  main { padding: 24px; max-width: 34rem; }
</style>
</head>
<body>
<main>
  <h1>%(name)s</h1>
  <p>This page is ready to go online. Tell a coworker what it should become.</p>
</main>
</body>
</html>
'''


def project_id(path):
    return hashlib.sha256(os.path.realpath(path).encode('utf-8', 'surrogateescape')).hexdigest()[:12]


def _digest(data):
    return hashlib.sha256(data).hexdigest()[:16]


class Build(object):
    def __init__(self, kernel):
        self.k = kernel

    def folders(self):
        """[(name, path)] of the projects the person opened to this office."""
        out = []
        try:
            dirs = list(self.k.office.allowed_dirs() or []) if self.k.office.allowed_dirs else []
        except Exception:                                   # noqa: BLE001
            dirs = []
        for d in dirs:
            try:
                for e in sorted(os.scandir(d), key=lambda e: e.name.lower()):
                    if not e.name.startswith('.') and e.name not in SKIP and e.is_dir() and len(out) < 200:
                        out.append((e.name, e.path))
            except OSError:
                continue
        return out

    def need(self, pid):
        hit = next(((n, p) for n, p in self.folders() if project_id(p) == pid), None)
        if hit is None:
            raise cos.Problem('That project is not in your folders any more.', 404)
        return hit

    def _file(self, root, rel):
        """A place inside the project, never outside it and never through a link."""
        parts = str(rel or '').replace('\\', '/').split('/')
        if not all(parts) or any(p in ('.', '..') or '\0' in p for p in parts) or parts[0] in ('.git', '.icp', '.dfx'):
            raise cos.Problem('That is not a file in this project.')
        full = os.path.join(root, *parts)
        if os.path.realpath(full) != os.path.join(os.path.realpath(root), *parts):
            raise cos.Problem('That file is a link to somewhere else, so it is left alone.')
        ok = self.k.office.within_allowed
        if ok is not None and not ok(full):
            raise cos.Problem('That is outside the folders you opened to this office.')
        return full

    def kind(self, path):
        """What the project is, in words, and whether it is an app for the Internet Computer."""
        def here(*names):
            return any(os.path.lexists(os.path.join(path, n)) for n in names)
        app = self._app_id(path)
        if app or here('icp.yaml', 'dfx.json'):
            return 'An app for the Internet Computer', True
        for names, words in ((('package.json',), 'JavaScript'), (('Cargo.toml',), 'Rust'), (('pyproject.toml', 'requirements.txt'), 'Python'),
                             (('go.mod',), 'Go'), (('mops.toml',), 'Motoko'), (('index.html',), 'A web page')):
            if here(*names):
                return words, False
        return 'A folder', False

    def _app_id(self, path):
        chain = self.k.piece('chain')
        try:
            return chain.app_of(self.k, path) if chain is not None and hasattr(chain, 'app_of') else ''
        except Exception:                                   # noqa: BLE001 - another piece's trouble is not ours
            return ''

    def show(self, name, path):
        kind, icp = self.kind(path)
        try:
            at = int(os.stat(path).st_mtime * 1000)
        except OSError:
            at = 0
        return {'id': project_id(path), 'name': name, 'path': path, 'kind': kind, 'icp': icp, 'app': self._app_id(path), 'changed': at}

    def preview(self, path):
        """The address the office shows this project's page at, or ''."""
        for front in FRONTS:
            d = os.path.join(path, front) if front else path
            if os.path.isfile(os.path.join(d, 'index.html')):
                return '/fs/site/%s/' % base64.urlsafe_b64encode(d.encode('utf-8')).decode('ascii').rstrip('=')
        return ''

    def files(self, root):
        out, more = [], False
        for d, dirs, names in os.walk(root):
            dirs[:] = sorted((x for x in dirs if x not in SKIP and not x.startswith('.') and not os.path.islink(os.path.join(d, x))), key=str.lower)
            for n in sorted(names, key=str.lower):
                full = os.path.join(d, n)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if n == '.DS_Store' or not stat.S_ISREG(st.st_mode):
                    continue
                if len(out) >= FILES_MAX:
                    return out, True
                out.append({'path': os.path.relpath(full, root).replace(os.sep, '/'), 'size': st.st_size})
        return out, more

    def read(self, root, rel):
        full = self._file(root, rel)
        try:
            size = os.path.getsize(full)
            if size > TEXT_MAX:
                return {'path': rel, 'text': None, 'size': size, 'why': 'This file is too big to open here.'}
            with open(full, 'rb') as f:
                data = f.read()
        except (OSError, ValueError):
            raise cos.Problem('That file is not there any more.', 404)
        try:
            if b'\0' in data:
                raise ValueError
            text = data.decode('utf-8')
        except ValueError:
            return {'path': rel, 'text': None, 'size': size, 'why': 'This is not a text file.'}
        return {'path': rel, 'text': text, 'size': size, 'hash': _digest(data)}

    def save(self, root, rel, text, was):
        """`was` is the hash the file had when it was opened, '' for a new file."""
        full = self._file(root, rel)
        data = str(text).encode('utf-8')
        if len(data) > TEXT_MAX:
            raise cos.Problem('That is too much text for one file here.')
        try:
            with open(full, 'rb') as f:
                now = _digest(f.read())
            mode = stat.S_IMODE(os.stat(full).st_mode)
        except IsADirectoryError:
            raise cos.Problem('There is a folder with that name.')
        except OSError:
            now, mode = '', 0o644
        if now != str(was or ''):
            raise cos.Problem('There is already a file with that name.' if now and not was else
                              'This file was changed by someone else since you opened it. Copy what you wrote, then open it again.', 409)
        try:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(full), prefix='.save-')
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(data)
                os.chmod(tmp, mode)
                os.replace(tmp, full)
            except BaseException:
                os.unlink(tmp)
                raise
        except OSError:
            raise cos.Problem('That file could not be saved. The disk may be full, or the folder may not allow it.', 503)
        return {'path': rel, 'hash': _digest(data)}

    def new(self, name):
        """A new app for the Internet Computer, with a page that already works."""
        name = ' '.join(str(name or '').split())[:60]
        if not name or not name.isprintable():
            raise cos.Problem('Give the app a name.')
        chain = self.k.piece('chain')
        if chain is None or not hasattr(chain, 'new_app'):
            raise cos.Problem('The part of the office that talks to the Internet Computer did not start, so it cannot make an app now.', 503)
        safe = name.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        folder = chain.new_app(self.k, name, {'index.html': START % {'name': safe}})
        self.k.emit('app.made', 'You made the app %s' % name, by='person')
        hit = next(((n, p) for n, p in self.folders() if os.path.realpath(p) == os.path.realpath(folder)), None)
        return self.show(*(hit or (os.path.basename(folder), folder)))


def mount(kernel):
    b = Build(kernel)

    def one(req):
        name, path = b.need(req.params['id'])
        listed, more = b.files(path)
        return {'project': b.show(name, path), 'files': listed, 'more': more, 'preview': b.preview(path)}

    def read(req):
        return b.read(b.need(req.params['id'])[1], req.query.get('path'))

    def save(req):
        body = req.body
        if not isinstance(body.get('text'), str):
            raise cos.Problem('There is nothing to save.')
        name, path = b.need(req.params['id'])
        out = b.save(path, body.get('path'), body['text'], body.get('hash'))
        kernel.emit('project.saved', 'You saved %s in %s' % (out['path'], name), by='person')
        return out
    kernel.route('GET', '/cos/build', lambda req: {'projects': [b.show(n, p) for n, p in b.folders()]})
    kernel.route('POST', '/cos/build', lambda req: (201, {'project': b.new(req.body.get('name'))}))
    kernel.route('GET', '/cos/build/<id>', one)
    kernel.route('GET', '/cos/build/<id>/file', read)
    kernel.route('POST', '/cos/build/<id>/file', save)
