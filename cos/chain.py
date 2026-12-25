"""The Internet Computer piece: coworkers' wallets, and apps that are online.

Wallets. A member's wallet is a canister of their own (obsidian-computer,
canisters/coworker_wallet). It holds an account per coworker, signs with keys
no computer holds, and enforces the limits the member set. This office is an
*operator*: it has one identity per coworker, made here, which can ask for a
payment from that coworker's account and pull its brake. It can do nothing
else, so nothing here can raise a limit, add a destination, let a payment over
a limit through, or take money out. Those are the owner's, and for each of
them this piece gives the exact step the owner takes in their own tool.

A payment goes: the rules are read, the `spend` door asks the person, the
office's own limits (the trust piece) count it, and only then is the wallet
asked. A door that says no ends it there; the wallet never hears of it.

Online. What can go online is listed from the office's app records when it has
them (icp_apps), and otherwise from the person's own folders. Putting an app
online asks the `publish` door, then runs the member's own `icp` tool, signed
in by them. See chain_online.py.

Routes (all for the person):
    GET  /cos/chain                              where this office stands, and the links
    GET  /cos/chain/wallets                      every coworker's wallet, or the steps to set one up
    POST /cos/chain/wallets/connect              { address }
    POST /cos/chain/wallets/disconnect
    POST /cos/chain/wallets/<coworker>/account   make the office's identity for a coworker
    POST /cos/chain/wallets/<coworker>/pay       { token, amount, to, note }
    POST /cos/chain/wallets/<coworker>/limits    { token, per_payment, per_day } -> the step for the owner
    POST /cos/chain/wallets/<coworker>/freeze
    GET  /cos/chain/online                       apps, state, address, cycles
    POST /cos/chain/online/<id>/put-online

Other pieces call `pay(kernel, coworker, token, amount, to, ...)` from a job's
thread; it blocks on the door like every door does.
"""
import concurrent.futures
import importlib.util
import json
import os
import re
import threading
import time
import uuid

import cos
from . import chain_wallet as cw
from . import chain_online

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,39}$")
FRESH_S = 8
STABLE = ('ckUSDC', 'USDC', 'ckUSDT', 'USDT')       # counted by the office's own limits at one dollar each

LINKS = [
    {'id': 'bankingbrave', 'name': 'BankingBrave', 'url': 'https://obsidian.computer/?open=bankingbrave',
     'text': 'The exchange. Swap and hold tokens yourself there, with your own wallet.'},
    {'id': 'desktop', 'name': 'Obsidian.Computer', 'url': 'https://obsidian.computer/',
     'text': 'Your desktop on the Internet Computer. Apps you put online can be opened from it.'},
]

HOLDS = [
    {'who': 'You', 'what': 'The wallet itself, its limits and lists, and every yes over a limit. Your key stays in your own wallet or tool and is never typed here.'},
    {'who': 'The Internet Computer', 'what': 'The keys that sign payments. They are split across its computers, so no single computer ever holds one.'},
    {'who': 'This office', 'what': 'One identity for each coworker. It can ask for a payment from that coworker\'s account and freeze it, and nothing else.'},
    {'who': 'A coworker', 'what': 'Nothing. It asks the office, the office asks you, and the wallet checks the limits again by itself.'},
]

_states = {}


