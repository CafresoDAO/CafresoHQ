"""The map: everything the Library knows, sorted into subjects, for the brain
in the Library app (cos_ui/apps/library_map.jsx) to draw.

A subject is a word or two that the notes themselves use. Subjects are chosen
one at a time, each time the one that says the most about the notes the
subjects so far say little about. So the names are always real words from the
Library, no AI is asked, and the same Library gives the same map.

What a file says is read once and kept until the file changes.
"""
import math
import re
import threading

from . import kit_notes
from . import kit_files as files
from .kit_search import place

SHOW_MAX = 20000                # notes on one map; the newest win
SUBJECTS_MAX = 18
READ_MAX = 60000                # characters of a file looked at for what it is about
TERMS_MAX = 40                  # words kept for one note
TEXT_MAX = 6000                 # characters handed over to read on the map
_NOTE_EXT = ('.md', '.markdown', '.txt')
_WORD = re.compile(r"[^\W_][\w'’-]*[^\W_]|[^\W_]", re.UNICODE)
_LINK_MD = re.compile(r'\[[^\]\n]*\]\(([^)\s:]+\.(?:md|markdown|txt))(?:#[^)]*)?\)', re.I)
_TAG = re.compile(r'(?:^|\s)#([A-Za-z][\w/-]{1,40})')
# Words that are about notes and work in general, so they never name a subject.
_DULL = set('''note notes file files folder page pages thing things today yesterday tomorrow day days week weeks month months year years
time times date update updated updates new old first last next one two three four five six seven eight nine ten use uses used using work works
worked working job jobs task tasks done todo draft final version plan plans report reports summary overview log logs list lists item items
part parts section step steps read write wrote written say says said see seen make makes made get gets got set sets go goes went come comes
want wants wanted need needs needed know knows known ask asks asked answer answers question questions check checks checked find finds found
show shows shown keep keeps kept look looks looked open opens opened close closed add adds added change changes changed start starts started
stop stops stopped end ends ended run runs ran try tries tried put take takes took give gives given good better best bad right wrong true
false yes much many most least less few every each any all both other others another same different own while during since until between
through under per via etc only just also even still yet ever never always often really very too quite here there where how why what who which
whose than then them they she him her his our its it's don't doesn't isn't can't won't would could should may might must will shall does did
doing being been was were are is am be has had have having not no nor but and or if so as at by for from in into of off on onto out over to
up down with without within about above below after before again against because the this that these those a an i we you he it my your me us
way ways lot bit back full whole empty small large big long short high low january february march april may june july august september october
november december monday tuesday wednesday thursday friday saturday sunday source sources result results example examples number numbers
line lines word words text title name names utc http https www com html md people person someone everyone anyone something anything nothing
everything'''.split())


def _key(word):
    """"Invoices" and "invoice" are one word."""
    w = word.lower().replace('’', "'")
    w = w[:-2] if w.endswith("'s") else w
    return w[:-1] if len(w) > 4 and w[-1] == 's' and w[-2] not in 'sui' else w


def _good(key):
    return len(key) > 2 and key not in _DULL and not key[0].isdigit() and not re.fullmatch(r'[0-9a-f]{6,}', key)


def _terms(title, tags, text):
    """{term: weight} of what a note is about, and how each term was written."""
    out, forms = {}, {}

    def add(term, form, weight):
        out[term] = out.get(term, 0) + weight
        by = forms.setdefault(term, {})
        by[form] = by.get(form, 0) + 1
    words = _WORD.findall(title)
    keys = [_key(w) for w in words]
    for i, k in enumerate(keys):
        if _good(k):
            add(k, words[i], 3.0)
            if i + 1 < len(keys) and _good(keys[i + 1]):
                add(k + ' ' + keys[i + 1], words[i] + ' ' + words[i + 1], 3.4)
    for t in tags:
        k = _key(t.split('/')[-1])
        if _good(k):
            add(k, t.split('/')[-1], 2.5)
    counts, seen = {}, {}
    for w in _WORD.findall(text):
        k = _key(w)
        counts[k] = counts.get(k, 0) + 1
        seen.setdefault(k, w)
    for k in sorted(counts, key=lambda x: (-counts[x], x))[:TERMS_MAX * 3]:
        if _good(k) and counts[k] > 1:
            add(k, seen[k], min(counts[k], 6) / 4.0)
    keep = sorted(out, key=lambda t: (-out[t], t))[:TERMS_MAX]
    return {t: out[t] for t in keep}, {t: max(sorted(forms[t]), key=lambda f: forms[t][f]) for t in keep}


