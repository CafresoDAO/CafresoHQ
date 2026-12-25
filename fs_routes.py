"""Filesystem-browser routes — extracted from serve.py.

The /fs/* endpoints behind the Projects path picker: browse, read, stat,
upload, mkdir/rename/delete, and the static site server. Plain functions
taking serve.py's request handler as `self`, bound onto its Handler class.

SECURITY: every path goes through self._validate_path (Handler's, unchanged)
and _within_allowed_dirs. _fs_site additionally runs strict validation for
any non-loopback peer — see _site_sandbox_ok in serve.py. serve.py injects
_client_path and _RUNTIME_ENV after import; the allowlist itself is read off
the handler so a config reload can't leave a stale copy here.
"""
import base64
import json
import mimetypes
import os
import pathlib
import re
import shutil
import sys
import time
import urllib.parse


# ---- #411: an errno belongs in the log, a sentence belongs in the toast ---
#
# `## 407` swept this class and closed with the fs and pty columns marked
# "sampled, not cleared" — six doors driven out of a hundred sites. Driving
# the rest found the same body `## 403` reported for /hermes/provider living
# at seven more doors here:
#
#   GET  /fs/stat   (unreadable file) -> 500 [Errno 13] Permission denied: '/…'
#   POST /fs/mkdir  (unwritable dir)  -> 500 the same
#   POST /fs/mkdir  (under a file)    -> 409 cannot create folder here: [Errno 20] …
#   POST /fs/rename (unwritable dir)  -> 500 the same, with BOTH paths
#   POST /fs/delete (unwritable dir)  -> 500 the same
#   POST /fs/upload (unwritable dir)  -> 500 mkdir failed: [Errno 13] …
#
# and a second shape `## 407` had not named: the PermissionError raised by
# _validate_path arrives as `str(e)` — "Path outside allowed directories:
# '/private/var/…'" — which is an absolute path, over 90 characters, and full
# of digits, so `cleanCause` cuts it and `officeCause` rewrites what is left.
# `## 407`'s /vault/open lesson applies to that one exactly: it is not saved
# by anything, it is only less alarming.
#
# Same split and same two constraints as `_log_upstream`/`_obsidian_refusal`
# in serve.py and `_config_failure` in drivers/hermes.py: the diagnostic goes
# to stderr, the boss gets one honest sentence that is digit-free (app/
# floor.jsx's `officeCause` rewrites bare numbers) and inside 90 characters
# (`cleanCause` truncates at app/floor.jsx:720).

def _fs_log(where, exc):
    """The errno and the path, on the server's own log, never in a body."""
    try:
        sys.stderr.write('[fs] %s: %s\n' % (where, ' '.join(str(exc).split())[:300]))
    except Exception:
        pass    # a log line may never be the reason a request fails


def _fs_failure(self, status, where, exc, sentence):
    """Log the exception, answer the sentence. One shape for every door, so a
    new door cannot be held to a weaker rule than an old one."""
    _fs_log(where, exc)
    return self._send_json(status, {'error': sentence})


# The sentences, in one place so their length and digit-freedom can be
# checked without reaching into nine functions.
BAD_PATH     = 'that is not a path this office can use'
OUTSIDE      = 'that is outside the folders this office is allowed to open'
NO_READ      = 'could not read that — the server log says why'
NO_LIST      = 'could not list that folder — the server log says why'
NO_MKDIR     = 'could not create that folder — the server log says why'
IN_THE_WAY   = 'cannot put a folder there — something in the way is not a folder'
NO_MOVE      = 'could not move that — the server log says why'
NO_DELETE    = 'could not delete that — the server log says why'
NO_UPLOAD_DIR = 'could not create the folder to upload into — the server log says why'
BAD_PREVIEW  = 'that preview link is malformed'

# Injected by serve.py right after import.
_client_path = None
# Anchors a relative path to the workspace root before it is resolved. The
# three routes below that resolve their OWN path (browse / file / stat) must
# use it rather than pathlib.Path(_client_path(x)) — otherwise a relative path
# means the workspace at the doors that go through _validate_path and the
# server's cwd at these three, which is the split #78 was about.
_workspace_path = None
_RUNTIME_ENV = 'local'
_cafresohq_allowed_dirs = ()
_ALLOWED_DIRS_EXPLICIT = False
_within_allowed_dirs = None

# ---- Filesystem browser (used by Projects path picker) ---------------
def _no_origin(self, ctype):
    """For a file that is a page. A coworker made it, and opened by its own
    address it would be one of the office's own pages, able to answer the
    office's questions with a yes. This takes that away, as the preview pane's
    iframe does. (Anything ending in xml can carry a script.)"""
    if 'html' in ctype or ctype.endswith('xml'):
        self.send_header('Content-Security-Policy', 'sandbox allow-scripts allow-forms allow-popups allow-modals')
    self.send_header('X-Content-Type-Options', 'nosniff')


