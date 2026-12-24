"""Talking to a member's coworker wallet on the Internet Computer.

The wallet is a canister of the member's own (obsidian-computer,
canisters/coworker_wallet). The member is its owner. This office is only ever
an *operator*: it holds one identity per coworker, made here, and the canister
lets that identity do two things for its own coworker: propose a payment, and
freeze. Limits, lists, approvals and withdrawals belong to the owner, whose
key is never on this computer. So this file can ask, and cannot decide.

Everything here is reading the canister and shaping what it says for the
screen. Standard library only; the Internet Computer is reached through the
office's own `ic_agent.py`.
"""
import decimal
import json
import os
import re
import threading
import time
import urllib.request

try:                                    # the old office's client; absent in a bare test
    import ic_agent
except Exception:                       # noqa: BLE001
    ic_agent = None

MAINNET = 'https://icp-api.io'
_NAMES = ('Ok Err id to status created token counted settled kind note sent_at by_owner amount coworker '
          'Evm Icrc owner subaccount Failed Done Sent Sending Rejected Waiting Unknown Refused why reference hash '
          'Withdraw Approve Transfer n at by text coworkers dropped payments gate day_ends cycles tokens evm_rpc '
          'notes key_name frozen chains evm_address operator name destinations waiting limits removed label place '
          'on per_payment per_day spent_today decimals stock symbol Erc20 EvmNative contract chain ledger rpc '
          'max_gas_price token_gas send_gas EthSepolia BaseMainnet Custom OptimismMainnet ArbitrumOne EthMainnet').split()
_PRINCIPAL = re.compile(r'^[a-z0-9]{5}(-[a-z0-9]{3,5}){1,10}$')
_EVM = re.compile(r'^0x[0-9a-fA-F]{40}$')

_PLACE = ('variant', [('Evm', 'text'), ('Icrc', ('record', [('owner', 'principal'), ('subaccount', ('opt', 'blob'))]))])
_KIND = ('variant', [('Withdraw', None), ('Approve', None), ('Transfer', None)])
_REQUEST = ('record', [('to', _PLACE), ('token', 'text'), ('kind', _KIND), ('note', 'text'), ('amount', 'nat')])
_ACCOUNT = ('record', [('owner', 'principal'), ('subaccount', ('opt', 'blob'))])


class WalletError(Exception):
    """A sentence the person can read."""


class Unreachable(WalletError):
    """The Internet Computer did not answer. Nothing is known and nothing changed."""


def available():
    return ic_agent is not None


def is_principal(text):
    return bool(_PRINCIPAL.match(str(text or '')))


def _plain(v, by_hash):
    """Candid as the agent decodes it, with names for fields and text for principals and bytes."""
    if isinstance(v, dict):
        return {by_hash.get(k, k): _plain(x, by_hash) for k, x in v.items()}
    if isinstance(v, list):
        return [_plain(x, by_hash) for x in v]
    if isinstance(v, (bytes, bytearray)):
        return bytes(v).hex()
    if ic_agent is not None and isinstance(v, ic_agent.Principal):
        return v.to_text()
    return v


def units(raw, decimals):
    """150000000 at 8 decimals -> '1.5'. Exact, never a float."""
    raw, decimals = int(raw), int(decimals)
    if not decimals:
        return str(raw)
    whole, part = divmod(raw, 10 ** decimals)
    frac = str(part).rjust(decimals, '0').rstrip('0')
    return '%d.%s' % (whole, frac) if frac else str(whole)


def to_raw(amount, decimals):
    """'1.5' at 8 decimals -> 150000000. Refuses what the token cannot express."""
    try:
        d = decimal.Decimal(str(amount).strip().replace(',', ''))
    except (decimal.InvalidOperation, ValueError):
        raise WalletError('That is not an amount.')
    if not d.is_finite() or d <= 0:
        raise WalletError('An amount is more than nothing.')
    raw = d.scaleb(int(decimals))
    if raw != raw.to_integral_value():
        raise WalletError('That amount has more decimals than the token has.')
    return int(raw)


def number(raw, decimals):
    """For a meter on screen only. Money is never added up from these."""
    return float(units(raw, decimals))


