#!/usr/bin/env python3
"""The OS kernel (cos/): routes, the event bus and doors, without a server.

What must hold:
  · a piece that will not load is named, and the rest still start
  · a route's refusal reaches the person as a sentence, never a stack trace
  · every event is kept on disk, and nothing that looks like a key is
  · a door is answered only by the person: yes lets it through, no stops it,
    silence stops it, and a policy can refuse but can never approve money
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

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