def _fs_browse(self):
    """GET /fs/browse?path=<dir>
    Returns a directory listing for the path picker popup.
    Restricted to CAFRESOHQ_ALLOWED_DIRS subtrees in EVERY mode — see the
    comment on the check below for why this route does not take the
    local-mode skip that _validate_path offers. This docstring used to say
    "In local mode: any readable path is allowed", which the code twenty
    lines down has contradicted since the check was made unconditional; the
    same stale sentence was still being repeated to the user by the add-
    project dialog's path hint in views/projects.jsx.
    Response: {path, parent, entries:[{name, type:'dir'|'file', path}]}
    """
    qs = urllib.parse.urlparse(self.path).query
    params = urllib.parse.parse_qs(qs)
    req_path = (params.get('path') or [''])[0].strip()

    # Default starting location: first allowed dir → home → cwd
    if not req_path:
        if _cafresohq_allowed_dirs:
            req_path = _cafresohq_allowed_dirs[0]
        else:
            try:
                req_path = str(pathlib.Path.home())
            except Exception:
                req_path = os.getcwd()

    try:
        p = _workspace_path(req_path).resolve()
    except Exception as e:
        return _fs_failure(self, 400, 'browse: invalid path', e, BAD_PATH)

    # Only browse within allowed dirs — enforced in EVERY mode (was
    # container-only, which left local/BYO reads unbounded).
    #
    # This runs BEFORE is_dir(). It used to run after, which made the refusal
    # itself an answer: outside the sandbox, an existing directory 403'd and
    # anything else 400'd "not a directory", so a caller with no key could ask
    # about any path on the host and read the difference. See _fs_file for the
    # measured table. Nothing outside the sandbox gets probed first.
    # The refusal names the rule, never the territory. This body used to
    # carry 'allowed': the full configured directory list — on a route that
    # is deliberately keyless — so the caller who had just proved they were
    # asking about paths they were never allowed to ask about was handed
    # the complete map of the paths they COULD ask about. Nothing consumed
    # the field (the picker prints only `error`; no script reads it), and
    # the one reader entitled to the list already gets it from the
    # key-gated /cafresohq/status. Same at _fs_file's guard below.
    if not _within_allowed_dirs(p):
        return self._send_json(403, {
            'error': 'path is outside CAFRESOHQ_ALLOWED_DIRS',
        })

    if not p.is_dir():
        return self._send_json(400, {'error': 'not a directory'})

    try:
        raw = list(p.iterdir())
    except PermissionError:
        return self._send_json(403, {'error': 'permission denied'})
    except Exception as e:
        return _fs_failure(self, 500, 'browse: listing failed', e, NO_LIST)

    # Build entries — guard each is_dir() individually because Windows
    # junction points / reparse points can raise ValueError for some paths.
    entries = []
    for item in raw:
        if item.name.startswith('.'):
            continue
        try:
            is_dir = item.is_dir()
        except Exception:
            continue  # skip inaccessible / broken entries silently
        entries.append({
            'name': item.name,
            'type': 'dir' if is_dir else 'file',
            'path': str(item),
        })
    # Dirs first, then files, both alphabetical
    entries.sort(key=lambda e: (e['type'] != 'dir', e['name'].lower()))

    parent = str(p.parent) if str(p.parent) != str(p) else None
    return self._send_json(200, {
        'path':    str(p),
        'parent':  parent,
        'entries': entries,
    })

def _fs_collect(self):
    """GET /fs/collect?path=<dir>
    Walk a built-site directory and return every file as base64 + a guessed
    content-type, so the authenticated shell can upload the site to the
    cafresohq_state canister's site host (Publish-to-Canister). Same
    allowed-dirs guard as the other /fs read endpoints (_within_allowed_dirs,
    enforced in EVERY mode), so it can't read outside the sandbox. Skips
    hidden/.url files and files larger than the canister's ~2 MiB per-file
    cap (reported in `skipped`).
    Response: {root, files:[{path, contentType, size, b64}], skipped:[...]}
    """
    import mimetypes, base64
    qs = urllib.parse.urlparse(self.path).query
    req_path = (urllib.parse.parse_qs(qs).get('path') or [''])[0].strip()
    if not req_path:
        return self._send_json(400, {'error': 'path required'})
    try:
        root = _workspace_path(req_path).resolve()
    except Exception as e:
        return _fs_failure(self, 400, 'collect: invalid path', e, BAD_PATH)
    # This route is keyless (see _KEY_PROTECTED_PREFIXES in serve.py — only
    # the /fs *mutation* prefixes are key-gated, the read routes rely on the
    # allowed-dirs boundary instead). It used to call self._validate_path(),
    # which SKIPS the whitelist entirely in local mode with no explicit
    # CAFRESOHQ_ALLOWED_DIRS set — the default outside a container — letting
    # an unauthenticated caller walk and base64-read any directory on the
    # host (e.g. path=/etc or path=~) over plain HTTP. _fs_browse/_fs_file/
    # _fs_stat already went through this exact fix for the same reason;
    # _within_allowed_dirs is unconditional in every runtime mode.
    if not _within_allowed_dirs(root):
        return self._send_json(403, {'error': 'path is outside CAFRESOHQ_ALLOWED_DIRS'})
    if not root.is_dir():
        return self._send_json(400, {'error': 'not a directory'})

    MAX_FILE = 2_000_000       # matches cafresohq_state MAX_SITE_FILE_BYTES
    MAX_FILES = 300            # sanity cap on a single publish
    files, skipped = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        # prune hidden dirs (node_modules-style publishing is out of scope for MVP)
        dirnames[:] = [d for d in dirnames if not d.startswith('.')]
        for name in filenames:
            if name.startswith('.') or name.lower().endswith('.url'):
                continue
            full = pathlib.Path(dirpath) / name
            try:
                rel = full.relative_to(root).as_posix()
                # What is collected can be published. A link may lead to a file
                # outside the folders this office may use, and reading a pipe
                # never ends.
                if not _within_allowed_dirs(full.resolve()):
                    skipped.append({'path': rel, 'reason': 'a link to a file outside the allowed folders'})
                    continue
                if not full.is_file():
                    continue
                size = full.stat().st_size
            except Exception:
                continue
            if size > MAX_FILE:
                skipped.append({'path': rel, 'reason': 'over 2 MiB'})
                continue
            if len(files) >= MAX_FILES:
                skipped.append({'path': rel, 'reason': 'file limit reached'})
                continue
            ctype = mimetypes.guess_type(name)[0] or 'application/octet-stream'
            if ctype.startswith('text/') or ctype in ('application/javascript', 'application/json'):
                ctype = ctype + '; charset=utf-8'
            try:
                data = full.read_bytes()
            except Exception as e:
                _fs_log('collect: unreadable file', e)
                skipped.append({'path': rel, 'reason': NO_READ})
                continue
            files.append({
                'path': rel,
                'contentType': ctype,
                'size': size,
                'b64': base64.b64encode(data).decode('ascii'),
            })
    return self._send_json(200, {'root': str(root), 'files': files, 'skipped': skipped})