class State(object):
    def __init__(self, kernel):
        self.kernel = kernel
        self.dir = str(kernel.folder('chain'))
        self.lock = threading.RLock()
        self.environ = os.environ
        self.wallet = None
        self.cache = None               # (at, answer)
        self.asks = self._read('asks.json', [])
        for a in self.asks:
            if a.get('state') == 'asking':
                a.update(state='refused', why='The office restarted before you answered, so nothing was paid.')
        self.seen = self._read('seen.json', {})
        self.online = chain_online.Online(kernel, self.dir, self.environ)

    # -- small files ---------------------------------------------------------
    def _read(self, name, empty):
        try:
            with open(os.path.join(self.dir, name), encoding='utf-8') as f:
                doc = json.load(f)
            return doc if isinstance(doc, type(empty)) else empty
        except (OSError, ValueError):
            return empty

    def _write(self, name, doc):
        tmp = os.path.join(self.dir, name + '.new')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, indent=1)
        os.replace(tmp, os.path.join(self.dir, name))

    # -- which wallet --------------------------------------------------------
    def test_network(self):
        return (self.environ.get('CAFRESOHQ_ICP_NETWORK_URL') or '').strip()

    def address(self):
        return self._read('wallet.json', {}).get('canister', '')

    def the_wallet(self):
        with self.lock:
            canister = self.address()
            if not canister or not cw.available():
                self.wallet = None
            elif self.wallet is None or self.wallet.canister != canister:
                self.wallet = cw.Wallet(self.dir, canister, self.test_network() or cw.MAINNET)
            return self.wallet

    def command(self, method, args):
        """The line the owner runs in their own terminal, with their own sign-in."""
        net = self.test_network()
        if net:
            where = '-n %s -k %s' % (net, (self.environ.get('CAFRESOHQ_ICP_ROOT_KEY') or '').strip())
        else:
            where = '-n ic'
        return "icp canister call %s %s '%s' %s" % (self.address(), method, args, where)

    def forget(self):
        with self.lock:
            self.cache = None


def _state(kernel):
    s = _states.get(id(kernel))
    if s is None:
        raise cos.Problem('The Internet Computer part of this office is not running.', 503)
    return s


def _name(req):
    name = (req.params.get('coworker') or '').strip()
    if not NAME.match(name):
        raise cos.Problem('That is not a coworker\'s name.', 404)
    return name


def _text(v):
    return '"%s"' % str(v).replace('\\', '').replace('"', '').replace("'", '')


def _num(n):
    """A number as a person writes it: 2, 0.5, 1500."""
    s = ('%.8f' % float(n)).rstrip('0').rstrip('.')
    return s or '0'


# ── reading the wallets ──────────────────────────────────────────────────────
def _coworker_names(s):
    names = []
    try:
        st, out = s.kernel.call('GET', '/cos/work')
        if st == 200:
            names = [c.get('name', '') for c in out.get('coworkers') or []]
    except Exception:                                       # noqa: BLE001
        names = []
    made = list(s._read('accounts.json', {}))
    out = []
    for n in names + made:
        if n and NAME.match(n) and n.lower() not in [x.lower() for x in out]:
            out.append(n)
    return out


def _read_one(s, w, name):
    """One coworker's wallet as the canister shows it to that coworker's own identity."""
    if not w.has_operator(name) or name not in s._read('accounts.json', {}):
        return {'name': name, 'state': 'no_account',
                'why': '%s has no account yet. The office makes an identity for %s first; then you add it in your wallet.' % (name, name)}
    who = s._read('accounts.json', {}).get(name, '')
    try:
        view = w.view(name)
    except cw.Unreachable:
        raise
    except cw.WalletError:
        return {'name': name, 'state': 'waiting_for_you', 'identity': who,
                'why': 'Your wallet does not know %s yet. Only you can add a coworker to it.' % name,
                'step': {'title': 'Add %s to your wallet' % name,
                         'text': 'Run this in your own terminal, signed in as the wallet\'s owner. It tells your wallet which identity may ask for payments from %s\'s account.' % name,
                         'command': s.command('add_coworker', '(%s, principal "%s")' % (_text(name), who))}}
    if not view.get('coworkers'):
        return {'name': name, 'state': 'waiting_for_you', 'identity': who, 'why': 'Your wallet does not know %s yet.' % name}
    payments = w.payments(name, 25)
    c = view['coworkers'][0]
    balances = {}
    urls = {ch['id']: cw.chain_url(ch) for ch in view.get('chains') or []}
    for t in view['tokens']:
        kind = t['kind']
        try:
            if 'Icrc' in kind:
                balances[t['id']] = w.balance(kind['Icrc']['ledger'], c['subaccount'])
            elif c.get('evm_address'):
                chain = (kind.get('EvmNative') or kind.get('Erc20') or {}).get('chain')
                balances[t['id']] = cw.evm_balance(urls.get(chain) or '', c['evm_address'], (kind.get('Erc20') or {}).get('contract', ''))
        except cw.WalletError:
            balances[t['id']] = None
    card = cw.card(view, payments, balances)
    card['identity'] = who
    card['wallet_frozen'] = bool(view.get('frozen'))
    for row in card['history']:
        if row['state'] == 'waiting':
            row['step'] = {'title': 'Let it through, or say no',
                           'text': 'This is over %s\'s limit, so only you can decide. Run one of these in your own terminal, signed in as the wallet\'s owner.' % name,
                           'command': s.command('approve', '(%d : nat64)' % row['id']),
                           'command_no': s.command('reject', '(%d : nat64)' % row['id'])}
    if card['frozen']:
        card['step'] = {'title': 'Unfreeze %s' % name, 'text': 'Only you can release the brake. Run this in your own terminal, signed in as the wallet\'s owner.',
                        'command': s.command('unfreeze', '(opt %s)' % _text(name))}
    card['_shared'] = {'tokens': view['tokens'], 'gate': view.get('gate') or {}, 'cycles': view.get('cycles'), 'chains': view.get('chains') or []}
    return card


