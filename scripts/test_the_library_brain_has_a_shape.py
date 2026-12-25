#!/usr/bin/env python3
"""The Library's brain: one outline, notes beside what they link to, and coworkers on the notes
they are reading or writing.

Anthony, 2026-12-25: "lets revamp the overall neural network feeling of the library. Be sure it
engages well with what cafresohq already is."

1. graph-brain.js run under node: every note is inside the outline and in its own lobe, the same
   Library always gives the same brain, linked notes sit nearer than others, and a route follows links.
2. In a real browser, with and without WebGL: a coworker stands on the note, the view does not move,
   a rebuild keeps them, a note still being created is met once it exists, and nothing draws while idle.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_any_ai_does_real_work_in_a_folder import FAILS, check, free_port  # noqa: E402
from test_home_starts_a_job_and_shows_what_changed import _has_node  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent

SHAPE = r'''
import { readFileSync } from 'node:fs';
const load = (src) => import('data:text/javascript,' + encodeURIComponent(src));
const B = await load(readFileSync('graph-brain.js', 'utf8'));
const engine = readFileSync('graph-engine.js', 'utf8');
const { LOBES } = await load(engine.slice(engine.indexOf('const LOBES = ['), engine.indexOf('const LOBE_BY_ID')) + '\nexport { LOBES };');
const make = (n, lobes) => {
  const notes = Array.from({ length: n }, (_, i) => ({ id: 'n' + i, lobe: lobes[i % lobes.length].id, links: [] }));
  // A tree inside each lobe, so "beside what it links to" has one meaning
  notes.forEach((a, i) => { const b = notes[(Math.floor(i / lobes.length / 3) * lobes.length) + i % lobes.length]; if (b !== a) { a.links.push(b.id); b.links.push(a.id); } });
  return notes;
};
const out = {};
for (const n of [1, 12, 300, 5000]) {
  const notes = make(n, LOBES), at = B.placeNotes(notes, LOBES), dist = (a, b) => Math.hypot(at[a][0] - at[b][0], at[a][1] - at[b][1]);
  const mates = notes.filter((x) => x.lobe === 'occipital');
  const linked = mates.flatMap((x) => x.links.map((y) => dist(x.id, y)));
  const any = mates.map((x, i) => dist(x.id, mates[(i * 7 + 3) % mates.length].id));
  const mean = (v) => v.reduce((a, b) => a + b, 0) / (v.length || 1);
  out[n] = {
    placed: Object.keys(at).length,
    outside: notes.filter((x) => !B.inside(...at[x.id])).length,
    wrongLobe: notes.filter((x) => B.regionOf(...at[x.id], LOBES) !== x.lobe).length,
    shared: notes.length - new Set(Object.values(at).map(String)).size,
    same: JSON.stringify(at) === JSON.stringify(B.placeNotes(make(n, LOBES).reverse(), LOBES)),
    linked: mean(linked), any: mean(any),
  };
}
out.crowded = B.placeNotes(make(3000, [LOBES[4]]), LOBES);
out.crowded = [Object.keys(out.crowded).length, Object.values(out.crowded).filter((p) => !B.inside(...p)).length];
const web = { a: ['b'], b: ['a', 'c'], c: ['b'], z: [] };
out.route = [B.route('a', 'c', (i) => web[i]), B.route('a', 'z', (i) => web[i]), B.route('a', 'a', (i) => web[i])];
console.log(JSON.stringify(out));
'''

WALK = r'''
const { chromium } = require('playwright');
const [base, mode, vault] = process.argv.slice(1);
const fs = require('fs');
(async () => {
  const out = {}, errors = [];
  const b = await chromium.launch({
    ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
    args: mode === 'off' ? ['--disable-gpu', '--disable-3d-apis'] : [],
  });
  const p = await b.newPage({ viewport: { width: 1500, height: 900 }, ...(mode === 'still' ? { reducedMotion: 'reduce' } : {}) });
  p.setDefaultTimeout(15000);
  p.on('pageerror', e => errors.push(e.message));
  await p.goto(base + '/hq.html');
  await p.getByRole('button', { name: /Library/ }).first().click();
  await p.waitForSelector('canvas.sigma-mouse');
  await p.waitForTimeout(1200);
  const who = () => p.$$eval('.lib-brain-person', els => els.map(e => ({ says: e.getAttribute('aria-label'), at: e.style.transform, seen: e.style.visibility === 'visible' })));
  const dots = () => p.$eval('canvas.sigma-labels', c => c.toDataURL());
  const visit = (path, kind) => p.evaluate(([path, kind]) => window.CafresoHQGraph.visit({ id: 'o', name: 'Otto', color: 'boss' }, path, kind), [path, kind]);
  const before = await dots();
  await visit('Plans/Launch.md', 'read'); await p.waitForTimeout(400);
  out.first = await who();
  await visit('Research/Prices.md', 'write'); await p.waitForTimeout(100);
  out.leaving = await who();
  await p.waitForTimeout(3200);
  out.there = await who();
  out.viewMoved = before !== await dots();
  out.idleDraws = await p.evaluate(() => new Promise(r => {
    let n = 0; const real = CanvasRenderingContext2D.prototype.clearRect;
    CanvasRenderingContext2D.prototype.clearRect = function (...a) { n++; return real.apply(this, a); };
    setTimeout(() => { CanvasRenderingContext2D.prototype.clearRect = real; r(n); }, 1200);
  }));
  await p.evaluate(() => window.CafresoHQGraph.refresh()); await p.waitForTimeout(500);
  out.rebuilt = await who();
  await visit('Plans/Brand new.md', 'write'); await p.waitForTimeout(200);
  out.beforeItExists = await who();
  fs.writeFileSync(vault + '/Plans/Brand new.md', 'From [[Launch]]\n');
  await p.evaluate(() => window.CafresoHQGraph.refresh()); await p.waitForTimeout(3000);
  out.met = await who();
  fs.unlinkSync(vault + '/Plans/Brand new.md');
  out.errors = errors;
  console.log('OUT' + JSON.stringify(out));
  await b.close();
})().catch(e => { console.log('ERR ' + e.message); process.exit(1); });
'''


def shape():
    r = subprocess.run(['node', '--input-type=module', '-e', SHAPE], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    check('graph-brain.js runs on its own', r.returncode == 0, r.stderr[-600:])
    if r.returncode:
        return
    got = json.loads(r.stdout)
    for n in ('1', '12', '300', '5000'):
        g = got[n]
        check(f'{n} notes: each has a place of its own', g['placed'] == int(n) and g['shared'] == 0, g)
        check(f'{n} notes: all inside the brain, each in its lobe', g['outside'] == 0 and g['wrongLobe'] == 0, g)
        check(f'{n} notes: the same Library, the same brain', g['same'], g)
    check('linked notes sit well nearer each other than others do', got['300']['linked'] < got['300']['any'] * 0.7, got['300'])
    check('thousands of notes in the smallest lobe still all fit', got['crowded'] == [3000, 0], got['crowded'])
    check('a route follows links, and says when there is none', got['route'] == [['a', 'b', 'c'], None, ['a']], got['route'])


def walk(base, mode, vault):
    r = subprocess.run(['node', '-e', WALK, base, mode, vault], capture_output=True, text=True, timeout=90)
    line = [x for x in r.stdout.splitlines() if x.startswith('OUT')]
    check(f'{mode}: the Library opens', bool(line), (r.stdout + r.stderr)[-600:])
    if not line:
        return
    o = json.loads(line[0][3:])
    one = lambda v: len(v) == 1 and v[0]['seen']
    check(f'{mode}: a coworker reading a note stands on it', one(o['first']) and o['first'][0]['says'].startswith('Otto is reading Launch'), o['first'])
    check(f'{mode}: then goes to the note they write', one(o['there']) and 'is writing Prices' in o['there'][0]['says']
          and o['there'][0]['at'] != o['first'][0]['at'], o['there'])
    if mode == 'still':
        check('still: with reduced motion they are simply there', o['leaving'][0]['at'] == o['there'][0]['at'], o)
    else:
        check(f'{mode}: they walk there', o['leaving'][0]['at'] != o['there'][0]['at'], o)
    check(f'{mode}: the view stays where the boss put it', not o['viewMoved'])
    check(f'{mode}: nothing draws once they arrived', o['idleDraws'] == 0, o['idleDraws'])
    check(f'{mode}: a rebuild keeps them there', one(o['rebuilt']) and o['rebuilt'][0]['at'] == o['there'][0]['at'], o['rebuilt'])
    check(f'{mode}: a note not on the map yet moves nobody', o['beforeItExists'] == o['rebuilt'], o['beforeItExists'])
    check(f'{mode}: and is met once it is', one(o['met']) and 'is writing Brand new' in o['met'][0]['says'], o['met'])
    check(f'{mode}: nothing broke on the way', not o['errors'], o['errors'])


def main():
    if not _has_node():
        print('SKIP: no node on this machine')
        return
    shape()
    if subprocess.run(['node', '-e', "const {chromium}=require('playwright');"
                       "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
                      capture_output=True).returncode:
        print('SKIP the browser part: no Playwright browser on this machine')
        return
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='brain-')).resolve()
    for name, text in {'Plans/Launch': 'See [[Prices]]', 'Research/Prices': 'From [[Launch]]', 'Design/Logo': 'For the [[Launch]]'}.items():
        f = tmp / 'vault' / f'{name}.md'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text + '\n', encoding='utf-8')
    port = free_port()
    base = f'http://127.0.0.1:{port}'
    env = {k: v for k, v in os.environ.items() if not k.startswith('CAFRESOHQ_')}
    env.update(CAFRESOHQ_HQ_STATE_DIR=str(tmp), CAFRESOHQ_VAULT=str(tmp / 'vault'), PORT=str(port))
    office = subprocess.Popen([sys.executable, str(ROOT / 'serve.py')], cwd=str(ROOT), env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + '/health', timeout=2).read()
                break
            except OSError:
                time.sleep(0.25)
        for mode in ('on', 'off', 'still'):
            walk(base, mode, str(tmp / 'vault'))
    finally:
        office.kill()
        office.wait()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
    print()
    if FAILS:
        print('%d FAILED: %s' % (len(FAILS), ', '.join(map(str, FAILS))))
        sys.exit(1)
    print('all checks passed')
