"""Trust: ask me first, limits, a logbook, and honest words about protection.

This piece is what lets a careful person leave coworkers running:

  · the policy behind the doors: standing permissions the person gave in
    words, quiet hours, and the spending limits (cos/trust_rules.py)
  · limits and a ledger in dollars, by the person's own day (cos/trust_ledger.py)
  · the logbook: the event bus's files, sealed so tampering shows, with search
    and a file to hand to someone else (cos/trust_logbook.py)
  · protection: what this machine really gives, proved by trying to break out
    (cos/trust_checks.py)
  · stop everything, in one press

For other pieces (docs/os/CONTRACTS.md):

    trust.limits(kernel, coworker='') -> {'day': money, 'job': money, 'spent_today': money}
    trust.charge(kernel, coworker, job, amount, currency, what) -> bool
    trust.can(kernel, coworker, what) -> bool

`charge` also takes rate= (what one unit of `currency` is worth in dollars).
Without one, anything that is not dollars is refused.
"""
import json
import os
import re
import threading
import time

import cos
from . import doors as _doors
from . import trust_checks as _checks
from . import trust_ledger as _ledger
from . import trust_logbook as _logbook
from . import trust_rules as _rules

_states = {}        # id(kernel) -> State
CHECK_EVERY = 6 * 3600
QUIET_DEFAULT = {'on': False, 'from': '22:00', 'to': '07:00'}


class State(object):
    def __init__(self, kernel):
        self.kernel = kernel
        self.dir = kernel.folder('trust')
        try:
            os.chmod(str(self.dir), 0o700)
        except OSError:
            pass
        self.lock = threading.RLock()
        self.path = os.path.join(str(self.dir), 'settings.json')
        self.settings = {'zone': '', 'day': _ledger.DEFAULTS['day'], 'job': _ledger.DEFAULTS['job'],
                         'coworkers': {}, 'quiet': dict(QUIET_DEFAULT), 'stopped': None}
        try:
            with open(self.path, encoding='utf-8') as f:
                got = json.load(f)
            if isinstance(got, dict):
                self.settings.update({k: v for k, v in got.items() if k in self.settings})
        except (OSError, ValueError):
            pass
        self.ledger = _ledger.Ledger(self.dir, lambda: self.settings)
        self.rules = _rules.Rules(self.dir)
        self.logbook = _logbook.Logbook(kernel.bus, self.dir)
        self.report = self._last_report()
        self.checking = threading.Lock()
        self.told = {}          # (what, who, day) -> True: say a limit was reached once, not every time
        self.closing = threading.Event()

    def save(self):
        with self.lock:
            tmp = self.path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.settings, f)
            os.replace(tmp, self.path)

    def _last_report(self):
        try:
            with open(os.path.join(str(self.dir), 'last-check.json'), encoding='utf-8') as f:
                got = json.load(f)
            if isinstance(got, dict) and isinstance(got.get('checks'), list):
                got['stale'] = True         # from before this start: shown until the new one is in
                return got
        except (OSError, ValueError):
            pass
        return {'at': 0, 'checks': [], 'protection': {}, 'stale': True}

    @property
    def zone(self):
        return self.settings.get('zone') or ''

    @property
    def stopped(self):
        return self.settings.get('stopped')


def _state(kernel):
    s = _states.get(id(kernel))
    if s is None:
        raise cos.Problem('This part of the office is not running.', 503)
    return s


def _dollars(n):
    return ('$%.2f' % n) if n >= 0.995 or n == 0 else ('$%.4f' % n).rstrip('0')


# ── What other pieces call ───────────────────────────────────────────────────
def limits(kernel, coworker=''):
    """{'day': money, 'job': money, 'spent_today': money} and a little more."""
    s = _states.get(id(kernel))
    if s is None:
        return {'day': _ledger.money(0), 'job': _ledger.money(0), 'spent_today': _ledger.money(0)}
    return s.ledger.limits(coworker)


