#!/usr/bin/env python3
"""A coworker's wallet, from the office's side, against the real wallet canister.

This starts a test network on this computer with the Internet Computer's own
`icp` tool, installs the coworker_wallet canister (obsidian-computer) and a real
ICRC ledger on it, and drives the office's routes. The owner's part is played
by the `icp` tool with an identity of its own: every step the office tells the
owner to take is run exactly as the office printed it. Nothing touches mainnet.

What must hold:
  · with no wallet the office says so calmly, with the steps and who holds what
  · the office can only add itself as far as "waiting for you": the owner adds a coworker
  · changing a limit changes nothing here; the step it gives the owner is exact, and works
  · a payment inside the limit goes through after the door's yes, and is on the ledger
  · one over the limit waits for the owner even after a yes; the office cannot let it through
  · a door that says no never reaches the wallet; neither does the office's own limit
  · the office can freeze and cannot unfreeze

When the `icp` tool or the built canister is not on this computer, the same
checks run against a stand-in for the canister that follows its rules, and the
last line says so.

    COWORKER_WALLET_WASM=...  the built canister (default: the obsidian-computer worktree beside this one)
    ICRC_LEDGER_WASM=...      DFINITY's ICRC ledger (default: beside the canister's tests)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import cos                              # noqa: E402
from cos import chain, chain_wallet as cw   # noqa: E402
import ic_agent                         # noqa: E402

FAILS = []
PORT = int(os.environ.get('CAFRESOHQ_TEST_ICP_PORT', '8939'))
NETWORK = os.environ.get('CAFRESOHQ_TEST_ICP_NETWORK', 'v16.1.0-2026-12-11-03-25')
ICP = 100000000


def check(name, cond):
    print(('  ok   ' if cond else '  FAIL ') + name)
    if not cond:
        FAILS.append(name)


def find(env, *paths):
    for p in [os.environ.get(env, '')] + list(paths):
        if p and os.path.isfile(p):
            return p
    return ''


class Asks(object):
    """The approval tray. Answers each door the way `self.say` says, a moment later."""

    def __init__(self):
        self.entries, self.say = [], True

    def new(self, payload):
        e = dict(payload, id='ce_%d' % len(self.entries), decision=None, reason='', event=threading.Event())
        self.entries.append(e)
        say = self.say

        def go():
            time.sleep(0.15)
            e['decision'] = 'allow' if say else 'deny'
            e['event'].set()
        threading.Thread(target=go, daemon=True).start()
        return e

    def drop(self, aid):
        pass


# ── the real thing ───────────────────────────────────────────────────────────
class Real(object):
    name = 'the real canister on a test network'

    def __init__(self, tmp, icp, wasm, ledger):
        self.tmp, self.icp = tmp, icp
        self.proj = os.path.join(tmp, 'net')
        self.empty = os.path.join(tmp, 'empty')
        os.makedirs(self.proj)
        os.makedirs(self.empty)
        home = os.path.join(tmp, 'icp-home')
        os.makedirs(home)
        had = os.path.expanduser('~/.local/share/icp-cli/pkg')          # the network's files, if already fetched
        if os.path.isdir(had):
            os.symlink(had, os.path.join(home, 'pkg'))
        self.env = dict(os.environ, ICP_HOME=home, DO_NOT_TRACK='1', NO_COLOR='1', PATH=os.path.dirname(icp) + os.pathsep + os.environ.get('PATH', ''))
        shutil.copy(wasm, os.path.join(self.proj, 'wallet.wasm'))
        shutil.copy(ledger, os.path.join(self.proj, 'ledger.wasm.gz'))
        with open(os.path.join(self.proj, 'icp.yaml'), 'w') as f:
            f.write('canisters:\n'
                    '  - name: wallet\n    build:\n      steps:\n        - type: pre-built\n          path: wallet.wasm\n'
                    '  - name: ledger\n    build:\n      steps:\n        - type: pre-built\n          path: ledger.wasm.gz\n'
                    'networks:\n  - name: local\n    mode: managed\n    version: %s\n    gateway:\n      port: %d\n' % (NETWORK, PORT))
        self.started = False

    def run(self, args, cwd=None, timeout=240):
        p = subprocess.run([self.icp] + args, cwd=cwd or self.proj, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        if p.returncode:
            raise RuntimeError('icp %s: %s' % (' '.join(args[:3]), (p.stderr or p.stdout)[-600:]))
        return p.stdout

    def start(self):
        self.run(['identity', 'new', 'owner', '--storage', 'plaintext', '--output-seed', os.path.join(self.tmp, 'owner-seed')])
        self.run(['identity', 'default', 'owner'])
        self.owner_id = self.run(['identity', 'principal']).strip()
        self.run(['network', 'start', '-d'])
        self.started = True
        status = self.run(['network', 'status'])
        self.root_key = re.search(r'Root Key:\s*([0-9a-f]+)', status).group(1)
        self.url = 'http://localhost:%d' % PORT
        out = self.run(['deploy', 'wallet', '-y', '--json', '-e', 'local', '--args',
                        '(variant { Init = record { owner = principal "%s"; key_name = "dfx_test_key"; evm_rpc = null } })' % self.owner_id])
        self.wallet = json.loads(out.strip().splitlines()[-1])['canisters'][0]['canister_id']
        out = self.run(['deploy', 'ledger', '-y', '--json', '-e', 'local', '--args',
                        '(variant { Init = record { minting_account = record { owner = principal "aaaaa-aa"; subaccount = null }; transfer_fee = 10_000 : nat; '
                        'decimals = opt (8 : nat8); token_symbol = "ICP"; token_name = "ICP"; metadata = vec {}; '
                        'initial_balances = vec { record { record { owner = principal "%s"; subaccount = null }; 100_000_000_000 : nat } }; '
                        'archive_options = record { num_blocks_to_archive = 1000 : nat64; trigger_threshold = 2000 : nat64; controller_id = principal "%s" }; '
                        'feature_flags = opt record { icrc2 = true } } })' % (self.owner_id, self.owner_id)])
        self.ledger = json.loads(out.strip().splitlines()[-1])['canisters'][0]['canister_id']
        self.fund_id = ic_agent.Ed25519Identity.generate().principal.to_text()      # where payments go
        os.environ.update(CAFRESOHQ_ICP_NETWORK_URL=self.url, CAFRESOHQ_ICP_ROOT_KEY=self.root_key)

    def stop(self):
        if self.started:
            try:
                self.run(['network', 'stop'], timeout=60)
            except Exception as e:                          # noqa: BLE001
                print('  (the test network did not stop cleanly: %s)' % e)

    def owner(self, command):
        """The owner runs exactly what the office printed, in their own terminal."""
        p = subprocess.run(command, shell=True, cwd=self.empty, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        if p.returncode or '3_456_837' in p.stdout or 'Err' in p.stdout[:40]:       # Err, by its number when the tool has no names
            raise RuntimeError('the owner\'s step did not work: %s\n%s' % (command, (p.stderr or p.stdout)[-600:]))
        return p.stdout

    def as_owner(self, canister, method, args):
        return self.owner("icp canister call %s %s '%s' -n %s -k %s" % (canister, method, args, self.url, self.root_key))

    def list_token(self):
        self.as_owner(self.wallet, 'set_token', '(record { id = "ICP"; decimals = 8 : nat8; kind = variant { Icrc = record { ledger = principal "%s" } }; stock = false; symbol = "ICP" })' % self.ledger)

    def destinations(self, name):
        self.as_owner(self.wallet, 'set_destinations', '("%s", vec { record { label = "Cycles fund"; place = variant { Icrc = record { owner = principal "%s"; subaccount = null } } } })' % (name, self.fund_id))

    def fund(self, account_hex, raw):
        blob = ''.join('\\%s' % account_hex[i:i + 2] for i in range(0, len(account_hex), 2))
        self.as_owner(self.ledger, 'icrc1_transfer', '(record { to = record { owner = principal "%s"; subaccount = opt blob "%s" }; amount = %d : nat })' % (self.wallet, blob, raw))

    def at_fund(self):
        a = ic_agent.Agent(self.url, None, timeout=20)
        acct = ('record', [('owner', 'principal'), ('subaccount', ('opt', 'blob'))])
        return int(a.call(self.ledger, 'icrc1_balance_of', (acct,), ({'owner': self.fund_id, 'subaccount': None},), None, query=True)[0])


# ── a stand-in that follows the canister's rules (src/book.rs), for computers without the tool ──
class Book(object):
    def __init__(self):
        self.owner, self.tokens, self.coworkers, self.payments, self.held, self.fund = 'owner', [], {}, [], {}, 0
        self.calls = 0


class Fake(object):
    name = 'a stand-in for the canister (the icp tool or the built canister is not on this computer)'
    wallet = 'ryjl3-tyaaa-aaaaa-aaaba-cai'

    def __init__(self):
        self.book = b = Book()
        world = self

        class StandIn(cw.Wallet):
            def _call(self, coworker, method, types=(), args=(), query=False, canister=None):
                who = self.operator(coworker).principal.to_text() if coworker else ''
                return world.canister(who, method, args)
        self.real_wallet, cw.Wallet = cw.Wallet, StandIn
        os.environ.pop('CAFRESOHQ_ICP_NETWORK_URL', None)

    def start(self):
        pass

    def stop(self):
        cw.Wallet = self.real_wallet

    def canister(self, who, method, args):
        b = self.book
        if method == 'icrc1_balance_of':
            return b.held.get(args[0]['subaccount'].hex(), 0)
        c = next((c for c in b.coworkers.values() if c['operator'] == who), None)
        if c is None:
            return {'Err': 'Only the owner and the coworkers\' own office identities can read this wallet.'}
        if method == 'wallet':
            lim = [dict(l, spent_today=c['spent'].get(l['token'], 0)) for l in c['limits']]
            return {'Ok': {'coworkers': [{'id': 1, 'evm_address': None, 'operator': who, 'name': c['name'], 'subaccount': c['sub'], 'destinations': c['dests'],
                                          'frozen': c['frozen'], 'waiting': 0, 'limits': lim, 'removed': False}],
                           'tokens': b.tokens, 'gate': {'on': False, 'tokens': []}, 'cycles': 3 * 10 ** 12, 'frozen': False, 'chains': [],
                           'payments': len(b.payments), 'owner': 'owner'}}
        if method == 'payments':
            return {'Ok': [p for p in reversed(b.payments) if p['coworker'] == c['name']]}
        if method == 'freeze':
            c['frozen'] = True
            return {'Ok': None}
        if method == 'propose':
            b.calls += 1
            r = args[0]
            p = {'id': len(b.payments) + 1, 'to': r['to'], 'created': int(time.time() * 1e9), 'token': r['token'], 'kind': {r['kind']: None}, 'note': r['note'],
                 'amount': r['amount'], 'coworker': c['name'], 'by_owner': False}
            lim = next((l for l in c['limits'] if l['token'] == r['token']), None)
            if c['frozen']:
                p['status'] = {'Refused': {'why': 'This coworker is frozen.'}}
            elif lim is None or r['to'] not in [d['place'] for d in c['dests']]:
                p['status'] = {'Refused': {'why': 'Not on the lists.'}}
            elif r['amount'] > lim['per_payment'] or c['spent'].get(r['token'], 0) + r['amount'] > lim['per_day']:
                p['status'] = {'Waiting': {'why': 'Over the limit.'}}
            else:
                c['spent'][r['token']] = c['spent'].get(r['token'], 0) + r['amount']
                self.move(c, p)
            b.payments.append(p)
            return {'Ok': p}
        return {'Err': 'Only the owner of this wallet can do that.'}

    def move(self, c, p):
        self.book.held[c['sub']] -= p['amount'] + 10000
        self.book.fund += p['amount']
        p['status'] = {'Done': {'reference': str(p['id'])}}

    def owner(self, command):
        m = re.match(r"icp canister call (\S+) (\w+) '(.*)' -n ic$", command)
        assert m, command
        method, args, b = m.group(2), m.group(3), self.book
        name = (re.search(r'"([^"]+)"', args) or [None, ''])[1]
        if method == 'add_coworker':
            b.coworkers[name] = {'name': name, 'operator': re.search(r'principal "([^"]+)"', args).group(1), 'limits': [], 'dests': [], 'frozen': False,
                                 'spent': {}, 'sub': ('%064x' % (len(b.coworkers) + 1))}
        elif method == 'set_limits':
            b.coworkers[name]['limits'] = [{'token': t, 'per_payment': int(a), 'per_day': int(d)} for t, a, d in
                                           re.findall(r'token = "([^"]+)"; per_payment = (\d+) : nat; per_day = (\d+) : nat', args)]
        elif method == 'approve':
            p = b.payments[int(re.search(r'\((\d+) : nat64\)', args).group(1)) - 1]
            assert 'Waiting' in p['status']
            p['by_owner'] = True
            self.move(b.coworkers[p['coworker']], p)
        elif method == 'unfreeze':
            b.coworkers[name]['frozen'] = False
        else:
            raise AssertionError(command)

    def list_token(self):
        self.book.tokens.append({'id': 'ICP', 'symbol': 'ICP', 'decimals': 8, 'stock': False, 'kind': {'Icrc': {'ledger': 'aaaaa-aa'}}})

    def destinations(self, name):
        self.book.coworkers[name]['dests'] = [{'label': 'Cycles fund', 'place': {'Icrc': {'owner': 'aaaaa-aa', 'subaccount': None}}}]

    def fund(self, account_hex, raw):
        self.book.held[account_hex] = self.book.held.get(account_hex, 0) + raw

    def at_fund(self):
        return self.book.fund


# ── the checks ───────────────────────────────────────────────────────────────
def events(k, kind):
    return [e for e in k.bus.recent(limit=500) if e['kind'] == kind]


def settle(k, ask_id, wait=60):
    end = time.time() + wait
    while time.time() < end:
        out = k.call('GET', '/cos/chain/wallets')[1]
        a = next((a for a in out['asks'] if a['id'] == ask_id), None)
        if a and a['state'] not in ('asking', 'sending'):
            return a
        time.sleep(0.2)
    return {'state': 'never answered', 'why': ''}


def otto(k):
    out = k.call('GET', '/cos/chain/wallets', {'fresh': '1'})[1]
    return next(c for c in out['coworkers'] if c['name'] == 'Otto'), out


def main(world, tmp):
    asks = Asks()
    k = cos.Kernel(os.path.join(tmp, 'state'), cos.Office(new_approval=asks.new, drop_approval=asks.drop)).load(('doors', 'chain'))
    check('the piece loads', 'chain' in k.pieces and not k.problems)

    st, out = k.call('GET', '/cos/chain/wallets')
    check('with no wallet the office says so calmly, with the steps', st == 200 and out['state'] == 'not_set_up' and len(out['steps']) == 4 and 'No wallet' in out['why'])
    check('and says who holds what: you, the Internet Computer, this office, a coworker', [h['who'] for h in out['holds']] == ['You', 'The Internet Computer', 'This office', 'A coworker'])
    check('something that is not an address is turned down in a sentence', k.call('POST', '/cos/chain/wallets/connect', body={'address': 'my wallet'})[0] == 400)
    st, out = k.call('POST', '/cos/chain/wallets/connect', body={'address': world.wallet})
    check('an address connects the wallet', st == 200 and out['state'] == 'ready' and out['coworkers'] == [])

    st, out = k.call('POST', '/cos/chain/wallets/Otto/account')
    card = out.get('coworker') or {}
    check('the office makes its own identity for Otto, and then waits for the owner', st == 200 and card.get('state') == 'waiting_for_you'
          and 'add_coworker' in card['step']['command'] and card['identity'] in card['step']['command'])
    check('a payment before the owner has added Otto is refused', k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '1', 'to': 'Cycles fund'})[0] == 409)
    world.list_token()
    world.owner(card['step']['command'])
    card, out = otto(k)
    check('the owner ran that exact step, and Otto has a wallet', card['state'] == 'ready' and card['limits'] == [] and len(events(k, 'wallet.made')) == 1)

    st, out = k.call('POST', '/cos/chain/wallets/Otto/limits', body={'token': 'ICP', 'per_payment': '2', 'per_day': '5'})
    step = out.get('step') or {}
    card, _ = otto(k)
    check('asking for a new limit changes nothing here', st == 200 and card['limits'] == [] and not events(k, 'wallet.limit_changed'))
    check('it says the owner signs it, and gives the step', 'only its owner can change them' in step.get('text', '') and 'set_limits' in step.get('command', ''))
    check('a payment bigger than the day is not a limit', k.call('POST', '/cos/chain/wallets/Otto/limits', body={'token': 'ICP', 'per_payment': '9', 'per_day': '5'})[0] == 400)
    world.owner(step['command'])
    world.destinations('Otto')
    world.fund(card['account'], 20 * ICP)
    card, out = otto(k)
    lim = (card['limits'] or [{}])[0]
    check('the owner ran it: 2 a payment, 5 a day, nothing spent', (lim.get('per_payment'), lim.get('per_day'), lim.get('spent_today')) == (2.0, 5.0, 0.0))
    check('the office noticed the owner\'s change and said so', len(events(k, 'wallet.limit_changed')) == 1 and 'limit for ICP to 2 a payment and 5 a day' in events(k, 'wallet.limit_changed')[0]['text'])
    check('Otto\'s wallet shows what it holds and where it may pay', card['holds'][0]['amount'] == 20.0 and card['destinations'][0]['label'] == 'Cycles fund' and card['may_hold'] == ['ICP'])

    # inside the limit: the door, then the wallet
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '1', 'to': 'Cycles fund', 'note': 'Cycles for ckBAT Pulse'})
    check('a payment starts by asking, and answers at once', st == 202 and out['ask']['state'] == 'asking')
    a = settle(k, out['ask']['id'])
    door = asks.entries[-1]
    check('the door was a spend door with the amount and the currency', door['tool'] == 'door:spend' and door['input']['amount'] == 1.0 and door['input']['currency'] == 'ICP' and door['agent'] == 'Otto')
    check('inside the limit it goes through after the yes', a['state'] == 'paid')
    check('and it is on the ledger', world.at_fund() == 1 * ICP)
    card, _ = otto(k)
    check('today\'s spending and the history show it', card['limits'][0]['spent_today'] == 1.0 and card['history'][0]['state'] == 'paid' and card['history'][0]['to'] == 'Cycles fund')
    paid = events(k, 'wallet.paid')
    check('the office says who paid what to whom', len(paid) == 1 and paid[0]['text'] == 'Otto paid 1 ICP to Cycles fund.' and paid[0]['coworker'] == 'Otto')

    # over the limit: waits for the owner, whatever the door said
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '3', 'to': 'Cycles fund'})
    a = settle(k, out['ask']['id'])
    check('the door is told it is over the limit', 'over Otto\'s limit' in asks.entries[-1]['input']['detail'])
    check('over the limit it waits for the owner, even after a yes', a['state'] == 'waiting' and world.at_fund() == 1 * ICP and len(events(k, 'wallet.waiting')) == 1)
    card, _ = otto(k)
    row = card['history'][0]
    check('the card shows it waiting, with the owner\'s step', row['state'] == 'waiting' and 'approve' in row['step']['command'] and 'reject' in row['step']['command_no'])
    try:
        k.pieces['chain']._state(k).the_wallet()._ok('Otto', 'approve', ('nat64',), (row['id'],))
        check('the office cannot let it through itself', False)
    except cw.WalletError:
        check('the office cannot let it through itself', world.at_fund() == 1 * ICP)
    world.owner(row['step']['command'])
    card, _ = otto(k)
    check('the owner let it through in their own wallet, and it is paid', card['history'][0]['state'] == 'paid' and world.at_fund() == 4 * ICP)
    check('what the owner let through does not count against Otto\'s day', card['limits'][0]['spent_today'] == 1.0)
    check('the office noticed and said so', len(events(k, 'wallet.paid')) == 2 and events(k, 'wallet.paid')[-1]['data'].get('by') == 'owner')

    # a no at the door: the wallet never hears of it
    before = len(card['history'])
    asks.say = False
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '1', 'to': 'Cycles fund'})
    a = settle(k, out['ask']['id'])
    card, _ = otto(k)
    check('a no at the door ends it', a['state'] == 'refused' and world.at_fund() == 4 * ICP)
    check('and the wallet never heard of it', len(card['history']) == before and card['limits'][0]['spent_today'] == 1.0)
    check('the office says it was not paid', len(events(k, 'wallet.refused')) == 1 and events(k, 'wallet.refused')[0]['text'].startswith('Not paid: Pay 1 ICP'))
    asks.say = True

    # the office's own limits come after the yes and before the wallet
    class Trust(object):
        calls, say = [], False

        def charge(self, kernel, coworker, job, amount, currency, what):
            self.calls.append((coworker, amount, currency))
            return self.say
    trust = k.pieces['trust'] = Trust()
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '1', 'to': 'Cycles fund'})
    a = settle(k, out['ask']['id'])
    card, _ = otto(k)
    check('the office\'s own limit stops it before the wallet is asked', a['state'] == 'refused' and 'own spending limits' in a['why'] and len(card['history']) == before and trust.calls == [('Otto', 1.0, 'ICP')])
    trust.say = True
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '0.5', 'to': 'Cycles fund'})
    a = settle(k, out['ask']['id'])
    check('with room under it, the payment is counted there and goes through', a['state'] == 'paid' and trust.calls[-1] == ('Otto', 0.5, 'ICP') and world.at_fund() == 4 * ICP + ICP // 2)
    del k.pieces['trust']

    # the lists
    doors_before = len(asks.entries)
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '1', 'to': 'Somewhere else'})
    check('a place that is not on the owner\'s list is refused without bothering anyone', st == 400 and 'Only you can add one' in out['error'] and len(asks.entries) == doors_before)
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'DOGE', 'amount': '1', 'to': 'Cycles fund'})
    check('so is a token the wallet does not hold', st == 400 and len(asks.entries) == doors_before)
    st, out = k.call('POST', '/cos/chain/wallets/Otto/pay', body={'token': 'ICP', 'amount': '0.000000001', 'to': 'Cycles fund'})
    check('and an amount the token cannot express', st == 400 and 'decimals' in out['error'])

    # a job's own call, from its own thread
    got = chain.pay(k, 'Otto', 'ICP', '0.25', 'Cycles fund', note='from a job', job='run_1')
    check('another piece can pay from a job, through the same door', got['state'] == 'paid' and asks.entries[-1]['sessionId'] == 'run_1' and world.at_fund() == 4 * ICP + ICP * 3 // 4)

    # the brake
    st, out = k.call('POST', '/cos/chain/wallets/Otto/freeze')
    card = out.get('coworker') or {}
    check('the office can freeze Otto\'s wallet', st == 200 and card.get('frozen') and 'unfreeze' in card['step']['command'] and len(events(k, 'wallet.frozen')) == 1)
    doors_before = len(asks.entries)
    got = chain.pay(k, 'Otto', 'ICP', '0.25', 'Cycles fund')
    check('frozen, nothing is paid and nobody is asked', got['state'] == 'refused' and len(asks.entries) == doors_before and world.at_fund() == 4 * ICP + ICP * 3 // 4)
    try:
        k.pieces['chain']._state(k).the_wallet()._ok('Otto', 'unfreeze', (('opt', 'text'),), ('Otto',))
        check('the office cannot unfreeze', False)
    except cw.WalletError:
        check('the office cannot unfreeze', otto(k)[0]['frozen'])
    world.owner(card['step']['command'])
    check('the owner can, with the step the office gave', not otto(k)[0]['frozen'])

    # nothing secret went anywhere
    everything = json.dumps(k.bus.recent(limit=500)) + json.dumps(k.call('GET', '/cos/chain/wallets')[1])
    with open(os.path.join(tmp, 'state', 'cos', 'chain', 'operators', 'Otto.json')) as f:
        seed = json.load(f)['seed']
    check('the office\'s identity for Otto never appears in an answer or an event', seed not in everything)
    k.shutdown()


if __name__ == '__main__':
    icp = shutil.which('icp') or find('CAFRESOHQ_TEST_ICP', '/tmp/chain-tools/icp/node_modules/.bin/icp')
    beside = os.path.join(os.path.dirname(ROOT), 'oc-chain', 'canisters', 'coworker_wallet')
    home = os.path.join(os.path.dirname(ROOT), 'obsidian-computer', 'canisters', 'coworker_wallet')
    built = 'target/wasm32-unknown-unknown/release/coworker_wallet.wasm'
    wasm = find('COWORKER_WALLET_WASM', os.path.join(beside, built), os.path.join(home, built))
    ledger = find('ICRC_LEDGER_WASM', os.path.join(beside, 'test/deps/ledger.wasm.gz'), os.path.join(home, 'test/deps/ledger.wasm.gz'))
    with tempfile.TemporaryDirectory() as tmp:
        world = Real(tmp, icp, wasm, ledger) if (icp and wasm and ledger and not os.environ.get('CAFRESOHQ_TEST_STAND_IN')) else Fake()
        try:
            world.start()
            main(world, tmp)
        finally:
            world.stop()
    print('ran against %s' % world.name)
    print('%d FAILED' % len(FAILS) if FAILS else 'all passed')
    sys.exit(1 if FAILS else 0)
