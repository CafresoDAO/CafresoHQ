#!/usr/bin/env python3
"""The Library's graph on a computer whose browser has no WebGL.

Sigma, which draws the graph, needs WebGL and asks for it without checking. In a browser that has
none (no graphics card, as on a Cafreso Linux desktop) the Library showed "Graph failed to load.
Cannot read properties of null (reading 'blendFunc')" where the graph should be. graph-canvas.js
now draws it on a 2D canvas there.

This opens a real office with a few notes in a browser with WebGL turned off, and checks that the
dots and links are drawn, that pointing at a dot finds it, and that a click opens its note.
Then the same Library with WebGL on, to see that nothing changed there.

Run: npm run build && python3 scripts/test_the_library_graph_draws_without_webgl.py
(SHOTS=<folder> keeps the pictures. Skips when Playwright has no browser.)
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

WALK = r'''
const { chromium } = require('playwright');
const [base, mode, shots] = process.argv.slice(1);
(async () => {
  const out = {}, errors = [];
  const b = await chromium.launch({
    ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
    args: mode === 'off' ? ['--disable-gpu', '--disable-3d-apis'] : [],
  });
  const p = await b.newPage({ viewport: { width: 1500, height: 900 }, deviceScaleFactor: 2 });
  p.setDefaultTimeout(15000);
  p.on('pageerror', e => errors.push(e.message));
  // A browser that hands out some WebGL contexts and then refuses: `n` are given, the rest are null
  const given = { scarce: 1, late: 3 }[mode];
  if (given) await p.addInitScript((n) => {
    const real = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (kind, ...a) {
      if (/webgl/.test(kind) && n-- <= 0) return null;
      return real.call(this, kind, ...a);
    };
  }, given);
  await p.goto(base + '/hq.html');
  await p.getByRole('button', { name: /Library/ }).first().click();
  await p.waitForSelector('canvas.sigma-mouse, :text("Graph failed to load")');
  await p.waitForTimeout(1200);
  out.webgl = await p.evaluate(() => !!document.createElement('canvas').getContext('webgl2'));
  out.failed = await p.locator('text=Graph failed to load').count();
  if (shots) await p.screenshot({ path: `${shots}/graph-webgl-${mode}.png` });
  if (mode !== 'on' && !out.failed) {
    // How much of a layer is painted, and the middle of the topmost painted row's first dot
    const look = (sel) => p.evaluate((s) => {
      const c = document.querySelector(s), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
      const k = c.width / c.clientWidth, box = c.getBoundingClientRect();
      let n = 0, first = null;
      for (let i = 3; i < d.length; i += 4) if (d[i] > 200) {
        n++;
        if (!first) { const px = (i - 3) / 4; first = { x: box.x + (px % c.width) / k + 0.5, y: box.y + Math.floor(px / c.width) / k + 2 }; }
      }
      return { n, first };
    }, sel);
    const dots = await look('canvas.sigma-nodes');
    out.dots = dots.n;
    out.brain = (await look('canvas.sigma-lobes')).n;
    const swap = p.getByRole('button', { name: 'Brain', exact: true });
    await swap.click(); await p.waitForTimeout(1200);
    out.links = (await look('canvas.sigma-edges')).n;   // the links map's own straight links
    await swap.click(); await p.waitForTimeout(1200);
    await p.mouse.move(dots.first.x, dots.first.y);
    await p.waitForTimeout(500);
    out.ring = (await look('canvas.sigma-hovers')).n;
    await p.mouse.click(dots.first.x, dots.first.y);
    await p.waitForTimeout(1500);
    if (shots) await p.screenshot({ path: `${shots}/graph-note-open.png` });
    out.opened = await p.evaluate(() => document.body.innerText + [...document.querySelectorAll('textarea')].map(t => t.value).join());
  }
  out.errors = errors;
  console.log('OUT' + JSON.stringify(out));
  await b.close();
})().catch(e => { console.log('ERR ' + e.message); process.exit(1); });
'''


def walk(base, mode):
    r = subprocess.run(['node', '-e', WALK, base, mode, os.environ.get('SHOTS', '')],
                       capture_output=True, text=True, timeout=90)
    line = [x for x in r.stdout.splitlines() if x.startswith('OUT')]
    check(f'the Library opens (WebGL {mode})', bool(line), (r.stdout + r.stderr)[-600:])
    return json.loads(line[0][3:]) if line else None


def main():
    probe = _has_node() and subprocess.run(
        ['node', '-e', "const {chromium}=require('playwright');"
         "process.exit(require('fs').existsSync(process.env.CHROME_PATH||chromium.executablePath())?0:1)"],
        capture_output=True).returncode == 0
    if not probe:
        print('SKIP: no Playwright browser on this machine')
        return
    tmp = pathlib.Path(tempfile.mkdtemp(prefix='graph-')).resolve()
    for name, text in {'Plans/Launch': 'See [[Prices]] and [[Notes from Ana]]', 'Research/Prices': 'From [[Launch]]',
                       'Notes from Ana': 'About the [[Launch]]', 'Design/Logo': 'For the [[Launch]]'}.items():
        f = tmp / 'vault' / f'{name}.md'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f'note body: {text}\n', encoding='utf-8')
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
        for mode, what in (('off', 'none'), ('scarce', 'only one context'), ('late', 'refused after the check')):
            off = walk(base, mode)
            if not off:
                continue
            check(f'{what}: this browser really has no WebGL to give', off['webgl'] is False)
            check(f'{what}: no "Graph failed to load"', off['failed'] == 0)
            check(f'{what}: the dots are drawn', off.get('dots', 0) > 100, off)
            check(f'{what}: the brain is drawn', off.get('brain', 0) > 5000, off)
            check(f'{what}: the links are drawn', off.get('links', 0) > 100, off)
            check(f'{what}: pointing at a dot marks it', off.get('ring', 0) > 20, off)
            check(f'{what}: a click opens its note', 'note body' in off.get('opened', ''), off)
            check(f'{what}: and nothing broke on the way', not off['errors'], off['errors'])
        on = walk(base, 'on')
        if on:
            check('with WebGL the graph still loads', on['failed'] == 0 and not on['errors'], on)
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