def _steps(s, connected, cards):
    net = 'a test network on this computer' if s.test_network() else 'the Internet Computer'
    known = [c for c in cards if c.get('state') not in ('no_account', 'waiting_for_you')]
    return [
        {'id': 'make', 'who': 'you', 'done': connected, 'title': 'Make your wallet',
         'text': 'The wallet is a small program of your own on %s. You install it with your own sign-in, so you are its only owner. '
                 'This office cannot make it for you, because whoever makes it owns it. Its code, and how to check it, are in '
                 'Obsidian.Computer\'s public code under the name coworker_wallet.' % net,
         'command': 'icp deploy coworker_wallet --args \'(variant { Init = record { owner = principal "<your own principal>"; key_name = "key_1"; evm_rpc = null } })\' -e ic'},
        {'id': 'connect', 'who': 'you', 'done': connected, 'title': 'Tell this office where it is',
         'text': 'Paste the wallet\'s address here. An address is public: it lets the office read, never spend.'},
        {'id': 'accounts', 'who': 'both', 'done': bool(known), 'title': 'Give each coworker an account',
         'text': 'The office makes an identity for the coworker. You add that identity to your wallet, so the wallet knows who may ask.'},
        {'id': 'limits', 'who': 'you', 'done': any(c.get('limits') for c in known), 'title': 'Set limits and put something in',
         'text': 'You choose what each coworker may hold, how much it may pay at once and in a day, and where to. Then you send it what it should work with.'},
    ]


