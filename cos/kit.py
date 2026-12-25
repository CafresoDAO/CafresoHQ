"""Kit, the Library: one place for what coworkers remember, know how to do and
are connected to. It belongs to the office, not to one AI, so it travels with
a coworker from AI to AI and can be shared across the team.

Memory at three levels, all plain Markdown in the Library folder (cos/kit_files.py):
what one coworker remembers, what the whole team knows ("Team notes") and what
a project knows. Skills in the open SKILL.md format (cos/kit_skills.py).
Connectors, which are MCP servers (cos/kit_connectors.py). One search over
all of it (cos/kit_search.py).

Other pieces call (docs/os/CONTRACTS.md):

    kit.brief(kernel, coworker, job='', about='', project='', budget=8000) -> str
    kit.remember(kernel, coworker, note, shared=False, topic='', project='', job='')

and may also call brief_report, learn, skills_for, use_skill, connectors_for,
use_connector, ask_for_connector, heard, tools_for and search, all below.

What needs the person's yes goes through the `share` door: a note a coworker
wants the whole team to have, a skill a coworker wants everyone to follow, a
connector a coworker asks for. What the person does themselves in the Library
app is their yes. A skill from outside is filed switched off, checked, shown
in full, and followed by nobody until the person has read it and said yes.

The files on disk are the ones coworker_kit.py (the old office's "Skills and
tools") reads and writes, so the two always agree.
"""
import json
import os
import pathlib
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid

import cos

from . import kit_facts
from . import kit_files as files
from . import kit_notes
from . import kit_skills as sk
from .kit_connectors import Connectors
from .kit_files import Refused, Scope, scope_of, safe_name, shown, words, title_of
from .kit_map import Map
from .kit_search import Index

BRIEF_BUDGET = 8000             # characters put in front of a job unless the caller says otherwise
_LEFT_ROOM = 260                # kept back for the line that says what was left out
WARNING = ('A skill is instructions a coworker will follow. Read all of it before you say yes: '
           'whoever wrote it is telling your coworkers what to do.')

_kits = {}


class _Kit(object):
    def __init__(self, kernel):
        self.kernel = kernel
        self.state = pathlib.Path(kernel.state).parent          # the office's own folder: where coworker_kit keeps its files
        self.lib = files.Library(files.default_root(self.state))
        self.memory = files.Memory(self.lib)
        self.facts = kit_facts.Facts(self.memory, self.state / 'library-facts')
        self.skills = sk.Skills(self.lib, self.state)
        self.connectors = Connectors(self.state)
        self.index = Index(self.lib)
        self.map = Map(self.lib, self.facts)
        self.waiting = {}
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self._old_days = {}


def _k(kernel):
    k = _kits.get(id(kernel))
    if k is None:
        k = _kits[id(kernel)] = _Kit(kernel)
    return k


# ── Who works here ───────────────────────────────────────────────────────────
def _roster(K):
    """[{id, name, role}] the office knows, then anyone with a folder in the Library."""
    out, seen = [], set()
    memory_dir = os.environ.get('CAFRESOHQ_MEMORY_DIR') or str(K.state / 'memory')
    try:
        with open(os.path.join(memory_dir, 'agents.json'), encoding='utf-8') as f:
            doc = json.load(f)
        for a in doc if isinstance(doc, list) else []:
            if isinstance(a, dict) and a.get('id') and a.get('name') and safe_name(a['name']) not in seen:
                seen.add(safe_name(a['name']))
                out.append({'id': str(a['id']), 'name': str(a['name']), 'role': str(a.get('role') or a.get('title') or '')[:80]})
    except (OSError, ValueError):
        pass
    runtime = K.kernel.piece('runtime')
    for a in runtime.people(K.kernel) if hasattr(runtime, 'people') else []:        # hired on the new desktop
        if safe_name(a['name']) not in seen:
            seen.add(safe_name(a['name']))
            out.append({'id': a['name'], 'name': a['name'], 'role': a['role']})
    for p in K.lib.paths():
        if p.startswith('Agents/'):
            folder = p.split('/', 2)[1]
            if folder not in seen and p.count('/') >= 2:
                seen.add(folder)
                out.append({'id': shown(folder), 'name': shown(folder), 'role': ''})
    return out


def _who(K, coworker, roster=None):
    """A coworker by name or id. One the office does not know has its own
    notebook and only what is open to everyone."""
    want = str(coworker or '').strip()
    for a in (roster if roster is not None else _roster(K)):
        if want.lower() in (a['name'].lower(), a['id'].lower()):
            return {'id': a['id'], 'name': a['name']}
    return {'id': want[:80], 'name': want[:60]}


def _projects(K, paths):
    names = {}
    for p in paths:
        if p.startswith('Projects/') and p.count('/') >= 2:
            folder = p.split('/', 2)[1]
            names.setdefault(folder, shown(folder))
    rooms = K.kernel.piece('rooms')
    if rooms is not None and hasattr(rooms, 'all'):
        try:
            for r in rooms.all(K.kernel) or []:
                name = os.path.basename(str(r.get('project') or '').rstrip('/\\'))
                if name:
                    names.setdefault(safe_name(name, 'project'), name)
        except Exception:                           # noqa: BLE001 - another piece's trouble is not ours
            pass
    return [names[f] for f in sorted(names, key=str.lower)]


def _say(text, most=90):
    text = ' '.join(str(text).split())
    return text if len(text) <= most else text[:most - 1].rstrip() + '…'


def _job_title(K, job):
    rt = K.kernel.piece('runtime') if job else None
    return rt.title(K.kernel, job) if hasattr(rt, 'title') else ''


# ── Memory ───────────────────────────────────────────────────────────────────
def remember(kernel, coworker, note, shared=False, topic='', project='', job=''):
    """A coworker keeps something for later jobs. With shared=True it is a
    note for the whole team, which the person is asked about first (the
    `share` door); the job does not wait for the answer.
    -> {'saved': bool, 'waiting': bool, 'text': a sentence}"""
    K = _k(kernel)
    name = _who(K, coworker)['name'] or files.HOME
    title_of_job = _job_title(K, job)
    try:
        text = files.clean(note, files.SAY_MAX, 'The note')
        if shared:
            scope = Scope('team')
            title = 'Add to what every coworker knows: “%s”' % _say(text, 110)

            def do():
                path, _ = K.facts.track(scope, lambda: K.memory.add(scope, text, topic), name, job, title_of_job)
                K.index.dirty()
                kernel.emit('kit.shared', 'Every coworker now knows: %s' % _say(text), coworker=name, job=job,
                            what='note', scope='team', path=path)
            _propose(K, 'note', title, '%s wants every coworker to have this in mind in every job:\n\n%s' % (name, text),
                     name, job, do, target='Team notes, in your Library', text=text)
            return {'saved': False, 'waiting': True, 'text': 'The person has been asked whether the whole team should know this.'}
        scope = Scope('project', project) if project else Scope('coworker', name)
        path, said = K.facts.track(scope, lambda: K.memory.add(scope, text, topic), name, job, title_of_job)
    except Refused as e:
        return {'saved': False, 'waiting': False, 'text': str(e)}
    K.index.dirty()
    if not said.startswith('That was already'):
        kernel.emit('kit.remembered', ('%s noted for %s: %s' % (name, project, _say(text))) if project
                    else '%s remembered: %s' % (name, _say(text)), coworker=name, job=job, scope=scope.who, path=path)
    return {'saved': True, 'waiting': False, 'text': said}