class Wallet(object):
    """One member's wallet canister, as this office may see it."""

    def __init__(self, folder, canister, host=MAINNET):
        self.folder = str(folder)
        self.canister = canister
        self.host = (host or MAINNET).rstrip('/')
        self.by_hash = {ic_agent.field_hash(n): n for n in _NAMES} if ic_agent else {}
        self._lock = threading.Lock()
        self._agents = {}

    # -- the office's own identity for a coworker ----------------------------
    def _key_file(self, coworker):
        safe = re.sub(r'[^A-Za-z0-9_.-]', '_', coworker)[:60] or 'coworker'
        return os.path.join(self.folder, 'operators', safe + '.json')

    def has_operator(self, coworker):
        return os.path.isfile(self._key_file(coworker))

    def operator(self, coworker, make=False):
        """The office's identity for this coworker. It can propose and freeze, nothing else."""
        if not make and not self.has_operator(coworker):
            return None
        return ic_agent.Ed25519Identity.load_or_create(self._key_file(coworker))

    def operators(self):
        d = os.path.join(self.folder, 'operators')
        out = {}
        try:
            for n in sorted(os.listdir(d)):
                if n.endswith('.json'):
                    with open(os.path.join(d, n), encoding='utf-8') as f:
                        out[n[:-5]] = json.load(f).get('principal', '')
        except OSError:
            pass
        return out

    def _agent(self, coworker=''):
        with self._lock:
            a = self._agents.get(coworker)
            if a is None:
                ident = self.operator(coworker) if coworker else None
                a = self._agents[coworker] = ic_agent.Agent(self.host, ident, timeout=20)
            return a

    # -- calls ---------------------------------------------------------------
    def _call(self, coworker, method, types=(), args=(), query=False, canister=None):
        try:
            out = self._agent(coworker).call(canister or self.canister, method, types, args, None, query=query)
        except ic_agent.CanisterReject as e:
            raise WalletError('The wallet turned that down: %s' % str(e.message)[:200])
        except Exception:                                   # noqa: BLE001  (network, decoding)
            raise Unreachable('The wallet on the Internet Computer could not be reached. Nothing was changed.')
        return _plain(out[0] if out else None, self.by_hash)

    def _ok(self, coworker, method, types=(), args=(), query=False):
        out = self._call(coworker, method, types, args, query)
        if isinstance(out, dict) and 'Err' in out:
            raise WalletError(str(out['Err']))
        return out.get('Ok') if isinstance(out, dict) else out

    def view(self, coworker):
        """What the wallet shows this coworker's operator: the lists, and that coworker alone."""
        return self._ok(coworker, 'wallet', query=True)

    def payments(self, coworker, limit=25):
        return self._ok(coworker, 'payments', ('nat64', 'nat32'), (0, limit), query=True)

    def notes(self, coworker, after=0, limit=200):
        return self._ok(coworker, 'notes', ('nat64', 'nat32'), (after, limit), query=True)

    def propose(self, coworker, token, place, raw, note, approve=False):
        req = {'to': place, 'token': token, 'kind': 'Approve' if approve else 'Transfer', 'note': note[:200], 'amount': int(raw)}
        return self._ok(coworker, 'propose', (_REQUEST,), (req,))

    def freeze(self, coworker):
        return self._ok(coworker, 'freeze', (('opt', 'text'),), (coworker,))

    def evm_address(self, coworker):
        return self._ok(coworker, 'evm_address', ('text',), (coworker,))

    def settle(self, coworker, pid):
        return self._ok(coworker, 'settle', ('nat64',), (int(pid),))

    def balance(self, ledger, subaccount_hex):
        """Anyone may read a ledger. Asked as nobody."""
        acct = {'owner': self.canister, 'subaccount': bytes.fromhex(subaccount_hex)}
        return int(self._call('', 'icrc1_balance_of', (_ACCOUNT,), (acct,), query=True, canister=ledger))


# ── other chains: reading only, from the chain's public server ───────────────
def evm_balance(url, address, contract=''):
    """What an address holds, asked of one public server. For the screen only."""
    if not (_EVM.match(address) and url.startswith('https://')):
        return None
    if contract:
        body = {'method': 'eth_call', 'params': [{'to': contract, 'data': '0x70a08231' + address[2:].lower().rjust(64, '0')}, 'latest']}
    else:
        body = {'method': 'eth_getBalance', 'params': [address, 'latest']}
    body.update(jsonrpc='2.0', id=1)
    try:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json', 'User-Agent': 'CafresoHQ'})
        with urllib.request.urlopen(req, timeout=6) as r:
            out = json.loads(r.read(100000))
        return int(out['result'], 16)
    except Exception:                                       # noqa: BLE001
        return None