def charge(kernel, coworker, job, amount, currency, what, rate=None):
    """Count a cost against the limits. False when a limit stops it, when the
    currency has no rate, or when everything is stopped. Call it before the
    money is spent, and do not spend when it says False."""
    s = _states.get(id(kernel))
    if s is None:
        return False
    ok, row = s.ledger.charge(coworker, job, amount, currency, what, rate=rate, frozen=bool(s.stopped))
    try:
        _after_charge(s, ok, row)
    except Exception:
        pass
    return ok


def can(kernel, coworker, what):
    """Has the person given this coworker a standing yes for this? `what` is a
    kind of door and its target: 'keep:~/Projects/Website' (or a (kind, target)
    pair). Never true for money or for taking over a room."""
    s = _states.get(id(kernel))
    if s is None or s.stopped:
        return False
    if isinstance(what, (tuple, list)) and len(what) == 2:
        kind, target = what
    else:
        kind, _, target = str(what or '').partition(':')
    kind = kind.strip().lower()
    if kind not in _doors.KINDS or kind in _doors.NEVER_STANDING:
        return False
    return s.rules.match(coworker, kind, target.strip()) is not None


def _after_charge(s, ok, row):
    k, who, day = s.kernel, row.get('coworker') or '', row.get('day')
    name = who or 'A coworker'
    if not ok:
        why = row.get('why')
        seen = (why, who.casefold() if why != 'day' else '', row.get('job') if why == 'job' else '', day)
        if seen in s.told:
            return
        s.told[seen] = True
        if len(s.told) > 2000:
            s.told.clear()
        cost = _dollars(row['usd']) if row.get('usd') is not None else 'a charge'
        text = {
            'day': 'Today\'s limit of %s is reached, so %s was not allowed to spend %s more.' % (_dollars(row.get('limit') or 0), name, cost),
            'coworker': '%s reached its own limit of %s for today, so %s more was not allowed.' % (name, _dollars(row.get('limit') or 0), cost),
            'job': '%s reached the limit of %s for one job, so %s more was not allowed.' % (name, _dollars(row.get('limit') or 0), cost),
            'rate': '%s tried to spend %s, and the office was not told what that is worth in dollars, so it said no.' % (name, row.get('currency') or 'another currency'),
            'amount': '%s sent a cost the office could not read, so it was not counted or allowed.' % name,
            'stopped': 'Everything is stopped, so %s was not allowed to spend %s.' % (name, cost),
            'disk': 'The office could not write a cost down, so it was not allowed.',
        }.get(why, 'A cost was not allowed.')
        if why in ('day', 'coworker', 'job'):
            k.emit('budget.reached', text, coworker=who, job=row.get('job') or '', scope=why, limit=row.get('limit'),
                   what=row.get('what'))
        k.emit('trust.limit_reached', text, coworker=who, job=row.get('job') or '', scope=why, what=row.get('what'),
               notify=True, app='trust', tone='bad')
        return
    lim = s.ledger.limits('')
    if not lim['office_day_unlimited'] and lim['office_day']['amount'] > 0:
        part = row['spent_today'] / lim['office_day']['amount']
        if part >= 0.8 and ('warned', '', '', day) not in s.told:
            s.told[('warned', '', '', day)] = True
            k.emit('budget.warned', 'Coworkers have spent %s of today\'s %s.' % (_dollars(row['spent_today']), _dollars(lim['office_day']['amount'])),
                   scope='day', spent=row['spent_today'], limit=lim['office_day']['amount'], notify=True, app='trust')