def wallets(kernel, fresh=False):
    """Everything the Wallets app shows."""
    s = _state(kernel)
    with s.lock:
        if not fresh and s.cache and time.time() - s.cache[0] < FRESH_S:
            return s.cache[1]
    base = {'holds': HOLDS, 'links': LINKS, 'network': 'test' if s.test_network() else 'ic', 'asks': _asks(s)}
    if not cw.available():
        return dict(base, state='not_set_up', coworkers=[], steps=_steps(s, False, []),
                    why='This office cannot reach the Internet Computer yet. Nothing is wrong: wallets are simply not set up here.')
    w = s.the_wallet()
    names = _coworker_names(s)
    if w is None:
        return dict(base, state='not_set_up', steps=_steps(s, False, []),
                    coworkers=[{'name': n, 'state': 'no_wallet'} for n in names],
                    why='No wallet is connected yet. Your coworkers can work without one; they only need it to pay for things.')
    cards = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            cards = list(pool.map(lambda n: _read_one(s, w, n), names))
    except cw.WalletError:
        return dict(base, state='unreachable', address=w.canister, coworkers=[{'name': n, 'state': 'unknown'} for n in names],
                    steps=_steps(s, True, []),
                    why='The wallet could not be reached just now. Nothing was changed, and the limits hold whether or not this office can see them.')
    shared = next((c['_shared'] for c in cards if '_shared' in c), None)
    for c in cards:
        c.pop('_shared', None)
    out = dict(base, state='ready', address=w.canister, coworkers=cards, steps=_steps(s, True, cards))
    if shared:
        gate = shared['gate']
        stock = [t['symbol'] for t in shared['tokens'] if t.get('stock')]
        out['tokens'] = [{'token': t['id'], 'symbol': t['symbol'], 'stock': bool(t.get('stock')),
                          'where': 'the Internet Computer' if 'Icrc' in t['kind'] else 'another chain'} for t in shared['tokens']]
        out['chains'] = [ch['name'] for ch in shared['chains']]
        out['stock'] = {'listed': stock, 'on': bool(gate.get('on')), 'open_for': gate.get('tokens') or [],
                        'text': ('Stock tokens are switched on for: %s. You switched them on, and only you can switch them off.' % ', '.join(gate.get('tokens') or []))
                        if gate.get('on') else
                        'Stock tokens are switched off, so no coworker can move one. Only you can switch them on, by name, and only where the law where you live allows it.',
                        'step': None if gate.get('on') else {
                            'title': 'Switch stock tokens on', 'text': 'Do this only if holding these is allowed where you live. Name each token; the wallet writes down that you did.',
                            'command': s.command('set_stock_gate', '(true, vec { %s })' % '; '.join(_text(t['id']) for t in shared['tokens'] if t.get('stock')))} if stock else None}
        cyc = shared.get('cycles')
        if cyc is not None:
            out['cycles'] = chain_online.cycles_view(int(cyc), None, None, 'the wallet')
    _notice(s, cards)
    with s.lock:
        s.cache = (time.time(), out)
    return out


def _notice(s, cards):
    """Tell the bus what the owner changed in their own wallet since the office last looked."""
    with s.lock:
        seen, changed = s.seen, False
        for c in cards:
            if c.get('state') in ('no_account', 'waiting_for_you', 'unknown', 'no_wallet'):
                continue
            name = c['name']
            old = seen.get(name)
            now = {'limits': {l['token']: [l['per_payment'], l['per_day']] for l in c['limits']},
                   'payments': {str(p['id']): p['state'] for p in c['history']}, 'frozen': c['frozen']}
            if old is None:
                s.kernel.emit('wallet.made', '%s has a wallet of its own now.' % name, coworker=name, notify=True, app='wallets', tone='good')
            else:
                for tok, lim in now['limits'].items():
                    if old.get('limits', {}).get(tok) != lim:
                        sym = next((l['symbol'] for l in c['limits'] if l['token'] == tok), tok)
                        s.kernel.emit('wallet.limit_changed', 'You set %s\'s limit for %s to %s a payment and %s a day.' % (name, sym, _num(lim[0]), _num(lim[1])),
                                      coworker=name, currency=sym, per_payment=lim[0], per_day=lim[1], app='wallets')
                for tok in old.get('limits', {}):
                    if tok not in now['limits']:
                        s.kernel.emit('wallet.limit_changed', 'You took away %s\'s allowance for %s.' % (name, tok), coworker=name, currency=tok, app='wallets')
                for p in c['history']:
                    was = old.get('payments', {}).get(str(p['id']))
                    if was == 'waiting' and p['state'] in ('paid', 'sent'):
                        s.kernel.emit('wallet.paid', 'You let it through: %s paid %s %s to %s.' % (name, p['amount_text'], p['symbol'], p['to']),
                                      coworker=name, amount=p['amount'], currency=p['symbol'], to=p['to'], by='owner', notify=True, app='wallets', tone='good')
                    elif was == 'waiting' and p['state'] in ('said_no', 'refused', 'failed'):
                        s.kernel.emit('wallet.refused', 'You said no to %s paying %s %s to %s.' % (name, p['amount_text'], p['symbol'], p['to']),
                                      coworker=name, amount=p['amount'], currency=p['symbol'], to=p['to'], by='owner', app='wallets')
                if old.get('frozen') and not now['frozen']:
                    s.kernel.emit('wallet.unfrozen', 'You unfroze %s\'s wallet.' % name, coworker=name, app='wallets')
            if old != now:
                seen[name], changed = now, True
        if changed:
            s._write('seen.json', seen)


