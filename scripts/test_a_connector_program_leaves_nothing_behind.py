#!/usr/bin/env python3
"""A connector's program, and whatever it starts, ends with the connector.

`npx some-server` is a program that starts a program. On Windows it is also a
.cmd file, and must not open a black window on the person's screen. Runs on
every system; CI runs it on a real Windows machine too.

Run: python3 scripts/test_a_connector_program_leaves_nothing_behind.py
"""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import mcp_client   # noqa: E402

WIN = sys.platform == 'win32'
FAILS = []

SERVER = r'''
import json, subprocess, sys
beat, stay = sys.argv[1], sys.argv[2] == 'stay'
subprocess.Popen([sys.executable, '-c', "import sys,time\nwhile 1:\n open(sys.argv[1],'a').write('.'); time.sleep(.1)", beat],
                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def window():
    if sys.platform != 'win32': return 0
    import ctypes
    return ctypes.windll.kernel32.GetConsoleWindow()
for line in sys.stdin:
    m = json.loads(line)
    if 'id' not in m: continue
    if m['method'] == 'initialize':
        r = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 's', 'version': '1'}}
    elif m['method'] == 'tools/list':
        r = {'tools': [{'name': 'say', 'inputSchema': {'type': 'object'}}]}
    else:
        r = {'content': [{'type': 'text', 'text': json.dumps([m['params']['arguments'].get('word'), sys.argv[3], window()])}]}
    print(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}), flush=True)
if stay:
    import time
    time.sleep(60)
'''


def check(name, cond, detail=''):
    print(('  ok    ' if cond else '  FAIL  ') + name + (f'  — {detail}' if not cond else ''))
    if not cond:
        FAILS.append(name)


def size(p):
    return p.stat().st_size if p.exists() else 0


def one(tmp, how, command, args):
    for stay in ('leaves', 'stay'):
        beat = tmp / f'beat-{len(list(tmp.iterdir()))}'
        c = mcp_client.connect({'command': command, 'args': [*args, str(beat), stay, 'two words']}, str(tmp))
        try:
            text, failed = c.call('say', {'word': 'Zoë さくら'})
            check(f'{how}: it answers, in any alphabet and with no window', not failed and mcp_client.json.loads(text) == ['Zoë さくら', 'two words', 0], text)
            until = time.time() + 10
            while not size(beat) and time.time() < until:
                time.sleep(0.1)
            check(f'{how}: what it started is running', size(beat) > 0)
        finally:
            c.close()
        time.sleep(0.5)
        was = size(beat)
        time.sleep(1)
        check(f'{how}: {"a program that will not go" if stay == "stay" else "one that goes by itself"} takes it along', size(beat) == was, (was, size(beat)))


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        server = tmp / 'server.py'
        server.write_text(SERVER, encoding='utf-8')
        one(tmp, 'a program', sys.executable, [str(server)])
        name = tmp / ('npx-like.cmd' if WIN else 'npx-like')
        name.write_text(f'@"{sys.executable}" "{server}" %*\r\n' if WIN else f'#!/bin/sh\n"{sys.executable}" "{server}" "$@"\n', encoding='utf-8')
        name.chmod(0o755)
        one(tmp, 'a script that starts it, as npx does', str(name), [])
    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall passed')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