# ── The policy behind the doors ──────────────────────────────────────────────
def _policy_for(s):
    def policy(door):
        kind, who = door['kind'], door.get('coworker') or ''
        if s.stopped:
            return _doors.Decision(False, 'Everything is stopped. Nothing leaves a room until you let work start again in the Trust app.', by='limit')
        if kind == 'spend':
            cur = str(door.get('currency') or '').upper()
            if cur == 'USD':
                ok, scope, limit = s.ledger.would_pass(who, door.get('job') or '', door.get('amount'), 'USD')
                if not ok and scope in ('day', 'coworker', 'job'):
                    why = {'day': 'That would pass today\'s limit of %s.', 'coworker': 'That would pass this coworker\'s limit of %s for today.',
                           'job': 'That would pass the limit of %s for one job.'}[scope] % _dollars(limit)
                    seen = ('door', who.casefold(), scope, _ledger.day_of(time.time(), s.zone))
                    if seen not in s.told:
                        s.told[seen] = True
                        s.kernel.emit('trust.limit_reached', '%s asked to spend %s. %s It was refused without asking you.' % (
                            who or 'A coworker', _dollars(float(door['amount'])), why), coworker=who, job=door.get('job') or '',
                            scope=scope, notify=True, app='trust', tone='bad')
                    return _doors.Decision(False, why, by='limit')
        elif kind != 'takeover':
            rule = s.rules.match(who, kind, door.get('target') or '', use=True)
            if rule:
                return _doors.Decision(True, 'You said so: ' + rule['words'], by='standing')
        if kind != 'takeover':
            until = _rules.quiet_until(s.settings.get('quiet'), zone=s.zone)
            if until:
                return _doors.Hold(until, 'Quiet hours. You will be asked at %s.' % _rules.clock_words(s.settings['quiet']['to']))
        return None
    return policy


# ── Routes ───────────────────────────────────────────────────────────────────
def _known_coworkers(s):
    names = []
    try:
        st, body = s.kernel.call('GET', '/cos/work')
        names = [c.get('name') for c in (body.get('coworkers') or []) if c.get('name')] if st == 200 else []
    except Exception:
        pass
    who, _ = s.logbook.facets()
    for n in who:
        if n not in names:
            names.append(n)
    return names[:40]


def _quiet_view(s):
    q = dict(QUIET_DEFAULT, **(s.settings.get('quiet') or {}))
    until = _rules.quiet_until(q, zone=s.zone)
    try:
        words = 'Between %s and %s nobody asks you anything. A coworker that needs your yes waits until %s.' % (
            _rules.clock_words(q['from']), _rules.clock_words(q['to']), _rules.clock_words(q['to']))
    except ValueError:
        words = ''
    return {'on': bool(q.get('on')), 'from': q['from'], 'to': q['to'], 'now': bool(until), 'until': until, 'words': words,
            'held': [{'id': h['id'], 'kind': h['kind'], 'title': h['title'], 'coworker': h['coworker'], 'until': h['until']}
                     for h in _doors.held()]}


def _limits_view(s):
    out = s.ledger.limits('')
    own = []
    spend = s.ledger.spending()
    spent = {r['coworker'].casefold(): r['spent'] for r in spend['by']}
    names = {r['coworker'].casefold(): r['coworker'] for r in spend['by']}
    for key, v in sorted((s.settings.get('coworkers') or {}).items()):
        names.setdefault(key, v.get('name') or key)
    for key in sorted(names):
        v = (s.settings.get('coworkers') or {}).get(key) or {}
        own.append({'coworker': names[key], 'day': _ledger.money(v['day']) if v.get('day') is not None else None,
                    'job': _ledger.money(v['job']) if v.get('job') is not None else None,
                    'spent_today': spent.get(key, _ledger.money(0))})
    out['coworkers'] = own
    out['recent'] = [{'at': r['at'], 'coworker': r['coworker'], 'what': r['what'], 'ok': r['ok'], 'why': r.get('why', ''),
                      'cost': _ledger.money(r.get('usd') or 0), 'paid': _ledger.money(r.get('amount') or 0, r.get('currency') or 'USD')}
                     for r in spend['rows'][:30]]
    out['computer_is_utc'] = _ledger.computer_is_utc()
    out['zone_set'] = bool(s.zone)
    return out


