#!/usr/bin/env python3
"""Port 8642 being open does not make it this office's Hermes. On a real Mac
(2026-12-24) it was an SSH tunnel to another computer's Hermes, which refuses
our key: the app would have said "Hermes is running" and every message failed."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS = r'''
const http = require('http');
const L = require('./electron/launcher.js');
let bad = 0;
const check = (name, ok) => { console.log((ok ? 'PASS ' : 'FAIL ') + name); if (!ok) bad += 1; };
const serve = (port, key) => new Promise((resolve, reject) => {
  const s = http.createServer((q, r) => {
    const ok = key && q.headers.authorization === `Bearer ${key}`;
    r.writeHead(ok ? 200 : 401, { 'content-type': 'application/json' });
    r.end(JSON.stringify(ok ? { object: 'list', data: [{ id: 'hermes-agent' }] } : { error: 'invalid key' }));
  });
  s.once('error', reject);
  s.listen(port, '127.0.0.1', () => resolve(s));
});
(async () => {
  let a, first;
  for (;;) {                       // three neighbours that are free right now
    a = await serve(0, 'theirs'); first = a.address().port;
    if (first < 65000 && await L.isPortFree(first + 1) && await L.isPortFree(first + 2)) break;
    a.close();
  }
  check('a Hermes that refuses our key is not ours', !(await L.isOurHermes(first, 'mine')));
  check('a Hermes that takes our key is ours', await L.isOurHermes(first, 'theirs'));
  check('our own running Hermes is used where it is', await L.findHermesPort('theirs', { first }) === first);
  check('a stranger on the port is stepped over', await L.findHermesPort('mine', { first }) === first + 1);
  const b = await serve(first + 1, 'mine');
  check('our Hermes from last time is found on the next port', await L.findHermesPort('mine', { first }) === first + 1);
  b.close();
  a.close();
  check('a free port is taken as it is', await L.findHermesPort('mine', { first: first + 2 }) === first + 2);
  process.exit(bad ? 1 : 0);
})();
'''
if not shutil.which('node'):
    print('SKIP needs node')
    sys.exit(0)
code = subprocess.run(['node', '-e', JS], cwd=ROOT, timeout=60).returncode
main = (ROOT / 'electron' / 'main.js').read_text(encoding='utf-8')
wired = 'env.HERMES_API_PORT = env.API_SERVER_PORT = String(hermesPort)' in main and 'port: hermesPort' in main
print(('PASS ' if wired else 'FAIL ') + 'the office, Hermes and the watcher all get that port')
print('all passed' if wired and not code else 'FAILED')
sys.exit(0 if wired and not code else 1)
