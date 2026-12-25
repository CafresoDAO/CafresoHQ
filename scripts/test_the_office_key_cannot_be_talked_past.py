#!/usr/bin/env python3
"""A made-up header must not open an office that is on the network.

_api_key_ok let a caller in for sending X-Hq-Principal or X-User-Principal with
any value at all, because the hosted gateway sends the first one. An office on
somebody's own computer has no gateway, so anybody who could reach it could
type the header and skip CAFRESOHQ_API_KEY. The same header opened an office
with no key set, which otherwise answers its own computer only.

Boots real offices and speaks HTTP to them from this machine's network address,
so the loopback rule does not hide the answer.

Run: python3 scripts/test_the_office_key_cannot_be_talked_past.py
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OWNER = 'aaaaa-bbbbb-ccccc-ddddd-cai'
FAILS = []


def check(label, ok, why=''):
    print(('  ok   ' if ok else '  FAIL ') + label + ('' if ok or not why else f' -- {why}'))
    if not ok:
        FAILS.append(label)


def network_address():
    """This machine's own address that is not loopback, or ''. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('192.0.2.1', 9))
            ip = s.getsockname()[0]
        except OSError:
            return ''
    return '' if ip.startswith('127.') else ip


class Office:
    def __init__(self, **settings):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            self.port = s.getsockname()[1]
        self.dir = tempfile.TemporaryDirectory(prefix='cafresohq-key-', ignore_cleanup_errors=True)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('CAFRESOHQ_') and k not in ('USER_PRINCIPAL', 'PORT')}
        env.update(PORT=str(self.port), HOME=self.dir.name, CAFRESOHQ_BIND='0.0.0.0',
                   CAFRESOHQ_HQ_STATE_DIR=self.dir.name + '/state',
                   CAFRESOHQ_VAULT=self.dir.name + '/vault', **settings)
        self.proc = subprocess.Popen([sys.executable, 'serve.py'], cwd=ROOT, env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def __enter__(self):
        for _ in range(150):
            if self.proc.poll() is not None:
                break
            try:
                if self.ask('127.0.0.1', path='/health') == 200:
                    return self
            except OSError:
                time.sleep(0.1)
        self.__exit__()
        raise SystemExit('the office did not start')

    def __exit__(self, *_):
        self.proc.kill()
        self.proc.wait()
        self.dir.cleanup()

    def ask(self, host, path='/missions/runs', **headers):
        req = urllib.request.Request(f'http://{host}:{self.port}{path}',
                                     headers={k.replace('_', '-'): v for k, v in headers.items()})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code


def main():
    ip = network_address()
    if not ip:
        check('this machine has a network address to knock from', False)
        return 1
    typed = [{'X_Hq_Principal': 'x'}, {'X_User_Principal': 'x'}, {'X_Hq_Principal': OWNER},
             {'X_Hq_Principal': OWNER, 'X_Hq_Gateway': 'x'}]

    print('An office on the network, with a key')
    with Office(CAFRESOHQ_API_KEY='right') as o:
        for h in typed:
            check(f'{", ".join(h)} does not open it', o.ask(ip, **h) == 401)
        check('neither does the wrong key', o.ask(ip, X_API_Key='wrong') == 401)
        check('the key does', o.ask(ip, X_API_Key='right') == 200)

    print('An office on the network, with no key')
    with Office() as o:
        check('a header does not open it', all(o.ask(ip, **h) == 401 for h in typed))
        check('its own computer still gets in', o.ask('127.0.0.1') == 200)

    print("The Docker image on somebody's own computer (hosted mode, no member)")
    with Office(CAFRESOHQ_FLEET_MODE='oci-fleet', CAFRESOHQ_VAULT_BACKEND='fs') as o:
        check('a header does not open it', all(o.ask(ip, **h) == 401 for h in typed))

    hosted = dict(CAFRESOHQ_FLEET_MODE='oci-fleet', CAFRESOHQ_VAULT_BACKEND='fs', USER_PRINCIPAL=OWNER)
    print('A hosted office')
    with Office(CAFRESOHQ_GATEWAY_SECRET='shared', **hosted) as o:
        check('the gateway gets in', o.ask(ip, X_Hq_Principal=OWNER, X_Hq_Gateway='shared') == 200)
        check("the member's name alone does not", o.ask(ip, X_Hq_Principal=OWNER) == 401)
        check('nor with the wrong proof', o.ask(ip, X_Hq_Principal=OWNER, X_Hq_Gateway='x') == 401)
        check('nor the proof for another member', o.ask(ip, X_Hq_Principal='x', X_Hq_Gateway='shared') == 401)

    print('A hosted office made before the gateway had a secret')
    with Office(**hosted) as o:
        check('its member still gets in', o.ask(ip, X_Hq_Principal=OWNER) == 200)
        check('any other name does not', o.ask(ip, X_Hq_Principal='x') == 401)
        check('nor does X-User-Principal', o.ask(ip, X_User_Principal=OWNER) == 401)

    print('Docker')
    compose = (ROOT / 'docker-compose.local.yml').read_text(encoding='utf-8')
    ports = re.findall(r'^\s*-\s*"([\d.:]+:8787)"', compose, re.M)
    check('the compose file opens the office to this computer only',
          ports == ['127.0.0.1:8787:8787'], str(ports))
    loose = [p for p in ('README.md', 'docker/entrypoint.sh', 'scripts/docker-build.sh', 'scripts/docker-build.ps1')
             if '-p 8787:8787' in (ROOT / p).read_text(encoding='utf-8')]
    check('so does every docker run line we give people', not loose, ', '.join(loose))

    print(f'\n{len(FAILS)} FAILED' if FAILS else '\nall ok')
    return 1 if FAILS else 0


if __name__ == '__main__':
    sys.exit(main())
