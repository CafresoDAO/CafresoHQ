"""Reads a member's own Hermes Agent folder, so its agents can come and work here.

GET /import/hermes answers with what a Hermes home holds that an office can use:
each agent's personality (SOUL.md), its memory, the skills it was given or wrote,
and a list of its scheduled jobs. The browser shows it, the person picks, and the
hiring and the notes go through the same doors as everything else
(modals/hermes-import.jsx).

Three promises, kept here:

  · it only reads. Nothing in the Hermes folder is changed;
  · keys and sign-ins are never opened: not .env, not auth.json, not the values
    in config.yaml. Something shaped like a key inside a note is left out;
  · a link is not followed out of the agent's own folder, so a skill cannot hand
    over a file that lives somewhere else.

Hermes 0.15 to 1.0 keep these files in the same places. Its chats live in a
database whose layout changes between versions, so they stay there.
"""
import json
import os
import pathlib
import re

FILE_MAX = 256 << 10             # bytes of one file
SKILLS_MAX = 200                 # per agent
AGENTS_MAX = 40
TOTAL_MAX = 8 << 20              # characters in one answer
SCAN_DIRS = 4000

_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
_MARKERS = ('config.yaml', '.env', 'SOUL.md', 'profile.yaml', 'auth.json', 'state.db')
_SKIP = {'node_modules', 'venv', 'site-packages', '__pycache__'}
_SUPPORT = {'references', 'templates', 'assets', 'scripts'}
# What Hermes writes into SOUL.md by itself. It names the product and says
# nothing the person chose.
_STOCK_SOUL = ('You are Hermes Agent, built by Nous Research.',
               'You are Hermes Agent, an intelligent AI assistant created by Nous Research.')
_SECRET = re.compile(
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)'
    r'|\bsk-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}'
    r'|\bgsk_[A-Za-z0-9]{20,}|\bAIza[A-Za-z0-9_-]{30,}|\bxox[abeoprs]-[A-Za-z0-9-]{10,}'
    r'|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bhf_[A-Za-z0-9]{20,}|\b\d{8,10}:[A-Za-z0-9_-]{35}\b'
    r'|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}', re.S)
_SECRET_NAMED = re.compile(
    r'(?i)\b((?:[A-Z0-9]+[_-])*(?:api[_-]?key|secret(?:[_-]?key)?|password|passwd|access[_-]?token|auth[_-]?token|token)'
    r'["\']?\s*(?:[:=]|\bis\b)\s*["\']?)(?=[^\s"\']*\d)([^\s"\'$<{]{8,})')
LEFT_OUT = '[key left out]'


def candidates(environ=None, user_home=None):
    """The folders Hermes may live in, its usual place first. The desktop app
    points HERMES_HOME at a folder of its own and says so."""
    env = os.environ if environ is None else environ
    home = pathlib.Path(user_home or os.path.expanduser('~'))
    found = []
    if env.get('LOCALAPPDATA', '').strip():
        found.append(pathlib.Path(env['LOCALAPPDATA'].strip()) / 'hermes')
    found.append(home / '.hermes')
    if env.get('HERMES_HOME', '').strip() and not env.get('CAFRESOHQ_OWN_HERMES', '').strip():
        found.append(pathlib.Path(os.path.expanduser(env['HERMES_HOME'].strip())))
    out = []
    for p in found:
        if p not in out:
            out.append(p)
    return out


class _Reader(object):
    """One agent's folder. Every read stays inside it."""

    def __init__(self, root, budget):
        self.root = pathlib.Path(os.path.realpath(str(root)))
        self.budget = budget
        self.masked = 0
        self.skipped = 0

    def text(self, path):
        """The file's words with keys left out; '' when there is nothing to read."""
        path = pathlib.Path(path)
        try:
            if not path.is_file():
                if path.is_symlink():
                    self.skipped += 1
                return ''
            real = pathlib.Path(os.path.realpath(str(path)))
            inside = real == self.root or self.root in real.parents
            if not inside or real.name != path.name or real.stat().st_size > FILE_MAX:
                self.skipped += 1
                return ''
            with open(str(real), 'rb') as f:
                raw = f.read(FILE_MAX + 1)
            words = raw.decode('utf-8-sig').replace('\r\n', '\n').strip()
        except (OSError, UnicodeDecodeError):
            self.skipped += 1
            return ''
        words, a = _SECRET.subn(LEFT_OUT, words)
        words, b = _SECRET_NAMED.subn(lambda m: m.group(1) + LEFT_OUT, words)
        self.masked += a + b
        if len(words) > self.budget[0]:
            self.skipped += 1
            return ''
        self.budget[0] -= len(words)
        return words


def _scalar(text, key):
    """One top-level `key: value` out of simple YAML, including a folded value."""
    m = re.search(r'(?m)^%s:[ \t]*(.*)$' % re.escape(key), text)
    if not m:
        return ''
    value = m.group(1).strip()
    if value in ('', '|', '>', '|-', '>-', '|+', '>+'):
        lines = []
        for line in text[m.end():].lstrip('\n').split('\n'):
            if line.strip() and not line[:1].isspace():
                break
            lines.append(line.strip())
        value = ' '.join(x for x in lines if x)
    elif value[:1] in '"\'':
        end = value.find(value[0], 1)
        value = value[1:end] if end > 0 else value[1:]
    else:
        value = re.sub(r'\s+#.*$', '', value)
    return value.strip()


