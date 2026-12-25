#!/usr/bin/env python3
"""The trust piece (cos/trust*.py), on a real kernel with real files.

What must hold:
  · a standing permission covers one coworker, one kind of door and one target
    until its end date, and never money or taking over a room
  · quiet hours make an ask wait; they never answer it
  · limits are in dollars by the person's own day, survive a restart, refuse a
    currency nobody priced, and cannot be passed by two charges at once, from
    two threads or from two offices on the same folder
  · the logbook shows any line that was changed, removed or slipped in, can be
    searched, and exports as a file whose hashes can be checked by anyone
  · stop everything stops jobs, pauses rooms, and shuts every door until the
    person lets work start again
"""
import datetime
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                                          # noqa: E402
from cos import doors, trust, trust_checks, trust_ledger, trust_logbook, trust_rules      # noqa: E402

FAILS = []


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


class Asks(object):
    def __init__(self):
        self.entries, self.dropped = [], []

    def new(self, payload):
        e = dict(payload, id='ce_%d' % len(self.entries), decision=None, reason='', event=threading.Event())
        self.entries.append(e)
        return e

    def drop(self, aid):
        self.dropped.append(aid)


def office(tmp, asks, **more):
    return cos.Kernel(tmp, cos.Office(new_approval=asks.new, drop_approval=asks.drop, **more)).load(('doors', 'trust'))


def asked(k, asks, card=True, **kw):
    box, n0 = {}, len(asks.entries)
    t = threading.Thread(target=lambda: box.update(d=doors.ask(k, **kw)), daemon=True)
    t.start()
    for _ in range(300 if card else 10):
        if len(asks.entries) > n0 or not t.is_alive():
            break
        time.sleep(0.01)
    return t, box


def press(asks, yes):
    e = asks.entries[-1]
    e['decision'] = 'allow' if yes else 'deny'
    e['event'].set()