def _standing_view(s):
    rows = []
    for r in sorted(s.rules.all(), key=lambda r: -r['made']):
        rows.append({'id': r['id'], 'coworker': r['coworker'], 'kind': r['kind'], 'target': r['target'], 'until': r['until'],
                     'made': r['made'], 'words': r['words'], 'used': r.get('used', 0), 'last_used': r.get('last_used', 0)})
    return rows


def _suggestions(s):
    """Things the person has said yes to more than once, offered as a standing yes."""
    seen = {}
    evs, _ = s.logbook.search(kind='door.allowed', since=int((time.time() - 14 * 86400) * 1000), limit=400)
    for e in evs:
        d = e.get('data') or {}
        kind, target, who = d.get('door_kind'), d.get('target') or '', e.get('coworker') or ''
        if d.get('by') != 'person' or kind in _doors.NEVER_STANDING or kind not in _rules._SAY or not target or not who:
            continue
        key = (who.casefold(), kind, target.casefold())
        row = seen.setdefault(key, {'coworker': who, 'kind': kind, 'target': target, 'times': 0})
        row['times'] += 1
    out = []
    for row in seen.values():
        if row['times'] >= 2 and not s.rules.match(row['coworker'], row['kind'], row['target']):
            row['words'] = _rules.say(row['coworker'], row['kind'], row['target'])
            out.append(row)
    return sorted(out, key=lambda r: -r['times'])[:5]


def _stopped_view(s):
    names = {k: label for k, label, _ in _rules.DOORS}
    out = []
    for row in _doors.stopped_asking():
        out.append({'coworker': row['coworker'], 'kind': row['kind'], 'target': row['target'], 'until': row['until'],
                    'words': '%s stopped asking (%s%s) after three noes.' % (
                        row['coworker'].capitalize() or 'A coworker', names.get(row['kind'], row['kind']).lower(),
                        ': ' + row['target'] if row['target'] else '')})
    return out


def _about(req, kernel):
    s = _state(kernel)
    report = s.report
    return {
        'safe': _checks.verdict(report, stopped=bool(s.stopped)) if report.get('checks') else
                {'tone': 'warn', 'line': 'Checking this computer now.', 'backs': []},
        'limits': _limits_view(s),
        'standing': _standing_view(s),
        'suggest': _suggestions(s),
        'quiet': _quiet_view(s),
        'doors': [{'kind': k, 'name': n, 'what': w, 'always_asked': k in _doors.NEVER_STANDING} for k, n, w in _rules.DOORS],
        'stopped_asking': _stopped_view(s),
        'protection': report.get('protection') or {},
        'checks': report.get('checks') or [],
        'checked': report.get('at') or 0,
        'checking': s.checking.locked(),
        'stopped': s.stopped,
        'logbook': {'entries': s.logbook.count, 'seal': _logbook.seal_words(s.logbook.head)},
    }


def _run_checks(s, why=''):
    if not s.checking.acquire(False):
        return
    try:
        report = _checks.run(s.kernel, s.logbook)
        s.report = report
        try:
            with open(os.path.join(str(s.dir), 'last-check.json'), 'w', encoding='utf-8') as f:
                json.dump(report, f)
        except OSError:
            pass
        v = _checks.verdict(report, stopped=bool(s.stopped))
        red = [c['title'] for c in report['checks'] if c['ok'] is False]
        s.kernel.emit('trust.checked', 'Checked this computer\'s protection. ' + v['line'], tone=v['tone'],
                      passed=sum(1 for c in report['checks'] if c['ok']), failed=len(red),
                      untried=sum(1 for c in report['checks'] if c['ok'] is None), failed_checks=red[:8],
                      notify=bool(red) and why != 'start', app='trust')
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        s.checking.release()


def _check_loop(s):
    for _ in range(120):                    # the office mounts its pieces before it opens its port
        if s.closing.is_set() or _checks.listening(s.kernel):
            break
        time.sleep(0.5)
    _run_checks(s, 'start')
    while not s.closing.wait(CHECK_EVERY):
        _run_checks(s, 'again')