def _front_matter(text):
    m = re.match(r'---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)', text, re.S)
    return m.group(1) if m else ''


def _soul(text):
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S).strip()
    text = re.sub(r'\A# Hermes Agent Persona\s*', '', text).strip()
    return '' if text.startswith(_STOCK_SOUL) else text


def _entries(text):
    return [e.strip() for e in re.split(r'(?m)^§[ \t]*$', text) if e.strip()]


def _mcp_names(reader, home):
    """Names only: what sits under a name can hold a key."""
    names, inside, depth = [], False, None
    before = reader.masked
    settings = reader.text(home / 'config.yaml')
    reader.masked = before       # a key in the settings was never on its way here
    for line in settings.split('\n'):
        if re.match(r'mcp_servers:\s*(#.*)?$', line):
            inside = True
            continue
        if not inside or not line.strip() or line.lstrip().startswith('#'):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            break
        depth = indent if depth is None else depth
        m = re.match(r'\s+["\']?([\w.@/ -]{1,60}?)["\']?:', line)
        if indent == depth and m:
            names.append(m.group(1))
    return names[:50]


def _jobs(reader, home):
    try:
        doc = json.loads(reader.text(home / 'cron' / 'jobs.json') or '[]')
    except ValueError:
        return []
    rows = doc.get('jobs') if isinstance(doc, dict) else doc
    out = []
    for j in rows if isinstance(rows, list) else []:
        if not isinstance(j, dict):
            continue
        when = j.get('schedule_display') or j.get('schedule') or ''
        if isinstance(when, dict):
            when = when.get('display') or when.get('expr') or when.get('run_at') or ''
        out.append({'name': str(j.get('name') or j.get('id') or 'Job')[:120], 'when': str(when)[:120],
                    'prompt': str(j.get('prompt') or '')[:8000], 'on': j.get('enabled') is not False})
    return out[:200]


def _skills(reader, home):
    """The person's own skills. Hermes's standard ones come with Hermes, so they stay."""
    top = home / 'skills'
    standard = {line.split(':', 1)[0].strip()
                for line in reader.text(top / '.bundled_manifest').split('\n') if line.strip()}
    out, stay, extras, seen = [], 0, 0, 0
    for at, dirs, files in os.walk(str(top)):
        seen += 1
        if seen > SCAN_DIRS:
            break
        is_skill = 'SKILL.md' in files
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in _SKIP
                         and not (is_skill and d in _SUPPORT))
        if not is_skill:
            continue
        folder = pathlib.Path(at)
        text = reader.text(folder / 'SKILL.md')
        head = _front_matter(text)
        name = _scalar(head, 'name') or folder.name
        if folder.name in standard or name in standard:
            stay += 1
            continue
        if not text:
            continue
        if len(out) >= SKILLS_MAX:
            reader.skipped += 1
            continue
        more = len(files) > 1 or any((folder / d).is_dir() for d in _SUPPORT)
        extras += 1 if more else 0
        out.append({'name': name[:80], 'description': _scalar(head, 'description')[:300],
                    'text': text, 'moreFiles': more})
    return out, stay, extras


def _agent(home, key, budget):
    r = _Reader(home, budget)
    about = r.text(home / 'profile.yaml')
    named = _scalar(about, 'display_name')
    skills, standard, extras = _skills(r, home)
    row = {
        'id': key,
        'name': (named or ('Hermes' if key == 'default' else key.replace('-', ' ').replace('_', ' ').title()))[:60],
        'description': _scalar(about, 'description')[:300],
        'soul': _soul(r.text(home / 'SOUL.md')),
        'memory': _entries(r.text(home / 'memories' / 'MEMORY.md')),
        'aboutYou': _entries(r.text(home / 'memories' / 'USER.md')),
        'skills': skills, 'standardSkills': standard, 'skillsWithFiles': extras,
        'jobs': _jobs(r, home), 'connections': _mcp_names(r, home),
    }
    row['keysLeftOut'], row['unread'] = r.masked, r.skipped
    return row


def _worth_it(row):
    return bool(row['soul'] or row['memory'] or row['aboutYou'] or row['skills'] or row['jobs'])


def read(homes=None):
    """{found, folder, agents}. Never raises: a folder nobody can read is one not found."""
    for home in homes if homes is not None else candidates():
        home = pathlib.Path(home)
        budget = [TOTAL_MAX]
        rows = []
        try:
            if not home.is_dir():
                continue
            places = [('default', home)]
            named = home / 'profiles'
            if named.is_dir() and not named.is_symlink():
                places += [(d.name, d) for d in sorted(named.iterdir())
                           if _NAME.match(d.name) and d.is_dir() and not d.is_symlink()
                           and any((d / m).exists() for m in _MARKERS)]
            for key, place in places[:AGENTS_MAX]:
                row = _agent(place, key, budget)
                if _worth_it(row):
                    rows.append(row)
        except OSError:
            continue
        if rows:
            return {'found': True, 'folder': str(home), 'agents': rows}
    return {'found': False, 'folder': '', 'agents': []}
