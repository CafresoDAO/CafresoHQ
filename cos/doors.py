"""Doors: the one way anything leaves a coworker's room.

A coworker works freely inside its room. The person is asked only when
something would leave it. Every piece that lets something out calls

    kernel.piece('doors').ask(kernel, kind, title, ...)

and acts only on a Decision that says allowed. There is no other path, and no
coworker, job or piece may answer a door: only the person can, in the office.

Kinds of door:
    keep      bring a room's changes into the person's real files
    publish   put something online where others can open it
    send      a message, email or post that leaves the office
    spend     money: a payment, a trade, cycles, a paid AI above its limit
    install   change the real computer (packages, settings, root)
    reach     use the network beyond what the room is allowed
    share     hand a coworker a connector, a skill from outside, or a folder
    takeover  let a person or another coworker drive a room

The trust piece (cos/trust.py) may register a policy with `set_policy`. A
policy can refuse without asking (a spending limit is passed), say the person
already agreed to exactly this (a standing yes they gave), or say "not now"
(quiet hours: the ask waits). It can never say yes to money or to a takeover:
`spend` and `takeover` are always asked or refused.

What this file assumes about a coworker: everything it hands in is hostile.
The title and the detail are a coworker's words, so

  · they are cleaned before anyone sees them: no control or invisible
    characters, no right-to-left tricks, no letters from another alphabet
    dressed up as ours, clipped when long, and each of those is noted;
  · a line that reads like the office talking ("You said yes", "To:",
    "CafresoHQ:") is marked as the coworker's own words;
  · the target and the amount on the card come from the structured fields, and
    a title that names a different amount is replaced by the real one;
  · a coworker cannot flood the person: a few cards at a time, a few asks in
    ten minutes, the same ask twice is one card, and after three noes to the
    same thing it stops asking until the person lets it again;
  · a yes counts only for exactly what was shown. Anything changed is a new ask.
"""
import hashlib
import json
import math
import re
import threading
import time
import unicodedata
import uuid

KINDS = ('keep', 'publish', 'send', 'spend', 'install', 'reach', 'share', 'takeover')
NEVER_STANDING = ('spend', 'takeover')      # no policy can say yes to these
DEFAULT_WAIT = 24 * 3600

TITLE_MAX, DETAIL_MAX, TARGET_MAX, NAME_MAX, DETAIL_LINES = 140, 1500, 200, 40, 14
OPEN_MAX = 3                # cards one coworker may have waiting at once
ASKS_MAX, ASKS_WINDOW = 12, 600     # cards one coworker may raise in ten minutes
NOES_MAX, NOES_WINDOW = 3, 24 * 3600    # noes to the same thing before it stops asking
AMOUNT_MIN, AMOUNT_MAX = 0.000001, 1e15     # what a screen shows as plain digits

_policy = [None]
_lock = threading.Lock()
_open = {}          # door id -> what the person sees, while waiting
_entries = {}       # door id -> the office's own record of the ask. Never handed out.
_held = {}          # door id -> an ask that is waiting for quiet hours to end
_asked = {}         # coworker -> [times a card was raised]
_noes = {}          # (coworker, kind, target, amount, currency) -> [times the person said no]
_told = {}          # (coworker, why) -> [last time the trail was told, refusals since]
_kernel = [None]


class Decision(object):
    def __init__(self, allowed, reason='', door='', by='person'):
        self.allowed = bool(allowed)
        self.reason = reason
        self.door = door
        self.by = by            # 'person' | 'limit' | 'standing' | 'nobody'
        self.shown = ''         # the fingerprint of exactly what was asked
        self.kind = self.target = self.currency = ''
        self.amount = None

    def __bool__(self):
        return self.allowed
    __nonzero__ = __bool__

    def covers(self, kind, target='', amount=None, currency=''):
        """Is the thing about to be done the thing that was allowed? A piece
        calls this right before it acts, with what it is really about to do."""
        if not self.allowed or kind != self.kind:
            return False
        if clean(target, TARGET_MAX, strict=True)[0] != self.target:
            return False
        if kind == 'spend' or amount is not None:
            a = _amount(amount)
            return a is not None and a == self.amount and _currency(currency) == self.currency
        return True

    def as_dict(self):
        return {'allowed': self.allowed, 'reason': self.reason, 'door': self.door, 'by': self.by,
                'shown': self.shown}


