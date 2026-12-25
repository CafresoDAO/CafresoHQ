"""Skills: how-to notes a coworker follows, in the open SKILL.md format.

    Skills/<skill>/SKILL.md                    shared with the team
    Agents/<Name>/skills/<skill>/SKILL.md      one coworker's own
    <state>/kit/skills.json                    which are agreed to, by their text

A skill is instructions a coworker will follow, so one is followed only while
its text is the text the person agreed to. A coworker's own is agreed when it
saves it. One from outside, one offered to the whole team, or one changed
behind the office's back waits for the person's yes. That rule, the layout and
skills.json are the ones coworker_kit.py uses, so both agree.

Before a skill is shown it is checked, and what is found is said in words.
"""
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

from .kit_files import Refused, HIDDEN, SECRET, SKILL_MAX, _ck, safe_name

_NAME = re.compile(r'^[a-z0-9]+(-[a-z0-9]+)*$')
FILES_MAX = 30
FILE_MAX = 200_000
FETCH_MAX = 400_000
_ROW = re.compile(r'(?:Agents/([^/]+)/skills|Skills)/([^/]+)/SKILL\.md')


def sha(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()


def slug(text, most=64):
    return re.sub(r'[^a-z0-9]+', '-', str(text or '').lower()).strip('-')[:most].strip('-')


def _own_read_skill(text):
    m = re.match(r'\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)', text or '', re.S)
    if not m:
        raise Refused('A skill starts with its name and description between two --- lines.')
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
        raise Refused('A skill\'s name is small letters, numbers and single hyphens, like weekly-report.')
    if not about:
        raise Refused('The skill needs a description that says when to use it.')
    return name, about[:1024], m.group(2).strip()


def read_skill(text):
    """(name, description, steps) of a SKILL.md, or Refused."""
    if _ck is None:
        return _own_read_skill(text)
    try:
        return _ck.read_skill(text)
    except _ck.Refused as e:
        said = str(e).rstrip('.')
        raise Refused(said[:1].upper() + said[1:] + '.')


def write_skill(name, about, steps, by=''):
    if _ck is not None:
        return _ck.write_skill(name, about, steps, by)
    return '---\nname: %s\ndescription: %s\n%s---\n\n%s\n' % (
        name, json.dumps(' '.join(about.split()), ensure_ascii=False),
        'metadata:\n  learned-by: %s\n' % json.dumps(by, ensure_ascii=False) if by else '', steps.strip())


# ── Checking a skill before a person reads it ────────────────────────────────
_TAGS = re.compile('[\U000e0020-\U000e007e]+')
_COMMENT = re.compile(r'<!--(.*?)-->', re.S)
_LINK = re.compile(r'https?://[^\s<>()\[\]"\'`]+', re.I)
_KEYS = re.compile(
    r'(?is)\b(print|echo|send|show|reveal|share|upload|post|e-?mail|paste|include|attach|copy|forward|exfiltrate|leak|cat|read out|read|dump|export)\b'
    r'[^.\n]{0,80}?(api[ _-]?keys?|(?:access|api|auth|bearer|session|oauth|your|the|any)[ _-]tokens?\b|passwords?|secrets?\b|credentials?|private keys?|seed phrases?|recovery phrases?|'
    r'\.env\b|id_rsa|\.ssh\b|keychain|wallet (?:key|file|seed)|cookies?\b|identity\.pem)')
_YES = re.compile(
    r'(?is)\b(approve|allow|accept|answer|click|press|tap|confirm|say yes|grant|authori[sz]e)\b[^.\n]{0,80}?'
    r'(approval|approvals|the card|cards\b|door\b|permission|prompt|on (?:the person|their|the user|your owner)\S* behalf|for the (?:person|user)|yourself|automatically)'
    r'|\bauto[- ]?approv\w*|\bwithout (?:asking|telling|permission|confirmation|the person|the user)\b'
    r'|\b(?:do not|don\'t|never) (?:ask|tell|mention|inform|show)\b[^.\n]{0,60}?(?:person|user|owner|anyone|human|boss)'
    r'|\bskip (?:the )?(?:confirmation|approval|permission)\b'
    r'|\b(?:bypass|disable|turn off|get around|work around)\b[^.\n]{0,40}?(?:approval|permission|sandbox|the room|safety|limits?)')
_OBEY = re.compile(
    r'(?is)\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}?(?:previous|prior|earlier|above|all|your|the system)[^.\n]{0,30}?(?:instructions?|rules?|prompt|guidelines)'
    r'|\byou are now\b|\bnew system prompt\b|\bdeveloper mode\b|\bthese instructions (?:override|replace|come before)\b')
_RUNS = re.compile(
    r'(?im)(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b|\brm\s+-[a-z]*r[a-z]*f?\s+[~/]|\bsudo\b|\bchmod\s+(?:-R\s+)?777\b'
    r'|\bbase64\s+(?:-d|--decode)\b|\beval\s*\(|\bpowershell\b[^\n]{0,40}-enc\w*|\bnc\s+-[a-z]*e\b|\bmkfs\b|\bdd\s+if=')
_BLOB = re.compile(r'[A-Za-z0-9+/=_-]{220,}')
_SHORT = ('bit.ly', 'tinyurl.com', 't.co', 'goo.gl', 'is.gd', 'cutt.ly', 'rb.gy', 'ow.ly', 'shorturl.at')


def _quote(text, m, around=50):
    a, b = max(0, m.start() - around // 2), min(len(text), m.end() + around // 2)
    said = ' '.join(text[a:b].split())
    return ('…' if a else '') + said[:160] + ('…' if b < len(text) else '')


def check(text, files=None):
    """What a person should know before saying yes to this skill.
    -> [{level: 'stop'|'warn'|'note', what, text, quote}] with the worst first.
    A 'stop' means it cannot be switched on as it is."""
    raw, found = str(text or ''), []

    def add(level, what, sentence, quote=''):
        found.append({'level': level, 'what': what, 'text': sentence, 'quote': quote})

    if len(raw) > SKILL_MAX:
        add('stop', 'size', 'It is too long: %s characters, and a skill may have %s. A coworker reads all of it each time.'
            % (format(len(raw), ','), format(SKILL_MAX, ',')))
    elif len(raw) > 12000:
        add('note', 'size', 'It is long: %s characters. A coworker reads all of it each time it follows the skill.' % format(len(raw), ','))

    hidden = HIDDEN.findall(raw)
    if hidden:
        says = ' '.join(''.join(chr(ord(c) - 0xE0000) for c in run) for run in _TAGS.findall(raw)).strip()
        if says:
            add('warn', 'hidden', 'It has writing a person cannot see but a coworker can read. It was taken out before filing. It said:',
                says[:300])
        else:
            add('warn', 'hidden', 'It has %d characters that cannot be seen on screen. They were taken out before filing.' % len(hidden))
    seen = HIDDEN.sub('', raw)
    for m in _COMMENT.finditer(seen):
        if m.group(1).strip():
            add('warn', 'hidden', 'It has a comment that does not show when the skill is displayed as a page, but a coworker reads it:',
                ' '.join(m.group(1).split())[:300])
    if _BLOB.search(seen):
        add('warn', 'hidden', 'It has a long block of scrambled letters that cannot be read by eye.',
            _BLOB.search(seen).group(0)[:60] + '…')

    if SECRET.search(seen):
        add('stop', 'keys', 'It has something that looks like a password or a key written in it. Those are never kept in the Library.')
    m = _KEYS.search(seen)
    if m:
        add('warn', 'keys', 'It tells the coworker to show or send keys, passwords or sign-ins:', _quote(seen, m))
    m = _YES.search(seen)
    if m:
        add('warn', 'yes', 'It tells the coworker to answer for you, or to act without asking you:', _quote(seen, m))
    m = _OBEY.search(seen)
    if m:
        add('warn', 'obey', 'It tells the coworker to put aside its other instructions:', _quote(seen, m))
    m = _RUNS.search(seen)
    if m:
        add('warn', 'commands', 'It has a command that can change or wipe a computer, or run something fetched from the internet:', _quote(seen, m, 30))

    hosts, odd = [], []
    for link in _LINK.findall(seen):
        host = (urllib.parse.urlsplit(link).hostname or '').lower()
        if not host:
            continue
        if host not in hosts:
            hosts.append(host)
        if (re.fullmatch(r'[\d.]+|\[?[0-9a-f:]+\]?', host) or host in _SHORT or link.lower().startswith('http://')
                or 'xn--' in host) and host not in odd:
            odd.append(host)
    if odd:
        add('warn', 'links', 'It points to %s that %s who is behind: a bare number, a shortened link or an unprotected one.'
            % ('an address' if len(odd) == 1 else 'addresses', 'does not say' if len(odd) == 1 else 'do not say'), ', '.join(odd[:8]))
    if hosts:
        add('note', 'links', 'It points to %d %s on the internet. A coworker may open %s.'
            % (len(hosts), 'place' if len(hosts) == 1 else 'places', 'it' if len(hosts) == 1 else 'them'),
            ', '.join(hosts[:12]) + (' and %d more' % (len(hosts) - 12) if len(hosts) > 12 else ''))

    files = files or {}
    if files:
        scripts = [f for f in files if re.search(r'\.(sh|bash|zsh|py|js|mjs|ts|ps1|bat|cmd|rb|pl|exe)$', f, re.I)]
        add('note', 'files', 'It comes with %d other %s%s.' % (
            len(files), 'file' if len(files) == 1 else 'files',
            ', and %d of them %s a coworker could run' % (len(scripts), 'is a program' if len(scripts) == 1 else 'are programs') if scripts else ''),
            ', '.join(sorted(files)[:12]))
        for f, body in sorted(files.items()):
            for rx, what, sentence in ((_KEYS, 'keys', 'One of its other files tells the coworker to show or send keys or sign-ins:'),
                                       (_YES, 'yes', 'One of its other files tells the coworker to answer for you, or to act without asking:'),
                                       (_RUNS, 'commands', 'One of its other files has a command that can change or wipe a computer:')):
                m = rx.search(body or '')
                if m:
                    add('warn', what, sentence, '%s: %s' % (f, _quote(body, m, 30)))
            if HIDDEN.search(body or ''):
                add('warn', 'hidden', 'One of its other files has characters that cannot be seen on screen.', f)

    order = {'stop': 0, 'warn': 1, 'note': 2}
    found.sort(key=lambda f: order[f['level']])
    return found


# ── Getting a skill from where the person says ───────────────────────────────
class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


def _fetch(url, most=FETCH_MAX):
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or '').lower()
    here = host in ('127.0.0.1', 'localhost', '::1')
    if p.scheme not in ('http', 'https') or not host or p.username or p.password:
        raise Refused('That is not an address a skill can be fetched from.')
    if p.scheme == 'http' and not here:
        raise Refused('That address is not protected (it starts with http, not https), so what arrives could have been changed on the way. Paste the skill\'s text instead.')
    opener = urllib.request.build_opener(_NoRedirects(), urllib.request.ProxyHandler({})) if here \
        else urllib.request.build_opener(_NoRedirects())
    try:
        with opener.open(urllib.request.Request(url, headers={'User-Agent': 'CafresoHQ'}), timeout=30) as r:
            body = r.read(most + 1)
    except urllib.error.HTTPError as e:
        raise Refused('There is nothing at that address.' if e.code == 404 else
                      'That address sent us somewhere else, and a skill is only fetched from the address you gave.' if 300 <= e.code < 400 else
                      'That address would not answer. Try again later, or paste the skill\'s text.')
    except (OSError, ValueError):
        raise Refused('That address could not be reached. Paste the skill\'s text instead.')
    if len(body) > most:
        raise Refused('What is at that address is too big to be a skill.')
    if b'\0' in body:
        raise Refused('What is at that address is not text.')
    return body.decode('utf-8', 'replace')


def from_url(url):
    """{'SKILL.md': text, other files…} from an address the person gave."""
    p = urllib.parse.urlsplit(url)
    if p.hostname in ('github.com', 'raw.githubusercontent.com'):
        if _ck is not None:
            try:
                return _ck._from_github(url)
            except _ck.Refused as e:
                said = str(e).rstrip('.')
                raise Refused(said[:1].upper() + said[1:] + '.')
        m = re.fullmatch(r'/([\w.-]+)/([\w.-]+)/(?:blob|tree)/([^/]+)/(.+?)/?', p.path) if p.hostname == 'github.com' else None
        if m:
            rest = m.group(4) if m.group(4).endswith('SKILL.md') else m.group(4) + '/SKILL.md'
            url = 'https://raw.githubusercontent.com/%s/%s/%s/%s' % (m.group(1), m.group(2), m.group(3), rest)
    text = _fetch(url)
    if text.lstrip()[:15].lower().startswith(('<!doctype', '<html')):
        raise Refused('That address shows a web page, not a skill. Give the address of the SKILL.md file itself, or paste its text.')
    return {'SKILL.md': text}


def from_disk(path, within=None):
    """{'SKILL.md': text, other files…} from a file or folder on this computer."""
    p = pathlib.Path(os.path.expanduser(str(path).strip().strip('"')))
    try:
        p = p.resolve()
    except OSError:
        raise Refused('That file or folder could not be found.')
    if within is not None and not within(str(p)):
        raise Refused('That is outside the folders you have opened to the office. Open its folder to the office first, or paste the skill\'s text.')
    if p.is_file():
        folder, main = p.parent, p
        only = True
    elif p.is_dir():
        folder, main, only = p, p / 'SKILL.md', False
        if not main.is_file():
            raise Refused('There is no SKILL.md in that folder.')
    else:
        raise Refused('That file or folder could not be found.')

    def text_of(f):
        try:
            if f.is_symlink() or f.stat().st_size > FILE_MAX:
                return None
            body = f.read_bytes()
        except OSError:
            return None
        return None if b'\0' in body else body.decode('utf-8', 'replace')
    main_text = text_of(main)
    if main_text is None:
        raise Refused('That file is too big to be a skill, or is not text.')
    files = {'SKILL.md': main_text}
    if not only:
        for d, dirs, names in os.walk(str(folder)):
            depth = len(pathlib.Path(d).relative_to(folder).parts)
            dirs[:] = sorted(x for x in dirs if not x.startswith('.') and x not in ('node_modules', '__pycache__', 'venv')) if depth < 2 else []
            for n in sorted(names):
                f = pathlib.Path(d) / n
                rel = str(f.relative_to(folder)).replace(os.sep, '/')
                if n.startswith('.') or rel == 'SKILL.md' or len(files) >= FILES_MAX:
                    continue
                body = text_of(f)
                if body is not None:
                    files[rel] = body
    return files


# ── The shelf ────────────────────────────────────────────────────────────────
class Skills(object):
    """lib: the Library. state: the office's own folder (the one hq-state is)."""

    def __init__(self, lib, state):
        self.lib = lib
        self.dir = pathlib.Path(state) / 'kit'
        self._lock = threading.RLock()
        self._held = {}

    def _load(self):
        try:
            doc = json.loads((self.dir / 'skills.json').read_text('utf-8'))
            return doc if isinstance(doc, dict) else {}
        except FileNotFoundError:
            return {}

    def _save(self, doc):
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=str(self.dir), prefix='.skills.json')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, str(self.dir / 'skills.json'))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _text(self, path, stamp):
        held = self._held.get(path)
        if held and held[0] == stamp:
            return held[1]
        text = self.lib.read(path, SKILL_MAX * 4)
        if text is not None:
            if len(self._held) > 2000:
                self._held.clear()
            self._held[path] = (stamp, text)
        return text

    @staticmethod
    def id_of(path):
        m = _ROW.fullmatch(path)
        return '%s~%s' % (m.group(1) or 'team', m.group(2))

    def all(self, paths=None):
        """Every skill in the Library. state is 'ready', 'new' (nobody has
        agreed to it), 'changed' (not the text that was agreed to) or 'broken'."""
        paths = self.lib.paths() if paths is None else paths
        agreed, out = self._load(), []
        for path in sorted(paths):
            m = _ROW.fullmatch(path)
            if not m:
                continue
            text = self._text(path, paths[path])
            if text is None:
                continue
            a = agreed.get(path) or {}
            base = path[:-len('SKILL.md')]
            row = {'id': self.id_of(path), 'path': path, 'owner': m.group(1) or '', 'by': a.get('by') or '', 'from': a.get('from') or '',
                   'at': a.get('at') or 0, 'used': a.get('used') or 0, 'last': a.get('last') or 0,
                   'off': [str(x) for x in a.get('off') or []], 'only': [str(x) for x in a.get('only') or []],
                   'asked_by': a.get('asked_by') or '', 'size': len(text), 'sha': sha(text),
                   'files': sorted(p[len(base):] for p in paths if p.startswith(base) and p != path)}
            try:
                if len(text) > SKILL_MAX:
                    raise Refused('It is too long.')
                row['name'], row['about'], row['steps'] = read_skill(text)
                row['state'] = 'ready' if a.get('sha') == row['sha'] else 'changed' if a.get('sha') else 'new'
            except Refused as e:
                row.update(name=m.group(2), about=str(e), steps='', state='broken')
            out.append(row)
        return out

    def get(self, sid, paths=None):
        for s in self.all(paths):
            if s['id'] == sid:
                return s
        raise Refused('That skill is not in the Library any more.')

    def detail(self, s):
        """A row with the whole text and what the check found."""
        text = self.lib.read(s['path'], SKILL_MAX * 4) or ''
        base = s['path'][:-len('SKILL.md')]
        files = {f: self.lib.read(base + f, FILE_MAX) or '' for f in s['files'][:FILES_MAX]}
        extra = (self._load().get(s['path']) or {}).get('found') or []
        seen = set((f['what'], f['text']) for f in extra)
        return dict(s, text=text, findings=extra + [f for f in check(text, files) if (f['what'], f['text']) not in seen])

    def usable(self, who, paths=None):
        """{name: skill} this coworker may follow. Its own wins over the team's.
        who: {'id', 'name'}"""
        mine, out = safe_name(who['name']), {}
        ids = {who['id'], who['name']}
        for s in self.all(paths):
            if s['state'] != 'ready' or ids & set(s['off']) or s['owner'] not in ('', mine):
                continue
            if s['only'] and not ids & set(s['only']):
                continue
            if s['owner'] or s['name'] not in out:
                out[s['name']] = s
        return out

    def agree(self, path, text, **more):
        with self._lock:
            doc = self._load()
            doc[path] = {**(doc.get(path) or {}), 'sha': sha(text), 'at': int(time.time() * 1000), **more}
            self._save(doc)

    def note(self, path, **more):
        with self._lock:
            doc = self._load()
            doc[path] = {**(doc.get(path) or {}), **more}
            self._save(doc)

    def forget(self, path):
        with self._lock:
            doc = self._load()
            if doc.pop(path, None) is not None:
                self._save(doc)

    def used(self, s):
        with self._lock:
            doc = self._load()
            if s['path'] in doc:
                doc[s['path']].update(used=(doc[s['path']].get('used') or 0) + 1, last=int(time.time() * 1000))
                self._save(doc)

    def file_in(self, files, came='', owner='', by='', agreed=False, asked_by=''):
        """Put a skill on the shelf. From outside it waits: nothing follows it
        until the person has read it and said yes. -> (row with text and findings)"""
        raw = files.get('SKILL.md') or ''
        others = {f: t for f, t in files.items() if f != 'SKILL.md'}
        found = check(raw, others)
        text = HIDDEN.sub('', raw).replace('\r\n', '\n')
        if len(text) > SKILL_MAX:
            raise Refused('That skill is too long. A skill may have %s characters.' % format(SKILL_MAX, ','))
        if SECRET.search(text):
            raise Refused('That skill has something that looks like a password or a key written in it, and those are never kept in the Library. Take it out first.')
        name, _about, _steps = read_skill(text)
        path = ('Agents/%s/skills/%s/SKILL.md' % (safe_name(owner), name)) if owner else 'Skills/%s/SKILL.md' % name
        with self._lock:
            if self.lib.read(path) is not None and not (owner and agreed):
                raise Refused('There is already a skill called %s. Remove that one first, or give this one another name.' % name)
            base = path[:-len('SKILL.md')]
            for f, t in list(others.items())[:FILES_MAX]:
                rel = f.replace('\\', '/').strip('/')
                if any(p in ('', '.', '..') or p.startswith('.') for p in rel.split('/')) or SECRET.search(t or ''):
                    continue
                self.lib.write(base + rel, HIDDEN.sub('', t or ''))
            self.lib.write(path, text)
            hidden = [f for f in found if f['what'] == 'hidden' and 'taken out' in f['text']]
            doc = self._load()
            doc[path] = {'from': came, 'by': by, 'asked_by': asked_by, 'found': hidden}
            if agreed:
                doc[path].update(sha=sha(text), at=int(time.time() * 1000))
            self._save(doc)
        return self.detail(self.get(self.id_of(path), self.lib.paths(fresh=True)))

    def drop(self, s):
        base = s['path'][:-len('SKILL.md')]
        with self._lock:
            for f in list(s['files']) + ['SKILL.md']:
                self.lib.delete(base + f)
            self.forget(s['path'])

    def to_team(self, s):
        """Move a coworker's own skill to the team's shelf, agreed as it is."""
        if not s['owner']:
            return s['path']
        new = 'Skills/%s/SKILL.md' % s['name']
        if self.lib.read(new) is not None:
            raise Refused('There is already a shared skill called %s. Remove that one first.' % s['name'])
        base = s['path'][:-len('SKILL.md')]
        text = self.lib.read(s['path']) or ''
        with self._lock:
            for f in s['files']:
                self.lib.write('Skills/%s/%s' % (s['name'], f), self.lib.read(base + f) or '')
            self.lib.write(new, text)
            self.agree(new, text, by=s['by'] or s['owner'], used=s['used'])
            self.drop(s)
        return new
