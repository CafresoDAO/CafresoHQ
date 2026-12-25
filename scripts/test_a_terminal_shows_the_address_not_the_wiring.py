#!/usr/bin/env python3
"""Started by a person in a terminal, the office prints its address and how to
stop it. On a clean Mac (2026-12-24) that address sat between "DISABLED",
"will 502" and a line for every request the page made. Logs and pipes still get
all of it, and so does a terminal with CAFRESOHQ_DETAILS=1."""
import os
import pathlib
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def check(name, cond):
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond:
        FAILS.append(name)


def run(terminal, **extra):
    """Start an office, ask it for two pages, and return what it printed."""
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        env = {k: v for k, v in os.environ.items() if not k.startswith('CAFRESOHQ_')}
        env.update(HOME=home, PORT=str(port), PYTHONUNBUFFERED='1',
                   CAFRESOHQ_HQ_STATE_DIR=os.path.join(home, 'state'), CAFRESOHQ_TLS_AUTO='0', **extra)
        if terminal:
            read, write = os.openpty()
        else:
            read, write = os.pipe()
        proc = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, env=env,
                                stdin=subprocess.DEVNULL, stdout=write, stderr=write)
        os.close(write)
        for _ in range(100):
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2).read()
                break
            except OSError:
                time.sleep(0.1)
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/not-here.txt', timeout=2)
        except urllib.error.HTTPError:
            pass
        time.sleep(0.3)
        proc.send_signal(signal.SIGTERM)
        proc.wait(10)
        out = b''
        while select.select([read], [], [], 1)[0]:
            try:
                got = os.read(read, 65536)
            except OSError:      # Linux: the other end of a terminal closed
                break
            if not got:
                break
            out += got
        os.close(read)
    return port, out.decode('utf-8', 'replace')


if os.name == 'nt':
    print('SKIP needs a unix terminal')
    sys.exit(0)

port, text = run(terminal=True)
check('a terminal shows the address', f'://localhost:{port}/' in text)
check('a terminal says how to stop the office', 'Ctrl+C stops the office' in text)
check('a terminal is not told that parts are DISABLED', 'DISABLED' not in text and 'proxy /' not in text)
check('a terminal does not list pages that loaded', 'GET /health' not in text)
check('a terminal still shows a request that failed', '/not-here.txt' in text)

_, text = run(terminal=True, CAFRESOHQ_DETAILS='1')
check('CAFRESOHQ_DETAILS=1 brings the wiring back', '/fs/* reads' in text and 'GET /health' in text)

_, text = run(terminal=False)
check('a log keeps the wiring and every request', '/fs/* reads' in text and 'GET /health' in text)

print(f'{len(FAILS)} FAILED' if FAILS else 'all passed')
sys.exit(1 if FAILS else 0)