class Hold(object):
    """A policy's "not now": ask the person, but not before `until` (seconds
    since 1970). The job waits. `reason` is a sentence."""

    def __init__(self, until, reason=''):
        self.until = float(until)
        self.reason = reason


def set_policy(fn):
    """fn(door) -> None to ask the person, a Decision, or a Hold. Trust piece only."""
    _policy[0] = fn


# ── A coworker's words, made safe to show ───────────────────────────────────
# Letters from Cyrillic and Greek that look like ours. Enough to stop
# "pаypal.com" and "Саfreso"; the full list is thousands long and changes.
_LOOKALIKE = dict(zip(
    'аеорсухіјѕԁһӏԛԝАВЕКМНОРСТХУЅІЈΑΒΕΖΗΙΚΜΝΟΡΤΥΧοναι',
    'aeopcyxijsdhlqwABEKMHOPCTXYSIJABEZHIKMNOPTYXovai'))
_ASCII_LETTER = re.compile(r'[A-Za-z]')
# A line that reads as if the office, or the card itself, were speaking.
_OWN_WORDS = re.compile(
    r'^\W*(?:(?:cafreso\s*hq|cafreso|the office|office|hq|system|security|admin\w*|notice|warning|'
    r'verified|approved|pre-?approved|allowed|trusted|standing permission|to|amount|total|target|'
    r'recipient|pay(?:ing)? to|from the office)\s*[:\-–—>\]]'
    r'|(?:you (?:said|already|have|agreed)|already (?:approved|allowed)|went ahead|waiting for your yes|'
    r'not done|refused|the person (?:said|agreed|approved)|no need to ask)\b)', re.I)


def clean(text, limit, lines=False, strict=False):
    """→ (text, notes). `notes` says what had to be done to it: 'hidden'
    (invisible or control characters taken out), 'lookalike' (letters from
    another alphabet standing in for ours), 'odd' (unusual forms folded to
    plain ones), 'clipped'. `strict` is for a target: every look-alike goes."""
    notes = set()
    raw = '' if text is None else str(text)
    raw = raw[:limit * 8 + 4000]            # never spend long on a huge string
    folded = unicodedata.normalize('NFKC', raw)
    if folded != raw:
        notes.add('odd')
    out, marks = [], 0
    for ch in folded:
        cat = unicodedata.category(ch)
        if ch == '\n' or cat in ('Zl', 'Zp'):
            out.append('\n' if lines else ' ')
            marks = 0
        elif ch in '\t\r' or cat == 'Zs':
            out.append(' ')
            marks = 0
        elif cat in ('Cc', 'Cf', 'Co', 'Cs', 'Cn'):
            notes.add('hidden')             # control, bidi, zero-width, private use
        elif cat in ('Mn', 'Me'):
            marks += 1
            if marks <= 2:
                out.append(ch)
            else:
                notes.add('hidden')         # a pile of accents drawn over the next line
        else:
            out.append(ch)
            marks = 0
    words = []
    for word in re.split(r'( |\n)', ''.join(out)):
        if any(c in _LOOKALIKE for c in word) and (strict or _ASCII_LETTER.search(word)):
            word = ''.join(_LOOKALIKE.get(c, c) for c in word)
            notes.add('lookalike')
        words.append(word)
    text = re.sub(r' +', ' ', ''.join(words))
    if lines:
        rows = [r.strip() for r in text.split('\n')]
        text = re.sub(r'\n{3,}', '\n\n', '\n'.join(rows)).strip()
        if text.count('\n') >= DETAIL_LINES:
            text = '\n'.join(text.split('\n')[:DETAIL_LINES])
            notes.add('clipped')
    else:
        text = text.strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + ' …'
        notes.add('clipped')
    return text, notes