def disposition(how, name):
    """A Content-Disposition for any file name. A header can only carry Latin
    letters, so the real name goes along percent-encoded (RFC 6266)."""
    plain = ''.join(c if ' ' <= c <= '~' and c not in '"\\' else '_' for c in name)
    out = '%s; filename="%s"' % (how, plain)
    if plain != name:
        out += "; filename*=UTF-8''" + urllib.parse.quote(name, safe='', errors='replace')
    return out


def _fs_file(self):
    """GET /fs/file?path=<file>
    Serve a single file's raw bytes with a guessed content-type, INLINE so the
    browser renders it directly — the enabler for the artifact preview pane
    (HTML / PDF / image / SVG built by an agent). Read-only. Same allowed-dirs
    gate as /fs/browse (container mode), so it can't traverse outside the
    sandbox. Capped at 50 MiB to keep a runaway file from hanging the preview.
    """
    import mimetypes
    qs = urllib.parse.urlparse(self.path).query
    req_path = (urllib.parse.parse_qs(qs).get('path') or [''])[0].strip()
    if not req_path:
        return self._send_json(400, {'error': 'path required'})
    try:
        p = _workspace_path(req_path).resolve()
    except Exception as e:
        return _fs_failure(self, 400, 'file: invalid path', e, BAD_PATH)
    # Serve only within CAFRESOHQ_ALLOWED_DIRS — every mode (was container-
    # only, which exposed unauthenticated arbitrary file read in local/BYO).
    #
    # This runs BEFORE exists() and is_file(). It used to run last, and the
    # three refusals below it are all DIFFERENT, so the refusal answered the
    # question it was refusing. Measured on office 9262 with the sandbox set
    # to a temp workspace, no key supplied, key CONFIGURED:
    #
    #   GET /fs/file?path=/etc/hosts       403  (exists, is a file)
    #   GET /fs/file?path=/etc/zzz-nope    404  (does not exist)
    #   GET /fs/file?path=/etc             400  (exists, is a directory)
    #   POST /tools/exec                   401  (key-gated, for contrast)
    #
    # These read routes are deliberately keyless — see _KEY_PROTECTED_PREFIXES
    # in serve.py, whose own comment says "the allowed-dirs boundary caps the
    # read routes instead". That makes this check the ONLY boundary, so it goes
    # first and every path outside the sandbox gets one identical answer.
    #
    # The exists/is_file split below is #74's work and is deliberately KEPT:
    # inside the sandbox the boss is owed the specific sentence. It is only
    # withheld for paths the caller was never allowed to ask about.
    # No 'allowed' list in the body — see the twin guard in _fs_browse.
    if not _within_allowed_dirs(p):
        return self._send_json(403, {'error': 'path is outside CAFRESOHQ_ALLOWED_DIRS'})
    # "not a file" answered two different questions with one string, and the
    # surfaces that print it could only relay the ambiguity: a boss clicking a
    # ledger row for a folder was told the office "couldn't find that". Say
    # which it is; the reader's cause table maps each to its own sentence.
    if not p.exists():
        return self._send_json(404, {'error': 'no such file'})
    if not p.is_file():
        return self._send_json(400, {'error': 'that is a folder, not a file'})
    try:
        if p.stat().st_size > 50 * 1024 * 1024:
            return self._send_json(413, {'error': 'file too large to preview (>50 MiB)'})
        data = p.read_bytes()
    except PermissionError:
        return self._send_json(403, {'error': 'permission denied'})
    except Exception as e:
        return _fs_failure(self, 500, 'file: read failed', e, NO_READ)
    ctype = mimetypes.guess_type(str(p))[0] or 'application/octet-stream'
    import hashlib as _hl
    fhash = _hl.sha1(data).hexdigest()[:16]
    try:
        fmtime = int(p.stat().st_mtime)
    except Exception:
        fmtime = 0
    self.send_response(200)
    self.send_header('Content-Type', ctype)
    _no_origin(self, ctype)
    self.send_header('Content-Length', str(len(data)))
    self.send_header('Content-Disposition', disposition('inline', p.name))
    # Conflict-safety: the editor captures these on read and re-checks before
    # saving / on an agent write, so co-editing never silently clobbers.
    self.send_header('X-File-Mtime', str(fmtime))
    self.send_header('X-File-Hash', fhash)
    self.send_header('Access-Control-Expose-Headers', 'X-File-Mtime, X-File-Hash')
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    try:
        self.wfile.write(data)
    except Exception:
        pass