def _check_now(req, kernel):
    s = _state(kernel)
    if s.checking.locked():
        return {'checking': True}
    threading.Thread(target=_run_checks, args=(s, 'asked'), name='trust-check', daemon=True).start()
    return {'checking': True}


def _set_limits(req, kernel):
    s, b = _state(kernel), req.body
    changed = []
    with s.lock:
        if 'zone' in b:
            zone = str(b.get('zone') or '').strip()
            try:
                _ledger.zone_of(zone)
            except ValueError:
                raise cos.Problem('The office does not know that time zone. Use a name like Europe/Rome, or UTC+2.')
            s.settings['zone'] = zone
            changed.append('The day now ends at midnight, %s.' % _ledger.zone_label(zone))
        who = _doors._name(b.get('coworker') or '')
        for field, label in (('day', 'a day'), ('job', 'one job')):
            if field not in b:
                continue
            try:
                value = _ledger._limit(b[field])
            except (TypeError, ValueError):
                raise cos.Problem('A limit is a number of dollars, zero or more.')
            if who:
                own = s.settings['coworkers'].setdefault(who.casefold(), {'name': who})
                own[field] = value
                if own.get('day') is None and own.get('job') is None:
                    del s.settings['coworkers'][who.casefold()]
                changed.append('%s may now spend %s in %s.' % (who, _dollars(value), label) if value is not None
                               else '%s no longer has a limit of its own for %s.' % (who, label))
            else:
                s.settings[field] = value
                changed.append('Coworkers may now spend %s in %s.' % (_dollars(value), label) if value is not None
                               else 'There is no longer a limit for %s.' % label)
        s.save()
        s.told.clear()
    for text in changed:
        kernel.emit('trust.rule_changed', text, what='limits')
    return {'limits': _limits_view(s)}


def _understand(req, kernel):
    s = _state(kernel)
    return {'reading': _rules.understand(req.body.get('words') or '', s.zone, _known_coworkers(s))}


def _add_standing(req, kernel):
    s, b = _state(kernel), req.body
    if b.get('words'):
        got = _rules.understand(b['words'], s.zone, _known_coworkers(s))
        if not got['ok']:
            raise cos.Problem(got['why'])
        who, kind, target, until = got['coworker'], got['kind'], got['target'], got['until']
    else:
        who, kind, target = b.get('coworker') or '', str(b.get('kind') or ''), b.get('target') or ''
        try:
            days = max(1, min(_rules.DAYS_MAX, int(b.get('days') or _rules.DAYS_DEFAULT)))
        except (TypeError, ValueError):
            days = _rules.DAYS_DEFAULT
        until = time.time() + days * 86400
    try:
        rule = s.rules.add(who, kind, target, until, s.zone)
    except ValueError as e:
        raise cos.Problem(str(e))
    kernel.emit('trust.rule_changed', 'You gave a standing permission: ' + rule['words'], coworker=rule['coworker'],
                what='standing', rule=rule['id'], door_kind=rule['kind'], target=rule['target'], until=rule['until'])
    return {'rule': rule, 'standing': _standing_view(s)}


def _drop_standing(req, kernel):
    s = _state(kernel)
    rule = s.rules.remove(req.params['id'])
    if not rule:
        raise cos.Problem('That permission is already gone.', 404)
    kernel.emit('trust.rule_changed', 'You took a standing permission back: ' + rule['words'], coworker=rule['coworker'],
                what='standing', rule=rule['id'], door_kind=rule['kind'], target=rule['target'])
    return {'standing': _standing_view(s)}


def _set_quiet(req, kernel):
    s, b = _state(kernel), req.body
    q = dict(QUIET_DEFAULT, **(s.settings.get('quiet') or {}))
    try:
        for f in ('from', 'to'):
            if f in b:
                _rules._minutes(b[f])
                q[f] = '%02d:%02d' % divmod(_rules._minutes(b[f]), 60)
    except ValueError:
        raise cos.Problem('Give the times like 22:00 and 07:00.')
    if 'on' in b:
        q['on'] = bool(b['on'])
    if q['on'] and q['from'] == q['to']:
        raise cos.Problem('Quiet hours need a start and an end that differ.')
    with s.lock:
        s.settings['quiet'] = q
        s.save()
    view = _quiet_view(s)
    kernel.emit('trust.rule_changed', ('Quiet hours are on. ' + view['words']) if q['on'] else 'Quiet hours are off.', what='quiet')
    if not q['on']:
        _doors.ask_now()
    return {'quiet': view}


