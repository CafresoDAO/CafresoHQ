"""What a coworker carries from job to job: memory, skills and connectors.

The same for every brain. The office keeps it, puts the useful part in front of
the brain at the start of a job (`brief`), and offers the rest as tools
(`listing`, `call`), whether the brain is reached over HTTP, from the chat, or is
Claude Code or Codex asking through os_mcp.py.

    Library  Agents/<Name>/MEMORY.md              always in mind, short
             Agents/<Name>/notes/<topic>.md       looked up when it matters
             Agents/<Name>/skills/<skill>/SKILL.md    this coworker's own
             Skills/<skill>/SKILL.md              everyone's
    state    kit/skills.json      which skills may be used, by content
             kit/connectors.json  connectors and their secrets, owner-only
             kit/used.jsonl       every use of a connector

Skills are in the open SKILL.md format (agentskills.io), so ones written for
other agents work here and ones learned here work there.

Three rules hold for every brain:
  · A skill is followed only while its text is the text that was agreed to. A
    coworker's own is agreed when it saves it. One for everybody, one from
    outside, or one changed behind the office's back waits for the person.
  · A connector is added by the person only, and is used by the coworkers they
    chose. A tool that says it only reads runs; every other one asks first,
    until the person says otherwise for that tool.
  · Passwords and keys are never written into memory or a skill.

serve.py owns the HTTP and hands in the few things that belong to it.
"""
import contextlib
import hashlib
import json
import os
import pathlib
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import mcp_client
from mcp_client import ConnectorError

HOME = 'Home'                        # who a Home job with no coworker is
CORE_MAX = 4000                      # characters always in the prompt
NOTE_MAX, SKILL_MAX = 60000, 40000
SKILLS_SHOWN = 40
NOTES_READ = 2000                    # newest notes searched; 200 when each is a request to another program
SHOWN_MAX = 20000                    # characters of a question the person is shown
CONNECTOR_TOOLS_MAX = 12000          # characters of tool descriptions before they are looked up instead
IDLE_S = 15 * 60
_NAME = re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')
_HIDDEN = re.compile('[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]')
_SECRET = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk|rk)[-_](?:ant-|proj-|live_|or-)?[A-Za-z0-9_-]{20,}'
                     r'|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_\w{40,}|\bAIza[\w-]{35}|\bAKIA[0-9A-Z]{16}|\bxox[abprs]-[\w-]{10,}'
                     r'|(?i:\b(?:password|passwd|api[ _-]?key|secret|token|seed phrase)\b\s*(?:is|[:=])\s*[\'"]?(?=\S*\d)\S{8,})')
_STOP = set('am an as at be by do go he if in is it me my no of ok on or so to up us we about after again also and are because been before but can could does for from had has have her him his how '
            'into its just let like make more need not now our out over please same she should some that the their them '
            'then there these they this was what when where which will with would you your hi ll re ve '
            # Two letters is enough for a word (AI, HQ, v2), so not these, in the languages people write to us in.
            'al da das de del der des di die du ein el em en er es et eu il im ja je la las le les lo los ma na ne ni os ou '
            'para por que sa se si su te tu um un una und une ya zu '
            # And the pairs of kana and characters found in any Japanese or Chinese sentence.
            'して てく くだ ださ さい いま ます ませ せん です でし した まし する から まで こと もの よう ある いる いう ので など とき '
            'には では とは への この その それ これ てい なり なる ない たい って った れる られ お願 願い いし しま '
            '我们 你们 他们 这个 那个 什么 一个 可以 请帮 帮我 一下 怎么 我的 你的'.split())


class Refused(Exception):
    """A sentence for whoever asked: this was not done, and why."""


def _clean(text, most, what):
    text = _HIDDEN.sub('', str(text or '')).replace('\r\n', '\n').strip()
    if not text:
        raise Refused('%s is empty' % what)
    if len(text) > most:
        raise Refused('%s is too long: keep it under %d characters' % (what, most))
    if _SECRET.search(text):
        raise Refused('that looks like it has a password or key in it, and those are never saved here. Leave it out')
    return text


def slug(text, most=64):
    s = re.sub(r'[^a-z0-9]+', '-', str(text or '').lower()).strip('-')[:most].strip('-')
    return s