def _card(s, name, fresh=True):
    out = wallets(s.kernel, fresh=fresh)
    if out['state'] != 'ready':
        raise cos.Problem(out.get('why') or 'No wallet is connected yet.', 409)
    for c in out['coworkers']:
        if c['name'].lower() == name.lower():
            return c, out
    raise cos.Problem('%s has no wallet here.' % name, 404)


# ── a payment ────────────────────────────────────────────────────────────────
def _asks(s):
    with s.lock:
        return [dict(a) for a in s.asks[-30:]][::-1]


def _ask_set(s, ask, **fields):
    with s.lock:
        ask.update(fields)
        s.asks[:] = s.asks[-60:]
        s._write('asks.json', s.asks)
    s.forget()


def _prepare(s, coworker, token, amount, to):
    """Read the rules and turn the request into what the wallet takes. Refuses in a sentence."""
    card, out = _card(s, coworker)
    if card.get('state') in ('no_account', 'waiting_for_you'):
        raise cos.Problem(card.get('why') or '%s has no wallet yet.' % coworker, 409)
    w = s.the_wallet()
    try:
        view = w.view(card['name'])
    except cw.WalletError as e:
        raise cos.Problem(str(e), 502)
    tok = next((t for t in view['tokens'] if token and token.lower() in (t['id'].lower(), t['symbol'].lower())), None)
    if tok is None:
        raise cos.Problem('%s is not a token this wallet holds. Only you can add one, in your own wallet.' % (token or 'That'), 400)
    c = view['coworkers'][0]
    dest = next((d for d in c['destinations'] if str(to).strip().lower() == d['label'].lower()), None)
    if dest is None:
        raise cos.Problem('"%s" is not on %s\'s list of places it may pay. Only you can add one, in your own wallet.' % (str(to)[:60], card['name']), 400)
    try:
        raw = cw.to_raw(amount, tok['decimals'])
    except cw.WalletError as e:
        raise cos.Problem(str(e), 400)
    return card, tok, dest, raw


