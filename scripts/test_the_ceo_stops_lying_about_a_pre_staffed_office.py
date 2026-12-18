#!/usr/bin/env python3
"""The guided welcome opens for every new office, and only for a new one.

History. The welcome used to race a boot effect that hired any AI program it
found on the machine, so the CEO said "it's just me and a floor of empty
desks" moments before three coworkers appeared. The fix made the gate ask
GET /agents: any installed program meant "already staffed", no welcome.

Then hiring became consensual — that effect now only refreshes people already
hired — and nobody told the gate. It went on hiding the welcome from anyone
with an AI program installed. The desktop app carries Hermes, so on
2026-12-16 a clean install of 1.0.0 showed every new boss an empty office, an
empty chat and no way in.

So the question is the one it always meant to be: is anybody hired? In memory,
or in the roster file useFileStored may still be fetching.

`decideFirstRunWelcome` is lifted out of app.jsx by name and run under Node;
static checks pin the call site and that the boot effect still hires nobody.

Run: python3 scripts/test_the_ceo_stops_lying_about_a_pre_staffed_office.py
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / 'app.jsx'
FAILS = []


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name
          + (('  — ' + str(detail)) if not cond else ''))
    if not cond:
        FAILS.append(name)


def lift_function(src, name):
    """`(async )?function <name>(…) { … }` to its matching closing brace,
    located by NAME. The parameter list is scanned with its own paren depth
    first (this function's signature destructures an object — `({ a, b })`
    — so a naive "first `{`" would grab the parameter brace, not the body)
    before brace-balancing the body itself. A rename reports as a missing
    locator, never as a silently empty slice."""
    m = re.search(r'^(?:async\s+)?function %s\(' % re.escape(name), src, re.M)
    if not m:
        raise SystemExit('no `function %s(` in app.jsx' % name)
    depth, i = 0, m.end() - 1
    while i < len(src):
        if src[i] == '(':
            depth += 1
        elif src[i] == ')':
            depth -= 1
            if depth == 0:
                break
        i += 1
    else:
        raise SystemExit('unterminated parameter list for %s' % name)
    body_start = src.find('{', i)
    if body_start == -1:
        raise SystemExit('no body for %s' % name)
    depth = 0
    for j in range(body_start, len(src)):
        if src[j] == '{':
            depth += 1
        elif src[j] == '}':
            depth -= 1
            if depth == 0:
                return src[m.start():j + 1]
    raise SystemExit('unbalanced body for %s' % name)


def onboarding_effect(src):
    """The first-run useEffectA block, located by its distinctive opening
    line rather than a line number, sliced to the matching `}, []);` that
    closes it."""
    anchor = "useEffectA(() => {\n    if (tourSeen) return;"
    i = src.find(anchor)
    if i == -1:
        raise SystemExit('no first-run onboarding effect found (tourSeen anchor missing)')
    end = src.find('}, []);', i)
    if end == -1:
        raise SystemExit('onboarding effect never closes with `}, []);`')
    return src[i:end + len('}, []);')]


HARNESS_TEMPLATE = r"""
%(fn)s

const results = [];
const record = (label, outcome, expected, extra) => {
  results.push([label, outcome, expected, extra === undefined ? null : extra]);
};

// Roster already hydrated: false WITHOUT asking the file.
{
  let called = false;
  const spy = async () => { called = true; return []; };
  const outcome = await decideFirstRunWelcome({ agentsCount: 3, readRoster: spy });
  record('hydrated roster (returning user) — no welcome', outcome, false);
  record('...and never even reads the file', called, false);
}

const CASES = [
  ['nobody hired, no roster file yet — welcome', async () => null, true],
  ['nobody hired, an empty roster file — welcome', async () => [], true],
  ['hired before, not hydrated yet — no welcome', async () => [{ id: 'a1', name: 'Vera' }], false],
  ['no reader given — welcome', undefined, true],
  ['the file cannot be read — welcome', async () => { throw new Error('network down'); }, true],
  ['a malformed file — welcome, no crash', async () => ({ agents: null }), true],
  ['a roster of nulls is nobody', async () => [null], true],
];
for (const [label, readRoster, expected] of CASES) {
  record(label, await decideFirstRunWelcome({ agentsCount: 0, readRoster }), expected);
}

console.log(JSON.stringify(results));
"""


def main():
    print('The CEO stops lying about a pre-staffed office')
    src = APP.read_text(encoding='utf-8')

    fn = lift_function(src, 'decideFirstRunWelcome')
    check('decideFirstRunWelcome is findable', bool(fn.strip()),
          'every check below would run against an empty slice')

    # --- §1: the decision, driven under Node -----------------------------
    harness = HARNESS_TEMPLATE % {'fn': fn}
    proc = subprocess.run(['node', '--input-type=module', '-e', harness],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stderr.strip()[:2000])
        raise SystemExit('decideFirstRunWelcome did not run under node')
    got = json.loads(proc.stdout.strip().splitlines()[-1])

    for label, outcome, expected, _extra in got:
        check(label, outcome == expected, 'got %r, expected %r' % (outcome, expected))

    # --- §2: an AI program on the machine is not staff --------------------
    check('the gate does not ask which programs are installed',
          'agentsStatus' not in fn and 'installed' not in fn, fn)
    i = src.index('const DEFS = {')
    sync = src[i:src.index('}, []);', i)]
    check('...because the boot effect still only refreshes people already hired',
          re.search(r'if \(i === -1\) \{\s*continue;', sync) is not None, sync[:300])

    # --- §3: the call site actually awaits and gates on the result -------
    effect = onboarding_effect(src)
    check('the effect calls decideFirstRunWelcome(...)',
          'decideFirstRunWelcome(' in effect, effect[:400])
    check('...and awaits it (not fire-and-forget)',
          re.search(r'await decideFirstRunWelcome\(', effect) is not None, effect[:400])
    check('...passing the live roster count',
          'agentsCount: firstRunAgentsRef.current.length' in effect, effect[:400])
    check('...and the saved roster itself',
          '/hq/memory/agents' in effect,
          effect[:400])
    check('the welcome sequence is gated on the result (a falsy answer must '
          'skip setChat/setHireOpen)',
          re.search(r'if\s*\(cancelled\s*\|\|\s*!isNewOffice', effect) is not None,
          effect[:600])
    check('...and re-checks the roster ref after the await, since it can '
          'hydrate mid-flight',
          re.search(r'!isNewOffice\s*\|\|\s*firstRunAgentsRef\.current\.length > 0',
                    effect) is not None,
          effect[:600])
    check('cancellation on unmount is still respected (no setState after '
          'teardown)',
          re.search(r'let cancelled = false;[\s\S]*cancelled = true', effect) is not None,
          'no cancelled flag set true in the cleanup')
    check('the fabricated welcome copy is still gated behind the decision, '
          'not hoisted above it',
          effect.index('decideFirstRunWelcome(') < effect.index('nothing here is pre-staged'),
          'the welcome text appears before the gate meant to guard it')

    print()
    if FAILS:
        print(f'{len(FAILS)} FAILED — ' + ', '.join(FAILS[:8]))
        return 1
    print('all checks passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