def _ask_now(req, kernel):
    return {'asked': _doors.ask_now(str(req.body.get('door') or ''))}


def _ask_again(req, kernel):
    who, kind = str(req.body.get('coworker') or ''), str(req.body.get('kind') or '')
    n = _doors.ask_again(who, kind)
    if n:
        kernel.emit('trust.rule_changed', 'You let %s ask again.' % (who.capitalize() or 'coworkers'), coworker='', what='asking')
    return {'stopped_asking': _stopped_view(_state(kernel))}


def _spending(req, kernel):
    return _state(kernel).ledger.spending(str(req.query.get('day') or ''))


def _ms(value, end=False):
    """'2026-12-24' or milliseconds → milliseconds."""
    v = str(value or '').strip()
    if not v:
        return 0
    if v.isdigit():
        return int(v)
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})$', v)
    if not m:
        return 0
    try:
        t = time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)), 23 if end else 0, 59 if end else 0, 59 if end else 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return 0
    return int(t * 1000) + (999 if end else 0)


GROUPS = [
    ('asked', 'Asked you', 'door.'),
    ('work', 'Work', 'job.'),
    ('rooms', 'Rooms', 'room.,watch.'),
    ('money', 'Money', 'budget.,wallet.,trust.limit_reached'),
    ('rules', 'Your rules', 'trust.rule_changed,trust.stopped,trust.started,trust.checked'),
    ('online', 'Online', 'app.,wallet.'),
    ('office', 'The office', 'brain.,machine.,kit.'),
]


def _filters(req):
    q = req.query
    group = str(q.get('kind') or '')
    kinds = dict((g, k) for g, _, k in GROUPS).get(group, group if re.match(r'^[a-z_.,]+$', group) else '')
    return {'who': str(q.get('who') or '')[:60], 'kind': kinds, 'room': str(q.get('room') or '')[:80],
            'job': str(q.get('job') or '')[:80], 'since': _ms(q.get('from')), 'until': _ms(q.get('to'), end=True),
            'q': str(q.get('q') or '')[:120]}


def _entry(e):
    d = e.get('data') or {}
    kind = e.get('kind') or ''
    tone = ('asks' if kind == 'door.asked' else 'stopped' if kind in ('door.refused', 'job.failed', 'job.stopped', 'trust.limit_reached', 'budget.reached', 'wallet.refused', 'trust.stopped')
            else 'working' if kind in ('door.allowed', 'job.done', 'room.kept') else 'chain' if kind.startswith(('app.', 'wallet.')) else '')
    out = {'id': e.get('id'), 'at': e.get('at'), 'kind': kind, 'text': e.get('text') or '', 'coworker': e.get('coworker') or '',
           'room': e.get('room') or '', 'job': e.get('job') or '', 'tone': tone}
    more = []
    if d.get('by') == 'standing':
        more.append('Under a standing permission.')
    elif d.get('by') == 'limit':
        more.append('The office said no without asking you.')
    if d.get('reason') and d.get('reason') not in ('You said yes.', 'You said no.'):
        more.append(str(d['reason']))
    if d.get('target'):
        more.append('Where: ' + str(d['target']))
    if d.get('amount') is not None and d.get('currency'):
        more.append('Amount: %s %s' % (d['amount'], d['currency']))
    out['more'] = more
    return out


