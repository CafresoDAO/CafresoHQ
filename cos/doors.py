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
policy can refuse without asking (a spending limit is passed) or say the
person already agreed to exactly this (a standing yes they gave). It can never
turn a refusal into a yes for money: `spend` is always asked or refused.
"""
import threading
import time
import uuid

KINDS = ('keep', 'publish', 'send', 'spend', 'install', 'reach', 'share', 'takeover')
DEFAULT_WAIT = 24 * 3600

_policy = [None]
_lock = threading.Lock()
_open = {}          # door id -> record, while waiting
_kernel = [None]


class Decision(object):
    def __init__(self, allowed, reason='', door='', by='person'):
        self.allowed = bool(allowed)
        self.reason = reason
        self.door = door
        self.by = by            # 'person' | 'limit' | 'standing' | 'nobody'

    def __bool__(self):
        return self.allowed
    __nonzero__ = __bool__

    def as_dict(self):
        return {'allowed': self.allowed, 'reason': self.reason, 'door': self.door, 'by': self.by}


def set_policy(fn):
    """fn(door) -> None to ask the person, or a Decision. Trust piece only."""
    _policy[0] = fn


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
    door = {'id': 'door_' + uuid.uuid4().hex[:12], 'kind': kind, 'title': str(title)[:200],
            'detail': str(detail)[:4000], 'coworker': coworker, 'job': job, 'room': room,
            'amount': amount, 'currency': currency, 'target': str(target)[:400], 'at': time.time()}
    early = None
    if _policy[0]:
        try:
            early = _policy[0](dict(door))
        except Exception:
            early = Decision(False, 'The office could not check its limits, so it said no.', door['id'], 'limit')
    if early is not None:
        if early.allowed and kind == 'spend':
            early = None                        # money is always asked
        else:
            early.door = door['id']
            kernel.emit('door.allowed' if early.allowed else 'door.refused',
                        '%s: %s' % ('Went ahead' if early.allowed else 'Refused', door['title']),
                        coworker=coworker, job=job, room=room, door=door['id'], door_kind=kind,
                        by=early.by, reason=early.reason, target=door['target'], amount=amount, currency=currency)
            return early
    new_approval = kernel.office.new_approval
    if not new_approval:
        return _closed(kernel, door, 'Nobody can be asked here, so the answer is no.')
    entry = new_approval({'tool': 'door:' + kind, 'agent': coworker or 'A coworker', 'summary': door['title'],
                          'input': {'detail': door['detail'], 'target': door['target'], 'amount': amount,
                                    'currency': currency, 'door': door['id'], 'room': room, 'job': job},
                          'cwd': door['target'], 'sessionId': job, 'ttl': wait})
    door['approval'] = entry.get('id', '')
    with _lock:
        _open[door['id']] = door
    kernel.emit('door.asked', 'Waiting for your yes: %s' % door['title'], coworker=coworker, job=job, room=room,
                door=door['id'], door_kind=kind, approval=door['approval'], target=door['target'],
                amount=amount, currency=currency)
    deadline = time.time() + wait
    try:
        while entry.get('decision') is None:
            if stop is not None and stop.is_set():
                if kernel.office.drop_approval:
                    kernel.office.drop_approval(door['approval'])
                return _closed(kernel, door, 'The job stopped before you answered.')
            if time.time() >= deadline:
                if kernel.office.drop_approval:
                    kernel.office.drop_approval(door['approval'])
                return _closed(kernel, door, 'Nobody answered in time.')
            entry['lastPoll'] = time.time()
            entry['event'].wait(1.0)
    finally:
        with _lock:
            _open.pop(door['id'], None)
    yes = entry.get('decision') == 'allow'
    d = Decision(yes, entry.get('reason', '') or ('You said yes.' if yes else 'You said no.'), door['id'], 'person')
    kernel.emit('door.allowed' if yes else 'door.refused', '%s: %s' % ('You said yes' if yes else 'You said no', door['title']),
                coworker=coworker, job=job, room=room, door=door['id'], door_kind=kind, by='person',
                target=door['target'], amount=amount, currency=currency)
    return d


def _closed(kernel, door, why):
    kernel.emit('door.refused', 'Not done: %s' % door['title'], coworker=door['coworker'], job=door['job'],
                room=door['room'], door=door['id'], door_kind=door['kind'], by='nobody', reason=why)
    return Decision(False, why, door['id'], 'nobody')


def waiting():
    with _lock:
        return [dict(d) for d in _open.values()]


def mount(kernel):
    _kernel[0] = kernel
    kernel.route('GET', '/cos/doors', lambda req: {'waiting': waiting(), 'kinds': list(KINDS)})
