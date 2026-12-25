"""Standing permissions and quiet hours: what the person said once, in words.

A standing permission is a yes given ahead of time, as narrow as a sentence:

    Mara may keep changes in Website without asking, until 31 January.

One coworker, one kind of door, one target, an end date. It is matched against
the door's own fields (who is asking, which kind, which target), never against
the title or the detail, which are the coworker's words. There is none for
money and none for taking over a room: those are always asked.

Quiet hours do not answer anything. They make an ask wait until morning.
"""
import datetime
import json
import os
import re
import threading
import time
import uuid

from . import doors as _doors
from . import trust_ledger as _ledger

NEVER = _doors.NEVER_STANDING
DAYS_DEFAULT, DAYS_MAX = 30, 90
RULES_MAX = 200

# What each door is, in a sentence the person reads once and remembers.
DOORS = [
    ('keep', 'Keep changes', 'Bring what a coworker changed in its room into your real files.'),
    ('publish', 'Put online', 'Put something where other people can open it.'),
    ('send', 'Send', 'Send a message, an email or a post that leaves the office.'),
    ('spend', 'Spend', 'Pay, trade or buy anything. Money is asked every time, whatever else you allow.'),
    ('install', 'Change this computer', 'Install a program or change a setting on your real computer.'),
    ('reach', 'Use the internet', 'Reach a place on the internet that the room is not already allowed.'),
    ('share', 'Share', 'Give a coworker a connector, an outside skill or one of your folders.'),
    ('takeover', 'Take over', 'Let someone else drive a room. Asked every time.'),
]
_SAY = {
    'keep': '%s may keep changes in %s without asking',
    'publish': '%s may put %s online without asking',
    'send': '%s may send things to %s without asking',
    'install': '%s may change this computer (%s) without asking',
    'reach': '%s may use %s on the internet without asking',
    'share': '%s may use %s without asking',
}
# The first that matches wins, so money and the wheel come first.
_VERBS = [
    ('spend', r'spend|pay|buy|trade|swap|tip|transfer|withdraw|top up|invest'),
    ('takeover', r'take over|drive|control'),
    ('keep', r'keep|save|bring|merge|apply'),
    ('publish', r'publish|put|deploy|release|go live'),
    ('send', r'send|email|e-mail|mail|post|message|text|reply|tweet'),
    ('install', r'install|change (?:this|my|the) computer|update (?:this|my|the) computer|change settings'),
    ('reach', r'reach|use the internet|go online|browse|visit|download from|fetch from|open'),
    ('share', r'use|share|have|connect to|read'),
]
_MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october',
           'november', 'december']
_PATHY = ('keep', 'share', 'install')


def say(coworker, kind, target):
    return _SAY[kind] % (coworker, target)


def until_words(until, zone=''):
    d = _ledger.local(until, zone)
    return '%d %s' % (d.day, _MONTHS[d.month - 1].capitalize()) + ('' if d.year == _ledger.local(time.time(), zone).year else ' %d' % d.year)


def _norm(target):
    t = _doors.clean(target, _doors.TARGET_MAX, strict=True)[0].strip()
    if t.startswith('~') or os.path.isabs(t):
        t = os.path.normpath(os.path.expanduser(t))
    return t.rstrip('/\\').casefold() if len(t) > 1 else t.casefold()


def _covers(rule_target, door_target, kind):
    r, d = _norm(rule_target), _norm(door_target)
    if not r or not d:
        return False
    if r == d:
        return True
    if kind in _PATHY:
        d2 = d.replace('\\', '/')
        r2 = r.replace('\\', '/')
        if '/' in r2:
            return d2.startswith(r2 + '/')          # a folder covers what is inside it
        return d2.rsplit('/', 1)[-1] == r2          # a project by its name
    return False


