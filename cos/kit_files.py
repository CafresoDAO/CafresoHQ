"""The Library on disk, and the memory kept in it.

Everything a coworker remembers is a plain Markdown file a person can open
and edit, in the Library folder (the same folder the old office calls the
vault, and Obsidian can open):

    Team/MEMORY.md                     what every coworker should know
    Team/notes/<topic>.md
    Agents/<Name>/MEMORY.md            what one coworker always has in mind
    Agents/<Name>/notes/<topic>.md     looked up when it matters
    Agents/<Name>/skills/<skill>/SKILL.md     that coworker's own skills
    Projects/<Project>/MEMORY.md       what a project knows
    Projects/<Project>/notes/<topic>.md
    Skills/<skill>/SKILL.md            skills shared with the team

The Agents/ and Skills/ layout, the limits and the rule about keys are the
ones coworker_kit.py uses (the old office's "Skills and tools"), so both read
the same notes. When that module is here its own limits and patterns are used;
when it is not, the copies below are.
"""
import os
import pathlib
import re
import tempfile
import threading
import time

try:                                    # the old office's kit, when it has landed
    import coworker_kit as _ck
except Exception:                       # noqa: BLE001 - absent or unusable is the same to us
    _ck = None

CORE_MAX = getattr(_ck, 'CORE_MAX', 4000)        # characters always in front of a coworker
NOTE_MAX = getattr(_ck, 'NOTE_MAX', 60000)
SKILL_MAX = getattr(_ck, 'SKILL_MAX', 40000)
SAY_MAX = 8000                                   # one thing remembered at a time
HOME = getattr(_ck, 'HOME', 'Home')
HIDDEN = getattr(_ck, '_HIDDEN', None) or re.compile(
    '[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]')
SECRET = getattr(_ck, '_SECRET', None) or re.compile(
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|rk)[-_](?:ant-|proj-|live_|or-)?[A-Za-z0-9_-]{20,}'
    r'|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_\w{40,}|\bAIza[\w-]{35}|\bAKIA[0-9A-Z]{16}|\bxox[abprs]-[\w-]{10,}'
    r'|(?i:\b(?:password|passwd|api[ _-]?key|secret|token|seed phrase)\b\s*(?:is|[:=])\s*[\'"]?(?=\S*\d)\S{8,})')
_STOP = set('about after again also and are because been before but can could does for from had has have her him his how '
            'into its just let like make more need not now our out over please same she should some that the their them '
            'then there these they this was what when where which will with would you your'.split())
TEXT_EXT = frozenset(('.md', '.markdown', '.txt', '.html', '.htm', '.csv', '.json', '.yml', '.yaml', '.xml', '.log', '.base'))
BEFORE = 'notes/memory-before-last-rewrite.md'


class Refused(Exception):
    """Not done, and why, as a whole sentence for the person."""


def words(text):
    """What a text is about: "invoices" and "invoice" are the same word."""
    return {w[:-1] if len(w) > 4 and w[-1] == 's' and w[-2] not in 'su' else w
            for w in re.findall(r'\w{3,}', str(text or '').lower()) if w not in _STOP}


def clean(text, most, what):
    """The text as it will be kept: nothing hidden, nothing that is a key."""
    text = HIDDEN.sub('', str(text or '')).replace('\r\n', '\n').strip()
    if not text:
        raise Refused('%s is empty.' % what)
    if len(text) > most:
        raise Refused('%s is too long. Keep it under %s characters.' % (what, format(most, ',')))
    if SECRET.search(text):
        raise Refused('That looks like it has a password or a key in it, and those are never saved in the Library. Leave it out.')
    return text


def safe_name(name, fallback='agent'):
    """A coworker's or a project's folder name: the rule the old office uses."""
    return re.sub(r'[^A-Za-z0-9_-]+', '_', str(name or '').strip() or fallback)


def topic_name(topic):
    return re.sub(r'[^\w]+', '-', str(topic or '').lower()).strip('-_')[:60]


def default_root(state_dir):
    """Where the Library is when nobody said otherwise: as serve.py decides it."""
    env = os.environ.get('CAFRESOHQ_VAULT', '').strip()
    if env:
        return env
    try:
        storage = pathlib.Path.home() / 'Storage'
        if storage.is_dir() and os.access(str(storage), os.W_OK):
            return str(storage / 'Library')
    except Exception:                   # noqa: BLE001
        pass
    return str(pathlib.Path(state_dir) / 'vault')


