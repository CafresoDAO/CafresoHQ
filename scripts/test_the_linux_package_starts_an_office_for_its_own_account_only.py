#!/usr/bin/env python3
"""The Linux package (packaging/linux) carries the whole office, and the office
it starts answers the account it runs as and nobody else on the computer.

Measured on 2026-12-22 on a machine with two accounts: with an office on
127.0.0.1:8787 for alice, bob could not read ~alice/Documents/a.txt from a
shell but got it with `curl localhost:8787/fs/file?path=…`. The loopback rule
means "this computer", and a computer can have more than one person on it.

Run: python3 scripts/test_the_linux_package_starts_an_office_for_its_own_account_only.py
The two-account check needs root to become a second account, and says so when
it is skipped.
"""
import io
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / 'packaging' / 'linux'
failures = []


def check(name, ok, detail=''):
    print(('    ok    ' if ok else '    FAIL  ') + name + (f': {detail}' if detail and not ok else ''))
    if not ok:
        failures.append(name)


def read_ar(data):
    assert data[:8] == b'!<arch>\n'
    out, i = {}, 8
    while i < len(data):
        head = data[i:i + 60].decode()
        size = int(head[48:58])
        out[head[:16].strip()] = data[i + 60:i + 60 + size]
        i += 60 + size + size % 2
    return out


tmp = Path(tempfile.mkdtemp(prefix='hq-linux-pkg-'))
proc = None
try:
    # ── The package ──────────────────────────────────────────────────────────
    if not (ROOT / 'dist-ui' / 'manifest.json').is_file():
        check('dist-ui/ is built (npm run build)', False)
        raise SystemExit
    r = subprocess.run([sys.executable, str(PKG / 'build_deb.py'), '--skip-ui', '--version', '1.2.0-beta.1',
                        '--out', str(tmp)], capture_output=True, text=True, timeout=120)
    check('the package builds', r.returncode == 0, r.stderr[-400:])
    deb = tmp / 'cafresohq_1.2.0~beta.1_all.deb'
    check('a beta gets a version that sorts before the release', deb.is_file(), str(os.listdir(tmp)))
    parts = read_ar(deb.read_bytes())
    data = tarfile.open(fileobj=io.BytesIO(parts['data.tar.xz']))
    control = tarfile.open(fileobj=io.BytesIO(parts['control.tar.gz']))
    members = {m.name: m for m in data.getmembers()}
    check('everything in the package belongs to root and nothing is writable by others',
          all(m.uid == 0 and m.gid == 0 and not m.mode & 0o022 for m in members.values()))
    for f in ('usr/bin/cafresohq', 'usr/lib/systemd/user/cafresohq.service', 'etc/cafresohq/office.env',
              'usr/lib/cafresohq/serve.py', 'usr/lib/cafresohq/connect_routes.py',
              'usr/lib/cafresohq/dist-ui/manifest.json', 'usr/share/applications/cafresohq.desktop'):
        check(f'the package has {f}', './' + f in members)
    check('settings survive an upgrade',
          '/etc/cafresohq/office.env' in control.extractfile('./conffiles').read().decode().split())
    unit = (PKG / 'cafresohq.service').read_text()
    check('the service never runs for root or a system account', 'ConditionUser=!@system' in unit)
    launcher = (PKG / 'cafresohq').read_text()
    check('the launcher refuses root', re.search(r'cmd_run\(\) \{\n  not_root', launcher) is not None)
    check('the launcher and the maintainer scripts are valid shell',
          subprocess.run(['bash', '-n', str(PKG / 'cafresohq')]).returncode == 0 and
          all(subprocess.run(['sh', '-n', str(s)]).returncode == 0 for s in (PKG / 'debian').iterdir()))

    # ── The office it starts ─────────────────────────────────────────────────
    if not sys.platform.startswith('linux'):
        print('    skip  the running office: Linux only')
        raise SystemExit
    data.extractall(tmp / 'root', **({'filter': 'data'} if hasattr(tarfile, 'data_filter') else {}))
    os.chmod(tmp, 0o755)
    home = tmp / 'home'
    (home / 'Documents').mkdir(parents=True)
    (home / 'Documents' / 'a.txt').write_text('private\n')
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    uid = os.getuid()
    owner = uid or 65533
    if uid == 0:
        subprocess.run(['chown', '-R', f'{owner}:{owner}', str(home)], check=True)

    def as_uid(n):
        return {'user': n, 'group': n, 'extra_groups': []} if uid == 0 else {}

    env = {'PATH': os.environ['PATH'], 'HOME': str(home), 'SHELL': '/bin/sh',
           'CAFRESOHQ_APP': str(tmp / 'root' / 'usr/lib/cafresohq'), 'CAFRESOHQ_PORT': str(port)}
    proc = subprocess.Popen(['bash', str(tmp / 'root' / 'usr/bin/cafresohq'), 'run'], env=env, cwd='/',
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **as_uid(owner))
    FETCH = ('import sys, urllib.request as u\n'
             'try: print(u.build_opener(u.ProxyHandler({})).open(sys.argv[1], timeout=5).read().decode())\n'
             'except Exception as e: print("REFUSED", type(e).__name__)')

    def fetch(path, n):
        return subprocess.run([sys.executable, '-c', FETCH, f'http://127.0.0.1:{port}{path}'],
                              capture_output=True, text=True, cwd='/', **as_uid(n)).stdout

    for _ in range(60):
        if '"status": "ok"' in fetch('/health', owner):
            break
        time.sleep(0.25)
    secret = f'/fs/file?path={home}/Documents/a.txt'
    check('the owner reaches their office', '"status": "ok"' in fetch('/health', owner))
    check('and their own file', 'private' in fetch(secret, owner), fetch(secret, owner)[:200])
    if uid == 0:
        got = fetch(secret, 65532)
        check('another account on this computer gets nothing', got.startswith('REFUSED'), got[:200])
        check('not even a sign that an office is there', fetch('/health', 65532).startswith('REFUSED'))
    else:
        print('    skip  a second account: run as root to check it')
    proc.terminate()
    proc.wait(timeout=15)
    check('stopping the launcher stops the office', fetch('/health', owner).startswith('REFUSED'))
except SystemExit:
    pass
finally:
    if proc and proc.poll() is None:
        proc.kill()
    shutil.rmtree(tmp, ignore_errors=True)

if failures:
    print(f'\n{len(failures)} FAILED')
    sys.exit(1)
print('\nall checks passed')