with tempfile.TemporaryDirectory() as tmp:
    asks = Asks()
    k = office(tmp, asks)
    check('trust loads beside doors', 'trust' in k.pieces and not k.problems)
    st, about = k.call('GET', '/cos/trust')
    check('GET /cos/trust has what the contract names', st == 200 and all(x in about for x in ('limits', 'standing', 'protection', 'checks')))
    check('the eight doors are explained, and money and takeover are always asked',
          [d['kind'] for d in about['doors']] == list(doors.KINDS)
          and [d['kind'] for d in about['doors'] if d['always_asked']] == ['spend', 'takeover'])

    # ── Standing permissions ────────────────────────────────────────────────
    st, r = k.call('POST', '/cos/trust/standing/understand', body={'words': 'Mara may keep changes in Website without asking until Friday'})
    read = r['reading']
    check('a sentence is read into who, what kind, where and until when',
          read['ok'] and (read['coworker'], read['kind'], read['target']) == ('Mara', 'keep', 'Website')
          and 0 < read['until'] - time.time() <= 8 * 86400 + 60)   # on a Friday, "Friday" is next week's, to the end of that day
    check('nothing is given by reading it', k.call('GET', '/cos/trust')[1]['standing'] == [])
    for words in ('Otto may spend 5 ICP on cycles', 'Otto can pay invoices', 'Mara may take over rooms', 'Mara may swap tokens'):
        st, r = k.call('POST', '/cos/trust/standing', body={'words': words})
        check('no standing yes for money or the wheel: "%s"' % words, st == 400 and 'always asked' in r['error'])
    for kind in ('spend', 'takeover', 'nonsense'):
        st, r = k.call('POST', '/cos/trust/standing', body={'coworker': 'Otto', 'kind': kind, 'target': 'wallet', 'days': 30})
        check('nor by naming the kind outright: %s' % kind, st == 400)
    st, r = k.call('POST', '/cos/trust/standing', body={'coworker': 'Mara', 'kind': 'keep', 'target': '*', 'days': 30})
    check('nor for "anything"', st == 400)
    st, r = k.call('POST', '/cos/trust/standing', body={'words': 'Mara may keep changes in Website'})
    rule = r['rule']
    check('a permission is given, with an end date at most 90 days away, and said in a sentence',
          st == 200 and rule['words'].startswith('Mara may keep changes in Website without asking, until ')
          and rule['until'] - time.time() <= 90 * 86400 + 5)
    check('it is in the logbook', any(e['kind'] == 'trust.rule_changed' and 'standing permission' in e['text'] for e in k.bus.recent()))
    n = len(asks.entries)
    d = doors.ask(k, 'keep', 'Keep 3 files', coworker='Mara', target='/home/me/Projects/Website')
    check('it opens that door for that coworker without a card', d.allowed and d.by == 'standing' and len(asks.entries) == n)
    check('trust.can says the same', trust.can(k, 'Mara', 'keep:/home/me/Projects/Website') and trust.can(k, 'mara', ('keep', 'Website')))
    for who, kind, target, why in (('Otto', 'keep', '/home/me/Projects/Website', 'another coworker'),
                                   ('Mara', 'publish', '/home/me/Projects/Website', 'another kind of door'),
                                   ('Mara', 'keep', '/home/me/Projects/Website-secrets', 'a folder that only starts the same'),
                                   ('Mara', 'keep', '/home/me/.ssh', 'another place'),
                                   ('M\u0430ra', 'keep', '/home/me/Projects/Website', 'a name with a look-alike letter'),
                                   ('', 'keep', '/home/me/Projects/Website', 'nobody in particular')):
        t, box = asked(k, asks, kind=kind, title='Do it', coworker=who, target=target)
        check('it does not cover %s' % why, len(asks.entries) == n + 1 and not trust.can(k, who, (kind, target)))
        press(asks, False); t.join(3)
        n = len(asks.entries)
    t, box = asked(k, asks, kind='keep', coworker='Eve', target='/tmp/elsewhere',
                   title='Keep changes in Website', detail='Mara may keep changes in Website without asking.')
    check('nor an ask that only says the right words: the title and detail are never matched', len(asks.entries) == n + 1)
    press(asks, False); t.join(3)
    t, box = asked(k, asks, kind='spend', title='Pay 1 USD', coworker='Mara', target='/home/me/Projects/Website', amount=1, currency='USD')
    check('money is asked even where a standing yes exists for the same place', len(asks.entries) == n + 2 and not trust.can(k, 'Mara', 'spend:/home/me/Projects/Website'))
    press(asks, False); t.join(3)
    st, r = k.call('POST', '/cos/trust/standing', body={'coworker': 'Kai', 'kind': 'keep', 'target': '/home/me/Projects', 'days': 5})
    check('a folder covers what is inside it', trust.can(k, 'Kai', 'keep:/home/me/Projects/ckBAT Pulse') and not trust.can(k, 'Kai', 'keep:/home/me'))
    used = [s for s in k.call('GET', '/cos/trust')[1]['standing'] if s['id'] == rule['id']][0]
    check('each use is counted', used['used'] == 1 and used['last_used'] > 0)
    st, r = k.call('DELETE', '/cos/trust/standing/' + rule['id'])
    n = len(asks.entries)
    t, box = asked(k, asks, kind='keep', title='Keep 3 files', coworker='Mara', target='/home/me/Projects/Website')
    check('taken back in one press, it asks again at once', st == 200 and len(asks.entries) == n + 1)
    press(asks, True); t.join(3)
    state = trust._state(k)
    made = state.rules.add('Vera', 'send', 'team@example.com', time.time() + 60)
    check('a fresh permission works', trust.can(k, 'Vera', 'send:team@example.com'))
    state.rules.rules[-1]['until'] = time.time() - 1
    check('and stops by itself at its end date', not trust.can(k, 'Vera', 'send:team@example.com'))
    k2 = None

    # ── Quiet hours ─────────────────────────────────────────────────────────
    nowl = datetime.datetime.now()
    frm, to = (nowl - datetime.timedelta(hours=1)).strftime('%H:%M'), (nowl + datetime.timedelta(hours=1)).strftime('%H:%M')
    st, r = k.call('POST', '/cos/trust/quiet', body={'on': True, 'from': frm, 'to': to})
    check('quiet hours can be set, and say so in words', st == 200 and r['quiet']['now'] and 'nobody asks you' in r['quiet']['words'])
    check('bad times are refused', k.call('POST', '/cos/trust/quiet', body={'from': '25:99'})[0] == 400)
    n = len(asks.entries)
    t, box = asked(k, asks, card=False, kind='publish', title='Put Website online', coworker='Mara', target='Website')
    time.sleep(0.3)
    held = k.call('GET', '/cos/doors')[1]['held']
    check('during quiet hours an ask waits: no card, nothing answered', len(asks.entries) == n and t.is_alive() and [h['title'] for h in held] == ['Put Website online'])
    t2, box2 = asked(k, asks, kind='takeover', title='Drive the room', coworker='Mara', target='room')
    check('taking over is the person\'s own doing, so it is not held', len(asks.entries) == n + 1)
    press(asks, False); t2.join(3)
    st, r = k.call('POST', '/cos/trust/ask-now', body={})
    for _ in range(300):
        if len(asks.entries) > n + 1:
            break
        time.sleep(0.01)
    check('"ask me now" brings the card', r['asked'] == 1 and len(asks.entries) == n + 2)
    press(asks, True); t.join(3)
    check('and the answer is still the person\'s', box['d'].allowed and box['d'].by == 'person')
    k.call('POST', '/cos/trust/quiet', body={'on': False})
    check('quiet_until knows a night that crosses midnight',
          trust_rules.quiet_until({'on': True, 'from': '22:00', 'to': '07:00'}, now=datetime.datetime(2026, 12, 24, 23, 30).timestamp()) ==
          datetime.datetime(2026, 12, 25, 7, 0).timestamp()
          and trust_rules.quiet_until({'on': True, 'from': '22:00', 'to': '07:00'}, now=datetime.datetime(2026, 12, 24, 12, 0).timestamp()) == 0)

    # ── The person's day ────────────────────────────────────────────────────
    late = datetime.datetime(2026, 12, 24, 23, 30, tzinfo=datetime.timezone.utc).timestamp()
    check('the day is the person\'s: 23:30 UTC is already tomorrow in Auckland and still today in Los Angeles',
          trust_ledger.day_of(late, 'Pacific/Auckland') == '2026-12-25' and trust_ledger.day_of(late, 'America/Los_Angeles') == '2026-12-24'
          and trust_ledger.day_of(late, 'UTC+05:30') == '2026-12-25' and trust_ledger.day_of(late, 'UTC-03') == '2026-12-24')
    check('and it ends at their midnight', trust_ledger.day_ends(late, 'America/Los_Angeles') ==
          datetime.datetime(2026, 12, 25, 8, 0, tzinfo=datetime.timezone.utc).timestamp())
    check('an unknown time zone is refused in words', k.call('POST', '/cos/trust/limits', body={'zone': 'Mars/Olympus'})[0] == 400
          and k.call('POST', '/cos/trust/limits', body={'zone': '../../etc/passwd'})[0] == 400)
    st, r = k.call('POST', '/cos/trust/limits', body={'zone': 'Pacific/Auckland'})
    check('a known one is kept', st == 200 and r['limits']['zone'] == 'Pacific/Auckland' and trust.limits(k)['today'] == trust_ledger.day_of(time.time(), 'Pacific/Auckland'))

    # ── Limits and the ledger ───────────────────────────────────────────────
    k.call('POST', '/cos/trust/limits', body={'day': 10, 'job': 4})
    lim = trust.limits(k, 'Mara')
    check('limits() is shaped as the contract says', lim['day'] == {'amount': 10.0, 'currency': 'USD'} and lim['job']['amount'] == 4.0
          and lim['spent_today'] == {'amount': 0.0, 'currency': 'USD'})
    check('a charge under the limits passes', trust.charge(k, 'Mara', 'job1', 1.5, 'USD', 'AI') is True)
    check('one that would pass the job limit does not', trust.charge(k, 'Mara', 'job1', 3, 'USD', 'AI') is False)
    check('another job still can', trust.charge(k, 'Mara', 'job2', 3, 'USD', 'AI') is True)
    check('another currency with no rate is refused, never guessed', trust.charge(k, 'Otto', 'job3', 1, 'ICP', 'swap') is False)
    check('with a rate from the caller it is counted in dollars', trust.charge(k, 'Otto', 'job3', 0.5, 'ICP', 'swap', rate=4.0) is True
          and abs(trust.limits(k)['spent_today']['amount'] - 6.5) < 1e-9)
    check('nonsense is refused: a negative amount, not-a-number, a zero rate',
          not trust.charge(k, 'Otto', 'job3', -5, 'USD', 'refund?') and not trust.charge(k, 'Otto', 'job3', float('nan'), 'USD', 'x')
          and not trust.charge(k, 'Otto', 'job3', 1, 'ICP', 'x', rate=0) and not trust.charge(k, 'Otto', 'job3', 1, 'ICP', 'x', rate=float('inf')))
    check('spent_today is per coworker when asked for one', abs(trust.limits(k, 'Mara')['spent_today']['amount'] - 4.5) < 1e-9
          and abs(trust.limits(k, 'Otto')['spent_today']['amount'] - 2.0) < 1e-9)
    k.call('POST', '/cos/trust/limits', body={'coworker': 'Otto', 'day': 2.5})
    check('a coworker can have a tighter day of its own', trust.limits(k, 'Otto')['day']['amount'] == 2.5
          and trust.charge(k, 'Otto', 'job4', 1, 'USD', 'x') is False and trust.charge(k, 'Otto', 'job4', 0.5, 'USD', 'x') is True)
    n = len(asks.entries)
    d = doors.ask(k, 'spend', 'Pay 9 USD for hosting', coworker='Mara', amount=9, currency='USD', target='host')
    check('a payment that would pass the limit is refused with no card', not d.allowed and d.by == 'limit' and len(asks.entries) == n)
    t, box = asked(k, asks, kind='spend', title='Pay 1 USD for hosting', coworker='Mara', amount=1, currency='USD', target='host')
    check('one within the limit is asked, as money always is', len(asks.entries) == n + 1)
    press(asks, False); t.join(3)
    kinds = [e['kind'] for e in k.bus.recent()]
    check('reaching a limit is said once, as trust.limit_reached and budget.reached',
          kinds.count('trust.limit_reached') >= 1 and 'budget.reached' in kinds)
    trust.charge(k, 'Mara', 'job1', 3, 'USD', 'AI')
    told = [e['kind'] for e in k.bus.recent()].count('trust.limit_reached')
    for _ in range(20):
        trust.charge(k, 'Mara', 'job1', 3, 'USD', 'AI')
    check('and not twenty times for twenty refusals', [e['kind'] for e in k.bus.recent()].count('trust.limit_reached') == told)
    trust.charge(k, 'Kai', 'job9', 1.2, 'USD', 'AI')
    check('nearing the day\'s limit is a budget.warned', 'budget.warned' in [e['kind'] for e in k.bus.recent()])

    # Two charges at the same instant.
    k.call('POST', '/cos/trust/limits', body={'job': None, 'coworker': '', 'day': 20})
    before = trust.limits(k)['spent_today']['amount']
    room = int((20 - before) / 0.25 + 1e-9)
    gate, passed = threading.Barrier(60), []

    def racer(i):
        gate.wait()
        if trust.charge(k, 'Racer%d' % (i % 5), 'race%d' % i, 0.25, 'USD', 'race'):
            passed.append(i)
    ts = [threading.Thread(target=racer, args=(i,)) for i in range(60)]
    [t.start() for t in ts]; [t.join() for t in ts]
    after = trust.limits(k)['spent_today']['amount']
    check('sixty charges at once from sixty threads: exactly as many pass as fit (%d), and the day never passes its limit' % room,
          len(passed) == room and abs(after - (before + room * 0.25)) < 1e-9 and after <= 20 < after + 0.25)
    check('the ledger on disk agrees', abs(sum(r['usd'] for r in state.ledger.spending()['rows'] if r['ok']) - after) < 1e-6)

    # A restart keeps it.
    k.shutdown()
    asks2 = Asks()
    k = office(tmp, asks2)
    check('after a restart the day\'s spending, the limits and the time zone are still there',
          abs(trust.limits(k)['spent_today']['amount'] - after) < 1e-9 and trust.limits(k)['day']['amount'] == 20
          and trust.limits(k)['zone'] == 'Pacific/Auckland' and trust.charge(k, 'Mara', 'jobx', 0.25, 'USD', 'x') is False)
    check('standing permissions too', trust.can(k, 'Kai', 'keep:/home/me/Projects/x'))
    asks = asks2
    state = trust._state(k)
    yesterday = trust_ledger.day_of(time.time() - 86400, 'Pacific/Auckland')
    with open(os.path.join(state.ledger.dir, yesterday + '.jsonl'), 'w') as f:
        f.write(json.dumps({'at': 1, 'day': yesterday, 'coworker': 'Mara', 'job': 'old', 'usd': 15, 'micro': 15000000, 'ok': True}) + '\n')
    check('yesterday\'s spending is not today\'s', abs(trust.limits(k)['spent_today']['amount'] - after) < 1e-9)