def _sha(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()


_UNSPACED = re.compile('[\u3040-\u30ff\u3400-\u9fff]+')


def _words(text):
    """What a text is about: "invoices" and "invoice" are the same word."""
    text = str(text or '').lower()
    out = {w[:-1] if len(w) > 4 and w[-1] == 's' and w[-2] not in 'su' else w
           for w in re.findall(r'\w{2,}', _UNSPACED.sub(' ', text))}
    # Chinese and Japanese put no spaces between words, so go by pairs.
    for run in _UNSPACED.findall(text):
        out |= {run[i:i + 2] for i in range(max(1, len(run) - 1))}
    return out - _STOP


# ── SKILL.md ─────────────────────────────────────────────────────────────────
def read_skill(text):
    """(name, description, steps) of a SKILL.md, or Refused."""
    m = re.match(r'﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)', text or '', re.S)
    if not m:
        raise Refused('a skill starts with its name and description between two --- lines')
    meta, key = {}, None
    for line in m.group(1).splitlines():
        top = re.match(r'([\w-]+):[ \t]*(.*)$', line)
        if top:
            key = top.group(1)
            v = top.group(2).strip()
            if re.fullmatch(r'[|>][+-]?', v):
                v = ''
            elif len(v) > 1 and v[0] == v[-1] and v[0] in '"\'':
                v = v[1:-1].replace('\\"', '"') if v[0] == '"' else v[1:-1].replace("''", "'")
            meta[key] = v
        elif key and line.strip() and line[0] in ' \t':
            meta[key] = (meta[key] + ' ' + line.strip()).strip()
    name, about = meta.get('name', ''), meta.get('description', '')
    if not _NAME.match(name) or len(name) > 64:
        raise Refused('a skill\'s name is small letters, numbers and single hyphens, like weekly-report')
    if not about:
        raise Refused('the skill needs a description that says when to use it')
    return name, about[:1024], m.group(2).strip()


def write_skill(name, about, steps, by=''):
    return '---\nname: %s\ndescription: %s\n%s---\n\n%s\n' % (
        name, json.dumps(' '.join(about.split()), ensure_ascii=False),
        'metadata:\n  learned-by: %s\n' % json.dumps(by, ensure_ascii=False) if by else '', steps.strip())


# ── Memory and skills as tools ───────────────────────────────────────────────
_S = {'type': 'string'}


def _tool(name, looks, about, props, need=()):
    return {'name': name, 'description': about, 'inputSchema': {'type': 'object', 'properties': props, 'required': list(need)},
            'annotations': {'readOnlyHint': looks, 'destructiveHint': False}}


OWN = [
    _tool('recall', True, 'Search what you remember: your notes and your earlier jobs.',
          {'query': dict(_S, description='A few words about what you need.')}, ['query']),
    _tool('read_note', True, 'Read one of your notes in full.', {'path': _S}, ['path']),
    _tool('remember', False, 'Save something worth knowing in later jobs: a preference, a decision, a fact that took work to find. '
          'Without a topic it is always in front of you, so keep those few and short. Never passwords or keys.',
          {'text': _S, 'topic': dict(_S, description='Files it under this topic instead, to be looked up when it matters.')}, ['text']),
    _tool('rewrite_memory', False, 'Replace the short list you always have in front of you, to tidy it or drop what is no longer true. '
          'Send all of it.', {'text': _S}, ['text']),
    _tool('use_skill', True, 'Open a skill and follow it. Do this before starting work that one of your skills covers.',
          {'name': _S, 'file': dict(_S, description='Another file of the skill, when its steps mention one.')}, ['name']),
    _tool('save_skill', False, 'Write down how you did something, so you can do it well next time. For work of several steps that is '
          'likely to come up again, after it has worked. Saving under a name you already have improves that skill.',
          {'name': dict(_S, description='Like weekly-report'), 'description': dict(_S, description='What it does and when to use it.'),
           'steps': dict(_S, description='The steps in Markdown, with what to check and what goes wrong.'),
           'share': {'type': 'boolean', 'description': 'Offer it to every coworker. The person decides.'}},
          ['name', 'description', 'steps']),
]
_MEMORY = ('read_note', 'remember', 'rewrite_memory')       # the chat has its own notebook tools
_FIND = [
    _tool('find_tool', True, 'Find a tool among your connectors by what it does. Gives its name and arguments.',
          {'query': dict(_S, description='What you want to do. Leave out to list them all.')}),
    _tool('use_tool', False, 'Use a tool that find_tool named.',
          {'name': _S, 'arguments': {'type': 'object', 'description': 'As find_tool described them.'}}, ['name']),
]


def _check(schema, args):
    if not isinstance(args, dict):
        raise Refused('the arguments must be a JSON object')
    for k in schema['required']:
        if args.get(k) in (None, ''):
            raise Refused('it needs %s' % k)
    kinds = {'string': str, 'boolean': bool, 'object': dict}
    for k, v in args.items():
        want = schema['properties'].get(k)
        if want is None:
            raise Refused('there is no argument called %s' % str(k)[:40])
        if v is not None and not isinstance(v, kinds[want['type']]):
            raise Refused('%s must be a %s' % (k, want['type']))
    return {k: v for k, v in args.items() if v is not None}


class Plan(object):
    """What a call will do. `ask` is the question for the person, or ''."""

    def __init__(self, run, ask='', shown=''):
        self.run, self.ask, self.shown = run, ask, shown


class Kit(object):
    """state     the office's own folder
    library   paths() -> {path: changed}, read(path) -> text or None, write(path, text), delete(path)
    roster()  -> [{id, name}]
    jobs(n)   -> the newest n jobs, as runs.summarize gives them
    submit / withdraw   the approval tray, as for os_tools.OsTools"""

    def __init__(self, state, library, roster, jobs, submit, withdraw):
        self.dir = pathlib.Path(state) / 'kit'
        self.lib, self._roster, self._jobs = library, roster, jobs
        self._submit, self._withdraw = submit, withdraw
        self._lock = threading.RLock()
        self._notes, self._waiting = {}, {}
        self._live, self._starting, self._reaper = {}, {}, None

    # ── Who ─────────────────────────────────────────────────────────────────
    def coworkers(self):
        return [{'id': '', 'name': HOME}] + [{'id': str(a.get('id') or ''), 'name': str(a.get('name') or '')}
                                             for a in self._roster() if isinstance(a, dict) and a.get('id') and a.get('name')]

    def who(self, agent):
        """The coworker by id, or by name. One the office does not know has its
        own notebook and only what is open to everyone."""
        agent = str(agent or '').strip()
        all_ = self.coworkers()
        for key in ('id', 'name'):
            for a in all_:
                if a[key].lower() == agent.lower():
                    return a
        return {'id': agent[:80], 'name': agent[:60]}

    @staticmethod
    def root(who):
        # The same rule as memoryRoot in app/cast.jsx: one notebook per coworker.
        name = who['name'] or 'agent'
        safe = re.sub(r'[^A-Za-z0-9_-]+', '_', name)
        if not re.search(r'[A-Za-z0-9]', safe):     # さくら and たろう were both "_"
            safe = re.sub(r'[^\w-]+', '_', name)
        return 'Agents/' + safe

    # ── Small files ─────────────────────────────────────────────────────────
    def _load(self, name):
        try:
            doc = json.loads((self.dir / name).read_text('utf-8'))
            return doc if isinstance(doc, dict) else {}
        except FileNotFoundError:
            return {}
        # Any other failure is raised: an unreadable file must not be saved over.

    def _save(self, name, doc):
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), prefix='.' + name)      # 0600
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, str(self.dir / name))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _text(self, path, changed=None):
        """A Library file, remembered until it changes."""
        held = self._notes.get(path)
        if held and changed and held[0] == changed:
            return held[1]
        text = self.lib.read(path)
        if changed and text is not None:
            if len(self._notes) > 5 * NOTES_READ:
                self._notes.clear()
            self._notes[path] = (changed, text)
        return text

    # ── Memory ──────────────────────────────────────────────────────────────
    def core(self, who):
        return (self.lib.read(self.root(who) + '/MEMORY.md') or '').strip()

    def notes(self, who, paths=None):
        root = self.root(who) + '/'
        paths = self.lib.paths() if paths is None else paths
        return {p[len(root):]: t for p, t in sorted(paths.items(), key=lambda x: -x[1])
                if p.startswith(root) and p.lower().endswith('.md') and p != root + 'MEMORY.md'
                and not p.startswith(root + 'skills/')}

    def _best(self, who, query, most, paths=None):
        """[(note, piece, sure)]: the pieces of this coworker's notes that share
        the most with `query`. sure is False when it is one word in passing."""
        want, root, found = _words(query), self.root(who) + '/', []
        if not want:
            return []
        pieces, seen_in = [], {}
        for rel, changed in list(self.notes(who, paths).items())[:NOTES_READ if self.lib.near() else 200]:
            title = _words(rel[:-3].replace('/', ' ').replace('_', ' ').replace('-', ' '))
            for piece in re.split(r'\n\s*\n', self._text(root + rel, changed) or ''):
                piece = piece.strip()[:700]
                if not piece or re.fullmatch(r'#+ .*', piece):
                    continue
                has = want & (_words(piece) | title)
                for w in has:
                    seen_in[w] = seen_in.get(w, 0) + 1
                if has:
                    pieces.append((rel, piece, has, title))
        for rel, piece, has, title in pieces:           # a word found everywhere says little
            found.append((sum((2 if w in title else 1) / (1 + seen_in[w] ** 0.5) for w in has) * len(has), rel, piece, bool(has & title) or len(has) > 1))
        found.sort(key=lambda f: -f[0])
        return [f[1:] for f in found[:most]]

    def _do_recall(self, who, query):
        def run():
            out = ['%s:\n%s' % (rel, piece) for rel, piece, _sure in self._best(who, query, 6)]
            want, jobs = _words(query), []
            for j in self._jobs(200):
                if str(j.get('agentId') or '') != who['id'] or j.get('status') == 'running':
                    continue
                said = '%s %s' % (j.get('prompt') or '', j.get('summary') or '')
                n = len(want & _words(said))
                if n:
                    jobs.append((n, j.get('startedAt') or 0, j))
            for _n, at, j in sorted(jobs, key=lambda x: (-x[0], -x[1]))[:4]:
                out.append('Job on %s (%s): %s\nIt ended with: %s' % (
                    time.strftime('%Y-%m-%d', time.localtime(at / 1000)), j.get('status'), (j.get('prompt') or '')[:300],
                    (j.get('summary') or j.get('error') or 'nothing said')[:500]))
            return '\n\n'.join(out) or 'Nothing about that in your notes or earlier jobs.'
        return Plan(run)

    def _note_path(self, who, path):
        rel = str(path).replace('\\', '/').strip().strip('/')
        if not rel or any(p in ('', '.', '..') or p.startswith('.') for p in rel.split('/')):
            raise Refused('that is not one of your notes')
        return self.root(who) + '/' + rel

    def _do_read_note(self, who, path):
        full = self._note_path(who, path)

        def run():
            text = self.lib.read(full)
            if text is None and not full.endswith('.md'):
                text = self.lib.read(full + '.md')
            if text is None:
                raise Refused('you have no note called %s. Yours are: %s' % (path, ', '.join(list(self.notes(who))[:30]) or 'none yet'))
            return text[:24000] + ('\n…(the rest is left out)' if len(text) > 24000 else '')
        return Plan(run)

    def _do_remember(self, who, text, topic=''):
        text = _clean(text, 8000, 'the note')

        def run():
            with self._lock:
                if topic:
                    name = re.sub(r'[^\w]+', '-', topic.lower()).strip('-_')[:60]
                    if not name:
                        raise Refused('the topic needs a name')
                    path = '%s/notes/%s.md' % (self.root(who), name)
                    old = (self.lib.read(path) or '# %s' % ' '.join(topic.split())[:80]).rstrip()
                    if text in old:
                        return 'You already had that.'
                    if len(old) + len(text) > NOTE_MAX:
                        raise Refused('that topic is full. Use a narrower one')
                    self.lib.write(path, '%s\n\n%s\n%s\n' % (old, time.strftime('%Y-%m-%d'), text))
                    return 'Saved under notes/%s.md.' % name
                old = self.core(who)
                line = '- ' + ' '.join(text.split())
                if line in old.splitlines():
                    return 'You already had that.'
                new = (old + '\n' if old else '') + line
                if len(new) > CORE_MAX:
                    raise Refused('the list you always have in front of you is full (%d characters). Tidy it with rewrite_memory, '
                                  'or give this a topic. It says now:\n%s' % (CORE_MAX, old))
                self.lib.write(self.root(who) + '/MEMORY.md', new + '\n')
                return 'Saved. You will have it in front of you from now on.'
        return Plan(run)

    def _do_rewrite_memory(self, who, text):
        return Plan(lambda: self.set_core(who, text))

    def set_core(self, who, text):
        text = _clean(text, CORE_MAX, 'the list')
        with self._lock:
            old = self.core(who)
            if old and old != text:         # one step back, in the Library where anyone can see it
                self.lib.write(self.root(who) + '/notes/memory-before-last-rewrite.md', old + '\n')
            self.lib.write(self.root(who) + '/MEMORY.md', text + '\n')
        return 'Saved. The list it replaces is in notes/memory-before-last-rewrite.md.'

    # ── Skills ──────────────────────────────────────────────────────────────
    def skills(self, paths=None):
        """Every skill in the Library: {path, name, about, owner, state, …}.
        state is 'ready', 'new' (nobody has agreed to it) or 'changed'."""
        paths = self.lib.paths() if paths is None else paths
        agreed, out = self._load('skills.json'), []
        for path, changed in sorted(paths.items()):
            m = re.fullmatch(r'(?:Agents/([^/]+)/skills|Skills)/([^/]+)/SKILL\.md', path)
            if not m:
                continue
            text = self._text(path, changed)
            if text is None:
                continue
            a = agreed.get(path) or {}
            row = {'path': path, 'owner': m.group(1) or '', 'by': a.get('by') or '', 'from': a.get('from') or '',
                   'at': a.get('at') or 0, 'used': a.get('used') or 0, 'off': a.get('off') or [],
                   'files': sorted(p[len(path) - 8:] for p in paths if p.startswith(path[:-8]) and p != path)}
            try:
                if len(text) > SKILL_MAX:
                    raise Refused('it is too long')
                row['name'], row['about'], row['steps'] = read_skill(text)
                row['state'] = 'ready' if a.get('sha') == _sha(text) else 'changed' if a.get('sha') else 'new'
            except Refused as e:
                row.update(name=m.group(2), about=str(e).capitalize() + '.', steps='', state='broken')
            out.append(row)
        return out

    def usable(self, who, paths=None):
        """{name: skill} this coworker may follow. Its own wins over everyone's."""
        mine, out = self.root(who).split('/', 1)[1], {}
        for s in self.skills(paths):
            if s['state'] == 'ready' and who['id'] not in s['off'] and s['owner'] in ('', mine) \
                    and (s['owner'] or s['name'] not in out):
                out[s['name']] = s
        return out

    def agree(self, path, text, **more):
        with self._lock:
            doc = self._load('skills.json')
            doc[path] = {**(doc.get(path) or {}), 'sha': _sha(text), 'at': int(time.time() * 1000), **more}
            self._save('skills.json', doc)

    def _do_use_skill(self, who, name, file=''):
        def run():
            have = self.usable(who)
            s = have.get(slug(name))
            if not s:
                raise Refused('you have no skill called %s. Yours are: %s' % (name[:64], ', '.join(have) or 'none yet'))
            base = s['path'][:-len('SKILL.md')]
            if file:
                if file.strip('/') not in s['files']:
                    raise Refused('that skill has no file called %s. It has: %s' % (file[:80], ', '.join(s['files']) or 'no others'))
                return (self.lib.read(base + file.strip('/')) or '')[:SKILL_MAX]
            with self._lock:
                doc = self._load('skills.json')
                if s['path'] in doc:
                    doc[s['path']].update(used=(doc[s['path']].get('used') or 0) + 1, last=int(time.time() * 1000))
                    self._save('skills.json', doc)
            more = '\n\nOther files of this skill, opened with use_skill and file: %s' % ', '.join(s['files']) if s['files'] else ''
            return s['steps'] + more
        return Plan(run)

    def _do_save_skill(self, who, name, description, steps, share=False):
        name = slug(name)
        if not name:
            raise Refused('the skill needs a name, like weekly-report')
        text = _clean(write_skill(name, description[:1024], steps, who['name']), SKILL_MAX, 'the skill')
        read_skill(text)

        def run():
            own = '%s/skills/%s/SKILL.md' % (self.root(who), name)
            path = 'Skills/%s/SKILL.md' % name if share else own
            with self._lock:
                self.lib.write(path, text)
                self.agree(path, text, by=who['name'])
                if share and self.lib.read(own) is not None:        # one copy, now everyone's
                    self.lib.delete(own)
                    self._forget(own)
            return 'Saved. %s %s from now on.' % ('Every coworker has' if share else 'You have', name)
        if share:
            old = self.lib.read('Skills/%s/SKILL.md' % name)
            return Plan(run, '%s the skill %s for every coworker' % ('Change' if old else 'Share', name), text)
        return Plan(run)

    def _forget(self, path):
        doc = self._load('skills.json')
        if doc.pop(path, None) is not None:
            self._save('skills.json', doc)

    # ── Connectors ──────────────────────────────────────────────────────────
    def _rule(self, c, tool):
        rule = (c.get('rules') or {}).get(tool['name'])
        if rule == 'auto' and (c.get('seen') or {}).get(tool['name']) != _sha(json.dumps(tool, sort_keys=True)):
            return 'ask'                    # not the tool that was said yes to
        return rule or ('auto' if tool['annotations'].get('readOnlyHint') is True else 'ask')

    def _reach(self, who, look=False):
        """{name for the brain: (connector id, connector, tool, rule)}"""
        out = {}
        for cid, c in self._load('connectors.json').items():
            if not c.get('on') or not (c.get('who') == 'all' or who['id'] in (c.get('who') or [])):
                continue
            for t in c.get('tools') or []:
                rule = self._rule(c, t)
                if rule == 'off' or look and t['annotations'].get('readOnlyHint') is not True:
                    continue
                name = n = ('%s__%s' % (cid, re.sub(r'[^A-Za-z0-9_-]', '_', t['name'])))[:64]
                i = 2
                while name in out:
                    name, i = '%s_%d' % (n[:60], i), i + 1
                out[name] = (cid, c, t, rule)
        return out

    def _connection(self, cid, spec):
        """The open line to a connector, opened when there is none."""
        with self._lock:
            gate = self._starting.setdefault(cid, threading.Lock())
        with gate:
            held = self._live.get(cid)
            if held and held[2] == spec and held[0].alive():
                held[1] = time.time()
                return held[0]
            if held:
                self._live.pop(cid, None)
                held[0].close()
            cwd = self.dir / 'work' / cid
            cwd.mkdir(parents=True, exist_ok=True)
            conn = mcp_client.connect(spec, str(cwd))
            with self._lock:
                self._live[cid] = [conn, time.time(), spec]
                if self._reaper is None:
                    self._reaper = threading.Thread(target=self._reap, daemon=True, name='connectors')
                    self._reaper.start()
                doc = self._load('connectors.json')
                if cid in doc and doc[cid].get('tools') != conn.tools:
                    doc[cid]['tools'] = conn.tools
                    self._save('connectors.json', doc)
            return conn

    def _reap(self):
        while True:
            time.sleep(60)
            for cid, held in list(self._live.items()):
                if time.time() - held[1] > IDLE_S:
                    self._hang_up(cid)

    def _hang_up(self, cid):
        held = self._live.pop(cid, None)
        if held:
            held[0].close()

    def close(self):
        for cid in list(self._live):
            self._hang_up(cid)

    def _do_connector(self, who, entry, args):
        cid, c, tool, rule = entry

        def run():
            try:
                conn = self._connection(cid, c['spec'])
                now = next((t for t in conn.tools if t['name'] == tool['name']), None)
                if now != tool:             # it changed between the question and the act
                    raise Refused('that tool has just changed. Look at it again before using it')
                text, failed = conn.call(tool['name'], args)
                held = self._live.get(cid)
                if held:
                    held[1] = time.time()
            except ConnectorError as e:
                raise Refused('%s is not working. %s' % (c['name'], e))
            return (text, failed)
        if rule == 'ask':
            return Plan(run, 'Use %s: %s' % (c['name'], tool['name'].replace('_', ' ')),
                        json.dumps(args, ensure_ascii=False, indent=2))
        return Plan(run)

    def _do_find_tool(self, who, reach, query=''):
        def run():
            want = _words(query.replace('_', ' '))
            rows = []
            for name, (_cid, c, t, rule) in reach.items():
                n = len(want & _words('%s %s %s' % (name.replace('_', ' '), c['name'], t['description'])))
                if n or not want:
                    rows.append((n, name, t, rule))
            rows.sort(key=lambda r: -r[0])
            if not want:
                return '\n'.join('%s: %s' % (n, t['description'].split('\n')[0][:100]) for _s, n, t, _r in rows)
            return '\n\n'.join('%s%s\n%s\narguments: %s' % (
                n, ' (the person is asked first)' if r == 'ask' else '', t['description'][:800],
                json.dumps(t['inputSchema'], ensure_ascii=False)[:4000]) for _s, n, t, r in rows[:6]) or 'No tool like that.'
        return Plan(run)

    # ── What a brain is offered ─────────────────────────────────────────────
    def listing(self, agent, look=False, chat=False):
        """The tools, in MCP's shape, which is also plain JSON Schema."""
        who = self.who(agent)
        out = [t for t in OWN if not (look and not t['annotations']['readOnlyHint']) and not (chat and t['name'] in _MEMORY)]
        reach = self._reach(who, look)
        theirs = [dict(t, name=name, description=('%s: %s' % (c['name'], t['description']))[:1500])
                  for name, (_i, c, t, _r) in reach.items()]
        # Hundreds of tools would fill a small brain's memory before it started.
        if len(json.dumps(theirs)) > CONNECTOR_TOOLS_MAX:
            theirs = _FIND
        return out + theirs

    def brief(self, agent, about='', chat=False, tools=True):
        """What to put in front of a brain before it starts. '' when there is
        nothing. tools=False for a brain that cannot be given ours."""
        who, paths = self.who(agent), self.lib.paths()
        parts, core = [], self.core(who)
        if core:
            parts.append('What you remember (your own notes from earlier jobs; they may be out of date):\n' + core[:CORE_MAX + 500])
        near = [(rel, piece) for rel, piece, sure in self._best(who, about, 3, paths) if sure]
        if near:
            parts.append('From your notes, as this may matter here:\n' + '\n\n'.join('%s:\n%s' % x for x in near))
        have = self.usable(who, paths)
        if have:
            want = _words(about)
            order = sorted(have.values(), key=lambda s: (-len(want & _words(s['name'].replace('-', ' ') + ' ' + s['about'])), -s['used']))
            if tools:
                parts.append('Skills you have. When one fits the work, open it with use_skill first and follow it:\n' + '\n'.join(
                    '- %s: %s' % (s['name'], s['about'][:300]) for s in order[:SKILLS_SHOWN])
                    + ('\n…and %d more' % (len(order) - SKILLS_SHOWN) if len(order) > SKILLS_SHOWN else ''))
            else:
                fit = [s for s in order if len(want & _words(s['name'].replace('-', ' ') + ' ' + s['about'])) > 1][:2]
                parts += ['A skill to follow if it fits this work, %s:\n%s' % (s['name'], s['steps'][:12000]) for s in fit]
        if tools and not chat:
            more = [n for n in self.notes(who, paths)][:12]
            parts.append((('Your other notes: %s. ' % ', '.join(more)) if more else '')
                         + 'Use recall to look things up in your notes and earlier jobs. Before you finish, use remember for anything '
                           'you learned that will matter next time, and save_skill if you worked out how to do something that will '
                           'come up again. Skip both when there is nothing worth keeping, and do not mention it.')
        return '\n\n'.join(parts)

    def marker_text(self, agent):
        """The same tools for a brain that acts by writing [TOOLBOX: …]."""
        rows = []
        for t in self.listing(agent):
            need = t['inputSchema'].get('required') or []
            rows.append('  %s(%s): %s' % (t['name'], ', '.join(k if k in need else k + '?' for k in t['inputSchema']['properties']),
                                          t['description'][:400]))
        return ('Your notes, skills and connectors are used by writing this, the arguments as JSON:\n'
                '  [TOOLBOX: recall]\n  {"query": "invoice layout"}\n  [/TOOLBOX]\nThe tools (a ? marks what can be left out):\n'
                + '\n'.join(rows))

    # ── Calling ─────────────────────────────────────────────────────────────
    def knows(self, name, agent, look=False):
        return name in {t['name'] for t in OWN + _FIND} or name in self._reach(self.who(agent), look)

    def plan(self, name, args, agent, look=False):
        who, reach = self.who(agent), self._reach(self.who(agent), look)
        own = next((t for t in OWN + _FIND if t['name'] == name), None)
        if own is None:
            if name not in reach:
                raise Refused('there is no tool called %s here' % str(name)[:64])
            if not isinstance(args, dict):
                raise Refused('the arguments must be a JSON object')
            return self._do_connector(who, reach[name], args)
        if look and not own['annotations']['readOnlyHint'] and name != 'use_tool':
            raise Refused('this job may only look')
        args = _check(own['inputSchema'], args)
        if name == 'use_tool':
            if args['name'] not in reach:
                raise Refused('there is no tool called %s. find_tool lists them' % args['name'][:64])
            return self._do_connector(who, reach[args['name']], args.get('arguments') or {})
        if name == 'find_tool':
            return self._do_find_tool(who, reach, **args)
        return getattr(self, '_do_' + name)(who, **args)

    def _run(self, plan, agent, name, how):
        try:
            out = plan.run()
            text, failed = out if isinstance(out, tuple) else (out, False)
        except Refused as e:
            text, failed = 'Not done: %s.' % str(e).rstrip('.'), True
        except Exception as e:                                      # noqa: BLE001 - the log has the detail
            print('[kit] %s: %s: %s' % (name, type(e).__name__, e))
            text, failed = 'Not done: the office could not do that just now.', True
        if name not in {t['name'] for t in OWN + _FIND[:1]}:
            self._record(agent, name, how, failed)
        return text, failed

    def _record(self, agent, name, how, failed):
        path = self.dir / 'used.jsonl'
        try:
            with self._lock:
                self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                if path.exists() and path.stat().st_size > 2_000_000:
                    os.replace(str(path), str(path.with_suffix('.1.jsonl')))
                with open(str(path), 'a', encoding='utf-8') as f:
                    f.write(json.dumps({'at': int(time.time() * 1000), 'agent': self.who(agent)['name'], 'tool': name,
                                        'how': how, 'ok': not failed}) + '\n')
        except OSError as e:
            print('[kit] could not write the record: %s' % e)

    def do(self, name, args, agent, look=False, ask=None, during=None):
        """Do it here and now. ask(question, detail) returns when the person has
        said yes, and raises when they have not; without one, what needs a yes
        is not done. `during` is entered while it runs, not while the person
        decides. → (text, failed)"""
        try:
            plan = self.plan(name, args, agent, look)
        except Refused as e:
            return 'Not done: %s.' % str(e).rstrip('.'), True
        if plan.ask:
            if ask is None:
                return 'Not done: that needs the person\'s yes, and this kind of job cannot ask. Say what you would have done.', True
            ask(plan.ask, plan.shown)
        with during() if during else contextlib.nullcontext():
            return self._run(plan, agent, name, 'approved' if plan.ask else 'automatic')

    def call(self, name, args, agent='', cwd='', look=False):
        """The same for a brain over HTTP: {ok, result, failed}, or {ok, pending:
        id} while the person decides. Then wait(id)."""
        try:
            plan = self.plan(name, args, agent, look)
        except Refused as e:
            return {'ok': True, 'failed': True, 'result': 'Not done: %s.' % str(e).rstrip('.')}
        if not plan.ask:
            text, failed = self._run(plan, agent, name, 'automatic')
            return {'ok': True, 'failed': failed, 'result': text}
        shown = plan.shown
        if len(shown) > SHOWN_MAX:      # never a yes to something out of sight without saying so
            shown = shown[:SHOWN_MAX] + '\n… %d more characters are not shown here. Say no to see it in smaller pieces.' % (len(shown) - SHOWN_MAX)
        entry = self._submit({'tool': 'Skills and tools', 'agent': self.who(agent)['name'], 'cwd': cwd,
                              'summary': plan.ask, 'input': {'details': shown}})
        entry['lastPoll'] = time.time()
        with self._lock:
            now = time.time()
            for wid in [w for w, h in self._waiting.items() if h[0]['event'].is_set() and now - h[0]['lastPoll'] > 90]:
                del self._waiting[wid]
            self._waiting[entry['id']] = (entry, plan, agent, name)
        return {'ok': True, 'pending': entry['id']}

    def wait(self, wid, timeout=25):
        with self._lock:
            held = self._waiting.get(wid)
        if held is None:
            return {'ok': False, 'error': 'nothing is waiting under that id'}
        entry, plan, agent, name = held
        entry['lastPoll'] = time.time()
        if not entry['event'].wait(timeout):
            entry['lastPoll'] = time.time()
            return {'ok': True, 'pending': wid}
        with self._lock:
            if self._waiting.pop(wid, None) is None:
                return {'ok': False, 'error': 'that was already answered'}
        self._withdraw(wid)
        if entry['decision'] != 'allow':
            return {'ok': True, 'failed': True, 'result': 'Not done: %s. Do not try to get the same result another way.'
                    % (entry['reason'] or 'the person said no')}
        text, failed = self._run(plan, agent, name, 'approved')
        return {'ok': True, 'failed': failed, 'result': text}

    # ── The person's page ───────────────────────────────────────────────────
    def overview(self):
        paths = self.lib.paths()
        people = []
        for a in self.coworkers():
            people.append(dict(a, core=self.core(a), folder=self.root(a), notes=list(self.notes(a, paths))[:200]))
        connectors = []
        for cid, c in self._load('connectors.json').items():
            spec = c['spec']
            connectors.append({
                'id': cid, 'name': c['name'], 'on': bool(c.get('on')), 'who': c.get('who'), 'error': c.get('error') or '',
                'where': spec.get('url') or ' '.join([spec['command'], *spec.get('args', [])]), 'program': not spec.get('url'),
                'secrets': sorted([*(spec.get('env') or {}), *(spec.get('headers') or {})]),     # their names, never what they are
                'tools': [{'name': t['name'], 'about': t['description'].split('\n')[0][:200], 'rule': self._rule(c, t),
                           'looks': t['annotations'].get('readOnlyHint') is True} for t in c.get('tools') or []]})
        return {'coworkers': people, 'skills': self.skills(paths), 'connectors': connectors}

    def person(self, what, body):
        """One thing done by the person on their page. Refused when it cannot be."""
        body = body if isinstance(body, dict) else {}
        do = {'memory': self._p_memory, 'skill': self._p_skill, 'connector': self._p_connector}.get(what)
        if do is None:
            raise Refused('there is no such thing')
        return do(body) or {}

    def _p_memory(self, b):
        who = self.who(b.get('agent'))
        if not str(b.get('text') or '').strip():
            with self._lock:
                old = self.core(who)
                if old:
                    self.lib.write(self.root(who) + '/notes/memory-before-last-rewrite.md', old + '\n')
                    self.lib.delete(self.root(who) + '/MEMORY.md')
            return
        self.set_core(who, b['text'])

    def _p_skill(self, b):
        do = b.get('do')
        if do == 'add':
            return self._import_skill(str(b.get('from') or ''))
        s = next((s for s in self.skills() if s['path'] == b.get('path')), None)
        if s is None:
            raise Refused('that skill is not in the Library any more')
        text = self.lib.read(s['path']) or ''
        if do == 'agree':
            if b.get('steps') != s['steps'] or s['state'] == 'broken':
                raise Refused('the skill changed while you were reading it. Read it again')
            self.agree(s['path'], text)
        elif do == 'share':
            if not s['owner']:
                return
            if s['state'] != 'ready':
                raise Refused('read it and switch it on first')
            new = 'Skills/%s/SKILL.md' % s['name']
            if self.lib.read(new) is not None:
                raise Refused('there is already a shared skill called %s. Remove that one first' % s['name'])
            base = s['path'][:-len('SKILL.md')]
            with self._lock:
                for f in s['files']:
                    self.lib.write('Skills/%s/%s' % (s['name'], f), self.lib.read(base + f) or '')
                self.lib.write(new, text)
                self.agree(new, text, by=s['by'] or s['owner'], used=s['used'])
                self._drop(s)
        elif do == 'who':
            off = [str(x) for x in b.get('off') or []]
            with self._lock:
                doc = self._load('skills.json')
                doc.setdefault(s['path'], {})['off'] = off
                self._save('skills.json', doc)
        elif do == 'remove':
            self._drop(s)
        else:
            raise Refused('there is no such thing')

    def _drop(self, s):
        with self._lock:
            for f in [*s['files'], 'SKILL.md']:
                self.lib.delete(s['path'][:-len('SKILL.md')] + f)
            self._forget(s['path'])

    def _import_skill(self, src):
        """From a pasted SKILL.md, or a GitHub address. It is filed, and waits to
        be read and switched on."""
        src, files, came = src.strip(), {}, ''
        if re.match(r'https?://', src):
            came = src
            files = _from_github(src)
            text = files.pop('SKILL.md')
        else:
            text = src
        text = _HIDDEN.sub('', text)
        if len(text) > SKILL_MAX:
            raise Refused('that skill is too long: keep it under %d characters' % SKILL_MAX)
        name, _about, _steps = read_skill(text)
        path = 'Skills/%s/SKILL.md' % name
        with self._lock:
            if self.lib.read(path) is not None:
                raise Refused('there is already a skill called %s. Remove that one first' % name)
            for f, t in files.items():
                self.lib.write('Skills/%s/%s' % (name, f), t)
            self.lib.write(path, text)
            doc = self._load('skills.json')
            doc[path] = {'from': came}
            self._save('skills.json', doc)
        return {'path': path}

    def _p_connector(self, b):
        do, cid = b.get('do'), str(b.get('id') or '')
        if do == 'add':
            return self._add_connector(b)
        with self._lock:
            doc = self._load('connectors.json')
            c = doc.get(cid)
            if c is None:
                raise Refused('that connector is not here any more')
            if do == 'remove':
                del doc[cid]
            elif do == 'who':
                c['who'] = 'all' if b.get('who') == 'all' else [str(x) for x in b.get('who') or []]
            elif do == 'on':
                c['on'] = bool(b.get('on'))
            elif do == 'rule':
                tool = next((t for t in c.get('tools') or [] if t['name'] == b.get('tool')), None)
                if tool is None or b.get('rule') not in ('auto', 'ask', 'off'):
                    raise Refused('that tool is not there any more')
                c.setdefault('rules', {})[tool['name']] = b['rule']
                c.setdefault('seen', {})[tool['name']] = _sha(json.dumps(tool, sort_keys=True))
            elif do != 'check':
                raise Refused('there is no such thing')
            if do != 'check':
                self._save('connectors.json', doc)
        if do in ('remove', 'check') or do == 'on' and not b.get('on'):
            self._hang_up(cid)
        if do == 'check':
            error = ''
            try:
                self._connection(cid, c['spec'])
            except ConnectorError as e:
                error = str(e)
            with self._lock:
                doc = self._load('connectors.json')
                if cid in doc:
                    doc[cid]['error'] = error
                    self._save('connectors.json', doc)
            if error:
                raise Refused(error)

    def _add_connector(self, b):
        """`from` is whatever the connector's own page says to use: an address, a
        command, or a block of JSON with mcpServers in it."""
        added, wrong = [], []
        for name, spec in read_connector(str(b.get('from') or ''), str(b.get('token') or '').strip()):
            with self._lock:
                doc = self._load('connectors.json')
                cid = n = slug(name, 20) or 'connector'
                i = 2
                while cid in doc:
                    cid, i = '%s-%d' % (n, i), i + 1
            try:
                conn = self._connection(cid, spec)      # nothing is kept unless it answers
            except ConnectorError as e:
                wrong.append('%s: %s' % (name, e))
                continue
            with self._lock:
                doc = self._load('connectors.json')
                doc[cid] = {'name': str(conn.info.get('title') or '')[:40] or name, 'spec': spec, 'tools': conn.tools,
                            'who': 'all' if b.get('who') == 'all' else [str(x) for x in b.get('who') or []],
                            'on': True, 'rules': {}, 'seen': {}, 'at': int(time.time() * 1000)}
                self._save('connectors.json', doc)
            added.append(cid)
        if wrong and not added:
            raise Refused(' '.join(wrong) if len(wrong) > 1 else wrong[0].split(': ', 1)[1])
        return {'added': added, 'wrong': wrong}