def _logbook_route(req, kernel):
    s = _state(kernel)
    f = _filters(req)
    try:
        limit = int(req.query.get('limit') or 80)
    except ValueError:
        limit = 80
    evs, more = s.logbook.search(before=str(req.query.get('before') or ''), limit=min(limit, 300), **f)
    who, rooms = s.logbook.facets()
    rp = kernel.piece('rooms')
    for r in rooms[:40]:
        if rp is not None and hasattr(rp, 'get'):
            try:
                got = rp.get(kernel, r['id'])
                if got and got.get('name'):
                    r['name'] = str(got['name'])[:60]
            except Exception:
                pass
        if not r['name']:
            r['name'] = '%s room from %s' % ((r['coworker'] + '\'s') if r['coworker'] else 'A', time.strftime('%d %b', time.localtime(r['at'] / 1000.0)).lstrip('0'))
    return {'entries': [_entry(e) for e in evs], 'more': more,
            'who': who, 'rooms': [{'id': r['id'], 'name': r['name']} for r in rooms[:40]],
            'groups': [{'id': g, 'name': n} for g, n, _ in GROUPS],
            'seal': _logbook.seal_words(s.logbook.head), 'count': s.logbook.count}


def _verify(req, kernel):
    v = _state(kernel).logbook.verify(seal=str(req.query.get('seal') or ''))
    v.pop('seal_full', None)
    return v


def _export(req, kernel):
    s = _state(kernel)
    f = _filters(req)
    fmt = 'json' if req.query.get('format') == 'json' else 'html'
    evs, _ = s.logbook.search(limit=1000, **f)
    said = {'who': f['who'], 'kind': str(req.query.get('kind') or ''), 'from': str(req.query.get('from') or ''),
            'to': str(req.query.get('to') or ''), 'words': f['q']}
    name, ctype, text = s.logbook.export(evs, fmt, said)
    return {'name': name, 'type': ctype, 'text': text, 'entries': len(evs)}


# ── Stop everything ──────────────────────────────────────────────────────────
def stop_everything(kernel):
    """Stop every job, pause every room, freeze wallets where that exists.
    → what was stopped."""
    s = _state(kernel)
    with s.lock:
        s.settings['stopped'] = {'at': time.time(), 'jobs': 0, 'rooms': 0, 'wallets': None, 'notes': []}
        s.save()                    # from here on: no door opens, no cost is allowed
    jobs = rooms = 0
    notes, wallets = [], None
    if kernel.piece('runtime') is not None:
        st, body = kernel.call('POST', '/cos/work/stop-everything')
        if st == 200:
            got = body.get('stopped')
            jobs = len(got) if isinstance(got, list) else int(got or body.get('jobs') or 0) if not isinstance(got, bool) else 0
        else:
            notes.append('The work list could not stop its jobs, so the office stopped them directly.')
    bench = kernel.office.bench
    if bench is not None:
        try:
            for rid in list(bench.running()):
                if bench.cancel(rid):
                    jobs += 1
        except Exception:
            notes.append('Some jobs could not be reached to stop them.')
    rp = kernel.piece('rooms')
    if rp is not None and hasattr(rp, 'all') and hasattr(rp, 'pause'):
        try:
            for room in rp.all(kernel):
                if room.get('state') in ('working', 'ready'):
                    try:
                        rp.pause(kernel, room['id'])
                        rooms += 1
                    except Exception:
                        notes.append('A room could not be paused.')
        except Exception:
            notes.append('The rooms could not be listed.')
    chain = kernel.piece('chain')
    if chain is not None:
        freeze = getattr(chain, 'freeze', None)
        if freeze:
            try:
                got = freeze(kernel)
                wallets = len(got) if isinstance(got, (list, tuple)) else int(got) if isinstance(got, int) and not isinstance(got, bool) else None
                if wallets is None:
                    notes.append('Wallets were told to freeze.')
            except Exception:
                notes.append('Wallets could not be frozen from here. Their own limits on the Internet Computer still hold.')
        else:
            notes.append('Wallets cannot be frozen from here yet. Their own limits on the Internet Computer still hold, and no payment is asked while everything is stopped.')
    held = _doors.ask_now()         # asks waiting for morning meet the stop and are refused
    with s.lock:
        s.settings['stopped'] = {'at': time.time(), 'jobs': jobs, 'rooms': rooms, 'wallets': wallets, 'notes': notes, 'asks': held}
        s.save()
    said = 'You stopped everything: %d %s stopped, %d %s paused.' % (jobs, 'job' if jobs == 1 else 'jobs', rooms, 'room' if rooms == 1 else 'rooms')
    kernel.emit('trust.stopped', said, jobs=jobs, rooms=rooms, wallets=wallets, notify=True, app='trust', tone='bad')
    return dict(s.settings['stopped'])