def _fs_stat(self):
    """GET /fs/stat?path=<file>  ->  {ok, mtime, hash, size}
    Cheap conflict-check for the editor (no content body): compare against the
    X-File-Mtime / X-File-Hash captured at read time before saving or on an
    agent write, so co-editing never silently clobbers. Same allowed-dirs
    guard as /fs/file; hash matches /fs/file's (sha1, first 16 hex)."""
    import hashlib as _hl
    qs = urllib.parse.urlparse(self.path).query
    req_path = (urllib.parse.parse_qs(qs).get('path') or [''])[0].strip()
    if not req_path:
        return self._send_json(400, {'error': 'path required'})
    try:
        p = _workspace_path(req_path).resolve()
    except Exception as e:
        return _fs_failure(self, 400, 'stat: invalid path', e, BAD_PATH)
    if not _within_allowed_dirs(p):
        return self._send_json(403, {'error': 'path is outside CAFRESOHQ_ALLOWED_DIRS'})
    if not p.exists():
        return self._send_json(404, {'ok': False, 'error': 'no such file'})
    if not p.is_file():
        return self._send_json(400, {'ok': False, 'error': 'that is a folder, not a file'})
    try:
        st = p.stat()
        h = _hl.sha1(p.read_bytes()).hexdigest()[:16]
    except Exception as e:
        return _fs_failure(self, 500, 'stat: read failed', e, NO_READ)
    return self._send_json(200, {'ok': True, 'mtime': int(st.st_mtime), 'hash': h, 'size': st.st_size})