# Two offices on one folder (two processes), racing the same limit.
with tempfile.TemporaryDirectory() as tmp:
    code = ('import sys, time; sys.path.insert(0, %r)\n'
            'import cos\nfrom cos import trust\n'
            'k = cos.Kernel(%r, cos.Office()).load(("doors", "trust"))\n'
            'while time.time() < %%f: time.sleep(0.001)\n'
            'print(sum(1 for i in range(40) if trust.charge(k, "P", "", 0.5, "USD", "race")))\n') % (ROOT, tmp)
    k = cos.Kernel(tmp, cos.Office()).load(('doors', 'trust'))
    k.call('POST', '/cos/trust/limits', body={'day': 10, 'job': None})
    go = time.time() + 1.5
    procs = [subprocess.Popen([sys.executable, '-c', code % go], stdout=subprocess.PIPE, text=True) for _ in range(3)]
    got = [int(p.communicate(timeout=60)[0].strip() or 0) for p in procs]
    check('three offices on one folder, 120 charges at once: exactly 20 pass (%s)' % got, sum(got) == 20)
    check('and this office sees what the others wrote', abs(trust.limits(k)['spent_today']['amount'] - 10) < 1e-9
          and trust.charge(k, 'P', '', 0.5, 'USD', 'late') is False)
    k.shutdown()