def pay(kernel, coworker, token, amount, to, note='', job='', room='', stop=None, ask=None):
    """A coworker pays from its own wallet. Call from a job's thread: it waits for the person.

    -> {'state': 'paid'|'sent'|'waiting'|'refused'|'failed'|'in_doubt', 'why': sentence, 'payment': row or None}
    The order is fixed: the rules, the person's yes, the office's own limits, and only then the wallet.
    """
    s = _state(kernel)
    if ask is None:
        ask = {'id': 'ask_' + uuid.uuid4().hex[:10], 'at': cw.now_ms(), 'state': 'asking', 'why': ''}
        with s.lock:
            s.asks.append(ask)

    def end(state, why, payment=None, kind='wallet.refused', text=''):
        _ask_set(s, ask, state=state, why=why, payment=(payment or {}).get('id'))
        if kind:
            kernel.emit(kind, text or why, coworker=coworker, job=job, room=room, amount=ask.get('amount'), currency=ask.get('symbol'),
                        to=ask.get('to'), state=state, notify=True, app='wallets', tone='good' if state in ('paid', 'sent') else 'warn')
        return {'state': state, 'why': why, 'payment': payment}

    try:
        card, tok, dest, raw = _prepare(s, coworker, token, amount, to)
    except cos.Problem as e:
        ask.update(coworker=coworker, symbol=str(token)[:20], to=str(to)[:60], amount_text=str(amount)[:30])
        return end('refused', str(e), text='%s could not pay %s %s: %s' % (coworker, str(amount)[:30], str(token)[:20], e))
    coworker, sym = card['name'], tok['symbol']
    shown = cw.units(raw, tok['decimals'])
    ask.update(coworker=coworker, symbol=sym, to=dest['label'], amount=cw.number(raw, tok['decimals']), amount_text=shown, note=str(note)[:200])
    what = 'Pay %s %s from %s\'s wallet to %s' % (shown, sym, coworker, dest['label'])
    ask['title'] = what
    if card['frozen']:
        return end('refused', '%s\'s wallet is frozen, so nothing can leave it. Only you can unfreeze it.' % coworker,
                   text='%s\'s wallet is frozen, so it did not pay %s %s.' % (coworker, shown, sym))

    doors = kernel.piece('doors')
    if doors is None:
        return end('refused', 'Nobody can be asked here, so nothing was paid.')
    lim = next((l for l in card['limits'] if l['token'] == tok['id']), None)
    over = lim is not None and (ask['amount'] > lim['per_payment'] or lim['spent_today'] + ask['amount'] > lim['per_day'])
    detail = [str(note)[:300]] if note else []
    if lim is None:
        detail.append('%s has no allowance for %s, so the wallet will refuse this.' % (coworker, sym))
    elif over:
        detail.append('This is over %s\'s limit (%s a payment, %s a day, %s spent today). After your yes here it still waits in your wallet '
                      'until you let it through there.' % (coworker, _num(lim['per_payment']), _num(lim['per_day']), _num(lim['spent_today'])))
    else:
        detail.append('Inside %s\'s limit: %s a payment, %s a day, %s spent today.' % (coworker, _num(lim['per_payment']), _num(lim['per_day']), _num(lim['spent_today'])))
    detail.append('The wallet on the Internet Computer checks the limit again by itself.')
    d = doors.ask(kernel, 'spend', what, detail='\n'.join(detail), coworker=coworker, job=job, room=room,
                  amount=ask['amount'], currency=sym, target=dest['label'], stop=stop)
    if not d.allowed:
        return end('refused', d.reason or 'You said no, so nothing was paid.', text='Not paid: %s. %s' % (what, d.reason or 'You said no.'))

    trust = kernel.piece('trust')
    if trust is not None and hasattr(trust, 'charge'):
        try:
            if sym in STABLE:
                try:
                    ok = trust.charge(kernel, coworker, job, ask['amount'], sym, what, rate=1.0)
                except TypeError:
                    ok = trust.charge(kernel, coworker, job, ask['amount'], sym, what)
            else:
                ok = trust.charge(kernel, coworker, job, ask['amount'], sym, what)
        except Exception:                                   # noqa: BLE001
            ok = False
        if not ok:
            return end('refused', 'The office\'s own spending limits stopped this, so the wallet was not asked.',
                       text='Not paid: %s. The office\'s own spending limits stopped it.' % what)

    _ask_set(s, ask, state='sending')
    w = s.the_wallet()
    try:
        p = w.propose(coworker, tok['id'], dest['place'], raw, str(note or what))
    except cw.Unreachable:
        return end('in_doubt', 'The wallet did not answer, so the office cannot say whether this was paid. Look at the history before asking again.',
                   text='In doubt: %s. The wallet did not answer.' % what)
    except cw.WalletError as e:
        return end('refused', str(e), text='Not paid: %s. The wallet said: %s' % (what, e))
    row = cw.payment_row(p, {tok['id']: tok}, [dest])
    state = row['state']
    if state in ('paid', 'sent'):
        return end(state, 'Paid.' if state == 'paid' else 'Sent. It is on its way on the other chain.', row, 'wallet.paid',
                   '%s paid %s %s to %s.' % (coworker, shown, sym, dest['label']))
    if state == 'waiting':
        return end('waiting', 'This is over %s\'s limit, so it waits in your wallet. Only you can let it through there.' % coworker, row, 'wallet.waiting',
                   '%s wants to pay %s %s to %s, which is over its limit. It waits for you in your wallet.' % (coworker, shown, sym, dest['label']))
    if state == 'in_doubt':
        return end('in_doubt', row['why'] or 'The wallet cannot say whether this moved. Look at the ledger, then settle it in your wallet.', row, 'wallet.refused',
                   'In doubt: %s.' % what)
    return end(state if state in ('refused', 'failed') else 'refused', row['why'] or 'The wallet refused this.', row, 'wallet.refused',
               'Not paid: %s. %s' % (what, row['why'] or 'The wallet refused it.'))