def write_note(kernel, coworker, title, text, shared=False, project='', job='', add=False):
    """A coworker writes a whole note: a title, as much text as it takes, and
    [[links]] to other notes. Its own and a project's are saved at once; one
    for everyone asks the person first (the `share` door).
    -> {'saved', 'waiting', 'text', 'path'}"""
    K = _k(kernel)
    name = _who(K, coworker)['name'] or files.HOME
    title_of_job = _job_title(K, job)
    try:
        title, text = kit_notes.check(title, text)
        if shared:
            team = Scope('team')

            def do():
                path, _ = K.facts.track(team, lambda: kit_notes.write(K.memory, team, title, text, add), name, job, title_of_job)
                K.index.dirty()
                kernel.emit('kit.shared', 'Every coworker can now read the note %s' % title, coworker=name, job=job,
                            what='note', scope='team', path=team.folder + '/' + path)
            _propose(K, 'note', 'Give every coworker the note “%s”' % _say(title), '%s wrote this note and wants every coworker to have it:\n\n%s'
                     % (name, text if len(text) < 6000 else text[:6000] + '\n\n…and %s more characters.' % format(len(text) - 6000, ',')),
                     name, job, do, target='Team notes, in your Library', text=title)
            return {'saved': False, 'waiting': True, 'text': 'The person has been asked whether every coworker should have this note.', 'path': ''}
        scope = Scope('project', project) if project else Scope('coworker', name)
        path, said = K.facts.track(scope, lambda: kit_notes.write(K.memory, scope, title, text, add), name, job, title_of_job)
    except Refused as e:
        return {'saved': False, 'waiting': False, 'text': str(e), 'path': ''}
    K.index.dirty()
    path = scope.folder + '/' + path
    if not said.startswith('That was already'):
        kernel.emit('kit.remembered', '%s wrote a note%s: %s' % (name, ' for ' + project if project else '', _say(title)),
                    coworker=name, job=job, scope=scope.who, path=path)
    return {'saved': True, 'waiting': False, 'text': said, 'path': path}


def _propose(K, what, title, detail, coworker, job, do, target='', text='', stop=None, skill=''):
    """Ask the person through the `share` door without holding up the job."""
    rec = {'id': uuid.uuid4().hex[:12], 'what': what, 'title': title, 'detail': detail, 'coworker': coworker,
           'text': text, 'skill': skill, 'at': int(time.time() * 1000)}
    with K.lock:
        K.waiting[rec['id']] = rec

    def run():
        try:
            doors = K.kernel.piece('doors')
            if doors is None:
                return
            d = doors.ask(K.kernel, 'share', title, detail=detail, coworker=coworker, job=job, target=target,
                          stop=stop or K.stop)
            if d.allowed:
                try:
                    do()
                except Refused as e:
                    K.kernel.emit('kit.shared', 'You said yes, but it could not be done: %s' % e, coworker=coworker, job=job,
                                  what=what, failed=True, notify=True, app='library', tone='bad')
        finally:
            with K.lock:
                K.waiting.pop(rec['id'], None)
    threading.Thread(target=run, daemon=True, name='kit-ask').start()
    return rec


# ── The brief ────────────────────────────────────────────────────────────────
def brief(kernel, coworker, job='', about='', project='', budget=BRIEF_BUDGET, tools=False):
    """Memory and skills to put in front of a job, most useful first, never
    longer than `budget` characters. The last line says what was left out.
    With a job's id, which facts it was told is kept, so the person can ask
    later why a coworker knew something."""
    K = _k(kernel)
    r = brief_report(kernel, coworker, job, about, project, budget, tools)
    if job:
        name = r['coworker']
        try:
            K.facts.tell(job, _job_title(K, job), name, [Scope('coworker', name), Scope('team')]
                         + ([Scope('project', r['project'])] if r['project'] else []), r)
        except (OSError, Refused) as e:             # the job matters more than the record of it
            print('[kit] what %s was told was not recorded: %s' % (job, e), flush=True)
    return r['text']