def subjects(rows, links):
    """Sort notes into subjects.
    rows: [{term: weight}]; links: [(a, b)] between them.
    -> ([term or ''], [subject number of each row])"""
    n = len(rows)
    if not n:
        return [], []
    post = {}
    for i, terms in enumerate(rows):
        for t, w in terms.items():
            post.setdefault(t, []).append((i, w))
    low = 2 if n < 400 else max(3, n // 250)
    high = max(3, n * (0.8 if n < 30 else 0.35))
    post = {t: [(i, w * math.log(1 + n / len(p))) for i, w in p] for t, p in post.items() if low <= len(p) <= high}
    best, own = [0.0] * n, [-1] * n
    chosen = []
    most = min(SUBJECTS_MAX, max(3, int(1.6 * math.sqrt(n))))
    gain = {t: sum(w for _i, w in p) for t, p in post.items()}
    order = sorted(gain, key=lambda t: (-gain[t], t))
    first = 0.0
    while order and len(chosen) < most:
        top, top_gain = None, 0.0           # a term's gain only ever shrinks, so stop at the first that cannot win
        for t in order:
            if gain[t] <= top_gain:
                break
            g = gain[t] = sum(w - best[i] for i, w in post[t] if w > best[i])
            if g > top_gain:
                top, top_gain = t, g
        if top is None or top_gain < first * 0.04:
            break
        first = first or top_gain
        chosen.append(top)
        for i, w in post[top]:
            if w > best[i]:
                best[i], own[i] = w, len(chosen) - 1
        del gain[top]
        order = sorted(gain, key=lambda t: (-gain[t], t))
    near = {}
    for a, b in links:
        near.setdefault(a, []).append(b)
        near.setdefault(b, []).append(a)
    for _ in range(3):                      # a note that says little goes with what it is linked to
        moved = []
        for i in range(n):
            if own[i] < 0 and near.get(i):
                votes = {}
                for j in near[i]:
                    if own[j] >= 0:
                        votes[own[j]] = votes.get(own[j], 0) + 1
                if votes:
                    moved.append((i, min(votes, key=lambda s: (-votes[s], s))))
        for i, s in moved:
            own[i] = s
        if not moved:
            break
    count = [0] * len(chosen)
    for s in own:
        if s >= 0:
            count[s] += 1
    keep = [s for s in range(len(chosen)) if count[s] >= (2 if n > 6 else 1)]
    keep.sort(key=lambda s: (-count[s], chosen[s]))
    number = {s: k for k, s in enumerate(keep)}
    names = [chosen[s] for s in keep]
    own = [number.get(s, -1) for s in own]
    if any(s < 0 for s in own):
        names.append('')
        own = [s if s >= 0 else len(names) - 1 for s in own]
    return names, own


class Map(object):
    def __init__(self, lib, facts):
        self.lib, self.facts = lib, facts
        self._seen = {}                 # path -> (stamp, what the file says)
        self._made = (None, None)
        self._lock = threading.RLock()

    def _said(self, path, stamp):
        held = self._seen.get(path)
        if held and held[0] == stamp:
            return held[1]
        text = self.lib.read(path, READ_MAX * 4) or ''
        text, tags = text[:READ_MAX], []
        m = re.match(r'---\r?\n(.*?)\r?\n---\r?\n?', text, re.S)
        if m:
            t = re.search(r'(?m)^tags:\s*(.*(?:\n\s*-\s.*)*)', m.group(1))
            tags = re.findall(r'[\w/-]{2,}', t.group(1)) if t else []
            text = text[m.end():]
        h = re.search(r'(?m)^#\s+(.+)$', text[:2000])
        title = ' '.join(re.sub(r'[*_`\[\]]', '', h.group(1)).split()) if h else files.title_of(path)
        title = (title or files.title_of(path))[:110]
        plain = re.sub(r'(?s)```.*?(?:```|$)|`[^`\n]*`|https?://\S+', ' ', text)
        tags += _TAG.findall(plain)
        terms, forms = _terms(title, tags[:20], plain)
        said = {'title': title, 'links': kit_notes.links_in(text) + [t.replace('%20', ' ') for t in _LINK_MD.findall(plain)][:100],
                'terms': terms, 'forms': forms, 'words': len(plain.split())}
        self._seen[path] = (stamp, said)
        return said

    def make(self, scopes):
        """{'notes', 'subjects', 'near', 'total'}; see docs/os/CONTRACTS.md."""
        paths = self.lib.paths()
        facts = [(sc, f) for sc in scopes for f in self.facts.core_facts(sc)]
        stamp = (hash(frozenset(paths.items())), tuple((f['id'], f['at']) for _sc, f in facts), str(self.lib.root()))
        with self._lock:
            if self._made[0] != stamp:
                self._made = (stamp, self._make(paths, scopes, facts))
            return self._made[1]

    def _make(self, paths, scopes, facts):
        about = {}
        for sc in scopes:
            for p in self.facts.pages(sc, paths):
                about[sc.folder + '/' + p['path']] = p
        rows, notes = [], []
        for path, (changed, _size) in paths.items():
            low = path.lower()
            if not low.endswith(_NOTE_EXT) or low.endswith('/memory.md') or low == 'memory.md' or path.endswith(files.BEFORE):
                continue
            kind, where, opens = place(path)
            if kind == 'skill':
                continue
            rows.append((changed // 1_000_000, path, where, opens))
        rows.sort(key=lambda r: (-r[0], r[1]))
        total = len(rows) + len(facts)
        rows = rows[:max(0, SHOW_MAX - len(facts))]
        for path in [p for p in self._seen if p not in paths]:
            del self._seen[path]
        said, names, stems = [], {}, {}
        for at, path, where, opens in rows:
            s = self._said(path, paths[path])
            p = about.get(path) or {}
            who = opens.get('who', '')
            by = p.get('by') or (who[9:] if who.startswith('coworker:') else '')
            i = len(notes)
            notes.append({'path': path, 'title': s['title'], 'where': where, 'open': opens, 'by': '' if by == 'person' else by,
                          'you': by == 'person', 'who': who, 'at': p.get('at') or at, 'words': s['words']})
            said.append(s)
            stem = path.rsplit('.', 1)[0].lower()
            names[stem] = i
            for key in (files.topic_name(stem.rsplit('/', 1)[-1]), files.topic_name(s['title'])):
                stems.setdefault(key, i)
        for sc, f in facts:
            terms, forms = _terms('', [], f['text'] + ' ' + f['text'])
            notes.append({'path': sc.core_path, 'fact': f['id'], 'title': f['text'][:300], 'where': 'Told before every job',
                          'open': {'tab': 'memory', 'who': sc.who}, 'by': '' if f['by'] == 'person' else f['by'], 'you': f['by'] == 'person',
                          'who': sc.who, 'at': f['at'] or (paths.get(sc.core_path) or (0, 0))[0] // 1_000_000, 'words': len(f['text'].split())})
            said.append({'links': kit_notes.links_in(f['text']), 'terms': terms, 'forms': forms})
        links, seen = [], set()
        for i, s in enumerate(said):
            here = notes[i]['path'].rsplit('/', 1)[0].lower()
            for target in s['links']:
                t = re.sub(r'(?i)\.(md|markdown|txt)$', '', target.strip().lstrip('./')).lower()
                j = names.get(t, names.get(here + '/' + t))
                if j is None:
                    j = stems.get(files.topic_name(t.rsplit('/', 1)[-1]))
                if j is not None and j != i and (min(i, j), max(i, j)) not in seen:
                    seen.add((min(i, j), max(i, j)))
                    links.append((i, j))
        found, own = subjects([s['terms'] for s in said], links)
        shown = []
        for k, term in enumerate(found):
            votes = {}
            for i, s in enumerate(said):
                if own[i] == k and term in s['forms']:
                    votes[s['forms'][term]] = votes.get(s['forms'][term], 0) + 1
            name = max(sorted(votes), key=lambda f: votes[f]) if votes else term
            shown.append({'name': (name if any(c.isupper() for c in name[1:]) else name[:1].upper() + name[1:]) if name else 'Everything else', 'other': not term})
        near = {}
        for a, b in links:
            if own[a] != own[b]:
                key = (min(own[a], own[b]), max(own[a], own[b]))
                near[key] = near.get(key, 0) + 2
        index = {t: k for k, t in enumerate(found) if t}
        for i, s in enumerate(said):
            for t in s['terms']:
                k = index.get(t)
                if k is not None and k != own[i]:
                    key = (min(k, own[i]), max(k, own[i]))
                    near[key] = near.get(key, 0) + 1
        for i, note in enumerate(notes):
            note['subject'] = own[i]
        return {'notes': notes, 'links': links, 'subjects': shown, 'near': [[a, b, w] for (a, b), w in sorted(near.items())],
                'total': total}

    def texts(self, paths):
        """What these notes say, to read on the map."""
        out = {}
        for p in paths[:40]:
            p = str(p)
            if p.lower().endswith(_NOTE_EXT) and p in self.lib.paths():
                text = self.lib.read(p, TEXT_MAX * 4) or ''
                text = re.sub(r'\A---\r?\n.*?\r?\n---\r?\n?', '', text, flags=re.S)
                out[p] = text[:TEXT_MAX] + ('…' if len(text) > TEXT_MAX else '')
        return out

