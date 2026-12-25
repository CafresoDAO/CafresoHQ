"""One thing a coworker knows, as the person sees and changes it.

The notes stay what they are: plain Markdown files (cos/kit_files.py). A fact
is one line of a short list, or one paragraph of a note. This file reads the
facts out of those files and changes one at a time without touching the rest,
and keeps beside them, in the office's own folder, what a text file cannot say:

    who wrote it, in which job, and when
    which jobs were told it
    what was changed, so that any change can be put back

A fact the office has no record of (typed into the file by hand, or older than
this) is shown as just that. Its id comes from its words, so a file changed by
hand never points at the wrong record.
"""
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import uuid

from . import kit_files as files
from .kit_files import Refused

CHANGES_MAX, CHANGES_DAYS = 400, 30     # how long a change can be put back
TOLD_MAX = 400                          # jobs whose brief is kept
FACTS_MAX = 20000                       # facts, here or gone, whose origin is kept
JOBS_MAX = 12                           # jobs remembered beside one fact
MORE = 'more to remember'
PAGES = 'notes/pages/'
_DATE = re.compile(r'\d{4}-\d{2}-\d{2}$')


def _ms():
    return int(time.time() * 1000)


def _flat(text):
    return ' '.join(str(text).split())


def fact_id(who, text):
    return hashlib.sha256(('%s\0%s' % (who, _flat(text))).encode('utf-8')).hexdigest()[:14]


def is_page(path):
    """A note written whole (cos/kit_notes.py). It is kept, moved and put back as one thing."""
    return path.startswith(PAGES)


def pieces(text, path):
    """[(first line, line after the last, text, date)] of the facts in a file.
    In the always-in-mind list each "- " line is a fact of its own, a note
    written whole is one, and in any other file each paragraph is."""
    short = path == 'MEMORY.md'
    lines, out, start = text.split('\n'), [], None
    if is_page(path):
        return [(0, len(lines), text.strip(), '')] if text.strip() else []

    def close(end):
        nonlocal start
        if start is None:
            return
        body, day, at = lines[start:end], '', start
        if not short and body and _DATE.match(body[0].strip()):
            day, body = body[0].strip(), body[1:]
        said = '\n'.join(body).strip()
        if short:
            said = _flat(re.sub(r'^\s*[-*+]\s+', '', said))
        if said:
            out.append((at, end, said, day))
        start = None
    for i, line in enumerate(lines):
        if not line.strip() or re.match(r'#{1,6} ', line):
            close(i)
        elif start is None:
            start = i
        elif short and re.match(r'[-*+]\s', line):
            close(i)
            start = i
    close(len(lines))
    return out


def page_title(path, text):
    m = re.match(r'#\s+(.+)', text)
    return _flat(m.group(1))[:90] if m else files.title_of(path)


def opening(text, most=280):
    """The first words of a note, without its title and its marks."""
    body = re.sub(r'(?m)^#{1,6} .*$', '', text)
    body = _flat(re.sub(r'\[\[([^\]|]*\|)?([^\]]*)\]\]', r'\2', body)).replace('**', '')
    return body if len(body) <= most else body[:most - 1].rstrip() + '…'