def brief_report(kernel, coworker, job='', about='', project='', budget=BRIEF_BUDGET, tools=False):
    """The brief, and how it was put together:
    {'text', 'size', 'budget', 'parts': [{'kind', 'title', 'size'}], 'left_out': [str]}
    tools=True is for an AI that can open skills and notes itself: skills are
    then named, not written out."""
    K = _k(kernel)
    try:
        budget = int(budget)
    except (TypeError, ValueError):
        budget = BRIEF_BUDGET
    budget = max(600, min(budget, 60000))
    room = [budget - _LEFT_ROOM]
    who, paths = _who(K, coworker), K.lib.paths()
    name = who['name'] or files.HOME
    out, parts, left = [], [], []

    def put(kind, title, head, body, cut=False):
        text = head + '\n' + body if head else body
        need = len(text) + (2 if out else 0)
        if need > room[0]:
            keep = room[0] - (2 if out else 0) - len(head) - 40
            if not cut or keep < 160:
                left.append(title)
                return False
            body = body[:keep]
            body = body[:body.rfind('\n')] if '\n' in body[keep // 2:] else body
            text = (head + '\n' if head else '') + body.rstrip() + '\n…(the rest is left out)'
            need = len(text) + (2 if out else 0)
            left.append('the end of ' + title)
        out.append(text)
        parts.append({'kind': kind, 'title': title, 'size': len(text)})
        room[0] -= need
        return True

    me, team = Scope('coworker', name), Scope('team')
    core = K.memory.core(me)
    if core:
        put('memory', '%s\'s own memory' % name, 'What you remember (your own notes from earlier jobs; they may be out of date):',
            core[:files.CORE_MAX + 500], cut=True)
    core = K.memory.core(team)
    if core:
        put('team', 'the team notes', 'What every coworker here knows about the person you work for and their projects:',
            core[:files.CORE_MAX + 500], cut=True)
    all_projects = _projects(K, paths)
    if not project and about:
        low = ' %s ' % ' '.join(str(about).lower().split())
        project = next((p for p in all_projects if ' %s ' % p.lower() in low or p.lower() in low and len(p) > 5), '')
    scopes = [me, team]
    if project:
        proj = Scope('project', project)
        scopes.append(proj)
        core = K.memory.core(proj)
        if core:
            put('project', 'what the project %s knows' % project, 'What the project %s knows:' % project, core[:files.CORE_MAX + 500], cut=True)

    near = []
    for scope in scopes:
        for rel, piece, sure in K.memory.best(scope, about, 3, paths):
            if sure:
                near.append((scope, rel, piece))
    first = True
    for scope, rel, piece in near[:5]:
        owner = '' if scope.kind == 'coworker' else ' (team notes)' if scope.kind == 'team' else ' (%s)' % scope.name
        ok = put('note', 'a note on %s' % title_of(rel).lower(),
                 'From the notes, as this may matter here:' if first else '', '%s%s:\n%s' % (title_of(rel), owner, piece))
        first = first and not ok

    have = K.skills.usable(who, paths)
    if have:
        want = words(about)

        def fit(s):
            return len(want & words(s['name'].replace('-', ' ') + ' ' + s['about']))
        order = sorted(have.values(), key=lambda s: (-fit(s), -s['used'], s['name']))
        full = [] if tools else [s for s in order if fit(s) > 1][:2]
        for s in full:
            if put('skill', 'the skill %s' % s['name'], 'A skill to follow if it fits this work, %s:' % s['name'], s['steps'][:12000]):
                if job:
                    _skill_used(K, s, name, job, 'written out before the job')
            else:
                full = [x for x in full if x is not s]
        rest = [s for s in order if s not in full]
        if rest:
            head = ('Skills you have. When one fits the work, open it with use_skill first and follow it:' if tools
                    else 'Other skills you know how to do (ask for one by name if it fits):' if full
                    else 'Skills you know how to do (ask for one by name if it fits):')
            lines, size = [], len(head) + (2 if out else 0)
            for s in rest:
                line = '- %s: %s' % (s['name'], _say(s['about'], 220))
                if size + len(line) + 1 > room[0]:
                    break
                lines.append(line)
                size += len(line) + 1
            if lines:
                put('skills', 'the list of skills', head, '\n'.join(lines))
            if len(lines) < len(rest):
                missed = rest[len(lines):]
                left.append('%d %s (%s)' % (len(missed), 'skill' if len(missed) == 1 else 'skills',
                                            ', '.join(s['name'] for s in missed[:4]) + ('…' if len(missed) > 4 else '')))

    mine = _connectors_for(K, who)
    if mine:
        put('connectors', 'the connectors', 'Connectors you may use. Looking things up goes ahead; anything else asks the person first:',
            '\n'.join('- %s: %s' % (c['name'], _say(', '.join(t['title'] for t in c['tools']), 200)) for c in mine))

    others = [n for n in K.memory.notes(me, paths) if n['path'] != files.BEFORE][:12]
    if others:
        put('notes', 'the list of %s\'s other notes' % name, '', 'Your other notes, if you need them: %s.' % ', '.join(n['title'] for n in others))

    if left:
        said = 'Left out to keep this short: %s. Ask for any of them by name.' % '; '.join(left)
        if len(said) > _LEFT_ROOM - 2:
            keep = []
            for item in left:
                if len('; '.join(keep + [item])) > _LEFT_ROOM - 110:
                    break
                keep.append(item)
            more = len(left) - len(keep)
            said = 'Left out to keep this short: %s%s. Ask for any of them by name.' % (
                '; '.join(keep), ('%s%d more' % ('; and ' if keep else '', more)) if more else '')
        out.append(said[:_LEFT_ROOM - 2])
    text = '\n\n'.join(out)[:budget]
    return {'coworker': name, 'text': text, 'size': len(text), 'budget': budget, 'parts': parts, 'left_out': left, 'project': project}


# ── Skills ───────────────────────────────────────────────────────────────────
def _skill_used(K, s, coworker, job='', how=''):
    try:
        K.skills.used(s)
    except (OSError, ValueError):
        pass
    K.kernel.emit('kit.skill_used', '%s followed the skill %s' % (coworker, s['name']), coworker=coworker, job=job,
                  skill=s['id'], name=s['name'], how=how)


def skills_for(kernel, coworker):
    """[{'name', 'about', 'own': bool}] this coworker may follow."""
    K = _k(kernel)
    return [{'name': s['name'], 'about': s['about'], 'own': bool(s['owner'])}
            for s in K.skills.usable(_who(K, coworker)).values()]


def use_skill(kernel, coworker, name, job='', file=''):
    """The steps of a skill, for a coworker about to follow it. '' when the
    coworker has no such skill. Each use is told to the bus."""
    K = _k(kernel)
    who = _who(K, coworker)
    s = K.skills.usable(who).get(sk.slug(name))
    if not s:
        return ''
    base = s['path'][:-len('SKILL.md')]
    if file:
        return (K.lib.read(base + file.strip('/')) or '')[:files.SKILL_MAX] if file.strip('/') in s['files'] else ''
    _skill_used(K, s, who['name'], job, 'opened in a job')
    more = '\n\nOther files of this skill: %s' % ', '.join(s['files']) if s['files'] else ''
    return s['steps'] + more


def learn(kernel, coworker, name, about, steps, share=False, job=''):
    """A coworker writes down how it did something. Its own skill is its to
    follow at once. With share=True the person is asked whether everyone may
    follow it (the `share` door). -> {'saved', 'waiting', 'text'}"""
    K = _k(kernel)
    who = _who(K, coworker)
    try:
        slug = sk.slug(name)
        if not slug:
            raise Refused('The skill needs a name, like weekly-report.')
        text = files.clean(sk.write_skill(slug, str(about)[:1024], str(steps), who['name']), files.SKILL_MAX, 'The skill')
        sk.read_skill(text)
        row = K.skills.file_in({'SKILL.md': text + '\n'}, owner=who['name'], by=who['name'], agreed=True)
    except Refused as e:
        return {'saved': False, 'waiting': False, 'text': str(e)}
    K.index.dirty()
    kernel.emit('kit.skill_added', '%s wrote down how to do something: %s' % (who['name'], slug), coworker=who['name'], job=job,
                skill=row['id'], name=slug, state='ready')
    if not share:
        return {'saved': True, 'waiting': False, 'text': 'Saved. You have %s from now on.' % slug}
    _ask_to_share_skill(K, row, who['name'], job)
    return {'saved': True, 'waiting': True, 'text': 'Saved for you. The person has been asked whether every coworker may follow it.'}


def _ask_to_share_skill(K, row, coworker, job=''):
    found = [f for f in row.get('findings') or [] if f['level'] != 'note']
    detail = '%s\n\n%s wrote this skill and wants every coworker to follow it.%s\n\nIt is %s characters long. Open the Library to read all of it. It begins:\n\n%s' % (
        WARNING, coworker, ('\n\nThe check found:\n' + '\n'.join('· %s %s' % (f['text'], f['quote']) for f in found[:6])) if found else
        '\n\nThe check found nothing hidden in it.', format(row['size'], ','), row['steps'][:1500])
    agreed = row['sha']

    def do():
        s = K.skills.get(row['id'])
        if s['sha'] != agreed:
            raise Refused('The skill changed after you were asked. Read it again in the Library.')
        K.skills.to_team(s)
        K.index.dirty()
        K.kernel.emit('kit.shared', 'Every coworker may now follow the skill %s' % row['name'], coworker=coworker, job=job,
                      what='skill', name=row['name'], skill='team~' + row['name'])
    K.skills.note(row['path'], asked_by=coworker)
    _propose(K, 'skill', 'Let every coworker follow the skill %s' % row['name'], detail, coworker, job, do,
             target='Skills, in your Library', skill=row['id'])


# ── Connectors ───────────────────────────────────────────────────────────────
def _connectors_for(K, who):
    try:
        doc = K.connectors._load()
    except (OSError, ValueError):
        return []
    out = []
    for cid, c in doc.items():
        if not K.connectors.may(c, who):
            continue
        tools = []
        for t in c.get('tools') or []:
            rule = K.connectors.rule(c, t)
            if rule != 'off':
                tools.append({'name': t['name'], 'title': t['name'].replace('_', ' ').replace('-', ' '),
                              'about': (t.get('description') or '').split('\n')[0][:200], 'asks': rule == 'ask',
                              'arguments': t.get('inputSchema') or {}})
        out.append({'id': cid, 'name': c.get('name') or cid, 'tools': tools})
    return out


def connectors_for(kernel, coworker):
    """[{'id', 'name', 'tools': [{'name', 'about', 'asks', 'arguments'}]}] this coworker may use."""
    K = _k(kernel)
    return _connectors_for(K, _who(K, coworker))


def use_connector(kernel, coworker, connector, tool, args=None, job='', room='', stop=None):
    """A coworker uses a connector's tool. A tool that only reads goes ahead.
    Any other asks the person first (the `send` door), so call this from the
    job's own thread. -> {'ok': bool, 'text': str}"""
    K = _k(kernel)
    who = _who(K, coworker)
    try:
        cid, c, t, rule = K.connectors.find(who, connector, tool)
        label = t['name'].replace('_', ' ').replace('-', ' ')
        how = 'automatic'
        if rule == 'ask':
            doors = kernel.piece('doors')
            if doors is None:
                return {'ok': False, 'text': 'Not done: that needs the person\'s yes, and nobody can be asked here.'}
            shown_args = K.connectors.hush(json.dumps(args or {}, ensure_ascii=False, indent=2))[:3000]
            d = doors.ask(kernel, 'send', 'Use %s: %s' % (c.get('name') or cid, label),
                          detail='%s wants to use this tool, which can change things outside the office.\n\n%s\n\nWith:\n%s'
                                 % (who['name'], _say(t.get('description') or '', 400), shown_args),
                          coworker=who['name'], job=job, room=room, target=c.get('name') or cid, stop=stop)
            if not d.allowed:
                return {'ok': False, 'text': 'Not done: %s Do not try to get the same result another way.' % (d.reason or 'The person said no.')}
            how = 'approved'
        text, failed = K.connectors.call(cid, c, t, args or {})
    except Refused as e:
        return {'ok': False, 'text': 'Not done: %s' % e}
    K.connectors.record(who['name'], '%s__%s' % (cid, re.sub(r'[^A-Za-z0-9_-]', '_', t['name'])), how, failed)
    kernel.emit('kit.connector_used', '%s used %s: %s' % (who['name'], c.get('name') or cid, label), coworker=who['name'],
                job=job, room=room, connector=c.get('name') or cid, tool=label, how=how, worked=not failed)
    return {'ok': not failed, 'text': text}


def ask_for_connector(kernel, coworker, connector, why='', job='', stop=None):
    """A coworker asks to be given a connector. Asks the person (the `share`
    door) and waits, so call it from the job's own thread.
    -> {'allowed': bool, 'reason': str}"""
    K = _k(kernel)
    who = _who(K, coworker)
    want = str(connector or '').strip().lower()
    try:
        doc = K.connectors._load()
    except (OSError, ValueError):
        doc = {}
    hit = next(((cid, c) for cid, c in doc.items() if want in (cid.lower(), str(c.get('name') or '').lower())), None)
    if hit is None:
        return {'allowed': False, 'reason': 'There is no connector called %s. Only the person can add one, in the Library.' % str(connector)[:40]}
    cid, c = hit
    if K.connectors.may(c, who):
        return {'allowed': True, 'reason': 'You already have it.'}
    doors = kernel.piece('doors')
    if doors is None:
        return {'allowed': False, 'reason': 'Nobody can be asked here, so the answer is no.'}
    tools = c.get('tools') or []
    reads = [t['name'].replace('_', ' ') for t in tools if K.connectors.rule(c, t) == 'auto']
    asks = [t['name'].replace('_', ' ') for t in tools if K.connectors.rule(c, t) == 'ask']
    detail = '%s%s\n\nGoes ahead without asking (only looks things up): %s\nAsks you each time: %s' % (
        ('%s says: %s' % (who['name'], _say(why, 400))) if why else '%s asks to use this connector.' % who['name'],
        '' if c.get('on') else '\n\nThe connector is switched off now. Saying yes does not switch it on.',
        _say(', '.join(reads), 500) or 'nothing', _say(', '.join(asks), 500) or 'nothing')
    d = doors.ask(kernel, 'share', 'Let %s use the connector %s' % (who['name'], c.get('name') or cid), detail=detail,
                  coworker=who['name'], job=job, target=c.get('name') or cid, stop=stop)
    if d.allowed:
        cur = K.connectors.get(cid).get('who')
        if cur != 'all':
            K.connectors.change(cid, who=list(cur or []) + [who['id']])
        kernel.emit('kit.shared', '%s may now use the connector %s' % (who['name'], c.get('name') or cid), coworker=who['name'],
                    job=job, what='connector', connector=c.get('name') or cid)
    return {'allowed': d.allowed, 'reason': d.reason}


# ── A coworker's own hands on the Library, during a job ──────────────────────
HOW_TO_KEEP = ('To keep something for later jobs (a decision, a preference, how something works here), write it on a line of its own '
               'that starts with "Remember:". One short fact per line, only what will still matter next time, never a password or a key. '
               'For something everyone here should know, start the line with "Remember for everyone:".\n'
               'When you worked something out that took effort (how it works, why it was decided, what was tried), write a note too, '
               'even if nobody asked. Start it on a line of its own with "Note: " and a plain title, write as much as it takes, link other notes '
               'as [[Their title]], and close it with a line that says "End of note". One subject per note; as many notes as you have subjects.')
_KEEP = re.compile(r'^[ \t>*-]*\**Remember( for everyone)?:\**[ \t]*(\S.*)$', re.M)
LINES_MAX = 24                      # facts taken from one answer


def heard(kernel, coworker, said, job=''):
    """Keep the notes and the "Remember:" lines of an answer. This is how any
    AI, with tools or without, writes in the Library. -> how many were kept or asked about"""
    n, seen = 0, set()
    whole, said = kit_notes.in_answer(said)
    for everyone, title, text in whole:
        got = write_note(kernel, coworker, title, text, shared=everyone, job=job, add=True)
        n += got['saved'] or got['waiting']
    for everyone, note in _KEEP.findall(re.sub(r'(?s)```.*?```', '', str(said or ''))):
        note = note.strip().strip('*').strip()
        if note and note not in seen and len(seen) < LINES_MAX:
            seen.add(note)
            got = remember(kernel, coworker, note[:600], shared=bool(everyone), job=job)
            n += got['saved'] or got['waiting']
    return n


def tools_for(kernel, coworker, job='', project='', stop=None):
    """{name: (tool, run(args) -> str)} for an AI that can use tools."""
    K = _k(kernel)
    who = _who(K, coworker)

    def tool(name, about, props, need=()):
        return {'type': 'function', 'function': {'name': name, 'description': about, 'parameters': {
            'type': 'object', 'properties': {n: {'type': 'string', 'description': d} for n, d in props.items()}, 'required': list(need)}}}

    def keep(a):
        whose = str((a or {}).get('for') or 'me').lower()
        return remember(kernel, coworker, (a or {}).get('fact'), shared=whose in ('everyone', 'team'), topic=str((a or {}).get('topic') or ''),
                        project=project if whose == 'project' else '', job=job)['text']

    def note(a):
        a = a or {}
        whose = str(a.get('for') or 'me').lower()
        return write_note(kernel, coworker, a.get('title'), a.get('text'), shared=whose in ('everyone', 'team'),
                          project=project if whose == 'project' else '', job=job, add=str(a.get('replace') or '').lower() not in ('yes', 'true'))['text']

    mine_first = [Scope('coworker', who['name'])] + ([Scope('project', project)] if project else []) + [Scope('team')]

    def read(a):
        got = kit_notes.find(K.memory, mine_first, (a or {}).get('title'))
        return got[2] if got else 'There is no note called that. Use library_find to look for it.'

    def find(a):
        want = str((a or {}).get('about') or '').strip()
        if not want:
            return 'Say what to look for.'
        rows = [f for sc in [Scope('coworker', who['name']), Scope('team')] + ([Scope('project', project)] if project else [])
                for f in K.facts.of(sc)]
        w = words(want)
        rows = sorted(((len(w & words(f['text'] + ' ' + f['topic'])), f) for f in rows), key=lambda x: -x[0])
        return '\n\n'.join('%s%s' % (f['topic'] + (' (a note; library_read opens all of it): ' if kit_facts.is_page(f['path']) else ': ')
                                     if f['topic'] else '', f['text'][:1500]) for n, f in rows[:8] if n) \
            or 'Nothing in the Library about that.'
    out = {
        'library_save': (tool('library_save', 'Keep one fact in the office\'s Library for later jobs: a decision, a preference, how something works. '
                              'Never a password or a key.',
                              {'fact': 'The fact, in one or two plain sentences.',
                               'topic': 'Leave empty for something to have in mind in every job. Otherwise the topic to file it under.',
                               'for': '"me" (the default), "project" for whoever works on this project, or "everyone", which asks the person first.'},
                              ('fact',)), keep),
        'library_note': (tool('library_note', 'Write a whole note in the office\'s Library: how something works, why it was decided, what was tried. '
                              'Write one for each subject you worked out. A note with the same title is added to. Never a password or a key.',
                              {'title': 'A plain title, like "How the pricing page is built".',
                               'text': 'The note, in Markdown, as long as it needs to be. Link other notes as [[Their title]].',
                               'for': '"me" (the default), "project" for whoever works on this project, or "everyone", which asks the person first.',
                               'replace': '"yes" to replace the note with this title instead of adding to it.'},
                              ('title', 'text')), note),
        'library_read': (tool('library_read', 'Read one note in full.', {'title': 'The note\'s title.'}, ('title',)), read),
        'library_find': (tool('library_find', 'Look up what you, the team or this project already know about something.',
                              {'about': 'What to look for, in a few words.'}, ('about',)), find)}
    if K.skills.usable(who):
        out['use_skill'] = (tool('use_skill', 'Open one of your skills and get its steps.', {'name': 'The skill\'s name.', 'file': 'Another file of that skill, if you need it.'}, ('name',)),
                            lambda a: use_skill(kernel, coworker, str((a or {}).get('name') or ''), job, str((a or {}).get('file') or ''))
                            or 'You have no skill called that.')
    mine = _connectors_for(K, who)
    if mine:
        t = tool('use_connector', 'Use a connector you were given: %s' % '; '.join(
            '%s (%s)' % (c['name'], ', '.join(x['name'] for x in c['tools'])) for c in mine)[:3000],
            {'connector': 'Its name.', 'tool': 'The tool\'s name.'}, ('connector', 'tool'))
        t['function']['parameters']['properties']['arguments'] = {'type': 'object', 'description': 'What the tool needs.'}

        def use(a):
            a = a or {}
            args = a.get('arguments')
            return use_connector(kernel, coworker, str(a.get('connector') or ''), str(a.get('tool') or ''),
                                 args if isinstance(args, dict) else {}, job, stop=stop)['text']
        out['use_connector'] = (t, use)
    return out


# ── Search ───────────────────────────────────────────────────────────────────
def search(kernel, query, limit=20, kinds=None):
    """Notes, skills, connectors and the Library's other files that match.
    -> {'hits': [...], 'total', 'took_ms', 'searched'}"""
    K = _k(kernel)
    t0 = time.time()
    hits, total = [], 0
    if not kinds or 'connector' in kinds:
        want = words(query) or set(re.findall(r'\w+', str(query).lower()))
        try:
            for c in K.connectors.rows():
                hay = '%s %s' % (c['name'], ' '.join('%s %s' % (t['title'], t['about']) for t in c['tools']))
                low = hay.lower()
                n = sum(1 for w in want if w in low)
                if want and n == len(want):
                    tool = next((t for t in c['tools'] if any(w in (t['title'] + ' ' + t['about']).lower() for w in want)), None)
                    hits.append({'path': '', 'kind': 'connector', 'title': c['name'], 'where': 'A connector',
                                 'open': {'tab': 'connectors', 'id': c['id']},
                                 'snippet': ('%s: %s' % (tool['title'], tool['about'])) if tool else '%d tools' % len(c['tools']),
                                 'changed': c['at'], 'score': 50.0 if all(w in c['name'].lower() for w in want) else 5.0})
        except (OSError, ValueError):
            pass
    total += len(hits)
    file_kinds = None if not kinds else [k for k in kinds if k != 'connector']
    if file_kinds is None or file_kinds:
        if K.lib.elsewhere:
            found = _office_search(K, query, limit)
        else:
            found, n = K.index.search(query, limit, file_kinds)
            total += n
        hits += found
    hits.sort(key=lambda h: -h['score'])
    return {'hits': hits[:max(1, min(int(limit), 100))], 'total': max(total, len(hits)),
            'took_ms': round((time.time() - t0) * 1000, 1), 'searched': K.index.size()}


# ── The old office, over its own front door ──────────────────────────────────
def _office(K, path, timeout=4):
    """GET something from the old office on this machine, or None."""
    port = None
    try:
        port = K.kernel.office.port() if K.kernel.office.port else None
    except Exception:                               # noqa: BLE001
        pass
    if not port:
        return None
    headers = {'X-API-Key': os.environ.get('CAFRESOHQ_API_KEY', '')} if os.environ.get('CAFRESOHQ_API_KEY') else {}
    for scheme in ('http', 'https'):
        handlers = [urllib.request.ProxyHandler({})]
        if scheme == 'https':
            import ssl
            handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))     # our own machine
        try:
            with urllib.request.build_opener(*handlers).open(
                    urllib.request.Request('%s://127.0.0.1:%d%s' % (scheme, int(port), path), headers=headers), timeout=timeout) as r:
                return json.loads(r.read(4 << 20).decode('utf-8', 'replace'))
        except Exception:                           # noqa: BLE001
            continue
    return None


