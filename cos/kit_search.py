"""Search across the Library: notes, skills and every other file in it.

The old office reads every file again for each search. This keeps a small
index in memory instead (which words are in which file), built once when the
office starts and kept fresh by looking only at what changed. On a Library of
5,000 notes a search answers in a few thousandths of a second
(scripts/test_the_library_remembers_shares_and_finds.py measures it).

Nothing is written to disk: the Library's own files stay the only copy.
"""
import bisect
import math
import re
import threading
import time

from .kit_files import TEXT_EXT, shown, title_of

READ_MAX = 300_000              # characters of one file that are indexed
_WORD = re.compile(r'\w+', re.UNICODE)


def tokens(text):
    return [w for w in _WORD.findall(text.lower()) if len(w) > 1 or w.isdigit()]


def place(path):
    """What a file in the Library is, for a person: (kind, where, open)."""
    parts = path.split('/')
    low = parts[-1].lower()
    if parts[0] == 'Skills' and len(parts) >= 3:
        return 'skill', 'A skill for the team', {'tab': 'skills', 'id': 'team~' + parts[1]}
    if parts[0] == 'Agents' and len(parts) >= 3:
        name = shown(parts[1])
        if parts[2] == 'skills' and len(parts) >= 5:
            return 'skill', '%s\'s own skill' % name, {'tab': 'skills', 'id': '%s~%s' % (parts[1], parts[3])}
        if low == 'memory.md' and len(parts) == 3:
            return 'memory', 'What %s always has in mind' % name, {'tab': 'memory', 'who': 'coworker:' + name}
        return 'memory', '%s\'s notes' % name, {'tab': 'memory', 'who': 'coworker:' + name, 'note': '/'.join(parts[2:])}
    if parts[0] == 'Team' and len(parts) >= 2:
        if low == 'memory.md' and len(parts) == 2:
            return 'memory', 'Team notes: what every coworker knows', {'tab': 'memory', 'who': 'team'}
        return 'memory', 'Team notes', {'tab': 'memory', 'who': 'team', 'note': '/'.join(parts[1:])}
    if parts[0] == 'Projects' and len(parts) >= 3:
        name = shown(parts[1])
        if low == 'memory.md' and len(parts) == 3:
            return 'memory', 'What the project %s knows' % name, {'tab': 'memory', 'who': 'project:' + name}
        return 'memory', 'Notes of the project %s' % name, {'tab': 'memory', 'who': 'project:' + name, 'note': '/'.join(parts[2:])}
    folder = '/'.join(parts[:-1])
    return 'file', ('In the Library, in %s' % folder) if folder else 'In the Library', {'tab': 'files', 'path': path}