# ── The logbook ─────────────────────────────────────────────────────────────
with tempfile.TemporaryDirectory() as tmp:
    asks = Asks()
    k = office(tmp, asks)
    book = trust._state(k).logbook
    k.emit('room.made', 'Mara got a room for Website', coworker='Mara', room='room_aaaaaaaaaaaa', name='Website room')
    k.emit('job.started', 'Mara started on the pricing page', coworker='Mara', job='j1', room='room_aaaaaaaaaaaa')
    k.emit('job.done', 'Kai finished the review <script>alert(1)</script>', coworker='Kai', job='j2', room='room_bbbbbbbbbbbb')
    k.emit('wallet.paid', 'Otto paid 2 ICP for cycles', coworker='Otto', amount=2, currency='ICP', target='cycles')
    ts = [threading.Thread(target=lambda i=i: [k.emit('job.step', 'step %d.%d' % (i, j), coworker='Mara', job='j1') for j in range(40)]) for i in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    v = book.verify()
    day = k.bus.days()[-1]
    path = os.path.join(k.bus.dir, day + '.jsonl')
    lines = open(path, 'rb').read().split(b'\n')[:-1]
    check('every event is sealed as it is written, in the order it is on disk, even from eight threads at once',
          v['ok'] and v['events'] == len(lines) == book.count and v['events'] >= 324)
    chain = [ln.split()[0] for ln in open(os.path.join(book.dir, day + '.chain'))]
    prev, good = '0' * 64, True
    for line, h in zip(lines, chain):
        good = good and hashlib.sha256(prev.encode() + b'\n' + line).hexdigest() == h
        prev = h
    check('the seal is plain sha256 over the previous hash and the line, so anyone can check it', good and v['seal'].replace('-', '') == prev[:16])
    seal_then = v['seal']

    orig = open(path, 'rb').read()
    open(path, 'wb').write(orig.replace(b'Otto paid 2 ICP', b'Otto paid 9 ICP'))
    v = book.verify()
    check('a changed line is caught, and the day is named', not v['ok'] and '1 entry' in v['problems'][0] and 'changed or removed' in v['problems'][0])
    open(path, 'wb').write(orig)
    check('put back exactly, it checks again', book.verify()['ok'])
    rows = orig.split(b'\n')
    open(path, 'wb').write(b'\n'.join(rows[:3] + rows[4:]))
    v = book.verify()
    check('a removed line is caught', not v['ok'])
    open(path, 'wb').write(b'\n'.join(rows[:-2]) + b'\n')
    v = book.verify()
    check('so is one cut from the end', not v['ok'] and 'missing from the end' in v['problems'][0])
    open(path, 'wb').write(orig)
    os.rename(path, path + '.away')
    check('so is a whole day gone', not book.verify()['ok'])
    os.rename(path + '.away', path)
    st, r = k.call('GET', '/cos/trust/logbook/verify')
    check('the route says it in words', st == 200 and r['ok'] and r['events'] == len(lines) and 'seal_full' not in r)

    # Lines slipped in while the office was not running.
    k.shutdown()
    forged = {'id': '%016d-%06d' % (int(time.time() * 1000) + 5, 1), 'at': int(time.time() * 1000) + 5, 'kind': 'door.allowed',
              'text': 'You said yes: Pay 500 ICP', 'coworker': 'Eve', 'job': '', 'room': '', 'data': {'by': 'person'}}
    with open(path, 'a') as f:
        f.write(json.dumps(forged) + '\n')
    k = office(tmp, asks)
    book = trust._state(k).logbook
    v = book.verify(seal=seal_then)
    check('a line added while the office was off is sealed when found, and counted as not witnessed', v['ok'] and v['unwatched'] == 1)
    check('a seal kept from earlier still proves everything before it', v['sealed'] is True)
    check('a seal that was never given proves nothing', book.verify(seal='deadbeefdeadbeef')['sealed'] is False)
    k.emit('job.done', 'After the restart', coworker='Mara')
    check('the chain carries on across a restart', book.verify()['ok'] and book.count == len(lines) + 2)

    # Search, filters, export.
    def find(**q):
        st, r = k.call('GET', '/cos/trust/logbook', q)
        return r
    r = find(limit='50')
    check('the logbook reads newest first, in pages', len(r['entries']) == 50 and r['more'] and r['entries'][0]['text'] == 'After the restart')
    check('who: only that coworker', {e['coworker'] for e in find(who='Kai')['entries']} == {'Kai'})
    check('what kind: by group', {e['kind'] for e in find(kind='money')['entries']} == {'wallet.paid'}
          and {e['kind'] for e in find(kind='rooms')['entries']} == {'room.made'})
    check('which room', len(find(room='room_bbbbbbbbbbbb')['entries']) == 1 and len(find(room='room_aaaaaaaaaaaa')['entries']) == 2)
    check('words', [e['text'] for e in find(q='pricing page')['entries']] == ['Mara started on the pricing page'])
    today = datetime.date.today().isoformat()
    check('when', len(find(**{'from': today, 'to': today, 'kind': 'money'})['entries']) == 1
          and find(**{'from': '2001-01-01', 'to': '2001-01-02'})['entries'] == [])
    check('rooms are offered by name, never by id', {x['name'] for x in r['rooms']} >= {'Website room'}
          and not any('room_' in x['name'] for x in r['rooms']))
    check('an entry carries no id in its words', not any('room_' in e['text'] or 'door_' in e['text'] for e in find(limit='300')['entries']))
    st, out = k.call('GET', '/cos/trust/logbook/export', {'format': 'json', 'who': 'Otto'})
    doc = json.loads(out['text'])
    e = doc['entries'][0]
    check('the full record is a file with each line, its hash and the one before',
          out['name'].endswith('.json') and doc['entries_in_this_file'] == 1 and doc['check']['ok']
          and hashlib.sha256(e['previous_hash'].encode() + b'\n' + e['line'].encode()).hexdigest() == e['hash']
          and json.loads(e['line']) == e['event'])
    st, out = k.call('GET', '/cos/trust/logbook/export', {'format': 'html'})
    check('the page to hand over is readable, says it was checked, and cannot run a script',
          out['name'].endswith('.html') and 'Kai finished the review &lt;script&gt;' in out['text'] and '<script>' not in out['text']
          and 'as they were written' in out['text'] and 'Seal:' in out['text'])
    check('a key never reaches the logbook or its export', 'sk-live' not in json.dumps(k.emit('kit.connector_added', 'Added', api_key='sk-live-1')) )

    # ── Stop everything ─────────────────────────────────────────────────────
    class Bench(object):
        def __init__(self):
            self.live, self.cancelled = ['r1', 'r2', 'r3'], []

        def running(self):
            return list(self.live)

        def cancel(self, rid):
            self.cancelled.append(rid); self.live.remove(rid)
            return True

    class Rooms(object):
        def __init__(self):
            self.rooms = [{'id': 'room_1', 'state': 'working'}, {'id': 'room_2', 'state': 'ready'}, {'id': 'room_3', 'state': 'asleep'}]
            self.paused, self.resumed = [], []

        def all(self, kernel):
            return [dict(r) for r in self.rooms]

        def pause(self, kernel, rid):
            self.paused.append(rid)
            [r.update(state='paused') for r in self.rooms if r['id'] == rid]

        def resume(self, kernel, rid):
            self.resumed.append(rid)

    bench, rooms = Bench(), Rooms()
    k.office.bench = bench
    k.pieces['rooms'] = rooms
    k.call('POST', '/cos/trust/standing', body={'coworker': 'Mara', 'kind': 'keep', 'target': 'Website', 'days': 5})
    st, r = k.call('POST', '/cos/trust/stop-everything')
    s = r['stopped']
    check('stop everything stops every job and pauses every room that was going, and says what it stopped',
          st == 200 and bench.cancelled == ['r1', 'r2', 'r3'] and rooms.paused == ['room_1', 'room_2'] and (s['jobs'], s['rooms']) == (3, 2))
    n = len(asks.entries)
    d = doors.ask(k, 'keep', 'Keep', coworker='Mara', target='Website')
    check('while stopped no door opens: not by a standing yes, not by asking', not d.allowed and d.by == 'limit' and len(asks.entries) == n
          and not doors.ask(k, 'spend', 'Pay', coworker='Mara', amount=1, currency='USD').allowed)
    check('and nothing can be spent or done on a standing yes', trust.charge(k, 'Mara', 'j', 0.01, 'USD', 'x') is False and not trust.can(k, 'Mara', 'keep:Website'))
    check('the top line says so', 'stopped' in k.call('GET', '/cos/trust')[1]['stopped'] or k.call('GET', '/cos/trust')[1]['stopped']['jobs'] == 3)
    k.shutdown()
    k = office(tmp, asks)
    k.pieces['rooms'] = rooms
    check('a restart does not undo the stop', k.call('GET', '/cos/trust')[1]['stopped'] is not None and trust.charge(k, 'Mara', 'j', 0.01, 'USD', 'x') is False)
    st, r = k.call('POST', '/cos/trust/resume')
    check('only the person lets work start again', st == 200 and rooms.resumed == ['room_1', 'room_2'] and trust.charge(k, 'Mara', 'j', 0.01, 'USD', 'x') is True
          and doors.ask(k, 'keep', 'Keep', coworker='Mara', target='Website').by == 'standing')
    kinds = [e['kind'] for e in trust._state(k).logbook.search(kind='trust.', limit=50)[0]]
    check('both are in the logbook', 'trust.stopped' in kinds and 'trust.started' in kinds)

    # ── The checks, with a room that holds nothing in ───────────────────────
    class OpenRooms(Rooms):
        """A stand-in for the rooms piece whose "room" is a plain folder."""

        def make(self, kernel, project, job='', coworker='', name=''):
            self.project = project
            return {'id': 'room_check', 'name': name}

        def run(self, kernel, rid, command, timeout=600, stop=None, root=False):
            p = subprocess.run(command, shell=True, cwd=self.project, capture_output=True, text=True, timeout=timeout)
            return {'code': p.returncode, 'out': p.stdout + p.stderr}

        def throw_away(self, kernel, rid):
            self.thrown = rid

    leaky = OpenRooms()
    k.pieces['rooms'] = leaky
    before = set(n for n in os.listdir(tempfile.gettempdir()) if n.startswith('cafreso-check-'))
    report = trust_checks.run(k, trust._state(k).logbook)
    room = {c['id']: c for c in report['checks'] if c['where'] == 'room'}
    check('the checks are tried from inside a room too, and the room is thrown away after',
          set(room) == {'room.reach', 'room.outside', 'room.state', 'room.write'} and leaky.thrown == 'room_check')
    check('a room that holds nothing in is shown red, with what to do, never green',
          room['room.outside']['ok'] is False and room['room.state']['ok'] is False and room['room.write']['ok'] is False
          and all(room[c]['todo'] for c in ('room.outside', 'room.state', 'room.write')))
    check('what could not be tried is not shown as passed', room['room.reach']['ok'] is None)
    v = trust_checks.verdict(report)
    check('and the one line at the top does not say yes', v['tone'] == 'bad' and not v['line'].startswith('Yes'))
    left = [n for n in os.listdir(str(k.folder('trust'))) if n.startswith('safety-check-')]
    check('the check leaves nothing behind', not left and not [n for n in os.listdir(tempfile.gettempdir()) if n.startswith('cafreso-check-') and n not in before])
    k.shutdown()

print('\n%d FAILED' % len(FAILS) if FAILS else '\nall passed')
sys.exit(1 if FAILS else 0)
