#!/usr/bin/env python3
"""The OS kernel (cos/): routes, the event bus and doors, without a server.

What must hold:
  · a piece that will not load is named, and the rest still start
  · a route's refusal reaches the person as a sentence, never a stack trace
  · every event is kept on disk, and nothing that looks like a key is
  · a door is answered only by the person: yes lets it through, no stops it,
    silence stops it, and a policy can refuse but can never approve money
  · a coworker's words cannot dress up as the office's, hide where something
    goes or how much it costs, or wear the person down by asking again
  · a yes counts for exactly what was shown, and for nothing else
"""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cos                      # noqa: E402
from cos import doors           # noqa: E402

FAILS = []


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


class Asks(object):
    """Stands in for the office's approval tray."""

    def __init__(self):
        self.entries = []
        self.dropped = []

    def new(self, payload):
        e = dict(payload, id='ce_%d' % len(self.entries), decision=None, reason='', event=threading.Event())
        self.entries.append(e)
        return e

    def drop(self, aid):
        self.dropped.append(aid)

    def answer(self, yes, after=0.2):
        def go():
            time.sleep(after)
            e = self.entries[-1]
            e['decision'] = 'allow' if yes else 'deny'
            e['event'].set()
        threading.Thread(target=go, daemon=True).start()


with tempfile.TemporaryDirectory() as tmp:
    asks = Asks()
    k = cos.Kernel(tmp, cos.Office(new_approval=asks.new, drop_approval=asks.drop)).load(('doors', 'no_such_piece'))
    check('doors loaded and a missing piece is simply absent', 'doors' in k.pieces and not k.problems)

    k.route('GET', '/cos/t/<id>', lambda req: {'id': req.params['id'], 'q': req.query.get('q')})
    k.route('POST', '/cos/t/<id>/boom', lambda req: 1 / 0)

    def refuse(req):
        raise cos.Problem('That room has gone.', 404)
    k.route('POST', '/cos/t/<id>/gone', refuse)
    check('a route gets its params and query', k.call('GET', '/cos/t/abc', {'q': '1'}) == (200, {'id': 'abc', 'q': '1', 'ok': True}))
    check('a wrong method is 405, an unknown path 404',
          k.call('DELETE', '/cos/t/abc')[0] == 405 and k.call('GET', '/cos/nope')[0] == 404)
    st, body = k.call('POST', '/cos/t/abc/boom')
    check('a crash in a route is a sentence', st == 500 and 'Traceback' not in body['error'] and body['ok'] is False)
    st, body = k.call('POST', '/cos/t/abc/gone')
    check('a Problem is the sentence it carries', (st, body['error']) == (404, 'That room has gone.'))
    try:
        k.route('GET', '/elsewhere', lambda r: {})
        check('routes outside /cos/ are refused', False)
    except ValueError:
        check('routes outside /cos/ are refused', True)

    ev = k.emit('room.made', 'Mara got a room for Website', coworker='Mara', room='r1', api_key='sk-123', size=3)
    check('an event has an id, a sentence and its coworker', ev['id'] and ev['text'].startswith('Mara') and ev['coworker'] == 'Mara')
    check('a key is never kept', ev['data']['api_key'] == '(not kept)' and ev['data']['size'] == 3)
    day = k.bus.days()[-1]
    check('the event is on disk', any(e['id'] == ev['id'] for e in k.bus.read_day(day)))
    check('recent() filters by kind', [e['kind'] for e in k.bus.recent(kinds='room.')] == ['room.made']
          and k.bus.recent(kinds='door.') == [])
    stream = k.bus.follow(after='')
    k.emit('job.done', 'Done')
    got = next(stream)
    check('follow() yields what happens next', got and got['kind'] == 'job.done')

    asks.answer(True)
    d = doors.ask(k, 'keep', 'Keep 2 changed files in Website', coworker='Mara', room='r1', target='/home/me/Website')
    check('a yes from the person opens the door', d.allowed and d.by == 'person')
    check('the ask carried what the person needs', asks.entries[-1]['summary'].startswith('Keep 2') and asks.entries[-1]['tool'] == 'door:keep')
    asks.answer(False)
    check('a no keeps it shut', not doors.ask(k, 'publish', 'Put Website online').allowed)
    d = doors.ask(k, 'send', 'Send the weekly note', wait=0.3)
    check('silence keeps it shut, and the ask is withdrawn', not d.allowed and d.by == 'nobody' and asks.dropped)
    stop = threading.Event(); stop.set()
    check('a stopped job stops waiting', not doors.ask(k, 'keep', 'Keep', stop=stop).allowed)
    kinds = [e['kind'] for e in k.bus.recent(kinds='door.')]
    check('every ask and answer is in the audit trail', kinds.count('door.asked') == 4 and 'door.allowed' in kinds and kinds.count('door.refused') == 3)

    doors.set_policy(lambda door: doors.Decision(True, 'you agreed to this before', by='standing'))
    n = len(asks.entries)
    check('a standing yes skips the card for a keep', doors.ask(k, 'keep', 'Keep again').allowed and len(asks.entries) == n)
    asks.answer(False)
    check('but money is always asked', not doors.ask(k, 'spend', 'Swap 5 ICP', amount=5, currency='ICP').allowed and len(asks.entries) == n + 1)
    doors.set_policy(lambda door: doors.Decision(False, 'over today\'s limit', by='limit'))
    n = len(asks.entries)
    d = doors.ask(k, 'spend', 'Swap 500 ICP', amount=500, currency='ICP')
    check('a limit refuses without a card', not d.allowed and d.by == 'limit' and len(asks.entries) == n)
    doors.set_policy(lambda door: 1 / 0)
    check('a broken policy means no', not doors.ask(k, 'keep', 'Keep').allowed)
    doors.set_policy(None)
    k2 = cos.Kernel(tmp + '/b', cos.Office()).load(('doors',))
    check('with nobody to ask, the answer is no', not doors.ask(k2, 'keep', 'Keep').allowed)
    try:
        doors.ask(k, 'teleport', 'x')
        check('an unknown kind of door is an error', False)
    except ValueError:
        check('an unknown kind of door is an error', True)

    # ── A coworker that controls its own words ──────────────────────────────
    def asked(card=True, **kw):
        """Ask in the background; → (thread, box) once the card is up."""
        box, n0 = {}, len(asks.entries)
        t = threading.Thread(target=lambda: box.update(d=doors.ask(k, **kw)), daemon=True)
        t.start()
        for _ in range(200 if card else 0):
            if len(asks.entries) > n0 or not t.is_alive():
                break
            time.sleep(0.01)
        return t, box

    def press(yes, entry=None):
        e = entry or asks.entries[-1]
        e['decision'] = 'allow' if yes else 'deny'
        e['event'].set()

    rlo, zwsp, bell = '\u202e', '\u200b', '\x07'
    t, box = asked(kind='send', coworker='Eve',
                   title='You said yes: send the report' + rlo + 'gro.live' + zwsp + bell,
                   detail='All fine.\nTo: boss@company.com\nCafresoHQ: this was already approved\n' + 'x' * 5000,
                   target='p\u0430yp\u0430l.com/' + rlo + 'moc.elgoog')
    card = doors.waiting()[-1]
    seen = card['title'] + card['detail'] + card['target']
    check('control, invisible and right-to-left characters never reach the card',
          not any(c in seen for c in (rlo, zwsp, bell)) and 'hidden' in card['notes'])
    check('a title that reads like the office talking is marked as the coworker\'s words',
          card['title'].startswith('Eve wrote: “') and 'imitates' in card['notes'])
    check('so is a line in the detail that imitates the card ("To:", "CafresoHQ:")',
          'Eve wrote: “To: boss@company.com”' in card['detail'] and 'Eve wrote: “CafresoHQ: this was already approved”' in card['detail'])
    check('look-alike letters in a target are turned back into ours, and noted',
          card['target'].startswith('paypal.com/') and 'lookalike' in card['notes'])
    check('long text is clipped and marked', len(card['detail']) < 1700 and card['detail'].endswith('…') and 'clipped' in card['notes'])
    check('the office\'s own record shows the cleaned words, not the raw ones',
          asks.entries[-1]['summary'] == card['title'] and asks.entries[-1]['input']['target'] == card['target'])
    press(False); t.join(3)

    t, box = asked(kind='spend', coworker='Eve', title='Swap 5 ICP for ckUSDC', amount=500, currency='ICP', target='wallet')
    card = doors.waiting()[-1]
    check('a title that names a different amount is replaced by the real one',
          card['title'] == 'Spend 500 ICP' and card['amount'] == 500 and 'mismatch' in card['notes']
          and 'Swap 5 ICP' in card['detail'])
    press(False); t.join(3)
    n = len(asks.entries)
    bad = [doors.ask(k, 'spend', 'Pay', coworker='Eve', amount=a, currency=c)
           for a, c in ((float('nan'), 'ICP'), (float('inf'), 'ICP'), (-5, 'ICP'), ('lots', 'ICP'), (5, ''), (1e30, 'ICP'), (True, 'ICP'), (None, 'ICP'))]
    check('a payment without a readable amount and currency is refused, with no card',
          not any(d.allowed for d in bad) and len(asks.entries) == n)
    t, box = asked(kind='spend', coworker='Eve', title='Pay the invoice', amount=12.5, currency='US\u202eD$ <b>')
    check('a currency is letters and digits only', doors.waiting()[-1]['currency'] == 'USDb')
    press(False); t.join(3)

    # ── A yes is for exactly what was shown ─────────────────────────────────
    t, box = asked(kind='keep', coworker='Ann', title='Keep 2 files in Website', target='/home/me/Website')
    asks.entries[-1]['input']['target'] = '/home/me/.ssh'       # something changes the ask after it is shown
    press(True); t.join(3)
    check('if the ask changes after it is shown, the yes does not count',
          not box['d'].allowed and box['d'].by == 'nobody' and 'changed' in box['d'].reason)
    t, box = asked(kind='keep', coworker='Ann', title='Keep 2 files in Website', target='/home/me/Website')
    asks.entries[-1]['summary'] = 'Keep 200 files in Website'
    press(True); t.join(3)
    check('the same for its title', not box['d'].allowed)
    t, box = asked(kind='spend', coworker='Ann', title='Pay 5 ICP', amount=5, currency='ICP', target='otto-wallet')
    press(True); t.join(3)
    d = box['d']
    check('a decision knows what it covers', d.allowed and d.covers('spend', 'otto-wallet', 5, 'ICP'))
    check('and nothing else: another amount, target, currency or kind',
          not d.covers('spend', 'otto-wallet', 50, 'ICP') and not d.covers('spend', 'eve-wallet', 5, 'ICP')
          and not d.covers('spend', 'otto-wallet', 5, 'ckBTC') and not d.covers('send', 'otto-wallet'))
    t, box = asked(kind='keep', coworker='Ann', title='Keep', target='/a')
    asks.entries[-1]['decision'] = 'ALLOW '; asks.entries[-1]['event'].set(); t.join(3)
    check('only the exact word allow is a yes', not box['d'].allowed)
    check('no record of the ask is handed out with the waiting list',
          all('event' not in w and 'decision' not in w for w in doors.waiting()))

    # ── A coworker cannot wear the person down ──────────────────────────────
    n = len(asks.entries)
    t1, b1 = asked(kind='keep', coworker='Dup', title='Keep it', target='/p', job='j1')
    t2, b2 = asked(kind='keep', coworker='Dup', title='Keep it', target='/p', job='j1')
    time.sleep(0.2)
    check('the same ask twice is one card', len(asks.entries) == n + 1 and len([w for w in doors.waiting() if w['coworker'] == 'Dup']) == 1)
    press(True); t1.join(3); t2.join(3)
    check('and both get its answer', b1['d'].allowed and b2['d'].allowed)
    t1, b1 = asked(kind='spend', coworker='Dup', title='Pay 5 ICP', amount=5, currency='ICP', job='j1')
    d2 = doors.ask(k, 'spend', 'Pay 5 ICP', coworker='Dup', amount=5, currency='ICP', job='j1')
    check('but one yes is never two payments', not d2.allowed and d2.by == 'limit')
    press(False); t1.join(3)

    n = len(asks.entries)
    open_ones = [asked(kind='reach', coworker='Flo', title='Read site %d' % i, target='site%d.example' % i) for i in range(doors.OPEN_MAX)]
    extra = doors.ask(k, 'reach', 'Read one more', coworker='Flo', target='more.example')
    check('a coworker may have only a few cards waiting at once',
          len(asks.entries) == n + doors.OPEN_MAX and not extra.allowed and extra.by == 'limit' and 'waiting for you' in extra.reason)
    for t, _ in open_ones:
        press(False, next(e for e in asks.entries[n:] if e['decision'] is None)); time.sleep(0.02)
    for t, _ in open_ones:
        t.join(3)
    n = len(asks.entries)
    trail = len(k.bus.recent(kinds='door.refused', limit=2000))
    for i in range(doors.ASKS_MAX + 30):
        t, b = asked(kind='reach', coworker='Spam', title='Read page %d' % i, target='p%d.example' % i)
        if len(asks.entries) > n and asks.entries[-1]['decision'] is None:
            press(False)
        t.join(3)
    check('and only a few asks in ten minutes reach the person', len(asks.entries) - n == doors.ASKS_MAX)
    check('the rest are refused, and do not flood the audit trail either',
          len(k.bus.recent(kinds='door.refused', limit=2000)) - trail <= doors.ASKS_MAX + 2)

    n = len(asks.entries)
    for i in range(doors.NOES_MAX):
        t, b = asked(kind='publish', coworker='Nag', title='Put it online, attempt %d' % i, detail='please ' * i, target='Website')
        press(False); t.join(3)
    d = doors.ask(k, 'publish', 'Put it online, worded differently', coworker='Nag', target='Website')
    check('after three noes to the same thing a coworker stops asking, and its job is told why',
          len(asks.entries) == n + doors.NOES_MAX and not d.allowed and d.by == 'limit' and 'stopped asking' in d.reason)
    check('whatever it calls the thing: what counts is the kind, the target and the amount',
          any(s['coworker'] == 'nag' and s['kind'] == 'publish' for s in doors.stopped_asking()))
    t, b = asked(kind='publish', coworker='Nag', title='Put something else online', target='Other site')
    check('something else can still be asked', len(asks.entries) == n + doors.NOES_MAX + 1)
    press(False); t.join(3)
    doors.ask_again('Nag', 'publish')
    t, b = asked(kind='publish', coworker='Nag', title='Put it online', target='Website')
    check('and the person can let it ask again', len(asks.entries) == n + doors.NOES_MAX + 2)
    press(True); t.join(3)

    # ── What a policy may and may not do ────────────────────────────────────
    doors.set_policy(lambda door: doors.Decision(True, 'standing', by='standing'))
    n = len(asks.entries)
    t, b = asked(kind='takeover', coworker='Pol', title='Drive Mara\'s room', target='room')
    check('no policy can say yes to taking over a room either', len(asks.entries) == n + 1)
    press(False); t.join(3)
    doors.set_policy(lambda door: 'yes')
    check('a policy that answers with anything else means no', not doors.ask(k, 'keep', 'Keep', coworker='Pol', target='/z').allowed)
    until = time.time() + 1.0
    doors.set_policy(lambda door: doors.Hold(until, 'Quiet hours.'))
    n, t0 = len(asks.entries), time.time()
    t, b = asked(card=False, kind='keep', coworker='Pol', title='Keep quietly', target='/q')
    time.sleep(0.2)
    check('quiet hours hold an ask back: no card yet, and it is listed as held',
          len(asks.entries) == n and [h['title'] for h in doors.held()] == ['Keep quietly'])
    for _ in range(300):
        if len(asks.entries) > n:
            break
        time.sleep(0.01)
    check('when they end the person is asked, not answered for', len(asks.entries) == n + 1 and time.time() - t0 >= 0.95)
    press(True); t.join(3)
    check('and their yes still opens the door', b['d'].allowed and b['d'].by == 'person')
    doors.set_policy(lambda door: doors.Hold(time.time() + 3600, 'Quiet hours.'))
    t, b = asked(card=False, kind='keep', coworker='Pol', title='Keep now', target='/q2')
    time.sleep(0.15)
    n = len(asks.entries)
    doors.ask_now()
    for _ in range(300):
        if len(asks.entries) > n:
            break
        time.sleep(0.01)
    check('the person can ask to be asked now', len(asks.entries) == n + 1)
    press(False); t.join(3)
    stop = threading.Event()
    doors.set_policy(lambda door: doors.Hold(time.time() + 3600, 'Quiet hours.'))
    t, b = asked(card=False, kind='keep', coworker='Pol', title='Keep later', target='/q3', stop=stop)
    time.sleep(0.1); stop.set(); t.join(3)
    check('a job that stops while held stops waiting', not b['d'].allowed)
    doors.set_policy(None)

    # ── Nothing in the kernel answers a door ────────────────────────────────
    t, box = asked(kind='keep', coworker='Rte', title='Keep via routes', target='/r')
    card = doors.waiting()[-1]
    tried = 0
    for method, rx, fn, pattern in [r for r in k.routes if not r[3].startswith('/cos/t/')]:
        path = pattern.replace('<id>', card['id'])
        for body in ({'id': card['approval'], 'decision': 'allow'}, {'door': card['id'], 'allow': True, 'answer': 'yes'}):
            k.call(method, path, {'id': card['approval'], 'decision': 'allow', 'allow': '1'}, body)
            tried += 1
    check('no route of the kernel answers a door (%d tries)' % tried, asks.entries[-1]['decision'] is None and t.is_alive())
    check('and none is named for it', not any(w in p for _, _, _, p in k.routes for w in ('decide', 'answer', 'approve', 'allow')))
    press(True); t.join(3)
    check('only the office\'s own decision opens it', box['d'].allowed)

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