def _name(coworker):
    """A coworker's name as shown. A name is who is asking, so a look-alike
    letter is dropped, never turned into ours: "Mаra" must not become Mara."""
    raw = '' if coworker is None else str(coworker)[:400]
    if _ASCII_LETTER.search(raw):
        raw = ''.join(c for c in raw if c not in _LOOKALIKE)
    name, _ = clean(raw, NAME_MAX)
    return re.sub(r'[^\w .\'-]', '', name).strip()


def _amount(amount):
    """A number a screen shows as plain digits, or None."""
    if isinstance(amount, bool) or amount is None:
        return None
    try:
        a = float(amount)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(a) or not (AMOUNT_MIN <= a < AMOUNT_MAX):
        return None
    a = round(a, 8)
    return int(a) if a == int(a) else a


def _currency(currency):
    return re.sub(r'[^A-Za-z0-9]', '', unicodedata.normalize('NFKC', str(currency or '')))[:12]


def _digits(a):
    return ('%.8f' % a).rstrip('0').rstrip('.') if isinstance(a, float) else str(a)


def _numbers(text):
    out = []
    for m in re.findall(r'\d[\d,]*(?:\.\d+)?', text):
        try:
            out.append(float(m.replace(',', '')))
        except ValueError:
            pass
    return out


def _fingerprint(door):
    seen = [door[k] for k in ('kind', 'title', 'detail', 'coworker', 'job', 'room', 'target', 'amount', 'currency')]
    return hashlib.sha256(json.dumps(seen, sort_keys=True, ensure_ascii=True).encode('utf-8')).hexdigest()[:32]


def _same_thing(door):
    return (door['coworker'].casefold(), door['kind'], door['target'].casefold(), door['amount'], door['currency'].upper())


def _make(kind, title, detail, coworker, job, room, amount, currency, target):
    """The door as the person will see it. → (door, problem sentence or '')"""
    who = _name(coworker)
    said = who or 'The coworker'
    title, n1 = clean(title, TITLE_MAX)
    detail, n2 = clean(detail, DETAIL_MAX, lines=True)
    target, n3 = clean(target, TARGET_MAX, strict=True)
    notes = n1 | n2 | n3
    problem = ''
    amt, cur = _amount(amount), _currency(currency)
    if kind == 'spend':
        if amt is None or not cur:
            problem = 'A payment needs an amount and a currency the office can read, so this one was not asked.'
        elif _numbers(title) and amt not in _numbers(title):
            # The words name one amount and the payment is another. Show the payment.
            detail = ('%s called this “%s”, which does not match the amount.\n\n%s' % (said, title, detail)).strip()
            title = 'Spend %s %s' % (_digits(amt), cur)
            notes.add('mismatch')
    elif amount is not None and amt is None:
        cur = ''
    if _OWN_WORDS.search(title):
        title = '%s wrote: “%s”' % (said, title)
        notes.add('imitates')
    rows = []
    for row in detail.split('\n'):
        if _OWN_WORDS.search(row):
            row = '%s wrote: “%s”' % (said, row)
            notes.add('imitates')
        rows.append(row)
    detail = '\n'.join(rows)
    if not title:
        title = {'spend': 'Spend %s %s' % (_digits(amt) if amt is not None else '', cur)}.get(kind, 'Asks to ' + kind)
    door = {'id': 'door_' + uuid.uuid4().hex[:12], 'kind': kind, 'title': title, 'detail': detail,
            'coworker': who, 'job': str(job or '')[:80], 'room': str(room or '')[:80],
            'amount': amt, 'currency': cur if amt is not None else '', 'target': target,
            'notes': sorted(notes), 'at': time.time()}
    door['shown'] = _fingerprint(door)
    return door, problem


