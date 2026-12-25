#!/usr/bin/env python3
"""scripts/check_public_cycles.py must fail, so that GitHub emails the owner,
while there is still time to top up. No network: a stand-in answers the calls.

    python3 scripts/test_low_cycles_raise_a_warning_before_sign_in_stops.py
"""
import contextlib
import datetime
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import check_public_cycles as cpc  # noqa: E402
from ic_agent import Agent, AgentError, CanisterReject, cbor_encode  # noqa: E402

IDS = {n: v['ic'] for n, v in json.loads((ROOT / 'canister_ids.json').read_text()).items()}
NAMES = {v: k for k, v in IDS.items()}
HEALTHY = CanisterReject(4, 'sign in with Internet Identity to mint an HQ session')
READINGS = json.loads((ROOT / 'scripts/canister_readings.json').read_text())
FIRST = min(READINGS, key=lambda c: READINGS[c]['read_again_by'])
DUE = datetime.date.fromisoformat(READINGS[FIRST]['read_again_by'])
FRESH = DUE - datetime.timedelta(days=cpc.NOTICE_DAYS + 1)
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (f'  — {str(detail)[:400]}' if not cond else ''))
    if not cond:
        FAILS.append(name)


class Stand:
    def __init__(self, sign_in=HEALTHY, drops=0, dry=None, **balances):
        self.balances = {**{n: 10 ** 13 for n in cpc.WATCHED}, **balances}
        self.sign_in, self.drops, self.dry = sign_in, drops, dry

    def call(self, canister, method, ret_types=None, query=False):
        if self.drops:
            self.drops -= 1
            raise AgentError('connection reset')
        if method == 'mintHqSession':
            if self.sign_in is None:
                return b'v1.pass'
            raise self.sign_in
        if method == cpc.NO_SUCH_METHOD:
            if canister == self.dry:
                raise CanisterReject(2, f'Canister {canister} is out of cycles', 'IC0207')
            raise CanisterReject(5, f'Canister {canister} has no update method', 'IC0536')
        assert method == 'cycle_balance' and query
        return [self.balances[NAMES[canister]]]


def run(stand, today=FRESH):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = cpc.main(stand, today)
    return rc, out.getvalue()


def main():
    print('low cycles raise a warning before sign-in stops')
    pause, cpc.time.sleep = cpc.time.sleep, lambda _s: None
    try:
        rc, out = run(Stand())
        check('plenty of cycles and a working sign-in pass', rc == 0 and '::error::' not in out, out)
        for name, (floor, _) in cpc.WATCHED.items():
            rc, out = run(Stand(**{name: floor - 1}))
            check(f'{name} below its line fails and says how to top it up',
                  rc == 1 and out.count('::error::') == 1 and f'top-up {IDS[name]}' in out, out)
        frozen = CanisterReject(2, f"Canister {IDS['cafresohq_keys']} is out of cycles")
        rc, out = run(Stand(sign_in=frozen))
        check('a frozen sign-in canister fails even if its balance looks fine', rc == 1 and 'out of cycles' in out, out)
        rc, out = run(Stand(sign_in=None))
        check('a pass given without signing in fails', rc == 1, out)
        rc, out = run(Stand(drops=2))
        check('a short network failure is asked again', rc == 0, out)
        rc, out = run(Stand(drops=99))
        check('no answer at all is a failure, never a pass', rc == 1, out)
        rc, out = run(Stand(dry=FIRST))
        check('a canister with no public balance that has run dry fails',
              rc == 1 and out.count('::error::') == 1 and f'({FIRST}) has stopped' in out, out)
        rc, out = run(Stand(), DUE - datetime.timedelta(days=cpc.NOTICE_DAYS))
        check('an old reading fails two weeks before its date, and names the canister',
              rc == 1 and READINGS[FIRST]['name'] in out.split('::error::', 1)[-1], out)
    finally:
        cpc.time.sleep = pause

    agent = Agent()
    agent._post = lambda path, body: (200, cbor_encode(
        {'reject_code': 2, 'reject_message': 'Canister x is out of cycles', 'error_code': 'IC0207'}))
    try:
        agent.update(FIRST, 'anything', max_wait=0)
        got = 'a reply'
    except CanisterReject as e:
        got = e.error_code
    except AgentError as e:
        got = str(e)
    check('ic_agent reports a call refused at the door, instead of waiting for a reply', got == 'IC0207', got)

    src = (ROOT / 'src/cafresohq_keys/main.mo').read_text()

    def const(name):
        return int(re.search(rf'let {name} : Nat = ([\d_]+);', src).group(1).replace('_', ''))
    stops = const('SIGN_IN_RESERVE') + const('VETKD_CALL_CYCLES')
    check('the keys warning comes at least 5 unlocks before vaults stop opening',
          cpc.WATCHED['cafresohq_keys'][0] >= stops + 5 * const('VETKD_CALL_CYCLES'))
    wf = (ROOT / '.github/workflows/cycles.yml').read_text()
    check('the workflow runs it on a schedule', 'schedule:' in wf and 'python3 scripts/check_public_cycles.py' in wf)

    if FAILS:
        print(f'{len(FAILS)} FAILED')
        return 1
    print('OK')
    return 0


if __name__ == '__main__':
    sys.exit(main())