def _stop_route(req, kernel):
    return {'stopped': stop_everything(kernel)}


def _resume(req, kernel):
    s = _state(kernel)
    with s.lock:
        was = s.settings.get('stopped')
        s.settings['stopped'] = None
        s.save()
    woke = 0
    rp = kernel.piece('rooms')
    if was and rp is not None and hasattr(rp, 'resume') and req.body.get('rooms', True):
        try:
            for room in rp.all(kernel):
                if room.get('state') == 'paused' or room.get('paused'):
                    try:
                        rp.resume(kernel, room['id'])
                        woke += 1
                    except Exception:
                        pass
        except Exception:
            pass
    if was:
        kernel.emit('trust.started', 'You let work start again. Stopped jobs stay stopped until you start them.', rooms=woke)
    return {'stopped': None, 'rooms': woke}


def _practice(req, kernel):
    """A card to try: nothing happens whichever way it is answered."""
    s = _state(kernel)
    if any(d.get('coworker') == 'Practice' for d in _doors.waiting()):
        return {'asked': True}

    def go():
        _doors.ask(kernel, 'send', 'Send nothing at all (this is a practice card)',
                   detail='This is what it looks like when a coworker needs your yes. Press either button: nothing is sent, '
                          'and your answer shows up in the logbook.',
                   coworker='Practice', target='nowhere', wait=600, stop=s.closing)
    threading.Thread(target=go, name='trust-practice', daemon=True).start()
    return {'asked': True}


def mount(kernel):
    s = State(kernel)
    _states[id(kernel)] = s
    kernel.bus.on(s.logbook.on_event)
    _doors.set_policy(_policy_for(s))
    bind = lambda fn: (lambda req: fn(req, kernel))     # noqa: E731
    kernel.route('GET', '/cos/trust', bind(_about))
    kernel.route('POST', '/cos/trust/check', bind(_check_now))
    kernel.route('POST', '/cos/trust/limits', bind(_set_limits))
    kernel.route('GET', '/cos/trust/spending', bind(_spending))
    kernel.route('POST', '/cos/trust/standing/understand', bind(_understand))
    kernel.route('POST', '/cos/trust/standing', bind(_add_standing))
    kernel.route('DELETE', '/cos/trust/standing/<id>', bind(_drop_standing))
    kernel.route('POST', '/cos/trust/quiet', bind(_set_quiet))
    kernel.route('POST', '/cos/trust/ask-now', bind(_ask_now))
    kernel.route('POST', '/cos/trust/ask-again', bind(_ask_again))
    kernel.route('GET', '/cos/trust/logbook', bind(_logbook_route))
    kernel.route('GET', '/cos/trust/logbook/verify', bind(_verify))
    kernel.route('GET', '/cos/trust/logbook/export', bind(_export))
    kernel.route('POST', '/cos/trust/stop-everything', bind(_stop_route))
    kernel.route('POST', '/cos/trust/resume', bind(_resume))
    kernel.route('POST', '/cos/trust/practice', bind(_practice))
    if kernel.office.port is not None:      # a real office: prove the protection now, and again later
        threading.Thread(target=_check_loop, args=(s,), name='trust-check', daemon=True).start()


def shutdown(kernel):
    s = _states.pop(id(kernel), None)
    if s is not None:
        s.closing.set()
        if _doors._policy[0] is not None:
            _doors.set_policy(None)