class Library(object):
    """The Library folder. Every path is inside it, with / between its parts."""

    def __init__(self, root):
        self._root = str(root)
        self._lock = threading.RLock()
        self._seen = (0.0, {})
        self.elsewhere = ''             # set when the office keeps its Library somewhere we cannot open

    def root(self):
        return pathlib.Path(self._root)

    def move(self, root):
        if root and str(root) != self._root:
            with self._lock:
                self._root, self._seen = str(root), (0.0, {})
            return True
        return False

    def _full(self, rel):
        rel = str(rel or '').replace('\\', '/').strip().strip('/')
        parts = rel.split('/')
        if not rel or any(p in ('', '.', '..') or p.startswith('.') or ':' in p or '\0' in p for p in parts):
            raise Refused('That is not a place in the Library.')
        root = os.path.realpath(self._root)
        full = os.path.realpath(os.path.join(root, *parts))
        if full != root and not full.startswith(root + os.sep):
            raise Refused('That is not a place in the Library.')
        return full

    def paths(self, fresh=False):
        """{path: (changed, size)} of every file, hidden ones and links left out."""
        with self._lock:
            at, seen = self._seen
            if not fresh and time.time() - at < 0.5:
                return seen
        out, root = {}, self._root
        cut = len(root.rstrip('/\\')) + 1
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                rows = list(os.scandir(d))
            except OSError:
                continue
            for e in rows:
                if e.name.startswith('.'):
                    continue
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        out[e.path[cut:].replace(os.sep, '/')] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    pass
        with self._lock:
            self._seen = (time.time(), out)
        return out

    def read(self, rel, most=2_000_000):
        try:
            full = self._full(rel)
            if os.path.islink(full):
                return None
            with open(full, 'rb') as f:
                return f.read(most).decode('utf-8', 'replace')
        except (OSError, Refused):
            return None

    def write(self, rel, text):
        full = self._full(rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(full), prefix='.kit-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                f.write(text)
            os.replace(tmp, full)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        with self._lock:
            self._seen = (0.0, self._seen[1])

    def delete(self, rel):
        full = self._full(rel)
        try:
            os.unlink(full)
        except FileNotFoundError:
            return
        d = os.path.dirname(full)
        root = os.path.realpath(self._root)
        while d != root and d.startswith(root):        # leave no empty folders behind
            try:
                os.rmdir(d)
            except OSError:
                break
            d = os.path.dirname(d)
        with self._lock:
            self._seen = (0.0, self._seen[1])


# ── Whose memory ─────────────────────────────────────────────────────────────
class Scope(object):
    """One memory: the team's, a coworker's or a project's."""

    def __init__(self, kind, name=''):
        self.kind, self.name = kind, name
        if kind == 'team':
            self.folder, self.label, self.who = 'Team', 'Team notes', 'team'
        elif kind == 'project':
            self.folder, self.label, self.who = 'Projects/' + safe_name(name, 'project'), name, 'project:' + name
        else:
            self.kind = 'coworker'
            self.folder, self.label, self.who = 'Agents/' + safe_name(name), name, 'coworker:' + name

    @property
    def core_path(self):
        return self.folder + '/MEMORY.md'


def scope_of(who):
    """'team', 'coworker:Mara' or 'project:Website' -> Scope."""
    who = str(who or '').strip()
    kind, _, name = who.partition(':')
    name = ' '.join(name.split())[:80]
    if kind == 'team' and not name:
        return Scope('team')
    if kind in ('coworker', 'project') and name:
        return Scope(kind, name)
    raise Refused('Say whose memory that is: the team\'s, a coworker\'s or a project\'s.')


def shown(folder_name):
    """A folder's name as a person would write it."""
    return folder_name.replace('_', ' ').strip() or folder_name


def title_of(rel):
    name = rel.rsplit('/', 1)[-1]
    name = name[:-3] if name.lower().endswith('.md') else name
    return name.replace('-', ' ').replace('_', ' ').strip().capitalize() or name


class Memory(object):
    def __init__(self, lib):
        self.lib = lib
        self._lock = threading.RLock()

    def core(self, scope):
        return (self.lib.read(scope.core_path) or '').strip()

    def notes(self, scope, paths=None):
        """[{path, title, size, changed}] newest first; path is inside the scope's folder."""
        root = scope.folder + '/'
        paths = self.lib.paths() if paths is None else paths
        out = []
        for p, (changed, size) in paths.items():
            if p.startswith(root) and p.lower().endswith('.md') and p != root + 'MEMORY.md' \
                    and not p.startswith(root + 'skills/'):
                out.append({'path': p[len(root):], 'title': title_of(p), 'size': size, 'changed': changed // 1_000_000})
        out.sort(key=lambda n: -n['changed'])
        return out

    def note_path(self, scope, path):
        rel = str(path or '').replace('\\', '/').strip().strip('/')
        if not rel or any(p in ('', '.', '..') or p.startswith('.') for p in rel.split('/')):
            raise Refused('That is not one of these notes.')
        if rel == 'MEMORY.md' or rel.startswith('skills/'):
            raise Refused('That is not one of these notes.')
        if not rel.lower().endswith('.md'):
            rel += '.md'
        return scope.folder + '/' + rel

    def read_note(self, scope, path):
        text = self.lib.read(self.note_path(scope, path))
        if text is None:
            raise Refused('That note is not in the Library any more.')
        return text

    def set_core(self, scope, text):
        """Replace the short list. The one it replaces stays one step back, in
        the Library where anyone can see it."""
        if not str(text or '').strip():
            with self._lock:
                old = self.core(scope)
                if old:
                    self.lib.write(scope.folder + '/' + BEFORE, old + '\n')
                    self.lib.delete(scope.core_path)
            return ''
        text = clean(text, CORE_MAX, 'The list')
        with self._lock:
            old = self.core(scope)
            if old and old != text:
                self.lib.write(scope.folder + '/' + BEFORE, old + '\n')
            self.lib.write(scope.core_path, text + '\n')
        return text

    def set_note(self, scope, path, text):
        full = self.note_path(scope, path)
        text = clean(text, NOTE_MAX, 'The note')
        self.lib.write(full, text + '\n')
        return full

    def drop_note(self, scope, path):
        self.lib.delete(self.note_path(scope, path))

    def add(self, scope, text, topic=''):
        """Remember one thing. Without a topic it joins the short list that is
        always in mind; when that is full it is filed under a topic instead.
        -> (path inside the Library, sentence)"""
        text = clean(text, SAY_MAX, 'The note')
        with self._lock:
            if not topic:
                old = self.core(scope)
                line = '- ' + ' '.join(text.split())
                if line in old.splitlines():
                    return scope.core_path, 'That was already there.'
                new = (old + '\n' if old else '') + line
                if len(new) <= CORE_MAX:
                    self.lib.write(scope.core_path, new + '\n')
                    return scope.core_path, 'Saved. It is in mind from now on.'
                topic, full_list = 'more to remember', True
            else:
                full_list = False
            name = topic_name(topic)
            if not name:
                raise Refused('The topic needs a name.')
            path = '%s/notes/%s.md' % (scope.folder, name)
            old = (self.lib.read(path) or '# %s' % ' '.join(str(topic).split())[:80]).rstrip()
            if text in old:
                return path, 'That was already there.'
            if len(old) + len(text) > NOTE_MAX:
                raise Refused('That topic is full. Use a narrower one.')
            self.lib.write(path, '%s\n\n%s\n%s\n' % (old, time.strftime('%Y-%m-%d'), text))
            return path, ('The short list is full, so this is filed under %s.' % title_of(path)) if full_list \
                else 'Saved under %s.' % title_of(path)

    def best(self, scope, about, most, paths=None):
        """[(note path, piece, sure)]: the pieces of this memory's notes that
        share the most with `about`. The way coworker_kit picks them."""
        want, root, found = words(about), scope.folder + '/', []
        if not want:
            return []
        pieces, seen_in = [], {}
        for n in self.notes(scope, paths)[:2000]:
            rel = n['path']
            if rel == BEFORE:
                continue
            title = words(rel[:-3].replace('/', ' ').replace('_', ' ').replace('-', ' '))
            for piece in re.split(r'\n\s*\n', self.lib.read(root + rel, 200_000) or ''):
                piece = piece.strip()[:700]
                if not piece or re.fullmatch(r'#+ .*', piece):
                    continue
                has = want & (words(piece) | title)
                for w in has:
                    seen_in[w] = seen_in.get(w, 0) + 1
                if has:
                    pieces.append((rel, piece, has, title))
        for rel, piece, has, title in pieces:       # a word found everywhere says little
            found.append((sum((2 if w in title else 1) / (1 + seen_in[w] ** 0.5) for w in has) * len(has),
                          rel, piece, bool(has & title) or len(has) > 1))
        found.sort(key=lambda f: -f[0])
        return [f[1:] for f in found[:most]]