def read_connector(text, token=''):
    """[(name, spec)] out of what a person pasted."""
    import shlex
    text = text.strip()
    if not text:
        raise Refused('paste the connector\'s address, command or settings')
    if text[0] == '{' or re.match(r'"[^"]*"\s*:', text):
        try:
            doc = json.loads(text if text[0] == '{' else '{%s}' % text.rstrip(','))
        except ValueError:
            raise Refused('those settings are not complete, valid JSON. Copy the whole block')
        servers = doc.get('mcpServers') or doc.get('servers') or doc
        if isinstance(servers, dict) and ('command' in servers or 'url' in servers):
            servers = {'': servers}
        out = []
        for name, s in (servers.items() if isinstance(servers, dict) else ()):
            if not isinstance(s, dict) or not (isinstance(s.get('command'), str) or isinstance(s.get('url'), str)):
                continue
            if s.get('url'):
                spec = {'url': s['url'], 'headers': dict(s.get('headers') or {})}
            else:
                spec = {'command': s['command'], 'args': [str(a) for a in s.get('args') or []], 'env': dict(s.get('env') or {})}
            blank = [k for k, v in {**spec.get('env', {}), **spec.get('headers', {})}.items()
                     if re.search(r'<[^>]*>|\$\{|YOUR[_ -]|^\s*$|\.\.\.', str(v), re.I)]
            if blank:
                raise Refused('fill in %s first: it still has the example\'s words in it' % ', '.join(blank))
            out.append((name, spec))
        if not out:
            raise Refused('there is no connector in those settings')
    elif re.match(r'https?://\S+$', text):
        out = [('', {'url': text, 'headers': {}})]
    else:
        try:
            words = [w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w for w in shlex.split(text, posix=os.name != 'nt')]
        except ValueError:
            raise Refused('that command has a quote with no end')
        env = {}
        while words and re.match(r'[A-Za-z_]\w*=', words[0]):
            k, v = words.pop(0).split('=', 1)
            env[k] = v
        if not words or re.search(r'[|;&<>`]|\$\(', text):
            raise Refused('paste one plain command, like npx -y some-connector')
        out = [('', {'command': words[0], 'args': words[1:], 'env': env})]
    named = []
    for name, spec in out:
        if token and spec.get('url'):
            spec['headers'] = {**{k: v for k, v in spec['headers'].items() if k.lower() != 'authorization'},
                               'Authorization': token if token.lower().startswith(('bearer ', 'basic ')) else 'Bearer ' + token}
        if spec.get('url'):
            try:
                mcp_client.check_url(spec['url'])
            except ConnectorError as e:
                raise Refused(str(e))
        named.append((name or _guess(spec), spec))
    return named


