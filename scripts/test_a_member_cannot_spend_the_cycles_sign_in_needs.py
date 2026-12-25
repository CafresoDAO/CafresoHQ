#!/usr/bin/env python3
"""Opening a vault costs the keys canister ~26 B cycles. On 2026-12-25 those
unlocks spent it down to 68 B, mintHqSession failed with IC0207, and nobody
could sign in to CafresoHQ.

On a real replica, with a stand-in for the vetKD system API (dfx 0.24.3 has none):

  * a member gets 12 unlocks in 24 hours, and the 13th is refused in plain words;
  * another member is not affected;
  * calls sent together cannot pass the limit;
  * an unlock that failed is not counted;
  * unlocks come back when the day has passed;
  * when cycles are low the vault is refused, but sign-in still works;
  * the session secret survives the upgrade.

Throwaway local replica (PocketIC, which also runs where IPv6 is off) on port 4989. Skipped without dfx, and under GitHub
Actions unless CAFRESOHQ_REPLICA=1.

    python3 scripts/test_a_member_cannot_spend_the_cycles_sign_in_needs.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src' / 'cafresohq_keys'
PORT = 4989
LIMIT = 12
COST = 26_153_846_153
FAILS = []

MOCK = '''
import Cycles "mo:base/ExperimentalCycles";
import Error "mo:base/Error";
actor {
  var broken = false;
  public func setBroken(b : Bool) : async () { broken := b };
  public func vetkd_derive_key(_ : { input : Blob; context : Blob;
      key_id : { curve : { #bls12_381_g2 }; name : Text }; transport_public_key : Blob })
      : async { encrypted_key : Blob } {
    if (broken) { throw Error.reject("vetKD is down") };
    ignore Cycles.accept<system>(Cycles.available());
    { encrypted_key = "key" }
  };
  public func vetkd_public_key(_ : { canister_id : ?Principal; context : Blob;
      key_id : { curve : { #bls12_381_g2 }; name : Text } }) : async { public_key : Blob } {
    { public_key = "pk" }
  };
}
'''


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)[:500]) if not cond else ''))
    if not cond:
        FAILS.append(name)


def swap(src, old, new):
    assert src.count(old) == 1, f'expected exactly one {old!r} in main.mo'
    return src.replace(old, new)


def main():
    print('a member cannot spend the cycles sign-in needs')
    if not shutil.which('dfx'):
        print('  skipped: dfx is not on PATH')
        return 0
    if os.environ.get('GITHUB_ACTIONS') and os.environ.get('CAFRESOHQ_REPLICA') != '1':
        print('  skipped under GITHUB_ACTIONS (set CAFRESOHQ_REPLICA=1 to run the replica here)')
        return 0
    tmp = Path(tempfile.mkdtemp(prefix='hq-unlocks-'))
    env = dict(os.environ, DFX_VERSION='0.24.3', DFX_WARNING='-mainnet_plaintext_identity')

    def dfx(*args, who=None, timeout=300):
        cmd = ['dfx', *args] + (['--identity', who] if who else [])
        r = subprocess.run(cmd, cwd=tmp, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout + r.stderr).strip()

    def call(method, arg='()', who='unl_a', canister='keys'):
        return dfx('canister', 'call', canister, method, arg, '--output', 'idl', who=who)

    def unlock(who='unl_a'):
        return call('vault_encrypted_key', '(blob "transport")', who)

    (tmp / 'dfx.json').write_text(json.dumps({
        'version': 1,
        'canisters': {'keys': {'type': 'motoko', 'main': 'keys/main.mo'}, 'mock': {'type': 'motoko', 'main': 'mock.mo'}},
        'networks': {'local': {'bind': f'127.0.0.1:{PORT}', 'type': 'ephemeral'}},
    }))
    (tmp / 'mock.mo').write_text(MOCK)
    shutil.copytree(SRC, tmp / 'keys')

    try:
        for i in ('unl_owner', 'unl_a', 'unl_b', 'unl_c'):
            dfx('identity', 'new', i, '--storage-mode', 'plaintext', '--force')
        with open(tmp / 'replica.log', 'w') as fh:
            r = subprocess.run(['dfx', 'start', '--clean', '--background', '--pocketic'], cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                               stdout=fh, stderr=subprocess.STDOUT, timeout=300)
        check('the replica starts', r.returncode == 0)
        ok, out = dfx('deploy', 'mock', who='unl_owner', timeout=600)
        check('the vetKD stand-in deploys', ok, out[-400:])
        mock_id = dfx('canister', 'id', 'mock')[1]
        owner = dfx('identity', 'get-principal', who='unl_owner')[1]
        real = swap((SRC / 'main.mo').read_text(), 'actor "aaaaa-aa"', f'actor "{mock_id}"')
        real = swap(real, 'tzw3r-vl6w2-4gbq6-4kxdl-cqq35-q2kji-t34ph-pqyhj-4enus-dpe53-sqe', owner)

        def deploy(src):
            (tmp / 'keys/main.mo').write_text(src)
            ok, out = dfx('deploy', 'keys', '--yes', who='unl_owner', timeout=600)
            check('the keys canister deploys', ok, out[-400:])

        deploy(real)
        ok, out = call('setHqSessionSecret', '("%s")' % ('ab' * 32), 'unl_owner')
        check('the session secret is set', ok, out)

        call('setBroken', '(true)', canister='mock')
        ok, out = unlock()
        check('a failed unlock reports the failure', not ok and 'vetKD is down' in out, out)
        call('setBroken', '(false)', canister='mock')
        got = [unlock() for _ in range(LIMIT)]
        check(f'...and does not count: {LIMIT} unlocks still work after it', all(o for o, _ in got), got[-1][1])
        ok, out = unlock()
        check('the next one is refused in plain words', not ok and
              'You have opened your vault 12 times in the last 24 hours' in out and 'Try again in 24 hours' in out, out)
        ok, out = unlock('unl_b')
        check('another member can still open theirs', ok, out)

        with ThreadPoolExecutor(LIMIT + 6) as pool:
            got = list(pool.map(lambda _: unlock('unl_c'), range(LIMIT + 6)))
        check('calls sent together cannot pass the limit', sum(o for o, _ in got) == LIMIT, [o for o, _ in got])

        deploy(swap(real, 'let DAY_NS : Int = 86_400_000_000_000;', 'let DAY_NS : Int = 40_000_000_000;'))
        ok, out = call('hqSessionConfigured')
        check('the session secret survives the upgrade', ok and 'true' in out, out)
        with ThreadPoolExecutor(LIMIT) as pool:
            got = list(pool.map(lambda _: unlock(), range(LIMIT)))
        ok, out = unlock()
        check('the limit applies after an upgrade too', all(o for o, _ in got) and not ok and '1 minute.' in out, out)
        time.sleep(42)
        ok, out = unlock()
        check('unlocks come back when the day has passed', ok, out)

        bal = int(''.join(c for c in call('cycle_balance')[1].split(':')[0] if c.isdigit()))
        deploy(swap(real, 'let SIGN_IN_RESERVE : Nat = 100_000_000_000;', f'let SIGN_IN_RESERVE : Nat = {bal - COST // 2};'))
        ok, out = unlock()
        check('with cycles low, the vault is refused', not ok and "can't be opened right now" in out, out)
        ok, out = call('mintHqSession')
        check('...and sign-in still works', ok and 'v1.' in out, out)
    finally:
        dfx('stop')
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILS:
        print(f'{len(FAILS)} FAILED')
        return 1
    print('OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