def chain_url(chain):
    """Where to read a chain's balances: the owner's own address for it, or the public one."""
    rpc = chain.get('rpc') or {}
    if 'Custom' in rpc:
        return (rpc['Custom'] or [''])[0]
    name = {'EthMainnet': 'ethereum', 'BaseMainnet': 'base', 'ArbitrumOne': 'arbitrum'}.get(next(iter(rpc), ''))
    if not name:
        return ''
    try:
        import os_chain
        return os_chain.server(name)
    except Exception:                                       # noqa: BLE001
        return ''


# ── shaping what the canister says for the screen ───────────────────────────
STATE = {'Done': 'paid', 'Sent': 'sent', 'Sending': 'sending', 'Waiting': 'waiting', 'Refused': 'refused',
         'Failed': 'failed', 'Rejected': 'said_no', 'Unknown': 'in_doubt'}


def place_text(place, destinations):
    """The owner's own name for a destination, or a short form of the address."""
    for d in destinations or []:
        if d.get('place') == place:
            return d.get('label') or 'a listed destination'
    if 'Evm' in place:
        a = place['Evm']
        return a[:8] + '…' + a[-4:]
    p = (place.get('Icrc') or {}).get('owner', '')
    return p[:11] + '…' if p else 'somewhere'


def payment_row(p, tokens, destinations):
    tok = tokens.get(p['token']) or {'symbol': p['token'], 'decimals': 0}
    kind, detail = next(iter(p['status'].items()))
    detail = detail or {}
    return {'id': p['id'], 'at': p['created'] // 1000000, 'coworker': p['coworker'], 'token': p['token'], 'symbol': tok['symbol'],
            'amount': number(p['amount'], tok['decimals']), 'amount_text': units(p['amount'], tok['decimals']),
            'to': place_text(p['to'], destinations), 'note': p.get('note', ''),
            'kind': next(iter(p['kind'])).lower(), 'state': STATE.get(kind, 'in_doubt'),
            'why': detail.get('why', ''), 'reference': detail.get('reference') or detail.get('hash') or '',
            'by_owner': bool(p.get('by_owner'))}


def card(view, payments, balances):
    """One coworker's wallet, for the Wallets app."""
    tokens = {t['id']: t for t in view['tokens']}
    c = view['coworkers'][0]
    limits = []
    for l in c['limits']:
        t = tokens.get(l['token']) or {'symbol': l['token'], 'decimals': 0, 'stock': False}
        limits.append({'token': l['token'], 'symbol': t['symbol'], 'stock': bool(t.get('stock')),
                       'per_payment': number(l['per_payment'], t['decimals']), 'per_day': number(l['per_day'], t['decimals']),
                       'spent_today': number(l['spent_today'], t['decimals'])})
    held = []
    for tid, raw in balances.items():
        t = tokens.get(tid)
        if t is not None:
            held.append({'token': tid, 'symbol': t['symbol'], 'stock': bool(t.get('stock')),
                         'amount': None if raw is None else number(raw, t['decimals']),
                         'amount_text': None if raw is None else units(raw, t['decimals'])})
    gate = view.get('gate') or {}
    return {'name': c['name'], 'state': 'frozen' if (c['frozen'] or view['frozen']) else 'ready',
            'frozen': bool(c['frozen'] or view['frozen']), 'evm_address': c.get('evm_address') or '',
            'account': c['subaccount'], 'limits': limits, 'holds': held,
            'may_hold': [l['symbol'] for l in limits if not l['stock'] or (gate.get('on') and l['token'] in (gate.get('tokens') or []))],
            'destinations': [{'label': d['label'], 'where': 'another chain' if 'Evm' in d['place'] else 'the Internet Computer'} for d in c['destinations']],
            'waiting': c['waiting'],
            'history': [payment_row(p, tokens, c['destinations']) for p in payments]}


def now_ms():
    return int(time.time() * 1000)