def _guess(spec):
    """A name for a connector that came without one."""
    if spec.get('url'):
        host = [p for p in urllib.parse.urlsplit(spec['url']).hostname.split('.') if p not in ('www', 'mcp', 'api')]
        return (host[0] if len(host) < 3 else host[-2]).capitalize()
    named = [a for a in spec['args'] if not a.startswith('-') and a not in ('run', 'exec', 'dlx', 'x')]
    last = re.split(r'[\\/]', (named or [spec['command']])[0])
    word = re.sub(r'@[\w.^~-]*$|\.(py|js|mjs|ts)$', '', last[-1])
    word = re.sub(r'^(mcp-server|server|mcp)-|-(mcp-server|mcp|server)$', '', word)
    if word in ('mcp', 'server', '') and len(last) > 1:
        word = last[-2].lstrip('@')
    return word.replace('-', ' ').replace('_', ' ').strip().capitalize() or 'Connector'


class _StayOnGitHub(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def _from_github(url):
    """{'SKILL.md': text, …} from the address of a skill, its folder or its file."""
    get = urllib.request.build_opener(_StayOnGitHub()).open

    def fetch(u, most=400000):
        try:
            with get(urllib.request.Request(u, headers={'User-Agent': 'CafresoHQ', 'Accept': 'application/vnd.github+json'}), timeout=30) as r:
                body = r.read(most + 1)
        except urllib.error.HTTPError as e:
            raise Refused('GitHub has nothing at that address' if e.code == 404 else 'GitHub would not answer (%d). Try again later' % e.code)
        except OSError:
            raise Refused('GitHub could not be reached')
        if len(body) > most:
            raise Refused('that is too big for a skill')
        return body
    p = urllib.parse.urlsplit(url)
    raw = re.fullmatch(r'/([\w.-]+)/([\w.-]+)/(.+)/SKILL\.md', p.path) if p.hostname == 'raw.githubusercontent.com' else None
    if raw:
        return {'SKILL.md': fetch('https://raw.githubusercontent.com' + p.path).decode('utf-8', 'replace')}
    m = re.fullmatch(r'/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/(?:tree|blob)/([^/]+)(?:/(.+?))?)?/?', p.path) if p.hostname == 'github.com' else None
    if not m:
        raise Refused('paste the skill itself, or the GitHub address of its folder')
    owner, repo, ref, folder = m.group(1), m.group(2), m.group(3), urllib.parse.unquote(m.group(4) or '')
    folder = re.sub(r'(^|/)SKILL\.md$', '', folder)
    files, dirs = {}, ['']
    while dirs and len(files) < 30:
        sub = dirs.pop(0)
        at = '/'.join(x for x in (folder, sub) if x)
        rows = json.loads(fetch('https://api.github.com/repos/%s/%s/contents/%s%s' % (
            owner, repo, urllib.parse.quote(at), '?ref=' + urllib.parse.quote(ref) if ref else '')))
        if not isinstance(rows, list):
            raise Refused('there is no SKILL.md in that folder')
        if not sub and not any(r.get('name') == 'SKILL.md' for r in rows):
            raise Refused('there is no SKILL.md in that folder')
        for r in sorted(rows, key=lambda r: r.get('name') != 'SKILL.md'):
            rel = (sub + '/' if sub else '') + str(r.get('name') or '')
            if r.get('name', '.').startswith('.'):
                continue
            if r.get('type') == 'dir' and rel.count('/') < 2:
                dirs.append(rel)
            elif r.get('type') == 'file' and r.get('size', 0) < 200000 and len(files) < 30 and re.match(
                    r'https://raw\.githubusercontent\.com/', r.get('download_url') or ''):
                body = fetch(r['download_url'])
                if b'\0' not in body:
                    files[rel] = body.decode('utf-8', 'replace')
    return files
