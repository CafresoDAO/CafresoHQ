#!/usr/bin/env python3
"""Two waits that said the wrong thing on Cafreso Linux.

1. A computer tool waiting for the person's yes, and the page reloads: the chat
   said "Failed to fetch" beside a yes that had done the work.
2. An AI on a computer that is switched off: a job waited over two minutes.

Run: python3 scripts/test_a_lost_line_is_not_a_failed_job.py
"""
import json
import pathlib
import shutil
import subprocess
import sys
import time
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from drivers import local_http                                                   # noqa: E402
from drivers.base import DriverError                                             # noqa: E402

FAILS = []


def check(label, cond, detail=''):
    print(f'  {"ok  " if cond else "FAIL"}  {label}' + ('' if cond else f': {detail}'))
    if not cond:
        FAILS.append(label)


NODE = '''
const go = async (steps, signal) => {
  let n = 0; const sleeps = [];
  const fetch = async () => { const s = steps[Math.min(n++, steps.length - 1)];
    if (s instanceof Error) throw s;
    return { ok: !s.bad, json: async () => s }; };
  const call = new Function('fetch', '_API_BASE', 'setTimeout', SRC + '; return computerCall;')(fetch, '', (f, ms) => { sleeps.push(ms); f(); });
  try { return { got: await call('write_file', {}, { signal }), n, sleeps: sleeps.length }; }
  catch (e) { return { error: e.message, name: e.name, n, sleeps: sleeps.length }; }
};
const ask = { ok: true, pending: 'x' }, done = { ok: true, result: 'Saved.' }, lost = new TypeError('Failed to fetch');
const stop = Object.assign(new Error('stopped'), { name: 'AbortError' });
(async () => console.log(JSON.stringify([await go([ask, lost, ask, lost, done]), await go([ask, lost]),
  await go([ask, lost, { ok: false, bad: true, error: 'nothing is waiting under that id' }]), await go([ask, stop]), await go([lost]),
  await go([ask, lost, { ok: false, error: 'nothing is waiting under that id' }])])))();
'''


def page():
    if not shutil.which('node'):
        return print('  skip  needs node')
    client = (ROOT / 'claude-client.jsx').read_text('utf-8')
    a = client.index('const computerCall = ')
    source = client[a:client.index('\n/* Memory, skills and connectors', a)]
    p = subprocess.run(['node', '-e', NODE.replace('SRC', json.dumps(source))], capture_output=True, text=True, timeout=60)
    if p.returncode:
        return check('the page runs', False, p.stderr[-600:])
    back, gone, unknown, stopped, never, forgot = json.loads(p.stdout)
    check('a dropped line is picked up again', back.get('got') == 'Saved.', back)
    check('one that stays down says it does not know', 'may or may not' in gone.get('error', ''), gone)
    check('so does an office that forgot', 'may or may not' in unknown.get('error', ''), unknown)
    check('and one that says so with a 200, as ours does', 'may or may not' in forgot.get('error', ''), forgot)
    check('Stop still stops at once', stopped.get('name') == 'AbortError' and not stopped['sleeps'], stopped)
    check('a call that never arrived is not sent twice', never['n'] == 1 and 'error' in never, never)


def driver():
    d = local_http.LMStudioDriver(base_url='http://10.255.255.1:1234/v1')
    asked = {}

    def nobody(address, timeout=None, **_k):
        asked.update(address=address, timeout=timeout)
        raise TimeoutError('timed out')
    with mock.patch.object(local_http.socket, 'create_connection', nobody), \
            mock.patch.object(local_http.urllib.request, 'getproxies', dict):
        start = time.monotonic()
        try:
            d._open_turn('http://10.255.255.1:1234/v1', {})
            said = ''
        except DriverError as e:
            said = str(e)
    check('an AI that is switched off is given ten seconds', asked == {'address': ('10.255.255.1', 1234), 'timeout': 10}, asked)
    check('and the job says so', 'not answering' in said and time.monotonic() - start < 5, said)


if __name__ == '__main__':
    page()
    driver()
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
    sys.exit(1 if FAILS else 0)
