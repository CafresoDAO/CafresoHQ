"""The Library: where the office keeps its notes and files.

One folder of Markdown, reached one of three ways: a folder on this machine
(`fs`), Obsidian's own REST plugin (`rest`), or a hosted office's bucket
(`oci`). Everything that reads, writes, searches, renames or links a note goes
through here, and `_vault` answers /vault/* for serve.py's handler.

Which folder, and which way, can change while the office runs, so read
`_vault_root` and `_vault_backend` from this module and never keep a copy.
"""
import bisect
import hashlib
import http.client
import json
import mimetypes
import os
import pathlib
import re
import socket
import ssl
import sys
import threading
import unicodedata
import urllib.parse
import urllib.request

import fs_routes
import job_state

_hq_state_dir = pathlib.Path(os.environ.get('CAFRESOHQ_HQ_STATE_DIR',
                                            os.path.join(os.path.dirname(__file__), 'hq-state')))
_hq_memory_dir = pathlib.Path(os.environ.get('CAFRESOHQ_MEMORY_DIR', str(_hq_state_dir / 'memory')))

# Vault config: env vars at startup, can be re-set at runtime via POST /vault/configure.
# By default CafresoHQ owns a plain Markdown vault under hq-state, so Obsidian is
# optional instead of required for notes to work.
_default_vault_root = _hq_state_dir / 'vault'
# In Cafreso Linux the member's Storage is mounted at ~/Storage, and its Library
# folder is the same one the hosted office files notes into and Obsidian opens
# as a vault. When nothing else is configured, use it, so a note written in any
# of the three shows up in the other two.
try:
    _member_storage = pathlib.Path.home() / 'Storage'
    if _member_storage.is_dir() and os.access(str(_member_storage), os.W_OK):
        _default_vault_root = _member_storage / 'Library'
except Exception:
    pass
_vault_root     = os.environ.get('CAFRESOHQ_VAULT', str(_default_vault_root)).strip()
# Every backend PUT /vault/note can dispatch to.
_VAULT_BACKENDS = ('fs', 'rest', 'oci')
_vault_backend  = os.environ.get('CAFRESOHQ_VAULT_BACKEND', 'fs').strip() or 'fs'
_vault_rest_url = os.environ.get('CAFRESOHQ_OBSIDIAN_URL', 'https://127.0.0.1:27124').strip()
_vault_rest_key = os.environ.get('CAFRESOHQ_OBSIDIAN_KEY', '').strip()

# ── OCI Object Storage vault config (CAFRESOHQ_VAULT_BACKEND=oci) ─────────────
# Used by OCI Fleet containers.  serve.py never reads ~/.oci/config on its own;
# the Container Instance's instance-principal auth or a mounted config file
# provides credentials.  All three vars must be set for OCI vault to work.
_oci_vault_namespace = os.environ.get('OCI_VAULT_NAMESPACE', '').strip()
_oci_vault_bucket    = os.environ.get('OCI_VAULT_BUCKET', 'cafresohq-fleet-vault').strip()
# Prefix isolates this user's objects: e.g. "2vxsx-principal-hash/"
_oci_vault_prefix    = os.environ.get('OCI_VAULT_PREFIX', '').strip()
_oci_client_lock     = threading.Lock()
_oci_client_obj: object = None   # lazy singleton — oci.object_storage.ObjectStorageClient

def _oci_object_client():
    """Lazy-load OCI Object Storage client. Thread-safe. Raises RuntimeError on failure."""
    global _oci_client_obj
    if _oci_client_obj is None:
        with _oci_client_lock:
            if _oci_client_obj is None:
                try:
                    import oci as _oci_sdk  # pip install oci

                    # ── 1. Env-var credentials (preferred inside Container Instances) ──
                    # Fleet-manager passes these at provision time so we don't rely on
                    # instance-principal IMDS, which can hang if IAM policies aren't ready.
                    _ev_tenancy     = os.environ.get('OCI_TENANCY_OCID', '').strip()
                    _ev_user        = os.environ.get('OCI_USER_OCID', '').strip()
                    _ev_fingerprint = os.environ.get('OCI_FINGERPRINT', '').strip()
                    _ev_region      = os.environ.get('OCI_REGION', 'us-ashburn-1').strip()
                    _ev_key_b64     = os.environ.get('OCI_KEY_B64', '').strip()
                    if all([_ev_tenancy, _ev_user, _ev_fingerprint, _ev_key_b64]):
                        import base64 as _b64
                        _cfg = {
                            'tenancy':     _ev_tenancy,
                            'user':        _ev_user,
                            'fingerprint': _ev_fingerprint,
                            'region':      _ev_region,
                            'key_content': _b64.b64decode(_ev_key_b64).decode(),
                        }
                        _oci_sdk.config.validate_config(_cfg)
                        _oci_client_obj = _oci_sdk.object_storage.ObjectStorageClient(_cfg)
                        return _oci_client_obj

                    # ── 2. Config file (~/.oci/config) ───────────────────────────────
                    try:
                        _cfg = _oci_sdk.config.from_file()
                        _oci_client_obj = _oci_sdk.object_storage.ObjectStorageClient(_cfg)
                        return _oci_client_obj
                    except Exception:
                        pass

                    # ── 3. Instance principal (OCI Compute; may be slow to init) ────
                    _cfg = {}
                    signer = _oci_sdk.auth.signers.InstancePrincipalsSecurityTokenSigner()
                    _oci_client_obj = _oci_sdk.object_storage.ObjectStorageClient(
                        config=_cfg, signer=signer)
                except ImportError:
                    raise RuntimeError(
                        'OCI SDK not installed — run: pip install oci  '
                        '(or pip install -r docker/requirements-serve.txt)')
    return _oci_client_obj

def _oci_obj_key(rel: str) -> str:
    """Build the full OCI Object key for a vault-relative path."""
    prefix = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
    return prefix + rel.lstrip('/')


if not os.environ.get('CAFRESOHQ_VAULT'):
    try:
        pathlib.Path(_vault_root).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


# The Library folder picked in Settings outlives a restart. Kept with what the
# start-up settings said then, because a new CAFRESOHQ_VAULT is a newer choice.
# An Obsidian key is a secret and is never written here.
_library_file = _hq_state_dir / 'library.json'
_library_env = [os.environ.get('CAFRESOHQ_VAULT', ''), os.environ.get('CAFRESOHQ_VAULT_BACKEND', '')]


def _library_save():
    try:
        _hq_state_dir.mkdir(parents=True, exist_ok=True)
        job_state.save_json(_library_file, {'env': _library_env, 'root': _vault_root, 'backend': _vault_backend,
                                            'restUrl': _vault_rest_url})
        return ''
    except OSError as e:
        sys.stderr.write('[vault] could not keep the Library folder: %s\n' % e)
        return 'The office will use this until it restarts. It could not save the choice (%s).' % (e.strerror or e)