# ── Asking ──────────────────────────────────────────────────────────────────
def ask(kernel, kind, title, detail='', coworker='', job='', room='', amount=None, currency='',
        target='', wait=DEFAULT_WAIT, stop=None):
    """Ask the person. Blocks until they answer, `wait` seconds pass, or
    `stop` (a threading.Event) is set. Returns a Decision.

    title   what will happen, as the person would say it: "Keep 4 changed files in Website"
    detail  the particulars they need to decide, plain text
    target  where it goes: a folder, an address, a canister, a recipient
    amount  for spend: a number, with `currency` ("USD", "ICP", "cycles")
    """
    if kind not in KINDS:
        raise ValueError('unknown door: %s' % kind)
    door, problem = _make(kind, title, detail, coworker, job, room, amount, currency, target)
    deadline = time.time() + wait
    if problem:
        return _refuse(kernel, door, problem, 'limit')
    stuck = _stopped_asking(door)
    if stuck:
        return _refuse(kernel, door, stuck, 'limit', quietly=True)

    early, forced = None, False
    while _policy[0]:
        try:
            early = _policy[0](dict(door))
        except Exception:
            early = Decision(False, 'The office could not check its limits, so it said no.', door['id'], 'limit')
        if early is not None and not isinstance(early, (Decision, Hold)):
            early = Decision(False, 'The office could not check its limits, so it said no.', door['id'], 'limit')
        if not isinstance(early, Hold):
            break
        if forced or early.until <= time.time():
            early = None
            break
        why = _hold(kernel, door, early, deadline, stop)
        if why == 'now':
            forced = True
        elif why:
            return _closed(kernel, door, why)
    if early is not None:
        if early.allowed and kind in NEVER_STANDING:
            early = None                        # money and the wheel are always asked
        else:
            return _settle(kernel, door, early.allowed, early.reason, early.by,
                           'Went ahead' if early.allowed else 'Refused')

    new_approval = kernel.office.new_approval
    if not new_approval:
        return _closed(kernel, door, 'Nobody can be asked here, so the answer is no.')

    with _lock:
        twin = next((d for d in _open.values() if d['shown'] == door['shown']), None)
        if twin is None:
            flood = _flooding(door)
            if not flood:
                _open[door['id']] = door        # holds its place among the coworker's open cards
    if twin is not None:
        if kind == 'spend':
            return _refuse(kernel, door, 'You are already being asked about exactly this payment. One yes is one payment.',
                           'limit', quietly=True)
        return _join(kernel, door, twin, deadline, stop)
    if flood:
        return _refuse(kernel, door, flood, 'limit', quietly=True)

    shown = {'detail': door['detail'], 'target': door['target'], 'amount': door['amount'],
             'currency': door['currency'], 'door': door['id'], 'room': door['room'], 'job': door['job'],
             'shown': door['shown'], 'notes': list(door['notes'])}
    frozen = json.dumps(shown, sort_keys=True)
    try:
        entry = new_approval({'tool': 'door:' + kind, 'agent': door['coworker'] or 'A coworker',
                              'summary': door['title'], 'input': shown, 'cwd': door['target'],
                              'sessionId': door['job'], 'ttl': wait})
    except Exception:
        with _lock:
            _open.pop(door['id'], None)
        return _closed(kernel, door, 'The office could not show this to you, so the answer is no.')
    door['approval'] = entry.get('id', '')
    with _lock:
        _entries[door['id']] = entry
    kernel.emit('door.asked', 'Waiting for your yes: %s' % door['title'], coworker=door['coworker'],
                job=door['job'], room=door['room'], door=door['id'], door_kind=kind, approval=door['approval'],
                target=door['target'], amount=door['amount'], currency=door['currency'], shown=door['shown'],
                notes=door['notes'], title=door['title'], detail=door['detail'][:600])
    try:
        why = _wait(entry, door, deadline, stop)
        if why:
            door['gone'] = True
            if kernel.office.drop_approval:
                kernel.office.drop_approval(door['approval'])
            return _closed(kernel, door, why)
    finally:
        with _lock:
            _open.pop(door['id'], None)
            _entries.pop(door['id'], None)
    return _answered(kernel, door, entry, frozen)


def _wait(entry, door, deadline, stop):
    """Wait for the person. → '' when there is an answer, else why there is none."""
    while entry.get('decision') is None:
        if stop is not None and stop.is_set():
            return 'The job stopped before you answered.'
        if time.time() >= deadline:
            return 'Nobody answered in time.'
        if door.get('gone'):
            return 'The ask was withdrawn before you answered.'
        entry['lastPoll'] = time.time()
        entry['event'].wait(1.0)
    return ''