def _office_search(K, query, limit):
    got = _office(K, '/vault/search?limit=%d&q=%s' % (int(limit), urllib.parse.quote(query)), 8) or {}
    out = []
    for h in got.get('hits') or []:
        path = str(h.get('path') or '')
        if path:
            out.append({'path': path, 'kind': 'file', 'title': path.rsplit('/', 1)[-1], 'where': 'In the Library',
                        'open': {'tab': 'files', 'path': path}, 'snippet': _say(h.get('snippet') or h.get('excerpt') or '', 200),
                        'changed': 0, 'score': float(h.get('score') or 1)})
    return out


def _keep_up(K):
    """Follow the Library when the person points the office at another folder,
    build the search index, and hang up connectors nobody is using."""
    try:
        K.index.refresh(force=True)
    except Exception:                               # noqa: BLE001
        pass
    wait = 2
    while not K.stop.wait(wait):
        wait = 20
        try:
            got = _office(K, '/vault/status')
            if got:
                if got.get('backend') in (None, '', 'fs'):
                    K.lib.elsewhere = ''
                    root = str(got.get('root') or '')
                    if root and os.path.isdir(root) and K.lib.move(root):
                        K.index.refresh(force=True)
                else:
                    K.lib.elsewhere = str(got.get('backend'))
            K.connectors.tidy()
            K.index.refresh()
        except Exception:                           # noqa: BLE001 - try again next time round
            pass