class Facts(object):
    def __init__(self, memory, folder):
        self.memory, self.lib = memory, memory.lib
        self.folder = str(folder)
        self.lock = memory._lock        # one lock for the notes and what is said about them
        self._docs = {}

    # ── what the office keeps beside the notes ───────────────────────────────
    def _doc(self, name, empty):
        if name not in self._docs:
            try:
                with open(os.path.join(self.folder, name + '.json'), encoding='utf-8') as f:
                    doc = json.load(f)
            except (OSError, ValueError):
                doc = None
            self._docs[name] = doc if isinstance(doc, type(empty)) else empty
        return self._docs[name]

    def _keep(self, name):
        if name == 'facts':
            for old in list(self._docs[name])[:-FACTS_MAX]:
                del self._docs[name][old]
        os.makedirs(self.folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.folder, prefix='.facts-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self._docs[name], f, ensure_ascii=False)
            os.replace(tmp, os.path.join(self.folder, name + '.json'))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _origins(self):
        return self._doc('facts', {})

    def _changes(self):
        return self._doc('changes', [])

    def _told(self):
        return self._doc('told', {})

    # ── reading ──────────────────────────────────────────────────────────────
    def _in(self, scope, path):
        """The facts of one file, as found."""
        short = path == 'MEMORY.md'
        text = self.lib.read(scope.folder + '/' + path) or ''
        return [{'id': fact_id(scope.who, said), 'text': said, 'date': day, 'path': path, 'always': short,
                 'topic': '' if short else page_title(path, said) if is_page(path) else files.title_of(path)} for _a, _b, said, day in pieces(text, path)]

    def _paths(self, scope, paths=None):
        return ['MEMORY.md'] + [n['path'] for n in self.memory.notes(scope, paths) if n['path'] != files.BEFORE]

    def of(self, scope, paths=None):
        """Every fact of one memory: the short list first, then the notes."""
        with self.lock:
            known, out, seen = self._origins(), [], set()
            for path in self._paths(scope, paths):
                for f in self._in(scope, path):
                    if f['id'] in seen:
                        continue
                    seen.add(f['id'])
                    o = known.get(f['id']) or {}
                    f.update(who=scope.who, by=o.get('by', ''), job=o.get('job', ''), job_title=o.get('job_title', ''),
                             at=o.get('at', 0), changed=o.get('changed', 0), used=o.get('used', 0), jobs=o.get('jobs', []))
                    out.append(f)
            return out

    def core_facts(self, scope):
        """What is told before every job, with who wrote it."""
        with self.lock:
            known = self._origins()
            return [dict(f, who=scope.who, by=(known.get(f['id']) or {}).get('by', ''), at=(known.get(f['id']) or {}).get('at', 0))
                    for f in self._in(scope, 'MEMORY.md')]

    def pages(self, scope, paths=None):
        """The notes written whole, newest first, without their full text."""
        out = [{'id': f['id'], 'who': f['who'], 'path': f['path'], 'title': f['topic'], 'start': opening(f['text']),
                'words': len(f['text'].split()), 'by': f['by'], 'job': f['job'], 'job_title': f['job_title'],
                'at': f['at'], 'used': f['used'], 'jobs': f['jobs']} for f in self.of(scope, paths) if is_page(f['path'])]
        out.sort(key=lambda p: -p['at'])
        return out

    def _find(self, scope, fid):
        for path in self._paths(scope):
            for f in self._in(scope, path):
                if f['id'] == fid:
                    return f
        raise Refused('That is not in the Library any more. It may have been changed or removed since you opened this.')

    # ── writing ──────────────────────────────────────────────────────────────
    def track(self, scope, do, by='', job='', job_title='', what='added'):
        """Run a change to one memory, then note who made it and what is
        different, so it can be put back. -> what `do` gave back"""
        with self.lock:
            before = {(f['id'], f['path']): f for p in self._paths(scope) for f in self._in(scope, p)}
            out = do()
            after = {(f['id'], f['path']): f for p in self._paths(scope) for f in self._in(scope, p)}
            new = [f for key, f in after.items() if key not in before]
            gone = [f for key, f in before.items() if key not in after]
            known = self._origins()
            for f in new:
                old = known.get(f['id'])
                if old is None or not old.get('by'):
                    known[f['id']] = dict(old or {}, by=by, job=job, job_title=job_title, at=_ms())
            if new or gone:
                self._log(what, by, job, [dict(f, who=scope.who) for f in gone], [dict(f, who=scope.who) for f in new])
                self._keep('facts')
            return out

    def _log(self, what, by, job, gone, new):
        slim = [[{k: f[k] for k in ('who', 'path', 'text', 'date', 'always')} for f in fs] for fs in (gone, new)]
        log = self._changes()
        log.append({'id': uuid.uuid4().hex[:12], 'at': _ms(), 'what': what, 'by': by, 'job': job, 'gone': slim[0], 'new': slim[1],
                    'undone': False})
        oldest = _ms() - CHANGES_DAYS * 86400000
        log[:] = [c for c in log if c['at'] >= oldest][-CHANGES_MAX:]
        self._keep('changes')

    def _cut(self, scope, path, fid):
        """Take one fact out of its file. An empty list or note goes with it."""
        full = scope.folder + '/' + path
        text = self.lib.read(full) or ''
        for a, b, said, _day in pieces(text, path):
            if fact_id(scope.who, said) == fid:
                lines = text.split('\n')
                rest = lines[:a] + lines[b:]
                left = re.sub(r'\n{3,}', '\n\n', '\n'.join(rest)).strip()
                if pieces(left, path):
                    self.lib.write(full, left + '\n')
                else:
                    self.lib.delete(full)
                return True
        return False

    def _put(self, scope, path, text, date=''):
        """Add one fact to a file, at the end."""
        full = scope.folder + '/' + path
        old = (self.lib.read(full) or '').rstrip()
        if is_page(path):
            new = text
        elif path == 'MEMORY.md':
            new = (old + '\n' if old else '') + '- ' + _flat(text)
            if len(new) > files.CORE_MAX:
                raise Refused('The always-in-mind list is full. Move something off it first, or keep this under a topic.')
        else:
            new = '%s\n\n%s%s' % (old or '# %s' % files.title_of(path), date + '\n' if date else '', text)
            if len(new) > files.NOTE_MAX:
                raise Refused('That topic is full. Use a narrower one.')
        self.lib.write(full, new + '\n')

    def change(self, scope, fid, text):
        """Say it differently. Who first wrote it stays with it."""
        text = files.clean(text, files.SAY_MAX, 'It')
        with self.lock:
            f = self._find(scope, fid)
            path = f['path']
            said = _flat(text) if f['always'] else text if is_page(path) else re.sub(r'\n\s*\n+', '\n', text)
            if re.match(r'#{1,6} ', said) and not is_page(path):
                raise Refused('A line that starts with # is a heading. Start with a word.')
            new_id = fact_id(scope.who, said)
            if new_id == fid:
                return fid
            full = scope.folder + '/' + path
            old = self.lib.read(full) or ''
            a, b, _s, day = next(p for p in pieces(old, path) if fact_id(scope.who, p[2]) == fid)
            put = ['- ' + said] if f['always'] else ([day] if day else []) + said.split('\n')
            lines = old.split('\n')
            new = '\n'.join(lines[:a] + put + lines[b:])
            if len(new.strip()) > (files.CORE_MAX if f['always'] else files.NOTE_MAX):
                raise Refused('There is no room for that much here. Say it in fewer words.')

            known = self._origins()
            known[new_id] = dict(known.get(fid) or {'by': '', 'at': 0}, changed=_ms())
            self.track(scope, lambda: self.lib.write(full, new), by='person', what='changed')
            return new_id

    def forget(self, scope, fid):
        with self.lock:
            f = self._find(scope, fid)
            self.track(scope, lambda: self._cut(scope, f['path'], fid), by='person', what='forgotten')
            return f['text']

    def always(self, scope, fid, on, topic=''):
        """Tell it before every job, or only when a job is about it."""
        with self.lock:
            f = self._find(scope, fid)
            if f['always'] == bool(on):
                return fid
            path = 'MEMORY.md' if on else 'notes/%s.md' % (files.topic_name(topic) or files.topic_name(MORE))
            return self._move(scope, f, scope, path, 'always' if on else 'sometimes')

    def give(self, scope, fid, to):
        """Move it to another memory: the team's, a coworker's or a project's."""
        with self.lock:
            f = self._find(scope, fid)
            if to.who == scope.who:
                return fid
            return self._move(scope, f, to, f['path'], 'moved')

    def _move(self, scope, f, to, path, what):
        text = f['text']
        new_id = fact_id(to.who, text)
        there = any(x['id'] == new_id and x['path'] == path for x in self._in(to, path))
        if not there:
            self._put(to, path, text, f['date'])        # in its new place before it leaves the old one
        self._cut(scope, f['path'], f['id'])
        known = self._origins()         # the old place keeps its record too, for when this is put back
        if f['id'] in known and new_id not in known:
            known[new_id] = dict(known[f['id']])
            self._keep('facts')
        flat = _flat(text) if path == 'MEMORY.md' else text
        self._log(what, 'person', '', [dict(f, who=scope.who)],
                  [] if there else [dict(f, who=to.who, path=path, text=flat, always=path == 'MEMORY.md')])
        return fact_id(to.who, flat)

    # ── putting a change back ────────────────────────────────────────────────
    def changes(self, most=60):
        with self.lock:
            def say(fs):
                return [dict(f, text='%s: %s' % (page_title(f['path'], f['text']), opening(f['text'])) if is_page(f['path']) else f['text'])
                        for f in fs]
            return [dict(c, gone=say(c['gone']), new=say(c['new'])) for c in reversed(self._changes()[-most:])]

    def undo(self, cid):
        """Put back what one change took away and take away what it added.
        What has been changed again since is left as it is."""
        with self.lock:
            c = next((c for c in self._changes() if c['id'] == cid), None)
            if c is None or c['undone']:
                raise Refused('That change cannot be put back any more.')
            did = 0
            for f in c['gone']:                 # back in first, so a full list stops us before anything is lost
                scope = files.scope_of(f['who'])
                fid = fact_id(f['who'], f['text'])
                if is_page(f['path']):          # put back whole, and only over what this change left there
                    now = {x['id'] for x in self._in(scope, f['path'])}
                    if now - {fact_id(n['who'], n['text']) for n in c['new']}:
                        continue
                if not any(x['id'] == fid for x in self._in(scope, f['path'])):
                    self._put(scope, f['path'], f['text'], f['date'])
                    did += 1
            for f in c['new']:
                did += bool(self._cut(files.scope_of(f['who']), f['path'], fact_id(f['who'], f['text'])))
            if not did:
                raise Refused('Nothing was left to put back: it has been changed again since.')
            c['undone'] = True
            self._keep('changes')
            return c

    # ── what a job was told ──────────────────────────────────────────────────
    def tell(self, job, title, coworker, scopes, report):
        """Keep which facts went in front of this job."""
        text = _flat(report['text'])
        with self.lock:
            told, known = [], self._origins()
            for scope in scopes:
                for f in self.of(scope):
                    page = is_page(f['path'])
                    parts = [_flat(p)[:680] for p in re.split(r'\n\s*\n', f['text'])] if page else []
                    if not (any(len(p) > 40 and p in text for p in parts) if page else _flat(f['text'])[:680] in text):
                        continue
                    told.append(dict({k: f[k] for k in ('id', 'who', 'text', 'topic', 'always', 'by', 'at')},
                                     text=opening(f['text']) if page else f['text']))
                    o = known.setdefault(f['id'], {'by': '', 'at': 0})
                    jobs = o.setdefault('jobs', [])
                    if not any(j['id'] == job for j in jobs):
                        o['used'] = o.get('used', 0) + 1
                        o['jobs'] = ([{'id': job, 'title': title, 'at': _ms()}] + jobs)[:JOBS_MAX]
            doc = self._told()
            doc.pop(job, None)
            doc[job] = {'coworker': coworker, 'at': _ms(), 'facts': told, 'left_out': report['left_out'], 'project': report['project'],
                        'others': [p['title'] for p in report['parts'] if p['kind'] in ('skill', 'skills', 'connectors')]}
            for old in list(doc)[:-TOLD_MAX]:
                del doc[old]
            self._keep('told')
            self._keep('facts')

    def told(self, job):
        with self.lock:
            return self._told().get(str(job))

    def learned(self, job):
        """What this job wrote down, that is still there."""
        with self.lock:
            ids = {i for i, o in self._origins().items() if o.get('job') == job}
            whos = {f['who'] for c in self._changes() if c['job'] == job for f in c['new']}
            return [dict(f, text='%s: %s' % (f['topic'], opening(f['text']))) if is_page(f['path']) else f
                    for w in sorted(whos) for f in self.of(files.scope_of(w)) if f['id'] in ids]
