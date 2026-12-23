"""Looking things up on public blockchains. Reading only.

Nothing here holds a key, signs, or sends money: a coworker pays from its HQ
wallet, where the person approves each payment. Balances, transactions and
canisters are public, so looking needs no question first. The address asked
about does go to the network's public server, listed in SERVERS.

Answers come from one public server each and are not checked against the
chain's own proofs, so do not use them to decide that a payment has settled.

Standard library only.
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

import ic_agent

SERVERS = {
    'icp': 'https://icp-api.io',
    'bitcoin': 'https://mempool.space/api',
    'ethereum': 'https://ethereum-rpc.publicnode.com',
    'base': 'https://base-rpc.publicnode.com',
    'arbitrum': 'https://arbitrum-one-rpc.publicnode.com',
}
LEDGERS = {     # the names the rest of Cafreso uses for them
    'ICP': 'ryjl3-tyaaa-aaaaa-aaaba-cai', 'CF': '3pzpy-yiaaa-aaaap-an6uq-cai',
    'ckBTC': 'mxzaz-hqaaa-aaaar-qaada-cai', 'ckETH': 'ss2fx-dyaaa-aaaar-qacoq-cai',
    'ckUSDC': 'xevnm-gaaaa-aaaar-qafnq-cai', 'ckUSDT': 'cngnf-vqaaa-aaaar-qag4q-cai',
    'ckUNI': 'ilzky-ayaaa-aaaar-qahha-cai', 'ckBAT': 'j7x7x-syaaa-aaaar-qcbea-cai',
    'sGLDT': 'i2s4q-syaaa-aaaan-qz4sq-cai',
}
KINDS = ('balance', 'transaction', 'canister')
_EVM = re.compile(r'0x[0-9a-fA-F]{40}')
_HASH = re.compile(r'(0x)?[0-9a-fA-F]{64}')
_BTC = re.compile(r'bc1[02-9ac-hj-np-z]{11,87}|[13][1-9A-HJ-NP-Za-km-z]{25,34}')
_ACCOUNT = ('record', [('owner', 'principal'), ('subaccount', ('opt', 'blob'))])


class Unknown(Exception):
    """A plain sentence: why there is no answer."""


def server(network):
    return os.environ.get(f'CAFRESOHQ_CHAIN_{network.upper()}', SERVERS[network]).rstrip('/')


def _amount(units, decimals):
    whole = str(int(units)).rjust(decimals + 1, '0')
    cut = len(whole) - decimals
    return (whole[:cut] + '.' + whole[cut:]).rstrip('0').rstrip('.') if decimals else whole


def _fetch(url, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', 'User-Agent': 'CafresoHQ'})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read(4_000_000))
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            raise Unknown('that network has nothing under it')
        raise Unknown(f'the network\'s server answered {e.code}')
    except (OSError, ValueError):
        raise Unknown('the network\'s server is not answering')


# ── Internet Computer ───────────────────────────────────────────────────────
def _principal(text):
    try:
        return ic_agent.Principal.from_text(text)
    except ValueError:
        raise Unknown('that is not an Internet Computer principal or canister id')


def _icp(what, address, token):
    agent = ic_agent.Agent(server('icp'), timeout=20)
    who = _principal(address)
    try:
        if what == 'canister':
            tree = agent.read_state(who, [[b'canister', who.raw, b'module_hash'],
                                          [b'canister', who.raw, b'controllers']])['tree']
            code = ic_agent.lookup_path(tree, [b'canister', who.raw, b'module_hash'])
            held = ic_agent.lookup_path(tree, [b'canister', who.raw, b'controllers'])
            if code is None and held is None:
                raise Unknown('there is no canister under that id')
            names = [ic_agent.Principal(bytes(p)).to_text() for p in _untag(ic_agent.cbor_decode(bytes(held)))] if held else []
            return '\n'.join([f'Canister {who}', f'Code: {bytes(code).hex() if code else "none installed"}',
                              'Controllers: ' + (', '.join(names) or 'none, so nobody can change it')])
        ledger = {k.lower(): v for k, v in LEDGERS.items()}.get((token or 'ICP').lower(), token)
        _principal(ledger)
        units, = agent.call(ledger, 'icrc1_balance_of', [_ACCOUNT],
                            [{'owner': who, 'subaccount': None}], ['nat'], query=True)
        decimals, = agent.call(ledger, 'icrc1_decimals', ret_types=['nat8'], query=True)
        symbol, = agent.call(ledger, 'icrc1_symbol', ret_types=['text'], query=True)
    except ic_agent.CanisterReject:
        raise Unknown('that canister does not answer such questions; check the id')
    except (ic_agent.AgentError, ValueError, KeyError):
        raise Unknown('the Internet Computer did not answer; the id may be wrong, or the network out of reach')
    return f'{who} holds {_amount(units, decimals)} {symbol} (ledger {ledger})'


def _untag(v):
    return getattr(v, 'value', v)


# ── Ethereum and the networks like it ───────────────────────────────────────
def _rpc(network, method, *params):
    out = _fetch(server(network), {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': list(params)})
    if not isinstance(out, dict) or 'result' not in out:
        raise Unknown('the network did not accept that question')
    return out['result']


def _evm(network, what, address, token):
    if what == 'transaction':
        if not _HASH.fullmatch(address):
            raise Unknown('a transaction is 0x and 64 letters and numbers')
        h = '0x' + address.removeprefix('0x')
        tx, done = _rpc(network, 'eth_getTransactionByHash', h), _rpc(network, 'eth_getTransactionReceipt', h)
        if not tx:
            raise Unknown('that server has no such transaction; it may be wrong, or too old for the server to keep')
        state = 'waiting' if not done else 'succeeded' if done.get('status') == '0x1' else 'failed'
        return '\n'.join([f'Transaction {h}', f'State: {state}', f'From: {tx["from"]}',
                          f'To: {tx.get("to") or "a new contract, " + str((done or {}).get("contractAddress"))}',
                          f'Amount: {_amount(int(tx["value"], 16), 18)} ETH'])
    if not _EVM.fullmatch(address):
        raise Unknown('an address here is 0x and 40 letters and numbers')
    if not token or token.upper() == 'ETH':
        wei = int(_rpc(network, 'eth_getBalance', address, 'latest'), 16)
        code = _rpc(network, 'eth_getCode', address, 'latest')
        # 0xef0100 marks an ordinary wallet that borrows a contract's code (EIP-7702).
        contract = len(code) > 2 and not code.lower().startswith('0xef0100')
        return f'{address} holds {_amount(wei, 18)} ETH on {network}' + (' (this is a contract)' if contract else '')
    if not _EVM.fullmatch(token):
        raise Unknown('for a token on this network, give its contract address')
    ask = lambda data: _rpc(network, 'eth_call', {'to': token, 'data': data}, 'latest')
    units = ask('0x70a08231' + address[2:].lower().rjust(64, '0'))
    if len(units) < 3:
        raise Unknown('there is no token at that contract address')
    raw = bytes.fromhex(ask('0x95d89b41')[2:])
    name = raw[64:64 + int.from_bytes(raw[32:64], 'big')] if len(raw) > 64 else raw.rstrip(b'\0')
    name = ''.join(c for c in name.decode('utf-8', 'replace') if c.isprintable())[:20]
    return f'{address} holds {_amount(int(units, 16), int(ask("0x313ce567"), 16))} {name} on {network}, by the token\'s own account'


# ── Bitcoin ─────────────────────────────────────────────────────────────────
def _bitcoin(what, address, _token):
    if what == 'transaction':
        if not _HASH.fullmatch(address) or address.startswith('0x'):
            raise Unknown('a Bitcoin transaction is 64 letters and numbers')
        tx = _fetch(f'{server("bitcoin")}/tx/{address}')
        state = tx.get('status') or {}
        return '\n'.join([f'Transaction {address}',
                          f'State: {"in block " + str(state.get("block_height")) if state.get("confirmed") else "waiting"}',
                          f'Pays out: {_amount(sum(o["value"] for o in tx["vout"]), 8)} BTC, fee {_amount(tx["fee"], 8)} BTC'])
    if not _BTC.fullmatch(address):
        raise Unknown('that is not a Bitcoin address')
    a = _fetch(f'{server("bitcoin")}/address/{address}')
    held = lambda s: s['funded_txo_sum'] - s['spent_txo_sum']
    coming = held(a['mempool_stats'])
    return f'{address} holds {_amount(held(a["chain_stats"]), 8)} BTC' + (
        f', with {"-" if coming < 0 else "+"}{_amount(abs(coming), 8)} BTC waiting' if coming else '')


def lookup(network, what, address, token=''):
    address, token = address.strip(), token.strip()
    if what == 'canister' and network != 'icp' or what == 'transaction' and network == 'icp':
        raise Unknown(f'{network} has no {what} lookup here')
    try:
        return {'icp': _icp, 'bitcoin': _bitcoin}.get(
            network, lambda *a: _evm(network, *a))(what, address, token)
    except (KeyError, TypeError, ValueError, IndexError):
        raise Unknown('the network\'s answer made no sense')