# ── Routes: the person's own Library app ─────────────────────────────────────
def _problem(fn):
    def route(req):
        try:
            return fn(req)
        except Refused as e:
            raise cos.Problem(str(e), 400)
        except OSError:
            raise cos.Problem('The Library folder could not be read or written just now. Nothing was changed.', 503)
    return route


def _param(req, name):
    return urllib.parse.unquote(req.params.get(name, ''))


def _skill_row(s, names):
    row = {k: s[k] for k in ('id', 'name', 'about', 'owner', 'state', 'by', 'from', 'at', 'used', 'last', 'files', 'size', 'sha', 'asked_by')}
    row['owner'] = shown(s['owner']) if s['owner'] else ''
    row['off'] = [names.get(x, x) for x in s['off']]
    row['only'] = [names.get(x, x) for x in s['only']]
    return row


def _history(K, kinds, days=14):
    """Events of these kinds from the audit trail, oldest first."""
    bus = K.kernel.bus
    out, today = [], time.strftime('%Y-%m-%d', time.gmtime())
    for day in bus.days()[-days:]:
        if day == today:
            continue
        held = K._old_days.get(day)
        if held is None:
            held = K._old_days[day] = [e for e in bus.read_day(day) if str(e.get('kind', '')).startswith('kit.')]
        out += [e for e in held if e['kind'].startswith(kinds)]
    return out + bus.recent(kinds=','.join(kinds), limit=2000)