def _fs_site(self):
    """GET /fs/site/<b64root>/<relpath>
    Serve a multi-file site from a directory so an agent-built page's
    RELATIVE refs (<link href=styles.css>, <script src=app.js>, <img
    src=assets/x.png>) resolve — the preview pane points an iframe at
    index.html here and the browser fetches every sibling/sub-asset back
    through the same /fs/site/<b64root>/ prefix. <b64root> is urlsafe
    base64 of the absolute site root; <relpath> is resolved under it.

    This route is NOT behind CAFRESOHQ_API_KEY, so its own boundary is the
    only one: off-loopback callers get strict _validate_path, which requires
    an explicit CAFRESOHQ_ALLOWED_DIRS sandbox and refuses the local-mode
    skip. Loopback callers keep the relaxed local rules so previewing a site
    outside the sandbox still works while developing.

    Read-only, embeddable (no X-Frame-Options), 50 MiB/file cap. An empty
    relpath or a directory falls back to index.html.
    """
    import base64, mimetypes
    rest = self.path[len('/fs/site/'):]
    rest = rest.split('?', 1)[0].split('#', 1)[0]
    if '/' in rest:
        b64root, relpath = rest.split('/', 1)
    else:
        b64root, relpath = rest, ''
    if not b64root:
        return self._send_json(400, {'error': 'site root required'})
    # This route is deliberately NOT behind CAFRESOHQ_API_KEY (the preview
    # iframe fetches assets keyless), so it must carry its own boundary:
    # an explicit allowed-dirs sandbox, or a loopback caller.
    _strict = not self._site_sandbox_ok()
    if _strict and not _cafresohq_allowed_dirs:
        return self._send_json(403, {'error':
            'site preview requires CAFRESOHQ_ALLOWED_DIRS when served off-loopback'})
    try:
        pad = '=' * (-len(b64root) % 4)
        root = base64.urlsafe_b64decode(b64root + pad).decode('utf-8')
    except Exception as e:
        return _fs_failure(self, 400, 'site: bad root encoding', e, BAD_PREVIEW)
    rel = urllib.parse.unquote(relpath).strip('/')
    if not rel:
        rel = 'index.html'
    try:
        root_p = self._validate_path(root, strict=_strict)
    except PermissionError as e:
        return _fs_failure(self, 403, 'site: root outside allowed dirs', e, OUTSIDE)
    except Exception as e:
        return _fs_failure(self, 400, 'site: invalid root', e, BAD_PATH)
    try:
        target = self._validate_path(str(root_p / rel), strict=_strict)
    except PermissionError as e:
        return _fs_failure(self, 403, 'site: path outside allowed dirs', e, OUTSIDE)
    except Exception as e:
        return _fs_failure(self, 400, 'site: invalid path', e, BAD_PATH)
    if target.is_dir():
        try:
            target = self._validate_path(str(target / 'index.html'), strict=_strict)
        except Exception:
            return self._send_json(404, {'error': 'no index.html in directory'})
    if not target.is_file():
        return self._send_json(404, {'error': 'not found'})
    try:
        if target.stat().st_size > 50 * 1024 * 1024:
            return self._send_json(413, {'error': 'file too large to preview (>50 MiB)'})
        data = target.read_bytes()
    except PermissionError:
        return self._send_json(403, {'error': 'permission denied'})
    except Exception as e:
        return _fs_failure(self, 500, 'site: read failed', e, NO_READ)
    ctype = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
    self.send_response(200)
    self.send_header('Content-Type', ctype)
    _no_origin(self, ctype)
    self.send_header('Content-Length', str(len(data)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    try:
        self.wfile.write(data)
    except Exception:
        pass

# Anything outside this set becomes '_'. Deliberately narrow: these names
# are written into a boss's real working tree and into the Library, and a
# quoted or glob-bearing filename reaching a shell one day is not a risk
# worth a nicer filename.
_UPLOAD_UNSAFE = re.compile(r'[^\w .()\[\]\-]+')


def upload_name(raw):
    """What one picked file gets filed as — or why it doesn't.

    Both upload doors (/fs/upload here, /vault/upload in serve.py) ask this
    one function, and its whole contract is that every part gets an answer.
    They each used to `continue` past a name that sanitized to nothing or
    started with a dot, which put the file in neither the saved list nor the
    failed one: three files picked, one filed, and a green "Filed 1 file"
    with no mention of the other two. Silence is the one thing a receipt
    can't afford, so a refusal now comes back as a sentence.

    Hidden files stay refused rather than filed — /vault/list skips any path
    with a dotted part, so accepting one would only move the disappearance
    one room further in — but refused out loud, which is the difference.

    Returns {'name', 'shown', 'renamedFrom', 'refusal'}: exactly one of
    `name` and `refusal` is set, and `shown` is always something printable
    to call the file by in the report.
    """
    original = str(raw or '').replace('\\', '/').split('/')[-1]
    name = _UPLOAD_UNSAFE.sub('_', original).strip()
    shown = original.strip() or '(unnamed)'
    if not name:
        return {'name': None, 'shown': shown, 'renamedFrom': None,
                'refusal': 'that name has no usable characters'}
    if name.startswith('.'):
        return {'name': None, 'shown': shown, 'renamedFrom': None,
                'refusal': 'hidden files are not accepted'}
    return {'name': name, 'shown': name, 'refusal': None,
            'renamedFrom': original if name != original else None}


def part_filename(part):
    """The name the boss actually picked, with its non-ASCII letters intact.

    Both upload doors parse the multipart body with email.parser.BytesParser,
    whose compat32 policy decodes header bytes as ASCII and then hands
    get_filename() the result through email.header — which turns every 8-bit
    byte into U+FFFD before upload_name() ever sees it. Browsers send the
    filename as raw UTF-8 (WHATWG, no RFC 2231 wrapping), so EVERY accented
    or non-Latin name arrived already destroyed: 'résumé.pdf' reached
    upload_name() as 'r��sum��.pdf' and was filed as
    'r_sum_.pdf'; '报告.txt' collapsed to '_.txt', and a second CJK name
    collapsed to the same '_.txt' and only escaped overwriting it because
    free_name() stepped it aside to '_ (2).txt'. The sanitizer was never the
    problem — its \\w class is unicode-aware and keeps é and 报 happily — the
    name was mojibake by the time it arrived.

    decode_header() is the one public door back to the original bytes: an
    8-bit header comes back as (bytes, 'unknown-8bit'), so decode those as
    UTF-8 and re-ask a throwaway Message for the parameter. Only taken when
    the parser actually reported loss, so an ASCII name and an RFC 2231
    filename*= (which compat32 already decodes correctly) are untouched.
    """
    name = part.get_filename()
    if name is None or '�' not in name:
        return name
    import email.header as _eh
    import email.message as _emsg
    try:
        for chunk, charset in _eh.decode_header(part['content-disposition']):
            if isinstance(chunk, bytes) and charset in (None, 'unknown-8bit'):
                probe = _emsg.Message()
                probe['Content-Disposition'] = chunk.decode('utf-8', 'replace')
                return probe.get_filename() or name
    except Exception:
        pass
    return name


def free_name(name, taken):
    """The first non-colliding variant of `name`: name, 'stem (2).ext', …

    Both upload doors used to write_bytes straight over whatever already
    lived at the picked name — upload deck.pptx twice and the first one
    is gone, silently. A collision now steps aside instead of replacing;
    the receipt's renamedFrom channel already reads '"x" was filed as
    "y"', so the sidestep is said in the same sentence a sanitized name
    already gets. `taken` is the door's own existence check, because the
    two doors file into different worlds (a project dir, the vault root).
    """
    if not taken(name):
        return name, False
    if '.' in name.strip('.'):
        stem, ext = name.rsplit('.', 1)
        ext = '.' + ext
    else:
        stem, ext = name, ''
    n = 2
    while taken('%s (%d)%s' % (stem, n, ext)):
        n += 1
    return '%s (%d)%s' % (stem, n, ext), True


def claim_name(name, path_for):
    """The first free variant of `name`, CLAIMED — not merely observed free.

    free_name only ASKS whether a name is taken. Both upload doors then went
    away and wrote to it, and the gap between the question and the write is
    wide enough for another coworker to land in — this is a ThreadingMixIn
    server and two people dropping files into the same folder at the same
    moment is an ordinary Tuesday. Measured on /fs/upload before this
    existed: forty concurrent uploads of `report.txt`, forty 200s each
    reporting one file filed, THIRTEEN files on disk. `report (2).txt` was
    handed to twelve different uploads; eleven of them were overwritten by
    the twelfth and their owners were told, in writing, that the file was
    shared. Same family as the vault append (## 329.) and the OCI append
    (## 335.): a read-or-check, a decision made from it, and a write that
    assumes nothing moved in between.

    O_CREAT|O_EXCL makes "is this name free?" and "this name is now mine"
    the SAME syscall, so the loser of a race gets EEXIST and steps to the
    next variant instead of silently replacing the winner. free_name still
    does the skipping-ahead — it is one stat per variant instead of one
    create — and the exclusive open is what actually settles it.

    Returns (fd, chosen_name, path, collided); the caller owns the fd.
    `path_for(candidate)` maps a basename to the real destination and may
    raise (the doors re-assert their whitelist inside it).
    """
    cand, collided = name, False
    for _ in range(10000):
        p = path_for(cand)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            cand, collided = free_name(name, lambda c: path_for(c).exists())
            continue
        return fd, cand, p, collided
    raise OSError('could not claim a free name for %r' % name)


def _fs_upload(self):
    """POST /fs/upload?path=<dir>   (multipart/form-data)
    Drop files into a project's working tree so the agents (FILE_READ /
    DIR_LIST) and the preview pane can immediately use them — the
    user-facing half of the "share files with agents" loop. Writes into
    the REAL filesystem, guarded by the same CAFRESOHQ_ALLOWED_DIRS
    whitelist as FILE_WRITE (via _validate_path), so it can't escape the
    sandbox. Filenames are flattened + sanitized by upload_name(), which
    also decides what is refused and says why; the target dir is created
    if missing; 50 MiB cap per request. ?path= defaults to the first
    allowed dir.
    """
    # Same enable-gate as /tools/exec FILE_WRITE: allow in unrestricted
    # local dev, otherwise require an explicit allow-list.
    _unrestricted_local = (_RUNTIME_ENV == 'local' and not _ALLOWED_DIRS_EXPLICIT)
    if not _cafresohq_allowed_dirs and not _unrestricted_local:
        return self._send_json(503, {'error': 'CAFRESOHQ_ALLOWED_DIRS not set — upload disabled'})

    ctype = self.headers.get('content-type', '')
    if 'multipart/form-data' not in ctype:
        return self._send_json(400, {'error': 'expected multipart/form-data'})
    length = int(self.headers.get('content-length', 0) or 0)
    if length <= 0:
        return self._send_json(400, {'error': 'empty upload'})
    if length > 50 * 1024 * 1024:
        return self._send_json(413, {'error': 'upload too large (50 MiB max)'})

    qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
    raw_dir = (qs.get('path') or [''])[0].strip()
    if not raw_dir:
        raw_dir = _cafresohq_allowed_dirs[0] if _cafresohq_allowed_dirs else os.getcwd()
    try:
        target_dir = self._validate_path(raw_dir)
    except PermissionError as e:
        return _fs_failure(self, 403, 'upload: outside allowed dirs', e, OUTSIDE)
    except Exception as e:
        # Malformed path (e.g. embedded null byte) — resolve() raises
        # ValueError. Mirror _fs_browse/_fs_file: clean 400, not a dropped
        # connection.
        return _fs_failure(self, 400, 'upload: invalid path', e, BAD_PATH)
    if target_dir.exists() and not target_dir.is_dir():
        return self._send_json(400, {'error': 'target path is not a directory'})

    raw = self.rfile.read(length)
    import email.parser as _ep
    import re as _re
    msg = _ep.BytesParser().parsebytes(
        b'Content-Type: ' + ctype.encode('latin-1', 'replace') + b'\r\n\r\n' + raw)
    if not msg.is_multipart():
        return self._send_json(400, {'error': 'bad multipart body'})

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return _fs_failure(self, 500, 'upload: mkdir failed', e, NO_UPLOAD_DIR)

    saved, errors = [], []
    for part in msg.get_payload():
        raw_name = part_filename(part)
        if raw_name is None:
            continue                       # a form field, not a picked file
        decided = upload_name(raw_name)
        if not decided['name']:
            errors.append({'path': decided['shown'], 'error': decided['refusal']})
            continue
        fname = decided['name']

        def _dest(c, _d=target_dir):
            p = (_d / c).resolve()
            # Defense-in-depth: re-assert the whitelist on the final path even
            # though a sanitized basename can't traverse.
            self._validate_path(str(p))
            return p

        data = part.get_payload(decode=True) or b''
        try:
            # A name already on disk steps aside — never silently replaced,
            # and the step aside is a claim, not a look. See claim_name.
            fd, fname, dest, collided = claim_name(fname, _dest)
        except PermissionError:
            errors.append({'path': fname, 'error': 'outside allowed dirs'})
            continue
        except Exception as e:
            _fs_log('upload: could not claim a name', e)
            errors.append({'path': fname, 'error': NO_UPLOAD_DIR})
            continue
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(data)
            entry = {'path': str(dest), 'name': fname, 'size': len(data)}
            if decided['renamedFrom'] or collided:
                # Whichever name the boss actually picked — pre-sanitize
                # if sanitizing changed it, pre-sidestep otherwise.
                entry['renamedFrom'] = decided['renamedFrom'] or decided['name']
            saved.append(entry)
        except Exception as e:
            _fs_log('upload: could not write file', e)
            errors.append({'path': fname, 'error': NO_UPLOAD_DIR})
    # A refusal is not a server fault, and the all-refused case used to 500
    # while the mixed case returned 200 — the same outcome reported two ways
    # depending on how many other files happened to be in the pick. One
    # answer now: the request was understood and every part is accounted for
    # in `uploaded` or `failed`, so the caller composes one receipt from the
    # whole body instead of a thrown error from the status line.
    return self._send_json(200, {'uploaded': saved, 'count': len(saved),
                                 'dir': str(target_dir),
                                 **({'failed': errors} if errors else {})})

# ---- Working-tree file manager (mkdir / rename / delete) -------------
# All three share FILE_WRITE's posture: open in unrestricted local dev,
# else confined to CAFRESOHQ_ALLOWED_DIRS via _validate_path (resolve +
# .relative_to). They make the container feel like an OS the user owns.
def _fs_mutate_ok(self):
    _unrestricted_local = (_RUNTIME_ENV == 'local' and not _ALLOWED_DIRS_EXPLICIT)
    if not _cafresohq_allowed_dirs and not _unrestricted_local:
        self._send_json(503, {'error': 'CAFRESOHQ_ALLOWED_DIRS not set — file ops disabled'})
        return False
    return True

def _fs_json_body(self):
    length = int(self.headers.get('content-length', 0) or 0)
    try:
        return json.loads(self.rfile.read(length).decode('utf-8') or '{}')
    except Exception:
        return None

def _fs_mkdir(self):
    """POST /fs/mkdir  {path}  — create a folder in the working tree."""
    if not self._fs_mutate_ok():
        return
    req = self._fs_json_body()
    if req is None:
        return self._send_json(400, {'error': 'bad json'})
    raw = (req.get('path') or '').strip()
    if not raw:
        return self._send_json(400, {'error': 'path required'})
    try:
        target = self._validate_path(raw)
    except PermissionError as e:
        return _fs_failure(self, 403, 'mkdir: outside allowed dirs', e, OUTSIDE)
    except Exception as e:
        return _fs_failure(self, 400, 'mkdir: invalid path', e, BAD_PATH)
    if target.exists():
        if target.is_dir():
            return self._send_json(200, {'ok': True, 'path': str(target), 'existed': True})
        return self._send_json(409, {'error': 'a file with that name exists'})
    try:
        target.mkdir(parents=True, exist_ok=True)
    except (NotADirectoryError, FileExistsError) as e:
        return _fs_failure(self, 409, 'mkdir: something in the way', e, IN_THE_WAY)
    except Exception as e:
        return _fs_failure(self, 500, 'mkdir failed', e, NO_MKDIR)
    return self._send_json(200, {'ok': True, 'path': str(target)})

def _respelled(src, dp, typed):
    """`dp` in the capitals the person typed, when it is `src` itself under
    another spelling; else None. Windows hands back the spelling on disk."""
    try:
        want = dp.with_name(os.path.basename(typed.replace('\\', '/').rstrip('/')))
        if (want.name != src.name and want.name.lower() == src.name.lower()
                and want.name not in os.listdir(str(want.parent)) and os.path.samefile(str(src), str(want))):
            return want
    except (OSError, ValueError):       # ValueError: a path with no name in it
        pass
    return None


def _fs_rename(self):
    """POST /fs/rename  {from, to}  — rename/move within the working tree."""
    if not self._fs_mutate_ok():
        return
    req = self._fs_json_body()
    if req is None:
        return self._send_json(400, {'error': 'bad json'})
    src = (req.get('from') or '').strip()
    dst = (req.get('to') or '').strip()
    if not src or not dst:
        return self._send_json(400, {'error': 'from and to required'})
    try:
        sp = self._validate_path(src)
        dp = self._validate_path(dst)
    except PermissionError as e:
        return _fs_failure(self, 403, 'rename: outside allowed dirs', e, OUTSIDE)
    except Exception as e:
        return _fs_failure(self, 400, 'rename: invalid path', e, BAD_PATH)
    # Same dereference trap _fs_delete carries a comment about: _validate_path
    # resolves through symlinks, so `sp` is already the link's REAL
    # destination. Renaming a symlink therefore used to os.replace() the file
    # or directory it POINTS AT — moving the boss's real folder out of its
    # home and leaving the shortcut they actually renamed dangling. Read
    # link-ness off the unresolved, anchored path (no resolve(), so the thing
    # being asked about isn't erased) and move THAT. The link's own location
    # is whitelist-checked separately: `sp` proves only where it points, and
    # a link living OUTSIDE the sandbox must not become movable just because
    # its target happens to sit inside.
    link_src = _workspace_path(src)
    src_is_link = link_src.is_symlink()
    if src_is_link:
        try:
            self._validate_path(str(link_src.parent))
        except PermissionError as e:
            return _fs_failure(self, 403, 'rename: link outside allowed dirs', e, OUTSIDE)
        except Exception as e:
            return _fs_failure(self, 400, 'rename: invalid link path', e, BAD_PATH)
    move_src = link_src if src_is_link else sp
    # A dangling symlink still exists as a link and is still renamable.
    if not sp.exists() and not src_is_link:
        return self._send_json(404, {'error': 'source not found'})
    # Never move a workspace root itself (parallels _fs_delete; matters when
    # more than one allowed dir is configured).
    roots = {str(pathlib.Path(d).resolve()) for d in _cafresohq_allowed_dirs}
    if not src_is_link and str(sp) in roots:
        return self._send_json(403, {'error': 'refusing to move a workspace root'})
    # `dp.exists()` here is a LOOK, not a claim — the same race #337 closed
    # on the upload doors (fs_routes.claim_name) but left standing on this
    # one. Two renames racing onto the same `to` both pass this check, both
    # then os.replace() onto it, and os.replace (rename(2)) never refuses an
    # existing destination — it silently replaces it. Measured against a
    # real running server: twenty concurrent /fs/rename calls, all different
    # sources, one shared `to` — TWO 200s came back, eighteen of the twenty
    # source files were still on disk (so eighteen renames correctly lost
    # the race and got nothing), and `final.txt` held whichever replace ran
    # last. One of the two callers told "ok, moved" had its file quietly
    # thrown away with no error anywhere. Same family as claim_name's own
    # note: a look, a decision made from the look, a write that assumes
    # nothing moved in between.
    #
    # Fix: claim `dp` the same way claim_name claims an upload name —
    # O_CREAT|O_EXCL for a file destination, os.mkdir (equally exclusive)
    # for a directory one — so "is `to` free?" and "`to` is mine now" are
    # the same syscall. POSIX guarantees O_EXCL/mkdir fail on an existing
    # symlink too, dangling or not, so this subsumes the old
    # `dp.is_symlink()` check rather than dropping it. The loser gets
    # FileExistsError and a clean 409; the winner then replaces its own
    # just-claimed placeholder with the real move, which cannot race
    # because nobody else could have claimed `dp` in between.
    is_dir_move = move_src.is_dir() and not move_src.is_symlink()
    # Two cases need no claim, because the move itself is safe. A new spelling
    # of the same name ("notes" to "Notes") on a disk that ignores capitals:
    # `to` exists, but only as the source. And Windows, where os.rename refuses
    # a name that is taken, and nothing can be moved onto a folder, not even
    # the empty one a claim leaves.
    respelled = _respelled(move_src, dp, dst)
    if respelled or os.name == 'nt':
        dp = respelled or dp
        try:
            dp.parent.mkdir(parents=True, exist_ok=True)
            os.rename(str(move_src), str(dp))
        except FileExistsError:
            return self._send_json(409, {'error': 'target already exists'})
        except NotADirectoryError as e:
            return _fs_failure(self, 409, 'rename: something in the way', e, IN_THE_WAY)
        except OSError as e:
            return _fs_failure(self, 500, 'rename failed', e, NO_MOVE)
        return self._send_json(200, {'ok': True, 'from': str(move_src), 'to': str(dp)})
    try:
        dp.parent.mkdir(parents=True, exist_ok=True)
        if is_dir_move:
            dp.mkdir()
        else:
            os.close(os.open(str(dp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
    except FileExistsError:
        return self._send_json(409, {'error': 'target already exists'})
    except OSError as e:
        return _fs_failure(self, 500, 'rename: could not claim destination', e, NO_MOVE)
    try:
        os.replace(str(move_src), str(dp))
    except (NotADirectoryError, FileExistsError) as e:
        self._fs_rename_unclaim(dp, is_dir_move)
        return _fs_failure(self, 409, 'rename: something in the way', e, IN_THE_WAY)
    except Exception as e:
        self._fs_rename_unclaim(dp, is_dir_move)
        return _fs_failure(self, 500, 'rename failed', e, NO_MOVE)
    return self._send_json(200, {'ok': True, 'from': str(move_src), 'to': str(dp)})

def _fs_rename_unclaim(self, dp, is_dir_move):
    """Undo a claimed-but-never-filled destination after the real move
    failed, so a failed rename does not leave a phantom empty file/folder
    behind at `to` (which would then itself falsely win the next claim)."""
    try:
        if is_dir_move:
            dp.rmdir()
        else:
            dp.unlink()
    except OSError:
        pass

def _fs_delete(self):
    """POST /fs/delete  {path}  — delete a file or directory (recursive)."""
    if not self._fs_mutate_ok():
        return
    req = self._fs_json_body()
    if req is None:
        return self._send_json(400, {'error': 'bad json'})
    raw = (req.get('path') or '').strip()
    if not raw:
        return self._send_json(400, {'error': 'path required'})
    try:
        target = self._validate_path(raw)
    except PermissionError as e:
        return _fs_failure(self, 403, 'delete: outside allowed dirs', e, OUTSIDE)
    except Exception as e:
        return _fs_failure(self, 400, 'delete: invalid path', e, BAD_PATH)
    # _validate_path resolves through symlinks (so the whitelist can't be
    # bypassed by one) — which means `target` is already the link's REAL
    # destination, and target.is_symlink() below it can never be True. The
    # link-ness has to be read off the unresolved, anchored path instead
    # (same anchoring _fs_browse/_fs_file/_fs_stat use, just without the
    # resolve() that would erase the very thing being asked about).
    link_path = _workspace_path(raw)
    is_link = link_path.is_symlink()
    # ...and because `target` is the RESOLVED destination, the 403 above proves
    # only where the link POINTS, never where the link itself LIVES. A symlink
    # sitting OUTSIDE the sandbox that happens to point at something inside it
    # therefore sailed through the whitelist and was then unlink()ed at its own
    # out-of-sandbox location — the delete door escaping CAFRESOHQ_ALLOWED_DIRS
    # entirely (e.g. path=/usr/local/bin/node when that link resolves into the
    # workspace). _fs_rename already whitelist-checks the link's own parent for
    # exactly this reason; delete has to as well, or the two mutation doors
    # disagree about where the sandbox ends.
    if is_link:
        try:
            self._validate_path(str(link_path.parent))
        except PermissionError as e:
            return _fs_failure(self, 403, 'delete: link outside allowed dirs', e, OUTSIDE)
        except Exception as e:
            return _fs_failure(self, 400, 'delete: invalid link path', e, BAD_PATH)
    if not target.exists() and not is_link:
        return self._send_json(404, {'error': 'not found'})
    # Never delete an allowed-dir root itself.
    roots = {str(pathlib.Path(d).resolve()) for d in _cafresohq_allowed_dirs}
    if str(target) in roots:
        return self._send_json(403, {'error': 'refusing to delete a workspace root'})
    try:
        # Follow-the-link guard: a symlinked dir is unlinked (remove the
        # link), never rmtree'd (which would wipe the link's target). Using
        # `target` here (the resolved real destination) instead of
        # `link_path` used to unlink the wrong thing whenever is_link was
        # (wrongly) checked on `target` too — see the comment above.
        if target.is_dir() and not is_link:
            shutil.rmtree(str(target))
        else:
            (link_path if is_link else target).unlink()
    except Exception as e:
        return _fs_failure(self, 500, 'delete failed', e, NO_DELETE)
    return self._send_json(200, {'ok': True,
                                 'deleted': str(link_path if is_link else target)})