def _library_load():
    global _vault_root, _vault_backend, _vault_rest_url
    try:
        with open(str(_library_file), 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(doc, dict) or doc.get('env') != _library_env or _vault_backend == 'oci':
        return
    if doc.get('root') and isinstance(doc['root'], str):
        _vault_root = doc['root']
    if doc.get('backend') in ('fs', 'rest'):
        _vault_backend = doc['backend']
    if doc.get('restUrl') and isinstance(doc['restUrl'], str):
        _vault_rest_url = doc['restUrl']


_library_load()


def _clean_vault_root(raw) -> str:
    """Normalize common pasted path forms before validating a local vault."""
    root = str(raw or '').strip()
    while len(root) >= 2 and root[0] == root[-1] and root[0] in ('"', "'"):
        root = root[1:-1].strip()
    if root.lower().startswith('file:'):
        parsed = urllib.parse.urlparse(root)
        if parsed.scheme == 'file':
            path = urllib.parse.unquote(parsed.path or '')
            if parsed.netloc:
                path = f'//{parsed.netloc}{path}'
            if os.name == 'nt' and re.match(r'^/[A-Za-z]:[\\/]', path):
                path = path[1:]
            root = path
    root = os.path.expandvars(os.path.expanduser(root))
    if '%' in root:
        root = urllib.parse.unquote(root)
    return root.strip()


def _obsidian_config_dirs() -> list:
    """Return likely Obsidian desktop config directories for this platform."""
    out = []
    appdata = os.environ.get('APPDATA')
    if appdata:
        out.append(pathlib.Path(appdata) / 'obsidian')
    home = pathlib.Path.home()
    if sys.platform == 'darwin':
        out.append(home / 'Library' / 'Application Support' / 'obsidian')
    else:
        xdg = os.environ.get('XDG_CONFIG_HOME')
        out.append((pathlib.Path(xdg) if xdg else home / '.config') / 'obsidian')
    return out


def _discover_obsidian_vaults() -> list:
    """Read Obsidian's desktop config and return known local vault paths."""
    seen = set()
    vaults = []
    for cfg_dir in _obsidian_config_dirs():
        cfg = cfg_dir / 'obsidian.json'
        if not cfg.is_file():
            continue
        try:
            data = json.loads(cfg.read_text(encoding='utf-8'))
        except Exception:
            continue
        raw_vaults = data.get('vaults') or {}
        if not isinstance(raw_vaults, dict):
            continue
        for vault_id, info in raw_vaults.items():
            if not isinstance(info, dict):
                continue
            raw_path = str(info.get('path') or '').strip()
            if not raw_path:
                continue
            key = os.path.normcase(os.path.abspath(raw_path))
            if key in seen:
                continue
            seen.add(key)
            p = pathlib.Path(raw_path)
            vaults.append({
                'id': str(vault_id),
                'path': raw_path,
                'name': p.name or raw_path,
                'open': bool(info.get('open')),
                'ts': int(info.get('ts') or 0),
                'exists': p.is_dir(),
                'source': str(cfg),
            })
    vaults.sort(key=lambda v: (not v['open'], not v['exists'], -v['ts'], v['name'].lower()))
    return vaults


# Every extension the Library's editor can actually open. One set, read by
# all three doors that answer "what is in the Library" — /vault/list decides
# `isBinary` from it, /vault/search decides what it can read, /vault/file
# decides what it will hand back raw. They disagreed before: the list globbed
# '*.md', search globbed '*.md' plus '*.html', and a boss who uploaded a page
# got a search hit for a file the list said did not exist.
#
# `.html` is on this list because the Library previews it in a sandboxed
# srcDoc iframe with no allow-same-origin (views/vault.jsx HtmlFramePreview),
# never at the office's own origin. `.svg` is deliberately NOT — it is markup
# that can carry script, and its only reader would be an <img> tag.
_VAULT_TEXT_EXT = frozenset({
    '.md', '.markdown', '.txt', '.html', '.htm', '.csv', '.json',
    '.yml', '.yaml', '.xml', '.log', '.base',
})


def _vault_entry(rel: str, mtime: int, size: int) -> dict:
    """One row of /vault/list, for any backend.

    `isBinary` is the flag the Library view reads to decide whether a file
    goes to the editor or to the download door — the view has handled it
    since the encrypted-bridge vault started sending it, and no server
    backend ever did, because no server backend listed anything but '*.md'.

    The extension stays in the title for everything the editor cannot open:
    "q3-board-deck" and "q3-board-deck.pptx" are different promises, and
    only one of them is a deck.
    """
    name = rel.rsplit('/', 1)[-1]
    ext = pathlib.PurePosixPath(name).suffix.lower()
    return {
        'path': rel,
        'title': name[:-3] if ext == '.md' else name,
        'mtime': mtime,
        'size': size,
        'isBinary': ext not in _VAULT_TEXT_EXT,
    }


def _fold_accents(s: str):
    """Lowercased, accent-folded copy of `s`, plus a map from each folded
    index back to the index in `s` it came from.

    The Library holds research in more than one language; 'unicas' has to
    find 'únicas' (and 'investigacion', 'investigación') or the search
    quietly splits the vault by keyboard layout. NFD-decompose per source
    character and drop the combining marks (category Mn); the map is what
    lets the snippet come from the ORIGINAL text, accents intact, instead
    of showing the reader a folded copy of their own note."""
    # Plain ASCII folds one to one, so it goes through in whole runs: a search
    # reads every note, and one character at a time took 2.6s over 5,000.
    if s.isascii():
        return s.lower(), range(len(s))
    out, idx = [], []
    for m in re.finditer(r'[\x00-\x7f]+|[^\x00-\x7f]', s):
        i, run = m.start(), m.group()
        if run.isascii():
            out.append(run.lower())
            idx.extend(range(i, m.end()))
            continue
        for ch in unicodedata.normalize('NFD', run):
            if unicodedata.category(ch) == 'Mn':
                continue
            low = ch.lower()            # a few lowerings expand (e.g. 'İ')
            out.append(low)
            idx.extend([i] * len(low))
    return ''.join(out), idx


def _vault_search_hit(rel: str, text: str, ql: str, query: str):
    """Score one candidate for /vault/search, or None."""
    stem = pathlib.PurePosixPath(rel).stem
    tokens = []
    for word in query.split():
        fw, _ = _fold_accents(word)
        if fw:
            tokens.append(fw)
    if not tokens:
        return None
    ftext, tmap = _fold_accents(text)
    fstem, _ = _fold_accents(stem)
    # The snippet comes from the note, not from the `---` settings block on top
    # of it, unless the block is the only place the word is.
    top = re.match(r'---\r?\n.*?\n---[ \t]*(?:\r?\n|$)', text, re.S)
    body = bisect.bisect_left(tmap, top.end()) if top else 0
    score = 0
    snip_idx, snip_len = -1, 0
    for fq in tokens:
        title_hit = fq in fstem
        count = ftext.count(fq)
        if not (title_hit or count):
            return None  # AND: every word has to show up somewhere
        score += (3 if title_hit else 0) + count
        if count:
            idx = ftext.find(fq, body)
            if idx < 0:
                idx = ftext.find(fq)
            if snip_idx == -1 or (idx < body, idx) < (snip_idx < body, snip_idx):
                snip_idx, snip_len = idx, len(fq)
    snippet = ''
    if snip_idx >= 0:
        o_start = tmap[snip_idx]
        o_end = tmap[snip_idx + snip_len - 1] + 1
        s = max(top.end() if top and snip_idx >= body else 0, o_start - 60)
        e = min(len(text), o_end + 60)
        snippet = ('…' if s > 0 else '') + text[s:e].replace('\n', ' ').strip() + ('…' if e < len(text) else '')
    return {'path': rel, 'title': stem, 'score': score, 'snippet': snippet}


def _vault_rank(hits: list, query: str) -> list:
    """Best first. A note NAMED what was typed comes before notes that merely
    say those words more often: in a full Library, "budget" listed ten long
    notes that mention budgets and never the one called Budget. Then the most
    matches, then by path so the same search always answers in one order."""
    words = [w for w in (_fold_accents(x)[0] for x in query.split()) if w]
    phrase = ' '.join(words)

    def key(h):
        name = _fold_accents(h['title'])[0]
        near = (0 if name == phrase else 1 if phrase in name
                else 2 if all(w in name for w in words) else 3)
        return (near, -h['score'], h['path'])
    return sorted(hits, key=key)


# How many files one listing carries. It was 500 with nothing saying so: the
# Library showed the newest 500 as "All notes", a map click on any other note
# did nothing, and a coworker whose notes were older was told it had none.
_VAULT_LIST_MAX = 20000


def _oci_vault_search(query: str, ql: str, limit: int) -> dict:
    """/vault/search's OCI arm, factored out so it's callable (and testable)
    without a running server — one list_objects call to enumerate the
    bucket's text-like objects, one get_object per candidate, scored with
    the exact same _vault_search_hit the fs arm uses."""
    cli = _oci_object_client()
    prefix = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
    hits = []
    for obj in kg_builder.oci_list_all(
            cli, _oci_vault_namespace, _oci_vault_bucket, prefix, 'name'):
        rel = obj.name[len(prefix):] if prefix else obj.name
        if not rel or rel.endswith('/'):
            continue
        if any(part.startswith('.') for part in rel.split('/')):
            continue
        if pathlib.PurePosixPath(rel).suffix.lower() not in _VAULT_TEXT_EXT:
            # Same deal as the fs arm: an artifact is findable by NAME —
            # no get_object, its bytes are never fetched.
            hit = _vault_search_hit(rel, '', ql, query)
            if hit:
                hits.append(hit)
            continue
        try:
            content = cli.get_object(_oci_vault_namespace, _oci_vault_bucket, obj.name).data.content
        except Exception:
            continue  # listed but unreadable (e.g. raced a delete) — skip, don't fail the whole search
        hit = _vault_search_hit(rel, content.decode('utf-8', 'replace'), ql, query)
        if hit:
            hits.append(hit)
    return {'hits': _vault_rank(hits, query)[:limit], 'total': len(hits)}


# Types a browser can safely render in place. Everything else — decks,
# documents, archives, and anything unrecognised — is handed back as an
# attachment, so a filed .html or .svg can never execute at the office's
# own origin with the office's own cookies.
_VAULT_INLINE_PREFIXES = ('image/', 'audio/', 'video/')


def _vault_inline_ok(mime: str) -> bool:
    if mime == 'image/svg+xml':
        return False
    return mime == 'application/pdf' or mime.startswith(_VAULT_INLINE_PREFIXES)


def _vault_hidden_part(rel: str):
    """The first path segment that would make this file invisible, or None."""
    for part in str(rel or '').replace('\\', '/').split('/'):
        part = part.strip()
        if part in ('', '.', '..'):
            continue
        if part.startswith('.'):
            return part
    return None


def _vault_resolve(rel: str) -> pathlib.Path:
    """Resolve `rel` (e.g. "Daily/2026-04-25.md") under the vault directory with
    traversal protection. Raises ValueError if escape is attempted or unset."""
    if not _vault_root:
        raise ValueError('vault directory not configured')
    root = pathlib.Path(_vault_root).resolve()
    if not root.is_dir():
        raise ValueError(f'vault directory does not exist: {root}')
    rel = rel.lstrip('/').replace('\\', '/')
    # Bare slugs ("Research/topic") are the common case and rely on this default.
    if not re.fullmatch(r'\.(?=[^.]*[A-Za-z])[A-Za-z0-9]{1,8}',
                        pathlib.PurePosixPath(rel).suffix) \
            and not (root / rel).is_file():
        rel += '.md'
    candidate = (root / rel).resolve()
    # Reject anything outside the vault directory.
    try:
        candidate.relative_to(root)
    except ValueError:
        raise ValueError('path escapes vault directory')
    return candidate


def _vault_resolve_dir(rel: str) -> pathlib.Path:
    """_vault_resolve without the '.md' default: the FOLDER spelling of a
    path, same traversal protection. The rename door needs it — an
    extensionless source like "Drawer" otherwise resolves to Drawer.md
    and a whole drawer can never be moved."""
    if not _vault_root:
        raise ValueError('vault directory not configured')
    root = pathlib.Path(_vault_root).resolve()
    if not root.is_dir():
        raise ValueError(f'vault directory does not exist: {root}')
    candidate = (root / rel.lstrip('/').replace('\\', '/')).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise ValueError('path escapes vault directory')
    return candidate


def _vault_rel_out(target, fallback: str = '') -> str:
    """The vault-relative spelling of the path a write door ACTUALLY wrote —
    the receipt half of `_vault_resolve` / `_vault_resolve_dir` / the upload
    door's `claim_name`.

    #415. Every fs write door in this file resolved the caller's string into
    a real path and then answered with the CALLER'S string. Measured on a
    real server with an empty vault:

        PUT /vault/note?path=Research/topic     → {"path": "Research/topic"}
            on disk: Research/topic.md
        PUT /vault/note?path=Notes/Q3 v1.2 plan → {"path": "Notes/Q3 v1.2 plan"}
            on disk: Notes/Q3 v1.2 plan.md
        PUT /vault/note?path=/Deep\\Dir/note     → {"path": "/Deep\\Dir/note"}
            on disk: Deep/Dir/note.md
        POST /vault/upload  README               → {"path": "Up/README"}
            on disk: Up/README.md
        POST /vault/upload  README (again)       → {"path": "Up/README (2)"}
            on disk: Up/README (2).md

    Four independent rewrites live between the ask and the write — the '.md'
    default, the title-with-dots rule ("Q3 v1.2 plan" has suffix ".2 plan"
    and is NOT an extension), leading-slash/backslash normalisation, and the
    upload door's collision sidestep — so "the extension" was never the whole
    of it. Deriving the answer from the path object covers all four and any
    fifth added later, which is why this takes a resolved path rather than
    re-deriving a rule from the string.

    Same move `exporters._vault_binary_path`'s callers already make
    (`rel_out = str(out_path.relative_to(root))`, #180/#401) — one mechanism,
    not two. Falls back to the caller's own string rather than raising or
    returning '': a success body that suddenly has no path at all would be a
    worse answer than the slightly-wrong one this replaces."""
    try:
        root = pathlib.Path(_vault_root).resolve()
        return pathlib.PurePath(target).relative_to(root).as_posix()
    except Exception:
        return fallback


_vault_write_lock = threading.Lock()   # every writer that mutates a note's
                                        # bytes in place (append, whole-body
                                        # write, wikilink backlink rewrite)
                                        # takes this same lock — see
                                        # _vault_rewrite_wikilinks for why a
                                        # tmp-file swap alone isn't enough.


def _vault_append_local(target: pathlib.Path, body) -> None:
    """Append to a note on the fs backend WITHOUT a read-modify-write."""
    data = body.encode('utf-8') if isinstance(body, str) else (body or b'')
    with _vault_write_lock:
        with open(target, 'a+b') as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            sep = b''
            if size:
                fh.seek(size - 1)
                if fh.read(1) != b'\n':
                    sep = b'\n'
            fh.write(sep + data)          # O_APPEND: lands at the real end
            fh.flush()
            os.fsync(fh.fileno())


def _note_hash(raw):
    return hashlib.sha256(raw).hexdigest()[:32]


def _vault_write_local(target: pathlib.Path, body) -> None:
    """PUT /vault/note (mode='write', fs backend) — replace a note's whole body
    without corrupting it if a second write lands at the same moment.
    """
    if target.exists() and not os.access(target, os.W_OK):
        raise PermissionError(13, 'Permission denied', str(target))
    import tempfile as _tf
    data = body.encode('utf-8') if isinstance(body, str) else (body or b'')
    tfd, tmp = _tf.mkstemp(dir=str(target.parent), prefix=f'.{target.name}.', suffix='.tmp')
    try:
        with os.fdopen(tfd, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def _vault_rewrite_wikilinks(src: str, dst: str, stranded=None):
    """After a rename src→dst (fs backend), rewrite inbound [[wikilinks]] across
    every .md in the vault so links follow the file.
    """
    if not _vault_root:
        return (0, 0)
    if stranded is None:
        stranded = []
    root = pathlib.Path(_vault_root).resolve()

    def _variants(rel):
        rel = rel.lstrip('/').replace('\\', '/')
        base = rel.rsplit('/', 1)[-1]
        out = set()
        for n in (rel, base):
            out.add(n)
            if n.lower().endswith('.md'):
                out.add(n[:-3])
            else:
                out.add(n + '.md')
        return out

    def _strip_md(rel):
        rel = rel.lstrip('/').replace('\\', '/')
        return rel[:-3] if rel.lower().endswith('.md') else rel

    old = _variants(src)
    new_path = _strip_md(dst)
    new_base = new_path.rsplit('/', 1)[-1]
    pat = re.compile(r'\[\[([^\]\|#]+)((?:#[^\]\|]*)?(?:\|[^\]]*)?)\]\]')
    # Scheme'd/rooted srcs aren't Library residents and stand as written. Three src
    # spellings — <angle-bracketed>, %-encoded, plain — mirroring the preview
    # renderer and the graph builder. Change together. The replacement wraps a
    # whitespace-bearing destination in <angle brackets>, the one spelling every
    # parser here accepts for it.
    epat = re.compile(r'!\[([^\]]*)\]\((?:<([^>]+)>|([^)\s]+))\)')
    src_rel = src.lstrip('/').replace('\\', '/')
    dst_rel = dst.lstrip('/').replace('\\', '/')
    dst_written = ('<' + dst_rel + '>') if re.search(r'\s', dst_rel) else dst_rel
    links = files = 0
    for p in root.rglob('*.md'):
        try:
            rel_p = p.relative_to(root).as_posix()
        except ValueError:
            rel_p = str(p)
        lossy = False
        try:
            raw_bytes = p.read_bytes()
        except Exception:
            # It can't be opened, so it can't be ruled out either: an
            # unreadable note may be holding the link we came to move.
            stranded.append(rel_p)
            continue
        try:
            text = raw_bytes.decode('utf-8')
        except UnicodeDecodeError:
            # A .md exported from Word or an old latin-1 archive. Decode
            # the graph builder's way to SEE whether the link is in there
            # — but never write that decoding back: it would swap every
            # undecodable byte for U+FFFD and quietly rewrite the boss's
            # accents. Detected here, reported below, left untouched.
            text = raw_bytes.decode('utf-8', 'replace')
            lossy = True
        hits = [0]

        def _sub(m):
            target = m.group(1).strip()
            if target not in old:
                return m.group(0)
            rep = '[[' + ('/' in target and new_path or new_base) + m.group(2) + ']]'
            if rep == m.group(0):
                # a folder move keeps basenames: [[alpha]] matches but
                # doesn't change, and an unchanged link isn't "followed"
                return rep
            hits[0] += 1
            return rep

        def _esub(m):
            written = m.group(2) or m.group(3)
            if urllib.parse.unquote(written) != src_rel:
                return m.group(0)
            hits[0] += 1
            return '![' + m.group(1) + '](' + dst_written + ')'

        out = epat.sub(_esub, pat.sub(_sub, text))
        # A folder move keeps every basename: [[brief]] matches its old
        # variants but rewrites to the identical text. Don't churn the
        # file's mtime — or the receipt's count — for a no-op.
        if hits[0] and out != text:
            if lossy:
                stranded.append(rel_p)
                continue
            # Re-derive against the FRESHEST bytes, under the shared _vault_write_lock,
            # rather than writing back `out` — which was computed from the `text` read
            # moments ago, outside any lock, above.
            with _vault_write_lock:
                try:
                    fresh_bytes = p.read_bytes()
                except Exception:
                    stranded.append(rel_p)
                    continue
                try:
                    fresh_text = fresh_bytes.decode('utf-8')
                except UnicodeDecodeError:
                    # Turned lossy since our first look (someone else
                    # rewrote it with different bytes) — same rule as
                    # above: see it, don't touch it.
                    stranded.append(rel_p)
                    continue
                hits[0] = 0
                fresh_out = epat.sub(_esub, pat.sub(_sub, fresh_text))
                if not hits[0] or fresh_out == fresh_text:
                    # A writer we serialized behind already carried our
                    # change along (or the link is simply gone now) —
                    # nothing left for us to do.
                    continue
                try:
                    _vault_write_local(p, fresh_out)
                except Exception:
                    stranded.append(rel_p)
                    continue
            links += hits[0]
            files += 1
    return (links, files)


def _vault_link_trouble(stranded, error=''):
    """The part of a rename receipt that says what did NOT follow."""
    out = {}
    seen = sorted(set(stranded or []))
    if seen:
        out['linksStranded'] = seen[:50]
    if error:
        out['linksError'] = str(error)[:300]
    return out


# ---- Obsidian Local REST API client -----------------------------------------
def _obsidian_request(method: str, upstream_path: str,
                      body: bytes = None, extra_headers: dict = None,
                      content_type: str = 'application/json',
                      timeout: float = 30):
    """Forward a request to the Obsidian Local REST API plugin. Returns
    (status, headers_list, body_bytes). Raises ValueError if not configured.
    Tolerates self-signed HTTPS certs (the plugin's default).

    `timeout` defaults to the 30s every caller used before it existed. Doors
    where the answer is advisory rather than the work pass something short —
    a reachability probe must never take longer than the thing it advises."""
    if not _vault_rest_url:
        raise ValueError('Obsidian REST URL not configured')
    if not _vault_rest_key:
        raise ValueError('Obsidian REST key not configured')
    parsed = urllib.parse.urlparse(_vault_rest_url)
    is_https = parsed.scheme == 'https'
    host = parsed.hostname or '127.0.0.1'
    port = parsed.port or (27124 if is_https else 27123)
    headers = {
        'Authorization': f'Bearer {_vault_rest_key}',
        'Accept': 'application/json',
    }
    if body is not None:
        headers['Content-Type'] = content_type
    if extra_headers:
        headers.update(extra_headers)
    if is_https:
        ctx = ssl._create_unverified_context()  # plugin uses self-signed cert
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, upstream_path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.getheaders(), resp.read()
    finally:
        conn.close()


# ---- Can a note land? -------------------------------------------------------
# The office's one answer to that, at module scope because more than one door
# needs it and a second copy is how the first one goes stale. GET /vault/status
# publishes it; the night-shift schedule door reads it to decide whether a
# confirmation is the whole truth.
#
# What a boss set up at 9pm can be down at 1am, so this is never the last word
# — night_runner asks again at the run door, and the write itself owns the
# failures no probe can see. It is the earliest honest word, not the final one.

# One sentence for the save door, and it names the screen the run door names.
# Not the same words as night_runner.vault_refused_sentence: nothing has been
# refused here and the schedule IS saved, so a sentence about a failed write
# would be a different kind of lie. Same door, different moment.
NO_VAULT_AT_SAVE = 'no vault to file into yet — check Connections'


def _vault_readiness(probe_timeout: float = 30):
    """What the office knows right now about whether a note can land.

    `probe_timeout` is for doors where this answer is advisory rather than
    the work: the Obsidian probe is a network call, and a save must not wait
    30s to decorate its own confirmation. `unanswered` reports that the probe
    ran out of time rather than came back negative — a caller adding a
    warning must not add one on the strength of a question nobody answered.
    """
    if _vault_backend == 'fs' and _vault_root:
        try:
            pathlib.Path(_vault_root).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    fs_ok = bool(_vault_root) and pathlib.Path(_vault_root).is_dir()
    rest_ok = False
    rest_detail = ''
    unanswered = False
    if _vault_rest_url and _vault_rest_key:
        try:
            s, _h, _b = _obsidian_request('GET', '/', timeout=probe_timeout)
            rest_ok = (s == 200)
            rest_detail = '' if rest_ok else 'http %d' % s
        except (socket.timeout, TimeoutError) as e:
            # Ran out of time, which is not the same fact as "shut". A
            # refused connection comes back instantly and lands below.
            rest_detail, unanswered = str(e)[:120] or 'timed out', True
        except Exception as e:
            rest_detail = str(e)[:120]
    # Presence, not a probe: naming a bucket is this backend's equivalent of
    # the fs arm's is_dir(), and it is what tells a provisioned fleet
    # container apart from one nobody set up. The honest reasons a named
    # bucket still refuses — no SDK, IAM not ready, wrong prefix — come back
    # from the write itself as a 502 that says so. A real reachability probe
    # here would build the OCI client on a polled endpoint and can hang on
    # IMDS (see _oci_object_client), which is a worse answer than an
    # optimistic one.
    oci_ok = bool(_oci_vault_namespace and _oci_vault_bucket)
    # One row per backend PUT /vault/note can dispatch to. Written as a table
    # because the two-arm boolean this replaces silently answered False for
    # 'oci' — a fleet container's vault worked at the write door and read as
    # "no vault" at every door that asks first: the coworker cards, the tool
    # grant, and (since the night-shift pre-flight) every night shift,
    # cancelled before it started. A missing row is still False, so the suite
    # walks the write handler's arms and requires each one to appear here.
    backend_ready = {'fs': fs_ok, 'rest': rest_ok, 'oci': oci_ok}
    return {
        'configured': backend_ready.get(_vault_backend, False),
        'fsExists': fs_ok,
        'restReachable': rest_ok,
        'restDetail': rest_detail,
        'ociBucket': _oci_vault_bucket if oci_ok else '',
        'unanswered': unanswered,
    }


# ---- Obsidian REST: vault adapter -------------------------------------------
def _rest_list_all() -> list:
    """Walk the vault via the REST API. Returns the same shape as the FS
    listing: [{path, title, mtime, size}, ...]."""
    out = []
    def walk(folder: str):
        s, _, body = _obsidian_request('GET', '/vault/' + urllib.parse.quote(folder))
        if s != 200:
            return
        try:
            data = json.loads(body.decode('utf-8'))
        except Exception:
            return
        for entry in data.get('files', []):
            full = (folder + entry).lstrip('/')
            if entry.endswith('/'):
                # Subfolder; skip Obsidian internals
                if entry.lstrip('/').startswith('.'):
                    continue
                walk(full)
            elif not entry.startswith('.'):
                # Plugin's listing doesn't include mtime/size in the simple list;
                # fetch a stat-like via the file endpoint headers if needed. For
                # speed we just stub them. The graph + browse views still work.
                #
                # Attachments included. An Obsidian vault holds its images and
                # PDFs alongside the notes that embed them, and this walk used
                # to drop every one of them — so a boss on the REST backend saw
                # a Library missing exactly the files Obsidian itself shows.
                out.append(_vault_entry(full, 0, 0))
    walk('')
    out.sort(key=lambda f: f['path'])
    return out


# The one sentence a boss gets when Obsidian ANSWERED and the answer was not a
# result list. Kept beside _rest_search because it is only ever that door's
# voice, and worded to the office's §7 shape — what went wrong, then what to do
# about it.
#
# Deliberately DIGIT-FREE and short. The browser runs this string through
# app/floor.jsx's officeCause (via views/vault.jsx's `snag`) before it reaches
# the toast, and that table owns bare numbers: a sentence carrying "404" is
# rewritten to "the office couldn't find that — it may have been moved or
# renamed" (the wrong subject and the wrong advice), and one carrying "503"
# becomes "the office ran into trouble" about a program that is not the office.
# cleanCause also caps the line at 90 characters including the `obsidian: `
# prefix the door adds, so anything longer is truncated mid-advice.
def _obsidian_search_refusal(status: int, unparseable: bool = False) -> str:
    if unparseable:
        return 'its reply was not a result list — that address may not be its REST API'
    if status in (401, 403):
        return 'it turned down the API key — copy it again from its Local REST API settings'
    if status == 404:
        return 'no search endpoint at that address — its Local REST API plugin may be off'
    return 'it answered with an error instead of results — check it is still running'


def _obsidian_refusal(status: int) -> str:
    if status in (401, 403):
        return 'it turned down the API key — copy it again from its Local REST API settings'
    if status == 404:
        return 'that note is not there — it may have been renamed or moved'
    if status in (400, 405, 409, 415):
        return 'it would not accept that note — check the name, then try again'
    return 'it answered with an error instead of the note — check it is still running'


def _log_upstream(where: str, status: int, body: bytes) -> None:
    """Keep the diagnostic, move it off the boss's screen."""
    try:
        text = body[:300].decode('utf-8', 'replace') if body else ''
        k = (_vault_rest_key or '').strip()
        if len(k) >= 8:
            text = text.replace(k, '<redacted>')
        sys.stderr.write('[vault] %s: obsidian answered %s — %s\n'
                         % (where, status, ' '.join(text.split())))
    except Exception:
        pass    # a log line may never be the reason a request fails


def _rest_search(query: str, limit: int = 10) -> list:
    """Search the vault through Obsidian's Local REST API."""
    qs = urllib.parse.urlencode({'query': query, 'contextLength': 120})
    s, _, body = _obsidian_request('GET', '/search/simple/?' + qs)
    if s != 200:
        raise RuntimeError(_obsidian_search_refusal(s))
    try:
        data = json.loads(body.decode('utf-8'))
    except Exception:
        raise RuntimeError(_obsidian_search_refusal(s, unparseable=True))
    # Valid JSON that is not a result LIST is the same failure one step later:
    # `data[:limit]` on a dict raises TypeError, which the door would have
    # relayed as `obsidian: unhashable type: 'slice'` — a raw dump §7 forbids.
    if not isinstance(data, list):
        raise RuntimeError(_obsidian_search_refusal(s, unparseable=True))
    hits = []
    for r in data[:limit]:
        filename = r.get('filename') or r.get('path') or ''
        matches = r.get('matches', [])
        snippet = matches[0].get('context', '') if matches else ''
        hits.append({
            'path': filename,
            'title': pathlib.PurePosixPath(filename).stem,
            'score': r.get('score', len(matches)),
            'snippet': snippet.replace('\n', ' ').strip(),
        })
    return hits


# ---- Graph extraction (works for both backends) -----------------------------
# ---- Knowledge-graph builder (extracted) ------------------------------------
# The vault concept-graph builders live in kg_builder.py now. init() hands it
# the runtime-mutable config as callables (the vault root can be changed from
# the UI's vault settings, so a snapshot would go stale).
import kg_builder
from kg_builder import _build_graph_fs_cached, _build_graph_rest, _build_graph_oci_cached
kg_builder.init(vault_root=lambda: _vault_root,
                state_dir=lambda: _hq_state_dir,
                memory_dir=lambda: _hq_memory_dir,
                obsidian_request=_obsidian_request,
                oci_client=_oci_object_client,
                oci_namespace=lambda: _oci_vault_namespace,
                oci_bucket=lambda: _oci_vault_bucket,
                oci_prefix=lambda: _oci_vault_prefix)


# ── /vault/* ──────────────────────────────────────────────────────────────────
def _vault(self, method):
    global _vault_root, _vault_backend, _vault_rest_url, _vault_rest_key
    url = urllib.parse.urlparse(self.path)
    path = url.path
    qs = urllib.parse.parse_qs(url.query)

    # ---------- Status ----------
    if path == '/vault/status' and method == 'GET':
        v = _vault_readiness()
        return self._send_json(200, {
            'configured': v['configured'],
            'backend': _vault_backend,
            'root': _vault_root,
            'defaultRoot': str(_default_vault_root),
            'restUrl': _vault_rest_url,
            'restKey': '••••' if _vault_rest_key else '',
            'fsExists': v['fsExists'],
            'restReachable': v['restReachable'],
            'restDetail': v['restDetail'],
            'ociBucket': v['ociBucket'],
            # Legacy field for older clients.
            'exists': v['configured'],
        })

    # ---------- Discover local vaults ----------
    if path == '/vault/discover' and method == 'GET':
        return self._send_json(200, {
            'defaultRoot': str(_default_vault_root),
            'vaults': _discover_obsidian_vaults(),
        })

    # ---------- Opaque-blob vault (zero-knowledge / vetKeys) ----------
    # Stores client-encrypted ciphertext blobs identified by hex IDs.
    # The container has zero visibility into contents — it's an
    # untrusted blob store from the client's perspective. Used by the
    # SvelteKit /vault route with vetKeys-derived AES-GCM encryption.
    #
    #   PUT    /vault/blob/<id>   body=<base64 ciphertext>
    #   GET    /vault/blob/<id>   → base64 ciphertext (text/plain)
    #   DELETE /vault/blob/<id>
    #
    # IDs are accepted if they match [a-f0-9]{16,64} OR the literal
    # 'index' alias. No directory hierarchy — flat blob namespace.
    if path.startswith('/vault/blob/'):
        blob_id = path[len('/vault/blob/'):]
        # Strict ID validation: hex chars only (max 64 = SHA-256 length).
        # Rejects any path traversal, slashes, or shell metacharacters.
        if not re.match(r'^[A-Za-z0-9_-]{1,64}$', blob_id):
            return self._send_json(400, {'error': 'invalid blob id'})

        # OCI backend: blobs live under <user-prefix>/blobs/<id>.bin
        if _vault_backend == 'oci':
            if not (_oci_vault_namespace and _oci_vault_bucket):
                return self._send_json(503, {'error': 'OCI vault not configured'})
            cli = _oci_object_client()
            key = _oci_obj_key('blobs/' + blob_id + '.bin')
            if method == 'PUT':
                length = int(self.headers.get('content-length', 0) or 0)
                if length == 0:
                    return self._send_json(400, {'error': 'empty blob'})
                if length > 300 * 1024 * 1024:  # 300 MB cap per blob
                    return self._send_json(413, {'error': 'blob too large (max 300 MB)'})
                body = self.rfile.read(length)
                try:
                    cli.put_object(_oci_vault_namespace, _oci_vault_bucket, key, body,
                                   content_type='application/octet-stream')
                except Exception as e:
                    return self._send_json(502, {'error': f'oci put: {e}'})
                return self._send_json(200, {'id': blob_id, 'size': len(body)})
            if method == 'GET':
                try:
                    resp = cli.get_object(_oci_vault_namespace, _oci_vault_bucket, key)
                    body = resp.data.content
                except Exception as e:
                    err = str(e)
                    if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                        return self._send_json(404, {'error': 'not found'})
                    return self._send_json(502, {'error': f'oci get: {e}'})
                self.send_response(200)
                self.send_header('content-type', 'application/octet-stream')
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                return
            if method == 'DELETE':
                try:
                    cli.delete_object(_oci_vault_namespace, _oci_vault_bucket, key)
                except Exception as e:
                    err = str(e)
                    if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                        return self._send_json(404, {'error': 'not found'})
                    return self._send_json(502, {'error': f'oci delete: {e}'})
                return self._send_json(200, {'id': blob_id, 'deleted': True})
            return self._send_json(405, {'error': 'method not allowed'})

        # FS backend: blobs live under <vault_root>/.blobs/<id>.bin
        if _vault_root:
            root = pathlib.Path(_vault_root).resolve()
            blob_dir = root / '.blobs'
            try: blob_dir.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                return self._send_json(500, {'error': f'cannot create blob dir: {e}'})
            blob_path = blob_dir / (blob_id + '.bin')
            # Defense in depth: confirm the resolved path is still under the dir.
            try:
                blob_path.resolve().relative_to(blob_dir.resolve())
            except ValueError:
                return self._send_json(400, {'error': 'invalid blob path'})

            if method == 'PUT':
                length = int(self.headers.get('content-length', 0) or 0)
                if length == 0:
                    return self._send_json(400, {'error': 'empty blob'})
                if length > 25 * 1024 * 1024:
                    return self._send_json(413, {'error': 'blob too large (max 25 MB)'})
                body = self.rfile.read(length)
                try:
                    blob_path.write_bytes(body)
                except OSError as e:
                    return self._send_json(500, {'error': str(e)})
                return self._send_json(200, {'id': blob_id, 'size': len(body)})
            if method == 'GET':
                if not blob_path.exists():
                    return self._send_json(404, {'error': 'not found'})
                try:
                    body = blob_path.read_bytes()
                except OSError as e:
                    return self._send_json(500, {'error': str(e)})
                self.send_response(200)
                self.send_header('content-type', 'application/octet-stream')
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                return
            if method == 'DELETE':
                if not blob_path.exists():
                    return self._send_json(404, {'error': 'not found'})
                try: blob_path.unlink()
                except OSError as e:
                    return self._send_json(500, {'error': str(e)})
                return self._send_json(200, {'id': blob_id, 'deleted': True})
            return self._send_json(405, {'error': 'method not allowed'})

        return self._send_json(503, {'error': 'no vault backend configured'})

    # ---------- Configure ----------
    if path == '/vault/configure' and method == 'POST':
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        # Update only what was sent so partial PATCH-style works.
        if 'root' in body:
            root = _clean_vault_root(body.get('root'))
            if root:
                try:
                    root = str(pathlib.Path(root).resolve())
                except OSError as e:
                    return self._send_json(400, {'error': f'invalid directory path: {e}'})
            if root and pathlib.Path(root) == _default_vault_root.resolve():
                try:
                    pathlib.Path(root).mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    return self._send_json(500, {'error': f'could not create default vault: {e}'})
            if root and not pathlib.Path(root).is_dir():
                return self._send_json(400, {'error': f'not a directory: {root}'})
            _vault_root = root
        if 'backend' in body:
            bk = (body.get('backend') or 'fs').strip()
            if bk not in _VAULT_BACKENDS:
                return self._send_json(400, {'error': f'bad backend: {bk}'})
            # 'oci' is provisioned, not typed: the bucket and namespace
            # arrive as env on a fleet container and there is no field
            # here that could invent them. Accepting it anyway would let
            # a laptop office select a backend it can never write to —
            # so the door only opens for an office that has the config,
            # and says where the config lives when it doesn't. Without
            # this arm a fleet boss who pressed LOCAL DIRECTORY once had
            # no way back short of restarting the container.
            if bk == 'oci' and not (_oci_vault_namespace and _oci_vault_bucket):
                return self._send_json(400, {'error':
                    'this office has no fleet storage — OCI_VAULT_NAMESPACE '
                    'and OCI_VAULT_BUCKET are set when the office is '
                    'set up, not from this screen'})
            _vault_backend = bk
        if 'restUrl' in body:
            _vault_rest_url = (body.get('restUrl') or '').strip()
        if 'restKey' in body and body['restKey']:  # ignore empty string (preserves existing)
            _vault_rest_key = body['restKey'].strip()
        warning = _library_save()
        return self._send_json(200, {
            **({'warning': warning} if warning else {}),
            'backend': _vault_backend,
            'root': _vault_root,
            'defaultRoot': str(_default_vault_root),
            'restUrl': _vault_rest_url,
            'restKey': '••••' if _vault_rest_key else '',
        })

    # Routes from here require a configured backend. One arm per backend
    # PUT /vault/note can dispatch to — the `else` this replaces asked
    # every non-rest backend for a `_vault_root`, which is the wrong
    # question on oci: a fully provisioned fleet office would have been
    # turned away over a local folder it never writes to. It only ever
    # passed because CAFRESOHQ_VAULT defaults to a path; an office
    # started with it blank was one env var from a 503 on a good bucket.
    if _vault_backend == 'rest':
        if not (_vault_rest_url and _vault_rest_key):
            return self._send_json(503, {'error': 'Obsidian REST not configured (URL + API key)'})
    elif _vault_backend == 'oci':
        if not (_oci_vault_namespace and _oci_vault_bucket):
            return self._send_json(503, {'error':
                'fleet storage not configured — OCI_VAULT_NAMESPACE and '
                'OCI_VAULT_BUCKET are set when the office is set up'})
    else:
        if not _vault_root:
            return self._send_json(503, {'error': 'vault not configured — POST /vault/configure {"root": "..."}'})

    # ---------- List ----------
    if path == '/vault/list' and method == 'GET':
        if _vault_backend == 'rest':
            try:
                files = _rest_list_all()
                return self._send_json(200, {'files': files[:_VAULT_LIST_MAX],
                                             'total': len(files)})
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
        if _vault_backend == 'oci':
            try:
                cli = _oci_object_client()
                prefix = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
                files = []
                for obj in kg_builder.oci_list_all(
                        cli, _oci_vault_namespace, _oci_vault_bucket,
                        prefix, 'name,size,timeModified'):
                    rel = obj.name[len(prefix):]  # strip user prefix
                    if not rel or rel.endswith('/'):
                        continue
                    if any(part.startswith('.') for part in rel.split('/')):
                        continue
                    mtime = 0
                    if obj.time_modified:
                        try: mtime = int(obj.time_modified.timestamp() * 1000)
                        except Exception: pass
                    files.append(_vault_entry(rel, mtime, obj.size or 0))
                files.sort(key=lambda f: f['mtime'], reverse=True)
                return self._send_json(200, {'files': files[:_VAULT_LIST_MAX],
                                             'total': len(files)})
            except Exception as e:
                return self._send_json(502, {'error': f'oci: {e}'})
        root = pathlib.Path(_vault_root).resolve()
        files = []
        # Everything filed, not just '*.md'. The 📤 button on this very
        # screen is titled "Upload files into the Library", takes any file
        # a boss picks, writes it into this folder and reports "Filed N
        # files in the Library" — and then this listing was the room those
        # files were filed into. A deck, a PDF and a chart went in through
        # the front door and the Library showed two folders and nothing
        # else. §3.6 calls this surface the cabinet; a cabinet that hides
        # what you put in it is not one.
        for rel, st in kg_builder.vault_walk(root):
            files.append(_vault_entry(rel, int(st.st_mtime * 1000), st.st_size))
        files.sort(key=lambda f: f['mtime'], reverse=True)
        return self._send_json(200, {'files': files[:_VAULT_LIST_MAX],
                                             'total': len(files)})

    # ---------- Read ----------
    if path == '/vault/note' and method == 'GET':
        rel = qs.get('path', [''])[0]
        if _vault_backend == 'rest':
            try:
                s, hdrs, body = _obsidian_request(
                    'GET', '/vault/' + urllib.parse.quote(rel),
                    extra_headers={'Accept': 'text/markdown'})
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
            if s == 404:
                return self._send_json(404, {'error': 'not found'})
            if s != 200:
                _log_upstream('GET /vault/note', s, body)
                return self._send_json(s, {'error': _obsidian_refusal(s)})
            self.send_response(200)
            self.send_header('content-type', 'text/markdown; charset=utf-8')
            self.end_headers()
            try: self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
            return
        if _vault_backend == 'oci':
            try:
                cli = _oci_object_client()
                resp = cli.get_object(_oci_vault_namespace, _oci_vault_bucket, _oci_obj_key(rel))
                content = resp.data.content
                self.send_response(200)
                self.send_header('content-type', 'text/markdown; charset=utf-8')
                self.end_headers()
                try: self.wfile.write(content)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
                return
            except Exception as e:
                err = str(e)
                if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                    return self._send_json(404, {'error': 'not found'})
                return self._send_json(502, {'error': f'oci: {e}'})
        try:
            target = _vault_resolve(rel)
        except ValueError as e:
            return self._send_json(400, {'error': str(e)})
        if not target.exists():
            return self._send_json(404, {'error': 'not found'})
        try:
            raw = target.read_bytes()
            text = raw.decode('utf-8').replace('\r\n', '\n')
        except UnicodeDecodeError:
            # The editor's door, asked for a deck.
            return self._send_json(415, {
                'error': 'not a text file — open it from the Library, '
                         'or download it',
                'download': '/vault/file?path=' + urllib.parse.quote(rel),
            })
        except Exception as e:
            return self._send_json(500, {'error': str(e)})
        self.send_response(200)
        self.send_header('content-type', 'text/markdown; charset=utf-8')
        self.send_header('X-Note-Hash', _note_hash(raw))
        self.end_headers()
        try: self.wfile.write(text.encode('utf-8'))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
        return

    # ---------- Raw file (the door for everything the editor can't open) --
    # A deck, a PDF, a chart. Before this the Library could accept one,
    # confirm it, and then had nowhere at all to send the boss — the
    # closest thing to a door was a notice telling them to go and look on
    # another website. §7: every honest sentence needs a way forward, and
    # "we can't show this here" is only honest with a door beside it.
    if path == '/vault/file' and method == 'GET':
        rel = (qs.get('path', [''])[0] or '').strip()
        if not rel:
            return self._send_json(400, {'error': 'missing path'})
        name = rel.rsplit('/', 1)[-1]
        try:
            if _vault_backend == 'rest':
                s, _h, data = _obsidian_request(
                    'GET', '/vault/' + urllib.parse.quote(rel),
                    extra_headers={'Accept': 'application/octet-stream'})
                if s == 404:
                    return self._send_json(404, {'error': 'not found'})
                if s != 200:
                    _log_upstream('GET /vault/file', s, data)
                    return self._send_json(s, {'error': _obsidian_refusal(s)})
            elif _vault_backend == 'oci':
                cli = _oci_object_client()
                data = cli.get_object(_oci_vault_namespace, _oci_vault_bucket,
                                      _oci_obj_key(rel)).data.content
            else:
                try:
                    target = _vault_resolve(rel)
                except ValueError as e:
                    return self._send_json(400, {'error': str(e)})
                if not target.is_file():
                    return self._send_json(404, {'error': 'not found'})
                data = target.read_bytes()
        except Exception as e:
            err = str(e)
            if '404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err:
                return self._send_json(404, {'error': 'not found'})
            return self._send_json(502, {'error': f'{_vault_backend}: {e}'})
        mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
        self.send_response(200)
        self.send_header('content-type', mime)
        self.send_header('content-length', str(len(data)))
        # An .html or .svg a coworker wrote is markup this office did not
        # author, and this route serves it from the office's own origin.
        # Attachment + nosniff + a sandbox policy means the browser saves
        # it instead of running it here; the Library's own page preview
        # (sandboxed srcDoc, no allow-same-origin) is where pages render.
        disp = 'inline' if _vault_inline_ok(mime) else 'attachment'
        self.send_header('content-disposition', fs_routes.disposition(disp, name))
        self.send_header('x-content-type-options', 'nosniff')
        self.send_header('content-security-policy', 'sandbox')
        self.end_headers()
        try: self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
        return

    # ---------- Write/Append ----------
    if path == '/vault/note' and method == 'PUT':
        rel = qs.get('path', [''])[0]
        mode = qs.get('mode', ['write'])[0]
        length = int(self.headers.get('content-length', 0) or 0)
        body = self.rfile.read(length).decode('utf-8') if length else ''
        if not rel.strip().strip('/\\'):
            return self._send_json(400, {'error': 'that note has no name'})
        # Before any backend: a dotted path would be filed and then never listed again,
        # on every backend this door has.
        hidden = _vault_hidden_part(rel)
        if hidden:
            return self._send_json(400, {
                'error': 'hidden files are not accepted — the Library '
                         f'never lists anything under "{hidden}". Drop '
                         'the leading dot to file this where it can be '
                         'seen.'})
        if _vault_backend == 'rest':
            # PUT replaces, POST appends.
            http_method = 'POST' if mode == 'append' else 'PUT'
            try:
                s, _h, resp = _obsidian_request(
                    http_method, '/vault/' + urllib.parse.quote(rel),
                    body=body.encode('utf-8'), content_type='text/markdown')
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
            if s not in (200, 204):
                _log_upstream('PUT /vault/note', s, resp)
                return self._send_json(s, {'error': _obsidian_refusal(s)})
            return self._send_json(200, {'path': rel, 'mode': mode, 'backend': 'rest'})
        if _vault_backend == 'oci':
            try:
                cli = _oci_object_client()
                key = _oci_obj_key(rel)
                content = body
                if mode == 'append':
                    # An append on a bucket has to read the note before it can write it back. A read
                    # that FAILED is not a note that isn't there.
                    try:
                        existing = cli.get_object(
                            _oci_vault_namespace, _oci_vault_bucket, key).data.content
                        existing_text = existing.decode('utf-8', 'replace')
                        sep = '' if existing_text.endswith('\n') else '\n'
                        content = existing_text + sep + body
                    except Exception as e:
                        err = str(e)
                        if not ('404' in err or 'NoSuchKey' in err
                                or 'ObjectNotFound' in err):
                            return self._send_json(502, {
                                'error': f'oci: {e}',
                                'hint': 'could not read the note to append '
                                        'to it — nothing was written, so '
                                        'the note is untouched; retry',
                            })
                        # genuinely not there yet — treat as write
                encoded = content.encode('utf-8') if isinstance(content, str) else content
                cli.put_object(_oci_vault_namespace, _oci_vault_bucket, key,
                               put_object_body=encoded)
                _pfx = (_oci_vault_prefix.rstrip('/') + '/') if _oci_vault_prefix else ''
                return self._send_json(200, {
                    'path': key[len(_pfx):] if key.startswith(_pfx) else key,
                    'mode': mode,
                    'size': len(encoded), 'backend': 'oci'})
            except Exception as e:
                return self._send_json(502, {'error': f'oci: {e}'})
        try:
            target = _vault_resolve(rel)
        except ValueError as e:
            return self._send_json(400, {'error': str(e)})
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if mode == 'append':
                # Not read-then-write: see _vault_append_local. It also
                # creates a missing note, so the old `and target.exists()`
                # check-then-act (two coworkers, one first append) is gone
                # with it.
                _vault_append_local(target, body)
            else:
                # Shares _vault_write_lock with _vault_append_local and
                # _vault_rewrite_wikilinks's re-derive step: a plain whole-body PUT has no read
                # to race, but it still must not land its write in the middle of a rename's
                # read-fresh-then-write pair on the SAME note — see the comment in
                # _vault_rewrite_wikilinks for the corruption that gap produced.
                was = qs.get('was', [''])[0]
                with _vault_write_lock:
                    if was and target.is_file():
                        now = target.read_bytes()
                        if _note_hash(now) != was and now != body.encode('utf-8'):
                            return self._send_json(409, {
                                'error': 'this note was changed by someone else while you had it open',
                                'hash': _note_hash(now)})
                    _vault_write_local(target, body)
        except Exception as e:
            # #407, measured: a vault folder the office cannot write to
            # answered `[Errno 13] Permission denied: '/Users/…/vault/
            # .x.md.95ug1cbf.tmp'` — an errno the boss cannot act on and
            # an absolute path naming a temp file that no longer exists.
            sys.stderr.write('[vault] PUT /vault/note %s: %s\n' % (rel, e))
            return self._send_json(500, {'error': 'the note could not be saved — '
                                                  'check the vault folder is writable'})
        # VAULT_NEW/VAULT_APPEND carry this out on _ctx.meta.filedAs the way the export
        # tools already do, so task.artifactPath, the out-tray's "open the latest" and
        # the on-chain receipt's title all name a file the Library listing actually
        # holds.
        return self._send_json(200, {'path': _vault_rel_out(target, rel),
                                     'mode': mode,
                                     'hash': _note_hash(target.read_bytes()),
                                     'size': target.stat().st_size})

    # ---------- Delete ----------
    if path == '/vault/note' and method == 'DELETE':
        rel = qs.get('path', [''])[0]
        if _vault_backend == 'rest':
            try:
                s, _h, resp = _obsidian_request('DELETE', '/vault/' + urllib.parse.quote(rel))
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
            if s not in (200, 204):
                _log_upstream('DELETE /vault/note', s, resp)
                return self._send_json(s, {'error': _obsidian_refusal(s)})
            return self._send_json(200, {'deleted': rel})
        if _vault_backend == 'oci':
            try:
                cli = _oci_object_client()
                cli.delete_object(_oci_vault_namespace, _oci_vault_bucket, _oci_obj_key(rel))
            except Exception as e:
                # A boss deletes a note, the Library still has it, and the response they got
                # said it worked.
                err = str(e)
                if not ('404' in err or 'NoSuchKey' in err or 'ObjectNotFound' in err):
                    return self._send_json(502, {'error': f'oci: {e}'})
                # 404 on delete is fine — already gone, same idempotent
                # semantics as the local-fs branch below (no-op success
                # when target.exists() is already false).
            return self._send_json(200, {'deleted': rel, 'backend': 'oci'})
        try:
            target = _vault_resolve(rel)
        except ValueError as e:
            return self._send_json(400, {'error': str(e)})
        if target.exists():
            try: target.unlink()
            except Exception as e: return self._send_json(500, {'error': str(e)})
        return self._send_json(200, {'deleted': rel})

    # ---------- Rename / move ----------
    if path == '/vault/rename' and method == 'POST':
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            req = json.loads(self.rfile.read(length) or b'{}')
        except Exception:
            return self._send_json(400, {'error': 'bad json'})
        src = str(req.get('from', '')).strip()
        dst = str(req.get('to', '')).strip()
        if not src or not dst:
            return self._send_json(400, {'error': 'need from + to'})
        # A dotted SOURCE stays movable — that is the rescue path for a file already
        # filed in the dark; refusing it would trap the file there forever.
        hidden = _vault_hidden_part(dst)
        if hidden:
            return self._send_json(400, {
                'error': 'hidden destinations are not accepted — the '
                         f'Library never lists anything under "{hidden}", '
                         'so the note would vanish from every list. Drop '
                         'the leading dot.'})
        if _vault_backend == 'rest':
            # Obsidian REST has no native move: copy then delete.
            try:
                s, _h, body = _obsidian_request('GET', '/vault/' + urllib.parse.quote(src))
                if s != 200:
                    return self._send_json(404, {'error': f'source not found ({s})'})
                s2, _h2, resp = _obsidian_request(
                    'PUT', '/vault/' + urllib.parse.quote(dst),
                    body=body, content_type='text/markdown')
                if s2 not in (200, 204):
                    _log_upstream('POST /vault/rename', s2, resp)
                    return self._send_json(s2, {'error': _obsidian_refusal(s2)})
                _obsidian_request('DELETE', '/vault/' + urllib.parse.quote(src))
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
            return self._send_json(200, {'from': src, 'to': dst, 'backend': 'rest'})
        if _vault_backend == 'oci':
            try:
                cli = _oci_object_client()
                data = cli.get_object(_oci_vault_namespace, _oci_vault_bucket,
                                      _oci_obj_key(src)).data.content
                cli.put_object(_oci_vault_namespace, _oci_vault_bucket,
                               _oci_obj_key(dst), put_object_body=data)
                cli.delete_object(_oci_vault_namespace, _oci_vault_bucket, _oci_obj_key(src))
            except Exception as e:
                return self._send_json(502, {'error': f'oci: {e}'})
            return self._send_json(200, {'from': src, 'to': dst, 'backend': 'oci'})
        try:
            s_path = _vault_resolve(src)
            # An extensionless source that isn't a note but IS a folder
            # means the whole drawer is moving. A note named exactly
            # like the folder still wins — existing behavior.
            if (not s_path.exists()
                    and not pathlib.PurePosixPath(src.strip('/')).suffix):
                s_dir = _vault_resolve_dir(src)
                if s_dir.is_dir():
                    s_path = s_dir
            d_path = (_vault_resolve_dir(dst) if s_path.is_dir()
                      else _vault_resolve(dst))
        except ValueError as e:
            return self._send_json(400, {'error': str(e)})
        if not s_path.exists():
            return self._send_json(404, {'error': 'source not found'})
        # "Something answers to that name" is not "a second note lives
        # there". On macOS/APFS and on Windows the filesystem opens
        # names case-insensitively, so a bare exists() was true for
        # every case-variant of the SOURCE — and the single most
        # ordinary edit this door gets (the ✎ prompt is pre-filled
        # with the note's own path, so people fix a capital letter)
        # came back 409 "target already exists", naming the note
        # itself as the obstacle. The note kept the wrong title
        # forever. Ask whether the destination is a DIFFERENT file;
        # os.replace does a case-only rename correctly once let past.
        # A symlink is its own directory entry even when it points
        # here, so it still counts as occupied.
        if d_path.exists():
            same = False
            if not d_path.is_symlink():
                try:
                    same = os.path.samefile(str(s_path), str(d_path))
                except OSError:
                    same = False
            if not same:
                return self._send_json(409, {'error': 'target already exists'})
            # Windows resolves a name to the spelling on disk, so the new
            # capitals were gone before the move. Put them back.
            typed = pathlib.PurePosixPath(dst.replace('\\', '/').strip('/')).name
            for name in (typed, typed + '.md'):
                if name.lower() == d_path.name.lower():
                    d_path = d_path.with_name(name)
        # As text: to Windows "drawer" and "Drawer" are the same path.
        if s_path.is_dir() and (str(d_path) == str(s_path)
                                or s_path in d_path.parents):
            # refuse before mkdir plants the target INSIDE the source
            # and os.replace fails halfway
            return self._send_json(
                400, {'error': 'cannot move a folder into itself'})
        try:
            d_path.parent.mkdir(parents=True, exist_ok=True)
            # On Windows only rename can move a folder to its own name.
            (os.rename if s_path.is_dir() else os.replace)(str(s_path), str(d_path))
        except Exception as e:
            sys.stderr.write('[vault] POST /vault/rename %s: %s\n' % (src, e))
            return self._send_json(500, {'error': 'that note could not be moved — '
                                                  'check the vault folder is writable'})
        # Follow the rename through every inbound [[wikilink]] (fs
        # backend only — the shipping default). Without this, renaming
        # a linked note silently broke every link to it: the graph
        # edge vanished and the linking notes kept a dead target.
        # Matches [[old]], [[old|alias]] and [[old#heading]] where old
        # is the source's basename or vault-relative path, .md or not;
        # the replacement keeps the link's own style (path links stay
        # path links, basename links stay basenames).
        rewritten = files_touched = 0
        # Every note that still points at the old name after this pass.
        # The move is done and stands; a link that could not follow it
        # is the boss's to fix, so it is named, not swallowed (#347).
        stranded = []
        link_error = ''
        if d_path.is_dir():
            # A whole drawer moved: every file inside changed its vault
            # path at once, so the rewrite runs once per moved file —
            # path links ([[Research/brief]], ![](Research/chart.png))
            # follow; basename links were never folder-bound and the
            # identity guard above leaves them untouched.
            moved = 0
            s_rel = src.strip('/').replace('\\', '/')
            d_rel = dst.strip('/').replace('\\', '/')
            for f in sorted(d_path.rglob('*')):
                if not f.is_file():
                    continue
                tail = f.relative_to(d_path).as_posix()
                moved += 1
                try:
                    r2, t2 = _vault_rewrite_wikilinks(
                        s_rel + '/' + tail, d_rel + '/' + tail, stranded)
                    rewritten += r2
                    files_touched += t2
                except Exception as e:
                    # the move itself already succeeded — but the pass
                    # that keeps links pointing at it did not
                    link_error = str(e)
            # Resolved, not asked-for (#415): `from` names the drawer that
            # was there, `to` the drawer that is there now.
            return self._send_json(200, {'from': _vault_rel_out(s_path, src),
                                         'to': _vault_rel_out(d_path, dst),
                                         'folder': True, 'moved': moved,
                                         'linksRewritten': rewritten,
                                         'filesTouched': files_touched,
                                         **_vault_link_trouble(stranded,
                                                               link_error)})
        try:
            rewritten, files_touched = _vault_rewrite_wikilinks(
                src, dst, stranded)
        except Exception as e:
            link_error = str(e)
        # Resolved, not asked-for (#415) — `_vault_resolve` appends '.md'
        # to a bare destination, so "rename to Research/renamed" answered
        # over a file that is Research/renamed.md on disk.
        return self._send_json(200, {'from': _vault_rel_out(s_path, src),
                                     'to': _vault_rel_out(d_path, dst),
                                     'linksRewritten': rewritten,
                                     'filesTouched': files_touched,
                                     **_vault_link_trouble(stranded,
                                                           link_error)})

    # ---------- Upload (multipart) ----------
    # The browser-side file picker / drag-drop lands here. Filenames are
    # flattened + sanitized; ?dir= picks a target folder inside the vault.
    if path == '/vault/upload' and method == 'POST':
        ctype = self.headers.get('content-type', '')
        if 'multipart/form-data' not in ctype:
            return self._send_json(400, {'error': 'expected multipart/form-data'})
        length = int(self.headers.get('content-length', 0) or 0)
        if length <= 0:
            return self._send_json(400, {'error': 'empty upload'})
        if length > 50 * 1024 * 1024:
            return self._send_json(413, {'error': 'upload too large (50 MB max)'})
        raw = self.rfile.read(length)
        import email.parser as _ep
        msg = _ep.BytesParser().parsebytes(
            b'Content-Type: ' + ctype.encode('latin-1', 'replace') + b'\r\n\r\n' + raw)
        if not msg.is_multipart():
            return self._send_json(400, {'error': 'bad multipart body'})
        folder = qs.get('dir', [''])[0].strip().strip('/')
        hidden = _vault_hidden_part(folder)
        if hidden:
            return self._send_json(400, {
                'error': 'hidden folders are not accepted — the Library '
                         f'never lists anything under "{hidden}", so the '
                         'files would vanish the moment they were filed. '
                         'Drop the leading dot.'})
        saved, errors = [], []
        for part in msg.get_payload():
            # Not part.get_filename() — see fs_routes.part_filename for the
            # U+FFFD the compat32 header parser puts where the boss's
            # accented or non-Latin letters were. Same door, same loss.
            raw_name = fs_routes.part_filename(part)
            if raw_name is None:
                continue                   # a form field, not a picked file
            # Same decision as the Projects door, from the same function —
            # a file the boss picks has to come back either filed or
            # refused out loud, and two doors keeping their own copy of
            # that rule is how one of them came to keep it silently.
            decided = fs_routes.upload_name(raw_name)
            if not decided['name']:
                errors.append({'path': (folder + '/' if folder else '') + decided['shown'],
                               'error': decided['refusal']})
                continue
            fname = decided['name']
            collided = False
            claimed = None
            _tgt = None          # the path claim_name actually claimed
            if _vault_backend not in ('rest', 'oci'):
                # fs (the shipping default): a name already filed steps
                # aside — never silently replaced. The sidestep CLAIMS the
                # name with O_CREAT|O_EXCL rather than merely asking
                # whether it is free, because two coworkers dropping into
                # the Library at the same moment both got the same answer
                # to that question and both wrote it. rest/oci can't check
                # existence without a round-trip per part and keep their
                # backends' own overwrite semantics.
                try:
                    claimed, fname, _tgt, collided = fs_routes.claim_name(
                        fname,
                        lambda c: _vault_resolve(
                            (folder + '/' if folder else '') + c))
                except Exception as e:
                    errors.append({'path': (folder + '/' if folder else '') + fname,
                                   'error': str(e)})
                    continue
            data = part.get_payload(decode=True) or b''
            rel = (folder + '/' if folder else '') + fname
            try:
                if _vault_backend == 'rest':
                    s, _h, resp = _obsidian_request(
                        'PUT', '/vault/' + urllib.parse.quote(rel),
                        body=data, content_type='application/octet-stream')
                    if s not in (200, 204):
                        _log_upstream('POST /vault/upload', s, resp)
                        raise RuntimeError(_obsidian_refusal(s))
                elif _vault_backend == 'oci':
                    cli = _oci_object_client()
                    cli.put_object(_oci_vault_namespace, _oci_vault_bucket,
                                   _oci_obj_key(rel), put_object_body=data)
                else:
                    with os.fdopen(claimed, 'wb') as fh:
                        claimed = None      # fdopen owns it now
                        fh.write(data)
                # The claimed path, not the composed one (#415). The claim
                # lambda runs `fname` through `_vault_resolve`, so an
                # extensionless drop ("README") and a dotted-title drop
                # ("Q3 v1.2 plan") were both filed with '.md' appended and
                # both reported back without it — a Library row the boss's
                # own upload toast could never be matched against. The
                # collision sidestep is already in `fname`; this catches
                # the resolve on top of it.
                entry = {'path': _vault_rel_out(_tgt, rel) if _tgt is not None else rel,
                         'size': len(data)}
                if decided['renamedFrom'] or collided:
                    # Whichever name the boss actually picked — pre-
                    # sanitize if sanitizing changed it, pre-sidestep
                    # otherwise.
                    entry['renamedFrom'] = decided['renamedFrom'] or decided['name']
                saved.append(entry)
            except Exception as e:
                if claimed is not None:
                    try: os.close(claimed)
                    except OSError: pass
                errors.append({'path': rel, 'error': str(e)})
        # 200 even when nothing was filed — see _fs_upload's note. The
        # body says what happened to every part; the status line only
        # said whether anything happened to survive, which made a refusal
        # arrive as a thrown error at one count and a quiet field at
        # another.
        return self._send_json(200, {'uploaded': saved, 'count': len(saved),
                                     **({'failed': errors} if errors else {})})

    # ---------- Search ----------
    if path == '/vault/search' and method == 'GET':
        query = qs.get('q', [''])[0].strip()
        try:
            limit = max(1, int(qs.get('limit', ['10'])[0]))
        except ValueError:
            limit = 10
        if not query:
            return self._send_json(400, {'error': 'missing q'})
        ql = query.lower()
        if _vault_backend == 'rest':
            try:
                return self._send_json(200, {'hits': _rest_search(query, limit)})
            except Exception as e:
                return self._send_json(502, {'error': f'obsidian: {e}'})
        if _vault_backend == 'oci':
            # List/read/write/delete all branch three ways; this now does too.
            try:
                return self._send_json(200, _oci_vault_search(query, ql, limit))
            except Exception as e:
                return self._send_json(502, {'error': f'oci: {e}'})
        root = pathlib.Path(_vault_root).resolve()
        hits = []
        # .html joined .md here first, because _vault_resolve keeps a real
        # extension instead of forcing '.md' onto it (see that function) —
        # pages filed by the "Simple page" starter task are real files on
        # disk, and a search that only globbed *.md would never find the
        # one deliverable format the front door's third starter card
        # produces. That fix left search reading a WIDER set than the
        # listing beside it, which is its own dishonesty: a query for
        # "vendor" returned `vendor-summary.html`, and the file tree in the
        # same pane said no such file existed. One set now, shared with
        # /vault/list and /vault/file, so the two rooms agree.
        for rel, _st in kg_builder.vault_walk(root):
            p = root / rel
            if p.suffix.lower() not in _VAULT_TEXT_EXT:
                # A deck's bytes can't be read, but its NAME can be
                # found — searching "q3" must surface q3-deck.pptx, or
                # a filed artifact is findable only by scrolling the
                # tree. Name-only scoring, never a read.
                hit = _vault_search_hit(rel, '', ql, query)
                if hit:
                    hits.append(hit)
                continue
            try:
                text = p.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            hit = _vault_search_hit(rel, text, ql, query)
            if hit:
                hits.append(hit)
        return self._send_json(200, {'hits': _vault_rank(hits, query)[:limit],
                                     'total': len(hits)})

    # ---------- Graph (nodes + wikilink edges) ----------
    if path == '/vault/graph' and method == 'GET':
        try:
            if _vault_backend == 'rest':
                graph = _build_graph_rest()
            elif _vault_backend == 'oci':
                graph = _build_graph_oci_cached()
            else:
                graph = _build_graph_fs_cached()
            return self._send_json(200, graph)
        except Exception as e:
            return self._send_json(502, {'error': str(e)})

    # ---------- Open in Obsidian (REST only) ----------
    if path == '/vault/open' and method == 'POST':
        if _vault_backend != 'rest':
            return self._send_json(400, {'error': 'open-in-Obsidian requires REST backend'})
        length = int(self.headers.get('content-length', 0) or 0)
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return self._send_json(400, {'error': 'bad json'})
        rel = (body.get('path') or '').strip()
        if not rel:
            return self._send_json(400, {'error': 'missing path'})
        try:
            s, _h, resp = _obsidian_request('POST', '/open/' + urllib.parse.quote(rel))
        except Exception as e:
            return self._send_json(502, {'error': f'obsidian: {e}'})
        if s != 200:
            _log_upstream('POST /vault/open', s, resp)
            return self._send_json(s, {'error': _obsidian_refusal(s)})
        return self._send_json(200, {'opened': rel})

    return self._send_json(404, {'error': f'unknown vault route: {path}'})