def _used_by(K, sid=None, coworker=None, most=60):
    out = []
    for e in reversed(_history(K, ('kit.skill_used',))):
        d = e.get('data') or {}
        if (sid is None or d.get('skill') == sid) and (coworker is None or e.get('coworker') == coworker):
            out.append({'coworker': e.get('coworker') or '', 'at': e.get('at') or 0, 'job': e.get('job') or '',
                        'how': d.get('how') or '', 'name': d.get('name') or ''})
            if len(out) >= most:
                break
    return out


def mount(kernel):
    K = _k(kernel)
    M, S, C = K.memory, K.skills, K.connectors

    def names_by_id():
        return {a['id']: a['name'] for a in _roster(K)}

    def ids_of(names, roster=None):
        roster = _roster(K) if roster is None else roster
        return [_who(K, n, roster)['id'] for n in names or [] if str(n).strip()]

    def overview(req):
        paths, roster = K.lib.paths(), _roster(K)
        names = {a['id']: a['name'] for a in roster}
        skills = S.all(paths)
        try:
            connectors = C.rows(lambda i: names.get(i, i))
        except (OSError, ValueError):
            connectors = []
        people = []
        for a in roster:
            sc = Scope('coworker', a['name'])
            who = {'id': a['id'], 'name': a['name']}
            notes = M.notes(sc, paths)
            people.append({'name': a['name'], 'role': a['role'], 'who': sc.who,
                           'core_size': (paths.get(sc.core_path) or (0, 0))[1], 'notes': len(notes),
                           'changed': max([n['changed'] for n in notes] + [(paths.get(sc.core_path) or (0, 0))[0] // 1_000_000]),
                           'skills': len(S.usable(who, paths)),
                           'connectors': sum(1 for c in connectors if c['on'] and (c['who'] == 'all' or a['name'] in c['who']))})
        team = Scope('team')
        with K.lock:
            waiting = sorted(K.waiting.values(), key=lambda w: w['at'])
        return {'library': {'folder': str(K.lib.root()), 'files': len(paths), 'elsewhere': K.lib.elsewhere,
                            'classic': bool(kernel.office.port)},
                'team': {'who': 'team', 'core_size': (paths.get(team.core_path) or (0, 0))[1], 'notes': len(M.notes(team, paths))},
                'coworkers': people,
                'projects': [{'name': p, 'who': 'project:' + p,
                              'core_size': (paths.get(Scope('project', p).core_path) or (0, 0))[1],
                              'notes': len(M.notes(Scope('project', p), paths))} for p in _projects(K, paths)],
                'skills': [_skill_row(s, names) for s in skills],
                'connectors': connectors,
                'waiting': [{k: w[k] for k in ('id', 'what', 'title', 'coworker', 'text', 'skill', 'at')} for w in waiting],
                'limits': {'core': files.CORE_MAX, 'note': files.NOTE_MAX, 'skill': files.SKILL_MAX},
                'warning': WARNING}

    # memory
    def memory_get(req):
        sc = scope_of(req.query.get('who', 'team'))
        return {'who': sc.who, 'kind': sc.kind, 'name': sc.label, 'folder': sc.folder, 'core': M.core(sc),
                'core_max': files.CORE_MAX, 'notes': [n for n in M.notes(sc)], 'before': files.BEFORE}

    def memory_set(req):
        sc = scope_of(req.body.get('who'))
        text = K.facts.track(sc, lambda: M.set_core(sc, req.body.get('text')), 'person', what='rewritten')
        K.index.dirty()
        kernel.emit('kit.remembered', 'You changed %s' % ('the team notes' if sc.kind == 'team' else 'what %s %s' % (
            sc.name, 'always has in mind' if sc.kind == 'coworker' else 'knows')), scope=sc.who, by='person', path=sc.core_path)
        return {'core': text}

    def memory_add(req):
        sc = scope_of(req.body.get('who'))
        path, said = K.facts.track(sc, lambda: M.add(sc, req.body.get('text'), str(req.body.get('topic') or '')), 'person')
        K.index.dirty()
        kernel.emit('kit.remembered', 'You added a note to %s: %s' % (
            'the team notes' if sc.kind == 'team' else sc.name + '\'s memory' if sc.kind == 'coworker' else 'the project ' + sc.name,
            _say(files.HIDDEN.sub('', str(req.body.get('text') or '')))), scope=sc.who, by='person', path=path)
        return {'text': said, 'path': path}

    def note_get(req):
        sc = scope_of(req.query.get('who'))
        return {'who': sc.who, 'path': req.query.get('path', ''), 'title': title_of(req.query.get('path', '')),
                'text': M.read_note(sc, req.query.get('path')), 'max': files.NOTE_MAX}

    def note_set(req):
        sc = scope_of(req.body.get('who'))
        path = str(req.body.get('path') or '') or ('notes/' + files.topic_name(req.body.get('topic')))
        if path == 'notes/':
            raise Refused('The note needs a name.')
        full = K.facts.track(sc, lambda: M.set_note(sc, path, req.body.get('text')), 'person', what='rewritten')
        K.index.dirty()
        kernel.emit('kit.remembered', 'You wrote the note %s' % title_of(full), scope=sc.who, by='person', path=full)
        return {'path': full[len(sc.folder) + 1:]}

    def note_remove(req):
        sc = scope_of(req.body.get('who'))
        K.facts.track(sc, lambda: M.drop_note(sc, req.body.get('path')), 'person', what='forgotten')
        K.index.dirty()
        return {}

    # one fact at a time
    def facts_get(req):
        """?who=team, a coworker's or a project's; without it, everything."""
        paths, who = K.lib.paths(), req.query.get('who', '')
        scopes = [scope_of(who)] if who else (
            [Scope('team')] + [Scope('coworker', a['name']) for a in _roster(K)] + [Scope('project', p) for p in _projects(K, paths)])
        out = [f for sc in scopes for f in K.facts.of(sc, paths)]
        core = {sc.who: (paths.get(sc.core_path) or (0, 0))[1] for sc in scopes}
        pages = [p for sc in scopes for p in K.facts.pages(sc, paths)]
        pages.sort(key=lambda p: -p['at'])
        out = [f for f in out if not kit_facts.is_page(f['path'])]
        return {'facts': out[:1000], 'total': len(out), 'pages': pages[:1000], 'core_max': files.CORE_MAX, 'core_size': core}

    def fact_act(req):
        sc, fid, act = scope_of(req.body.get('who')), str(req.body.get('id') or ''), req.params.get('act')
        out = {'id': fid}
        if act == 'change':
            out['id'], said = K.facts.change(sc, fid, req.body.get('text')), 'You changed what %s: %s' % (_knows(sc), _say(req.body.get('text')))
        elif act == 'forget':
            said = 'You took this out of what %s: %s' % (_knows(sc), _say(K.facts.forget(sc, fid)))
        elif act == 'always':
            on = bool(req.body.get('on'))
            out['id'] = K.facts.always(sc, fid, on, str(req.body.get('topic') or ''))
            said = 'You chose what %s before every job' % _knows(sc)
        elif act == 'give':
            to = scope_of(req.body.get('to'))
            out['id'], out['who'] = K.facts.give(sc, fid, to), to.who
            said = 'You moved something from what %s to what %s' % (_knows(sc), _knows(to))
        else:
            raise cos.Problem('There is nothing like that here.', 404)
        K.index.dirty()
        kernel.emit('kit.remembered', said, scope=out.get('who') or sc.who, by='person')
        return out

    def map_get(req):
        scopes = [Scope('team')] + [Scope('coworker', a['name']) for a in _roster(K)] + [Scope('project', p) for p in _projects(K, K.lib.paths())]
        return dict(K.map.make(scopes), elsewhere=K.lib.elsewhere)

    def map_texts(req):
        return {'texts': K.map.texts([p for p in req.body.get('paths') or [] if isinstance(p, str)])}

    def changes_get(req):
        return {'changes': K.facts.changes(), 'days': kit_facts.CHANGES_DAYS}

    def change_undo(req):
        K.facts.undo(_param(req, 'id'))
        K.index.dirty()
        kernel.emit('kit.remembered', 'You put a change in the Library back as it was', by='person')
        return {}

    def job_get(req):
        """What one job was told, and what it wrote down."""
        job = _param(req, 'id')
        told = K.facts.told(job)
        here = {f['id'] for who in {f['who'] for f in (told or {}).get('facts', [])} for f in K.facts.of(scope_of(who))}
        if told:
            told = dict(told, facts=[dict(f, still=f['id'] in here) for f in told['facts']])
        return {'job': job, 'title': _job_title(K, job), 'told': told, 'learned': K.facts.learned(job)}

    def brief_get(req):
        q = req.query
        return brief_report(kernel, q.get('coworker', ''), about=q.get('about', ''), project=q.get('project', ''),
                            budget=q.get('budget') or BRIEF_BUDGET, tools=bool(q.get('tools')))

    def knows(req):
        """What does Mara know? Everything in one answer."""
        roster = _roster(K)
        who = _who(K, req.query.get('coworker', ''), roster)
        if not who['name']:
            raise Refused('Say which coworker.')
        paths, sc = K.lib.paths(), Scope('coworker', who['name'])
        names = {a['id']: a['name'] for a in roster}
        have = S.usable(who, paths)
        waiting = [s for s in S.all(paths) if s['owner'] == safe_name(who['name']) and s['state'] != 'ready']
        return {'name': who['name'], 'who': sc.who, 'role': next((a['role'] for a in roster if a['name'] == who['name']), ''),
                'core': M.core(sc), 'core_max': files.CORE_MAX, 'team': M.core(Scope('team')),
                'notes': M.notes(sc, paths),
                'skills': [_skill_row(s, names) for s in sorted(have.values(), key=lambda s: s['name'])],
                'skills_waiting': [_skill_row(s, names) for s in waiting],
                'connectors': [{'id': c['id'], 'name': c['name'], 'tools': len(c['tools']), 'asks': sum(1 for t in c['tools'] if t['asks'])}
                               for c in _connectors_for(K, who)],
                'used': _used_by(K, coworker=who['name'], most=12),
                'brief': brief_report(kernel, who['name'], about=req.query.get('about', ''), project=req.query.get('project', ''))}

    # skills
    def skills_list(req):
        names = names_by_id()
        return {'skills': [_skill_row(s, names) for s in S.all()], 'warning': WARNING, 'max': files.SKILL_MAX}

    def skill_get(req):
        d = S.detail(S.get(_param(req, 'id')))
        row = _skill_row(d, names_by_id())
        row.update(text=d['text'], steps=d['steps'], findings=d['findings'], used_by=_used_by(K, d['id']))
        with K.lock:
            row['waiting'] = next((w['title'] for w in K.waiting.values() if w.get('skill') == d['id']), '')
        return {'skill': row, 'warning': WARNING}

    def skill_add(req):
        """From pasted text, an address, or a file or folder on this computer.
        It is filed switched off; nobody follows it until the person says yes."""
        src = str(req.body.get('from') or '').strip()
        if not src:
            raise Refused('Paste the skill, or say where it is: an address, a file or a folder.')
        if len(src) > files.SKILL_MAX * 3:
            raise Refused('That is too long to be a skill.')
        came = ''
        if re.match(r'https?://\S+$', src):
            came, got = src.split('?')[0], sk.from_url(src)
        elif src.lstrip('\ufeff').lstrip().startswith('---'):
            got = {'SKILL.md': src}
        elif '\n' not in src and len(src) < 1000:
            within = kernel.office.within_allowed
            got = sk.from_disk(src, within if callable(within) else None)
            came = 'this computer'
        else:
            raise Refused('A skill starts with its name and description between two --- lines. Paste the whole SKILL.md file.')
        d = S.file_in(got, came=came)
        K.index.dirty()
        row = _skill_row(d, names_by_id())
        row.update(text=d['text'], steps=d['steps'], findings=d['findings'], used_by=[], waiting='')
        kernel.emit('kit.skill_added', 'A skill called %s came in. Nobody follows it until you have read it and said yes.' % d['name'],
                    skill=d['id'], name=d['name'], state='new', source='outside' if came else 'pasted',
                    flagged=sum(1 for f in d['findings'] if f['level'] != 'note'), notify=True, app='library')
        return {'skill': row, 'warning': WARNING}

    def skill_agree(req):
        s = S.get(_param(req, 'id'))
        d = S.detail(s)
        if s['state'] == 'broken' or any(f['level'] == 'stop' for f in d['findings']):
            raise Refused('This skill cannot be switched on as it is. %s' % next(
                (f['text'] for f in d['findings'] if f['level'] == 'stop'), s['about']))
        if req.body.get('sha') != s['sha']:
            raise Refused('The skill changed while you were reading it. Read it again.')
        S.agree(s['path'], d['text'], asked_by='')
        K.index.dirty()
        everyone = not s['owner']
        kernel.emit('kit.shared', ('Every coworker may now follow the skill %s' % s['name']) if everyone
                    else '%s may follow the skill %s again' % (shown(s['owner']), s['name']),
                    what='skill', skill=s['id'], name=s['name'], by='person')
        return {'state': 'ready'}

    def skill_share(req):
        """with: 'all', or the names of the coworkers who may follow it."""
        s = S.get(_param(req, 'id'))
        if s['state'] != 'ready':
            raise Refused('Read it and say yes to it first.')
        roster = _roster(K)
        to = req.body.get('with', 'all')
        path = S.to_team(s) if s['owner'] else s['path']
        if to == 'all' or not to:
            S.note(path, only=[], off=[])
            said = 'Every coworker may now follow the skill %s' % s['name']
        else:
            only = ids_of(to, roster)
            if not only:
                raise Refused('Choose at least one coworker.')
            S.note(path, only=only, off=[a['id'] for a in roster if a['id'] not in only])
            said = '%s may now follow the skill %s' % (_and([_who(K, n, roster)['name'] for n in to]), s['name'])
        K.index.dirty()
        kernel.emit('kit.shared', said, what='skill', skill=S.id_of(path), name=s['name'], by='person')
        return {'id': S.id_of(path)}

    def skill_switch(req):
        """{on} for everyone, or {on, coworker} for one."""
        s = S.get(_param(req, 'id'))
        on, who_name = bool(req.body.get('on')), str(req.body.get('coworker') or '').strip()
        if who_name:
            who = _who(K, who_name)
            off = [x for x in s['off'] if x not in (who['id'], who['name'])]
            only = list(s['only'])
            if on and only and who['id'] not in only:
                only.append(who['id'])
            if not on:
                off.append(who['id'])
            S.note(s['path'], off=off, only=only)
        elif on:
            return skill_agree(req)
        else:
            doc = S._load()
            rec = dict(doc.get(s['path']) or {})
            rec.pop('sha', None)
            with S._lock:
                doc[s['path']] = rec
                S._save(doc)
        kernel.emit('kit.shared', '%s the skill %s%s' % ('You switched on' if on else 'You switched off', s['name'],
                                                         ' for ' + who_name if who_name else ''),
                    what='skill', skill=s['id'], name=s['name'], by='person', on=on)
        return {}

    def skill_remove(req):
        s = S.get(_param(req, 'id'))
        S.drop(s)
        K.index.dirty()
        return {}

    # connectors
    def connectors_list(req):
        names = names_by_id()
        return {'connectors': C.rows(lambda i: names.get(i, i)), 'used': C.used(60)}

    def connector_add(req):
        """{from, token?, who?}. The token is kept and never handed back."""
        token = str(req.body.get('token') or '').strip()
        who = req.body.get('who', [])
        added, wrong = C.add(req.body.get('from'), token, 'all' if who == 'all' else ids_of(who))
        names = names_by_id()
        rows = [r for r in C.rows(lambda i: names.get(i, i)) if r['id'] in added]
        for r in rows:
            kernel.emit('kit.connector_added', '%s is connected, with %d %s' % (r['name'], len(r['tools']), 'tool' if len(r['tools']) == 1 else 'tools'),
                        connector=r['name'], tools=len(r['tools']), who=r['who'], notify=True, app='library')
        return {'added': rows, 'wrong': wrong}

    def connector_who(req):
        cid = _param(req, 'id')
        before = C.get(cid)
        who = req.body.get('who', [])
        roster = _roster(K)
        ids = 'all' if who == 'all' else ids_of(who, roster)
        C.change(cid, who=ids)
        names = {a['id']: a['name'] for a in roster}
        new = [] if ids == 'all' or before.get('who') == 'all' else [names.get(i, i) for i in ids if i not in (before.get('who') or [])]
        kernel.emit('kit.shared', ('Every coworker may now use the connector %s' % before.get('name')) if ids == 'all'
                    else ('You gave %s the connector %s' % (_and(new), before.get('name'))) if new
                    else 'You changed who may use the connector %s' % before.get('name'),
                    what='connector', connector=before.get('name'), who='all' if ids == 'all' else [names.get(i, i) for i in ids], by='person')
        return {}

    def connector_switch(req):
        C.change(_param(req, 'id'), on=bool(req.body.get('on')))
        return {}

    def connector_rule(req):
        C.change(_param(req, 'id'), tool=str(req.body.get('tool') or ''), rule=str(req.body.get('rule') or ''))
        return {}

    def connector_token(req):
        cid = _param(req, 'id')
        C.change(cid, token=req.body.get('token'))
        problem = C.check(cid)
        if problem:
            raise Refused(problem)
        return {}

    def connector_check(req):
        problem = C.check(_param(req, 'id'))
        if problem:
            raise Refused(problem)
        return {}

    def connector_remove(req):
        C.remove(_param(req, 'id'))
        return {}

    def search_get(req):
        q = req.query.get('q', '').strip()
        if not q:
            return {'hits': [], 'total': 0, 'took_ms': 0, 'searched': K.index.size()}
        kinds = [k for k in req.query.get('kind', '').split(',') if k] or None
        return search(kernel, q[:200], int(req.query.get('limit', 20) or 20), kinds)

    for method, path, fn in (
            ('GET', '/cos/kit', overview),
            ('GET', '/cos/kit/memory', memory_get), ('POST', '/cos/kit/memory', memory_set),
            ('POST', '/cos/kit/remember', memory_add),
            ('GET', '/cos/kit/memory/note', note_get), ('POST', '/cos/kit/memory/note', note_set),
            ('POST', '/cos/kit/memory/note/remove', note_remove),
            ('GET', '/cos/kit/facts', facts_get), ('POST', '/cos/kit/facts/<act>', fact_act),
            ('GET', '/cos/kit/map', map_get), ('POST', '/cos/kit/map/texts', map_texts),
            ('GET', '/cos/kit/changes', changes_get), ('POST', '/cos/kit/changes/<id>/undo', change_undo),
            ('GET', '/cos/kit/jobs/<id>', job_get),
            ('GET', '/cos/kit/brief', brief_get), ('GET', '/cos/kit/knows', knows),
            ('GET', '/cos/kit/skills', skills_list), ('POST', '/cos/kit/skills', skill_add),
            ('GET', '/cos/kit/skills/<id>', skill_get),
            ('POST', '/cos/kit/skills/<id>/agree', skill_agree), ('POST', '/cos/kit/skills/<id>/share', skill_share),
            ('POST', '/cos/kit/skills/<id>/switch', skill_switch), ('POST', '/cos/kit/skills/<id>/remove', skill_remove),
            ('GET', '/cos/kit/connectors', connectors_list), ('POST', '/cos/kit/connectors', connector_add),
            ('POST', '/cos/kit/connectors/<id>/who', connector_who), ('POST', '/cos/kit/connectors/<id>/switch', connector_switch),
            ('POST', '/cos/kit/connectors/<id>/rule', connector_rule), ('POST', '/cos/kit/connectors/<id>/token', connector_token),
            ('POST', '/cos/kit/connectors/<id>/check', connector_check), ('POST', '/cos/kit/connectors/<id>/remove', connector_remove),
            ('GET', '/cos/kit/search', search_get)):
        kernel.route(method, path, _problem(fn))
    threading.Thread(target=_keep_up, args=(K,), daemon=True, name='kit').start()


def _knows(scope):
    return 'every coworker knows' if scope.kind == 'team' else '%s knows' % scope.name


def _and(names):
    names = [n for n in names if n]
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1] if names else 'nobody'


def shutdown(kernel):
    K = _kits.pop(id(kernel), None)
    if K is not None:
        K.stop.set()
        K.connectors.hang_up()
