#!/usr/bin/env python3
"""Fail when a CafresoHQ canister that members depend on is low on cycles.

On 2026-12-25 cafresohq_keys ran low and nobody could sign in. The first
warning was a member's error message: the cycles-monitor canister had stopped
reading weeks before, because it needs cycles of its own to look.

This check needs no key and spends no operator funds. It reads the public
`cycle_balance` query, and it asks for a sign-in pass anonymously: a healthy
canister refuses with "sign in", a frozen one with IC0207.
.github/workflows/cycles.yml runs it, and GitHub emails the owner when it fails.

Only canisters with a public `cycle_balance` are here. For the rest, a
controller runs scripts/check-canister-cycles.sh.

    python3 scripts/check_public_cycles.py
"""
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


def main(agent=None):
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
    for p in problems:
        print('::error::' + ' '.join(p.split()))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
