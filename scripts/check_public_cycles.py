#!/usr/bin/env python3
"""Fail when a CafresoHQ canister that members depend on is low on cycles.

On 2026-12-25 cafresohq_keys ran low and nobody could sign in. The first
warning was a member's error message: the cycles-monitor canister had stopped
reading weeks before, because it needs cycles of its own to look.

This check needs no key and spends no operator funds. It reads the public
`cycle_balance` query, and it asks for a sign-in pass anonymously: a healthy
canister refuses with "sign in", a frozen one with IC0207.
.github/workflows/cycles.yml runs it, and GitHub emails the owner when it fails.

Most Cafreso canisters do not publish a balance. For those listed in
scripts/canister_readings.json it checks two things:

  * the canister still takes calls. Calling a method that does not exist costs
    nothing: a live canister says so, a dry or erased one answers IC0207 or
    IC0537. This catches an outage, not a low balance.
  * a controller has read the balance recently enough. `read_again_by` is half
    the days left at idle use, and at most 180 days, because real use is faster.
    After a top-up, run `dfx canister status` and move the date.

    python3 scripts/check_public_cycles.py
"""
import datetime
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ic_agent import Agent, CanisterReject  # noqa: E402

HOST = 'https://icp-api.io'
B = 1_000_000_000

# Warn below this many cycles, and what stops if nobody tops up.
WATCHED = {
    # Vaults stop opening below ~126 B, at ~26 B an unlock (main.mo SIGN_IN_RESERVE).
    'cafresohq_keys': (300 * B, 'vaults stop opening, then sign-in stops'),
    'cafresohq_state': (150 * B, "members' saved work stops syncing"),
    'cafresohq_market': (500 * B, 'the hiring hall stops, with escrow inside'),
}


def steady(ask, tries=3, pause=5.0):
    """Ask again when the network fails. A canister's own refusal is an answer."""
    for left in range(tries - 1, -1, -1):
        try:
            return ask()
        except CanisterReject:
            raise
        except Exception:
            if not left:
                raise
            time.sleep(pause)


def judge(name, balance):
    """A warning, or None when there is enough."""
    floor, effect = WATCHED[name]
    if balance >= floor:
        return None
    return f'{name} has {balance / B:,.0f} B cycles, below {floor / B:,.0f} B. If it runs out, {effect}.'


def sign_in_answers(agent, canister):
    """None when the keys canister still takes sign-in calls, else what it said."""
    try:
        steady(lambda: agent.call(canister, 'mintHqSession'))
    except Exception as e:  # the healthy answer is a refusal, so it arrives here
        said = str(e)
        return None if 'sign in with Internet Identity' in said else said
    return 'it gave a pass to a caller who had not signed in'


STOPPED = ('out of cycles', 'no wasm module', 'IC0207', 'IC0537')
NO_SUCH_METHOD = 'cafreso_cycles_check'
NOTICE_DAYS = 14


def takes_calls(agent, canister):
    """None when the canister is up, else what it said."""
    try:
        steady(lambda: agent.call(canister, NO_SUCH_METHOD))
    except CanisterReject as e:
        said = f'{e.error_code or ""} {e}'
        return said.strip() if any(s.lower() in said.lower() for s in STOPPED) else None
    except Exception as e:
        return f'no answer: {e}'
    return None


def main(agent=None, today=None):
    today = today or datetime.date.today()
    agent = agent or Agent(HOST)
    ids = {n: v['ic'] for n, v in json.loads((ROOT / 'canister_ids.json').read_text()).items()}
    problems = []
    for name in WATCHED:
        try:
            balance = steady(lambda: agent.call(ids[name], 'cycle_balance', ret_types=['nat'], query=True))[0]
        except Exception as e:
            problems.append(f"{name} ({ids[name]}) did not give its balance: {e}")
            continue
        warning = judge(name, balance)
        print(f'{"LOW " if warning else "ok  "} {name} ({ids[name]}): {balance / B:,.1f} B cycles')
        if warning:
            problems.append(f'{warning} Top it up: dfx ledger top-up {ids[name]} --amount <ICP> --network ic')
    said = sign_in_answers(agent, ids['cafresohq_keys'])
    print('ok   sign-in answers' if said is None else f'DOWN sign-in: {said}')
    if said is not None:
        problems.append(f'Sign-in is not working: {said}')
    for cid, c in json.loads((ROOT / 'scripts' / 'canister_readings.json').read_text()).items():
        down = takes_calls(agent, cid)
        due = datetime.date.fromisoformat(c['read_again_by'])
        late = today >= due - datetime.timedelta(days=NOTICE_DAYS)
        print(f"{'DOWN' if down else 'READ' if late else 'ok  '} {c['name']} ({cid}): read its balance by {due}")
        if down:
            problems.append(f"{c['name']} ({cid}) has stopped: {down}")
        elif late:
            problems.append(f"{c['name']} ({cid}) may be getting low. Read its balance by {due} with dfx canister "
                            'status, top it up if needed, then move its date in scripts/canister_readings.json')
    for p in problems:
        print('::error::' + ' '.join(p.split()))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