def _when(text, now, zone):
    """'until 31 January', 'for 2 weeks', 'today' → (seconds, rest of the sentence)."""
    m = re.search(r'\b(?:for|for the next)\s+(\d{1,3}|a|an|one|two|three)\s+(day|week|month)s?\b', text, re.I)
    if m:
        n = {'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3}.get(m.group(1).lower()) or int(m.group(1))
        days = n * {'day': 1, 'week': 7, 'month': 30}[m.group(2).lower()]
        return now + days * 86400, text[:m.start()] + text[m.end():]
    m = re.search(r'\b(?:just |only )?(?:for )?(today|tonight|this week)\b', text, re.I)
    if m:
        end = _ledger.day_ends(now, zone)
        if m.group(1).lower() == 'this week':
            end += (6 - _ledger.local(now, zone).weekday()) * 86400
        return end - 1, text[:m.start()] + text[m.end():]
    m = re.search(r'\b(?:until|till|through|up to)\s+(?:the\s+)?(?:end of\s+)?([\w ,/-]{3,30})$', text.strip(' .'), re.I)
    if m:
        day = _date(m.group(1), now, zone)
        if day:
            return day, text.strip(' .')[:m.start()]
    return 0, text


def _date(words, now, zone):
    words = words.strip(' .,').lower()
    today = _ledger.local(now, zone)
    y = mo = d = None
    week = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
    ahead = None
    if words in ('tomorrow', 'tomorrow night'):
        ahead = 1
    elif words.replace('next ', '') in week:
        ahead = (week.index(words.replace('next ', '')) - today.weekday()) % 7 or 7
    if ahead is not None:
        return _ledger.day_ends(now, zone) - 1 + ahead * 86400
    m = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', words)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.match(r'^(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9})(?:,?\s+(\d{4}))?$', words) \
            or re.match(r'^([a-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$', words)
        if m:
            a, b, yy = m.groups()
            name, num = (b, a) if a.isdigit() else (a, b)
            hits = [i for i, mon in enumerate(_MONTHS) if mon.startswith(name[:3]) and name in mon]
            if not hits:
                return 0
            mo, d, y = hits[0] + 1, int(num), int(yy) if yy else None
        else:
            hits = [i for i, mon in enumerate(_MONTHS) if words == mon]
            if not hits:
                return 0
            mo, d = hits[0] + 1, None       # "until the end of March"
    try:
        if y is None:
            y = today.year
            if (mo, d or 31) < (today.month, today.day):
                y += 1
        if d is None:
            first = datetime.date(y + (mo == 12), mo % 12 + 1, 1)
            d = (first - datetime.timedelta(days=1)).day
        end = today.replace(year=y, month=mo, day=d, hour=23, minute=59, second=59, microsecond=0)
    except ValueError:
        return 0
    return end.timestamp()


def understand(words, zone='', known=(), now=None):
    """Read a sentence like "Mara may keep changes in Website until Friday".
    → {'ok': True, coworker, kind, target, until, sentence} or {'ok': False, 'why': sentence}."""
    now = now or time.time()
    text = _doors.clean(words, 300)[0].strip(' .!')
    m = re.match(r'^(?:let\s+)?(?P<who>[\w][\w .\'-]{0,39}?)\s+(?:may|can|is allowed to|should be able to|could)?\s*(?P<rest>.+)$'
                 if re.match(r'^let\s', text, re.I) else
                 r'^(?P<who>[\w][\w .\'-]{0,39}?)\s+(?:may|can|is allowed to|should be able to)\s+(?P<rest>.+)$', text, re.I)
    if not m:
        return {'ok': False, 'why': 'Start with who, then what they may do. For example: Mara may keep changes in Website.'}
    who, rest = m.group('who').strip(), m.group('rest')
    for name in known:
        if name.casefold() == who.casefold():
            who = name
    rest = re.sub(r'\b(?:without (?:asking(?: me)?(?: first)?|my (?:yes|ok|okay|say|approval))|on (?:her|his|its|their) own)\b', '', rest, flags=re.I)
    until, rest = _when(rest, now, zone)
    rest = re.sub(r'\s+', ' ', rest).strip(' .,')
    kind = verb = None
    for k, rx in _VERBS:
        hit = re.match(r'^(?:always |also |now )?(%s)\b' % rx, rest, re.I)
        if hit:
            kind, verb = k, hit
            break
    if not kind:
        return {'ok': False, 'why': 'Say what they may do: keep changes, put something online, send, change this computer, '
                                    'use the internet, or use something of yours.'}
    if kind == 'spend':
        return {'ok': False, 'why': 'Money is always asked, so there is no standing yes for it. Set a limit instead: that is what stops a payment without you.'}
    if kind == 'takeover':
        return {'ok': False, 'why': 'Taking over a room is always asked, so there is no standing yes for it.'}
    after = rest[verb.end():].strip()
    after = re.sub(r'^(?:(?:its|her|his|their|the|my|any|all)\s+)?(?:changes|changed files|files|work|things|something|anything|messages?|emails?)\b', '', after, flags=re.I).strip()
    after = re.sub(r'\bonline\b', '', after, flags=re.I).strip()
    target = ''
    prep = re.search(r'(?:^|\s)(?:in|into|to|on|at|from|for|inside)\s+(.+)$', after, re.I)
    if prep:
        target = prep.group(1)
    elif after:
        target = after
    target = re.sub(r'^(?:the|my|our)\s+', '', target.strip(' .,"“”\''), flags=re.I)
    target = re.sub(r'\s+(?:project|folder)$', '', target, flags=re.I).strip()
    if kind == 'share' and re.match(r'^(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?$', target, re.I):
        kind = 'reach'                      # "may use wikipedia.org" is a place on the internet
    if not target:
        need = {'keep': 'Say where: for example, Mara may keep changes in Website.',
                'publish': 'Say what: for example, Otto may put ckBAT Pulse online.',
                'send': 'Say who it goes to: for example, Vera may send to the team list.',
                'install': 'Say what: for example, Kai may install ripgrep.',
                'reach': 'Say which place: for example, Vera may use wikipedia.org.',
                'share': 'Say what: for example, Vera may use the Calendar connector.'}[kind]
        return {'ok': False, 'why': need}
    if not until:
        until = now + DAYS_DEFAULT * 86400
    capped = until > now + DAYS_MAX * 86400
    until = min(until, now + DAYS_MAX * 86400)
    if until <= now:
        return {'ok': False, 'why': 'That end date has already passed.'}
    return {'ok': True, 'coworker': who, 'kind': kind, 'target': target, 'until': until, 'capped': capped,
            'sentence': '%s, until %s.' % (say(who, kind, target), until_words(until, zone))}


class Rules(object):
    def __init__(self, folder):
        self.path = os.path.join(str(folder), 'standing.json')
        self.lock = threading.Lock()
        self.rules = []
        try:
            with open(self.path, encoding='utf-8') as f:
                rows = json.load(f)
            self.rules = [r for r in rows if isinstance(r, dict) and r.get('kind') in _SAY]
        except (OSError, ValueError):
            pass

    def _save(self):
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.rules, f)
        os.replace(tmp, self.path)

    def all(self, now=None):
        now = now or time.time()
        with self.lock:
            return [dict(r) for r in self.rules if r['until'] > now]

    def add(self, coworker, kind, target, until, zone=''):
        """→ the rule. Raises ValueError with a sentence when it may not be."""
        if kind in NEVER or kind not in _SAY:
            raise ValueError('Money and taking over a room are always asked, so there is no standing yes for them.')
        who = _doors._name(coworker)
        target = _doors.clean(target, _doors.TARGET_MAX, strict=True)[0]
        if not who:
            raise ValueError('Say which coworker this is for.')
        if not target or target in ('*', 'anything', 'everything', 'anywhere', 'all'):
            raise ValueError('A standing yes is for one place or one thing. Say which.')
        now = time.time()
        until = float(until)
        if until <= now:
            raise ValueError('That end date has already passed.')
        until = min(until, now + DAYS_MAX * 86400)
        rule = {'id': 'rule_' + uuid.uuid4().hex[:10], 'coworker': who, 'kind': kind, 'target': target,
                'until': until, 'made': now, 'used': 0, 'last_used': 0,
                'words': '%s, until %s.' % (say(who, kind, target), until_words(until, zone))}
        with self.lock:
            self.rules = [r for r in self.rules if r['until'] > now
                          and not (r['coworker'].casefold() == who.casefold() and r['kind'] == kind
                                   and _norm(r['target']) == _norm(target))]
            if len(self.rules) >= RULES_MAX:
                raise ValueError('That is a lot of standing permissions. Take one back first.')
            self.rules.append(rule)
            self._save()
        return dict(rule)

    def remove(self, rule_id):
        with self.lock:
            hit = [r for r in self.rules if r['id'] == rule_id]
            if not hit:
                return None
            self.rules = [r for r in self.rules if r['id'] != rule_id]
            self._save()
        return hit[0]

    def match(self, coworker, kind, target, use=False):
        """The rule that covers this, or None. `use` counts it."""
        if kind in NEVER:
            return None
        now, who = time.time(), str(coworker or '').casefold()
        if not who:
            return None
        with self.lock:
            for r in self.rules:
                if r['until'] > now and r['kind'] == kind and r['coworker'].casefold() == who \
                        and _covers(r['target'], target, kind):
                    if use:
                        r['used'] = int(r.get('used') or 0) + 1
                        r['last_used'] = now
                        try:
                            self._save()
                        except OSError:
                            pass
                    return dict(r)
        return None


# ── Quiet hours ─────────────────────────────────────────────────────────────
def _minutes(hhmm):
    m = re.match(r'^(\d{1,2}):(\d{2})$', str(hhmm or '').strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError('time')
    return int(m.group(1)) * 60 + int(m.group(2))


def quiet_until(quiet, now=None, zone=''):
    """Seconds since 1970 when quiet hours end, or 0 when it is not quiet now."""
    if not quiet or not quiet.get('on'):
        return 0
    try:
        a, b = _minutes(quiet.get('from')), _minutes(quiet.get('to'))
    except ValueError:
        return 0
    if a == b:
        return 0
    now = now or time.time()
    t = _ledger.local(now, zone)
    m = t.hour * 60 + t.minute
    inside = (a <= m < b) if a < b else (m >= a or m < b)
    if not inside:
        return 0
    left = (b - m) % (24 * 60) or 24 * 60
    return now - t.second + left * 60


def clock_words(hhmm):
    m = _minutes(hhmm)
    h, mm = divmod(m, 60)
    return '%d%s %s' % (h % 12 or 12, (':%02d' % mm) if mm else '', 'am' if h < 12 else 'pm')