def _pay_route(req):
    s = _state(req.kernel)
    name = _name(req)
    b = req.body
    card, tok, dest, raw = _prepare(s, name, str(b.get('token') or ''), b.get('amount'), str(b.get('to') or ''))
    ask = {'id': 'ask_' + uuid.uuid4().hex[:10], 'at': cw.now_ms(), 'state': 'asking', 'why': '', 'coworker': card['name'],
           'symbol': tok['symbol'], 'to': dest['label'], 'amount': cw.number(raw, tok['decimals']), 'amount_text': cw.units(raw, tok['decimals']),
           'note': str(b.get('note') or '')[:200]}
    with s.lock:
        s.asks.append(ask)
    _ask_set(s, ask)
    threading.Thread(target=pay, name='pay-' + ask['id'], daemon=True,
                     args=(req.kernel, card['name'], tok['id'], b.get('amount'), dest['label']),
                     kwargs={'note': ask['note'], 'job': str(b.get('job') or '')[:80], 'ask': ask}).start()
    return 202, {'ask': dict(ask)}


# ── the rest of the wallet's routes ─────────────────────────────────────────
def _connect(req):
    s = _state(req.kernel)
    address = str(req.body.get('address') or '').strip().lower()
    if not cw.is_principal(address):
        raise cos.Problem('That does not look like a wallet\'s address on the Internet Computer. It is five-letter groups joined by dashes.', 400)
    if not cw.available():
        raise cos.Problem('This office cannot reach the Internet Computer yet, so it cannot connect a wallet.', 409)
    s._write('wallet.json', {'canister': address, 'at': cw.now_ms()})
    s.forget()
    return wallets(req.kernel, fresh=True)


def _disconnect(req):
    s = _state(req.kernel)
    try:
        os.remove(os.path.join(s.dir, 'wallet.json'))
    except OSError:
        pass
    s.forget()
    return wallets(req.kernel, fresh=True)


def _account(req):
    s = _state(req.kernel)
    name = _name(req)
    w = s.the_wallet()
    if w is None:
        raise cos.Problem('Connect your wallet first. The office makes a coworker\'s identity for one wallet.', 409)
    with s.lock:
        accounts = s._read('accounts.json', {})
        accounts[name] = w.operator(name, make=True).principal.to_text()
        s._write('accounts.json', accounts)
    s.forget()
    card, _ = _card(s, name)
    return {'coworker': card}