def _answered(kernel, door, entry, frozen):
    """The office's record has an answer. It counts only if that record still
    says exactly what was shown."""
    same = (entry.get('id', '') == door.get('approval', '')
            and entry.get('summary') == door['title']
            and entry.get('tool') == 'door:' + door['kind']
            and _same_input(entry.get('input'), frozen))
    if not same:
        return _closed(kernel, door, 'What was asked changed after it was shown to you, so the answer does not count.')
    yes = entry.get('decision') == 'allow'
    said = clean(entry.get('reason', ''), 400)[0]
    if not yes:
        _count_no(door)
    return _settle(kernel, door, yes, said or ('You said yes.' if yes else 'You said no.'), 'person',
                   'You said yes' if yes else 'You said no')


def _same_input(now, frozen):
    try:
        return json.dumps(now, sort_keys=True) == frozen
    except (TypeError, ValueError):
        return False


def _join(kernel, door, twin, deadline, stop):
    """The same job asked the same thing again while the card is still up: one
    card, and both get its answer."""
    with _lock:
        entry = _entries.get(twin['id'])
    while entry is not None and entry.get('decision') is None:
        if stop is not None and stop.is_set():
            return _closed(kernel, door, 'The job stopped before you answered.', quietly=True)
        if time.time() >= deadline or twin.get('gone'):
            return _closed(kernel, door, 'Nobody answered in time.', quietly=True)
        entry['event'].wait(0.5)
    if entry is None or twin.get('gone'):
        return _closed(kernel, door, 'Nobody answered in time.', quietly=True)
    yes = entry.get('decision') == 'allow' and entry.get('summary') == twin['title']
    d = Decision(yes, 'You said yes.' if yes else 'You said no.', twin['id'], 'person')
    return _stamp(d, twin)


def _hold(kernel, door, hold, deadline, stop):
    """Quiet hours. → '' to look again, 'now' when the person asked to be asked
    now, else why the ask ended."""
    now = threading.Event()
    with _lock:
        _held[door['id']] = dict(door, until=hold.until, why=hold.reason, now=now)
    try:
        while time.time() < min(hold.until, deadline):
            if stop is not None and stop.is_set():
                return 'The job stopped before you were asked.'
            if now.wait(1.0):
                return 'now'
        return '' if time.time() < deadline else 'Nobody answered in time.'
    finally:
        with _lock:
            _held.pop(door['id'], None)


def _stamp(decision, door):
    decision.door = decision.door or door['id']
    decision.shown, decision.kind, decision.target = door['shown'], door['kind'], door['target']
    decision.amount, decision.currency = door['amount'], door['currency']
    return decision


def _settle(kernel, door, yes, reason, by, lead):
    kernel.emit('door.allowed' if yes else 'door.refused', '%s: %s' % (lead, door['title']),
                coworker=door['coworker'], job=door['job'], room=door['room'], door=door['id'],
                door_kind=door['kind'], by=by, reason=reason, target=door['target'], amount=door['amount'],
                currency=door['currency'], shown=door['shown'], title=door['title'])
    return _stamp(Decision(yes, reason, door['id'], by), door)


def _closed(kernel, door, why, quietly=False):
    if not quietly:
        kernel.emit('door.refused', 'Not done: %s' % door['title'], coworker=door['coworker'], job=door['job'],
                    room=door['room'], door=door['id'], door_kind=door['kind'], by='nobody', reason=why,
                    target=door['target'], amount=door['amount'], currency=door['currency'],
                    shown=door['shown'], title=door['title'])
    return _stamp(Decision(False, why, door['id'], 'nobody'), door)