class Index(object):
    def __init__(self, lib):
        self.lib = lib
        self._lock = threading.RLock()
        self._docs = {}             # path -> [stamp, doc number]
        self._paths = []            # doc number -> path, or None when gone
        self._words = {}            # doc number -> tuple of its distinct words
        self._title = {}            # doc number -> set of the words in its name
        self._post = {}             # word -> {doc number: times}
        self._vocab, self._stale = [], True
        self._at, self._root = 0.0, None
        self.built_in = 0.0

    def _drop(self, n):
        for w in self._words.pop(n, ()):
            hits = self._post.get(w)
            if hits is not None:
                hits.pop(n, None)
                if not hits:
                    del self._post[w]
        self._title.pop(n, None)
        self._paths[n] = None

    def _add(self, path, stamp):
        n = len(self._paths)
        self._paths.append(path)
        self._docs[path] = [stamp, n]
        name = tokens(path.replace('/', ' ').replace('-', ' ').replace('_', ' ').replace('.', ' '))
        self._title[n] = set(name)
        counts = {}
        for w in name:
            counts[w] = counts.get(w, 0) + 3
        dot = path.rfind('.')
        if dot > 0 and path[dot:].lower() in TEXT_EXT:
            text = self.lib.read(path, READ_MAX)
            if text:
                for w in tokens(text):
                    counts[w] = counts.get(w, 0) + 1
        self._words[n] = tuple(counts)
        for w, c in counts.items():
            self._post.setdefault(w, {})[n] = c

    def refresh(self, force=False):
        """Bring the index up to date with the folder. Cheap when nothing changed."""
        with self._lock:
            if not force and time.time() - self._at < 3.0 and self._root == str(self.lib.root()):
                return
            t0 = time.time()
            if self._root != str(self.lib.root()):
                self._docs, self._paths, self._words, self._title, self._post = {}, [], {}, {}, {}
                self._root = str(self.lib.root())
            paths = self.lib.paths(fresh=True)
            changed = 0
            for path in [p for p in self._docs if p not in paths]:
                self._drop(self._docs.pop(path)[1])
                changed += 1
            for path, stamp in paths.items():
                held = self._docs.get(path)
                if held and held[0] == stamp:
                    continue
                if held:
                    self._drop(held[1])
                self._add(path, stamp)
                changed += 1
            if changed:
                self._stale = True
            if len(self._paths) > 4 * len(self._docs) + 1000:      # many rewrites: number the files afresh
                self._docs, self._paths, self._words, self._title, self._post = {}, [], {}, {}, {}
                for path, stamp in paths.items():
                    self._add(path, stamp)
            self._at = time.time()
            if changed:
                self.built_in = self._at - t0

    def size(self):
        return len(self._docs)

    def dirty(self):
        """Something was just written: look again on the next search."""
        self._at = 0.0

    def _like(self, word):
        """Every indexed word that starts with this one (so "invoic" finds invoices)."""
        if self._stale:
            self._vocab, self._stale = sorted(self._post), False
        i = bisect.bisect_left(self._vocab, word)
        out = []
        while i < len(self._vocab) and self._vocab[i].startswith(word) and len(out) < 60:
            out.append(self._vocab[i])
            i += 1
        return out

    def search(self, query, limit=20, kinds=None):
        """-> (hits, total). A hit: {path, kind, title, where, open, snippet, changed}."""
        want = tokens(query)[:8]
        if not want:
            return [], 0
        with self._lock:
            self.refresh()
            n_docs = max(1, len(self._docs))
            per_word = []
            for w in want:
                found = {}
                forms = self._like(w) if len(w) >= 3 else ([w] if w in self._post else [])
                for form in forms:
                    hits = self._post.get(form) or {}
                    weight = math.log(1 + n_docs / (1 + len(hits))) * (1.0 if form == w else 0.6)
                    for n, c in hits.items():
                        s = weight * (1 + math.log(c))
                        if form in self._title[n]:
                            s *= 2.0
                        if s > found.get(n, 0):
                            found[n] = s
                per_word.append(found)
            every = set(per_word[0])
            for f in per_word[1:]:
                every &= set(f)
            pool = every or set().union(*[set(f) for f in per_word])
            scored = []
            for n in pool:
                got = [f[n] for f in per_word if n in f]
                scored.append((sum(got) * (len(got) / len(want)) ** 2, n))
            scored.sort(reverse=True)
            ranked = [(s, self._paths[n], self._docs[self._paths[n]][0]) for s, n in scored[:400]]
            total = len(scored)
        out = []
        boost = {'memory': 1.25, 'skill': 1.2, 'file': 1.0}
        for s, path, stamp in ranked:
            kind, where, opens = place(path)
            if kinds and kind not in kinds:
                continue
            out.append([s * boost[kind], path, kind, where, opens, stamp])
        if kinds:
            total = len(out) if len(ranked) < 400 else total
        out.sort(key=lambda r: -r[0])
        hits = []
        for s, path, kind, where, opens, stamp in out[:max(1, min(int(limit), 100))]:
            hits.append({'path': path, 'kind': kind, 'title': title_of(path) if path.lower().endswith('.md') else path.rsplit('/', 1)[-1],
                         'where': where, 'open': opens, 'snippet': self._snippet(path, want),
                         'changed': stamp[0] // 1_000_000, 'score': round(s, 3)})
        for h in hits:
            if h['kind'] == 'skill' and h['path'].endswith('/SKILL.md'):
                h['title'] = h['path'].split('/')[-2]
            elif h['title'].lower() == 'memory':
                h['title'] = h['where']
        return hits, total

    def _snippet(self, path, want):
        dot = path.rfind('.')
        if dot <= 0 or path[dot:].lower() not in TEXT_EXT:
            return ''
        text = self.lib.read(path, READ_MAX) or ''
        low = text.lower()
        at = -1
        for w in want:
            m = re.search(r'\b' + re.escape(w), low)
            if m and (at < 0 or m.start() < at):
                at = m.start()
        if at < 0:
            return ' '.join(text[:160].split())
        a = max(0, at - 60)
        return ('…' if a else '') + ' '.join(text[a:at + 140].split()) + ('…' if at + 140 < len(text) else '')