def _limits(req):
    """Limits are the owner's. Nothing changes here: this says exactly what the owner does."""
    s = _state(req.kernel)
    name = _name(req)
    card, _ = _card(s, name)
    if card.get('state') in ('no_account', 'waiting_for_you'):
        raise cos.Problem(card.get('why') or '%s has no wallet yet.' % name, 409)
    try:
        view = s.the_wallet().view(card['name'])
    except cw.WalletError as e:
        raise cos.Problem(str(e), 502)
    token = str(req.body.get('token') or '')
    tok = next((t for t in view['tokens'] if token.lower() in (t['id'].lower(), t['symbol'].lower())), None)
    if tok is None:
        raise cos.Problem('%s is not a token this wallet holds.' % (token or 'That'), 400)
    try:
        each, day = cw.to_raw(req.body.get('per_payment'), tok['decimals']), cw.to_raw(req.body.get('per_day'), tok['decimals'])
    except cw.WalletError as e:
        raise cos.Problem(str(e), 400)
    if each > day:
        raise cos.Problem('One payment cannot be more than the whole day\'s limit.', 400)
    rows = {l['token']: (int(l['per_payment']), int(l['per_day'])) for l in view['coworkers'][0]['limits']}
    rows[tok['id']] = (each, day)
    args = '(%s, vec { %s })' % (_text(card['name']), '; '.join(
        'record { token = %s; per_payment = %d : nat; per_day = %d : nat }' % (_text(t), a, b) for t, (a, b) in rows.items()))
    return {'step': {'title': 'Change %s\'s limit for %s' % (card['name'], tok['symbol']),
                     'text': 'Limits live in your wallet, and only its owner can change them. This office cannot, and neither can %s. '
                             'Run this in your own terminal, signed in as the wallet\'s owner. It sets %s to %s a payment and %s a day, and keeps %s\'s other limits as they are.'
                             % (card['name'], tok['symbol'], cw.units(each, tok['decimals']), cw.units(day, tok['decimals']), card['name']),
                     'command': s.command('set_limits', args),
                     'after': 'The new limit shows here as soon as your wallet has it.'}}


def _freeze(req):
    """The brake. The office may pull it; only the owner can release it."""
    s = _state(req.kernel)
    name = _name(req)
    card, _ = _card(s, name)
    if card.get('state') in ('no_account', 'waiting_for_you'):
        raise cos.Problem(card.get('why') or '%s has no wallet yet.' % name, 409)
    try:
        s.the_wallet().freeze(card['name'])
    except cw.WalletError as e:
        raise cos.Problem(str(e), 502)
    req.kernel.emit('wallet.frozen', '%s\'s wallet is frozen. Nothing can leave it until you unfreeze it.' % card['name'],
                    coworker=card['name'], notify=True, app='wallets', tone='warn')
    s.forget()
    card, _ = _card(s, name)
    return {'coworker': card}


def _about(req):
    s = _state(req.kernel)
    return {'wallet': {'connected': bool(s.address()), 'can_read': cw.available(), 'network': 'test' if s.test_network() else 'ic'},
            'online': {'through': s.online.through(), 'tool': s.online.tool()},
            'desk': importlib.util.find_spec('desk') is not None, 'links': LINKS, 'holds': HOLDS}


# -- for the Build place (cos/build.py) ----------------------------------------
def app_of(kernel, folder):
    """The id this folder's app has under /cos/chain/online, or ''."""
    return _state(kernel).online.app_of(folder)


def new_app(kernel, name, files):
    """Make an app from {path: text}. -> its folder"""
    return _state(kernel).online.new_app(name, files)


def mount(kernel):
    s = _states[id(kernel)] = State(kernel)

    def with_kernel(fn):
        def run(req):
            req.kernel = kernel
            return fn(req)
        return run

    kernel.route('GET', '/cos/chain', with_kernel(_about))
    kernel.route('GET', '/cos/chain/wallets', lambda req: wallets(kernel, fresh=bool(req.query.get('fresh'))))
    kernel.route('POST', '/cos/chain/wallets/connect', with_kernel(_connect))
    kernel.route('POST', '/cos/chain/wallets/disconnect', with_kernel(_disconnect))
    kernel.route('POST', '/cos/chain/wallets/<coworker>/account', with_kernel(_account))
    kernel.route('POST', '/cos/chain/wallets/<coworker>/pay', with_kernel(_pay_route))
    kernel.route('POST', '/cos/chain/wallets/<coworker>/limits', with_kernel(_limits))
    kernel.route('POST', '/cos/chain/wallets/<coworker>/freeze', with_kernel(_freeze))
    kernel.route('GET', '/cos/chain/online', lambda req: dict(s.online.view(fresh=bool(req.query.get('fresh'))), links=LINKS))
    kernel.route('POST', '/cos/chain/online/<id>/put-online', lambda req: (202, {'app': s.online.put_online(req.params['id'])}))


def shutdown(kernel):
    s = _states.pop(id(kernel), None)
    if s is not None:
        s.online.stop()