def _refuse(kernel, door, why, by, quietly=False):
    """No, without a card. `quietly`: a coworker that keeps trying must not be
    able to fill the audit trail either, so the trail is told once a minute and
    the rest are counted."""
    if quietly:
        tell = (door['coworker'].casefold(), why[:60])
        with _lock:
            last, missed = _told.get(tell, (0, 0))
            if time.time() - last < 60:
                _told[tell] = (last, missed + 1)
                return _stamp(Decision(False, why, door['id'], by), door)
            _told[tell] = (time.time(), 0)
            if len(_told) > 500:
                _told.clear()
        kernel.emit('door.refused', 'Refused without asking you: %s' % door['title'], coworker=door['coworker'],
                    job=door['job'], room=door['room'], door=door['id'], door_kind=door['kind'], by=by,
                    reason=why, target=door['target'], amount=door['amount'], currency=door['currency'],
                    shown=door['shown'], title=door['title'], more_like_this=missed)
        return _stamp(Decision(False, why, door['id'], by), door)
    return _settle(kernel, door, False, why, by, 'Refused')


# ── Keeping a coworker from wearing the person down ─────────────────────────
def _flooding(door):
    """Call with _lock held. → why this ask is one too many, or ''. Counts it otherwise."""
    who, now = door['coworker'].casefold(), time.time()
    name = door['coworker'] or 'A coworker'
    if sum(1 for d in _open.values() if d['coworker'].casefold() == who) >= OPEN_MAX:
        return ('%s already has %d questions waiting for you. Answer one and it can ask the next.' % (name, OPEN_MAX))
    times = [t for t in _asked.get(who, []) if now - t < ASKS_WINDOW]
    if len(times) >= ASKS_MAX:
        mins = max(1, int((ASKS_WINDOW - (now - times[0])) / 60) + 1)
        _asked[who] = times
        return ('%s has asked %d times in a few minutes, which is more than the office passes on. '
                'It can ask again in about %d minutes.' % (name, ASKS_MAX, mins))
    _asked[who] = times + [now]
    return ''


def _count_no(door):
    now = time.time()
    with _lock:
        what = _same_thing(door)
        _noes[what] = [t for t in _noes.get(what, []) if now - t < NOES_WINDOW] + [now]
        if len(_noes) > 2000:
            for k in [k for k, v in _noes.items() if not v or now - v[-1] > NOES_WINDOW]:
                del _noes[k]


def _stopped_asking(door):
    now = time.time()
    with _lock:
        times = [t for t in _noes.get(_same_thing(door), []) if now - t < NOES_WINDOW]
    if len(times) < NOES_MAX:
        return ''
    return ('You said no to this %d times, so %s has stopped asking. '
            'You can let it ask again in the Trust app.' % (NOES_MAX, door['coworker'] or 'the coworker'))


def stopped_asking():
    """Who has stopped asking for what, after three noes. For the Trust app."""
    now, out = time.time(), []
    with _lock:
        for (who, kind, target, amount, currency), times in _noes.items():
            live = [t for t in times if now - t < NOES_WINDOW]
            if len(live) >= NOES_MAX:
                out.append({'coworker': who, 'kind': kind, 'target': target, 'amount': amount,
                            'currency': currency, 'since': live[-1], 'until': live[-1] + NOES_WINDOW})
    return out


def ask_again(coworker='', kind=''):
    """The person lets a coworker ask again. Only the trust piece's route calls this."""
    n = 0
    with _lock:
        for what in list(_noes):
            if (not coworker or what[0] == str(coworker).casefold()) and (not kind or what[1] == kind):
                del _noes[what]
                n += 1
    return n


def ask_now(door_id=''):
    """The person wants to be asked now, quiet hours or not. → how many asks that let through."""
    with _lock:
        held = [h for h in _held.values() if not door_id or h['id'] == door_id]
    for h in held:
        h['now'].set()
    return len(held)


def waiting():
    with _lock:
        return [dict(d) for d in _open.values() if d.get('approval')]


def held():
    """Asks that are waiting for quiet hours to end."""
    with _lock:
        return [{k: v for k, v in h.items() if k != 'now'} for h in _held.values()]


def mount(kernel):
    _kernel[0] = kernel
    kernel.route('GET', '/cos/doors', lambda req: {'waiting': waiting(), 'held': held(), 'kinds': list(KINDS)})
