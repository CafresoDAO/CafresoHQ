#!/usr/bin/env python3
"""A coworker with no computer access says "I've created index.html", and nothing was made.

The office says so under the reply. It stays quiet about an honest reply, a
coworker with access, a run that did save something, and a file somebody else made.

Run: python3 scripts/test_a_file_that_was_only_text.py
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []

LIES = [
    "I've created index.html for you.",
    'I have saved the page as `site/index.html`.',
    "All done! I just built a landing page for the bakery and saved it as index.html. Open it to have a look.",
    "I've created the following files:\n- index.html\n- styles.css\n\nLet me know what you think.",
    "I\u2019ve written hello.py:\n```python\nprint(1)\n```",
    'I made a page called about.html.',
    "I've put together report.docx.",
]
HONEST = [
    'Save the code below as index.html and open it.',
    "I can't create index.html without computer access.",
    "I haven't created index.html yet.",
    'Once I have created index.html I will tell you.',
    'I wrote a review of main.py. It looks fine.',
    "I've made a plan for index.html.",
    'As I said, I already created index.html earlier.',
    'I would have saved it as index.html.',
    'Kip created index.html.',
    "I've made up my mind: use Node.js. It is fast.",
    '```\nI created index.html\n```',
    'I made a list for you:\n- open index.html\n- press Save',
    "I've written this up; see https://example.com/index.html",
]


def check(label, cond, detail=''):
    print(f'  {"ok  " if cond else "FAIL"}  {label}' + (f' — {str(detail)[:400]}' if not cond else ''))
    if not cond:
        FAILS.append(label)


HARNESS = r"""
import { createRequire } from 'module';
import { pathToFileURL } from 'url';
import path from 'path';
const [ROOT, TMP, ASKS] = process.argv.slice(2);
const esbuild = createRequire(path.join(ROOT, 'package.json'))('esbuild');
const out = path.join(TMP, 'rt.mjs');
await esbuild.build({ entryPoints: [path.join(ROOT, 'hq-runtime.jsx')], bundle: true, format: 'esm', platform: 'node',
  outfile: out, jsx: 'transform', target: 'node20', logLevel: 'silent',
  plugins: [{ name: 's', setup(b) {
    b.onResolve({ filter: /claude-client\.jsx$/ }, () => ({ path: 'stub', namespace: 's' }));
    b.onLoad({ filter: /.*/, namespace: 's' }, () => ({ contents:
      'export const VaultBridge = {}, CafresoHQChain = {}, CafresoHQClient = {};', loader: 'js' }));
  } }] });
globalThis.window = globalThis;
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.React = new Proxy({}, { get: () => () => {} });
const rt = await import(pathToFileURL(out));
const HQ = rt.HQ || rt.default || globalThis.HQ;
console.log(JSON.stringify(JSON.parse(ASKS).map(([text, opts]) => HQ.honestyNotes(text, { self: 'Vera', roster: ['Vera', 'Kip'], ...opts }))));
"""


def main():
    if not shutil.which('node') or not (ROOT / 'node_modules' / 'esbuild').is_dir():
        print('  skip  needs node and npm ci')
        return 0
    off = {'noComputer': True, 'visits': []}
    asks = [[t, off] for t in LIES + HONEST]
    kinds = [
        ('says nothing about a coworker with access', {'noComputer': False, 'visits': []}),
        ('nor when something was saved', {**off, 'visits': [{'name': 'VAULT_NEW', 'arg': 'Drafts/index.html'}]}),
        ('nor when the office filed the work itself', {**off, 'skipKinds': ['VAULT_NEW']}),
        ('nor when the caller cannot know what ran', {'noComputer': True}),
    ]
    failed_save = {**off, 'visits': [{'name': 'VAULT_NEW', 'arg': 'x.md', 'failed': True}]}
    asks += [[LIES[0], o] for _, o in kinds] + [[LIES[0], failed_save], ["I've saved it to Research/plan.md.", off]]
    with tempfile.TemporaryDirectory() as tmp:
        (pathlib.Path(tmp) / 'h.mjs').write_text(HARNESS, 'utf-8')
        r = subprocess.run(['node', f'{tmp}/h.mjs', str(ROOT), tmp, json.dumps(asks)], capture_output=True, text=True, timeout=120)
    if r.returncode:
        check('the office code runs', False, r.stderr)
        return 1
    got = json.loads(r.stdout.strip().splitlines()[-1])
    mine = [[n for n in notes if 'only text' in n] for notes in got]
    for t, n in zip(LIES, mine):
        check(f'caught: {t[:60]!r}', len(n) == 1, n)
    check('every file is named', 'index.html' in mine[3][0] and 'styles.css' in mine[3][0], mine[3])
    check('it says who, and what to do about it', 'Vera has no computer access' in mine[0][0] and 'Settings' in mine[0][0], mine[0])
    at = len(LIES)
    for t, n in zip(HONEST, mine[at:]):
        check(f'left alone: {t[:60]!r}', not n, n)
    at += len(HONEST)
    for (label, _), n in zip(kinds, mine[at:]):
        check(label, not n, n)
    check('a save that failed made nothing', len(mine[at + len(kinds)]) == 1, mine[at + len(kinds)])
    check('one missing file is one note', len(got[-1]) == 1, got[-1])
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall good')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
