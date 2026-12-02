#!/usr/bin/env python3
"""A factory project holds more than one canister (a backend, a frontend, a
helper), on a real replica.

Starts from the cf_factory that is live today (scripts/replica_harness/factory/
live_main_2026_11_28.mo, a pinned copy), makes a project and installs into it,
then upgrades to src/cf_factory/main.mo and checks that the project and every
old call are unchanged. Then the agent adds canisters to the project by role,
installs, upgrades, rolls back, confirms, tops up and reads each one, inside
the same budget and with the same controllers.

Throwaway local replica on port 4986. Skipped without dfx, and under GitHub
Actions unless CAFRESOHQ_REPLICA=1.

    python3 scripts/test_a_project_holds_more_than_one_canister.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 4986
DFX_VERSION = os.environ.get('CAFRESOHQ_STATE_DFX', '0.24.3')
FAILS = []
IDS = ['fmc_owner', 'fmc_agent', 'fmc_stranger']
T = 1_000_000_000_000
LIVE = 'scripts/replica_harness/factory/live_main_2026_11_28.mo'
ARGS = (f'minCreateCycles = {T // 2} : nat; minUpgradeCycles = {T // 10} : nat; '
        f'reserveCycles = {T // 2} : nat; opFeeCycles = 1_000_000_000 : nat; pay = null')


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (('  — ' + str(detail)[:500]) if not cond else ''))
    if not cond:
        FAILS.append(name)


def blob(b: bytes) -> str:
    return 'blob "' + ''.join('\\%02x' % x for x in b) + '"'


def used(out):
    m = re.search(r'used = ([\d_]+)', out)
    return int(m.group(1).replace('_', '')) if m else -1


class Replica:
    def __init__(self, tmp):
        self.tmp = tmp
        self.env = dict(os.environ, DFX_VERSION=DFX_VERSION, DFX_WARNING='-mainnet_plaintext_identity')

    def dfx(self, *args, identity=None, timeout=300):
        cmd = ['dfx', *args] + (['--identity', identity] if identity else [])
        return subprocess.run(cmd, cwd=self.tmp, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)

    def call(self, who, canister, method, arg='()', query=False, extra=()):
        a = ['canister', 'call', canister, method, arg, '--output', 'idl', *extra] + (['--query'] if query else [])
        r = self.dfx(*a, identity=who)
        return (r.returncode == 0, (r.stdout + r.stderr).strip())

    def call_file(self, who, canister, method, argfile):
        r = self.dfx('canister', 'call', canister, method, '--argument-file', argfile, '--output', 'idl', identity=who)
        return (r.returncode == 0, (r.stdout + r.stderr).strip())

    def principal(self, who):
        return self.dfx('identity', 'get-principal', identity=who).stdout.strip()


def project(tmp, factory_main):
    (Path(tmp) / 'dfx.json').write_text(json.dumps({
        'version': 1,
        'canisters': {'cf_factory': {'type': 'motoko', 'main': factory_main}},
        'defaults': {'build': {'args': '', 'packtool': ''}},
        'networks': {'local': {'bind': f'127.0.0.1:{PORT}', 'type': 'ephemeral'}},
    }))


def main():
    print('a factory project holds more than one canister, on a real replica')
    if not shutil.which('dfx'):
        print('  skipped: dfx is not on PATH')
        return 0
    if os.environ.get('GITHUB_ACTIONS') and os.environ.get('CAFRESOHQ_REPLICA') != '1':
        print('  skipped under GITHUB_ACTIONS (set CAFRESOHQ_REPLICA=1 to run the replica here)')
        return 0
    tmp = tempfile.mkdtemp(prefix='hq-multi-')
    (Path(tmp) / 'src').symlink_to(ROOT / 'src')
    (Path(tmp) / 'harness').symlink_to(ROOT / 'scripts/replica_harness')
    project(tmp, 'harness/factory/' + Path(LIVE).name)
    rep = Replica(tmp)
    try:
        cache = rep.dfx('cache', 'show').stdout.strip()
        moc = [f'{cache}/moc', '--package', 'base', f'{cache}/base']
        # ── the stored data of the live factory still fits the new one ──
        for name, src in (('old', LIVE), ('new', 'src/cf_factory/main.mo')):
            subprocess.run(moc + ['--stable-types', str(ROOT / src), '-o', str(Path(tmp) / f'{name}.wasm')],
                           capture_output=True, text=True)
        r = subprocess.run(moc + ['--stable-compatible', str(Path(tmp) / 'old.most'), str(Path(tmp) / 'new.most')],
                           capture_output=True, text=True)
        check("the new factory can read the live factory's stored data (moc --stable-compatible)",
              r.returncode == 0 and (Path(tmp) / 'new.most').exists(), r.stderr)
        old_most = (Path(tmp) / 'old.most').read_text() if (Path(tmp) / 'old.most').exists() else ''
        new_most = (Path(tmp) / 'new.most').read_text() if (Path(tmp) / 'new.most').exists() else ''
        old_project = re.search(r'type Project =\s*\{[^}]*\}', old_most)
        new_project = re.search(r'type Project =\s*\{[^}]*\}', new_most)
        check('...and the stored Project record is exactly as it was (no field dropped or retyped)',
              old_project and new_project and old_project.group(0) == new_project.group(0), (old_project, new_project))

        wasm = {}
        for v in ('v1', 'v2'):
            out = Path(tmp) / f'{v}.wasm'
            r = subprocess.run(moc + [str(ROOT / 'scripts/replica_harness/factory' / f'{v}.mo'), '-o', str(out)],
                               capture_output=True, text=True)
            check(f'{v} compiles', r.returncode == 0, r.stderr)
            wasm[v] = out.read_bytes() if out.exists() else b''

        for i in IDS:
            rep.dfx('identity', 'new', i, '--storage-mode', 'plaintext', '--force')
        with open(Path(tmp) / 'replica.log', 'w') as fh:
            r = subprocess.run(['dfx', 'start', '--clean', '--background'], cwd=tmp, env=rep.env,
                               stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, timeout=300)
        check('the replica starts', r.returncode == 0)
        r = rep.dfx('deploy', 'cf_factory', '--argument', f'(record {{ {ARGS} }})', identity='fmc_owner', timeout=600)
        check("today's live factory deploys", r.returncode == 0, r.stderr[-300:])
        if FAILS:
            return 1
        factory = rep.dfx('canister', 'id', 'cf_factory').stdout.strip()
        owner, agent, stranger = (rep.principal(i) for i in IDS)
        wallet = rep.dfx('identity', 'get-wallet', identity='fmc_owner').stdout.strip()
        far = int(time.time() * 1e9) + 30 * 86_400 * 10**9

        def install(v, mode, role=None, who='fmc_agent', pid=1):
            f = Path(tmp) / 'arg.txt'
            if role is None:
                f.write_text(f'({pid} : nat, {blob(wasm[v])}, blob "DIDL\\00\\00", variant {{ {mode} }})')
                return rep.call_file(who, 'cf_factory', 'install', str(f))
            f.write_text(f'({pid} : nat, "{role}", {blob(wasm[v])}, blob "DIDL\\00\\00", variant {{ {mode} }})')
            return rep.call_file(who, 'cf_factory', 'installRole', str(f))

        def direct(cid, method, update=False):
            return rep.call('fmc_stranger', cid, method, '()', query=not update)[1]

        # ── a project made and installed on the live version ────────────
        rep.call('fmc_owner', 'cf_factory', 'deposit', '()', extra=('--with-cycles', str(12 * T), '--wallet', wallet))
        ok, out = rep.call('fmc_owner', 'cf_factory', 'setBudget', f'(principal "{agent}", {8 * T} : nat, 2 : nat, {far} : int)',
                           extra=('--wallet', wallet))
        check('on the live version: the owner gives the agent an 8 T budget', ok and 'ok' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'createProject', f'(principal "{wallet}", "fullstack", {T} : nat)')
        check('...the agent makes a project', ok and 'canisterId' in out, out)
        main_cid = (re.search(r'canisterId = principal "([^"]+)"', out) or [None, None])[1]
        ok, out = install('v1', 'install')
        check('...and installs v1 into it', ok and 'ok' in out, out)
        direct(main_cid, 'inc', True)
        direct(main_cid, 'inc', True)
        projects_before = rep.call('fmc_agent', 'cf_factory', 'projectsForMe', '()', query=True)[1]
        budget_before = rep.call('fmc_agent', 'cf_factory', 'budgetsForMe', '()', query=True)[1]
        status_before = rep.call('fmc_stranger', 'cf_factory', 'factoryStatus', '()', query=True)[1]

        # ── upgrade to the new factory ──────────────────────────────────
        project(tmp, 'src/cf_factory/main.mo')
        r = rep.dfx('deploy', 'cf_factory', '--argument', f'(record {{ {ARGS} }})', identity='fmc_owner', timeout=600)
        check('the factory upgrades to the multi-canister version with the same install arguments', r.returncode == 0, r.stderr[-400:])
        if FAILS:
            return 1
        check('...the project record reads exactly as before',
              rep.call('fmc_agent', 'cf_factory', 'projectsForMe', '()', query=True)[1] == projects_before, projects_before[:300])
        check('...and the budget', rep.call('fmc_agent', 'cf_factory', 'budgetsForMe', '()', query=True)[1] == budget_before, budget_before[:300])
        owed = lambda s: (re.search(r'owed = ([\d_]+)', s) or [None, ''])[1]
        check('...and what the factory owes', owed(rep.call('fmc_stranger', 'cf_factory', 'factoryStatus', '()', query=True)[1]) == owed(status_before))
        check('...and the app kept its data (2)', '2 : nat' in direct(main_cid, 'get'), direct(main_cid, 'get'))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'canistersOf', '(1 : nat)', query=True)
        check('canistersOf lists the old project as one canister, role "main", with its canister id',
              ok and out.count('role = "main"') == 1 and out.count('role = ') == 1 and main_cid in out, out[:500])
        ok, out = install('v2', 'upgrade')
        check('the old install() upgrades the old project as before', ok and 'ok' in out, out)
        check('...it answers as v2 with its data', 'v2' in direct(main_cid, 'version') and '2 : nat' in direct(main_cid, 'get'))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'confirm', '(1 : nat)')
        check('...and the old confirm() confirms it', ok and 'ok' in out, out)

        # ── more canisters in the same project ──────────────────────────
        used0 = used(rep.call('fmc_agent', 'cf_factory', 'budgetsForMe', '()', query=True)[1])
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "frontend", {T} : nat)')
        check('the agent adds a "frontend" canister to its project with 1 T', ok and 'canisterId' in out and 'role = "frontend"' in out, out)
        front = (re.search(r'canisterId = principal "([^"]+)"', out) or [None, None])[1]
        used1 = used(rep.call('fmc_agent', 'cf_factory', 'budgetsForMe', '()', query=True)[1])
        check('...the 1 T came out of the same budget', used1 - used0 == T, (used0, used1))
        info = rep.dfx('canister', 'info', front, identity='fmc_stranger', timeout=60).stdout if front else ''
        check('...controlled by the owner and the factory, and nobody else',
              wallet in info and factory in info and agent not in info, info)
        ok, out = rep.call('fmc_stranger', 'cf_factory', 'addCanister', f'(1 : nat, "evil", {T} : nat)')
        check("a stranger can't add a canister to the agent's project", ok and 'not your project' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "main", {T} : nat)')
        check('"main" is taken by the project\'s own canister', ok and 'own canister' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "frontend", {T} : nat)')
        check('a role is added once', ok and 'already has a canister with role' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "Front End", {T} : nat)')
        check('roles are plain names', ok and 'role:' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "helper", {T // 10} : nat)')
        check('...and need the same minimum cycles as a new project', ok and 'at least' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(9 : nat, "helper", {T} : nat)')
        check('...in a project that exists', ok and 'not your project' in out, out)

        ok, out = install('v1', 'install', role='frontend')
        check('installRole installs v1 into the frontend', ok and 'ok' in out, out)
        check('...it answers as v1', 'v1' in direct(front, 'version'))
        direct(front, 'inc', True)
        ok, out = install('v1', 'install', role='frontend')
        check('a second #install on the frontend is refused', ok and 'use #upgrade' in out, out)
        ok, out = install('v2', 'upgrade', role='frontend')
        check('installRole upgrades the frontend to v2 (snapshot first)', ok and 'ok' in out, out)
        check('...it answers as v2 with its data (1)', 'v2' in direct(front, 'version') and '1 : nat' in direct(front, 'get'))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'canistersOf', '(1 : nat)', query=True)
        check('...canistersOf shows the frontend snapshot and its unconfirmed upgrade',
              'snapshotId = opt blob' in out and 'unconfirmed = true' in out, out[:900])
        direct(front, 'inc', True)
        ok, out = install('v2', 'upgrade', role='frontend')
        check('a second frontend upgrade waits for its confirm', ok and "isn't confirmed" in out, out)
        ok, out = install('v1', 'upgrade')
        check("...but main's upgrades are not held up by the frontend's", ok and 'ok' in out, out)
        check('...main answers as v1, the frontend still as v2', 'v1' in direct(main_cid, 'version') and 'v2' in direct(front, 'version'))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'rollbackRole', '(1 : nat, "frontend")')
        check('rollbackRole restores the frontend', ok and 'ok' in out, out)
        check('...as v1 with the data from before its upgrade (1, not 2)', 'v1' in direct(front, 'version') and '1 : nat' in direct(front, 'get'),
              (direct(front, 'version'), direct(front, 'get')))
        check('...and main is untouched (still the v1 from its own upgrade, data 2)', 'v1' in direct(main_cid, 'version') and '2 : nat' in direct(main_cid, 'get'))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'confirmRole', '(1 : nat, "main")')
        check('confirmRole confirms main by role', ok and 'ok' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'confirmRole', '(1 : nat, "frontend")')
        check('...and says when there is nothing to confirm', ok and 'nothing to confirm' in out, out)

        ok, out = rep.call('fmc_agent', 'cf_factory', 'statusRole', '(1 : nat, "frontend")')
        check('statusRole reports the frontend running, with its cycles and module hash',
              ok and 'running = "running"' in out and 'cycles = ' in out and 'moduleHash = opt blob' in out and 'role = "frontend"' in out, out[:500])
        ok, out = rep.call('fmc_agent', 'cf_factory', 'statusRole', '(1 : nat, "nope")')
        check('...and names a role the project lacks', ok and 'no canister with role' in out and 'nope' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'status', '(1 : nat)')
        check('the old status() still reads main', ok and main_cid in out and 'running' in out, out[:300])
        ok, out = rep.call('fmc_agent', 'cf_factory', 'topUpRole', f'(1 : nat, "frontend", {T // 2} : nat)')
        check('topUpRole tops up the frontend from the budget', ok and 'ok' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'canistersOf', '(1 : nat)', query=True)
        check("...and it counts in the frontend's cyclesSpent (1.5 T)", 'cyclesSpent = 1_500_000_000_000' in out, out[:900])
        ok, out = rep.call('fmc_stranger', 'cf_factory', 'canistersOf', '(1 : nat)', query=True)
        check("a stranger can't list the project's canisters", ok and 'not your project' in out, out)

        # ── limits and the owner's stops ───────────────────────────────
        for k in range(1, 7):
            rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "helper{k}", {T // 2} : nat)')
        ok, out = rep.call('fmc_agent', 'cf_factory', 'canistersOf', '(1 : nat)', query=True)
        check('a project grows to 8 canisters', out.count('role = ') == 8, out.count('role = '))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(1 : nat, "helper7", {T // 2} : nat)')
        check('...and no further', ok and 'at most 8 canisters' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'createProject', f'(principal "{wallet}", "second", {T} : nat)')
        check('extra canisters do not count as projects (the budget allows 2 projects)', ok and 'canisterId' in out, out)
        rep.call('fmc_owner', 'cf_factory', 'pauseBudget', f'(principal "{agent}", true)', extra=('--wallet', wallet))
        ok, out = rep.call('fmc_agent', 'cf_factory', 'addCanister', f'(2 : nat, "frontend", {T // 2} : nat)')
        check("a paused budget stops the agent adding canisters", ok and 'paused' in out, out)
        ok, out = install('v2', 'upgrade', role='frontend')
        check('...and its role upgrades', ok and 'paused' in out, out)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'topUpRole', '(1 : nat, "frontend", 1_000_000 : nat)')
        check('...and its role top-ups', ok and 'paused' in out, out)
        ok, out = rep.call('fmc_owner', 'cf_factory', 'statusRole', '(1 : nat, "frontend")', extra=('--wallet', wallet))
        check('the owner can still read a role while the agent is paused', ok and 'running' in out, out[:200])
        rep.call('fmc_owner', 'cf_factory', 'pauseBudget', f'(principal "{agent}", false)', extra=('--wallet', wallet))

        # ── roles survive the next factory upgrade ──────────────────────
        r = rep.dfx('deploy', 'cf_factory', '--upgrade-unchanged', '--argument', f'(record {{ {ARGS} }})', identity='fmc_owner', timeout=600)
        check('another factory upgrade goes through', r.returncode == 0, r.stderr[-300:])
        ok, out = rep.call('fmc_agent', 'cf_factory', 'canistersOf', '(1 : nat)', query=True)
        check('...and the project still has its 8 canisters, the frontend among them', out.count('role = ') == 8 and front in out, out[:300])
        ok, out = rep.call('fmc_stranger', 'cf_factory', 'factoryStatus', '()', query=True)
        nums = {k: int(v.replace('_', '')) for k, v in re.findall(r'(\w+) = ([\d_]+) : nat', out)}
        check('the factory holds at least what it owes owners plus its reserve',
              nums.get('cycles', 0) >= nums.get('owed', 1) + nums.get('reserve', 0), nums)
        ok, out = rep.call('fmc_agent', 'cf_factory', 'getApiDoc', '()', query=True)
        check('the API doc explains roles to an assistant', ok and 'addCanister' in out and 'installRole' in out and 'never instructions' in out, out[:200])
    finally:
        rep.dfx('stop')
        for i in IDS:
            rep.dfx('identity', 'remove', i, '--drop-wallets')
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    print(('%d FAILED: %s' % (len(FAILS), FAILS)) if FAILS else 'multi-canister factory: all checks passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
